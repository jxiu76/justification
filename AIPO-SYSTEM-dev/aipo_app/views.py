import json
import os
import re
import threading
import time
import magic # requires pip installing python-magic, python-magic-bin, and libmagic
from io import BytesIO # NEW
from datetime import datetime

from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.sessions.backends.db import SessionStore
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.core.exceptions import ValidationError
from django.db.models import Q

from .models import Checklist, Project, ReportingPeriod, ProjectExpense, ExpenseType, ExpenseRequirement, ProjectFile
from .forms import CreateChecklist, CreateProject, EditProject, CreateReportingPeriod, EditReportingPeriod, CreateProjectExpense, EditProjectExpense

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload # NEW
from services.template_application import apply_multiple_to_template
from services.extraction import batch_extract_from_pdfs, extract_from_single_pdf

from .gemini_attendance_processor import process_attendance, process_attendance_to_sheet
from .ollama_attendance_processor import process_attendance_ollama # Might delete (Y/N)
from .google_drive_exporter import upload_workbook_to_google_sheet, get_drive_service, extract_folder_id
from .google_drive_reader import get_drive_files, categorize_file
from .checklist_extractor import extract_expenses_and_requirements, get_sheet_data

from template_mapping.models import TemplateMapping
from template_mapping.sheets import get_credentials, write_to_doc

# MAMA BEA PLS CHECK ADDED STUFF STARTS HERE
from django.utils.html import escape
from django.views.decorators.http import require_POST

@require_POST
def set_requirement_upload(request, requirement_id):
    er = get_object_or_404(ExpenseRequirement, id=requirement_id)

    er.template_mappings.all().delete()

    er.is_automatable = "upload"
    er.save(update_fields=["is_automatable"])

    return JsonResponse({"ok": True})

# (Maica) MAMA BEA PLS CHECK ADDED STUFF ENDS HERE

PROJECTS_PARENT_FOLDER = "10wuWi1rHRiuGYBtW9tEZc9XWz3wfniqb" # Involved with PR10 merge conflict. Harmless and is intended to exist in this version

def login_view(request):
    if request.user.is_authenticated:
        return redirect('home')
    return render(request, 'aipo_app/login.html')

def logout_view(request):
    logout(request)
    return redirect("login")

def _extract_checklist_to_session(session_key, checklist_id, file_link, api_key):
    from django.contrib.sessions.backends.db import SessionStore
    from django.db import connection
    from aipo_app.checklist_extractor import get_sheet_data, extract_expenses_and_requirements

    session = SessionStore(session_key=session_key)
    prog_key = f"checklist_progress_{checklist_id}"

    def _set(pct, msg=""):
        session[prog_key] = {"progress": pct, "status": "processing", "message": msg}
        session.save()

    try:
        _set(10, "Fetching sheet data...")
        get_sheet_data(file_link)

        _set(40, "Running AI extraction...")
        result = extract_expenses_and_requirements(file_link=file_link, api_key=api_key)

        _set(90, "Saving results...")
        checklist = Checklist.objects.get(pk=checklist_id)
        checklist.extracted_text = f"!START!\n{result}\n!END!"
        checklist.save()

        session[prog_key] = {"progress": 100, "status": "done", "message": ""}
        session.save()
    except Exception as e:
        session[prog_key] = {"progress": 0, "status": "failed", "message": str(e)[:300]}
        session.save()
    finally:
        connection.close()


def checklist_progress_api(request, checklist_id):
    prog_key = f"checklist_progress_{checklist_id}"
    data = request.session.get(prog_key, {"progress": 0, "status": "unknown", "message": ""})
    return JsonResponse(data)

# MAMA BEA PLS CHECK ADDED STUFF STARTS HERE
# Swap the drive link ID for drive link, of which we get ID through that instead.
def checklist_manager(request):
    checklists = Checklist.objects.all().order_by('-updated_date')
    project_form = CreateProject()
    checklist_form = CreateChecklist()
    checklist_error = None

    # Filtering the checklists
    search_name = request.GET.get("search_name", "")
    from_date = request.GET.get("from_date", "")
    to_date = request.GET.get("to_date", "")

    if search_name:
        checklists = checklists.filter(file_name__icontains=search_name)

    if from_date:
        checklists = checklists.filter(updated_date__date__gte=from_date)

    if to_date:
        checklists = checklists.filter(updated_date__date__lte=to_date)

    if request.method == "POST":
        form_type = request.POST.get('form_type')

        if form_type == "project":
            project_form = CreateProject(request.POST)
            if project_form.is_valid():
                project = project_form.save(commit=False)
                if request.POST.get("end_date"):
                    project.end_date = request.POST.get("end_date")
                if project.end_date and timezone.now().date() >= project.end_date:
                    project.status = 'ended'
                else:
                    project.status = 'ongoing'
                project.save()
                messages.success(request, "Project Created")
                return redirect('project_view', project_id=project.pk)
            else:
                messages.error(request, "An Error Occurred...")

        elif form_type == "checklist":
            checklist_form = CreateChecklist(request.POST)
            if checklist_form.is_valid():
                file_link = checklist_form.cleaned_data['file_link']
                if checklist_form.cleaned_data['file_link'][0:39] == "https://docs.google.com/spreadsheets/d/":

                    file_link = checklist_form.cleaned_data['file_link'][39:] # gets everything beyond the common https://docs.google.com/spreadsheets/d/
                    file_link = file_link[0:file_link.find('/')]

                    try:
                        drive_service = get_drive_service()
                        # IMPORTANT NOTICE, ACTIVATE THE API IN YOUR GOOGLE CLOUD CONSOLE OR ELSE IT WILL DIE
                        file_metadata = drive_service.files().get(
                            fileId=file_link,
                            fields="name, mimeType, trashed"
                        ).execute()

                        is_gsheet = file_metadata.get('mimeType') == 'application/vnd.google-apps.spreadsheet' or 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' # Google Sheets file or just excel spreadsheet
                        is_trashed = file_metadata.get('trashed', False) # Can't be in the trash now

                        if not is_gsheet or is_trashed:
                            checklist_error = "File is not a Google Sheet file, or is in the trash, please try again."
                        else:
                            print('SUCCESSLY FOUND FILE. CHECKING FOR DUPLICATES')

                            fetched_name = file_metadata.get('name')
                            no_of_same_checklists = Checklist.objects.filter(file_link=file_link).count()

                            if no_of_same_checklists > 0:
                                print("Checklist already exists in the system.")
                                checklist_error = "Checklist already exists in the system."
                            else:
                                print("All set, adding checklist...")
                                checklist = Checklist.objects.create(
                                    file_name=fetched_name,
                                    updated_date=checklist_form.cleaned_data['updated_date'],
                                    file_link=file_link,
                                    extracted_text=None
                                )
                                messages.success(request, "Checklist Created")

                                prog_key = f"checklist_progress_{checklist.pk}"
                                request.session[prog_key] = {"progress": 0, "status": "processing", "message": "Starting..."}
                                request.session.save()

                                thread = threading.Thread(
                                    target=_extract_checklist_to_session,
                                    args=(request.session.session_key, checklist.pk, checklist.file_link, os.getenv('GEMINI_API_KEY')),
                                    daemon=True,
                                )
                                thread.start()

                                return render(request, "aipo_app/checklist_processing.html", {
                                    "checklist_id": checklist.pk,
                                    "file_name": checklist.file_name,
                                })

                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            print(error)
                            checklist_error = "ERROR 404. Insert some other folder link"
                        else:
                            print(f'{error.resp.status}')
                            checklist_error = f"Something went wrong with the API {error.resp.status}"

                else:
                    print("Whole link please (http://docs.google.com/spreadsheets/d/...)")
                    checklist_error = "Whole link please (http://docs.google.com/spreadsheets/d/...)"

    ctx = {
        'checklists': checklists,
        'project_form': project_form,
        'checklist_form': checklist_form,
        'checklist_error': checklist_error,
        }
    return render(request, 'aipo_app/checklist_manager.html', ctx)
