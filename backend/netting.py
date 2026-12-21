"""Effective-category netting shared by the API, reports and budgets.

A refund matched to its original purchase (same card, normalized
merchant and amount, debit within the previous 180 days) nets in the
purchase's category instead of sitting in a generic "Refunds" bucket.
Only explicit or matched refunds net at all: payment-channel credits
are payments, and other unmatched credits are excluded from net spend
pending review (see ``backend.txn_types.annotate_credit_types``).

This lives outside ``backend.main`` so non-HTTP code (the month-end
report CLI, budget progress) applies exactly the same netting as the
dashboard aggregates.
"""

try:
    from backend import categorizer
    from backend.txn_types import annotate_credit_types, normalize_type
except ImportError:  # running from inside backend/
    import categorizer
    from txn_types import annotate_credit_types, normalize_type


def annotate_transactions(transactions):
    """Copies with effective credit types resolved over the full set."""
    return annotate_credit_types(
        transactions,
        merchant_key=lambda d: categorizer.normalize_merchant(d or ""),
    )


def effective_categories(transactions):
    """Map transaction id -> category used for netting.

    Returns ``(category_by_id, matched_refund_ids)``. ``transactions``
    should already be annotated (see :func:`annotate_transactions`);
    unannotated rows are annotated here first.
    """
    if any(not t.get("effective_txn_type") for t in transactions):
        transactions = annotate_transactions(transactions)
    category_by_id = {}
    debit_by_id = {}
    for t in transactions:
        category_by_id[t.get("id")] = t.get("category") or "Miscellaneous"
        if normalize_type(t) == "debit":
            debit_by_id[t.get("id")] = t

    # Rent paid through a bill-pay channel sometimes arrives stored as
    # Bills & Utilities. If its amount matches an established Rent
    # debit (within 2%), treat it as Rent in every aggregate.
    rent_amounts = [abs(t.get("amount") or 0) for t in transactions
                    if normalize_type(t) == "debit"
                    and (t.get("category") or "") == "Rent"]
    for t in transactions:
        desc = (t.get("description") or "").lower()
        if (normalize_type(t) == "debit"
                and category_by_id.get(t.get("id")) == "Bills & Utilities"
                and ("bbps" in desc or "billdesk" in desc or "bill pay" in desc)
                and rent_amounts):
            amount = abs(t.get("amount") or 0)
            if any(abs(amount - rent) <= max(1.0, rent * 0.02)
                   for rent in rent_amounts):
                category_by_id[t.get("id")] = "Rent"

    matched = set()
    for t in transactions:
        if normalize_type(t) != "refund" or not t.get("refund_matched"):
            continue
        matched.add(t.get("id"))
        debit = debit_by_id.get(t.get("matched_debit_id"))
        if debit is not None:
            category_by_id[t.get("id")] = (
                debit.get("category") or "Miscellaneous")
    return category_by_id, matched
