import os
import pickle
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from .google_drive_exporter import get_drive_service

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def categorize_file(filename):
    name = filename.lower()

    if "attendance" in name or "dtr" in name or "time record" in name:
        return "attendance"

    if "receipt" in name or "reimbursement" in name or "liquidation" in name:
        return "reimbursement"

    return "other"

# USABLE FOR FUTURE FORMS
def get_drive_files(folder_id):
    service = get_drive_service()

    query = f"'{folder_id}' in parents and trashed = false"

    results = service.files().list(
        q=query,
        fields="files(id, name, mimeType, webViewLink, modifiedTime)",
    ).execute()
    
    for i in results.get("files",[]):
        name, mime = i["name"], i["mimeType"]
        print(f"{name} of type {mime}")

    return results.get("files", [])