# MAMA BEA PLS CHECK ADDED STUFF ENDS HERE
def checklist_edit_list(request, checklist_id):
    checklist_params = {'pk': checklist_id}
    checklist = get_or_none(Checklist, checklist_params)

    if not checklist:
        print("This checklist doesn't exist, try again")
        return redirect('checklist_manager')

    error = ""
    data = checklist.extracted_text
    project_form = CreateProject()

    original_expenses = {}

    for et in checklist.expense_types.all():
        original_expenses[et.name] = [
            er.requirement_kind
            for er in et.requirements.all()
        ]

    if request.method == "POST":
        form_type = request.POST.get("form_type")

        if form_type == "extracted_list":
            lines = request.POST.get('sheet-data', '')
            line_count = len(lines.splitlines())
            data = lines

            if line_count >= 3:
                if lines.splitlines()[0] == "!START!" and lines.splitlines()[line_count - 1] == "!END!":

                    for line in lines.splitlines()[1:line_count - 1]:
                        if line == "!START!" or line == "!END!":
                            error = "ERROR IN FORMATTING: Too many markers"
                            break

                        if not line.strip():
                            error = "ERROR IN FORMATTING: EMPTY SPACE"
                            break

                    if error == "":
                        expense_dictionary = {}
                        current_expense = ""

                        for line in lines.splitlines()[1:line_count - 1]:
                            if not line[0].isnumeric():
                                if line not in expense_dictionary:
                                    expense_dictionary[line] = []
                                    current_expense = line
                                else:
                                    error = f"DUPLICATION! {line} is a repeated Expense Type in the list. Clean up and try again"
                                    break
                            else:
                                start_entry = line.find(' ')

                                if start_entry == -1 or (start_entry > 0 and not line[0:start_entry].strip().isnumeric()):
                                    error = "ERROR IN FORMATTING: MISSING/IMPROPER SPACING AND LISTING FOR EXPENSE REQUIREMENTS"
                                    break

                                requirement_name = line[start_entry + 1:].strip()

                                if requirement_name in expense_dictionary[current_expense]:
                                    error = f"DUPLICATION! {requirement_name} is repeated in {current_expense}. Clean up and try again"
                                    break

                                expense_dictionary[current_expense].append(requirement_name)

                    if error == "":
                        changed_expenses = []  # list of {"name": str, "details": [str, str, ...]}

                        all_expense_names = set(original_expenses.keys()) | set(expense_dictionary.keys())

                        for expense_name in all_expense_names:
                            old_requirements = original_expenses.get(expense_name, [])
                            new_requirements = expense_dictionary.get(expense_name, [])

                            if expense_name not in expense_dictionary:
                                changed_expenses.append({
                                    "name": expense_name,
                                    "details": ["expense removed"],
                                })
                                continue

                            if expense_name not in original_expenses:
                                changed_expenses.append({
                                    "name": expense_name,
                                    "details": [
                                        f"{len(new_requirements)} requirement{'s' if len(new_requirements) != 1 else ''} added"
                                    ],
                                })
                                continue

                            old_set = set(old_requirements)
                            new_set = set(new_requirements)

                            added_count = len(new_set - old_set)
                            removed_count = len(old_set - new_set)

                            renamed_count = min(added_count, removed_count)
                            added_only_count = added_count - renamed_count
                            removed_only_count = removed_count - renamed_count

                            details = []

                            if renamed_count:
                                details.append(
                                    f"{renamed_count} requirement{'s' if renamed_count != 1 else ''} renamed"
                                )

                            if added_only_count:
                                details.append(
                                    f"{added_only_count} requirement{'s' if added_only_count != 1 else ''} added"
                                )

                            if removed_only_count:
                                details.append(
                                    f"{removed_only_count} requirement{'s' if removed_only_count != 1 else ''} removed"
                                )

                            if details:
                                changed_expenses.append({
                                    "name": expense_name,
                                    "details": details,
                                })

                        if checklist.expense_types.count() > 0:
                            for et in checklist.expense_types.all():
                                if et.name not in expense_dictionary:
                                    et.delete()
                                else:
                                    for er in et.requirements.all():
                                        if er.requirement_kind not in expense_dictionary[et.name]:
                                            er.delete()

                        for key in expense_dictionary:
                            if len(expense_dictionary[key]) == 0:
                                error = f"ERROR: {key} lacks anything"
                                break

                            if ExpenseType.objects.filter(checklist=checklist, name=key).count() > 0:
                                expense_type = ExpenseType.objects.get(
                                    checklist=checklist,
                                    name=key,
                                )
                            else:
                                expense_type = ExpenseType.objects.create(
                                    checklist=checklist,
                                    name=key,
                                )

                            for item in expense_dictionary[key]:
                                if ExpenseRequirement.objects.filter(
                                    expense_type=expense_type,
                                    requirement_kind=item,
                                ).count() == 0:
                                    ExpenseRequirement.objects.create(
                                        expense_type=expense_type,
                                        requirement_kind=item,
                                        is_automatable="upload",
                                        inputs_or_description=None,
                                    )

                    if error == "":
                        checklist.extracted_text = data
                        checklist.save()

                        if changed_expenses:
                            summary_items = ""

                            for entry in changed_expenses:
                                sub_items = "".join(
                                    f"<li>{escape(detail)}</li>"
                                    for detail in entry["details"]
                                )
                                summary_items += f"""
                                    <li>
                                        <strong>{escape(entry["name"])}</strong>
                                        <ul class="toast-rich-sublist">
                                            {sub_items}
                                        </ul>
                                    </li>
                                """

                            messages.success(
                                request,
                                f"""
                                <div class="toast-rich-title">Checklist Updated Successfully</div>
                                <div class="toast-rich-subtitle">The following changes were made:</div>
                                <ul class="toast-rich-list">
                                    {summary_items}
                                </ul>
                                """
                            )
                        else:
                            messages.success(
                                request,
                                """
                                <div class="toast-rich-title">Checklist Saved</div>
                                <div class="toast-rich-subtitle">No requirement changes were detected.</div>
                                """
                            )

                        return redirect('checklist_template_config', checklist_id=checklist.pk)

                else:
                    error = "ERROR IN FORMATTING: Lacking !START! / !END! markers"
            else:
                error = "ERROR: LACKING CONTENT"

        elif form_type == "project":
            project_form = CreateProject(request.POST)

            if project_form.is_valid():
                project = project_form.save(commit=False)

                if request.POST.get("end_date"):
                    project.end_date = request.POST.get("end_date")
                if project.end_date and timezone.now().date() >= project.end_date:
                    project.status = 'ended'
                else:
                    project.status = 'ongoing'

                project.save()
                messages.success(request, "Project Created")
                return redirect('project_view', project_id=project.pk)

            messages.error(request, "An Error Occurred...")

    print(error)

    ctx = {
        'checklist': checklist,
        'data': data,
        'error': error,
        'project_form': project_form,
    }

    return render(request, 'aipo_app/checklist_edit_list.html', ctx)

def checklist_template_config(request, checklist_id):
    checklist_params = {'pk': checklist_id}
    checklist = get_or_none(Checklist, checklist_params)
    project_form = CreateProject()

    if not checklist:
        print("This checklist doesn't exist, try again")
        return redirect('checklist_manager')

    expense_types = checklist.expense_types.all()

    if request.method == "POST":
        form_type = request.POST.get("form_type")

        if form_type == "project":
            project_form = CreateProject(request.POST)

            if project_form.is_valid():
                project = project_form.save(commit=False)

                if request.POST.get("end_date"):
                    project.end_date = request.POST.get("end_date")
                    project.status = "ended"
                else:
                    project.status = "ongoing"

                project.save()
                messages.success(request, "Project Created")
                return redirect("project_view", project_id=project.pk)

            messages.error(request, "An Error Occurred...")

        else:
            valid_requirement_ids = set()
            updated_counts = {}

            for et in expense_types:
                for er in et.requirements.all():
                    valid_requirement_ids.add(er.pk)

                    option = f"{et.name}___{er.requirement_kind}"
                    new_value = "template" if option in request.POST.keys() else "upload"

                    if er.is_automatable != new_value:
                        updated_counts[et.name] = updated_counts.get(et.name, 0) + 1
                        print(f"{option} changed to {new_value}")

                    er.is_automatable = new_value
                    er.save(update_fields=["is_automatable"])

            if updated_counts:
                parts = [
                    f"{name} ({count} requirement{'s' if count != 1 else ''} updated)"
                    for name, count in updated_counts.items()
                ]

                messages.success(
                    request,
                    "The following expense(s) have been updated: " + ", ".join(parts)
                )

            configure_template_id = request.POST.get("configure_template_id")

            if (
                configure_template_id
                and configure_template_id.isdigit()
                and int(configure_template_id) in valid_requirement_ids
            ):
                return redirect(
                    "template_mapping:mapping_list",
                    checklist_id=checklist.pk,
                    expense_requirement_id=configure_template_id,
                )

            if form_type == "edit_config":
                return redirect("checklist_edit_list", checklist_id=checklist.pk)

            if form_type == "finish_config":
                return redirect("checklist_manager")

            return redirect("checklist_template_config", checklist_id=checklist.pk)

    ctx = {
        "checklist": checklist,
        "expense_types": expense_types,
        "project_form": project_form,
    }

    return render(request, "aipo_app/checklist_template_config.html", ctx)

