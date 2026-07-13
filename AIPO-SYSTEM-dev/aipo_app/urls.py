"""
URL configuration for aipo_system project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import include, path
from . import views
from .views_test_extraction import test_extraction # Is this from template_mapping app?

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('', views.home, name='home'),
    path('attendance/', views.attendance_processor, name='attendance_processor'),
    path('upload-gemini/', views.upload_gemini, name='upload_gemini'),
    path('upload-ollama/', views.upload_ollama, name='upload_ollama'),
    path('api/attendance-progress/', views.attendance_progress_api, name='attendance_progress_api'),
 
    path('checklists/', views.checklist_manager, name='checklist_manager'),
    path('checklist/<int:checklist_id>/auto_list', views.checklist_edit_list, name='checklist_edit_list'),
    path('checklist/<int:checklist_id>/delete', views.delete_checklist, name='delete_checklist'),
    path('checklist/<int:checklist_id>', views.checklist_template_config, name='checklist_template_config'),
    path('checklist/<int:checklist_id>/delete', views.delete_checklist, name='delete_checklist'),

    # Gonna be honest for these two...they feel like they should be in the template_mapping app...
    path('projects/<int:project_id>/templates/', views.project_template_select, name='project_template_select'), # Assuming this involves template mapping, maybe this might be deprecated...since I don't think we have this page anymore
    # Considering planned wireframe and recommended model changes, replacing above would likely be: path('checklist/<int:checklist_id>/expense_requirement/<int:e_requirement_id>/template-maker/', views.e_requirement_template_select, name='e_requirement_template_select'),
    path('projects/<int:project_id>/templates/<int:template_id>/fill/', views.project_template_fill, name='project_template_fill'), 
    # Assuming above path involves template mapping... also considering planned wireframe and recommended model changes, replacing above would likely be the two comments below: 
    # path('checklist/<int:checklist_id>/expense_requirement/<int:e_requirement_id>/template-maker/doc-filler', views.e_requirement_doc_template_filler, name='e_requirement_doc_template_filler'),
    # path('checklist/<int:checklist_id>/expense_requirement/<int:e_requirement_id>/template-maker/sheet-filler', views.e_requirement_sheet_template_filler, name='e_requirement_sheet_template_filler'),

    path('project/<int:project_id>/', views.project_view, name='project_view'),
    path('project/<int:project_id>/ending', views.end_project_today, name='end_project_today'),
    path('project/<int:project_id>/delete', views.delete_project, name='delete_project'),
    path('project/<int:project_id>/reporting_period/<int:rp_id>/delete', views.delete_reporting_period, name='delete_reporting_period'),
    path('project/<int:project_id>/reporting_period/<int:rp_id>/project_expense/<int:p_expense_id>/delete', views.delete_project_expense, name='delete_project_expense'),
    # path('project/<int:project_id>/sync-files/', views.sync_project_files, name='sync_project_files'), Deprecated? Deprecated
    path('project-files/<int:file_id>/update-category/', views.update_file_category, name='update_file_category'), # Deprecated? Or will it be used?

    path('project/<int:project_id>/expenses/<p_expense_id>', views.expense_view, name="expense_view"),
    path('project/<int:project_id>/expenses/<int:p_expense_id>/file/<int:file_id>/delete', views.delete_project_file, name="delete_project_file"),
 
    # TEMPORARY — remove before production...wait where'd test_extraction come from...an import from view_test_extraction?...
    path('test/extract/', test_extraction, name='test_extraction'),

    path('project/<int:project_id>/expenses/<int:p_expense_id>/pf/<int:pef_id>/', views.documents_batch_process, name='documents_batch_process'),
    path('project/<int:project_id>/expenses/<int:p_expense_id>/pf/<int:pef_id>/preview/', views.documents_batch_preview, name='documents_batch_preview'),
    path('api/extraction-progress/', views.extraction_progress_api, name='extraction_progress_api'),
    path('api/checklist/<int:checklist_id>/progress/', views.checklist_progress_api, name='checklist_progress_api'),

    path('appearance/', views.appearance_form, name='appearance_form'),
    path('appearance/submit/', views.appearance_submit, name='appearance_submit'),

    # MAMA BEA PLS CHECK ADDED STUFF STARTS HERE
    path('requirements/<int:requirement_id>/upload/', views.set_requirement_upload, name='set_requirement_upload'),
    # MAMA BEA PLS CHECK ADDED STUFF ENDS HERE
]