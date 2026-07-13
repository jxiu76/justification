import logging
import re

from googleapiclient.discovery import build

from services.field_matcher import best_match

logger = logging.getLogger(__name__)

# Maximum number of data rows written per sheet tab before overflowing to a new one.
MAX_ROWS_PER_SHEET = 100

# Receipt-domain fallbacks applied only after exact/normalized/semantic matching
# all fail to produce a value. These encode business meaning that isn't
# expressible as a generic synonym (e.g. our receipts never carry a literal
# "description" — the vendor name serves that role).
_RECEIPT_FIELD_FALLBACK_KEYS = {
    "description": "vendor",
}
# Literal defaults used when neither a match nor a fallback key produces a
# value — e.g. "quantity" has no extracted counterpart because each receipt
# row always represents a single reimbursement line.
_RECEIPT_FIELD_DEFAULTS = {
    "quantity": "1",
}


def _parse_cell_ref(cell_ref):
    """
    Parse a cell reference string into (column_letter, row_number).

    Returns (None, None) if the reference is invalid or empty.

    Example:
        _parse_cell_ref("B15")  # → ("B", 15)
        _parse_cell_ref("AA3")  # → ("AA", 3)
    """
    m = re.match(r"^([A-Z]+)(\d+)$", str(cell_ref).strip().upper())
    if not m:
        return None, None
    return m.group(1), int(m.group(2))


def _normalize_key(key):
    """Lowercase, non-alphanumeric → underscore, collapse runs, strip edges."""
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]", "_", key.lower())).strip("_")




def _resolve_item_value(item, field_name):
    """
    Look up field_name in a line-item dict.

    Fields prefixed with "item_" follow the convention of receipt-level columns
    (e.g. item_date, item_amount in reimbursement templates); skip them here so
    auto-detection falls through to the receipt-level path.

    Tries in order: exact match → normalized match → semantic match.
    Returns None if no match found.
    """
    if field_name.startswith("item_"):
        return None
    if field_name in item:
        return item[field_name]
    norm = _normalize_key(field_name)
    for k, v in item.items():
        if _normalize_key(k) == norm:
            return v
    matched_key, score = best_match(field_name, item.keys())
    if matched_key is not None:
        logger.debug(f"[field_matcher] item '{field_name}' → '{matched_key}' (score={score:.2f})")
        return item[matched_key]
    return None


def _resolve_receipt_value(receipt, field_name, other_fields):
    """
    Look up field_name at the receipt level.

    Strips an item_ prefix if present (e.g. item_date → date), then tries
    the bare key, the original key, and a semantic match against all receipt
    keys and other_fields. other_fields is a pre-built dict from receipt["other_fields"].
    """
    bare = field_name[5:] if field_name.startswith("item_") else field_name

    for key in (bare, field_name):
        val = receipt.get(key)
        if val is not None:
            return val, key
        val = other_fields.get(key)
        if val is not None:
            return val, f"other_fields.{key}"

    # Semantic match against receipt-level keys
    matched_key, score = best_match(bare, receipt.keys())
    if matched_key is not None:
        val = receipt.get(matched_key)
        if val is not None:
            logger.debug(f"[field_matcher] receipt '{bare}' → '{matched_key}' (score={score:.2f})")
            return val, matched_key

    # Semantic match against other_fields keys
    matched_key, score = best_match(bare, other_fields.keys())
    if matched_key is not None:
        val = other_fields.get(matched_key)
        if val is not None:
            logger.debug(f"[field_matcher] receipt '{bare}' → other_fields.'{matched_key}' (score={score:.2f})")
            return val, f"other_fields.{matched_key}"

    # Receipt-domain fallback key (e.g. description → vendor)
    fallback_key = _RECEIPT_FIELD_FALLBACK_KEYS.get(bare)
    if fallback_key is not None:
        val = receipt.get(fallback_key)
        if val is not None:
            logger.debug(f"[field_matcher] receipt '{bare}' → fallback '{fallback_key}'")
            return val, f"fallback:{fallback_key}"

    # Literal default (e.g. quantity → "1")
    default_val = _RECEIPT_FIELD_DEFAULTS.get(bare)
    if default_val is not None:
        return default_val, "default"

    return None, None


def _build_other_fields(receipt):
    """Convert receipt["other_fields"] (array or dict) to a plain dict."""
    raw = receipt.get("other_fields") or []
    if isinstance(raw, dict):
        return raw
    return {
        entry["field_name"]: entry.get("value")
        for entry in raw
        if isinstance(entry, dict) and "field_name" in entry
    }