def home(request):    
    project_form = CreateProject()

    status_tab = request.GET.get("status_tab", "all")
    search_name = request.GET.get("search_name", "")
    search_leader = request.GET.get("search_leader", "")
    search_start = request.GET.get("search_start", "")
    search_end = request.GET.get("search_end", "")

    all_projects = Project.objects.all().order_by("-date_created")

    for project in all_projects:
        if project.end_date and project.end_date <= timezone.now().date():
            project.status = 'ended'
            project.save()

    count_all = all_projects.count()
    count_ongoing = all_projects.filter(status="ongoing").count()
    count_ended = all_projects.filter(status="ended").count()

    if status_tab == "ongoing":
        projects = all_projects.filter(status="ongoing")
    elif status_tab == "ended":
        projects = all_projects.filter(status="ended")
    else:
        projects = all_projects

    if search_name:
        projects = projects.filter(name__icontains=search_name)

    if search_leader:
        projects = projects.filter(leader__icontains=search_leader)

    if search_start:
        projects = projects.filter(date_created__date__gte=search_start)

    if search_end:
        projects = projects.filter(date_created__date__lte=search_end)

    if request.method == "POST":
        project_form = CreateProject(request.POST)
        if project_form.is_valid():
            project = project_form.save(commit=False)
            if request.POST.get("end_date"):
                project.end_date = request.POST.get("end_date")
            if project.end_date and timezone.now().date() >= project.end_date:
                project.status = 'ended'
            else:
                project.status = 'ongoing'
            project.save()
            messages.success(request, "Project Created")
            return redirect('project_view', project_id=project.pk)
        else:
            messages.error(request, "An Error Occurred...")

    ctx = {
        "projects": projects,
        "count_all": count_all,
        "count_ongoing": count_ongoing,
        "count_ended": count_ended,
        "status_tab": status_tab,
        "search_name": search_name,
        "search_leader": search_leader,
        "search_start": search_start,
        "search_end": search_end,
        "project_form": project_form
    }

    return render(request, "aipo_app/home.html", ctx) # commented out the context {"sheet_url": sheet_url} due to it being unused for now

def _process_attendance_to_session(session_key, pdf_bytes_list, date_start, date_end, folder_id, folder_link):
    """
    Runs the attendance extraction + Drive/Sheet upload in a background
    thread, reporting stage-by-stage progress into the session for
    attendance_progress_api to poll.

    NOTE: the "fill an existing template" path has been removed — this now
    always generates a brand-new sheet and uploads it into the given Drive
    folder, so it no longer needs `mapping`/`credentials` parameters.
    """
    session = SessionStore(session_key=session_key)

    def set_status(status):
        session["attendance_progress"] = {"status": status}
        session.save()

    set_status("starting")

    try:
        workbook, model_used = process_attendance(
            pdf_bytes_list,
            api_key=os.getenv("GEMINI_API_KEY"),
            date_start=date_start,
            date_end=date_end,
            progress_cb=set_status,
        )
        set_status("uploading_drive")
        sheet_url = upload_workbook_to_google_sheet(
            workbook,
            f"DTR_{model_used}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
            parent_folder_id=folder_id,
        )

        session["success"] = sheet_url
        session["folder_url"] = folder_link
        session["attendance_progress"] = {"status": "complete"}
        session.save()

    except Exception as e:
        session["attendance_progress"] = {"status": "error", "error": f"Gemini Error: {str(e)}"}
        session.save()


def upload_gemini(request):
    if request.method == "POST":
        files = request.FILES.getlist("images")
        date_start = request.POST.get("date_start", "")
        date_end = request.POST.get("date_end", "")
        drive_folder_link = request.POST.get("drive_folder_link", "").strip()

        if not files:
            return render(request, "aipo_app/attendance_processor.html", {
                "error": "Please upload at least one file.",
            })

        for f in files:
            name_ok = f.name.lower().endswith(".pdf")
            type_ok = f.content_type in ("application/pdf", "application/x-pdf")
            if not (name_ok and type_ok):
                return render(request, "aipo_app/attendance_processor.html", {
                    "error": f"'{f.name}' is not a PDF. Only PDF files are accepted.",
                })

        if not drive_folder_link:
            return render(request, "aipo_app/attendance_processor.html", {
                "error": "Please paste the Google Drive destination folder link.",
            })

        try:
            folder_id = extract_folder_id(drive_folder_link)
        except Exception as e:
            return render(request, "aipo_app/attendance_processor.html", {
                "error": f"Gemini Error: {str(e)}",
            })

        # Read file bytes now — UploadedFile objects can't be safely used across threads.
        pdf_bytes_list = [(f.name, f.read()) for f in files]

        if not request.session.session_key:
            request.session.save()

        request.session["attendance_progress"] = {"status": "starting"}
        request.session.save()
        # Prevent SessionMiddleware's end-of-request auto-save from re-persisting this
        # now-stale in-memory snapshot over whatever the background thread writes next.
        request.session.modified = False

        thread = threading.Thread(
            target=_process_attendance_to_session,
            args=(request.session.session_key, pdf_bytes_list, date_start, date_end, folder_id, drive_folder_link),
            daemon=True,
        )
        thread.start()

        return render(request, "aipo_app/attendance_progress.html", {})

    return redirect("attendance_processor")


def attendance_processor(request):
    sheet_url = request.session.pop("success", None)
    folder_url = request.session.pop("folder_url", None)

    ctx = {
        "sheet_url": sheet_url,
        "folder_url": folder_url,
    }

    return render(request, "aipo_app/attendance_processor.html", ctx)

# Updated!
def upload_ollama(request):
    if request.method == "POST":
        image_file = request.FILES.get("attendance_image")

        if not image_file:
            return render(request, "aipo_app/attendance_processor.html", {
                "error": "Please upload an image.",
            })

        try:
            workbook = process_attendance_ollama(image_file)

            sheet_url = upload_workbook_to_google_sheet(
                workbook,
                f"DTR_Ollama_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
            )

            request.session["success"] = sheet_url
            return redirect("attendance_processor")

        except Exception as e:
            return render(request, "aipo_app/attendance_processor.html", {
                "error": f"Ollama Error: {str(e)}",
            })

    return redirect("attendance_processor")

