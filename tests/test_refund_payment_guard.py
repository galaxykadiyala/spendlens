"""Regression: generic credits must not net as refunds.

Only explicit refund wording or a credit matched to its original debit
nets against spend. Payment-channel credits are payments; other
unmatched credits are excluded and surfaced for review. Synthetic
fixtures only.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db
from backend.txn_types import (
    aggregate, annotate_credit_types, classify_transaction, normalize_type,
)


@pytest.mark.parametrize("desc,expected", [
    ("BILLDESK 123456", "payment"),
    ("BILL DESK 123456", "payment"),
    ("BILLDESK REFUND 123456", "refund"),
    ("BILLDESK REVERSAL 123456", "reversal"),
    ("MERCHANT NAME", "unmatched_credit"),
    ("MERCHANT REFUND", "refund"),
])
def test_credit_classification_guard(desc, expected):
    assert classify_transaction(desc, True) == expected


def _row(id_, date, desc, amount, txn_type, card="Example Card"):
    return {"id": id_, "date": date, "description": desc, "amount": amount,
            "card": card, "txn_type": txn_type,
            "is_credit": 0 if txn_type == "debit" else 1}


def test_billdesk_credit_typed_refund_becomes_payment():
    rows = [
        _row(1, "2026-05-01", "STORE", 10000, "debit"),
        # Stored as refund by an older parser; no refund wording.
        _row(2, "2026-05-10", "BILLDESK 987654", 9000, "refund"),
    ]
    totals = aggregate(rows)
    assert totals["refunds"] == 0
    assert totals["payments"] == 9000
    assert totals["net_spend"] == 10000


def test_generic_credit_nets_only_when_matched():
    debit = _row(1, "2026-05-01", "STORE", 1000, "debit")
    matched = _row(2, "2026-05-05", "STORE", 1000, "refund")
    unmatched = _row(3, "2026-05-06", "OTHER SHOP", 700, "refund")
    annotated = annotate_credit_types([debit, matched, unmatched])
    by_id = {r["id"]: r for r in annotated}
    assert by_id[2]["effective_txn_type"] == "refund"
    assert by_id[2]["refund_matched"] is True
    assert by_id[3]["effective_txn_type"] == "unmatched_credit"
    totals = aggregate(annotated)
    assert totals["refunds"] == 1000
    assert totals["unmatched_credits"] == 700
    assert totals["unmatched_credit_count"] == 1
    assert totals["net_spend"] == 0


def test_explicit_refund_nets_without_match():
    rows = [
        _row(1, "2026-05-01", "STORE", 10000, "debit"),
        _row(2, "2026-05-05", "STORE REFUND", 400, "refund"),
    ]
    totals = aggregate(rows)
    assert totals["refunds"] == 400
    assert totals["net_spend"] == 9600


def test_stale_generic_refund_normalizes_to_unmatched():
    row = _row(1, "2026-05-05", "SOME CREDIT", 500, "refund")
    assert normalize_type(row) == "unmatched_credit"


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def test_api_summary_audit_and_unmatched_list(fresh_db):
    from backend import main

    def txn(date, desc, amount, txn_type):
        return {"date": date, "description": desc, "raw_description": desc,
                "amount": amount, "card": "Example Card",
                "category": "Shopping", "source_file": "s.pdf",
                "txn_type": txn_type}

    db.insert_transactions([
        txn("2026-05-01", "STORE", 10000, "debit"),
        txn("2026-05-10", "BILLDESK 987654", 9000, "refund"),
        txn("2026-05-11", "MYSTERY CREDIT", 700, "refund"),
        txn("2026-05-12", "STORE REFUND", 1000, "refund"),
    ])
    summary = main.get_summary()
    assert summary["refunds_total"] == 1000.0
    assert summary["payments_total"] == 9000.0
    assert summary["unmatched_credits_total"] == 700.0
    assert summary["net_spend"] == 9000.0
    assert summary["unmatched_credits"][0]["description"] == "MYSTERY CREDIT"
    audit = summary["credit_audit_by_month"]["2026-05"]
    assert audit["refunds_netted"] == 1000.0
    assert audit["payments_excluded"] == 9000.0
    assert audit["unmatched_credits"] == 700.0
    assert audit["unmatched_credit_count"] == 1
    monthly = {(r["month"], r["category"]): r for r in main.get_monthly()}
    assert sum(r["unmatched_credits"] for r in monthly.values()) == 700.0
