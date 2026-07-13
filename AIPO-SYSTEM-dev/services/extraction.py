import base64
import io
import json
import logging
import os
import re
import time

from google import genai
from google.genai import types
from pdf2image import convert_from_bytes
import ollama

logger = logging.getLogger(__name__)

RECEIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "receipts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "vendor": {
                        "type": "string",
                        "description": "Merchant/vendor name",
                    },
                    "date": {
                        "type": "string",
                        "description": "Transaction date in YYYY-MM-DD format",
                    },
                    "invoice_number": {
                        "type": "string",
                        "description": "Receipt/invoice number",
                    },
                    "amount_total": {
                        "type": "string",
                        "description": "Total amount paid as a number string (e.g. '15.99'), or 'UNREADABLE' if present but unclear",
                    },
                    "subtotal": {
                        "type": "string",
                        "description": "Subtotal before tax as a number string, or 'UNREADABLE' if present but unclear",
                    },
                    "vat_amount": {
                        "type": "string",
                        "description": "VAT/tax amount as a number string, or 'UNREADABLE' if present but unclear",
                    },
                    "payment_method": {
                        "type": "string",
                        "description": "e.g., CASH, CARD, CHECK",
                    },
                    "cashier": {
                        "type": "string",
                        "description": "Cashier name or ID if visible",
                    },
                    "buyer_name": {"type": "string"},
                    "buyer_address": {"type": "string"},
                    "buyer_tin": {
                        "type": "string",
                        "description": "Buyer TIN/tax ID if visible",
                    },
                    "store_registration_name": {"type": "string"},
                    "store_tin": {
                        "type": "string",
                        "description": "Store TIN/tax ID",
                    },
                    "store_address": {"type": "string"},
                    "transaction_time": {
                        "type": "string",
                        "description": "HH:MM:SS format if visible",
                    },
                    "category": {
                        "type": "string",
                        "description": (
                            "Inferred expense category (e.g., supplies, meals, travel, "
                            "personal care, equipment, fuel, utilities, other)"
                        ),
                    },
                    "number_of_items": {
                        "type": "string",
                        "description": "Number of items as a string, or 'UNREADABLE' if present but unclear",
                    },
                    "other_fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field_name": {
                                    "type": "string",
                                    "description": "Descriptive key (e.g., license_plate, policy_number)",
                                },
                                "value": {
                                    "type": "string",
                                    "description": "The field value as a string, or 'UNREADABLE' if present but unclear",
                                },
                            },
                            "required": ["field_name", "value"],
                        },
                        "description": (
                            "Non-standard fields as an array of {field_name, value} objects. "
                            'Example: [{"field_name": "license_plate", "value": "ABC 123"}, '
                            '{"field_name": "authorization_code", "value": "AUTH999"}]. '
                            "Use for: license_plate, policy_number, authorization_code, "
                            "environmental_fee, barcode, regulatory IDs, custom vendor fields."
                        ),
                    },
                },
                "required": ["vendor", "amount_total", "date"],
            },
        }
    },
}

