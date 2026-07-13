---
name: project-context
description: AIPO-SYSTEM Django project purpose, app structure, auth setup, and credential pattern
metadata:
  type: project
---

AIPO-SYSTEM is a Django 5.2 project that helps AIPO staff automate document form-filling (reimbursement forms, attendance, purchase orders). Core app is `aipo_app`; a new `template_mapping` app was scaffolded on the `template-mapping-system` branch.

**Why:** Staff need to link Google Sheet templates and define cell-to-field mappings so the system can fill forms automatically without hardcoded coordinates.

**Credential pattern:** Existing code uses `credentials/token.pickle` (shared service account style). The `template_mapping` app adds `get_credentials(request)` in `sheets.py` that tries allauth `SocialToken` first, falls back to the pickle file. Users must re-authenticate after scope addition.

**Google OAuth scopes added to settings.py** (required for Sheets+Drive API):
- `https://www.googleapis.com/auth/spreadsheets`
- `https://www.googleapis.com/auth/drive`

**Key files:**
- `template_mapping/models.py` — `TemplateMapping` model (FK to `aipo_app.Project`)
- `template_mapping/sheets.py` — `get_credentials`, `parse_sheet_id`, `get_sheet_tabs`, `get_cell_value`, `duplicate_sheet`
- `template_mapping/utils.py` — `write_to_sheet(mapping, data, credentials)` — duplicates sheet then batch-writes cells
- `template_mapping/field_definitions.py` — `TEMPLATE_FIELDS` dict defining per-type fields
- `template_mapping/views.py` — list, create (2-step), mapping_fields, edit, delete, JSON API, AJAX helpers
- URLs mounted at `/template-mapping/` with namespace `template_mapping`

**How to apply:** Always use `mapping.field_mappings` at runtime for cell coordinates — never hardcode.
