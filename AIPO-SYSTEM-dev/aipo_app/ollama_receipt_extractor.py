import base64
import json
import re
import ollama

def extract_receipt_data_ollama(image_file):
    image_bytes = image_file.read()
    img_b64 = base64.b64encode(image_bytes).decode()

    instructions = """
        Extract the main transaction details from this receipt. Return ONLY valid JSON:
        {
        "receipt_date": "Month DD, YYYY",
        "shop": "Merchant Name",
        "reference": "Invoice or Booking Number",
        "amount": "123.45"
        }
        """

    response = ollama.generate(
        model="qwen2.5vl:7b",
        prompt=instructions,
        images=[img_b64],
        stream=False
    )

    raw = response["response"].strip()
    json_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not json_match:
        raise ValueError("No valid JSON found in Ollama response.")
    
    return json.loads(json_match.group(0))