GEMINI_PROMPT = (
    "You are extracting receipt data for automated document processing.\n\n"
    "CRITICAL INSTRUCTIONS:\n"
    "1. IGNORE all individual line items and itemized details completely.\n"
    "2. Extract ONLY totals and top-level metadata (NO line items).\n"
    "3. For ANY field that is present on the receipt but too faded, unclear, or illegible to read, "
    "output 'UNREADABLE' instead of guessing or omitting it.\n\n"
    "Extract ONLY these fields:\n"
    "- Vendor/merchant name (REQUIRED — output 'UNREADABLE' if too faded to read)\n"
    "- Transaction date in YYYY-MM-DD format (REQUIRED — output 'UNREADABLE' if too faded to read)\n"
    "- Receipt/invoice number\n"
    "- Total amount / Grand Total (REQUIRED — output 'UNREADABLE' if too faded to read)\n"
    "- Subtotal before tax (if visible)\n"
    "- Tax/VAT amount (if visible)\n"
    "- Payment method (if visible)\n"
    "- Cashier name (if visible)\n"
    "- Buyer details: name, address, TIN (if visible)\n"
    "- Store details: registration name, TIN, address (if visible)\n"
    "- Transaction time in HH:MM:SS format (if visible)\n"
    "- Number of items (if visible)\n"
    "- Inferred expense category (supplies, meals, travel, personal care, equipment, fuel, utilities, other)\n\n"
    "For non-standard metadata (license plate, policy number, authorization code, etc.),\n"
    "place in 'other_fields' as {field_name, value} objects. Use 'UNREADABLE' if the value cannot be read.\n\n"
    "DO NOT EXTRACT:\n"
    "- Individual line items (products/services with qty and unit price)\n"
    "- Line-by-line itemized costs\n"
    "- Item descriptions or item-level details\n\n"
    "MULTI-RECEIPT HANDLING:\n"
    "If a single page/image contains multiple distinct receipts (including faded, partially visible, "
    "or hard-to-read ones), extract metadata, subtotal, and total for EACH receipt individually as "
    "separate entries in the 'receipts' array. Use 'UNREADABLE' for any fields that cannot be clearly read.\n\n"
    "Return ONLY a JSON object matching the schema. Do not include markdown backticks or preamble."
)

OLLAMA_PROMPT = (
    "Extract receipt totals and metadata ONLY (NO line items). "
    "IGNORE all itemized list details completely. "
    "Return ONLY valid JSON, no extra text or markdown.\n"
    'Include: vendor, date (YYYY-MM-DD), invoice_number, amount_total, '
    'subtotal, vat_amount, payment_method, cashier, buyer/store details, '
    'transaction_time, category, other_fields.\n'
    "If any field is present but too faded or unclear to read, output UNREADABLE for that field.\n"
    "If multiple receipts are shown, add one object per receipt, using UNREADABLE for unreadable fields."
)


def check_ollama_running(base_url="http://127.0.0.1:11434", timeout=2):
    """Quick health check to validate Ollama is running before fallback."""
    try:
        import requests
        resp = requests.get(f"{base_url}/api/tags", timeout=timeout)
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Ollama health check failed: {e}")
        return False


_OLLAMA_DPI_STEPS = [150, 100, 72]
_OLLAMA_MAX_DIM = 1024


def pdf_to_images(pdf_bytes, dpi=200):
    """Convert PDF to images in-memory (no temp files)."""
    return convert_from_bytes(pdf_bytes, dpi=dpi)


def _call_ollama(pdf_name: str, images: list) -> list[dict]:
    """
    Encode images for Ollama, call qwen2.5vl:7b, and return a list of receipt dicts.
    Raises on any Ollama error or unparseable response so the caller can retry.
    """
    img_b64_list = []
    for idx, img in enumerate(images):
        thumb = img.copy()
        thumb.thumbnail((_OLLAMA_MAX_DIM, _OLLAMA_MAX_DIM))
        w, h = thumb.size
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=80)
        size_kb = len(buf.getvalue()) // 1024
        logger.debug(f"[{pdf_name}] Ollama image[{idx}]: {w}x{h} px, ~{size_kb} KB")
        img_b64_list.append(base64.b64encode(buf.getvalue()).decode())

    logger.debug(
        f"[{pdf_name}] Sending {len(img_b64_list)} image(s) to Ollama qwen2.5vl:7b..."
    )

    response = ollama.generate(
        model="qwen2.5vl:7b",
        prompt=OLLAMA_PROMPT,
        images=img_b64_list,
        stream=False,
    )

    raw = response["response"].strip()
    logger.debug(f"[{pdf_name}] Ollama raw response length: {len(raw)} chars")

    json_match = re.search(r"\{(?:[^{}]|(?:\{[^{}]*\}))*\}", raw, re.DOTALL)
    if not json_match:
        raise ValueError(f"No JSON object found in Ollama response. Raw: {raw[:300]!r}")

    json_str = json_match.group(0).strip()
    try:
        result = json.loads(json_str)
    except json.JSONDecodeError as e:
        logger.debug(f"[{pdf_name}] JSON parsing failed: {e}. Attempting recovery...")
        depth = 0
        for i, char in enumerate(json_str):
            if char == '{':
                depth += 1
            elif char == '}':
                depth -= 1
                if depth == 0:
                    json_str = json_str[:i+1]
                    break
        try:
            result = json.loads(json_str)
        except json.JSONDecodeError as e2:
            raise ValueError(f"Failed to parse Ollama JSON response: {e2}. Raw: {json_str[:200]!r}")

    if "receipts" in result:
        receipts = result["receipts"]
    elif "vendor" in result:
        receipts = [result]
    else:
        logger.debug(
            f"[{pdf_name}] Ollama returned JSON but no receipts/vendor keys. "
            f"Keys: {list(result.keys())}"
        )
        receipts = []

    # Strip out "items" field if somehow present (safety check for total_only mode)
    for receipt in receipts:
        receipt.pop("items", None)

    return receipts


