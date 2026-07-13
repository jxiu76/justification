from django.contrib import admin
from .models import TemplateMapping


@admin.register(TemplateMapping)
class TemplateMappingAdmin(admin.ModelAdmin):
    list_display = ("name", "file_format", "checklist", "expense_requirement", "sheet_tab_name", "is_active", "updated_at")
    list_filter = ("file_format", "is_active", "checklist")
    search_fields = ("name", "google_sheet_id")
    readonly_fields = ("created_at", "updated_at")