# Finished (I believe) (Replaces project_page. Unsure where the category filtering and all files lie, but the wireframe should have them redirected to the expense view)
def project_view(request, project_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project,project_params)
    reporting_periods = ReportingPeriod.objects.filter(project=project).order_by('beginning_date')
    edit_project_form = EditProject(instance=project)
    reporting_period_form = CreateReportingPeriod()
    edit_reporting_period_form = EditReportingPeriod()
    available_expense_types = ExpenseType.objects.filter(checklist=project.checklist)
    project_expense_form = CreateProjectExpense(expense_types=available_expense_types)
    project_form = CreateProject()

    if project.end_date and project.end_date <= timezone.now().date():
        project.status = 'ended'
        project.save()

    if request.method == "POST":
        form_type = request.POST.get('form_type')
        is_invalid = False
        
        # TODO Don't make reporting periods that go beyond end date
        if form_type == "newreportingperiod":
            reporting_period_form = CreateReportingPeriod(request.POST)
            if reporting_period_form.is_valid():
                reporting_period = reporting_period_form.save(commit=False)
                
                initial_bd = reporting_period.beginning_date
                initial_ed = reporting_period.end_date
                if initial_bd > initial_ed:
                    reporting_period.end_date = initial_bd
                    reporting_period.beginning_date = initial_ed
                reporting_period.project = project
                
                
                if reporting_period.beginning_date == reporting_period.end_date:
                    messages.error(request, "Invalid Reporting Period. Start and end dates should be different.")
                    is_invalid = True

                for existing_rp in reporting_periods:
                    if existing_rp.beginning_date <= reporting_period.end_date and existing_rp.end_date >= reporting_period.beginning_date:
                        messages.error(request, "Invalid Reporting Period. Watch out for overlapping date intervals")
                        is_invalid = True
                        break
                
                if ReportingPeriod.objects.filter(name=reporting_period.name).count() >= 1 :
                    messages.error(request, "Invalid Reporting Period. No duplicate names")
                    is_invalid = True

                if project.end_date and reporting_period.end_date > project.end_date:
                    messages.error(request, "Invalid Reporting Period. Your reporting period must not end beyond the project end date.")
                    is_invalid = True

                # Newly added
                if reporting_period.end_date < project.start_date or reporting_period.beginning_date < project.start_date:
                    messages.error(request, "Invalid Reporting Period. Your reporting period must not begin before the project start date.")
                    is_invalid = True
                
                if not is_invalid:
                    try:
                        drive_service = get_drive_service()
                        folder_metadata = {
                            'name': reporting_period.name,
                            'mimeType': 'application/vnd.google-apps.folder',
                            'parents': [project.drive_link]
                        }
                        folder = drive_service.files().create(
                            body=folder_metadata,
                            fields="id"
                        ).execute()
                        print(folder.get("id"))
                        reporting_period.drive_link = folder.get("id")
                        reporting_period.save()
                        messages.success(request, f"{reporting_period.name} Reporting Period Created")
                        project.date_updated = timezone.now()
                        project.save()
                        return redirect('project_view', project_id=project.pk)
                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API {error.resp.status}")

        elif form_type == "editreportingperiod":
            edit_reporting_period_form = EditReportingPeriod(request.POST)
            if edit_reporting_period_form.is_valid():
                print(edit_reporting_period_form.cleaned_data)
                print(request.POST)
                old_name = request.POST.get("targetEditRP")
                new_name = edit_reporting_period_form.cleaned_data.get("new_name") 
                new_bd = edit_reporting_period_form.cleaned_data.get("new_bd")
                new_ed = edit_reporting_period_form.cleaned_data.get("new_ed")
                
                
                if new_bd > new_ed:
                    new_bd = edit_reporting_period_form.cleaned_data.get("new_ed")
                    new_ed = edit_reporting_period_form.cleaned_data.get("new_bd")

                if new_bd == new_ed:
                    messages.error(request, "Error when editing. Start and end dates should be different.")
                    is_invalid = True

                rp_params = {"name": old_name}
                reporting_period = get_or_none(ReportingPeriod, rp_params)
                
                if not reporting_period:
                    messages.error(request, "The Reporting Period you are trying to change does not exist. Enter one that exists")
                    is_invalid = True
                
                if reporting_periods.filter(name=new_name).count() >= 1 and new_name != old_name:
                    messages.error(request, "Error when editing. This Reporting Period already exists in this project. Enter a new unregistered name.")
                    is_invalid = True
                    
                for rp in reporting_periods.exclude(name=old_name):
                    if rp.beginning_date <= new_ed and rp.end_date >= new_bd:
                        messages.error(request, "There is an error in date editting. Watch out for overlapping date intervals")
                        is_invalid = True
                        break

                if project.end_date and project.end_date < new_ed:
                    messages.error(request, "Invalid Reporting Period. You must not have a reporting period beyond the end date.")
                    is_invalid = True

                # Newly added
                if new_ed < project.start_date or new_bd < project.start_date:
                    messages.error(request, "Invalid Reporting Period. You must not have a reporting period whose range includes before the start date.")
                    is_invalid = True
                
                if not is_invalid:
                    
                    try:
                        drive_service = get_drive_service()
                        query = f"mimeType = 'application/vnd.google-apps.folder' and trashed = false and name = '{old_name}'"
                        results = drive_service.files().list(
                            q=query,
                            spaces='drive',
                            fields='nextPageToken, files(id, name, mimeType)',
                            pageSize=10
                        ).execute()
                        items = results.get('files',[])

                        if not items:
                            print("The folder you are looking for no longer exists.")
                            messages.error(request, "The folder you are looking for no longer exists.")
                        else:
                            folderID = items[0]['id']
                            body = {'name': new_name}
                            updated_folder = drive_service.files().update(
                                fileId=folderID,
                                body=body
                            ).execute()
                            reporting_period.name = new_name
                            reporting_period.beginning_date = new_bd
                            reporting_period.end_date = new_ed
                            reporting_period.save()
                            project.date_updated = timezone.now()
                            project.save()
                            messages.success(request, f"{old_name} Reporting Period Edited to {new_name}")
                            return redirect('project_view', project_id=project.pk)
                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API...Error {error.resp.status}\n{error}")

        elif form_type == "newexpense":
            project_expense_form = CreateProjectExpense(request.POST, expense_types=available_expense_types)
            if project_expense_form.is_valid():
                print("YEAH")
                print(project_expense_form.cleaned_data)
                print(request.POST)
                
                targetRP_params = {'project': project, 'name': request.POST.get("targetRPforExpense")}
                targetRP = get_or_none(ReportingPeriod, targetRP_params)
                
                if targetRP is None:
                    messages.error(request, "Somebody deleted the Reporting Period, or it never existed in the first place")
                    is_invalid = True
                
                # Verify first if expense exists, then create...
                
                similar_project_expense = ProjectExpense.objects.filter(reporting_period=targetRP,name=project_expense_form.cleaned_data.get("name"),expense_type=project_expense_form.cleaned_data.get("expense_type"))
                if similar_project_expense.count() > 0:
                    messages.error(request, "This Project Expense already exists. Try changing the name/reporting period/expense type to allow creation")
                    is_invalid = True

                if not is_invalid:                
                    project_expense = project_expense_form.save(commit=False)
                    project_expense.reporting_period = targetRP
                    try:
                        drive_service = get_drive_service()
                        folder_metadata = {
                            'name': project_expense.name,
                            'mimeType': 'application/vnd.google-apps.folder',
                            'parents': [project_expense.reporting_period.drive_link]
                        }
                        folder = drive_service.files().create(
                            body=folder_metadata,
                            fields="id"
                        ).execute()
                        project_expense.drive_link = folder.get("id")
                        project_expense.save()
                        messages.success(request, f"{project_expense.name} has been created under {project_expense.reporting_period}")
                        
                        # Then create all the empty project files (in the system only, not yet the drive) based on expense requirements
                        expense_type_requirements = ExpenseRequirement.objects.filter(expense_type=project_expense.expense_type)
                        for etr in expense_type_requirements:
                            ProjectFile.objects.create(
                                project_expense=project_expense,
                                expense_requirement=etr
                            )

                        project.date_updated = timezone.now()
                        project.save()
                        
                        return redirect('expense_view', project_id=project.pk, p_expense_id=project_expense.pk)

                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API {error.resp.status}")
                
            else:
                print("HUH?")

        elif form_type == "editproject":
            edit_project_form = EditProject(request.POST, instance=project)
            if edit_project_form.is_valid():
                new_name = edit_project_form.cleaned_data.get('name')
                new_leader = edit_project_form.cleaned_data.get('leader')
                new_end_date = edit_project_form.cleaned_data.get('end_date')
                new_start_date = edit_project_form.cleaned_data.get('start_date')
                new_details = edit_project_form.cleaned_data.get('details')
                
                if new_end_date:
                    print("There's an end")
                    if new_start_date > new_end_date:
                        messages.error(request, "Project Edit Error: Don\'t mix up the dates")
                        print("Project Edit Error: Don\'t mix up the dates")
                        is_invalid = True
                    # End date can't be set to before any reporting period's end date
                
                if new_name and project.name != new_name:
                    print("A new name?")
                    try:
                        drive_service = get_drive_service()
                        query = f"mimeType = 'application/vnd.google-apps.folder' and name = '{new_name}' and trashed = false and '{PROJECTS_PARENT_FOLDER}' in parents"
                        print("Hmm")
                        results = drive_service.files().list(
                            q=query,
                            spaces='drive',
                            fields='nextPageToken, files(id, name, mimeType)',
                            pageSize=10
                        ).execute()
                        for item in results.get("files",[]):
                            print(f"{item['id']} holding Project: {item['name']}") 
                        if not results.get("files",[]):
                            print(f"No other project is named {new_name}. Applying changes to drive upon save")
                        else:
                            print("Project of that name exists already. Undoing incoming edit to this project. Please try a different name (or maybe the project you seek has been made outside of the system)")
                            messages.error(request, "Project of that name exists already. Undoing incoming edit to this project. Please try a different name (or maybe the project you seek has been made outside of the system)")
                            is_invalid = True
                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API {error.resp.status}")
                        is_invalid = True

                if not is_invalid:
                    print(str(is_invalid))
                    try:
                        drive_service = get_drive_service()
                        body = {'name': new_name}
                        updated_folder = drive_service.files().update(
                            fileId=project.drive_link,
                            body=body
                        ).execute()
                        project.name = new_name
                        project.leader = new_leader
                        project.start_date = new_start_date
                        project.end_date = new_end_date
                        project.details = new_details
                        if project.end_date and timezone.now().date() >= project.end_date:
                            project.status = 'ended'
                        else:
                            project.status = 'ongoing'
                        print(project.pk)
                        print("All done")
                        project.date_updated = timezone.now()
                        project.save()    
                        return redirect('project_view', project_id=project.pk)
                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API {error.resp.status}")
                else:
                    print("No saving project this time")
     
        elif form_type == "project":
            project_form = CreateProject(request.POST)
            if project_form.is_valid():
                project = project_form.save(commit=False)
                if request.POST.get("end_date"):
                    project.end_date = request.POST.get("end_date")
                if project.end_date and timezone.now().date() >= project.end_date:
                    project.status = 'ended'
                else:
                    project.status = 'ongoing'
                project.save()
                messages.success(request, "Project Created")
                return redirect('project_view', project_id=project.pk)
            else:
                messages.error(request, "An Error Occurred...")
    
    elif request.method == "GET":
        project.last_opened_at = timezone.now()
        project.save()

    ctx = {
        'project': project,
        'project_form': project_form,
        'reporting_periods': reporting_periods,
        'edit_project_form': edit_project_form,
        'reporting_period_form': reporting_period_form,
        'edit_reporting_period_form': edit_reporting_period_form,
        'project_expense_form': project_expense_form
    }
    return render(request, "aipo_app/project_view.html", ctx)