def extract_from_single_pdf(pdf_bytes, pdf_name="<unknown>", dpi=200):
    """
    Extract receipt totals and metadata from PDF bytes using Gemini, with Ollama fallback.

    Converts all PDF pages to images in-memory, sends a single Gemini call with the
    receipt schema, then falls back to Ollama if Gemini fails (after validating Ollama
    is running). Raises RuntimeError if both fail.

    Args:
        pdf_bytes: raw bytes of the PDF file
        pdf_name: display name used in log messages
        dpi: image resolution passed to pdf_to_images (default 200)

    Returns:
        tuple: (receipts_list, elapsed_seconds, model_used_str)
            - receipts_list: list of receipt dicts (totals and metadata only)
            - elapsed_seconds: float seconds elapsed for extraction
            - model_used_str: "Gemini" or "Ollama"
    """
    start_time = time.time()
    api_key = os.getenv("GEMINI_API_KEY")
    logger.debug(f"[{pdf_name}] GEMINI_API_KEY present: {bool(api_key)}")

    logger.debug(f"[{pdf_name}] Converting PDF to images (dpi={dpi})...")
    images = pdf_to_images(pdf_bytes, dpi=dpi)
    logger.debug(f"[{pdf_name}] Generated {len(images)} image(s)")

    gemini_error = None

    if api_key:
        logger.debug(f"[{pdf_name}] Calling Gemini (gemini-2.5-flash) with {len(images)} image(s)...")
        try:
            client = genai.Client(api_key=api_key)

            parts = []
            for img in images:
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                parts.append(
                    types.Part.from_bytes(data=buf.getvalue(), mime_type="image/png")
                )
            parts.append(types.Part.from_text(text=GEMINI_PROMPT))

            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=types.Content(role="user", parts=parts),
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=RECEIPT_SCHEMA,
                    temperature=0.1,
                ),
            )

            logger.debug(f"[{pdf_name}] Gemini responded, parsing JSON...")
            result = json.loads(response.text)
            receipts = result.get("receipts", [])
            elapsed = time.time() - start_time
            logger.debug(f"[{pdf_name}] Gemini SUCCESS — extracted {len(receipts)} receipt(s) in {elapsed:.2f}s")
            return receipts, elapsed, "Gemini"

        except Exception as e:
            error_msg = str(e).lower()
            if any(keyword in error_msg for keyword in ["resource exhausted", "quota", "rate limit", "429", "credit"]):
                gemini_error = "Gemini credits exhausted / Quota limit reached."
                logger.error(f"[{pdf_name}] {gemini_error}")
            else:
                gemini_error = str(e)
                logger.error(f"[{pdf_name}] Gemini FAILED: {e}")
    else:
        gemini_error = "GEMINI_API_KEY not set in environment"
        logger.debug(f"[{pdf_name}] Skipping Gemini — {gemini_error}")

    # Ollama fallback
    logger.debug(f"[{pdf_name}] Checking Ollama health at http://127.0.0.1:11434...")
    ollama_check_error = None
    try:
        ollama_ok = check_ollama_running()
        logger.debug(f"[{pdf_name}] Ollama health check result: {ollama_ok}")
    except Exception as e:
        ollama_ok = False
        ollama_check_error = str(e)
        logger.error(f"[{pdf_name}] Ollama health check raised exception: {e}", exc_info=True)

    if not ollama_ok:
        if ollama_check_error is None:
            ollama_check_error = "health endpoint returned non-200 or connection refused"
        msg = (
            f"[{pdf_name}] Both extractors failed. "
            f"Gemini: {gemini_error}. "
            f"Ollama check: {ollama_check_error}"
        )
        logger.error(msg)
        raise RuntimeError(msg)

    logger.debug(f"[{pdf_name}] Ollama is healthy — starting fallback extraction...")

    last_ollama_error = None
    tried_dpis = []

    for attempt_dpi in _OLLAMA_DPI_STEPS:
        if attempt_dpi >= dpi:
            attempt_images = images
        else:
            logger.debug(
                f"[{pdf_name}] Re-converting at {attempt_dpi} DPI for Ollama retry..."
            )
            attempt_images = pdf_to_images(pdf_bytes, dpi=attempt_dpi)

        tried_dpis.append(attempt_dpi if attempt_dpi < dpi else dpi)

        try:
            receipts = _call_ollama(pdf_name, attempt_images)
            elapsed = time.time() - start_time
            logger.debug(
                f"[{pdf_name}] Ollama SUCCESS at DPI={tried_dpis[-1]} — "
                f"{len(receipts)} receipt(s) in {elapsed:.2f}s"
            )
            return receipts, elapsed, "Ollama"
        except Exception as e:
            last_ollama_error = str(e)
            if attempt_dpi == _OLLAMA_DPI_STEPS[-1]:
                break
            logger.warning(
                f"[{pdf_name}] Ollama failed at DPI={tried_dpis[-1]}: {e}. "
                f"Retrying at lower DPI..."
            )

    msg = (
        f"[{pdf_name}] Both extractors failed. "
        f"Gemini: {gemini_error}. "
        f"Ollama (tried DPIs {tried_dpis}): {last_ollama_error}"
    )
    logger.error(msg)
    raise RuntimeError(msg)


