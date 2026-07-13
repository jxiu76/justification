# Each entry: (field_name, human_label, default_cell_type)
# cell_type must be one of: text, date, currency, table, table_column
# table_column: two-click range selection (e.g. B18:B30) for multi-row columns.

TEMPLATE_FIELDS = {
    "reimbursement": [
        ("requested_by",         "Requested By",           "text"),
        ("form_date",            "Form Date",               "date"),
        ("purpose",              "Purpose",                 "text"),
        ("project_name",         "Project Name",            "text"),
        # Table columns — each maps to a column range (e.g. B18:B30)
        ("item_date",            "Item Date",               "table_column"),
        ("item_description",     "Item Description",        "table_column"),
        ("item_reference",       "Item Reference No.",      "table_column"),
        ("item_amount",          "Item Amount",             "table_column"),
        # Signature / summary cells
        ("prepared_by_name",     "Prepared By (Name)",      "text"),
        ("prepared_by_position", "Prepared By (Position)",  "text"),
        ("approved_by_name",     "Approved By",             "text"),
        ("total_amount",         "Total Amount",            "currency"),
    ],
    "attendance": [
        ("employee_name",  "Employee Name",                     "text"),
        ("position",       "Position",                          "text"),
        ("period_start",   "Period Start",                      "date"),
        ("period_end",     "Period End",                        "date"),
        ("month_year",     "Month / Year",                      "text"),
        ("rows_start",     "Attendance Rows (first data cell)", "table"),
    ],
    "purchase_order": [
        ("po_number",     "PO Number",               "text"),
        ("po_date",       "PO Date",                 "date"),
        ("requested_by",  "Requested By",            "text"),
        ("supplier_name", "Supplier Name",           "text"),
        ("approved_by",   "Approved By",             "text"),
        ("rows_start",    "Item Rows (first cell)",  "table"),
    ],
    "certificate_appearance": [
        ("full_names",     "Full Names (List)",      "text"),
        ("venue",          "Venue",                  "text"),
        ("event_duration", "Event Duration",         "text"),
        ("event_title",    "Event Title",            "text"),
        ("even_titles",    "Even Titles (if many)",  "text"),
    ],
}

CELL_TYPES = ["text", "date", "currency", "table", "table_column"]
