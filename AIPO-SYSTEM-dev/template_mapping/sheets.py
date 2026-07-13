import re

from django.conf import settings
from google.oauth2 import service_account
from googleapiclient.discovery import build

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
]


def get_credentials(request=None):
    """
    Return Google API credentials using the local token.json.
    """
    from google.oauth2.credentials import Credentials
    import os
    from django.conf import settings

    token_path = settings.BASE_DIR / 'credentials' / 'token.json'
    if not os.path.exists(token_path):
        raise FileNotFoundError(
            f"Missing {token_path}. You must run 'python3 generate_token.py' first!"
        )

    # Loads the token and automatically refreshes it if needed
    return Credentials.from_authorized_user_file(str(token_path), _SCOPES)


def parse_sheet_id(url: str) -> str:
    """Extract the document/spreadsheet ID from a Google Workspace URL."""
    # Match either /spreadsheets/d/ or /document/d/
    match = re.search(r"/(?:spreadsheets|document)/d/([a-zA-Z0-9_-]+)", url)
    if not match:
        # Fallback to general /d/ pattern just in case it's a raw Drive link
        match = re.search(r"/d/([a-zA-Z0-9_-]+)", url)
        if not match:
            raise ValueError(
                "Could not find a valid Google Workspace ID in that URL. "
                "Expected a URL like https://docs.google.com/spreadsheets/d/<ID>/edit "
                "or https://docs.google.com/document/d/<ID>/edit"
            )
    return match.group(1)


def get_sheet_tabs(sheet_id: str, credentials) -> list:
    """Return the list of tab (sheet) names for a spreadsheet."""
    service = build("sheets", "v4", credentials=credentials)
    spreadsheet = (
        service.spreadsheets()
        .get(spreadsheetId=sheet_id, fields="sheets.properties.title")
        .execute()
    )
    return [s["properties"]["title"] for s in spreadsheet.get("sheets", [])]


def get_sheets_info(sheet_id: str, credentials) -> list:
    """Return [{"title": ..., "gid": ...}, ...] for every tab in a spreadsheet."""
    service = build("sheets", "v4", credentials=credentials)
    spreadsheet = (
        service.spreadsheets()
        .get(spreadsheetId=sheet_id, fields="sheets.properties(title,sheetId)")
        .execute()
    )
    return [
        {"title": s["properties"]["title"], "gid": s["properties"]["sheetId"]}
        for s in spreadsheet.get("sheets", [])
    ]


