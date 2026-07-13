from django import forms
from django.core.exceptions import ValidationError

from .models import Checklist, Project, ReportingPeriod, ProjectExpense, ExpenseType # Expenses and Requirement
from .google_drive_exporter import get_drive_service

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

class DisabledPlaceholderSelect(forms.Select):
    """A <select> widget whose blank/empty-label option is rendered as
    disabled, so it's visible as a placeholder but can't actually be
    (re-)selected once the user picks a real option."""
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        if not value:
            option['attrs']['disabled'] = 'disabled'
        return option


class CreateProject(forms.ModelForm):
    class Meta:
        model = Project
        exclude = ['drive_link','status','date_created','date_updated','last_opened_at','details','is_existing']
        widgets = {
            'name': forms.TextInput(
                attrs={
                    'class': 'form-input'
                }),
            'leader': forms.TextInput(
                attrs={
                    'class': 'form-input'
                }),
            'start_date': forms.DateInput(
                attrs={
                    'class': 'form-input',
                    'type': 'date'
                }),
            'end_date': forms.DateInput(
                attrs={
                    'class': 'form-input',
                    'type': 'date'
                }),
        }
        labels = {
            'name': 'Project Name',
            'leader': 'Full Name of Project Leader',
            'start_date': 'Project\'s Starting Date',
            'end_date': 'Project\'s Ending Date',
            'checklist': 'Checklist',
        }

    checklist = forms.ModelChoiceField(
        queryset = Checklist.objects.all().order_by("updated_date"), # First option guaranteed to be most recently uploaded checklist
        empty_label="-- Select a Checklist --",
        widget=DisabledPlaceholderSelect(attrs={'class': 'form-input'})
    )

    def clean(self):
        cleaned_data = super().clean()
        parent_folder = "10wuWi1rHRiuGYBtW9tEZc9XWz3wfniqb" # for now. Upon handoff, change this to proper link. (UPON TESTING, CHANGE THIS TO A FOLDER OF YOUR OWN CHOOSING.)
        name = cleaned_data.get("name")
        leader = cleaned_data.get("leader")
        checklist = cleaned_data.get("checklist")
        
        print("Now checking for duplicate projects within the system")
        no_of_same_projects = Project.objects.filter(
            name=name,
            leader=cleaned_data.get('leader'),
            checklist=checklist
            ).count()
        if no_of_same_projects > 0:
            print("Project already exists in the system.")
            raise ValidationError("Project already exists in the system.")
        else:
            print("All set, creating project...")
        print('SYSTEM DOES NOT HAVE PROJECT! Creating Project for system...')

        try:
            drive_service = get_drive_service()
            # IMPORTANT NOTICE, ACTIVATE THE API IN YOUR GOOGLE CLOUD CONSOLE OR ELSE IT WILL DIE
            query = f"mimeType = 'application/vnd.google-apps.folder' and name = '{name}' and trashed = false and '{parent_folder}' in parents"
            results = drive_service.files().list(
                q=query,
                spaces='drive',
                fields='nextPageToken, files(id, name, mimeType)',
                pageSize=1000
            ).execute()
            items = results.get('files',[])
            if not items:
                print("Project folder does not exist in drive, creating drive folder now...")
                folder_metadata = {
                    'name': name,
                    'mimeType': 'application/vnd.google-apps.folder',
                    'parents': [parent_folder]
                }
                folder = drive_service.files().create(
                    body=folder_metadata,
                    fields="id"
                ).execute()
                cleaned_data["drive_link"] = folder.get("id")
                self.instance.drive_link = cleaned_data["drive_link"] # Initially outside of this if block (reason right below)
                return cleaned_data # Initially outside of this if block (reason right below)
            else:
                # Initially, this portion would attempt to reconcile, ala sync files. But since that feature is deprecated for the base version, an error will have to do. 
                # (This is to keep project generation and management operations more linked to system than raw Google Drive management)
                print("Project folder does exist in drive, but not in the system...please delete")
                raise ValidationError("Project folder does exist in drive. For tracking purposes, please delete and refer to all management of the project folder to operating this web application")
                """
                The "reconcile" code (probably safe to clear, but for documentation/backup sake, it will remain)
                print("Project folder does exist in drive, but not in the system...attempting reconciliation")
                if len(items) > 1:
                    raise ValidationError("Too many unrecognizable projects with the same name...\nRename all but one, and register\nNote: It is better that you create the projects through this system instead and edit their names in it...")
                else:
                    print("Project folder located and linked")
                    cleaned_data["drive_link"] = items[0]['id']
                """
        except HttpError as error:
            print('Oh no. The process. It\'s broken.')
            if error.resp.status == 404:
                print('404')
                raise ValidationError("ERROR 404. Insert some other folder link")
            else:
                print(f'{error.resp.status}')
                raise ValidationError(f"Something went wrong with the API {error.resp.status} {error.resp}")