# NEW: Allows deletion of unused checklists (not past checklists, but those that the system find that no projects used ever)
def delete_checklist(request, checklist_id):
    checklist_params = {'pk': checklist_id}
    checklist = get_or_none(Checklist, checklist_params)
    
    if checklist:
        if checklist.projects.all():
            messages.error(request, "Can'\t delete checklist. It\'s being used")
        else:
            if checklist.expense_types.all():
                for et in checklist.expense_types.all():
                    et.delete()
            checklist.delete()
            messages.success(request, "The Checklist has been deleted")

    else:
        messages.error(request, "The Checklist never existed, or no longer exists anymore")
    
    return redirect('checklist_manager')

def delete_project(request, project_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project, project_params)
    
    if project:
        try:
            drive_service = get_drive_service()
            drive_service.files().delete(fileId=project.drive_link).execute()
            messages.success(request, f"The project '{project.name}' has been deleted from the system")
            project.delete()
        except HttpError as error:
            print('Oh no. The process. It\'s broken.')
            if error.resp.status == 404:
                print('404')
                messages.error(request,"ERROR 404. Insert some other folder link")
            else:
                print(f'{error.resp.status}')
                messages.error(request, f"Something went wrong with the API {error.resp.status}")

    else:
        messages.error(request, "The Project never existed, or no longer exists anymore")
    
    return redirect('home')   

def end_project_today(request, project_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project, project_params)
    
    # TODO Should count how many reporting periods go beyond today, error if at least 1 accordingly and tell to delete them first. DON'T WORRY, DOES NOT AFFECT FRONTEND
    if project:
        rpbounds = []
        is_invalid = False
        additional_message = ""
        if project.reporting_periods.all():
            rpbounds.append(project.reporting_periods.all().order_by('beginning_date').first().beginning_date)
            for rp in project.reporting_periods.all().order_by('beginning_date'):
                rpbounds.append([rp.beginning_date,rp.end_date])
            print(rpbounds)
            for at_rp, daterange in enumerate(rpbounds):
                print(at_rp)
                print(daterange)
                if at_rp == 0 and timezone.now().date() <= daterange:
                    messages.error(request, "END PROJECT ERROR: Project has other reporting periods way beyond today. Please delete those reporting periods before trying again")
                    print("END PROJECT ERROR: Project has other reporting periods way beyond today. Please delete those reporting periods before trying again")
                    is_invalid = True
                    break
                elif at_rp != 0 and timezone.now().date() >= daterange[0] and timezone.now().date() <= daterange[1]:
                    if at_rp < len(rpbounds)-1:
                        messages.error(request, "END PROJECT ERROR: Project has other reporting periods beyond today. Please delete those reporting periods before trying again")
                        print("END PROJECT ERROR: Project has other reporting periods beyond today. Please delete those reporting periods before trying again")
                        is_invalid = True
                        break
                    if at_rp == len(rpbounds)-1:
                        last_rp = project.reporting_periods.all().order_by('beginning_date').last()
                        last_rp.end_date = timezone.now().date()
                        last_rp.save()
                        additional_message = " Additionally, the latest Reporting Period has their End Date set to today"
                        

        if not is_invalid:
            project.end_date = timezone.now().date()
            project.status = 'ended'
            project.updated_date = timezone.now()
            project.save()
            messages.success(request, f"The Project has ended.{additional_message}")
    else:
        messages.error(request, "The Project never existed, or no longer exists anymore")
    
    return redirect('project_view', project_id=project.pk)

def delete_reporting_period(request, project_id, rp_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project, project_params)
    rp_params = {'pk': rp_id}
    reporting_period = get_or_none(ReportingPeriod, rp_params)

    if project and reporting_period:
        if reporting_period in project.reporting_periods.all():
            try:
                drive_service = get_drive_service()
                drive_service.files().delete(fileId=reporting_period.drive_link).execute()
                messages.success(request, f"The reporting period '{reporting_period.name}' has been deleted from the system")
                reporting_period.delete()
            except HttpError as error:
                print('Oh no. The process. It\'s broken.')
                if error.resp.status == 404:
                    print('404')
                    messages.error(request,"ERROR 404. Insert some other folder link")
                else:
                    print(f'{error.resp.status}')
                    messages.error(request, f"Something went wrong with the API {error.resp.status}")
        
        else:
            messages.error(request, "Not the right project or the right reporting period")
    
    else:
        messages.error(request, "Neither project nor reporting period nor both have never existed, or either or both no longer exist anymore")

    return redirect('project_view', project_id=project.pk)
    
def delete_project_expense(request, project_id, rp_id, p_expense_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project, project_params)
    rp_params = {'pk': rp_id}
    reporting_period = get_or_none(ReportingPeriod, rp_params)
    p_expense_params = {'pk': p_expense_id}
    p_expense = get_or_none(ProjectExpense, p_expense_params)

    if project and reporting_period and p_expense:
        if reporting_period in project.reporting_periods.all():
            if p_expense in reporting_period.expenses.all():
                try:
                    drive_service = get_drive_service()
                    drive_service.files().delete(fileId=p_expense.drive_link).execute()
                    messages.success(request, f"The project expense '{p_expense.name}' has been deleted from the system")
                    p_expense.delete()
                except HttpError as error:
                    print('Oh no. The process. It\'s broken.')
                    if error.resp.status == 404:
                        print('404')
                        messages.error(request,"ERROR 404. Insert some other folder link")
                    else:
                        print(f'{error.resp.status}')
                        messages.error(request, f"Something went wrong with the API {error.resp.status}")
            
            else:
                messages.error(request, "Not the right reporting period or the right project expense")
        
        else:
            messages.error(request, "Not the right project or the right reporting period")
    
    else:
        messages.error(request, "Neither project nor reporting period nor project expense nor any combination of the three have never existed, or no longer exist anymore")

    return redirect('project_view', project_id=project.pk)
    