def get_sheet_grid_metadata(sheet_id: str, tab_name: str, credentials) -> dict:
    """
    Return column/row pixel sizes and merge info for a sheet tab.

    Columns and rows hidden by the user are excluded from the output arrays
    but their pixel size is still zeroed out so cumulative positions of
    subsequent visible cells remain correct.

    Returns:
        {
          "columns":      [{"col": "A", "pixelX": 0, "pixelWidth": 100}, ...],
          "rows":         [{"row": 1,  "pixelY": 0, "pixelHeight": 21}, ...],
          "mergedRanges": [{"startRowIndex": 0, "endRowIndex": 2,
                            "startColIndex": 0, "endColIndex": 3,
                            "topLeftCell": "A1"}, ...],
          "tab_gid": 12345,
        }
    """
    service = build("sheets", "v4", credentials=credentials)
    result = (
        service.spreadsheets()
        .get(
            spreadsheetId=sheet_id,
            ranges=[f"'{tab_name}'!A1:Z100"],
            includeGridData=True,
            fields=(
                "sheets("
                "properties(sheetId,title,gridProperties),"
                "data(columnMetadata(pixelSize,hiddenByUser),rowMetadata(pixelSize,hiddenByUser)),"
                "merges"
                ")"
            ),
        )
        .execute()
    )

    sheet_data = None
    for s in result.get("sheets", []):
        if s["properties"]["title"] == tab_name:
            sheet_data = s
            break

    if sheet_data is None:
        raise ValueError(f"Tab '{tab_name}' not found in spreadsheet.")

    tab_gid = sheet_data["properties"]["sheetId"]
    grid_props = sheet_data["properties"].get("gridProperties", {})
    default_col_width = grid_props.get("defaultColumnWidth") or 100
    default_row_height = grid_props.get("defaultRowHeight") or 21

    col_meta = []
    row_meta = []
    for d in sheet_data.get("data", []):
        col_meta = d.get("columnMetadata", [])
        row_meta = d.get("rowMetadata", [])
        break

    # Build column array — hidden columns occupy zero visual width
    columns = []
    pixel_x = 0
    for idx, meta in enumerate(col_meta):
        hidden = meta.get("hiddenByUser", False)
        raw_size = meta.get("pixelSize")
        width = 0 if hidden else (raw_size if raw_size else default_col_width)
        if not hidden:
            columns.append({
                "col": _col_idx_to_letter(idx),
                "pixelX": pixel_x,
                "pixelWidth": width,
            })
        pixel_x += width

    # Build row array — hidden rows occupy zero visual height
    rows = []
    pixel_y = 0
    for idx, meta in enumerate(row_meta):
        hidden = meta.get("hiddenByUser", False)
        raw_size = meta.get("pixelSize")
        height = 0 if hidden else (raw_size if raw_size else default_row_height)
        if not hidden:
            rows.append({
                "row": idx + 1,
                "pixelY": pixel_y,
                "pixelHeight": height,
            })
        pixel_y += height

    # Sheets API merge indices are 0-based for rows and columns, matching the
    # 0-based positions used in columnMetadata and rowMetadata arrays (hidden
    # cells are omitted from those arrays but their original positions are
    # preserved via the column letter and 1-based row number).
    merged_ranges = [
        {
            "startRowIndex": m["startRowIndex"],
            "endRowIndex":   m["endRowIndex"],
            "startColIndex": m["startColumnIndex"],
            "endColIndex":   m["endColumnIndex"],
            "topLeftCell":   _col_idx_to_letter(m["startColumnIndex"]) + str(m["startRowIndex"] + 1),
        }
        for m in sheet_data.get("merges", [])
    ]

    return {
        "columns": columns,
        "rows": rows,
        "mergedRanges": merged_ranges,
        "tab_gid": tab_gid,
    }


def get_cell_value(sheet_id: str, tab_name: str, cell_ref: str, credentials) -> str:
    """Fetch the current display value of a single cell."""
    service = build("sheets", "v4", credentials=credentials)
    range_notation = f"'{tab_name}'!{cell_ref.upper()}"
    result = (
        service.spreadsheets()
        .values()
        .get(spreadsheetId=sheet_id, range=range_notation)
        .execute()
    )
    rows = result.get("values", [])
    return rows[0][0] if rows and rows[0] else ""


def _col_idx_to_letter(idx: int) -> str:
    """Convert 0-based column index to spreadsheet column letter (A, B, …, Z, AA, …)."""
    result = ""
    idx += 1
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        result = chr(65 + rem) + result
    return result


