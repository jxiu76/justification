import os
from .gemini_receipt_extractor import extract_receipt_data_gemini
from .ollama_receipt_extractor import extract_receipt_data_ollama


def _is_quota_error(exc):
    """Return True if the exception indicates Gemini quota/credit exhaustion."""
    msg = str(exc).lower()
    quota_keywords = ("resource_exhausted", "quota", "429", "rate limit", "billing")
    if any(kw in msg for kw in quota_keywords):
        return True
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return status_code == 429


def extract_receipt_data(image_file):
    """
    Extract receipt data using Gemini (default). Falls back to Ollama
    automatically when Gemini's quota or credits are exhausted.

    Returns a tuple: (data_dict, extractor_used)
    where extractor_used is "gemini" or "ollama".
    """
    api_key = os.getenv("GEMINI_API_KEY")

    if api_key:
        try:
            data = extract_receipt_data_gemini(image_file, api_key=api_key)
            return data, "gemini"
        except Exception as exc:
            if _is_quota_error(exc):
                # Reset file pointer so Ollama can read the same bytes
                image_file.seek(0)
            else:
                raise

    data = extract_receipt_data_ollama(image_file)
    return data, "ollama"