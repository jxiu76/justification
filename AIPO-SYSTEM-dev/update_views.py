import sys

with open('template_mapping/views.py', 'r', encoding='utf-8') as f:
    content = f.read()

new_view = """def interactive_mapper_view(request, template_id=None):
    \"\"\"
    Visual mapper: staff click cells to assign fields instead of typing references.

    GET  -> initial form (URL + template_type + file_format)
    POST step=fetch  -> fetch sheet preview (or fast-track docs)
    POST step=save   -> persist field_mappings to TemplateMapping (for sheets)
    \"\"\"
    mapping = get_object_or_404(TemplateMapping, id=template_id) if template_id else None

    project_id = request.GET.get(\"project_id\") or request.POST.get(\"project_id\")
    project = None
    if project_id:
        project = get_object_or_404(Project, id=int(project_id))
    elif mapping:
        project = mapping.project

    # -- GET ------------------------------------------------------------------
    if request.method == \"GET\":
        return render(request, \"template_mapping/interactive_mapper.html\", {
            \"mapping\": mapping,
            \"project\": project,
            \"template_types\": TemplateMapping.TEMPLATE_TYPE_CHOICES,
            \"step\": \"form\",
            \"form_data\": {
                \"sheet_url\": mapping.sheet_url if mapping else \"\",
                \"template_type\": mapping.template_type if mapping else \"\",
                \"tab_name\": mapping.sheet_tab_name if mapping else \"\",
                \"name\": mapping.name if mapping else \"\",
                \"file_format\": mapping.file_format if mapping else \"sheet\",
            },
        })

    # -- POST -----------------------------------------------------------------

    # -- JSON save path (from the new live-edit UI) ---------------------------
    if request.content_type and \"application/json\" in request.content_type:
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({\"error\": \"Invalid JSON body.\"}, status=400)

        fields_schema = data.get(\"fields\", [])
        field_mappings_raw = data.get(\"mappings\", {})

        if not field_mappings_raw:
            return JsonResponse({\"error\": \"No fields mapped.\"}, status=400)

        # Validate cell / range formats for sheets
        file_format = data.get(\"file_format\", \"sheet\").strip()
        if file_format == \"sheet\":
            _RANGE_RE = _re.compile(r\"^[A-Z]+\d+:[A-Z]+\d+$\")
            _CELL_RE  = _re.compile(r\"^[A-Z]+\d+$\")
            for fkey, finfo in field_mappings_raw.items():
                if not isinstance(finfo, dict):
                    continue
                ftype = finfo.get(\"type\", \"text\")
                if ftype in (\"table_column\", \"table\"):
                    rng = finfo.get(\"range\", \"\")
                    if not rng or not _RANGE_RE.match(rng):
                        return JsonResponse(
                            {\"error\": f\"Invalid range for '{fkey}': '{rng}' (expected e.g. B18:B30)\"},
                            status=400,
                        )
                else:
                    cell = finfo.get(\"cell\", \"\")
                    if cell and not _CELL_RE.match(cell):
                        return JsonResponse(
                            {\"error\": f\"Invalid cell for '{fkey}': '{cell}' (expected e.g. E10)\"},
                            status=400,
                        )

        sheet_id      = data.get(\"sheet_id\", \"\").strip()
        tab_name      = data.get(\"tab_name\", \"\").strip()
        template_type = data.get(\"template_type\", \"\").strip()
        name          = (data.get(\"name\") or \"\").strip() or (
            template_type.replace(\"_\", \" \").title() + \" Template\"
        )
        mapping_id    = data.get(\"mapping_id\")
        json_project_id = data.get(\"project_id\")

        if mapping_id and mapping:
            # Edit existing mapping
            mapping.field_mappings = field_mappings_raw
            mapping.fields_schema  = fields_schema
            mapping.save(update_fields=[\"field_mappings\", \"fields_schema\", \"updated_at\"])
            from django.urls import reverse
            redirect_url = reverse(
                \"template_mapping:mapping_list\", kwargs={\"project_id\": mapping.project_id}
            )
            return JsonResponse({\"success\": True, \"redirect_url\": redirect_url})

        if project or json_project_id:
            save_project = project
            if not save_project and json_project_id:
                save_project = get_object_or_404(Project, id=int(json_project_id))
            new_mapping = TemplateMapping.objects.create(
                project=save_project,
                name=name,
                template_type=template_type,
                google_sheet_id=sheet_id,
                sheet_tab_name=tab_name,
                file_format=file_format,
                field_mappings=field_mappings_raw,
                fields_schema=fields_schema,
            )
            from django.urls import reverse
            redirect_url = reverse(
                \"template_mapping:mapping_list\", kwargs={\"project_id\": save_project.id}
            )
            return JsonResponse({\"success\": True, \"redirect_url\": redirect_url, \"template_id\": new_mapping.id})

        return JsonResponse({\"error\": \"Could not save: no project found.\"}, status=400)

    # -- Form-encoded POST (step=fetch) ---------------------------------------
    step = request.POST.get(\"step\", \"fetch\")

    if step == \"fetch\":
        sheet_url = request.POST.get(\"sheet_url\", \"\").strip()
        template_type = request.POST.get(\"template_type\", \"\").strip()
        tab_name = request.POST.get(\"tab_name\", \"\").strip()
        name = request.POST.get(\"name\", \"\").strip()
        file_format = request.POST.get(\"file_format\", \"sheet\")

        if \"/document/d/\" in sheet_url:
            file_format = \"doc\"
        elif \"/spreadsheets/d/\" in sheet_url:
            file_format = \"sheet\"

        try:
            sheet_id = parse_sheet_id(sheet_url)
            creds = get_credentials(request)
            
            if file_format == \"doc\":
                from .sheets import fetch_doc_tags
                preview_tags = fetch_doc_tags(sheet_id, creds)
                tabs = []
                tab_name = \"\"
                tab_gid = 0
                grid_metadata = {}
                sheet_preview = {\"rows\": [], \"columns\": [], \"mergedRanges\": []}
            else:
                tabs = get_sheet_tabs(sheet_id, creds)
                if not tab_name:
                    tab_name = tabs[0] if tabs else \"\"
                
                # We need sheets_info to get tab_gid. Actually let's just get it safely
                from googleapiclient.discovery import build
                service = build(\"sheets\", \"v4\", credentials=creds)
                spreadsheet = service.spreadsheets().get(spreadsheetId=sheet_id, fields=\"sheets.properties\").execute()
                sheets_info = [s[\"properties\"] for s in spreadsheet.get(\"sheets\", [])]
                tab_gid = next((s[\"sheetId\"] for s in sheets_info if s[\"title\"] == tab_name), 0)
                
                from .sheets import get_sheet_grid_metadata, fetch_sheet_preview
                grid_metadata = get_sheet_grid_metadata(sheet_id, tab_name, creds) if tab_name else {}
                sheet_preview = (
                    fetch_sheet_preview(sheet_id, tab_name, creds, _grid=grid_metadata)
                    if tab_name else {\"rows\": [], \"columns\": [], \"mergedRanges\": []}
                )
                preview_tags = []

        except Exception as exc:
            msg = str(exc)
            if any(kw in msg.lower() for kw in (\"token\", \"credentials\", \"no such file\", \"pickle\")):
                msg = (
                    \"Your Google account is not linked or the token has expired. \"
                    \"Please reconnect your Google account in account settings.\"
                )
            return render(request, \"template_mapping/interactive_mapper.html\", {
                \"mapping\": mapping,
                \"project\": project,
                \"template_types\": TemplateMapping.TEMPLATE_TYPE_CHOICES,
                \"step\": \"form\",
                \"error\": msg,
                \"form_data\": {
                    \"sheet_url\": sheet_url,
                    \"template_type\": template_type,
                    \"tab_name\": tab_name,
                    \"name\": name,
                    \"file_format\": file_format,
                },
            })

        fields = TEMPLATE_FIELDS.get(template_type, [])
        existing_mappings = mapping.field_mappings if mapping else {}

        # Build suggested_fields in the JS-native fields_list format.
        # If editing and fields_schema exists, use it; otherwise build from static definitions.
        if mapping and mapping.fields_schema:
            suggested_fields = mapping.fields_schema
        else:
            suggested_fields = [
                {\"key\": f[0], \"name\": f[1], \"type\": f[2], \"custom\": False}
                for f in fields
            ]

        return render(request, \"template_mapping/interactive_mapper.html\", {
            \"mapping\": mapping,
            \"project\": project,
            \"template_types\": TemplateMapping.TEMPLATE_TYPE_CHOICES,
            \"step\": \"preview\",
            \"sheet_url\": sheet_url,
            \"sheet_id\": sheet_id,
            \"tab_gid\": tab_gid,
            \"template_type\": template_type,
            \"tabs\": tabs,
            \"tab_name\": tab_name,
            \"name\": name,
            \"file_format\": file_format,
            
            # Legacy variables for docs preview tag renderer
            \"preview_tags\": preview_tags,
            
            \"fields\": fields,
            \"fields_json\": json.dumps([
                {\"name\": f[0], \"label\": f[1], \"default_type\": f[2]} for f in fields
            ]),
            \"suggested_fields_json\": json.dumps(suggested_fields),
            \"grid_metadata_json\": json.dumps(grid_metadata),
            \"sheet_preview_json\": json.dumps(sheet_preview),
            \"existing_json\": json.dumps(existing_mappings),
        })

    return render(request, \"template_mapping/interactive_mapper.html\", {
        \"mapping\": mapping,
        \"project\": project,
        \"template_types\": TemplateMapping.TEMPLATE_TYPE_CHOICES,
        \"step\": \"form\",
    })
"""

start_idx = content.find(\"def interactive_mapper_view(\")
if start_idx == -1:
    print(\"Could not find def interactive_mapper_view\")
    sys.exit(1)

# Find the end of interactive_mapper_view (the end of the file or the start of the next def)
# There is no next def since it's the last one, so we can just replace everything from start_idx
content = content[:start_idx] + new_view

with open('template_mapping/views.py', 'w', encoding='utf-8') as f:
    f.write(content)
print(\"Updated views.py\")
