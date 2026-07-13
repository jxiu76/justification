import io
import json
import re
import time
import openpyxl

from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from datetime import datetime, timedelta

from pdf2image import convert_from_bytes

from template_mapping.sheets import duplicate_sheet, write_cell_to_sheet, write_range_to_sheet

from google import genai
from google.genai import types


PDF_TO_IMAGE_DPI = 200


_INSTRUCTIONS = """
Analyze these page images as a handwritten employee timesheet (the images are pages of one document, in order).
Extract EVERY single row strictly line-by-line into an array of objects assigned to a top-level key named "rows".
Also extract the employee's full name and assign it to a top-level key named "employee_name".

Rules:
1. Match Date, Time In, and Time Out on the exact same row.
2. If a Date line has no times, set "Time_In": "" and "Time_Out": "".
3. Extract the Date exactly as written.
4. Ignore the Signature column.
5. Standardize present times to 12-hour format.
6. Capture Remarks exactly as written. If blank, output "".

Output ONLY valid JSON like:
{
  "employee_name": "May Angela Razon",
  "rows": [
    {
      "Date": "February 2, 2026",
      "Time_In": "",
      "Time_Out": "",
      "Remarks": "ONLINE MTG HOLIDAY"
    }
  ]
}
"""


def parse_date(value, default_year=2026):
    if not value:
        return None

    value = str(value).strip()

    formats = [
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%m/%d/%Y",
        "%m-%d-%Y",
        "%B %d, %Y",
        "%b %d, %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%d %B %Y",
        "%d %b %Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass

    no_year_formats = [
        "%B %d",
        "%b %d",
        "%d %B",
        "%d %b",
    ]

    for fmt in no_year_formats:
        try:
            parsed = datetime.strptime(value, fmt)
            return parsed.replace(year=default_year).date()
        except ValueError:
            pass

    return None


def _fmt_date(dt):
    """Cross-platform 'Month D, YYYY' formatting (no reliance on %-d)."""
    return f"{dt:%B} {dt.day}, {dt.year}"


def normalize_row_date(row, fallback_year=2026):
    raw_date = (row.get("Date") or "").strip()
    parsed = parse_date(raw_date, default_year=fallback_year)

    if not parsed:
        return None

    row["Date"] = _fmt_date(parsed)
    return parsed


def build_continuous_rows(table_rows, date_start="", date_end=""):
    start_filter = parse_date(date_start)
    end_filter = parse_date(date_end)

    row_dict = {}
    valid_dates = []

    fallback_year = start_filter.year if start_filter else 2026

    for row in table_rows:
        dt = normalize_row_date(row, fallback_year=fallback_year)

        if not dt:
            continue

        if start_filter and dt < start_filter:
            continue

        if end_filter and dt > end_filter:
            continue

        row_dict[dt] = row
        valid_dates.append(dt)

    if start_filter and end_filter:
        start_date = start_filter
        end_date = end_filter
    elif valid_dates:
        start_date = min(valid_dates)
        end_date = max(valid_dates)
    else:
        return [], "Unknown", "Unknown"

    continuous_rows = []
    current_date = start_date

    while current_date <= end_date:
        if current_date in row_dict:
            continuous_rows.append((current_date, row_dict[current_date]))
        else:
            continuous_rows.append((
                current_date,
                {
                    "Date": _fmt_date(current_date),
                    "Time_In": "",
                    "Time_Out": "",
                    "Remarks": "",
                }
            ))
        current_date += timedelta(days=1)

    start_date_str = f"{start_date:%B} {start_date.day}"
    end_date_str = _fmt_date(end_date)

    return continuous_rows, start_date_str, end_date_str


def _pdf_bytes_to_page_images(pdf_bytes, dpi=PDF_TO_IMAGE_DPI):
    """Convert a PDF's bytes into a list of PNG-encoded page images."""
    pages = convert_from_bytes(pdf_bytes, dpi=dpi)

    page_png_bytes = []
    for page in pages:
        buf = io.BytesIO()
        page.save(buf, format="PNG")
        page_png_bytes.append(buf.getvalue())

    return page_png_bytes


def pdf_bytes_list_to_page_images(pdf_bytes_list):
    """
    pdf_bytes_list: list of (filename, pdf_bytes) tuples. Each PDF is rasterized
    to page images (via pdf2image), combined in order into one flat list, since
    multiple uploaded PDFs are treated as consecutive pages of one timesheet.
    """
    page_images = []
    for filename, raw in pdf_bytes_list:
        if not raw:
            raise ValueError(f"Uploaded file '{filename}' is empty or unreadable.")

        try:
            pages = _pdf_bytes_to_page_images(raw)
        except Exception as e:
            raise ValueError(f"Could not convert '{filename}' from PDF to image: {e}")

        if not pages:
            raise ValueError(f"'{filename}' has no readable pages.")

        page_images.extend(pages)

    return page_images


def extract_attendance_data_gemini(page_images, api_key):
    """page_images: list of PNG-encoded page image bytes, already rasterized from the uploaded PDFs."""
    client = genai.Client(api_key=api_key)
    response = None

    for attempt in range(7):
        try:
            contents = [
                types.Part.from_bytes(data=png_bytes, mime_type="image/png")
                for png_bytes in page_images
            ]
            contents.append(_INSTRUCTIONS)

            response = client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1
                )
            )
            break

        except Exception as e:
            if "503" in str(e) and attempt < 6:
                time.sleep((2 ** attempt) * 5)
                continue
            raise

    if response is None:
        raise Exception("Gemini did not return a response.")

    data = json.loads(response.text)
    return data.get("employee_name", "Unknown Employee").strip(), data.get("rows", [])