def fetch_sheet_preview(sheet_id: str, tab_name: str, credentials, max_rows: int = 100, _grid: dict = None) -> dict:
    """
    Fetch cell values and grid metadata for the interactive mapper table renderer.

    Returns:
        {
            "rows":         [{"rowIndex": int, "height": int,
                              "cells": [{"col": str, "ref": str, "value": str}]}],
            "columns":      [{"col": str, "pixelWidth": int, "index": int}],
            "mergedRanges": [{"startRow": int, "endRow": int,
                              "startCol": int, "endCol": int, "topLeftRef": str}],
        }

    Pass ``_grid`` (already-fetched result of get_sheet_grid_metadata) to avoid a
    redundant API call when the caller has already retrieved the metadata.
    """
    if _grid is None:
        _grid = get_sheet_grid_metadata(sheet_id, tab_name, credentials)

    columns    = _grid["columns"]       # [{"col": "A", "pixelX": int, "pixelWidth": int}]
    rows_meta  = _grid["rows"]          # [{"row": 1, "pixelY": int, "pixelHeight": int}]
    raw_merges = _grid["mergedRanges"]  # from get_sheet_grid_metadata

    service  = build("sheets", "v4", credentials=credentials)
    num_cols = len(columns)
    last_col = _col_idx_to_letter(num_cols - 1) if num_cols else "Z"
    range_notation = f"'{tab_name}'!A1:{last_col}{max_rows}"
    result = (
        service.spreadsheets()
        .values()
        .get(spreadsheetId=sheet_id, range=range_notation, valueRenderOption="FORMATTED_VALUE")
        .execute()
    )
    raw_rows = result.get("values", [])

    rows_out = []
    for row_meta in rows_meta:
        if row_meta["row"] > max_rows:
            break
        row_idx  = row_meta["row"] - 1
        row_data = raw_rows[row_idx] if row_idx < len(raw_rows) else []
        cells = [
            {
                "col":   col_meta["col"],
                "ref":   col_meta["col"] + str(row_meta["row"]),
                "value": row_data[col_idx] if col_idx < len(row_data) else "",
            }
            for col_idx, col_meta in enumerate(columns)
        ]
        rows_out.append({
            "rowIndex": row_idx,
            "height":   row_meta["pixelHeight"],
            "cells":    cells,
        })

    columns_out = [
        {"col": c["col"], "pixelWidth": c["pixelWidth"], "index": i}
        for i, c in enumerate(columns)
    ]

    merged_out = [
        {
            "startRow":   m["startRowIndex"],
            "endRow":     m["endRowIndex"],
            "startCol":   m["startColIndex"],
            "endCol":     m["endColIndex"],
            "topLeftRef": m["topLeftCell"],
        }
        for m in raw_merges
    ]

    return {"rows": rows_out, "columns": columns_out, "mergedRanges": merged_out}


def duplicate_sheet(sheet_id: str, credentials) -> dict:
    """
    Copy a Google Sheet to a new file in the user's Drive.
    Returns {"id": <new_file_id>, "url": <edit_url>}.
    """
    drive_service = build("drive", "v3", credentials=credentials)

    # Log which Google account is actually being used for this Drive call
    try:
        about = drive_service.about().get(fields="user").execute()
        print(f"[duplicate_sheet] Authenticated as: {about['user']['emailAddress']}")
    except Exception as e:
        print(f"[duplicate_sheet] Could not fetch Drive identity: {e}")

    # supportsAllDrives=True is required for files in Shared Drives (Team Drives).
    # Without it, Drive API v3 returns 404 even when the user has access.
    meta = drive_service.files().get(
        fileId=sheet_id, fields="name, mimeType", supportsAllDrives=True
    ).execute()
    copy_name = f"[FILLED] {meta.get('name', sheet_id)}"

    copied = drive_service.files().copy(
        fileId=sheet_id, body={"name": copy_name}, supportsAllDrives=True
    ).execute()

    # Determine correct URL based on format type
    is_doc = meta.get("mimeType") == "application/vnd.google-apps.document"
    base_url = "document" if is_doc else "spreadsheets"

    return {
        "id": copied["id"],
        "url": f"https://docs.google.com/{base_url}/d/{copied['id']}/edit",
    }


def write_cell_to_sheet(sheet_id: str, tab_name: str, cell_ref: str, value, credentials) -> None:
    """Write a single value to a cell in a Google Sheet."""
    service = build("sheets", "v4", credentials=credentials)
    range_notation = f"'{tab_name}'!{cell_ref.upper()}"
    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range=range_notation,
        valueInputOption="USER_ENTERED",
        body={"values": [[value if value is not None else ""]]},
    ).execute()


def write_range_to_sheet(sheet_id: str, tab_name: str, range_ref: str, values: list, credentials) -> None:
    """Write a 2-D list of values to a named range in a Google Sheet."""
    service = build("sheets", "v4", credentials=credentials)
    range_notation = f"'{tab_name}'!{range_ref}"
    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range=range_notation,
        valueInputOption="USER_ENTERED",
        body={"values": values},
    ).execute()