# TODO Refresh checklist items : Auto-populate Expense Page's Supporting Documents list from the project's assigned checklist + chosen expense type
# Finish UPLOAD at least today
def expense_view(request, project_id, p_expense_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project, project_params)
    p_expense_params = {'pk': p_expense_id}
    p_expense = get_or_none(ProjectExpense, p_expense_params)
    p_expense_files = ProjectFile.objects.filter(project_expense=p_expense)
    project_form = CreateProject()
    edit_p_expense_form = EditProjectExpense(instance=p_expense)
    notice = ""

    if p_expense is None:
        messages.error(request, "PROJECT EXPENSE DOES NOT EXIST")
        if project is None:
            messages.error(request, "PROJECT DOES NOT EXIST")
            return redirect('home')
        return redirect('project_view',project_id=project_id)

    if project is None:
        messages.error(request, "PROJECT DOES NOT EXIST")
        return redirect('home')

    if project.end_date and project.end_date <= timezone.now().date():
        project.status = 'ended'
        project.save()

    if request.method == "POST":
        info = request.POST
        files = request.FILES
        form_type = info.get('form_type')
        is_invalid = False
        
        if form_type == "uploadfile":
            the_file = files.get("file")
            ertype = info.get("file_to_be_uploaded")
            p_expense_file = p_expense_files.filter(expense_requirement__requirement_kind=ertype).first()
            first_bytes = the_file.read(2048)
            received_mime_type = magic.from_buffer(first_bytes, mime=True)
            the_file.seek(0)
            if received_mime_type != "application/pdf":
                messages.error(request, "UPLOAD ERROR: PDF files only")
            else:
                # For now, this will have to do...
                messages.success(request, "Upload accepted. Attempting updates")
                try:
                    drive_service = get_drive_service(use_oauth=True)
                    # This chunk is for checking if a file already exists, then clear it from drive and p_expense_file first
                    if p_expense_file.is_fulfilled:
                        try:
                            existence_data = drive_service.files().get(fileId=p_expense_file.google_file_id, fields='parents').execute()
                            if p_expense.drive_link in existence_data.get('parents',[]):
                                drive_service.files().delete(fileId=p_expense_file.google_file_id).execute()
                            else:
                                print("Somebody messed with the files...thankfully, you can still upload")

                        except HttpError as error:
                            print("Somebody messed with the files...thankfully, you can still upload")
                        p_expense_file.file_name = None
                        p_expense_file.mime_type = None
                        p_expense_file.date_modified = timezone.now()
                        p_expense_file.google_file_id = None
                        p_expense_file.is_fulfilled = False
                        p_expense_file.save()

                    file_metadata = {
                        'name': the_file.name,
                        'mimeType': "application/pdf",
                        'parents': [p_expense.drive_link]
                        }
                    file_stream = BytesIO()
                    for chunk in the_file.chunks():
                        file_stream.write(chunk)
                    file_stream.seek(0)
                    media = MediaIoBaseUpload(
                        file_stream,
                        mimetype=received_mime_type,
                        resumable=True # for large file jic
                    )
                    file_uploaded = drive_service.files().create(
                        body=file_metadata,
                        media_body=media,
                        supportsAllDrives=True,
                        fields='id'
                    ).execute()
                    p_expense_file.file_name = the_file.name
                    p_expense_file.mime_type = received_mime_type
                    # p_expense_file.web_view_link = Wait isn't this just the file id again? Should this be deprecated?
                    p_expense_file.date_modified = timezone.now()
                    p_expense_file.google_file_id = file_uploaded.get('id')
                    p_expense_file.is_fulfilled = True
                    p_expense_file.save()
                    project.date_updated = timezone.now()
                    project.save()
                    messages.success(request, "Upload successful")
                    return redirect('expense_view', project_id=project.pk, p_expense_id=p_expense.pk)

                except HttpError as error:
                    print('Oh no. The process. It\'s broken.')
                    if error.resp.status == 404:
                        print('404')
                        messages.error(request, "ERROR 404")
                    else:
                        print(f'{error.resp.status}')
                        messages.error(request, f"Something went wrong with the API {error}")
        
        elif form_type == "editexpense":
            edit_p_expense_form = EditProjectExpense(request.POST, instance=p_expense)
            if edit_p_expense_form.is_valid():
                new_name = edit_p_expense_form.cleaned_data.get('new_name')

                if new_name and p_expense.name != new_name:
                    print("A new name?")
                    try:
                        drive_service = get_drive_service()
                        query = f"mimeType = 'application/vnd.google-apps.folder' and name = '{new_name}' and trashed = false and '{p_expense.reporting_period.drive_link}' in parents"
                        print("Hmm")
                        results = drive_service.files().list(
                            q=query,
                            spaces='drive',
                            fields='nextPageToken, files(id, name, mimeType)',
                            pageSize=10
                        ).execute()
                        for item in results.get("files",[]):
                            print(f"{item['id']} holding Project Expense: {item['name']}") 
                        if not results.get("files",[]):
                            print(f"No other project expense is named {new_name}. Applying changes to drive upon save")
                        else:
                            print("Project expense of that name exists already. Undoing incoming edit to this project expense. Please try a different name (or maybe the project expense you seek has been made outside of the system)")
                            messages.error(request, "Project expense of that name exists already. Undoing incoming edit to this project expense. Please try a different name (or maybe the project expense you seek has been made outside of the system)")
                            is_invalid = True
                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API {error.resp.status}")
                        is_invalid = True

                if not is_invalid:
                    print(str(is_invalid))
                    try:
                        drive_service = get_drive_service()
                        body = {'name': new_name}
                        updated_folder = drive_service.files().update(
                            fileId=p_expense.drive_link,
                            body=body
                        ).execute()
                        p_expense.name = new_name
                        p_expense.save()
                        print("All done")
                        project.date_updated = timezone.now()
                        project.save()    
                        return redirect('expense_view', project_id=project.pk, p_expense_id=p_expense.pk)
                    except HttpError as error:
                        print('Oh no. The process. It\'s broken.')
                        if error.resp.status == 404:
                            print('404')
                            messages.error(request, "ERROR 404")
                        else:
                            print(f'{error.resp.status}')
                            messages.error(request, f"Something went wrong with the API {error.resp.status}")
                else:
                    print("No changes this time")

        elif form_type == "project":
            project_form = CreateProject(request.POST)
            if project_form.is_valid():
                project = project_form.save(commit=False)
                if request.POST.get("end_date"):
                    project.end_date = request.POST.get("end_date")
                if project.end_date and timezone.now().date() >= project.end_date:
                    project.status = 'ended'
                else:
                    project.status = 'ongoing'
                project.save()
                messages.success(request, "Project Created")
                return redirect('project_view', project_id=project.pk)
            else:
                messages.error(request, "An Error Occurred...")

    elif request.method == "GET":
        project.last_opened_at = timezone.now()
        project.save()

    ctx = {
        'project': project,
        'p_expense': p_expense,
        'p_expense_files': p_expense_files,
        'project_form': project_form,
        'edit_p_expense_form': edit_p_expense_form,
        'notice': notice
    }

    return render(request, 'aipo_app/expense_view.html', ctx)

def delete_project_file(request, project_id, p_expense_id, file_id):
    project_params = {'pk': project_id}
    project = get_or_none(Project, project_params)
    p_expense_params = {'pk': p_expense_id}
    p_expense = get_or_none(ProjectExpense, p_expense_params)
    pef_params = {'pk': file_id}
    pef = get_or_none(ProjectFile, pef_params)

    if project and p_expense and pef:
        if p_expense.reporting_period.project == project:
            if pef in p_expense.files.all():
                try:
                    drive_service = get_drive_service(credtype="oauth")
                    drive_service.files().delete(fileId=pef.google_file_id).execute()
                    messages.success(request, f"The file '{pef.file_name}' has been deleted from the system and drive")
                    pef.file_name = None
                    pef.mime_type = None
                    pef.date_modified = timezone.now()
                    pef.google_file_id = None
                    pef.is_fulfilled = False
                    pef.save()
                    project.date_updated = timezone.now()
                    project.save()
                except HttpError as error:
                    print('Oh no. The process. It\'s broken.')
                    if error.resp.status == 404:
                        print('404')
                        messages.error(request,"ERROR 404. Insert some other folder link")
                    else:
                        print(f'{error.resp.status}')
                        messages.error(request, f"Something went wrong with the API {error.resp.status}")
            
            else:
                messages.error(request, "Not the right project expense or the right project file")
        
        else:
            messages.error(request, "Not the right project or the right project expense")
    
    else:
        messages.error(request, "Neither project nor project expense nor project file nor any combination of the three have never existed, or no longer exist anymore")

    return redirect('expense_view', project_id=project.pk, p_expense_id=p_expense.pk)

# Helper, gets an object or none left
def get_or_none(item, data):
    try:
        return item.objects.get(**data)
    except item.DoesNotExist:
        return None
    except item.MultipleObjectsReturned:
        return item.objects.filter(**data).first()

