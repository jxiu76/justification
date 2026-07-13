from django.db import models
from aipo_app.models import Checklist, ExpenseRequirement

class TemplateMapping(models.Model):
    FORMAT_CHOICES = [
        ("sheet", "Google Sheet"),
        ("doc", "Google Doc"),
    ]

    checklist = models.ForeignKey(
        Checklist, on_delete=models.CASCADE, related_name="template_mappings"
    )
    expense_requirement = models.ForeignKey(
        ExpenseRequirement, on_delete=models.CASCADE, related_name="template_mappings"
    )
    name = models.CharField(max_length=255)
    file_format = models.CharField(max_length=10, choices=FORMAT_CHOICES, default="sheet")
    
    google_sheet_id = models.CharField(max_length=255)
    
    # Made optional because Docs don't have tabs
    sheet_tab_name = models.CharField(max_length=255, blank=True, null=True)
    
    field_mappings = models.JSONField(default=dict, blank=True)
    # [{"key": "requested_by", "name": "Requested By", "type": "text", "custom": false}, ...]
    fields_schema = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def sheet_url(self):
        if self.file_format == 'doc':
            return f"https://docs.google.com/document/d/{self.google_sheet_id}/edit"
        return f"https://docs.google.com/spreadsheets/d/{self.google_sheet_id}/edit"