"""EMI detection and derived EMI plans for SpendLens.

EMI detection trusts the statement's own structure first. Rows printed
under a dedicated EMI/loan section (``section == "emi"`` / ``emi_flag``
set at parse time) are confirmed instalments even when the description
carries no EMI wording; rows in the main transaction table are not EMIs
on a bare badge token — several banks print an EMI eligibility flag next
to ordinary large purchases there — and need an explicit signal (an
instalment counter "3/12", a tenure phrase, a principal/interest
component label, an EMI/loan account reference, or instalment-debit
wording). Rows with no section information (parsed before section
tagging) fall back to those description heuristics, badge-only rows
being merely *possible*. Amount size, repeated merchants and
split-looking rows never qualify on their own — recurring same-amount
monthly payments are a rent/subscription pattern, not an EMI. Rent
payments (rent platforms and rent/maintenance descriptors, including
rent paid through bill-payment channels) are never EMIs, whatever
section they were printed in, however strong the description signals
look: rent rows routinely carry an EMI badge plus a long payment
reference, which otherwise reads as a loan account reference. Only an
explicit merchant-EMI / loan-account wording overrides the rent
exclusion.
Plans are a
*derived view* over stored transactions — there
is no separate ``emi_plans`` table to keep in sync, so exclusions and
re-parses are reflected automatically.

Grouping is by card + normalised merchant. Where a description carries an
instalment counter ("EMI 3/12", "INSTALMENT 03 OF 12") the tenure and the
remaining count are inferred from it; where only a tenure is present
("12 MONTH EMI") the remaining count assumes the first row seen was the
first instalment, and that assumption is labelled in ``remaining_basis``.

Nothing here excludes or re-types a transaction. In particular, when an
original purchase and EMI debits for the same merchant both appear (the
classic double-count: the full purchase in month 1 plus monthly EMI
debits), the plan is flagged in ``double_count_risk`` for the user to
review — the rows themselves are left exactly as parsed.
"""

import hashlib
import re
from collections import defaultdict
from datetime import date
from statistics import median

try:
    from backend.categorizer import normalize_merchant
except ImportError:  # running from inside backend/
    from categorizer import normalize_merchant

# Word-boundary EMI markers. \bEMI\b deliberately does not match
# "PREMIUM"; "MER EMI" / "SMART EMI" are covered by the bare EMI token.
_EMI_RE = re.compile(r"\bEMI\b", re.IGNORECASE)
_INSTALMENT_RE = re.compile(r"\bINSTAL{1,2}MENT\b|\bINSTL\b", re.IGNORECASE)
_PRINCIPAL_RE = re.compile(r"\bPRINCIPAL\b|\bPRIN\b", re.IGNORECASE)
_INTEREST_RE = re.compile(r"\bINTEREST\b|\bINT\b", re.IGNORECASE)

# "EMI 3/12", "INSTALMENT 03 OF 12", "3/12 EMI", "EMI (3 OF 12)".
_COUNTER_RES = [
    re.compile(r"\b(?:EMI|INSTAL{1,2}MENT|INSTL)\b[^0-9]{0,12}(\d{1,2})\s*(?:/|OF)\s*(\d{1,2})\b",
               re.IGNORECASE),
    re.compile(r"\b(\d{1,2})\s*/\s*(\d{1,2})\b[^0-9]{0,12}\b(?:EMI|INSTAL{1,2}MENT|INSTL)\b",
               re.IGNORECASE),
]
# "12 MONTH EMI", "EMI TENURE 12", "TENURE 12 MONTHS".
_TENURE_RES = [
    re.compile(r"\b(\d{1,2})\s*(?:MONTH|MTH|MO)\b[^0-9]{0,8}\bEMI\b", re.IGNORECASE),
    re.compile(r"\bEMI\b[^0-9]{0,8}(\d{1,2})\s*(?:MONTH|MTH|MO)\b", re.IGNORECASE),
    re.compile(r"\bTENURE\b[^0-9]{0,8}(\d{1,2})\b", re.IGNORECASE),
]

