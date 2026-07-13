from googleapiclient.discovery import build

from .models import TemplateMapping
from .sheets import duplicate_sheet


def write_to_sheet(mapping: TemplateMapping, data: dict, credentials) -> str:
    """
    Copy the template sheet and write data values into the copy.

    mapping.field_mappings drives every cell write — no coordinates are
    hardcoded here.  Only fields present in both field_mappings and data
    are written; missing fields are silently skipped.

    Returns the edit URL of the filled copy.
    """
    copy = duplicate_sheet(mapping.google_sheet_id, credentials)
    new_sheet_id = copy["id"]

    service = build("sheets", "v4", credentials=credentials)

    value_data = []
    for field_name, config in mapping.field_mappings.items():
        cell = config.get("cell", "").strip()
        if not cell or field_name not in data:
            continue
        range_notation = f"'{mapping.sheet_tab_name}'!{cell.upper()}"
        value_data.append({
            "range": range_notation,
            "values": [[str(data[field_name])]],
        })

    if value_data:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=new_sheet_id,
            body={
                "valueInputOption": "USER_ENTERED",
                "data": value_data,
            },
        ).execute()

    return copy["url"]