def apply_multiple_to_template(extracted_receipts, template_mapping, credentials):
    """
    Write a list of extracted receipts into a Google Sheet template.

    Duplicates the template referenced by template_mapping, then writes data
    from each receipt. Two field types are supported:

    - Regular fields (cell type with a "cell" key): one value per receipt,
      written to consecutive rows starting at the configured cell. Standard
      fields are checked first; unknown fields fall back to other_fields.

    - Table-column fields (type "table_column" with a "range" key): write a
      sequence of values down a column starting at the range's first cell.
      The row source is auto-detected:
        • If the field name resolves against any item in receipt["items"],
          write one row per item (across all receipts).
        • Otherwise, write one row per receipt (useful for reimbursement-style
          item_date / item_description / item_amount columns).

    Args:
        extracted_receipts: list of receipt dicts from batch_extract_from_pdfs.
        template_mapping: TemplateMapping instance with field_mappings.
        credentials: Google OAuth credentials with Sheets + Drive scopes.

    Returns:
        str: edit URL of the newly created filled spreadsheet.
    """
    from template_mapping.sheets import duplicate_sheet

    result = duplicate_sheet(template_mapping.google_sheet_id, credentials)
    new_sheet_id = result["id"]
    primary_tab = template_mapping.sheet_tab_name or "Sheet1"

    # Separate field_mappings into:
    #   item_columns  – table_column type with "range"; driven by receipt items
    #                   or receipt-level fields if no item match exists
    #   receipt_cells – regular cell type with "cell"; one value per receipt
    item_columns = {}   # {field_name: (col_letter, start_row)}
    receipt_cells = {}  # {field_name: (col_letter, base_row)}

    for field_name, cell_info in (template_mapping.field_mappings or {}).items():
        if not isinstance(cell_info, dict):
            col, row = _parse_cell_ref(str(cell_info))
            if col and row:
                receipt_cells[field_name] = (col, row)
            else:
                logger.warning(
                    f"[template] '{field_name}': cannot parse cell ref {cell_info!r} — skipped"
                )
            continue

        ftype = cell_info.get("type", "text")

        if ftype in ("table_column", "table"):
            rng = cell_info.get("range", "")
            start_ref = rng.split(":")[0] if ":" in rng else rng
            col, row = _parse_cell_ref(start_ref)
            if col and row:
                item_columns[field_name] = (col, row, cell_info)
                logger.info(
                    f"[template] '{field_name}' → table_column col {col} "
                    f"start row {row} (range {rng})"
                )
            else:
                logger.warning(
                    f"[template] '{field_name}' is table_column but range "
                    f"is unparseable: {rng!r} — skipped"
                )
        else:
            cell_ref = cell_info.get("cell", "")
            col, row = _parse_cell_ref(cell_ref)
            if col and row:
                receipt_cells[field_name] = (col, row)
                logger.info(f"[template] '{field_name}' → cell {col}{row}")
            else:
                logger.warning(
                    f"[template] '{field_name}' has no parseable cell ref: "
                    f"{cell_ref!r} — skipped"
                )

    if not item_columns and not receipt_cells:
        logger.info(
            f"apply_multiple_to_template: nothing to write — "
            f"no valid field positions found in field_mappings "
            f"(receipts={len(extracted_receipts)})"
        )
        return result["url"]

    logger.info(
        f"apply_multiple_to_template: {len(item_columns)} table_column field(s), "
        f"{len(receipt_cells)} cell field(s), "
        f"{len(extracted_receipts)} receipt(s)"
    )

    service = build("sheets", "v4", credentials=credentials)
    tab_data: dict[str, list] = {primary_tab: []}
    current_tab = primary_tab
    overflow_count = 0

    # ── TABLE-COLUMN FIELDS ──────────────────────────────────────────────────
    # Auto-detect row source per field: item-level (PO) vs receipt-level (REIM).
    if item_columns:
        for field_name, (col, start_row, field_info) in item_columns.items():
            # Phase 1: try item-level lookup across all receipts
            item_row_values = []
            for receipt in extracted_receipts:
                items = receipt.get("items") or []
                if isinstance(items, list):
                    for item in items:
                        val = _resolve_item_value(item, field_name)
                        item_row_values.append(val)

            if any(v is not None for v in item_row_values):
                # Item-level source: one row per item across all receipts
                logger.info(
                    f"[template] '{field_name}': item-level source — "
                    f"{len(item_row_values)} item row(s), col {col} from row {start_row}"
                )
                row_values = item_row_values
                source_mode = "item"
            else:
                # Receipt-level source: one row per receipt.
                # Honour explicit extracted_field / default keys in field_info before
                # falling back to the alias tables (_RECEIPT_KEY_ALIASES).
                extracted_field = field_info.get("extracted_field") if isinstance(field_info, dict) else None
                default_value = field_info.get("default") if isinstance(field_info, dict) else None

                row_values = []
                for receipt in extracted_receipts:
                    if extracted_field:
                        val = receipt.get(extracted_field)
                        row_values.append((val, f"extracted_field:{extracted_field}"))
                    elif default_value is not None:
                        row_values.append((default_value, "default"))
                    else:
                        other_fields = _build_other_fields(receipt)
                        val, src_key = _resolve_receipt_value(receipt, field_name, other_fields)
                        row_values.append((val, src_key))

                logger.info(
                    f"[template] '{field_name}': receipt-level source — "
                    f"{len(row_values)} receipt row(s), col {col} from row {start_row}"
                )
                source_mode = "receipt"

            for row_idx, entry in enumerate(row_values):
                if source_mode == "item":
                    value = entry
                    src_label = f"item[{row_idx}]"
                else:
                    value, src_key = entry
                    src_label = f"receipt[{row_idx}] via {src_key}"

                actual_row = start_row + row_idx
                if value is None:
                    logger.debug(
                        f"[template]   '{field_name}' {src_label}: "
                        f"NOT FOUND — skipped"
                    )
                    continue

                if isinstance(value, list):
                    value = "; ".join(
                        str(it.get("description", it)) if isinstance(it, dict) else str(it)
                        for it in value
                    )

                logger.info(
                    f"[template]   '{field_name}' {src_label}: "
                    f"writing {value!r} → {col}{actual_row}"
                )
                tab_data[current_tab].append(
                    {
                        "range": f"'{current_tab}'!{col}{actual_row}",
                        "values": [
                            [value if isinstance(value, (int, float)) else str(value)]
                        ],
                    }
                )

    # ── REGULAR CELL FIELDS (one value per receipt) ──────────────────────────
    if receipt_cells:
        for i, receipt in enumerate(extracted_receipts):
            if i > 0 and i % MAX_ROWS_PER_SHEET == 0:
                overflow_count += 1
                current_tab = f"Overflow {overflow_count}"
                service.spreadsheets().batchUpdate(
                    spreadsheetId=new_sheet_id,
                    body={
                        "requests": [
                            {"addSheet": {"properties": {"title": current_tab}}}
                        ]
                    },
                ).execute()
                tab_data[current_tab] = []
                logger.info(
                    f"Created overflow tab '{current_tab}' "
                    f"for receipts starting at index {i}"
                )

            row_offset = i % MAX_ROWS_PER_SHEET
            other_fields = _build_other_fields(receipt)

            for field_name, (col, base_row) in receipt_cells.items():
                value = receipt.get(field_name)
                source = "receipt"
                if value is None:
                    value = other_fields.get(field_name)
                    source = "other_fields"

                actual_row = base_row + row_offset
                if value is None:
                    logger.debug(
                        f"[template] '{field_name}' receipt[{i}]: "
                        f"NOT FOUND (checked receipt keys and other_fields) — skipped"
                    )
                    continue

                if isinstance(value, list):
                    value = "; ".join(
                        str(it.get("description", it)) if isinstance(it, dict) else str(it)
                        for it in value
                    )

                logger.info(
                    f"[template] '{field_name}' receipt[{i}]: "
                    f"writing {value!r} (from {source}) → {col}{actual_row}"
                )
                tab_data[current_tab].append(
                    {
                        "range": f"'{current_tab}'!{col}{actual_row}",
                        "values": [
                            [value if isinstance(value, (int, float)) else str(value)]
                        ],
                    }
                )

    # Execute one batchUpdate per tab to minimise API round-trips.
    for tab_name, data in tab_data.items():
        if not data:
            continue
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=new_sheet_id,
            body={"valueInputOption": "USER_ENTERED", "data": data},
        ).execute()
        logger.info(f"Wrote {len(data)} cell(s) to tab '{tab_name}'")

    return result["url"]
