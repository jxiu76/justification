import json
import re as _re

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from aipo_app.models import Checklist, ExpenseRequirement

from .field_definitions import CELL_TYPES, TEMPLATE_FIELDS
from .models import TemplateMapping
from .sheets import (
    fetch_sheet_preview,
    get_cell_value,
    get_credentials,
    get_sheet_grid_metadata,
    get_sheet_tabs,
    get_sheets_info,
    parse_sheet_id,
)

# MAMA BEA PLS CHECK ADDED STUFF STARTS HERE
from django.urls import reverse


# MAMA BEA PLS CHECK ADDED STUFF ENDS HERE

# ---------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------

def mapping_list(request, checklist_id, expense_requirement_id):
    return redirect(f"/template-mapping/interactive/?checklist_id={checklist_id}&expense_requirement_id={expense_requirement_id}")


# ---------------------------------------------------------------------------
# Create (Standard Flow: Paste URL → Pick Tab → Save)
# ---------------------------------------------------------------------------

def mapping_create(request, checklist_id, expense_requirement_id):
    checklist = get_object_or_404(Checklist, id=checklist_id)
    expense_requirement = get_object_or_404(ExpenseRequirement, id=expense_requirement_id)
    tabs = []
    error = None
    form_data = {}

    if request.method == "POST":
        step = request.POST.get("step", "fetch")
        name = request.POST.get("name", "").strip()
        template_type = request.POST.get("template_type", "")
        file_format = request.POST.get("file_format", "sheet")
        sheet_url = request.POST.get("sheet_url", "").strip()
        
        if "/document/d/" in sheet_url:
            file_format = "doc"
        elif "/spreadsheets/d/" in sheet_url:
            file_format = "sheet"
            
        sheet_id = request.POST.get("sheet_id", "").strip()
        sheet_tab_name = request.POST.get("sheet_tab_name", "").strip()

        form_data = {
            "name": name,
            "file_format": file_format,
            "sheet_url": sheet_url,
            "sheet_id": sheet_id,
            "sheet_tab_name": sheet_tab_name,
        }

        if step == "fetch":
            # Step 1: parse sheet ID and fetch available tabs
            try:
                sheet_id = parse_sheet_id(sheet_url)
                form_data["sheet_id"] = sheet_id

                # Fast-track Google Docs
                if file_format == 'doc':
                    mapping = TemplateMapping.objects.create(
                        checklist=checklist,
                        expense_requirement=expense_requirement,
                        name=name,
                        google_sheet_id=sheet_id,
                        sheet_tab_name="",
                        file_format="doc",
                        field_mappings={},
                    )
                    messages.success(request, f"Google Doc Template '{name}' created! Please map the document tags to the system fields.")
                    return redirect("template_mapping:mapping_fields", mapping_id=mapping.id)
                else:
                    creds = get_credentials(request)
                    tabs = get_sheet_tabs(sheet_id, creds)
            except Exception as exc:
                error = str(exc)

        elif step == "save":
            # Step 2: create the TemplateMapping record (Sheets Only)
            if not name or not sheet_id or not sheet_tab_name:
                error = "All fields are required."
            else:
                mapping = TemplateMapping.objects.create(
                    checklist=checklist,
                    expense_requirement=expense_requirement,
                    name=name,
                    google_sheet_id=sheet_id,
                    sheet_tab_name=sheet_tab_name,
                    file_format="sheet",
                    field_mappings={},
                )
                messages.success(request, f"Template '{name}' created. Now map the fields below.")
                return redirect("template_mapping:mapping_fields", mapping_id=mapping.id)

    return render(request, "template_mapping/create.html", {
        "checklist": checklist,
        "expense_requirement": expense_requirement,
        "tabs": tabs,
        "form_data": form_data,
        "error": error,
        "template_types": [],
    })


# ---------------------------------------------------------------------------
# Field mapping form (cell references)
# ---------------------------------------------------------------------------

