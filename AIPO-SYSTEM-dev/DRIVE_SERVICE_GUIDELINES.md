# Google Drive Service Credentials Guidelines

## Critical: Function Signature Change

**Before:** `get_drive_service(credtype=None)`  
**After:** `get_drive_service(use_oauth=False)`

This changed the parameter name and restored the default to service account (not OAuth).

---

## When to Use Each Credential Type

### Service Account (Default)
Use when the operation is system-wide or needs background access that doesn't depend on a specific user.

**Examples:**
- Creating project/reporting period/expense folders (views.py folder creation)
- Bulk folder operations
- System administrative tasks

```python
drive_service = get_drive_service()  # Uses service account
```

**Calls using this (correct for system operations):**
- forms.py: Project folder creation
- views.py: Project/reporting period/expense folder creation
- google_drive_exporter.py: Main folder lookup

---

### OAuth (User Credentials)
Use when the operation needs the currently logged-in user's Drive access.

**Examples:**
- User uploading their own files
- Accessing user-specific folders
- Storing files in user's personal Drive

```python
drive_service = get_drive_service(use_oauth=True)  # Uses OAuth
```

**Calls using this (explicitly set):**
- views.py:1287 - Uploading expense files under user's context
- google_drive_exporter.py:142 - Uploading workbook (user-initiated)
- google_drive_exporter.py:245 - Getting user info

---

## Recently Fixed Issues

### BROKEN CALL (Fixed in commit)
**Location:** views.py:1287  
**Before:** `get_drive_service(credtype="oauth")`  
**After:** `get_drive_service(use_oauth=True)`  
**Error:** Used old parameter name; would crash with `TypeError`

---

## Guidelines for Future Changes

**IMPORTANT:** If you modify `get_drive_service()`:

1. **Always be explicit about the default**
   - Don't change the default without team discussion
   - Changing it breaks all bare `get_drive_service()` calls silently

2. **Document your change**
   - Add to this file if you change behavior
   - Notify team members immediately

3. **Search for all calls before changing**
   ```bash
   grep -r "get_drive_service" --include="*.py"
   ```

4. **Test both paths**
   - Test service account operations (project creation)
   - Test OAuth operations (file upload)

---

## Current State

- Default restored to service account (original, safer behavior)  
- Broken call fixed to use `use_oauth=True`  
- Function has clear documentation  
- All existing calls still work as intended

**No action needed by other team members** unless you encounter issues with Drive operations.
