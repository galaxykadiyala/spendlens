"""Effective-category netting shared by the API, reports and budgets.

A refund matched to its original purchase (same card, normalized
merchant and amount, debit within the previous 180 days) nets in the
purchase's category instead of sitting in a generic "Refunds" bucket.
Only explicit or matched refunds net at all: payment-channel credits
are payments, and other unmatched credits are excluded from net spend
pending review (see ``backend.txn_types.annotate_credit_types``).

Stored categories are also corrected at read time (stored rows are
never rewritten here):

- a user category rule always wins over everything below;
- typed interest rows read as "EMI Interest" (EMI descriptors) or
  "Interest", and merchant-EMI principal rows read as "EMI";
- a row stored as Groceries/Miscellaneous whose descriptor strongly
  matches Medical/Health Insurance reads as that category;
- a Miscellaneous row the built-in rules now recognise (and the user
  has not confirmed as Miscellaneous) reads as the rule category.

This lives outside ``backend.main`` so non-HTTP code (the month-end
report CLI, budget progress) applies exactly the same netting as the
dashboard aggregates.
"""

try:
    from backend import categorizer, db
    from backend.txn_types import annotate_credit_types, normalize_type
except ImportError:  # running from inside backend/
    import categorizer
    import db
    from txn_types import annotate_credit_types, normalize_type


def annotate_transactions(transactions):
    """Copies with effective credit types resolved over the full set."""
    return annotate_credit_types(
        transactions,
        merchant_key=lambda d: categorizer.normalize_merchant(d or ""),
    )


def _read_time_category(txn, overrides):
    """Effective category for one row before refund/rent netting."""
    stored = txn.get("category") or "Miscellaneous"
    description = txn.get("description") or ""

    # User rules win over every read-time correction.
    override = categorizer.match_override(description, overrides)
    if override:
        return override

    txn_type = normalize_type(txn)
    if txn_type == "interest" or (
            txn_type == "debit"
            and categorizer.is_emi_interest(description)):
        return ("EMI Interest" if categorizer.is_emi_interest(description)
                else "Interest")
    if txn_type == "debit" and categorizer.is_emi_principal(description):
        return "EMI"

    if stored in ("Groceries", "Miscellaneous"):
        strong = categorizer.strong_category(description)
        if strong:
            return strong
    if stored == "Miscellaneous":
        # Generic-rule rescue for uncategorized rows. A user-confirmed
        # Miscellaneous (confidence 1.0) is left alone.
        try:
            confidence = float(txn.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 1.0:
            return categorizer.rule_category(description) or stored
    return stored


def effective_categories(transactions):
    """Map transaction id -> category used for netting.

    Returns ``(category_by_id, matched_refund_ids)``. ``transactions``
    should already be annotated (see :func:`annotate_transactions`);
    unannotated rows are annotated here first.

    Cached per data version: read-time categorization scans every
    keyword rule per row, and nearly every aggregate endpoint (plus
    the transactions page) needs this map. The fingerprint covers
    every row field the computation reads, so a synthetic/different
    row set never hits another set's entry; user-rule edits bump the
    data version via the category_overrides trigger.
    """
    fingerprint = tuple(
        (t.get("id"), t.get("card"), t.get("date"), t.get("description"),
         t.get("category"), t.get("confidence"), t.get("txn_type"),
         t.get("effective_txn_type"), t.get("is_credit"), t.get("amount"),
         t.get("refund_matched"), t.get("matched_debit_id"),
         t.get("user_refund_pair"))
        for t in transactions or []
    )
    return db.cached_payload(
        ("effective_categories", fingerprint),
        lambda: _effective_categories_uncached(transactions),
    )


def _effective_categories_uncached(transactions):
    if any(not t.get("effective_txn_type") for t in transactions):
        transactions = annotate_transactions(transactions)
    overrides = categorizer.user_overrides()
    category_by_id = {}
    debit_by_id = {}
    for t in transactions:
        category_by_id[t.get("id")] = _read_time_category(t, overrides)
        if normalize_type(t) == "debit":
            debit_by_id[t.get("id")] = t

    # Rent paid through a bill-pay channel sometimes arrives stored as
    # Bills & Utilities. If its amount matches an established Rent
    # debit (within 2%), treat it as Rent in every aggregate.
    rent_amounts = [abs(t.get("amount") or 0) for t in transactions
                    if normalize_type(t) == "debit"
                    and category_by_id.get(t.get("id")) == "Rent"]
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
            # Net in the purchase's effective (read-time) category.
            category_by_id[t.get("id")] = category_by_id.get(
                debit.get("id")) or "Miscellaneous"
    return category_by_id, matched