def mapping_fields(request, mapping_id):
    mapping = get_object_or_404(TemplateMapping, id=mapping_id)
    fields = []
    existing = mapping.field_mappings

    if request.method == "POST":
        new_mappings = {}
        for field_name, _label, default_type in fields:
            cell = request.POST.get(f"cell_{field_name}", "").strip().upper()
            ftype = request.POST.get(f"type_{field_name}", default_type)
            if ftype not in CELL_TYPES:
                ftype = default_type
            if cell:
                new_mappings[field_name] = {"cell": cell, "type": ftype}

        mapping.field_mappings = new_mappings
        mapping.save(update_fields=["field_mappings", "updated_at"])
        messages.success(request, "Field mappings saved.")
        return redirect("template_mapping:mapping_list", checklist_id=mapping.checklist_id, expense_requirement_id=mapping.expense_requirement_id)

    return render(request, "template_mapping/mapping_form.html", {
        "mapping": mapping,
        "fields": fields,
        "existing": existing,
        "existing_json": json.dumps(existing),
        "cell_types": CELL_TYPES,
    })


# ---------------------------------------------------------------------------
# Edit (name / tab metadata, not cell refs)
# ---------------------------------------------------------------------------

def mapping_edit(request, mapping_id):
    mapping = get_object_or_404(TemplateMapping, id=mapping_id)
    tabs = []
    error = None

    if request.method == "POST":
        step = request.POST.get("step", "fetch")
        name = request.POST.get("name", "").strip()
        sheet_tab_name = request.POST.get("sheet_tab_name", "").strip()
        is_active = request.POST.get("is_active") == "on"

        if step == "fetch_tabs":
            try:
                # Prevent crashing if user tries to fetch tabs on a Doc
                if mapping.file_format == 'doc':
                    error = "Google Docs do not have tabs."
                else:
                    creds = get_credentials(request)
                    tabs = get_sheet_tabs(mapping.google_sheet_id, creds)
            except Exception as exc:
                error = str(exc)
        else:
            mapping.name = name or mapping.name
            mapping.sheet_tab_name = "" if mapping.file_format == 'doc' else (sheet_tab_name or mapping.sheet_tab_name)
            mapping.is_active = is_active
            mapping.save(update_fields=["name", "sheet_tab_name", "is_active", "updated_at"])
            messages.success(request, "Template updated.")
            return redirect("template_mapping:mapping_list", checklist_id=mapping.checklist_id, expense_requirement_id=mapping.expense_requirement_id)

    return render(request, "template_mapping/edit.html", {
        "mapping": mapping,
        "tabs": tabs,
        "error": error,
    })


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------

def mapping_delete(request, mapping_id):
    mapping = get_object_or_404(TemplateMapping, id=mapping_id)
    checklist_id = mapping.checklist_id
    expense_requirement_id = mapping.expense_requirement_id
    if request.method == "POST":
        mapping.delete()
        messages.success(request, "Template deleted.")
    return redirect("template_mapping:mapping_list", checklist_id=checklist_id, expense_requirement_id=expense_requirement_id)


# ---------------------------------------------------------------------------
# JSON API — called by the form-filling generator
# ---------------------------------------------------------------------------

def mapping_json(request, mapping_id):
    mapping = get_object_or_404(TemplateMapping, id=mapping_id, is_active=True)
    return JsonResponse({
        "id": mapping.id,
        "name": mapping.name,
        "file_format": mapping.file_format,
        "google_sheet_id": mapping.google_sheet_id,
        "sheet_tab_name": mapping.sheet_tab_name,
        "field_mappings": mapping.field_mappings,
    })


# ---------------------------------------------------------------------------
# AJAX helpers
# ---------------------------------------------------------------------------

def fetch_tabs_ajax(request):
    """Return tab names for a Google Sheet URL (GET)."""
    sheet_url = request.GET.get("sheet_url", "").strip()
    if not sheet_url:
        return JsonResponse({"error": "sheet_url is required."}, status=400)
    
    if "/document/d/" in sheet_url:
        return JsonResponse({"error": "This is a Google Doc URL. Please change the Document Format to 'Google Doc'."}, status=400)
        
    try:
        sheet_id = parse_sheet_id(sheet_url)
        creds = get_credentials(request)
        tabs = get_sheet_tabs(sheet_id, creds)
        return JsonResponse({"tabs": tabs, "sheet_id": sheet_id})
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=400)