class EditProject(forms.Form):
    name = forms.CharField(
        label="Project Name",
        widget=forms.TextInput(attrs={
            'class': 'form-input'}))
    leader = forms.CharField(
        label="Full Name of Project Leader",
        widget=forms.TextInput(attrs={
            'class': 'form-input'}))
    start_date = forms.DateField(
        label="Project\'s Starting Date",
        widget=forms.DateInput(attrs={
            'class': 'form-input',
            'type': 'date'}))
    end_date = forms.DateField(
        label="Project\'s Ending Date",
        widget=forms.DateInput(attrs={
            'class': 'form-input',
            'type':'date'}), 
        required=False)
    details = forms.CharField(
        label="Project Details",
        widget=forms.Textarea(attrs={
            'class': 'form-input',
            'rows': 3}))

    def __init__(self, *args, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        if instance:
            self.initial["name"] = instance.name
            self.initial["leader"] = instance.leader
            self.initial["start_date"] = instance.start_date
            self.initial["end_date"] = instance.end_date
            self.initial["details"] = instance.details

class CreateChecklist(forms.Form):
    # !NEW! Will accept entire url of file instead. This is for user convenience sake, with proper retrieval of fild id done at views.py.
    file_link = forms.CharField(
        label="Google Drive Link",
        widget=forms.TextInput(attrs={
            'class': "form-input checklist-input",
            'placeholder': "https://docs.google.com/spreadsheets/d/..."}))
    updated_date = forms.DateField(
        label="Version (Date Updated)",
        widget=forms.DateInput(attrs={
            'class': 'form-input',
            'type': 'date'}))

class ChecklistExtracted(forms.ModelForm):
    class Meta:
        model = Checklist
        fields = ['extracted_text']
        labels = {
            'extracted_text': 'Extracted List:'
        }
        placeholder = {
            'extracted_text': 'Nothing detected...'
        }  

class CreateReportingPeriod(forms.ModelForm):
    class Meta:
        model = ReportingPeriod
        exclude = ['project','drive_link','is_existing']
        widgets = {
            'name': forms.TextInput(
                attrs={
                    'class':'form-input'
            }),
            'beginning_date': forms.DateInput(
                attrs={
                    'class':'form-input',
                    'type':'date'
            }),
            'end_date': forms.DateInput(
                attrs={
                    'class':'form-input',
                    'type':'date'
            }),
        }

class EditReportingPeriod(forms.Form):
    new_name = forms.CharField(
        label="New Name",
        widget=forms.TextInput(attrs={'class': 'form-input'})
    )

    new_bd = forms.DateField(
        label="New Beginning Date",
        widget=forms.DateInput(attrs={
            'class': 'form-input',
            'type': 'date'
        })
    )

    new_ed = forms.DateField(
        label="New End Date",
        widget=forms.DateInput(attrs={
            'class': 'form-input',
            'type': 'date'
        })
    )

class CreateProjectExpense(forms.ModelForm):
    class Meta:
        model = ProjectExpense
        exclude = ['reporting_period','drive_link','updated_date','is_existing']
        widgets = {
            'name': forms.TextInput(
                attrs={
                    'class': 'form-input'
            }),
            'beginning_date': forms.DateInput(
                attrs={
                    'class': 'form-input',
                    'type':'date'
            }),
            'end_date': forms.DateInput(
                attrs={
                    'class': 'form-input',
                    'type':'date'
            }),
        }
    
    expense_type = forms.ModelChoiceField(
        queryset = ExpenseType.objects.none(),
        empty_label="-- Select an Expense Type --",
        widget=DisabledPlaceholderSelect(attrs={'class': 'form-input'})
    )

    def __init__(self, *args, expense_types=None, **kwargs):
        super().__init__(*args, **kwargs)
        if expense_types:
            self.fields["expense_type"].queryset = expense_types

class EditProjectExpense(forms.Form):
    new_name = forms.CharField(
        label="New Name",
        widget=forms.TextInput(attrs={'class': 'form-input'})
    )

    def __init__(self, *args, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        if instance:
            self.initial["new_name"] = instance.name