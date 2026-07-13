from django.contrib import admin
from .models import Checklist, Project, ReportingPeriod, ProjectExpense, ProjectFile, ExpenseType, ExpenseRequirement

@admin.register(Checklist)
class ChecklistAdmin(admin.ModelAdmin):
    list_display = ['file_name','file_link','updated_date']
    search_fields = ['file_name']

@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ['name','leader','date_created','date_updated']
    search_fields = ['name']

@admin.register(ReportingPeriod)
class ReportingPeriodAdmin(admin.ModelAdmin):
    list_display = ['project__name','name','beginning_date','end_date']
    search_fields = ['project__name']

@admin.register(ProjectExpense)
class ProjectExpenseAdmin(admin.ModelAdmin):
    list_display = ['name','reporting_period__project__name']
    search_fields = ['reporting_period__project__name']

@admin.register(ProjectFile)
class ProjectFileAdmin(admin.ModelAdmin):
    list_display = ['file_name','expense_requirement__requirement_kind','expense_requirement__expense_type__name']
    search_fields = ['file_name','expense_requirement__requirement_kind']

@admin.register(ExpenseType)
class ExpenseTypeAdmin(admin.ModelAdmin):
    list_display = ['name','checklist__file_name']
    search_fields = ['checklist__file_name']

@admin.register(ExpenseRequirement)
class ExpenseRequirementAdmin(admin.ModelAdmin):
    list_display = ['requirement_kind','expense_type__name','expense_type__checklist__file_name']
    search_fields = ['expense_type__checklist__file_name','expense_type__name']