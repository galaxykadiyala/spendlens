"""Trust fixes: merchant normalization, fingerprint dedupe, statement
reconciliation, statements table, and old-schema migration.

All fixtures are synthetic/generic — no real statement data.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db
from backend.categorizer import categorize, normalize_merchant
from backend.parser import build_statement_record, extract_statement_summary


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _row(description="SWIGGY", amount=500.0, date="2026-05-01",
         card="Example Card", source_file="statement-a.pdf"):
    return {
        "date": date,
        "description": description,
        "raw_description": description,
        "amount": amount,
        "card": card,
        "category": "Miscellaneous",
        "source_file": source_file,
    }


# --------------------------------------------------------------------------- #
# Merchant normalization
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,expected", [
    ("RSP*SWIGGY BENGALURU IN", "Swiggy"),
    ("PAYU*NETFLIX.COM 9876543210", "Netflix"),
    ("RAZORPAY*ZOMATO", "Zomato"),
    ("CCAvenue*BOOKMYSHOW MUMBAI", "Bookmyshow"),
    ("IND*LINKEDIN", "Linkedin"),
    ("IAP BLINK COMMERCE PVT LTD BANGALORE", "Blink Commerce"),
    ("POS AMAZON.IN", "Amazon"),
    ("UPI/123456789012/SWIGGY/HDFC", "Swiggy"),
    ("HPCL PETROL PUMP HYDERABAD", "HPCL Petrol Pump"),
    ("AMAZON PAY INDIA PVT LTD", "Amazon Pay"),
    ("APOLLO PHARMACY CHENNAI TAMIL NADU", "Apollo Pharmacy"),
    ("BUNDL TECHNOLOGIESBENGALURU", "Bundl Technologies"),
    ("POS/DMART PUNE MH", "DMART"),
    ("WWW.AIRTEL.IN", "Airtel"),
    ("SWIGGY 123456", "Swiggy"),
    ("BigBasket", "BigBasket"),
    ("LIC OF INDIA", "LIC Of India"),
    ("", ""),
    (None, ""),
])
def test_normalize_merchant(raw, expected):
    assert normalize_merchant(raw) == expected


def test_categorize_uses_normalized_name(fresh_db):
    assert categorize("RSP*SWIGGY BENGALURU IN")["category"] == "Food Delivery"
    assert categorize("PAYU*NETFLIX.COM")["category"] == "Subscriptions"


# --------------------------------------------------------------------------- #
# Statement summary extraction + reconciliation
# --------------------------------------------------------------------------- #
def test_extract_statement_summary_labels():
    text = (
        "Total Amount Due ₹ 12,345.67\n"
        "Minimum Amount Due ₹ 617.00\n"
        "Payment Due Date 18 May 2026\n"
        "Statement Period: 05 Apr 2026 to 04 May 2026\n"
    )
    summary = extract_statement_summary(text, card="Example Card")
    assert summary["card"] == "Example Card"
    assert summary["total_due"] == 12345.67
    assert summary["minimum_due"] == 617.0
    assert summary["due_date"] == "2026-05-18"
    assert summary["period_start"] == "2026-04-05"
    assert summary["period_end"] == "2026-05-04"
    assert summary["statement_month"] == "2026-05"


@pytest.mark.parametrize("text,total,minimum,due", [
    ("NET AMOUNT DUE: Rs. 8,000.00  MINIMUM AMOUNT DUE: Rs. 400.00  "
     "DUE DATE: 02/06/2026", 8000.0, 400.0, "2026-06-02"),
    ("Total Payment Due\nINR 1,23,456.78\nMinimum Payment Due\nINR 6,200\n"
     "Due Date\nMay 28, 2026", 123456.78, 6200.0, "2026-05-28"),
    ("Amount Payable 5000.50\nMinimum Due 250\nPay By Date 10-06-2026",
     5000.50, 250.0, "2026-06-10"),
    # Amount-before-label table layout.
    ("12,000.00 Total Amount Due\n600.00 Minimum Amount Due",
     12000.0, 600.0, None),
])
def test_extract_statement_summary_variants(text, total, minimum, due):
    summary = extract_statement_summary(text)
    assert summary["total_due"] == total
    assert summary["minimum_due"] == minimum
    assert summary["due_date"] == due


def test_minimum_is_not_read_as_total():
    summary = extract_statement_summary("Minimum Amount Due 999.00")
    assert summary["total_due"] is None
    assert summary["minimum_due"] == 999.0


def test_extract_statement_summary_missing_fields():
    summary = extract_statement_summary("Credit Limit 500000 Available Credit 480000")
    assert summary["total_due"] is None
    assert summary["due_date"] is None


def test_reconciliation_status_ok_warn_unknown():
    summary = extract_statement_summary("Total Amount Due 10,000.00")
    close = build_statement_record(
        summary, [_row(amount=9950.0)], card="Example Card",
        source_file="statement-a.pdf")
    assert close["status"] == "ok"  # within max(100, 2%)
    assert close["difference"] == -50.0
    assert close["coverage_pct"] == 99.5
    assert close["txn_count"] == 1

    far = build_statement_record(summary, [_row(amount=1000.0)])
    assert far["status"] == "warn"
    assert far["coverage_pct"] == 10.0

    unknown = build_statement_record({}, [])
    assert unknown["status"] == "unknown"
    assert unknown["difference"] is None
    assert unknown["coverage_pct"] is None
    assert unknown["parsed_total"] == 0.0


# --------------------------------------------------------------------------- #
# Fingerprint dedupe
# --------------------------------------------------------------------------- #
def test_insert_twice_dedupes(fresh_db):
    rows = [_row(), _row(description="AMAZON.IN", amount=999.0, date="2026-05-02")]
    assert db.insert_transactions_detailed(rows) == (2, 0)
    assert db.insert_transactions_detailed(rows) == (0, 2)
    assert db.insert_transactions(rows) == 0
    assert len(db.all_transactions()) == 2


def test_legitimate_identical_twins_in_one_batch_are_kept(fresh_db):
    twin_batch = [_row(), _row()]  # same day/amount/merchant, listed twice
    assert db.insert_transactions_detailed(twin_batch) == (2, 0)
    # Re-importing the same statement dedupes both.
    assert db.insert_transactions_detailed(twin_batch) == (0, 2)
    # An overlapping statement listing the purchase once also dedupes.
    assert db.insert_transactions_detailed([_row(source_file="statement-b.pdf")]) == (0, 1)
    assert len(db.all_transactions()) == 2


def test_gateway_variants_of_same_purchase_dedupe(fresh_db):
    assert db.insert_transactions_detailed([_row(description="RSP*SWIGGY BENGALURU IN")]) == (1, 0)
    assert db.insert_transactions_detailed(
        [_row(description="SWIGGY", source_file="statement-b.pdf")]) == (0, 1)


def test_fingerprint_depends_on_card_and_amount(fresh_db):
    assert db.insert_transactions_detailed([_row()]) == (1, 0)
    assert db.insert_transactions_detailed([_row(card="Other Card")]) == (1, 0)
    assert db.insert_transactions_detailed([_row(amount=501.0)]) == (1, 0)


# --------------------------------------------------------------------------- #
# Statements table
# --------------------------------------------------------------------------- #
def _statement(source_file="statement-a.pdf", card="Example Card",
               due_date="2026-05-28", total_due=10000.0):
    return {
        "card": card,
        "source_file": source_file,
        "statement_month": "2026-05",
        "period_start": "2026-04-05",
        "period_end": "2026-05-04",
        "total_due": total_due,
        "minimum_due": 500.0,
        "due_date": due_date,
        "parsed_total": total_due,
        "txn_count": 3,
        "difference": 0.0,
        "coverage_pct": 100.0,
        "status": "ok",
    }


def test_statement_upsert_and_get(fresh_db):
    assert db.upsert_statement(_statement()) == 1
    assert db.upsert_statement(_statement(total_due=11000.0)) == 1  # update
    statements = db.get_statements()
    assert len(statements) == 1
    assert statements[0]["total_due"] == 11000.0
    assert statements[0]["status"] == "ok"
    assert db.get_statements(card="Example Card")
    assert db.get_statements(card="Nope") == []
    # A 0-transaction statement still marks its file as parsed.
    assert db.source_already_parsed("statement-a.pdf")
    assert not db.source_already_parsed("statement-z.pdf")


def test_due_soon_latest_per_card_sorted(fresh_db):
    db.upsert_statement(_statement("old.pdf", due_date="2026-04-28"))
    db.upsert_statement(_statement("new.pdf", due_date="2026-05-28"))
    db.upsert_statement(_statement("other.pdf", card="Other Card",
                                   due_date="2026-05-20"))
    db.upsert_statement(_statement("ancient.pdf", card="Ancient Card",
                                   due_date="2025-01-01"))
    # Partial payments make the status known; unknown-status
    # statements are excluded from Due Soon.
    db.insert_transactions([
        {**_row(description="PAYMENT RECEIVED", amount=1000.0,
                date="2026-05-10"), "txn_type": "payment", "is_credit": 1},
        {**_row(description="PAYMENT RECEIVED", amount=1000.0,
                date="2026-05-10", card="Other Card",
                source_file="other-b.pdf"),
         "txn_type": "payment", "is_credit": 1},
    ])
    due = db.get_due_soon(today="2026-05-15")
    assert [(d["card"], d["due_date"], d["days_until"]) for d in due] == [
        ("Other Card", "2026-05-20", 5),
        ("Example Card", "2026-05-28", 13),
    ]


def test_clear_all_clears_statements_keeps_settings(fresh_db):
    db.insert_transactions([_row()])
    db.upsert_statement(_statement())
    db.set_setting("monthly_income", "123456")
    db.clear_all()
    assert db.all_transactions() == []
    assert db.get_statements() == []
    assert db.get_setting("monthly_income") == "123456"


def test_api_statements_and_summary_due_soon(fresh_db):
    from backend import main

    db.insert_transactions([
        _row(description="RSP*SWIGGY BENGALURU IN"),
        _row(description="SWIGGY", amount=300.0, date="2026-05-03"),
    ])
    db.upsert_statement(_statement(due_date="2999-05-28"))
    db.insert_transactions([
        {**_row(description="PAYMENT RECEIVED", amount=1000.0,
                date="2026-05-10", source_file="statement-b.pdf"),
         "txn_type": "payment", "is_credit": 1},
    ])
    statements = main.get_statements(card=None)
    assert len(statements) == 1 and statements[0]["card"] == "Example Card"
    summary = main.get_summary()
    assert summary["due_soon"][0]["card"] == "Example Card"
    # Merchant variants group under the normalized name.
    merchants = main.get_merchants()
    assert merchants[0]["merchant"] == "Swiggy"
    assert merchants[0]["count"] == 2
    assert merchants[0]["total"] == 800.0


# --------------------------------------------------------------------------- #
# Migration from the pre-fingerprint schema
# --------------------------------------------------------------------------- #
def test_migration_on_old_schema(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, description TEXT, raw_description TEXT,
            amount REAL, card TEXT, category TEXT, source_file TEXT,
            parsed_at TEXT
        );
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO settings VALUES ('monthly_income', '77777');
        """
    )
    conn.executemany(
        "INSERT INTO transactions (date, description, amount, card, category,"
        " source_file) VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("2026-05-01", "SWIGGY", 500.0, "Example Card", "Food Delivery", "a.pdf"),
            # Same purchase double-imported under a renamed file + gateway prefix.
            ("2026-05-01", "RSP*SWIGGY BENGALURU IN", 500.0, "Example Card",
             "Food Delivery", "a-copy.pdf"),
            ("2026-05-02", "AMAZON.IN", 999.0, "Example Card", "Shopping", "a.pdf"),
        ],
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    db.init_db()  # migration is idempotent

    txns = db.all_transactions()
    assert [t["id"] for t in txns] == [1, 3]  # duplicate removed, lowest id kept
    assert all(t["fingerprint"] for t in txns)
    assert db.get_monthly_income() == 77777.0
    assert db.get_statements() == []
    assert db.dedupe_existing() == 0

    conn = db.connect()
    try:
        index = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index'"
            " AND name = 'idx_txn_fingerprint'"
        ).fetchone()
        assert index is not None and "UNIQUE" in index["sql"].upper()
    finally:
        conn.close()

    # And new inserts dedupe against the backfilled rows.
    assert db.insert_transactions_detailed([_row(card="Example Card")]) == (0, 1)