# Rows that mention EMI but are not an instalment debit.
_NON_INSTALMENT_RE = re.compile(
    r"\bREVERSAL\b|\bREFUND\b|EMI\s+(?:CONVERSION\s+)?(?:FEE|CHARGE|PROCESSING)"
    r"|(?:FEE|CHARGE)\s+(?:FOR\s+)?EMI\b|CONVERT\s+TO\s+EMI|ELIGIBLE\s+FOR\s+EMI"
    r"|EMI\s+ELIGIBLE|PRE-?APPROVED\s+EMI|EMI\s+OFFER",
    re.IGNORECASE,
)

# Explicit signals that a row really is an instalment debit (confirmed),
# as opposed to a bare EMI badge/eligibility flag (possible only).
_COMPONENT_LABEL_RE = re.compile(
    r"\bEMI\b[^A-Za-z]{0,4}(?:PRINCIPAL|PRIN|INTEREST|INT)\b"
    r"|\b(?:PRINCIPAL|INTEREST)\b[^A-Za-z]{0,4}\bEMI\b", re.IGNORECASE)
_LOAN_REF_RE = re.compile(
    r"\b(?:EMI|LOAN)\b[^0-9]{0,16}\d{6,}\b"
    r"|\bLOAN\s*(?:A/C|AC|ACCOUNT|NO\.?|NUMBER)\b"
    r"|\b(?:MER|SMART)\s+EMI\b[^0-9]{0,16}\d{4,}\b", re.IGNORECASE)
# "MER EMI" is statement wording for a merchant-EMI instalment debit —
# explicit on its own, with or without a following reference number.
_MERCHANT_EMI_RE = re.compile(r"\bMER\s+EMI\b", re.IGNORECASE)
# Wording strong enough to override the rent exclusion: an explicit
# merchant-EMI debit or a loan-account reference. A bare EMI badge
# plus a long payment reference is NOT enough — rent rows carry both.
_STRONG_EMI_RE = re.compile(
    r"\bMER\s+EMI\b|\bSMART\s+EMI\b[^0-9]{0,16}\d{4,}\b"
    r"|\bLOAN\s*(?:A/C|AC|ACCOUNT|NO\.?|NUMBER)\b", re.IGNORECASE)
# "INT" rows are the interest component of an EMI, printed as their own
# row (often just "INT <reference>"), not separate spend or a fee.
_INT_ROW_RE = re.compile(
    r"^\s*INT\b|\bINT\s+\d{4,}\b|\b(?:MER\s+)?EMI\s+INT\b|\bINT\s+EMI\b",
    re.IGNORECASE)
_REFERENCE_RE = re.compile(r"\b(\d{6,})\b")
_DEBIT_WORDING_RE = re.compile(
    r"\b(?:EMI|INSTAL{1,2}MENT|INSTL)\s+(?:DEBIT|DEBITED|DUE|PAYMENT|PAID)\b"
    r"|\b(?:DEBIT|PAYMENT)\s+(?:OF|FOR|TOWARDS)\s+(?:EMI|INSTAL{1,2}MENT)\b",
    re.IGNORECASE)
# A purchase converted to EMI: not itself an instalment debit, and the
# original purchase must not be counted alongside the instalments.
_CONVERSION_RE = re.compile(
    r"\bEMI\s+CONVERSION\b|\bCONVERTED\s+TO\s+EMI\b"
    r"|\bCONVERSION\s+TO\s+EMI\b", re.IGNORECASE)
# Rent payments: rent platforms and rent/maintenance descriptors. These
# rows are large, monthly and same-amount, and banks often print an EMI
# badge beside them; the platform's long payment reference then matches
# the loan-reference signal. They are rent, not instalments — excluded
# unless the statement itself prints the row in an EMI/loan section.
_RENT_RE = re.compile(
    r"red\s*gir+affe|no\s*broker|rent\s*en\s*pe|\brentpe\b"
    r"|housing\.com[^\n]{0,20}\brent\b|\brent\b[^\n]{0,20}housing\.com"
    r"|magicbricks[^\n]{0,20}\brent\b|\brent\b[^\n]{0,20}magicbricks"
    r"|\bnestaway\b|\bstanza\s+living\b|\bcolive\b|\bzolo\b"
    r"|\brentomojo\b|\bfurlenco\b"
    r"|\bhouse\s+rent\b|\brent\s+payment\b|\bmonthly\s+rent\b"
    r"|\brent\s+for\s+(?:the\s+)?(?:month|flat|house|apartment)\b"
    r"|\bsociety\s+maintenance\b"
    r"|\bmaintenance\s+(?:charges|charge|fee|payment)\b"
    # Any standalone "rent" wording, landlord/lease descriptors, and
    # rent paid through a bill-payment channel (BBPS and friends),
    # whose descriptors otherwise carry no rent-platform name.
    r"|\brent\b|\blandlord\b|\blease\s+(?:rent|payment)\b"
    r"|\bbbPS\b[^\n]{0,40}\b(?:rent|landlord|lease|maintenance)\b"
    r"|\b(?:rent|landlord|lease|maintenance)\b[^\n]{0,40}\bbbPS\b",
    re.IGNORECASE)