'''
Subject to deletion. Feature rendered removed from page

def sync_project_files(request, project_id):
    project = get_object_or_404(Project, id=project_id)

    if not project.drive_link:
        messages.error(request, "This project has no Drive folder linked.")
        return redirect("project_view", project_id=project.id)

    try:
        drive_files = get_drive_files(project.drive_link)

        for file in drive_files:
            ProjectFile.objects.update_or_create(
                project=project,
                google_file_id=file["id"],
                defaults={
                    "name": file.get("name", ""),
                    "mime_type": file.get("mimeType", ""),
                    "web_view_link": file.get("webViewLink", ""),
                    "date_modified": (
                        parse_datetime(file.get("modifiedTime"))
                        if file.get("modifiedTime")
                        else None
                    ),
                    "category": categorize_file(file.get("name", "")),
                },
            )

        messages.success(request, "Drive files synced successfully.")

    except Exception as e:
        messages.error(request, f"Drive sync error: {str(e)}")

    return redirect("project_view", project_id=project.id)
'''


def update_file_category(request, file_id):
    project_file = get_object_or_404(ProjectFile, id=file_id)

    if request.method == "POST":
        project_file.category = request.POST.get("category", "other")
        project_file.save(update_fields=["category"])
        messages.success(request, "File category updated.")

    return redirect("project_view", project_id=project_file.project.pk)

# Everything beyond here is new. I have no clue of its role. 
# To whoever reviews and is knowledgeable, please comment as much as you can.
# The general edits I've made were turning select_related('project') -> select_related('checklist'), and making ctx for the dictionary that gets passed for some return render(<content>)

def appearance_form(request):
    doc_url = request.session.pop("success", None)
    templates = TemplateMapping.objects.filter(
        is_active=True
    ).select_related("checklist") # Turned into checklist. Previously project. Hopefully it doesn't break

    ctx = {
        "doc_url": doc_url,
        "templates": templates,
    }

    return render(request, "aipo_app/appearance_form.html", ctx)

def documents_batch_process(request, project_id, p_expense_id, pef_id):
    """
    GET:  Render the batch receipt upload form.
    POST (apply_from_preview=1): Apply session-stored preview receipts to the template.
    POST (normal): Extract PDFs and apply to template directly (legacy path).
    """
    pef = get_object_or_404(ProjectFile, id=pef_id)
    mapping = pef.expense_requirement.template_mappings.first()

    if request.method == "GET":
        sheet_url = request.session.pop("success", None)
        ctx = {
            "sheet_url": sheet_url,
            "template": mapping,
            "project_id": project_id,
            "p_expense_id": p_expense_id,
            "pef_id": pef_id,
            "pef": pef,
        }

        return render(request, "aipo_app/documents_batch.html", ctx)

    def _error(msg):
        ctx = {
            "error": msg,
            "template": mapping,
            "project_id": project_id,
            "p_expense_id": p_expense_id,
            "pef_id": pef_id,
            "pef": pef,
        }
        return render(request, "aipo_app/documents_batch.html", ctx)

    if not mapping:
        return _error("No template associated with this requirement.")

    # Apply path: use receipts stored in session by the preview step.
    if request.POST.get("apply_from_preview") == "1":
        receipts = request.session.pop("preview_receipts", [])
        if not receipts:
            return _error("No preview data found in session. Please re-upload PDFs.")

        try:
            credentials = get_credentials(request)
            sheet_url = apply_multiple_to_template(receipts, mapping, credentials)
        except Exception as e:
            return _error(f"Template application failed: {str(e)}")

        request.session["success"] = sheet_url
        return redirect("documents_batch_process", project_id=project_id, p_expense_id=p_expense_id, pef_id=pef_id)

    # Legacy direct-upload path (kept for backwards compatibility).

    pdf_files = request.FILES.getlist("receipt_pdfs")
    if not pdf_files:
        return _error("No PDFs uploaded.")

    invalid = [f.name for f in pdf_files if not f.name.lower().endswith(".pdf")]
    if invalid:
        return _error(f"Only PDF files are accepted. Rejected: {', '.join(invalid)}")

    receipts, errors, file_metadata = batch_extract_from_pdfs(pdf_files)
    total_count = len(pdf_files)
    success_count = total_count - len(errors)

    if not receipts:
        failed_names = ", ".join(e["pdf_name"] for e in errors)
        return _error(
            f"All {total_count} PDF(s) failed extraction: {failed_names}. "
            "Gemini API unavailable and local fallback not running. "
            "Please try again later or contact admin."
        )

    try:
        credentials = get_credentials(request)
        sheet_url = apply_multiple_to_template(receipts, mapping, credentials)
    except Exception as e:
        return _error(f"Template application failed: {str(e)}")

    if errors:
        failed_names = ", ".join(e["pdf_name"] for e in errors)
        messages.warning(
            request,
            f"Extracted {success_count}/{total_count} PDFs. "
            f"Failed: {failed_names}. Proceeding with successful extractions."
        )

    request.session["success"] = sheet_url
    return redirect("documents_batch_process", project_id=project_id, p_expense_id=p_expense_id, pef_id=pef_id)