def fetch_column_metadata_view(request):
    """Return column/row pixel metadata for the interactive overlay (GET)."""
    sheet_id = request.GET.get("sheet_id", "").strip()
    tab_name = request.GET.get("tab_name", "").strip()
    if not sheet_id or not tab_name:
        return JsonResponse({"error": "sheet_id and tab_name are required."}, status=400)
    try:
        creds = get_credentials(request)
        metadata = get_sheet_grid_metadata(sheet_id, tab_name, creds)
        return JsonResponse({
            "columns": metadata["columns"],
            "rows": metadata["rows"],
            "mergedRanges": metadata["mergedRanges"],
        })
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=400)


def verify_cell_ajax(request):
    """Return the current value of a cell (GET) — used by the Verify button."""
    sheet_id = request.GET.get("sheet_id", "").strip()
    tab_name = request.GET.get("tab_name", "").strip()
    cell_ref = request.GET.get("cell_ref", "").strip().upper()

    if not sheet_id or not tab_name or not cell_ref:
        return JsonResponse({"error": "sheet_id, tab_name and cell_ref are required."}, status=400)

    try:
        creds = get_credentials(request)
        value = get_cell_value(sheet_id, tab_name, cell_ref, creds)
        return JsonResponse({"value": value, "cell": cell_ref})
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=400)


# ---------------------------------------------------------------------------
# Interactive mapper — visual click-to-assign interface
# ---------------------------------------------------------------------------

def _detect_cell_type(value: str) -> str:
    """Heuristically guess text | date | currency from a cell display value."""
    v = value.strip()
    if _re.match(r"^\d{1,4}[-/]\d{1,2}[-/]\d{2,4}$", v):
        return "date"
    if v and _re.match(r"^[₱$€£¥]?\s*[\d,]+(\.\d{1,4})?$", v):
        return "currency"
    return "text"


def _default_mapping_name(checklist, expense_requirement):
    """ChecklistName_ExpenseType_Requirement — auto-fill only, user can still edit it."""
    return f"{checklist.file_name}_{expense_requirement.expense_type.name}_{expense_requirement.requirement_kind}"