def is_rent_payment(text):
    """True for rent-platform / rent / society-maintenance descriptors."""
    return bool(_RENT_RE.search(text or ""))


# Closing an EMI early: a real debit that ends the plan.
_FORECLOSURE_RE = re.compile(
    r"\bFORECLOS|\bPREPAY|\bPRE-PAY|\b(?:EMI|LOAN)\s+CLOSURE\b",
    re.IGNORECASE)

# Tokens stripped before deriving the merchant name from an EMI description.
_STRIP_RES = [
    re.compile(r"\b\d{1,2}\s*(?:/|OF)\s*\d{1,2}\b", re.IGNORECASE),
    re.compile(r"\b(?:NO[-\s]?COST|MER|SMART)?\s*EMI\b", re.IGNORECASE),
    re.compile(r"\bINSTAL{1,2}MENT\b|\bINSTL\b", re.IGNORECASE),
    re.compile(r"\bPRINCIPAL\b|\bPRIN\b|\bINTEREST\b|\bINT\b", re.IGNORECASE),
    re.compile(r"\bTENURE\b\s*\d{0,2}", re.IGNORECASE),
    re.compile(r"\b\d{1,2}\s*(?:MONTHS?|MTH|MO)\b", re.IGNORECASE),
    re.compile(r"\bLOAN\b", re.IGNORECASE),
    re.compile(r"\bCONVERSION\b|\bCONVERTED\b", re.IGNORECASE),
    re.compile(r"\bFORECLOSURE\b|\bFORECLOSED\b|\bPREPAYMENT\b", re.IGNORECASE),
]


def _counter(text):
    """(instalment_no, tenure) from an explicit counter, else (None, None)."""
    for rx in _COUNTER_RES:
        m = rx.search(text or "")
        if m:
            no, tenure = int(m.group(1)), int(m.group(2))
            if 1 <= no <= tenure <= 60:
                return no, tenure
    return None, None


def _tenure(text):
    for rx in _TENURE_RES:
        m = rx.search(text or "")
        if m and 2 <= int(m.group(1)) <= 60:
            return int(m.group(1))
    return None