def _extract_batch_to_session(session_key, pdf_file_tuples):
    """
    Helper function to extract PDFs and store results in session.
    Designed to run in a background thread.

    Args:
        session_key: Django session key for storing progress
        pdf_file_tuples: List of (filename, pdf_bytes) tuples

    Updates session with:
    - extraction_progress: Current progress state
    - preview_receipts: Final extracted receipts
    """

    session = SessionStore(session_key=session_key)
    file_results = []
    all_receipts = []
    batch_start_time = time.time()
    total_files = len(pdf_file_tuples)

    try:
        for file_index, (pdf_name, pdf_bytes) in enumerate(pdf_file_tuples, 1):
            session["extraction_progress"] = {
                "total_files": total_files,
                "completed_files": file_index - 1,
                "current_file": pdf_name,
                "current_status": "extracting_gemini",
                "current_file_number": file_index,
                "file_results": file_results,
            }
            session.save()

            try:
                receipts, elapsed_seconds, model_used = extract_from_single_pdf(
                    pdf_bytes, pdf_name
                )
                minutes = int(elapsed_seconds // 60)
                seconds = int(elapsed_seconds % 60)
                elapsed_formatted = f"{minutes:02d}m {seconds:02d}s"

                file_results.append({
                    "filename": pdf_name,
                    "status": "success",
                    "receipts": receipts,
                    "model_used": model_used,
                    "elapsed_time_formatted": elapsed_formatted,
                    "file_number": file_index,
                })
                all_receipts.extend(receipts)
            except Exception as e:
                error_msg = str(e)
                model_info = "Ollama" if "Ollama" in error_msg else "Gemini"
                file_results.append({
                    "filename": pdf_name,
                    "status": "error",
                    "error": error_msg,
                    "file_number": file_index,
                    "attempted_model": model_info,
                })

        batch_elapsed = time.time() - batch_start_time
        batch_minutes = int(batch_elapsed // 60)
        batch_seconds = int(batch_elapsed % 60)
        batch_elapsed_formatted = (
            f"{batch_minutes} minute{'s' if batch_minutes != 1 else ''} {batch_seconds} second{'s' if batch_seconds != 1 else ''}"
            if batch_minutes > 0
            else f"{batch_seconds} second{'s' if batch_seconds != 1 else ''}"
        )

        preview_data = {
            "success": len(all_receipts) > 0,
            "total_receipts": len(all_receipts),
            "total_files": total_files,
            "file_results": file_results,
            "extraction_mode": "Total Only",
            "total_elapsed_formatted": batch_elapsed_formatted,
            "total_elapsed_seconds": batch_elapsed,
        }

        session["preview_receipts"] = all_receipts
        session["preview_data"] = preview_data
        session["extraction_progress"] = {
            "total_files": total_files,
            "completed_files": total_files,
            "current_file": "",
            "current_status": "complete",
            "file_results": file_results,
        }
        session.save()
    except Exception as e:
        session["extraction_error"] = str(e)
        session["extraction_progress"] = {
            "total_files": total_files,
            "completed_files": 0,
            "current_status": "error",
            "error": str(e),
        }
        session.save()

def documents_batch_preview(request, project_id, p_expense_id, pef_id):
    """
    Handles batch PDF preview and extraction.

    POST with files: Show progress page and start extraction in background thread.
    GET: Show preview results if extraction is complete, or redirect back.
    """
    pef = get_object_or_404(ProjectFile, id=pef_id)
    mapping = pef.expense_requirement.template_mappings.first()

    if request.method == "POST":
        pdf_files = request.FILES.getlist("receipt_pdfs")

        if not pdf_files:
            ctx = {
                "error": "No PDFs uploaded.",
                "template": mapping,
                "project_id": project_id,
                "p_expense_id": p_expense_id,
                "pef_id": pef_id,
            }
            return render(request, "aipo_app/documents_batch_preview.html", ctx)

        invalid = [f.name for f in pdf_files if not f.name.lower().endswith(".pdf")]
        if invalid:
            ctx = {
                "error": f"Only PDF files are accepted. Rejected: {', '.join(invalid)}",
                "template": mapping,
                "project_id": project_id,
                "p_expense_id": p_expense_id,
                "pef_id": pef_id,
            }
            return render(request, "aipo_app/documents_batch_preview.html", ctx)

        if not mapping:
            ctx = {
                "error": "No template associated with this requirement.",
                "project_id": project_id,
                "p_expense_id": p_expense_id,
                "pef_id": pef_id,
            }
            return render(request, "aipo_app/documents_batch_preview.html", ctx)

        # Read PDF files into memory (UploadedFile objects can't be used across threads)
        pdf_file_tuples = [(f.name, f.read()) for f in pdf_files]
        total_files = len(pdf_file_tuples)

        # Initialize progress tracking
        request.session["extraction_progress"] = {
            "total_files": total_files,
            "completed_files": 0,
            "current_file": "",
            "current_status": "starting",
            "file_results": [],
        }
        request.session["preview_template_id"] = mapping.id
        request.session.save()

        # Start extraction in background thread
        thread = threading.Thread(
            target=_extract_batch_to_session,
            args=(request.session.session_key, pdf_file_tuples),
            daemon=True,
        )
        thread.start()

        # Show progress page
        ctx = {
            "total_files": total_files,
            "project_id": project_id,
            "p_expense_id": p_expense_id,
            "pef_id": pef_id,
        }
        return render(request, "aipo_app/documents_batch_progress.html", ctx)

    # GET: Show preview results if extraction is complete
    preview_data = request.session.get("preview_data")
    template_id = request.session.get("preview_template_id")

    if not preview_data or not template_id:
        return redirect("documents_batch_process", project_id=project_id, p_expense_id=p_expense_id, pef_id=pef_id)

    # mapping is already fetched at the top of the function
    all_receipts = request.session.get("preview_receipts", [])

    ctx = {
        "preview_data": preview_data,
        "preview_json": json.dumps(preview_data, indent=2, default=str),
        "template_id": mapping.id,
        "template": mapping,
        "project_id": project_id,
        "p_expense_id": p_expense_id,
        "pef_id": pef_id,
        "extraction_mode": "total_only",
        "mapping": mapping,
        "has_receipts": len(all_receipts) > 0,
    }

    return render(request, "aipo_app/documents_batch_preview.html", ctx)

def extraction_progress_api(request):
    """
    AJAX endpoint for fetching extraction progress.
    Returns current progress of batch extraction as JSON.
    """

    progress = request.session.get("extraction_progress", {
        "total_files": 0,
        "completed_files": 0,
        "current_file": "",
        "current_status": "idle",
    })

    return JsonResponse(progress)

def attendance_progress_api(request):
    """
    AJAX endpoint for fetching attendance sheet generation progress.
    """
    progress = request.session.get("attendance_progress", {"status": "idle"})
    return JsonResponse(progress)

def appearance_submit(request):
    if request.method == "POST":
        try:
            template_id = request.POST.get("template_id", "").strip()
            if not template_id:
                raise ValueError("Please select a template.")
                
            mapping = get_object_or_404(TemplateMapping, id=template_id, is_active=True)
            credentials = get_credentials(request)
            
            # Combine attendees
            attendees = request.POST.getlist("attendees[]")
            # Format as a numbered list
            formatted_names = "\n".join([f"{i+1}. {name.strip()}" for i, name in enumerate(attendees) if name.strip()])
            
            all_data = {
                "full_names": formatted_names,
                "venue": request.POST.get("venue"),
                "event_duration": request.POST.get("event_duration"),
                "event_title": request.POST.get("event_title"),
                "even_titles": request.POST.get("even_titles"),
            }
            
            doc_url = write_to_doc(all_data, mapping, credentials)
            request.session["success"] = doc_url
            return redirect("appearance_form")
            
        except Exception as e:
            templates = TemplateMapping.objects.filter(
                is_active=True
            ).select_related("checklist") # Turned into checklist. Previously project. Hopefully it doesn't break
            ctx = {
                "error": f"Generation Error: {str(e)}",
                "templates": templates,
            }
            return render(request, "aipo_app/appearance_form.html", ctx)
            
    return redirect("appearance_form")

# !IMPORTANT! REQUIRES CHANGE (Refer to urls.py (plan seems clearer here) and template_mapping/models.py)
# ...wait now that I think about it, this may be dead...
def project_template_select(request, project_id): # project_id may turn to checklist_id
    project = get_object_or_404(Project, id=project_id) # Might become checklist object instead
    templates = TemplateMapping.objects.filter(checklist=project.checklist, is_active=True) # Temporary fix...
    ctx = {
        "project": project, # Might become Checklist
        "templates": templates,
    }
    
    return render(request, "aipo_app/project_template_select.html", ctx)

# !IMPORTANT! REQUIRES SERIOUS CHANGE (Refer to urls.py (plan seems clearer here) and template_mapping/models.py)
def project_template_fill(request, project_id, template_id):
    # TODO: rework — project_id will become checklist_id, template_id will become e_requirement_id
    return render(request, "aipo_app/project_template_fill.html", {})

"""
def _project_template_fill_old(request, project_id, template_id): # project_id may turn to checklist_id, template_id may turn to e_requirement_id
    project = get_object_or_404(Project, id=project_id) # Might become checklist object instead
    er = get_object_or_404(ExpenseRequirement, id=template_id, checklist=project.checklist, is_active=True)
    
    if request.method == "POST":
        try:
            credentials = get_credentials(request)
            
            # Gather replacements from POST data
            replacements = {}
            for field in mapping.fields_schema:
                key = field.get("key")
                # Look up the actual document tag (which includes brackets) from field_mappings
                mapped_info = mapping.field_mappings.get(key, {})
                tag = mapped_info.get("cell") or field.get("name")
                
                if field.get("type") == "list":
                    values = request.POST.getlist(key)
                    # Filter out empty and just join with newlines
                    # If the template has native Google Docs list formatting, it will automatically number each line.
                    valid_values = [v.strip() for v in values if v.strip()]
                    formatted_string = "\n".join(valid_values)
                    replacements[tag] = formatted_string
                else:
                    value = request.POST.get(key, "")
                    replacements[tag] = value
                
            # For docs, we need to make sure we use the right tags
            # Let's map the form fields directly to what's defined in fields_schema
            
            # Duplicate the template directly into the project's Drive folder if available
            copied = duplicate_sheet(mapping.google_sheet_id, credentials, folder_id=project.drive_folder_id)
            new_file_id = copied["id"]
            new_file_url = copied["url"]
            
            # Fill the tags
            if mapping.file_format == 'doc':
                list_tags = []
                for field in mapping.fields_schema:
                    if field.get("type") == "list":
                        tag = mapping.field_mappings.get(field.get("key"), {}).get("cell") or field.get("name")
                        list_tags.append(tag)
                fill_doc_tags(new_file_id, replacements, credentials, list_tags=list_tags)
            else:
                # If it's a sheet, we might need a different approach, but user asked for Docs focus.
                pass 
                

            # Record in ProjectFile
            ProjectFile.objects.create(
                project=project,
                google_file_id=new_file_id,
                name=f"[FILLED] {mapping.name}",
                category="other",
                web_view_link=new_file_url,
            )
            
            messages.success(request, f"Document generated successfully: {mapping.name}")
            return redirect("project_page", project_id=project.id)
            
        except Exception as e:
            messages.error(request, f"Error generating document: {e}")
            return render(request, "aipo_app/project_template_fill.html", {
                "project": project,
                "mapping": mapping,
                "error": str(e),
            })
            
    return render(request, "aipo_app/project_template_fill.html", {
        "project": project,
        "mapping": mapping,
    })
"""