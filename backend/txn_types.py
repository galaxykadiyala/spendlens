"""Transaction typing and net-spend arithmetic.

Every statement row is stored with a positive ``amount`` and a ``txn_type``:

- ``debit``     ordinary purchase / cash withdrawal
- ``refund``    merchant credit returning a purchase
- ``cashback``  cashback / statement credit earned from the card
- ``reversal``  a charge undone by the bank (fee/surcharge/EMI reversal)
- ``fee``       annual/joining/processing/late/surcharge/GST-on-fee charges
- ``interest``  finance/interest charges
- ``payment``   card bill payment (never spend)
- ``unmatched_credit``  a credit with no explicit refund wording and no
  matching original debit; excluded from net spend pending review

Net spend is ``debits - refunds - cashback - reversals``, where a
refund must be explicit in the description or matched to its original
debit. Fees and interest are not purchases, so they sit outside net
spend and are added only in the net-cost view. Payments and unmatched
credits are excluded from both.
"""

import re
from collections import defaultdict
from datetime import datetime

TXN_TYPES = (
    "debit", "refund", "cashback", "reversal", "fee", "interest", "payment",
    "unmatched_credit", "duplicate_credit",
)
CREDIT_TYPES = frozenset(
    {"refund", "cashback", "reversal", "payment", "unmatched_credit",
     "duplicate_credit"})
# Credits that reduce spend (payments settle the bill; they are not spend).
SPEND_CREDIT_TYPES = frozenset({"refund", "cashback", "reversal"})

_PAYMENT_PATTERNS = (
    r"^payment\b",
    r"payment\s+(?:received|recieved|thank)",
    r"thank\s+you.*payment",
    r"payment\s*[-\u2013\u2014]\s*thank",
    r"\bbbPS\b",
    r"bill\s*desk.*(?:payment|pymt|paid)",
    r"\bcc\s+payment\b",
    r"card\s+payment",
    r"bill\s+payment",
    r"online\s+(?:trf|transfer|payment).*(?:pymt|payment)",
    r"online\s+payment",
    r"mobile\s+(?:banking\s+)?payment",
    r"internet\s+banking.*(?:payment|transfer)",
    r"\bib\s+(?:payment|fund\s+transfer)\b",
    r"fund\s+transfer",
    r"\b(?:neft|imps|rtgs|upi)\b.*\b(?:cr|credit|payment|pymt|transfer|received)\b",
    r"\b(?:neft|imps|rtgs)\s+(?:cr|credit)\b",
    r"imps\s+pmt",
    r"neft.*(?:payment|pymt)",
    r"autopay",
    r"auto\s*debit.*(?:payment|card)",
    r"direct\s+debit.*(?:payment|card)",
    r"payment\s+via",
    r"pay\s+via",
    r"payment/dp",
    r"payment\s+credit",
    r"amount\s+paid",
    r"cheque\s+(?:payment|received|deposit)",
    r"cash\s+(?:payment|deposit)\b.*(?:card|payment)?",
    r"payment\s+adjustment",
    r"credit\s+card\s+payment",
    # Bill-pay channels / transfer credits that settle the card. These
    # wordings often carry no literal "payment" (a bare channel name or
    # reference), which previously typed them as refunds and netted
    # them against spend.
    r"\bcred\b",
    r"\bbill\s*pay\b",
    r"\bcard\s+bill\b",
    r"payment\s+(?:from|against|towards|done)",
    r"(?:amount|funds?)\s+received",
    r"received\s+from",
    r"transfer\s+from",
    r"inward\s+(?:neft|imps|rtgs|transfer|credit)",
    r"^(?:neft|imps|rtgs|upi|bbps|ach|nach|ecs)\b",
    r"\b(?:ach|nach)\s+credit\b",
    r"standing\s+instruction",
    r"\bsi\s+payment\b",
    r"auto\s*pay",
    r"direct\s+credit",
    r"\bpymt\b",
    r"paid\s+via",
)
_CASHBACK_PATTERNS = (
    r"cash\s*back",
    r"statement\s+credit",
    r"reward\s+(?:credit|redemption)",
    r"points?\s+redemption\s+credit",
    r"earned\s+cashback",
)
_REVERSAL_PATTERNS = (
    r"reversal",
    r"reversed",
    r"surcharge\s+waiver",
    r"fee\s+waiver",
    r"waiver\s+of",
    r"charge\s+waived",
    r"emi\s+(?:closure|reversal|cancellation)",
    r"principal\s+reversal",
)
_REFUND_PATTERNS = (
    r"refund",
    r"credit\s+note",
    r"returned\s+amount",
)
_INTEREST_PATTERNS = (
    r"interest\s+charge",
    r"finance\s+charge",
    r"interest\s+on",
    r"^interest\b",
    r"finance\s+charges",
    r"interest\s+charges",
    r"revolving\s+interest",
    r"late\s+payment\s+interest",
    # "INT" rows are the interest component of an EMI, printed as their
    # own row — interest, not a purchase or a fee.
    r"^\s*int\s+\d",
    r"\b(?:mer\s+)?emi\s+int\b",
    r"\bint\s+emi\b",
)
_FEE_PATTERNS = (
    r"annual\s+fee",
    r"joining\s+fee",
    r"renewal\s+(?:membership\s+)?fee",
    r"membership\s+fee",
    r"processing\s+fee",
    r"late\s+payment\s+(?:fee|charge)",
    r"overlimit\s+(?:fee|charge)",
    r"cash\s+advance\s+(?:fee|charge)",
    r"foreign\s+(?:currency|transaction).*(?:fee|markup|mark-up)",
    r"forex\s+mark-?up",
    r"rent\s+(?:surcharge|transaction)\s+fee",
    r"fuel\s+surcharge",
    r"petro\s+surcharge",
    r"surcharge\s+fee",
    r"redemption\s+fee",
    r"gst\s+on",
    r"\bigst\b",
    r"\bcgst\b",
    r"\bsgst\b",
    r"goods\s*(?:&|and)\s*service\s+tax",
    r"service\s+tax",
    r"service\s+charge",
    r"processing\s+charge",
    r"convenience\s+fee",
    r"card\s+(?:annual\s+)?fee",
    r"annual\s+membership",
    r"over\s*limit\s+(?:fee|charge)",
    r"cash\s+withdrawal\s+(?:fee|charge)",
)


