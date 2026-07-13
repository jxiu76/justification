from django.urls import path
from . import views

app_name = "template_mapping"

urlpatterns = [
    # Checklist + ExpenseRequirement-scoped list & create
    path("checklist/<int:checklist_id>/er/<int:expense_requirement_id>/",        views.mapping_list,   name="mapping_list"),
    path("checklist/<int:checklist_id>/er/<int:expense_requirement_id>/create/", views.mapping_create, name="mapping_create"),

    # Per-mapping actions
    path("<int:mapping_id>/fields/", views.mapping_fields, name="mapping_fields"),
    path("<int:mapping_id>/edit/",   views.mapping_edit,   name="mapping_edit"),
    path("<int:mapping_id>/delete/", views.mapping_delete, name="mapping_delete"),
    path("<int:mapping_id>/json/",   views.mapping_json,   name="mapping_json"),

    # Interactive visual mapper
    path("interactive/",                      views.interactive_mapper_view, name="interactive_mapper"),
    path("<int:template_id>/interactive/",    views.interactive_mapper_view, name="interactive_mapper_edit"),

    # AJAX helpers
    path("api/fetch-tabs/",             views.fetch_tabs_ajax,             name="fetch_tabs_ajax"),
    path("api/verify-cell/",            views.verify_cell_ajax,            name="verify_cell_ajax"),
    path("api/fetch-column-metadata/",  views.fetch_column_metadata_view,  name="fetch_column_metadata"),
]
