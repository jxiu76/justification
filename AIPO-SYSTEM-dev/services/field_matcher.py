"""
Generalized semantic field matcher for template application.

Maps extraction field names to template field names without hardcoded aliases.
Works for any template by tokenizing both sides and comparing canonical forms
via a synonym vocabulary.
"""
import re

# Maps any field-name token to its canonical group.
# Add entries here when new receipt schemas or template naming conventions appear.
SYNONYM_MAP = {
    # vendor / merchant
    "shop": "vendor", "merchant": "vendor", "store": "vendor",
    "supplier": "vendor", "retailer": "vendor", "seller": "vendor",
    "company": "vendor", "business": "vendor", "establishment": "vendor",
    # monetary total
    "cost": "amount", "price": "amount", "total": "amount",
    "sum": "amount", "fee": "amount", "charge": "amount",
    "value": "amount", "payment": "amount", "paid": "amount",
    "due": "amount", "payable": "amount",
    # invoice / reference number
    "ref": "invoice", "reference": "invoice", "receipt": "invoice",
    "num": "invoice", "id": "invoice", "code": "invoice",
    "voucher": "invoice", "document": "invoice",
    # description / item name
    # NOTE: bare "name" is deliberately excluded — it collides with any
    # *_name field (buyer_name, store_registration_name, ...), causing
    # "description" to falsely match those instead of the intended field.
    "desc": "description", "nature": "description",
    "product": "description", "service": "description", "particulars": "description",
    "label": "description", "title": "description",
    # quantity
    "qty": "quantity", "count": "quantity", "units": "quantity",
    "pcs": "quantity", "pieces": "quantity",
    # unit price
    "rate": "unit_price", "each": "unit_price",
    # date
    "period": "date", "day": "date",
    # buyer
    "purchaser": "buyer", "customer": "buyer", "client": "buyer",
    # address
    "addr": "address", "location": "address", "place": "address",
}

_STOP_WORDS = frozenset({"of", "the", "a", "an", "in", "per", "by", "for", "is", "or", "and", "at", "to", "no"})


def _tokenize(name: str) -> list[str]:
    """Split a field name into lowercase tokens, filtering stop words."""
    return [
        t for t in re.split(r"[_\s/\-]+", name.lower())
        if t and t not in _STOP_WORDS
    ]


def _canonical(name: str) -> frozenset[str]:
    """Tokenize and map each token to its canonical synonym group."""
    return frozenset(SYNONYM_MAP.get(t, t) for t in _tokenize(name))


def jaccard(a: str, b: str) -> float:
    """Semantic similarity of two field names via Jaccard on canonical tokens."""
    sa = _canonical(a)
    sb = _canonical(b)
    if not sa or not sb:
        return 0.0
    union = len(sa | sb)
    return len(sa & sb) / union if union else 0.0


def best_match(field_name: str, candidates, threshold: float = 0.3) -> tuple[str | None, float]:
    """
    Return (best_candidate_key, score) for the highest-scoring candidate.
    Returns (None, 0.0) if no candidate reaches threshold.
    """
    best_key = None
    best_score = 0.0
    for candidate in candidates:
        score = jaccard(field_name, candidate)
        if score > best_score:
            best_score = score
            best_key = candidate
    if best_score >= threshold:
        return best_key, best_score
    return None, 0.0