def extract_attendance_data_with_fallback(page_images, api_key, progress_cb=None):
    """
    Try Gemini first; if it fails (or no API key is set), fall back to the local
    Ollama model on the same page images. Raises RuntimeError only if both fail.

    Returns (employee_name, table_rows, model_used).
    """
    from services.extraction import check_ollama_running
    from .ollama_attendance_processor import extract_attendance_data_ollama

    def notify(status):
        if progress_cb:
            progress_cb(status)

    gemini_error = None

    if api_key:
        notify("extracting_gemini")
        try:
            employee_name, table_rows = extract_attendance_data_gemini(page_images, api_key)
            if isinstance(table_rows, list) and len(table_rows) > 0:
                return employee_name, table_rows, "Gemini"
            gemini_error = "Gemini did not return a valid list of rows."
        except Exception as e:
            gemini_error = str(e)
    else:
        gemini_error = "GEMINI_API_KEY not set in environment."

    if not check_ollama_running():
        raise RuntimeError(
            f"Both extractors failed. Gemini: {gemini_error}. Ollama is not running."
        )

    notify("extracting_ollama")
    try:
        employee_name, table_rows = extract_attendance_data_ollama(page_images)
    except Exception as e:
        raise RuntimeError(f"Both extractors failed. Gemini: {gemini_error}. Ollama: {e}")

    if not isinstance(table_rows, list) or len(table_rows) == 0:
        raise RuntimeError(
            f"Both extractors failed. Gemini: {gemini_error}. Ollama did not return any rows."
        )

    return employee_name, table_rows, "Ollama"


def prepare_attendance_rows(pdf_bytes_list, api_key, date_start="", date_end="", progress_cb=None):
    def notify(status):
        if progress_cb:
            progress_cb(status)

    notify("converting_pdfs")
    page_images = pdf_bytes_list_to_page_images(pdf_bytes_list)

    employee_name, table_rows, model_used = extract_attendance_data_with_fallback(
        page_images, api_key, progress_cb=progress_cb
    )

    notify("building_workbook")
    continuous_rows, start_date_str, end_date_str = build_continuous_rows(
        table_rows,
        date_start=date_start,
        date_end=date_end,
    )

    if not continuous_rows:
        raise ValueError("No attendance rows found within the selected date range.")

    return employee_name, continuous_rows, start_date_str, end_date_str, model_used


