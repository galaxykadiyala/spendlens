"""Synthetic regression tests for spend plausibility fixes."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import categorizer, main
from backend.netting import effective_categories
from backend.txn_types import aggregate, annotate_credit_types


def row(id_, day, desc, amount, txn_type, category="Shopping"):
    return {"id": id_, "date": day, "description": desc, "amount": amount,
            "card": "Example Card", "category": category,
            "txn_type": txn_type, "is_credit": txn_type != "debit"}


def test_month_stats_calendar_divisor_median_and_partial():
    rows = [
        row(1, "2026-01-05", "A", 100, "debit"),
        # February intentionally empty: it still counts in the divisor.
        row(2, "2026-03-05", "B", 300, "debit"),
        row(3, "2026-04-05", "C", 900, "debit"),
    ]
    stats = main._month_stats(rows, today=date(2026, 4, 15))
    assert stats["months"] == ["2026-01", "2026-02", "2026-03", "2026-04"]
    assert stats["partial_month"] == "2026-04"
    assert stats["complete_months"] == ["2026-01", "2026-02", "2026-03"]
    assert stats["net"]["average"] == 400 / 3
    assert stats["net"]["median"] == 100


def test_duplicate_identical_credit_counted_once_and_flagged():
    rows = [
        row(1, "2026-01-01", "Example Store", 1000, "debit"),
        row(2, "2026-01-03", "Example Store", 1000, "refund"),
        row(3, "2026-01-03", "Example Store", 1000, "refund"),
    ]
    annotated = annotate_credit_types(rows)
    assert annotated[2]["effective_txn_type"] == "duplicate_credit"
    assert annotated[2]["duplicate_credit"] is True
    totals = aggregate(annotated)
    assert totals["refunds"] == 1000
    assert totals["duplicate_credits"] == 1000
    assert totals["duplicate_credit_count"] == 1
    assert totals["net_spend"] == 0


def test_refund_matching_merchant_variant_and_date_order():
    rows = [
        # Credit posts two days before the debit posting date.
        row(1, "2026-01-03", "Example Hospitals", 2500, "refund", "Medical"),
        row(2, "2026-01-05", "EXAMPLE HOSPITAL", 2500, "debit", "Medical"),
        row(3, "2026-02-01", "Marketplace Seller Services", 700, "debit"),
        row(4, "2026-02-04", "MARKETPLACE", 700, "refund"),
    ]
    annotated = annotate_credit_types(
        rows, merchant_key=categorizer.normalize_merchant)
    by_id = {r["id"]: r for r in annotated}
    assert by_id[1]["effective_txn_type"] == "refund"
    assert by_id[1]["matched_debit_id"] == 2
    assert by_id[4]["effective_txn_type"] == "refund"
    assert by_id[4]["matched_debit_id"] == 3


def test_medical_descriptors_not_groceries():
    for desc in [
        "EXAMPLE SUPERHEALTH HOSPITAL",
        "CITY MEDICAL CENTRE",
        "EXAMPLE DIAGNOSTICS AND PATHOLOGY",
        "EXAMPLE MULTISPECIALITY CLINIC",
    ]:
        assert categorizer.categorize(desc)["category"] == "Medical", desc
    assert categorizer.categorize(
        "EXAMPLE HEALTH INSURANCE")["category"] == "Health Insurance"


def test_rent_platform_and_bbps_amount_become_rent():
    assert categorizer.categorize(
        "BBPS EXAMPLE RENT PLATFORM")["category"] in ("Rent", "Bills & Utilities")
    assert categorizer.categorize(
        "BBPS NOBROKER")["category"] == "Rent"
    rows = [
        row(1, "2026-01-02", "NOBROKER", 20000, "debit", "Rent"),
        row(2, "2026-02-02", "BBPS 123456", 20100, "debit",
            "Bills & Utilities"),
        row(3, "2026-02-03", "BBPS 654321", 500, "debit",
            "Bills & Utilities"),
    ]
    categories, _ = effective_categories(rows)
    assert categories[2] == "Rent"
    assert categories[3] == "Bills & Utilities"
    warnings = main._rent_warnings(rows + [
        row(4, "2026-02-04", "NOBROKER", 20000, "debit", "Rent"),
    ], {**categories, 4: "Rent"})
    assert warnings[0]["month"] == "2026-02"
    assert warnings[0]["count"] == 2


def test_fees_separate_from_net_spend():
    rows = [
        row(1, "2026-01-01", "STORE", 1000, "debit"),
        row(2, "2026-01-02", "ANNUAL FEE", 100, "fee", "Fees & Charges"),
        row(3, "2026-01-03", "INTEREST CHARGE", 25, "interest",
            "Fees & Charges"),
    ]
    totals = aggregate(rows)
    assert totals["net_spend"] == 1000
    assert totals["fees"] == 100
    assert totals["interest"] == 25
    assert totals["net_cost"] == 1125


def test_user_refund_pair_and_exclude_survive_clear(tmp_path, monkeypatch):
    from backend import db
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    def txn(day, desc, amount, txn_type):
        return {"date": day, "description": desc, "raw_description": desc,
                "amount": amount, "card": "Example Card",
                "category": "Travel", "source_file": "s.pdf",
                "txn_type": txn_type, "is_credit": txn_type != "debit"}
    rows = [
        txn("2026-01-01", "EXAMPLE AIRLINES", 5000, "debit"),
        txn("2026-01-02", "EXAMPLE AIRLINES", 5000, "debit"),
        txn("2026-02-01", "EXAMPLE AIRLINES CREDIT", 5000, "unmatched_credit"),
        txn("2026-02-02", "EXAMPLE AIRLINES CREDIT", 5000, "unmatched_credit"),
    ]
    db.insert_transactions(rows)
    stored = db.all_transactions(include_excluded=True)
    credit = [r for r in stored if r["is_credit"]][0]
    result = db.set_refund_pair(credit["id"], True)
    assert result["refund_pair"] is True
    assert result["paired_id"] is not None
    totals = aggregate(db.all_transactions())
    assert totals["refunds"] == 10000
    assert totals["net_spend"] == 0
    # Clear + reinsert: the user mark is fingerprint-keyed and reapplies.
    db.clear_all()
    db.insert_transactions(rows)
    totals = aggregate(db.all_transactions())
    assert totals["refunds"] == 10000
    assert totals["net_spend"] == 0