def _matches(patterns, text):
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def is_explicit_refund(description):
    """True only for explicit refund/reversal-of-purchase wording."""
    text = re.sub(r"\s+", " ", str(description or "")).strip()
    return bool(text) and _matches(_REFUND_PATTERNS, text)


def is_billdesk(description):
    return bool(re.search(r"bill\s*desk", str(description or ""),
                          re.IGNORECASE))


# Payment-channel descriptors: a credit arriving through one of these is
# a bill settlement unless it explicitly says refund/reversal or matches
# an original debit. Bare channel names/references are the leak this
# guards against.
_PAYMENT_CHANNEL_PATTERNS = (
    r"bill\s*desk",
    r"\bbbPS\b",
    r"\bcred\b",
    r"\b(?:neft|imps|rtgs|upi|ach|nach|ecs)\b",
    r"bill\s*pay",
    r"payment\s+gateway",
)


def is_payment_channel(description):
    text = re.sub(r"\s+", " ", str(description or "")).strip()
    return bool(text) and _matches(_PAYMENT_CHANNEL_PATTERNS, text)


def is_payment_like(description):
    """True when a description reads like a card-bill payment.

    Used as a fallback for rows stored before ``txn_type`` existed (or
    typed as a generic credit): the payment-status heuristic counts
    these as bill payments even when the stored type is not
    ``payment``. Callers should still require the row to be a credit
    (``is_credit``) so a purchase mentioning "payment" is not counted.
    """
    text = re.sub(r"\s+", " ", str(description or "")).strip()
    return bool(text) and _matches(_PAYMENT_PATTERNS, text)


def classify_transaction(description, is_credit=False):
    """Classify one statement row from its description and DR/CR direction.

    Direction wins where it matters: a credit described as a payment (or
    arriving via a payment channel) is a payment, an unexplained credit
    is an unmatched credit pending a debit match, and fee/interest
    wording on a debit is a fee/interest charge rather than a purchase.
    """
    text = re.sub(r"\s+", " ", str(description or "")).strip()
    if is_credit:
        # Explicit refund wording wins even on a payment channel
        # (e.g. a gateway refund): it is a purchase coming back.
        if is_explicit_refund(text):
            return "refund"
        if _matches(_CASHBACK_PATTERNS, text):
            return "cashback"
        if _matches(_REVERSAL_PATTERNS, text):
            return "reversal"
        # Fee/interest wording on a credit is the bank undoing that charge.
        if _matches(_FEE_PATTERNS, text) or _matches(_INTEREST_PATTERNS, text):
            return "reversal"
        if _matches(_PAYMENT_PATTERNS, text) or is_payment_channel(text):
            return "payment"
        # Unexplained credit: do not assume it returns a purchase. It is
        # promoted to refund only when matched to an original debit
        # (see annotate_credit_types); until then it must not net.
        return "unmatched_credit"

    if _matches(_INTEREST_PATTERNS, text):
        return "interest"
    if _matches(_FEE_PATTERNS, text):
        return "fee"
    # A debit explicitly labelled a refund/cashback in the description is
    # unusual; trust the direction and keep it a purchase-side debit.
    return "debit"


def _stored_type(row):
    txn_type = str((row or {}).get("txn_type") or "").strip().lower()
    return txn_type if txn_type in TXN_TYPES else None


