"""Regression: bill payments must never net against spend, and statement
headers / duplicates / paid allocation must survive incomplete layouts.

Synthetic fixtures only.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db
from backend.parser import extract_statement_summary
from backend.txn_types import aggregate, classify_transaction, normalize_type


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def test_upfront_payment_never_nets_against_spend():
    rows = [
        {"description": "STORE", "amount": 10000, "txn_type": "debit"},
        {"description": "STORE REFUND", "amount": 1000, "txn_type": "refund",
         "is_credit": 1},
        # Large upfront bill payment in the same month.
        {"description": "PAYMENT RECEIVED - THANK YOU", "amount": 9000,
         "txn_type": "payment", "is_credit": 1},
    ]
    totals = aggregate(rows)
    assert totals["gross_spend"] == 10000
    assert totals["net_spend"] == 9000  # gross - refund only
    assert totals["payments"] == 9000


@pytest.mark.parametrize("desc", [
    "CRED PAYMENT",
    "CRED",
    "NEFT CR-EXAMPLE BANK",
    "UPI/123456789012/PAYMENT",
    "ACH CREDIT",
    "AMOUNT RECEIVED",
    "TRANSFER FROM SAVINGS ACCOUNT",
    "BILL PAY",
])
def test_payment_channel_wordings_are_payments(desc):
    assert classify_transaction(desc, True) == "payment"


def test_stale_refund_type_with_payment_wording_is_payment():
    row = {"description": "PAYMENT RECEIVED - THANK YOU", "amount": 9000,
           "txn_type": "refund", "is_credit": 1}
    assert normalize_type(row) == "payment"
    totals = aggregate([
        {"description": "STORE", "amount": 10000, "txn_type": "debit"},
        row,
    ])
    assert totals["net_spend"] == 10000
    assert totals["payments"] == 9000


def test_summary_parenthetical_currency_and_labels():
    summary = extract_statement_summary(
        "Total Amount Due (₹) 12,345.00\n"
        "Minimum Amount Due (Rs) 500.00\n"
        "Pay By 01 Jan 2027\n"
    )
    assert summary["total_due"] == 12345.0
    assert summary["minimum_due"] == 500.0
    assert summary["due_date"] == "2027-01-01"


def test_summary_column_header_layout():
    summary = extract_statement_summary(
        "Total Amount Due  Minimum Amount Due  Payment Due Date\n"
        "12,345.00  500.00  01 Jan 2027\n"
    )
    assert summary["total_due"] == 12345.0
    assert summary["minimum_due"] == 500.0
    assert summary["due_date"] == "2027-01-01"


def test_summary_alternate_labels_and_credit_balance():
    summary = extract_statement_summary(
        "Closing Balance: -250.50\nMin Due: 0\nDue On 02/01/2027\n"
    )
    assert summary["total_due"] == -250.5
    assert summary["minimum_due"] == 0.0
    assert summary["due_date"] == "2027-01-02"


def _statement(source_file, **kw):
    base = {
        "card": "Example Card", "source_file": source_file,
        "statement_month": "2026-05", "period_start": "2026-04-05",
        "period_end": "2026-05-04", "due_date": "2026-05-24",
        "total_due": 10000.0, "minimum_due": 500.0,
        "parsed_total": 10000.0, "txn_count": 3, "status": "ok",
    }
    base.update(kw)
    return base


def test_duplicate_statements_collapse(fresh_db):
    db.upsert_statement(_statement("a.pdf"))
    db.upsert_statement(_statement("a-copy.pdf", total_due=None,
                                   minimum_due=None))
    rows = db.get_statements()
    assert len(rows) == 1
    assert rows[0]["total_due"] == 10000.0
    assert rows[0]["minimum_due"] == 500.0


def test_paid_allocation_without_period_end(fresh_db):
    db.upsert_statement(_statement("a.pdf", period_start=None,
                                   period_end=None))
    db.insert_transactions([{
        "date": "2026-06-02", "description": "PAYMENT RECEIVED",
        "raw_description": "PAYMENT RECEIVED", "amount": 10000.0,
        "card": "Example Card", "category": "Payments",
        "source_file": "b.pdf", "txn_type": "payment", "is_credit": 1,
    }])
    row = db.get_latest_statement_per_card(today="2026-06-05")[0]
    assert row["amount_paid"] == 10000.0
    assert row["payment_status"] == "paid"


def test_paid_so_far_when_total_due_unknown(fresh_db):
    db.upsert_statement(_statement("a.pdf", total_due=None))
    db.insert_transactions([{
        "date": "2026-05-10", "description": "CRED PAYMENT",
        "raw_description": "CRED PAYMENT", "amount": 7000.0,
        "card": "Example Card", "category": "Payments",
        "source_file": "b.pdf", "txn_type": "refund", "is_credit": 1,
    }])
    row = db.get_latest_statement_per_card(today="2026-05-20")[0]
    assert row["amount_paid"] == 7000.0
    assert row["payment_status"] == "unknown"
