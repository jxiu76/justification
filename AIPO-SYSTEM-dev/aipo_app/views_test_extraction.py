# TEMPORARY — extraction sandbox. Remove before production.
# Route: /test/extract/

from django.shortcuts import render, get_object_or_404

from template_mapping.models import TemplateMapping
from .receipt_extractor import extract_receipt_data


def test_extraction(request):
    all_templates = TemplateMapping.objects.filter(is_active=True).select_related("project").order_by("name")

    if request.method != "POST":
        return render(request, "aipo_app/test_extraction.html", {"all_templates": all_templates})

    image_file = request.FILES.get("receipt_image")
    template_id = request.POST.get("template_id", "").strip()

    if not image_file:
        return render(request, "aipo_app/test_extraction.html", {
            "all_templates": all_templates,
            "error": "No file uploaded.",
        })

    try:
        raw_data, extractor_used = extract_receipt_data(image_file)
    except Exception as exc:
        return render(request, "aipo_app/test_extraction.html", {
            "all_templates": all_templates,
            "error": f"Extraction failed: {exc}",
        })

    mapping = None
    rows = []
    unmapped_gemini_keys = []

    if template_id:
        mapping = get_object_or_404(TemplateMapping, id=template_id)
        field_mappings = mapping.field_mappings or {}

        # Rows for every field the template defines
        for field_name, cell_info in field_mappings.items():
            destination = cell_info.get("cell", "") if isinstance(cell_info, dict) else str(cell_info)
            field_type = cell_info.get("type", "") if isinstance(cell_info, dict) else ""
            raw_value = raw_data.get(field_name)
            rows.append({
                "field_name": field_name,
                "destination": destination,
                "field_type": field_type,
                "raw_value": raw_value,
                "matched": raw_value is not None,
            })

        # Gemini keys that don't appear in the mapping at all
        unmapped_gemini_keys = [
            {"key": k, "value": v}
            for k, v in raw_data.items()
            if k not in field_mappings
        ]
    else:
        # No template selected — just show raw Gemini output
        rows = [
            {"field_name": k, "destination": "—", "field_type": "", "raw_value": v, "matched": None}
            for k, v in raw_data.items()
        ]

    return render(request, "aipo_app/test_extraction.html", {
        "all_templates": all_templates,
        "selected_template_id": template_id,
        "mapping": mapping,
        "extractor_used": extractor_used,
        "rows": rows,
        "unmapped_gemini_keys": unmapped_gemini_keys,
        "raw_data": raw_data,
    })