import json
from google import genai
from google.genai import types

def extract_receipt_data_gemini(image_file, api_key):
    image_bytes = image_file.read()
    client = genai.Client(api_key=api_key)

    instructions = """
        Extract the main transaction details from this receipt/invoice.
        Return ONLY valid JSON with no markdown formatting.
        Format:
        {
        "receipt_date": "Month DD, YYYY",
        "shop": "Merchant Name (e.g., Grab, Lalamove, Kenny Rogers)",
        "reference": "Invoice Number, OR Number, or Booking Code",
        "amount": "Total amount as a number (e.g., 876.00)"
        }
        """

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=types.Content(
            role="user",
            parts=[
                types.Part.from_bytes(data=image_bytes, mime_type=image_file.content_type or "image/jpeg"),
                types.Part.from_text(text=instructions),
            ]
        ),
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1)
    )

    return json.loads(response.text)