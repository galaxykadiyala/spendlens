"""Effective-category netting shared by the API, reports and budgets.

A refund matched to its original purchase (same card, normalized
merchant and amount, debit within the previous 180 days) nets in the
purchase's category instead of sitting in a generic "Refunds" bucket.
Unmatched refunds keep their own category (usually "Refunds").

This lives outside ``backend.main`` so non-HTTP code (the month-end
report CLI, budget progress) applies exactly the same netting as the
dashboard aggregates.
"""

from collections import defaultdict
from datetime import datetime

try:
    from backend import categorizer
    from backend.txn_types import normalize_type
except ImportError:  # running from inside backend/
    import categorizer
    from txn_types import normalize_type


def _parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def effective_categories(transactions):
    """Map transaction id -> category used for netting.

    Returns ``(category_by_id, matched_refund_ids)``.
    """
    category_by_id = {}
    debits = defaultdict(list)
    for t in transactions:
        category_by_id[t.get("id")] = t.get("category") or "Miscellaneous"
        if normalize_type(t) == "debit":
            key = (
                t.get("card"),
                round(abs(t.get("amount") or 0), 2),
                categorizer.normalize_merchant(t.get("description") or "").lower(),
            )
            debits[key].append(t)

    matched = set()
    used = set()
    for t in sorted(transactions, key=lambda x: (x.get("date") or "", x.get("id") or 0)):
        if normalize_type(t) != "refund":
            continue
        key = (
            t.get("card"),
            round(abs(t.get("amount") or 0), 2),
            categorizer.normalize_merchant(t.get("description") or "").lower(),
        )
        refund_date = _parse_date(t.get("date"))
        for debit in debits.get(key, []):
            if debit.get("id") in used:
                continue
            debit_date = _parse_date(debit.get("date"))
            if refund_date and debit_date and 0 <= (refund_date - debit_date).days <= 180:
                used.add(debit.get("id"))
                matched.add(t.get("id"))
                category_by_id[t.get("id")] = (
                    debit.get("category") or "Miscellaneous"
                )
                break
    return category_by_id, matched