def normalize_type(row):
    """Return the effective txn_type for a row dict.

    ``effective_txn_type`` (set by :func:`annotate_credit_types` over a
    full transaction set) wins. Without that context, a stored
    ``refund`` is trusted only when the description explicitly says
    refund: generic stored refunds may be bill payments typed before
    payment-channel wordings were recognised, so they degrade to
    ``payment`` (payment-channel wording) or ``unmatched_credit``
    (anything else) instead of netting against spend.
    """
    row = row or {}
    effective = str(row.get("effective_txn_type") or "").strip().lower()
    if effective in TXN_TYPES:
        return effective
    txn_type = _stored_type(row)
    description = row.get("description") or ""
    if txn_type in TXN_TYPES:
        if txn_type == "refund" and not is_explicit_refund(description):
            if row.get("refund_matched"):
                return "refund"
            if is_payment_like(description) or is_payment_channel(description):
                return "payment"
            return "unmatched_credit"
        if txn_type == "debit" and bool(row.get("is_credit")) and (
                is_payment_like(description)
                or is_payment_channel(description)):
            return "payment"
        return txn_type
    is_credit = bool(row.get("is_credit"))
    amount = row.get("amount") or 0
    try:
        if float(amount) < 0:
            is_credit = True
    except (TypeError, ValueError):
        pass
    return classify_transaction(description, is_credit)


def _parse_date(value):
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def _merchant_key(description):
    text = re.sub(r"[^a-z0-9]+", " ", str(description or "").lower())
    drop = {"refund", "refunds", "credit", "note", "returned", "amount",
            "billdesk", "bill", "desk", "payment", "pymt", "cr", "dr"}
    return " ".join(w for w in text.split() if w not in drop and not w.isdigit())


def _merchant_tokens(key):
    stop = {"the", "and", "for", "india", "in", "pvt", "private", "ltd",
            "limited", "services", "service", "online", "payment", "payments"}
    tokens = []
    for token in re.findall(r"[a-z0-9]+", str(key or "").lower()):
        if token in stop or token.isdigit():
            continue
        if len(token) > 3 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        tokens.append(token)
    return set(tokens)


