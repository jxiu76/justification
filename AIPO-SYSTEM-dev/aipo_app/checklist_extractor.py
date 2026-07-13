import base64
import json
import re
import time
import ollama
import openpyxl
import gspread
import pandas as pd
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from datetime import datetime, timedelta

from google.oauth2 import service_account
from googleapiclient.discovery import build
from google import genai
from google.genai import types

import django
from django.conf import settings

MAIN_INSTRUCTIONS = """
The given dictionary is extracted from a Google Sheets file that serves as an expense requirement checklist.
Each dictionary key is a title of a worksheet, of which is paired with the contents of the worksheet, represented as a list of row contents.
Extract the titles of the worksheets, and the names of the requirements, which are found in the contents of the worksheet.

Output the extracted results in the following format (contents within {} are to be filled with the relevant extracted results):
{SHEET 1 TITLE}
1 {REQUIREMENT 1 of SHEET 1}
2 {REQUIREMENT 2 of SHEET 1}
...
{SHEET 2 TITLE}
1 {REQUIREMENT 1 of SHEET 2}
2 {REQUIREMENT 2 of SHEET 2}
...
{SHEET 3 TITLE}
1 {REQUIREMENT 1 of SHEET 3}
2 {REQUIREMENT 2 of SHEET 3}
"""

OLLAMA_MODEL = "qwen2.5vl:7b"

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def _get_credentials():
    return service_account.Credentials.from_service_account_file(
        str(settings.GOOGLE_SERVICE_ACCOUNT_PATH),
        scopes=_SCOPES,
    )

def _is_quota_error(exc):
    msg = str(exc).lower()
    if any(kw in msg for kw in ("resource_exhausted", "quota", "429", "rate limit", "billing")):
        return True
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return status_code == 429

# For Google Sheets API utilization instead of gspread library
def get_sheet_service():
    return build("sheets", "v4", credentials=_get_credentials())

# Involved with Google Sheets API version of get_sheet_data
def col_num_to_letter(n):
    result = ""
    while n:
        n, remainder = divmod(n - 1, 26)
        result = chr(65 + remainder) + result
    return result

def get_sheet_data(file_link):
    creds = _get_credentials()
    client = gspread.authorize(creds)

    sheet = client.open_by_key(file_link)
    worksheets = sheet.worksheets()
    visible_worksheets = [ws for ws in worksheets if not ws.isSheetHidden]
    file_data = {}
    for tab, worksheet in enumerate(visible_worksheets):
        file_data[worksheet.title] = worksheet.get_all_values()
        print(file_data[worksheet.title]) # Can comment out now, but remained for debugging
    
    return json.dumps(file_data)

    """
    ALTERNATIVELY GOOGLE SHEETS API (WILL FIGURE OUT WHICH ONE WORKS BETTER, CURRENT ASSUMPTION IS THAT BOTH WORK AND CAN TACKLE RESTRICTED...TO CERTAIN EXTENTS)
    COULD BE REWORKED AS THIS VERSION HAS A LOT OF DEMANDS TO THE API, POTENTIALLY CAUSING MORE CREDIT CONSUMPTION THAN NECESSARY

    sheet_service = get_sheet_service()

    result = sheet_service.spreadsheets().get(
        spreadsheetId=file_link
    ).execute()

    file_data = {}
    for sheet in result.get("sheets",[]):
        if not ('hidden' in sheet['properties'].keys()):
            a = sheet_service.spreadsheets().values().get(
                spreadsheetId=file_link,
                range=sheet['properties']['title']
            ).execute()

            values = a.get("values", [])

            last_row = len(values)
            last_col = max((len(row) for row in values), default=0)

            last_col_letter = col_num_to_letter(last_col)
            dynamic_range = f"{sheet['properties']['title']}!A1:{last_col_letter}{last_row}"
            
            a = sheet_service.spreadsheets().values().get(
                spreadsheetId=file_link,
                range=dynamic_range
            ).execute()

            sheet_data = a.get("values",[])

            for count, row in enumerate(sheet_data):
                if len(row) != last_col:
                    i = len(row)
                    while i<last_col:
                        row.append("")
                        i+=1
                sheet_data[count] = row
                

            file_data[sheet['properties']['title']] = sheet_data
            
    return json.dumps(file_data)
    """

def extract_expenses_and_requirements(file_link, api_key):
    client = genai.Client(api_key=api_key)
    response = None
    sheetcontent = get_sheet_data(file_link)

    print("GEMINI")
    for attempt in range(7):
        try:
            contents = [
                sheetcontent
            ]
            contents.append(MAIN_INSTRUCTIONS)

            response = client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="text/plain",
                    temperature=0.1
                )
            )
            break

        except Exception as e:
            if "503" in str(e) and attempt < 6:
                time.sleep((2 ** attempt) * 5)
                continue
            raise
            """
            THE PLANNED ALTERNATIVE ROUTE
            else:
                print("Crap")
                return fallback_extract_expenses_and_requirements(sheetcontent)
            """

    if response is None:
        return fallback_extract_expenses_and_requirements(sheetcontent)
    else:
        return response.text

    """
    WOULD THIS BE BETTER THAN THE ONE UNCOMMENTED? THE ABOVE IS THE PLANNED CHANGE, THE COMMENTED IS THE OLD ONE

    if response is None:
        print("NOPE")
        raise Exception("Gemini did not return a response.")

    return response.text
    """

# An attempt to do ollama fallback. NOT FINALIZED, but it is the most worked-on version
def fallback_extract_expenses_and_requirements(sheetdata):
    # !BELOW SERVE AS INSTRUCTIONS FOR OLLAMA SPECIFICALLY!

    OLLAMA_INSTRUCTIONS = f"""
        The spreadsheet data you will be working with: {sheetdata}

        User request:
        This given dictionary is extracted from a Google Sheets file that serves as an expense requirement checklist.
        Each dictionary key is a title of a worksheet, of which is paired with the contents of the worksheet, represented as a list of row contents.
        Extract the titles of the worksheets, and the names of the requirements, which are found in the contents of the worksheet.

        Output the extracted results in the format following this sentence (contents within [] are to be filled with the relevant extracted results).

        [SHEET 1 TITLE]
        1 [REQUIREMENT 1 from SHEET 1]
        2 [REQUIREMENT 2 from SHEET 1]
        ...
        [SHEET 2 TITLE]
        1 [REQUIREMENT 1 from SHEET 2]
        2 [REQUIREMENT 2 from SHEET 2]
        ...
        [SHEET 3 TITLE]
        1 [REQUIREMENT 1 from SHEET 3]
        2 [REQUIREMENT 2 from SHEET 3]
        """


    print("OLLAMA")
    try:
        response = ollama.generate(
                model=OLLAMA_MODEL,
                system="""You are a helpful sheets-to-list transcriber. Analyze the given dictionary of arrays that represent the spreadsheet data. Be concise and accurate in representing the results in any given format.""",
                prompt=OLLAMA_INSTRUCTIONS,
                options={"temperature": 0.7, "num_predict": 512}
            )
        print(response)
        print(response["response"])
    except Exception as e:
        return "HAHAHAHAHAHAH"
    
    return response["response"]
