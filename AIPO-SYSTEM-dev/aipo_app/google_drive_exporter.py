import io
import pickle
import re

from django.conf import settings
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from google.auth.transport.requests import Request


_SCOPES = [
    "https://www.googleapis.com/auth/drive",
]
TOKEN_FILE = "credentials/token.pickle"

DEFAULT_DRIVE_FOLDER_ID = "13T2oKjmX2nlndk2v3iQurz5I4wqMbMVe"       # AIPO-ALRS Drive, Attendance Sheet folder
# This is open to change for the official hand-off

_MAIN_FOLDER_NAME = "AIPO-ALRS"
_main_folder_id_cache = None

def extract_folder_id(folder_link_or_id):
    """
    Accept either a raw Drive folder ID or a full Drive folder URL
    (e.g. https://drive.google.com/drive/folders/<ID>?usp=sharing)
    and return just the folder ID.
    """
    value = folder_link_or_id.strip()

    match = re.search(r"/folders/([a-zA-Z0-9_-]+)", value)
    if match:
        return match.group(1)

    if re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        return value

    raise ValueError(f"Could not parse a Google Drive folder ID from: {folder_link_or_id}")


def get_drive_service(use_oauth=False):
    """
    Get a Google Drive service instance.

    Args:
        use_oauth (bool): If True, use OAuth credentials (current user's Google account).
                         If False (default), use service account credentials (system-wide access).

    Usage:
    - Service account (default): Folder/project creation, bulk operations
      drive_service = get_drive_service()

    - OAuth: User file uploads, accessing user's own Drive
      drive_service = get_drive_service(use_oauth=True)

    WARNING: Changing this default impacts all get_drive_service() calls without explicit args.
    Always specify use_oauth explicitly when the behavior matters.
    """
    if use_oauth:
        with open(TOKEN_FILE, "rb") as file:
            creds = pickle.load(file)

        if creds.expired and creds.refresh_token:
            creds.refresh(Request())

            with open(TOKEN_FILE, "wb") as file:
                pickle.dump(creds, file)

        if not creds.valid:
            raise RuntimeError(
                "Google OAuth credentials are invalid. "
                "Please reconnect your Google account."
            )
    else:
        creds = service_account.Credentials.from_service_account_file(
            str(settings.GOOGLE_SERVICE_ACCOUNT_PATH),
            scopes=_SCOPES,
        )

    return build("drive", "v3", credentials=creds)


def find_main_drive_folder(folder_name=_MAIN_FOLDER_NAME):
    """
    Look up the root Drive folder shared with the service account by name, instead
    of relying on a hardcoded file ID. Falls back to DEFAULT_DRIVE_FOLDER_ID if the
    search finds nothing (or more than one folder with that name), since at that
    point there's no reliable way to pick the right one automatically.
    """
    global _main_folder_id_cache
    if _main_folder_id_cache:
        return _main_folder_id_cache

    drive_service = get_drive_service()
    escaped_name = folder_name.replace("'", "\\'")

    results = drive_service.files().list(
        q=(
            f"name = '{escaped_name}' "
            "and mimeType = 'application/vnd.google-apps.folder' "
            "and sharedWithMe = true "
            "and trashed = false"
        ),
        fields="files(id, name)",
        supportsAllDrives=True,
        includeItemsFromAllDrives=True,
    ).execute()

    matches = results.get("files", [])
    if len(matches) == 1:
        _main_folder_id_cache = matches[0]["id"]
        return _main_folder_id_cache

    return DEFAULT_DRIVE_FOLDER_ID


def get_or_create_subfolder(parent_id, name):
    """
    Find a subfolder by name directly under parent_id, creating it if missing.
    Lets callers navigate the Drive structure (e.g. Projects/Attendance/Templates)
    relative to the main folder instead of hardcoding every subfolder's file ID.
    """
    drive_service = get_drive_service()
    escaped_name = name.replace("'", "\\'")

    results = drive_service.files().list(
        q=(
            f"name = '{escaped_name}' "
            f"and '{parent_id}' in parents "
            "and mimeType = 'application/vnd.google-apps.folder' "
            "and trashed = false"
        ),
        fields="files(id, name)",
        supportsAllDrives=True,
        includeItemsFromAllDrives=True,
    ).execute()

    matches = results.get("files", [])
    if matches:
        return matches[0]["id"]

    return create_drive_folder(name, parent_folder_id=parent_id)["id"]


def upload_workbook_to_google_sheet(
    workbook,
    filename,
    parent_folder_link_or_id,
):
    if not parent_folder_link_or_id:
        raise ValueError("A Google Drive destination folder is required.")

    parent_folder_id = extract_folder_id(parent_folder_link_or_id)

    excel_buffer = io.BytesIO()
    workbook.save(excel_buffer)
    excel_buffer.seek(0)

    # Use OAuth credentials, not the service account.
    drive_service = get_drive_service(use_oauth=True)

    file_metadata = {
        "name": filename,
        "mimeType": "application/vnd.google-apps.spreadsheet",
        "parents": [parent_folder_id],
    }

    media = MediaIoBaseUpload(
        excel_buffer,
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        resumable=False,
    )

    uploaded_file = drive_service.files().create(
        body=file_metadata,
        media_body=media,
        fields="id, webViewLink",
        supportsAllDrives=True,
    ).execute()

    return uploaded_file["webViewLink"]


def upload_file_to_drive(file_obj, filename, mime_type, parent_folder_id=None):
    drive_service = get_drive_service()

    file_metadata = {
        "name": filename,
        "parents": [parent_folder_id or DEFAULT_DRIVE_FOLDER_ID],
    }

    media = MediaIoBaseUpload(
        file_obj,
        mimetype=mime_type,
        resumable=False,
    )

    uploaded_file = drive_service.files().create(
        body=file_metadata,
        media_body=media,
        fields="id, webViewLink",
        supportsAllDrives=True,
    ).execute()

    return uploaded_file


def create_drive_folder(folder_name, parent_folder_id=None):
    drive_service = get_drive_service()

    file_metadata = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
    }

    parent = parent_folder_id or DEFAULT_DRIVE_FOLDER_ID
    if parent:
        file_metadata["parents"] = [parent]

    folder = drive_service.files().create(
        body=file_metadata,
        fields="id, webViewLink",
        supportsAllDrives=True,
    ).execute()

    return folder


def get_drive_file(file_id, fields="id, name, mimeType, webViewLink, modifiedTime, trashed"):
    drive_service = get_drive_service()

    return drive_service.files().get(
        fileId=file_id,
        fields=fields,
        supportsAllDrives=True,
    ).execute()


def rename_drive_file(file_id, new_name):
    drive_service = get_drive_service()

    return drive_service.files().update(
        fileId=file_id,
        body={"name": new_name},
        fields="id, name, webViewLink",
        supportsAllDrives=True,
    ).execute()


def delete_drive_file(file_id):
    drive_service = get_drive_service()

    return drive_service.files().delete(
        fileId=file_id,
        supportsAllDrives=True,
    ).execute()

# Add this to check which account is being used
def get_oauth_user_info():
    drive_service = get_drive_service(use_oauth=True)
    try:
        about = drive_service.about().get(
            fields="user, storageQuota",
            supportsAllDrives=True
        ).execute()
        user = about.get('user', {})
        quota = about.get('storageQuota', {})
        
        print(f"OAuth User: {user.get('emailAddress', 'Unknown')}")
        print(f"Storage used: {quota.get('usage', 'Unknown')}")
        print(f"Storage limit: {quota.get('limit', 'Unknown')}")
        
        return user, quota
    except Exception as e:
        print(f"Error getting user info: {e}")
        return None, None