def _merchant_similarity(a, b):
    left, right = _merchant_tokens(a), _merchant_tokens(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    overlap = len(left & right)
    if not overlap:
        return 0.0
    containment = overlap / min(len(left), len(right))
    jaccard = overlap / len(left | right)
    return max(containment * 0.9, jaccard)


def annotate_credit_types(rows, merchant_key=None):
    """Resolve refund vs payment vs unmatched credit over a full set.

    Returns shallow copies annotated with ``effective_txn_type``,
    ``refund_matched`` and ``refund_explicit``. A generic credit is a
    refund only when matched to an original debit (same card, amount
    and normalized merchant, debit 0-180 days earlier); a payment-
    channel credit (e.g. a gateway name with only a reference) is a
    payment unless explicit refund wording or such a match says
    otherwise; anything else stays ``unmatched_credit`` and is
    excluded from net spend pending review.
    """
    key_fn = merchant_key or _merchant_key
    out = [dict(r or {}) for r in rows or []]
    debits_by_card_amount = defaultdict(list)
    for r in out:
        if _stored_type(r) == "debit" and not r.get("is_credit"):
            key = (r.get("card"), round(amount_of(r), 2))
            debits_by_card_amount[key].append(r)

    used = set()
    seen_credits = {}
    ordered = sorted(
        out, key=lambda x: (x.get("date") or "", x.get("id") or 0))
    for r in ordered:
        stored = _stored_type(r)
        description = r.get("description") or ""
        explicit = is_explicit_refund(description)
        r["refund_explicit"] = bool(explicit)
        r.setdefault("refund_matched", False)
        r["duplicate_credit"] = False
        candidate = stored in ("refund", "unmatched_credit") or (
            stored is None and bool(r.get("is_credit")))
        if r.get("user_refund_pair"):
            r["effective_txn_type"] = "refund"
            r["refund_matched"] = True
            continue
        if not candidate:
            r["effective_txn_type"] = normalize_type(
                {k: v for k, v in r.items() if k != "effective_txn_type"})
            continue
        # Identical credits on the same card/day are a refund/rebook
        # duplication pattern: count the first, flag and exclude repeats.
        duplicate_key = (
            r.get("card"), r.get("date"), round(amount_of(r), 2),
            re.sub(r"[^a-z0-9]+", " ", description.lower()).strip())
        if duplicate_key in seen_credits:
            r["duplicate_credit"] = True
            r["duplicate_of_id"] = seen_credits[duplicate_key]
            r["effective_txn_type"] = "duplicate_credit"
            continue
        seen_credits[duplicate_key] = r.get("id")
        # Match original debit, including merchant-name variants and a
        # credit posting shortly before the debit's posting date.
        credit_key = key_fn(description).lower()
        credit_date = _parse_date(r.get("date"))
        candidates = []
        for debit in debits_by_card_amount.get(
                (r.get("card"), round(amount_of(r), 2)), []):
            marker = debit.get("id")
            if marker is not None and marker in used:
                continue
            debit_date = _parse_date(debit.get("date"))
            day_gap = None
            if credit_date and debit_date:
                day_gap = (credit_date - debit_date).days
                if not -7 <= day_gap <= 180:
                    continue
            score = _merchant_similarity(
                credit_key, key_fn(debit.get("description") or "").lower())
            if score < 0.5:
                continue
            candidates.append((score, -abs(day_gap or 0), debit))
        matched = max(candidates, key=lambda x: (x[0], x[1]))[2] if candidates else None
        if matched is not None:
            if matched.get("id") is not None:
                used.add(matched.get("id"))
            r["refund_matched"] = True
            r["matched_debit_id"] = matched.get("id")
            r["effective_txn_type"] = "refund"
        elif explicit:
            r["effective_txn_type"] = "refund"
        elif is_payment_like(description) or is_payment_channel(description):
            r["effective_txn_type"] = "payment"
        else:
            r["effective_txn_type"] = "unmatched_credit"
    return out

def is_credit_type(txn_type):
    return txn_type in CREDIT_TYPES


def amount_of(row):
    try:
        return abs(float((row or {}).get("amount") or 0))
    except (TypeError, ValueError):
        return 0.0


def spend_contribution(row):
    """Signed contribution to net spend (fees/interest/payments excluded)."""
    txn_type = normalize_type(row)
    amount = amount_of(row)
    if txn_type == "debit":
        return amount
    if txn_type in SPEND_CREDIT_TYPES:
        return -amount
    return 0.0


def net_cost_contribution(row):
    """Signed contribution to net cost: net spend plus fees and interest."""
    txn_type = normalize_type(row)
    if txn_type in ("fee", "interest"):
        return amount_of(row)
    return spend_contribution(row)


def empty_totals():
    return {
        "gross_spend": 0.0,
        "refunds": 0.0,
        "cashback": 0.0,
        "reversals": 0.0,
        "credits": 0.0,
        "net_spend": 0.0,
        "fees": 0.0,
        "interest": 0.0,
        "payments": 0.0,
        "unmatched_credits": 0.0,
        "unmatched_credit_count": 0,
        "duplicate_credits": 0.0,
        "duplicate_credit_count": 0,
        "net_cost": 0.0,
        "count": 0,
        "debit_count": 0,
        "credit_count": 0,
    }


def add_to_totals(totals, row):
    txn_type = normalize_type(row)
    amount = amount_of(row)
    totals["count"] += 1
    if txn_type == "debit":
        totals["gross_spend"] += amount
        totals["debit_count"] += 1
    elif txn_type == "refund":
        totals["refunds"] += amount
        totals["credit_count"] += 1
    elif txn_type == "cashback":
        totals["cashback"] += amount
        totals["credit_count"] += 1
    elif txn_type == "reversal":
        totals["reversals"] += amount
        totals["credit_count"] += 1
    elif txn_type == "fee":
        totals["fees"] += amount
    elif txn_type == "interest":
        totals["interest"] += amount
    elif txn_type == "payment":
        totals["payments"] += amount
        totals["credit_count"] += 1
    elif txn_type == "duplicate_credit":
        totals["duplicate_credits"] = totals.get("duplicate_credits", 0.0) + amount
        totals["duplicate_credit_count"] = \
            totals.get("duplicate_credit_count", 0) + 1
        totals["credit_count"] += 1
    elif txn_type == "unmatched_credit":
        # Excluded from net spend until matched/confirmed as a refund.
        totals["unmatched_credits"] = totals.get("unmatched_credits", 0.0) + amount
        totals["unmatched_credit_count"] = \
            totals.get("unmatched_credit_count", 0) + 1
        totals["credit_count"] += 1
    totals["credits"] = totals["refunds"] + totals["cashback"] + totals["reversals"]
    totals["net_spend"] = totals["gross_spend"] - totals["credits"]
    totals["net_cost"] = totals["net_spend"] + totals["fees"] + totals["interest"]
    return totals


def aggregate(rows):
    """Typed totals; generic credits net only when matched in ``rows``.

    Callers aggregating a slice (one month/category) should annotate
    the full transaction set first (``annotate_credit_types``) so a
    refund can match a debit from an earlier slice; annotated rows
    keep their effective type here.
    """
    totals = empty_totals()
    rows = list(rows or [])
    if any(not r.get("effective_txn_type") for r in rows):
        rows = annotate_credit_types(rows)
    for row in rows:
        add_to_totals(totals, row)
    return totals