def write_field(sheet_id: str, tab_name: str, field_info: dict, value, credentials) -> None:
    """
    Write a value using either a single cell ref or a column range.

    field_info is one entry from TemplateMapping.field_mappings, e.g.:
        {"cell": "E10", "type": "text"}
        {"range": "B18:B30", "type": "table_column"}

    For table_column fields, `value` should be a list of items to fill
    sequentially down the column (one item per row).  A non-list value is
    wrapped in a single-element list automatically.
    """
    ftype = field_info.get("type", "text")
    if ftype in ("table_column", "table"):
        range_ref = field_info.get("range") or field_info.get("cell", "")
        if not range_ref:
            return
        if not isinstance(value, list):
            value = [value]
        # Build a column vector: [[item1], [item2], ...]
        write_range_to_sheet(
            sheet_id, tab_name, range_ref,
            [[v if v is not None else ""] for v in value],
            credentials,
        )
    else:
        cell_ref = field_info.get("cell", "")
        if not cell_ref:
            return
        write_cell_to_sheet(sheet_id, tab_name, cell_ref, value, credentials)


def write_to_doc(data: dict, mapping, credentials) -> str:
    """
    Duplicate a Google Doc template and fill it by replacing tags from field_mappings.
    Returns the URL of the newly created filled document.
    """
    result = duplicate_sheet(mapping.google_sheet_id, credentials)
    new_doc_id = result["id"]

    service = build("docs", "v1", credentials=credentials)

    tag_mappings = {
        "requested_by": ["[Full Name]", "[Requested By]"],
        "total_amount": ["[Total Amount]", "[Amount]"],
        "amount": ["[Amount]"],
        "form_date": ["[Form Date]", "[Date]"],
        "purpose": ["[Purpose]"],
        "prepared_by_name": ["[Prepared By Name]", "[Prepared By]"],
        "prepared_by_position": ["[Prepared By Position]", "[Position]"],
        "approved_by_name": ["[Approved By Name]", "[Approved By]"],
        "project_name": ["[Project Name]", "[Project]"],
        "receipt_date": ["[Receipt Date]"],
        "category": ["[Category]"],
        "shop": ["[Shop]"],
        "reference": ["[Reference]"],
        "budget_acct": ["[Budget Acct]", "[Account]"],
        "full_names": ["[Full Names]", "[Attendees]"],
        "venue": ["[Venue]"],
        "event_duration": ["[Event Duration]", "[Duration]"],
        "event_title": ["[Event Title]", "[Title]"],
    }

    requests = []
    for field_name, value in data.items():
        if value is None:
            continue
        mapped_tag = mapping.field_mappings.get(field_name, {}).get("cell")
        tags_to_replace = []
        if mapped_tag:
            tags_to_replace.append(mapped_tag)
        for tag in tag_mappings.get(field_name, []):
            if tag not in tags_to_replace:
                tags_to_replace.append(tag)
        formatted_name = f"[{field_name.replace('_', ' ').title()}]"
        if formatted_name not in tags_to_replace:
            tags_to_replace.append(formatted_name)
        tags_to_replace.append(f"{{{{{field_name}}}}}")

        for tag in tags_to_replace:
            requests.append({
                "replaceAllText": {
                    "containsText": {"text": tag, "matchCase": False},
                    "replaceText": str(value),
                }
            })

    if requests:
        service.documents().batchUpdate(
            documentId=new_doc_id, body={"requests": requests}
        ).execute()

    return result["url"]


def fetch_doc_tags(doc_id: str, credentials) -> list:
    """
    Fetch the text from a Google Doc and extract potential tags like [Tag] or {{Tag}}.
    Returns a sorted list of unique tags found.
    """
    service = build("docs", "v1", credentials=credentials)
    doc = service.documents().get(documentId=doc_id).execute()

    content = doc.get("body", {}).get("content", [])
    text_content = ""
    for elem in content:
        if "paragraph" in elem:
            for p_elem in elem["paragraph"].get("elements", []):
                if "textRun" in p_elem:
                    text_content += p_elem["textRun"].get("content", "")
        elif "table" in elem:
            for row in elem["table"].get("tableRows", []):
                for cell in row.get("tableCells", []):
                    for cell_elem in cell.get("content", []):
                        if "paragraph" in cell_elem:
                            for p_elem in cell_elem["paragraph"].get("elements", []):
                                if "textRun" in p_elem:
                                    text_content += p_elem["textRun"].get("content", "")

    tags = set()
    for match in re.finditer(r"\[([^\]]+)\]|\{\{([^}]+)\}\}", text_content):
        tags.add(match.group(0))

    return sorted(list(tags))