def build_attendance_workbook(employee_name, continuous_rows, start_date_str, end_date_str):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DTR"

    regular_font = Font(name="Arial", size=10)
    bold_font = Font(name="Arial", size=10, bold=True)

    header_fill = PatternFill(start_color="BDD7EE", end_color="BDD7EE", fill_type="solid")
    weekend_fill = PatternFill(start_color="C6D9F1", end_color="C6D9F1", fill_type="solid")

    thin_border = Border(
        left=Side(style="thin"),
        right=Side(style="thin"),
        top=Side(style="thin"),
        bottom=Side(style="thin")
    )

    center_align = Alignment(horizontal="center", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    ws["A1"] = "Month:"
    ws["C1"] = f"{start_date_str} - {end_date_str}"

    ws["A2"] = "Name:"
    ws["C2"] = employee_name

    ws["A3"] = "Designation:"
    ws["C3"] = "Project Admin Officer I"

    for row_num in range(1, 4):
        ws[f"A{row_num}"].font = regular_font
        ws[f"C{row_num}"].font = regular_font

    ws.merge_cells("C1:E1")
    ws.merge_cells("C2:E2")
    ws.merge_cells("C3:E3")

    headers = ["Date", "Time In", "Time Out", "Absent", "Late", "Remarks"]

    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=5, column=col_num)
        cell.value = header
        cell.font = bold_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border

    start_row = 6

    for i, (dt, row) in enumerate(continuous_rows):
        current_row = start_row + i

        date_val = _fmt_date(dt) if dt else row.get("Date", "")
        t_in = (row.get("Time_In") or "").strip()
        t_out = (row.get("Time_Out") or "").strip()
        remarks = (row.get("Remarks") or "").strip()

        day_name = dt.strftime("%A").upper() if dt else ""

        if not t_in and not t_out and day_name in ["SATURDAY", "SUNDAY"]:
            remarks = day_name

        is_weekend_or_holiday = (
            not t_in
            and not t_out
            and remarks.upper() in [
                "SATURDAY",
                "SUNDAY",
                "HOLIDAY",
                "ONLINE MTG HOLIDAY",
            ]
        )

        if not remarks and not is_weekend_or_holiday:
            remarks = "Regular Working Days"

        if is_weekend_or_holiday:
            cell_date = ws.cell(row=current_row, column=1)
            cell_date.value = date_val
            cell_date.alignment = right_align

            ws.merge_cells(
                start_row=current_row,
                start_column=2,
                end_row=current_row,
                end_column=6
            )

            cell_remark = ws.cell(row=current_row, column=2)
            cell_remark.value = remarks.upper()
            cell_remark.alignment = center_align

            for col in range(1, 7):
                c = ws.cell(row=current_row, column=col)
                c.fill = weekend_fill
                c.border = thin_border
                c.font = regular_font

        else:
            row_data = [date_val, t_in, t_out, "0:00", "0:00", remarks]

            for col_num, value in enumerate(row_data, 1):
                cell = ws.cell(row=current_row, column=col_num)
                cell.value = value
                cell.font = regular_font
                cell.border = thin_border
                cell.alignment = center_align if col_num > 1 else right_align

    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 10
    ws.column_dimensions["E"].width = 10
    ws.column_dimensions["F"].width = 22

    return wb


def process_attendance(pdf_bytes_list, api_key, date_start="", date_end="", progress_cb=None):
    employee_name, continuous_rows, start_date_str, end_date_str, model_used = prepare_attendance_rows(
        pdf_bytes_list,
        api_key,
        date_start=date_start,
        date_end=date_end,
        progress_cb=progress_cb,
    )

    workbook = build_attendance_workbook(employee_name, continuous_rows, start_date_str, end_date_str)

    return workbook, model_used


def process_attendance_to_sheet(pdf_bytes_list, api_key, mapping, credentials, date_start="", date_end="", progress_cb=None):
    employee_name, continuous_rows, start_date_str, end_date_str, model_used = prepare_attendance_rows(
        pdf_bytes_list,
        api_key,
        date_start=date_start,
        date_end=date_end,
        progress_cb=progress_cb,
    )

    if progress_cb:
        progress_cb("writing_to_sheet")

    result = duplicate_sheet(mapping.google_sheet_id, credentials)
    new_sheet_id = result["id"]
    tab_name = mapping.sheet_tab_name
    field_mappings = mapping.field_mappings

    header_data = {
        "employee_name": employee_name,
        "month_year": f"{start_date_str} - {end_date_str}",
        "position": "Project Admin Officer I",
    }

    for field_name, value in header_data.items():
        cell_info = field_mappings.get(field_name)
        if cell_info and cell_info.get("type") != "table":
            write_cell_to_sheet(new_sheet_id, tab_name, cell_info["cell"], value, credentials)

    rows_start_info = field_mappings.get("rows_start")

    if rows_start_info and continuous_rows:
        start_cell = rows_start_info["cell"].upper()
        match = re.match(r"([A-Z]+)(\d+)", start_cell)

        if match:
            start_row = int(match.group(2))
            table_data = []

            for dt, row in continuous_rows:
                date_val = _fmt_date(dt) if dt else row.get("Date", "")
                t_in = (row.get("Time_In") or "").strip()
                t_out = (row.get("Time_Out") or "").strip()
                remarks = (row.get("Remarks") or "").strip()

                day_name = dt.strftime("%A").upper() if dt else ""

                if not t_in and not t_out and day_name in ["SATURDAY", "SUNDAY"]:
                    remarks = day_name

                is_weekend_or_holiday = (
                    not t_in
                    and not t_out
                    and remarks.upper() in ["SATURDAY", "SUNDAY", "HOLIDAY", "ONLINE MTG HOLIDAY"]
                )

                if not remarks and not is_weekend_or_holiday:
                    remarks = "Regular Working Days"

                table_data.append([date_val, t_in, t_out, "0:00", "0:00", remarks])

            end_row = start_row + len(table_data) - 1

            write_range_to_sheet(
                new_sheet_id,
                tab_name,
                f"A{start_row}:F{end_row}",
                table_data,
                credentials,
            )

    return result["url"]