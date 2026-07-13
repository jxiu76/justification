import base64
import json
import re

import ollama

from .gemini_attendance_processor import build_attendance_workbook, build_continuous_rows


OLLAMA_MODEL = "qwen2.5vl:7b"

INSTRUCTIONS = """
Extract EVERY row from this timesheet. Return ONLY JSON:
{
  "employee_name": "Full Name",
  "rows": [
    {"Date": "Feb 2, 2026", "Time_In": "", "Time_Out": "", "Remarks": "SUNDAY"}
  ]
}

Rules:
1. Match each date to times on the SAME line.
2. If no times, leave Time_In and Time_Out empty.
3. Capture remarks exactly.
4. Return JSON only.
"""


def extract_attendance_data_ollama(page_images):
    """
    page_images: list of PNG-encoded page image bytes (same format Gemini extraction uses).
    Returns (employee_name, table_rows), matching extract_attendance_data_gemini's shape.
    """
    img_b64_list = [base64.b64encode(img_bytes).decode() for img_bytes in page_images]

    response = ollama.generate(
        model=OLLAMA_MODEL,
        prompt=INSTRUCTIONS,
        images=img_b64_list,
        stream=False,
        options={
            "num_ctx": 8192
        }
    )

    raw = response["response"].strip()

    json_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not json_match:
        raise ValueError("No valid JSON found in Ollama response.")

    json_str = json_match.group(0)
    json_str = re.sub(r",\s*}", "}", json_str)
    json_str = re.sub(r",\s*]", "]", json_str)

    data = json.loads(json_str)

    table_rows = data.get("rows", [])
    employee_name = data.get("employee_name", "Unknown Employee").strip()

    return employee_name, table_rows


def process_attendance_ollama(image_file):
    """Legacy single-image entry point. Kept for the standalone Ollama-only upload path."""
    image_bytes = image_file.read()

    employee_name, table_rows = extract_attendance_data_ollama([image_bytes])

    if not table_rows:
        raise ValueError("Ollama did not return any attendance rows.")

    continuous_rows, start_date_str, end_date_str = build_continuous_rows(table_rows)

    return build_attendance_workbook(employee_name, continuous_rows, start_date_str, end_date_str)