def _merchant_from(text):
    cleaned = text or ""
    for rx in _STRIP_RES:
        cleaned = rx.sub(" ", cleaned)
    cleaned = re.sub(r"[^A-Za-z0-9&'+\- ]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
    return normalize_merchant(cleaned)


def detect_emi(row):
    """Return EMI metadata for a transaction dict, or None if not EMI-related.

    Result: ``{merchant, component, instalment_no, tenure_months,
    confidence, kind, signals, section}``. Statement structure wins:
    a row from an EMI/loan section (``section == "emi"`` or ``emi_flag``
    1) is ``confirmed`` with signal "statement EMI section" even without
    EMI wording; a row known to be from the main table (``emi_flag`` 0)
    needs an explicit description signal, a bare badge being ignored
    entirely. Without section information, ``confirmed`` needs an
    explicit signal (counter, tenure phrase, principal/interest label,
    loan reference, instalment-debit wording) and a bare token is
    ``possible``. ``kind`` is ``instalment``, ``conversion`` (a purchase
    converted to EMI; never an instalment debit itself) or
    ``foreclosure`` (closes the plan). Credit rows and EMI
    fees/reversals return None.
    """
    if not row or row.get("is_credit"):
        return None
    description = row.get("description") or ""
    raw = row.get("raw_description") or ""
    text = f"{description} {raw}".strip()
    section = (row.get("section") or "").strip().lower()
    flag = row.get("emi_flag")
    in_emi_section = section == "emi" or flag in (1, True, "1")
    known_non_emi = (section in ("transactions", "other")
                     or flag in (0, False, "0"))
    category = (row.get("category") or "").strip().lower()
    if (is_rent_payment(text) or category == "rent") \
            and not _STRONG_EMI_RE.search(text):
        # Rent is never an EMI — not on description signals and not
        # because the row was printed in a statement EMI section
        # (rent platforms' debits land there too). Only explicit
        # merchant-EMI / loan-account wording overrides.
        return None
    has_token = bool(_EMI_RE.search(text) or _INSTALMENT_RE.search(text)
                     or _FORECLOSURE_RE.search(text)
                     or _INT_ROW_RE.search(text))
    if not has_token and not in_emi_section:
        return None
    if re.search(r"EMI\s+(?:CONVERSION\s+)?(?:FEE|CHARGE|PROCESSING)",
                 text, re.IGNORECASE):
        return None
    if (_NON_INSTALMENT_RE.search(text) and not _CONVERSION_RE.search(text)
            and not in_emi_section):
        return None

    instalment_no, tenure = _counter(text)
    if tenure is None:
        tenure = _tenure(text)

    signals = []
    if in_emi_section:
        signals.append("statement EMI section")
    if instalment_no:
        signals.append("instalment counter")
    if tenure and not instalment_no:
        signals.append("tenure phrase")
    if _COMPONENT_LABEL_RE.search(text):
        signals.append("principal/interest component")
    if _LOAN_REF_RE.search(text):
        signals.append("loan account reference")
    if _DEBIT_WORDING_RE.search(text):
        signals.append("instalment debit wording")
    if _MERCHANT_EMI_RE.search(text):
        signals.append("merchant EMI")
    if _INT_ROW_RE.search(text):
        signals.append("EMI interest")
    if _FORECLOSURE_RE.search(text):
        kind = "foreclosure"
        signals.append("foreclosure")
    elif _CONVERSION_RE.search(text) or (
            in_emi_section and re.search(r"\bCONVERSION\b", text, re.IGNORECASE)):
        kind = "conversion"
        signals.append("EMI conversion")
    else:
        kind = "instalment"

    explicit = [sig for sig in signals if sig != "statement EMI section"]
    if in_emi_section or explicit:
        confidence = "confirmed"
    elif known_non_emi:
        # Main-table badge row: the statement itself says this is an
        # ordinary purchase, so it is not even a possible EMI.
        return None
    else:
        confidence = "possible"

    component = "combined"
    for source in (description, raw):
        if _PRINCIPAL_RE.search(source) and not _INTEREST_RE.search(source):
            component = "principal"
            break
        if _INTEREST_RE.search(source) and not _PRINCIPAL_RE.search(source):
            component = "interest"
            break

    if _INT_ROW_RE.search(text):
        component = "interest"
    reference_match = _REFERENCE_RE.search(text)
    merchant = _merchant_from(description) or _merchant_from(raw)
    return {
        "merchant": merchant or "Unknown",
        "component": component,
        "instalment_no": instalment_no,
        "tenure_months": tenure,
        "confidence": confidence,
        "kind": kind,
        "signals": signals,
        "section": section,
        "reference": reference_match.group(1) if reference_match else None,
        "interest_row": bool(_INT_ROW_RE.search(text)),
    }


def _month_add(yyyymm, offset):
    year, month = int(yyyymm[:4]), int(yyyymm[5:7])
    total = (year * 12 + month - 1) + offset
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _round(x):
    return round(float(x or 0), 2)


def _double_count_risk(plan_rows, monthly_amount, tenure, candidate_rows,
                       card, merchant_key, first_month):
    """Flag a possible original-purchase + EMI double count. Flag only.

    Two candidate shapes, both same card + same normalised merchant and
    not themselves EMI rows:
      * amount ≈ monthly × tenure near the first EMI month (the original
        purchase left on the card alongside the EMI debits), or
      * amount ≈ one monthly debit inside the EMI window (an untagged
        instalment, or the same debit counted twice).

    ``candidate_rows`` is the pre-filtered non-EMI debit set for this
    card+merchant (indexed once in ``build_emi_plans``); scanning every
    transaction and re-running EMI detection per plan was O(plans ×
    transactions) and dominated the endpoint.
    """
    if not monthly_amount:
        return None
    candidates = []
    last_month = max((r.get("date") or "")[:7] for r in plan_rows)
    for row in candidate_rows:
        amount = float(row.get("amount") or 0)
        month = (row.get("date") or "")[:7]
        if not amount or not month:
            continue
        reason = None
        if tenure and abs(amount - monthly_amount * tenure) <= 0.10 * monthly_amount * tenure:
            if _month_add(first_month, -3) <= month <= _month_add(first_month, 1):
                reason = ("amount is close to the full EMI value "
                          f"(monthly × {tenure}) near the first instalment — "
                          "possible original purchase counted as well as the EMI debits")
        if reason is None and abs(amount - monthly_amount) <= 0.02 * monthly_amount:
            if first_month <= month <= _month_add(last_month, 1):
                reason = ("amount matches one monthly EMI debit but the row is "
                          "not tagged as EMI — possible untagged instalment or duplicate")
        if reason:
            candidates.append({
                "transaction_id": row.get("id"),
                "date": row.get("date"),
                "description": row.get("description"),
                "amount": _round(amount),
                "reason": reason,
            })
    if not candidates:
        return None
    return {
        "level": "review",
        "candidates": candidates,
        "note": ("Flagged for review only — nothing was excluded or changed. "
                 "If the original purchase was converted to EMI, excluding "
                 "one side avoids counting it twice."),
    }


def build_emi_plans(transactions, today=None, reviews=None):
    """Derive EMI plans from transaction dicts. Returns the API payload.

    ``transactions`` are dicts as stored (date, description,
    raw_description, amount, card, is_credit, id). Excluded rows should be
    filtered by the caller, matching the other aggregates. ``reviews``
    maps plan id -> "confirmed"/"dismissed" (persisted user decisions):
    confirmed possibles join ``plans``, dismissed plans — possible or
    confirmed — disappear entirely, unreviewed possibles stay in
    ``possible_plans`` and out of every summary figure. Plan ids derive
    from card + merchant only, so a dismissal survives re-parses
    (including ``--clear``, which keeps the reviews table).
    """
    reviews = reviews or {}
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    rows = [r for r in (transactions or []) if r.get("date")]

    groups = {}
    conversions = {}
    # Non-EMI debits indexed by (card, normalised merchant) for the
    # double-count check, built in the same single detection pass.
    non_emi_by_merchant = {}
    for row in rows:
        meta = detect_emi(row)
        if meta is None:
            if not row.get("is_credit"):
                key = (row.get("card") or "",
                       normalize_merchant(row.get("description") or "").lower())
                non_emi_by_merchant.setdefault(key, []).append(row)
            continue
        key = (row.get("card") or "Unknown", meta["merchant"].lower())
        if meta["kind"] == "conversion":
            conversions.setdefault(key, []).append(row)
            continue
        groups.setdefault(key, {"merchant": meta["merchant"], "rows": []})
        groups[key]["rows"].append((row, meta))

    # Orphan INT rows: interest components printed without a merchant
    # name ("INT <reference>"), or under a name no instalment row uses.
    # Attach each to its EMI plan — same card + same reference first,
    # else the nearest instalment row on the same card within 40 days
    # with a larger amount. An INT row with no matching plan is dropped
    # here rather than becoming a plan of its own (it remains typed as
    # interest in the spend totals).
    orphan_keys = [key for key, group in groups.items()
                   if all(m["interest_row"] for _, m in group["rows"])]
    orphans = []
    for key in orphan_keys:
        orphans.extend((key[0], row, meta)
                       for row, meta in groups.pop(key)["rows"])
    for card, row, meta in orphans:
        best_key, best_rank = None, None
        for key, group in groups.items():
            if key[0] != card:
                continue
            for other_row, other_meta in group["rows"]:
                if other_meta["interest_row"]:
                    continue
                if meta["reference"] and \
                        meta["reference"] == other_meta["reference"]:
                    rank = (0, 0)
                else:
                    days = abs((date.fromisoformat(row["date"])
                                - date.fromisoformat(other_row["date"])).days)
                    if days > 40 or float(row.get("amount") or 0) >= \
                            float(other_row.get("amount") or 0):
                        continue
                    rank = (1, days)
                if best_rank is None or rank < best_rank:
                    best_key, best_rank = key, rank
        if best_key is not None:
            groups[best_key]["rows"].append((row, meta))

    plans = []
    for (card, merchant_key), group in groups.items():
        entries = sorted(group["rows"], key=lambda e: (e[0]["date"], e[0].get("id") or 0))

        # Schedule: one entry per month, principal/interest split kept.
        by_month = {}
        for row, meta in entries:
            month = row["date"][:7]
            slot = by_month.setdefault(month, {
                "month": month, "date": row["date"], "amount": 0.0,
                "principal": 0.0, "interest": 0.0, "combined": 0.0,
                "instalment_no": None, "transaction_ids": [],
            })
            amount = float(row.get("amount") or 0)
            slot["amount"] += amount
            slot[meta["component"]] += amount
            slot["date"] = min(slot["date"], row["date"])
            if meta["instalment_no"]:
                slot["instalment_no"] = max(slot["instalment_no"] or 0,
                                            meta["instalment_no"])
            if row.get("id") is not None:
                slot["transaction_ids"].append(row["id"])
        schedule = [by_month[m] for m in sorted(by_month)]
        for slot in schedule:
            for field in ("amount", "principal", "interest", "combined"):
                slot[field] = _round(slot[field])

        tenure = max((m["tenure_months"] for _, m in entries
                      if m["tenure_months"]), default=None)
        numbered = [(r["date"], m["instalment_no"]) for r, m in entries
                    if m["instalment_no"]]
        latest_no = numbered[-1][1] if numbered else None
        # A counter that goes backwards means two plans for the same
        # merchant were merged into one group — say so rather than guess.
        counter_reset = any(b < a for (_, a), (_, b) in zip(numbered, numbered[1:]))

        months_seen = len(schedule)
        first_month, last_month = schedule[0]["month"], schedule[-1]["month"]
        if tenure and latest_no:
            # Unnumbered instalments after the last counter still count:
            # "1/12" in Feb plus a plain EMI debit in Mar means 2 paid.
            last_counter_month = numbered[-1][0][:7]
            extra = ((int(last_month[:4]) - int(last_counter_month[:4])) * 12
                     + int(last_month[5:7]) - int(last_counter_month[5:7]))
            effective_latest = max(latest_no + max(extra, 0), months_seen)
            remaining = max(tenure - effective_latest, 0)
            remaining_basis = "instalment counter in description"
        elif tenure:
            remaining = max(tenure - months_seen, 0)
            remaining_basis = "tenure minus instalments seen (assumes first seen was the first)"
        else:
            remaining, remaining_basis = None, None

        monthly_amount = schedule[-1]["amount"] if schedule else 0.0
        last_seen = max(r["date"] for r, _ in entries)
        recently_seen = (today - date.fromisoformat(last_seen)).days <= 62
        foreclosed = any(m["kind"] == "foreclosure" for _, m in entries)
        if foreclosed:
            remaining = 0
            remaining_basis = "foreclosure row in statement"
        if remaining == 0:
            status = "completed"
        elif remaining is not None or recently_seen:
            status = "active"
        else:
            status = "unknown"
        # Next expected instalment: never in the past for an active
        # plan. Advance month by month toward the current month, but
        # not past the remaining instalments — if the remaining count
        # runs out before reaching the present, the plan has most
        # likely ended (or its rows stopped being parsed), so its
        # status is unknown rather than active with a stale date.
        next_expected_month = None
        if status == "active":
            candidate = _month_add(last_month, 1)
            current_month = today.strftime("%Y-%m")
            steps = 0
            cap = remaining if remaining is not None else 120
            while candidate < current_month and steps < cap:
                candidate = _month_add(candidate, 1)
                steps += 1
            if candidate >= current_month:
                next_expected_month = candidate
            else:
                status = "unknown"

        plan_id = hashlib.sha256(f"{card}|{merchant_key}".encode()).hexdigest()[:12]
        confidences = {m["confidence"] for _, m in entries}
        confidence = "confirmed" if "confirmed" in confidences else "possible"
        plan = {
            "id": plan_id,
            "confidence": confidence,
            "review": reviews.get(plan_id),
            "signals": sorted({sig for _, m in entries for sig in m["signals"]}),
            "source": ("statement section" if any(
                "statement EMI section" in m["signals"] for _, m in entries)
                else "description signals"),
            "conversion_rows": [
                {"transaction_id": r.get("id"), "date": r.get("date"),
                 "description": r.get("description"),
                 "amount": _round(r.get("amount"))}
                for r in conversions.get((card, merchant_key), [])
            ],
            "card": card,
            "merchant": group["merchant"],
            "status": status,
            "monthly_amount": _round(monthly_amount),
            "average_monthly_amount": _round(median([s["amount"] for s in schedule])),
            "total_paid": _round(sum(s["amount"] for s in schedule)),
            "principal_paid": _round(sum(s["principal"] for s in schedule)),
            "interest_paid": _round(sum(s["interest"] for s in schedule)),
            "instalments_seen": months_seen,
            "tenure_months": tenure,
            "latest_instalment_no": latest_no,
            "remaining_instalments": remaining,
            "remaining_basis": remaining_basis,
            # Estimate: latest monthly debit × remaining. With a
            # principal/interest split the interest part shrinks, so this
            # slightly overstates the true remainder.
            "remaining_amount_estimate": (
                _round(monthly_amount * remaining) if remaining is not None else None
            ),
            "first_seen": min(r["date"] for r, _ in entries),
            "last_seen": last_seen,
            "next_expected_month": next_expected_month,
            "counter_reset": counter_reset,
            "schedule": schedule,
            "double_count_risk": _double_count_risk(
                [r for r, _ in entries], monthly_amount, tenure,
                non_emi_by_merchant.get((card, merchant_key), []),
                card, merchant_key, first_month),
        }
        # Recurring same-amount monthly payments categorised as rent or
        # subscriptions are not EMIs: a bare badge on such rows never
        # promotes them, not even to Possible (a user-confirmed review
        # still wins).
        categories = {(r.get("category") or "").strip().lower()
                      for r, _ in entries}
        if (confidence == "possible" and plan["review"] != "confirmed"
                and categories and categories <= {"rent", "subscriptions"}):
            continue
        plans.append(plan)

    plans.sort(key=lambda p: (p["status"] == "completed", -p["monthly_amount"],
                              p["merchant"].lower()))
    # User review wins over detection confidence; unreviewed possible
    # plans are segregated so badge-only rows never inflate the figures.
    possible_plans = [p for p in plans
                      if p["confidence"] == "possible" and not p["review"]]
    plans = [p for p in plans
             if p["review"] != "dismissed"
             and (p["confidence"] == "confirmed" or p["review"] == "confirmed")]

    # Projected outflow for the next 12 months from each active plan's
    # next expected month. Plans with unknown remaining are not projected.
    projected = defaultdict(float)
    for plan in plans:
        if (plan["status"] != "active" or not plan["remaining_instalments"]
                or not plan["next_expected_month"]):
            continue
        for i in range(min(plan["remaining_instalments"], 24)):
            projected[_month_add(plan["next_expected_month"], i)] += plan["monthly_amount"]
    projected_monthly = [
        {"month": month, "amount": _round(amount)}
        for month, amount in sorted(projected.items())
    ][:12]

    active = [p for p in plans if p["status"] == "active"]
    flagged = [p for p in plans if p["double_count_risk"]]
    return {
        "summary": {
            "plan_count": len(plans),
            "active_plans": len(active),
            "completed_plans": sum(1 for p in plans if p["status"] == "completed"),
            "monthly_outflow": _round(sum(p["monthly_amount"] for p in active)),
            "total_paid": _round(sum(p["total_paid"] for p in plans)),
            "remaining_amount_estimate": _round(sum(
                p["remaining_amount_estimate"] or 0 for p in plans)),
            "flagged_plans": len(flagged),
            "possible_plans": len(possible_plans),
        },
        "plans": plans,
        "possible_plans": possible_plans,
        "projected_monthly": projected_monthly,
    }