def interactive_mapper_view(request, template_id=None):
    """
    Visual mapper: staff click cells to assign fields instead of typing references.

    GET  -> initial form (URL + template_type + file_format)
    POST step=fetch  -> fetch sheet preview (or fast-track docs)
    POST step=save   -> persist field_mappings to TemplateMapping (for sheets)
    """
    mapping = get_object_or_404(TemplateMapping, id=template_id) if template_id else None

    checklist_id = request.GET.get("checklist_id") or request.POST.get("checklist_id")
    expense_requirement_id = request.GET.get("expense_requirement_id") or request.POST.get("expense_requirement_id")
    checklist = None
    expense_requirement = None
    if checklist_id and expense_requirement_id:
        checklist = get_object_or_404(Checklist, id=int(checklist_id))
        expense_requirement = get_object_or_404(ExpenseRequirement, id=int(expense_requirement_id))
    elif mapping:
        checklist = mapping.checklist
        expense_requirement = mapping.expense_requirement

    # ── GET ──────────────────────────────────────────────────────────────────
    if request.method == "GET":
        return render(request, "template_mapping/interactive_mapper.html", {
            "mapping": mapping,
            "checklist": checklist,
            "expense_requirement": expense_requirement,
            "template_types": [],
            "step": "form",
            "form_data": {
                "sheet_url": mapping.sheet_url if mapping else "",
                "tab_name": mapping.sheet_tab_name if mapping else "",
                "name": mapping.name if mapping else (
                    _default_mapping_name(checklist, expense_requirement) if checklist and expense_requirement else ""
                ),
                "file_format": mapping.file_format if mapping else "sheet",
            },
        })

    # ── POST ─────────────────────────────────────────────────────────────────

    # ── JSON save path (from the new live-edit UI) ───────────────────────────
    if request.content_type and "application/json" in request.content_type:
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON body."}, status=400)

        fields_schema = data.get("fields", [])
        field_mappings_raw = data.get("mappings", {})

        if not field_mappings_raw:
            return JsonResponse({"error": "No fields mapped."}, status=400)

        # Validate cell / range formats
        file_format = data.get("file_format", "sheet").strip()
        if file_format == "sheet":
            _RANGE_RE = _re.compile(r"^[A-Z]+\d+:[A-Z]+\d+$")
            _CELL_RE  = _re.compile(r"^[A-Z]+\d+$")
            for fkey, finfo in field_mappings_raw.items():
                if not isinstance(finfo, dict):
                    continue
                ftype = finfo.get("type", "text")
                if ftype in ("table_column", "table"):
                    rng = finfo.get("range", "")
                    if not rng or not _RANGE_RE.match(rng):
                        return JsonResponse(
                            {"error": f"Invalid range for '{fkey}': '{rng}' (expected e.g. B18:B30)"},
                            status=400,
                        )
                else:
                    cell = finfo.get("cell", "")
                    if cell and not _CELL_RE.match(cell):
                        return JsonResponse(
                            {"error": f"Invalid cell for '{fkey}': '{cell}' (expected e.g. E10)"},
                            status=400,
                        )

        sheet_id      = data.get("sheet_id", "").strip()
        tab_name      = data.get("tab_name", "").strip()
        name          = (data.get("name") or "").strip() or "Untitled Template"
        mapping_id    = data.get("mapping_id")
        json_checklist_id = data.get("checklist_id")
        json_expense_requirement_id = data.get("expense_requirement_id")

        if mapping_id and mapping:
            mapping.field_mappings = field_mappings_raw
            mapping.fields_schema = fields_schema
            mapping.save(update_fields=["field_mappings", "fields_schema", "updated_at"])

            mapping.expense_requirement.is_automatable = "template"
            mapping.expense_requirement.save(update_fields=["is_automatable"])

            redirect_url = reverse(
                "checklist_template_config",
                kwargs={"checklist_id": mapping.checklist_id},
            )

            return JsonResponse({
                "success": True,
                "redirect_url": redirect_url,
            })
        if (checklist and expense_requirement) or (json_checklist_id and json_expense_requirement_id):
            save_checklist = checklist
            save_expense_requirement = expense_requirement
            if not save_checklist and json_checklist_id:
                save_checklist = get_object_or_404(Checklist, id=int(json_checklist_id))
            if not save_expense_requirement and json_expense_requirement_id:
                save_expense_requirement = get_object_or_404(ExpenseRequirement, id=int(json_expense_requirement_id))
            new_mapping = TemplateMapping.objects.create(
                checklist=save_checklist,
                expense_requirement=save_expense_requirement,
                name=name,
                google_sheet_id=sheet_id,
                sheet_tab_name=tab_name,
                file_format=file_format,
                field_mappings=field_mappings_raw,
                fields_schema=fields_schema,
            )
            # MAMA BEA PLS CHECK ADDED STUFF STARTS HERE
            save_expense_requirement.is_automatable = "template"
            save_expense_requirement.save(update_fields=["is_automatable"])
            redirect_url = reverse("checklist_template_config", kwargs={"checklist_id": save_checklist.id})
            # from django.urls import reverse
            # redirect_url = reverse(
            #     "template_mapping:mapping_list",
            #     kwargs={"checklist_id": save_checklist.id, "expense_requirement_id": save_expense_requirement.id},
            # )
            # MAMA BEA PLS CHECK ADDED STUFF ENDS HERE
            return JsonResponse({"success": True, "redirect_url": redirect_url, "template_id": new_mapping.id})

        return JsonResponse({"error": "Could not save: no checklist or expense requirement found."}, status=400)

    # ── Form-encoded POST (step=fetch) ───────────────────────────────────────
    step = request.POST.get("step", "fetch")

    if step == "fetch":
        sheet_url = request.POST.get("sheet_url", "").strip()
        template_type = request.POST.get("template_type", "").strip()
        tab_name = request.POST.get("tab_name", "").strip()
        name = request.POST.get("name", "").strip()
        file_format = request.POST.get("file_format", "sheet")

        if "/document/d/" in sheet_url:
            file_format = "doc"
        elif "/spreadsheets/d/" in sheet_url:
            file_format = "sheet"

        try:
            sheet_id = parse_sheet_id(sheet_url)
            creds = get_credentials(request)

            if file_format == "doc":
                from .sheets import fetch_doc_tags
                preview_tags = fetch_doc_tags(sheet_id, creds)
                tabs = []
                tab_name = ""
                tab_gid = 0
                grid_metadata = {}
                sheet_preview = {"rows": [], "columns": [], "mergedRanges": []}
            else:
                tabs = get_sheet_tabs(sheet_id, creds)
                if not tab_name:
                    tab_name = tabs[0] if tabs else ""

                from googleapiclient.discovery import build
                service = build("sheets", "v4", credentials=creds)
                spreadsheet = service.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties").execute()
                sheets_info = [s["properties"] for s in spreadsheet.get("sheets", [])]
                tab_gid = next((s["sheetId"] for s in sheets_info if s["title"] == tab_name), 0)

                from .sheets import get_sheet_grid_metadata, fetch_sheet_preview
                grid_metadata = get_sheet_grid_metadata(sheet_id, tab_name, creds) if tab_name else {}
                sheet_preview = (
                    fetch_sheet_preview(sheet_id, tab_name, creds, _grid=grid_metadata)
                    if tab_name else {"rows": [], "columns": [], "mergedRanges": []}
                )
                preview_tags = []
        except Exception as exc:
            msg = str(exc)
            if any(kw in msg.lower() for kw in ("token", "credentials", "no such file", "pickle")):
                msg = (
                    "Your Google account is not linked or the token has expired. "
                    "Please reconnect your Google account in account settings."
                )
            return render(request, "template_mapping/interactive_mapper.html", {
                "mapping": mapping,
                "checklist": checklist,
                "expense_requirement": expense_requirement,
                "template_types": [],
                "step": "form",
                "error": msg,
                "form_data": {
                    "sheet_url": sheet_url,
                    "tab_name": tab_name,
                    "name": name,
                    "file_format": file_format,
                },
            })

        fields = TEMPLATE_FIELDS.get(template_type, [])
        existing_mappings = mapping.field_mappings if mapping else {}

        # Build suggested_fields in the JS-native fields_list format.
        # If editing and fields_schema exists, use it; otherwise build from static definitions.
        if mapping and mapping.fields_schema:
            suggested_fields = mapping.fields_schema
        elif file_format == "doc":
            suggested_fields = []
            for t in preview_tags:
                clean_name = t.strip("[]{}")
                clean_key = _re.sub(r'[^a-zA-Z0-9]', '_', clean_name).lower()
                clean_key = _re.sub(r'_+', '_', clean_key).strip('_') or "tag"
                suggested_fields.append({"key": clean_key, "name": clean_name, "type": "text", "custom": True})
                existing_mappings[clean_key] = {"cell": t, "type": "text"}
        else:
            suggested_fields = [
                {"key": f[0], "name": f[1], "type": f[2], "custom": False}
                for f in fields
            ]

        return render(request, "template_mapping/interactive_mapper.html", {
            "mapping": mapping,
            "checklist": checklist,
            "expense_requirement": expense_requirement,
            "template_types": [],
            "step": "preview",
            "sheet_url": sheet_url,
            "sheet_id": sheet_id,
            "tab_gid": tab_gid,
            "tabs": tabs,
            "tab_name": tab_name,
            "name": name,
            "file_format": file_format,
            "preview_tags": preview_tags,
            "fields": fields,
            "fields_json": json.dumps([
                {"name": f[0], "label": f[1], "default_type": f[2]} for f in fields
            ]),
            "suggested_fields_json": json.dumps(suggested_fields),
            "grid_metadata_json": json.dumps(grid_metadata),
            "sheet_preview_json": json.dumps(sheet_preview),
            "existing_json": json.dumps(existing_mappings),
        })

    return render(request, "template_mapping/interactive_mapper.html", {
        "mapping": mapping,
        "checklist": checklist,
        "expense_requirement": expense_requirement,
        "template_types": [],
        "step": "form",
    })