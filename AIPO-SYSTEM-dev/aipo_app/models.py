# !IMPORTANT NOTICE (DO NOT DELETE)!
# Any changes made to here will require at best simply making migrations and migrating
# Any serious changes made to here will at worst require you to delete your current database file.
# This will make you do all the processes again (this includes setting the google login, making objects previously made, superuser stuff, and other things that are dependent on the database storing the info)

from django.db import models

# NEW! Relevant for project creation (and template mapping eventually, once that's implemented properly)
class Checklist(models.Model):
    file_name = models.CharField(max_length=255)
    updated_date = models.DateField() # Reverted. 
    file_link = models.CharField(max_length=255)
    extracted_text = models.TextField(null=True, blank=True)

    def __str__(self):
        return self.file_name

class Project(models.Model):
    STATUS_CHOICES = [('ongoing','Ongoing'),('ended','Ended')]
    
    checklist = models.ForeignKey(
        Checklist,
        on_delete=models.PROTECT,
        related_name='projects') # Will follow the requirements generated from here
    name = models.CharField(max_length=255) 
    leader = models.CharField(max_length=255)
    start_date = models.DateField() # New: Serves as the actual Start date of the project
    end_date = models.DateField(null=True, blank=True) # New: Serves as the actual End date of the project. Can remain blank upon project creation, or be filled, which automatically sets Project status to 'ended'
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='ongoing')
    drive_link = models.CharField(max_length=255) # Replaces: drive_folder_id. Same functionality, just different naming
    date_created = models.DateTimeField(auto_now_add=True)
    date_updated = models.DateTimeField(null=True, blank=True) # No longer auto_now. Will deliberately update it on backend, since last_opened_at shares a similar premise yet different trigger. Changes when Project (and all under it) undergoes changes
    last_opened_at = models.DateTimeField(null=True, blank=True) # New: Self_explanatory. Changes upon user visitation of project page (maybe all the pages connected to it too, however unlikely that they enter those pages first ala url tricks...will code that side-part)
    details = models.TextField(default="Insert project description (and change other things) through the edit button!") # New: Serves as project description/summary. Starts off with the default insert stuff here. Can only be changed through editing the project.

    def __str__(self):
        return self.name

class ReportingPeriod(models.Model):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="reporting_periods") # It got rearranged, no difference here.
    name = models.CharField(max_length=50) # Limit for css sake
    beginning_date = models.DateField()
    end_date = models.DateField()
    drive_link = models.CharField(max_length=255) # New: ...yeah this should have been obvious to add before pushing, but now its there.

    def __str__(self):
        return self.name

# NEW! Typically extracted upon checklist creation. Serves as the possible types of expenses that a project may have, of which they refer to the checklist
class ExpenseType(models.Model):
    checklist = models.ForeignKey(
        Checklist,
        on_delete=models.PROTECT,
        related_name="expense_types"
    )
    name = models.CharField(max_length=255)
    
    def __str__(self):
        return self.name

# REPLACES Expense. Naming is deliberate to avoid confusion with ExpenseType. 
class ProjectExpense(models.Model):
    reporting_period = models.ForeignKey(
        ReportingPeriod,
        on_delete=models.CASCADE,
        related_name="expenses"
    )
    expense_type = models.ForeignKey(
        ExpenseType,
        on_delete=models.PROTECT,
        related_name="related_expenses") # Officially transformed into foreign key. Depicts the type of expense this expense is
    name = models.CharField(max_length=255)
    drive_link = models.CharField(max_length=255) # New: <copy+paste ReportingPeriod comment
    updated_date = models.DateTimeField(auto_now=True) # New: Any changes? This triggers

    def __str__(self):
        return self.name

# NEW! Typically starts existing upon an ExpenseType is created. Will affect the kinds of files that can be uploaded/generated for a project, of which will be dependent on the checklist the project is linked towards
class ExpenseRequirement(models.Model):
    expense_type = models.ForeignKey(
        ExpenseType,
        on_delete=models.CASCADE,
        related_name="requirements"
    )
    requirement_kind = models.CharField(max_length=255) # Essentially it's name (i.e. Disbursement Voucher)
    is_automatable = models.CharField(max_length=255, default='upload') # If on, then a TemplateMapping should be connected to it
    inputs_or_description = models.TextField(null=True, blank=True) # ...not yet used, but will be for additional comments + directions for this kind of requirement

    def __str__(self):
        return self.requirement_kind

# REPLACES Requirement. Naming is deliberate to avoid confusion with ExpenseRequirement. Will exist upon ProjectExpense creation
class ProjectFile(models.Model):
    # Is this subject to change?
    # For clarification, since there are expense_requirement, serving as a way to classify this files in more specific manner
    # Will these serve as general classifications instead?
    CATEGORY_CHOICES = [
        ("attendance", "Attendance"),
        ("reimbursement", "Reimbursement"),
        ("other", "Other"),
    ]

    # NO LONGER EXISTS: project. It will have the two variables below this comment as the foreign keys, as it is more directly connected to those two than just project.
    project_expense = models.ForeignKey(
        ProjectExpense,
        on_delete=models.CASCADE,
        related_name="files") # NEW: Under which of the project's expenses is this file under
    expense_requirement = models.ForeignKey(
        ExpenseRequirement,
        on_delete=models.PROTECT,
        related_name="related_files") # NEW: Basically, what requirement does this file fulfill. If ExpenseType serves as a classifier for ProjectExpense, then ExpenseRequirement serves the same role for ProjectFile
    google_file_id = models.CharField(max_length=255, null=True, blank=True) # As it exists upon ProjectExpense creation, it can remain empty until a file is provided to the drive via the system. Helps in tracking file existence.
    file_name = models.CharField(max_length=255, null=True, blank=True) # Replaces: name. No other role changes. <copy+paste comment on google_file_id>
    mime_type = models.CharField(max_length=255, null=True, blank=True) # <copy+paste comment on google_file_id>
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="other") # Honestly unsure how to tackle this one. Should it be relevant? Will depend on CATEGORY_CHOICES I guess
    web_view_link = models.URLField(blank=True, null=True) # <copy+paste comment on google_file_id> #NGL, should this be gone?
    date_modified = models.DateTimeField(null=True, blank=True) # <copy+paste comment on google_file_id>
    is_fulfilled = models.BooleanField(default=False) # NEW: Okay, it tells if it is tracking a file.

    def __str__(self):
        if self.file_name:
            return self.file_name
        return "EMPTY FILE"

# From fix/only-sum-receipts...whoever made it/familiar with it, replace this comment with what it is for please.
class Batch(models.Model):
    EXTRACTION_MODE_CHOICES = [
        ("total_only", "Total Only"),
        ("line_items", "Line Items"),
    ]

    extraction_mode = models.CharField(
        max_length=20,
        choices=EXTRACTION_MODE_CHOICES,
        default="total_only",
    )
    created_at = models.DateTimeField(auto_now_add=True)