def batch_extract_from_pdfs(pdf_files):
    """
    Extract receipt totals and metadata from multiple uploaded PDF files sequentially.

    Processes each PDF independently — a failure on one does not block others.
    Gemini is called once per PDF (all pages in a single call). Ollama is used
    as fallback only if Gemini fails and Ollama passes its health check.

    Args:
        pdf_files: list of Django UploadedFile objects (must be .pdf)

    Returns:
        tuple (receipts, errors, file_metadata):
            receipts: flat list of all successfully extracted receipt dicts
            errors:   list of {"pdf_name": str, "error": str} for failed PDFs
            file_metadata: list of {"pdf_name": str, "model_used": str, "elapsed_seconds": float}

    Example:
        receipts, errors, metadata = batch_extract_from_pdfs(request.FILES.getlist("receipt_pdfs"))
        # receipts = [{"vendor": "Watson's", ...}, {"vendor": "SM", ...}]
        # metadata = [{"pdf_name": "receipt1.pdf", "model_used": "Gemini", "elapsed_seconds": 2.45}]
    """
    all_receipts = []
    errors = []
    file_metadata = []

    for pdf_file in pdf_files:
        pdf_name = pdf_file.name
        try:
            pdf_bytes = pdf_file.read()
            receipts, elapsed, model_used = extract_from_single_pdf(pdf_bytes, pdf_name)
            all_receipts.extend(receipts)
            file_metadata.append({
                "pdf_name": pdf_name,
                "model_used": model_used,
                "elapsed_seconds": elapsed,
            })
        except Exception as e:
            logger.error(f"Failed to process {pdf_name}: {e}")
            errors.append({"pdf_name": pdf_name, "error": str(e)})

    return all_receipts, errors, file_metadata
