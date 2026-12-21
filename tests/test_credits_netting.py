"""Credits/refunds netting + Axis Horizon detection.

All fixtures are synthetic/generic — no real statement data.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db, parser
from backend.parser import (
    build_statement_record,
    detect_card_from_text,
    diagnose_empty_statement,
    extract_statement_summary,
)
from backend.txn_types import aggregate, classify_transaction


class _Page:
    def __init__(self, text="", tables=None):
        self._text = text
        self._tables = tables or []

    def extract_text(self):
        return self._text

    def extract_tables(self):
        return self._tables


class _Pdf:
    def __init__(self, text="", tables=None):
        self.pages = [_Page(text, tables)]


def _types(rows):
    return [(r["description"], r["txn_type"], r["amount"]) for r in rows]


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("desc,is_credit,expected", [
    ("AMAZON", False, "debit"),
    ("AMAZON REFUND", True, "refund"),
    ("MERCHANT NAME", True, "unmatched_credit"),
    ("CASHBACK EARNED", True, "cashback"),
    ("STATEMENT CREDIT", True, "cashback"),
    ("FUEL SURCHARGE REVERSAL", True, "reversal"),
    ("ANNUAL FEE WAIVER", True, "reversal"),
    ("PAYMENT RECEIVED - THANK YOU", True, "payment"),
    ("BBPS PAYMENT", True, "payment"),
    ("ANNUAL FEE", False, "fee"),
    ("IGST @ 18%", False, "fee"),
    ("FINANCE CHARGE", False, "interest"),
    ("INTEREST CHARGE", False, "interest"),
])
def test_classify_transaction(desc, is_credit, expected):
    assert classify_transaction(desc, is_credit) == expected


def test_aggregate_net_math():
    rows = [
        {"description": "SHOP", "amount": 1000, "txn_type": "debit"},
        {"description": "SHOP REFUND", "amount": 400, "txn_type": "refund"},
        {"description": "CASHBACK", "amount": 50, "txn_type": "cashback"},
        {"description": "SURCHARGE REVERSAL", "amount": 10, "txn_type": "reversal"},
        {"description": "ANNUAL FEE", "amount": 500, "txn_type": "fee"},
        {"description": "INTEREST", "amount": 25, "txn_type": "interest"},
        {"description": "PAYMENT RECEIVED", "amount": 2000, "txn_type": "payment"},
    ]
    totals = aggregate(rows)
    assert totals["gross_spend"] == 1000
    assert totals["credits"] == 460
    assert totals["net_spend"] == 540
    assert totals["net_cost"] == 1065
    assert totals["payments"] == 2000


# --------------------------------------------------------------------------- #
# Parser families capture typed credits
# --------------------------------------------------------------------------- #
def test_hdfc_credits_typed():
    text = "\n".join([
        "01/04/2026| 10:00 AMAZON + 10 C 1,000.00 l",
        "02/04/2026| 10:00 AMAZON REFUND + C 1,000.00 l",
        "03/04/2026| 10:00 CC PAYMENT + C 5,000.00 l",
        "04/04/2026| 10:00 CASHBACK EARNED + C 100.00 l",
        "05/04/2026| 10:00 ANNUAL FEE C 500.00 l",
    ])
    rows = parser.parse_hdfc(_Pdf(text), "HDFC Swiggy", 2026)
    assert [r["txn_type"] for r in rows] == [
        "debit", "refund", "payment", "cashback", "fee"]
    assert all(r["is_credit"] for r in rows[1:4])


def test_hdfc_yearend_cr_typed():
    text = "\n".join([
        "01-Apr-2026 AMAZON 1,000.00 DR 1234",
        "02-Apr-2026 AMAZON REFUND 1,000.00 CR 1234",
        "03-Apr-2026 PAYMENT RECEIVED 5,000.00 CR 1234",
    ])
    rows = parser.parse_hdfc_yearend(_Pdf(text), "HDFC Year End", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment"]


def test_generic_table_separate_dr_cr_column():
    tables = [[
        ["01/04/2026", "AMAZON", "1,000.00", "DR"],
        ["02/04/2026", "AMAZON REFUND", "1,000.00", "CR"],
        ["03/04/2026", "PAYMENT RECEIVED", "5,000.00", "CR"],
        ["04/04/2026", "ANNUAL FEE", "500.00", "DR"],
    ]]
    rows = parser.parse_hsbc(_Pdf("", tables), "HSBC Live+", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment", "fee"]


def test_idfc_cr_rows_typed():
    text = "\n".join([
        "01 Apr 26 AMAZON 1,000.00 DR",
        "02 Apr 26 AMAZON REFUND 1,000.00 CR",
        "03 Apr 26 BILLDESK PAYMENT 5,000.00 CR",
        "04 Apr 26 ANNUAL FEE 500.00 DR",
    ])
    rows = parser._parse_idfc_lines(text, "IDFC Power+", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment", "fee"]


def test_rbl_credit_wording_typed():
    text = "\n".join([
        "THE MONTH GONE BY!",
        "1 Apr 2026 AMAZON 1,000.00",
        "2 Apr 2026 AMAZON REFUND 1,000.00",
        "3 Apr 2026 PAYMENT RECEIVED 5,000.00",
        "4 Apr 2026 GOODS & SERVICE TAX 90.00",
    ])
    rows = parser.parse_rbl(_Pdf(text), "RBL IndianOil", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment", "fee"]


def test_indusind_cr_typed():
    text = "\n".join([
        "Purchases & Cash Transactions for Example",
        "01/04/2026 AMAZON SHOPPING 10 1,000.00 DR",
        "02/04/2026 AMAZON REFUND SHOPPING 0 1,000.00 CR",
        "Payment Details for Example",
        "03/04/2026 PAYMENT RECEIVED MISCELLANEOUS 0 5,000.00 CR",
    ])
    rows = parser.parse_indusind(_Pdf(text), "IndusInd", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment"]


def test_stanchart_cr_typed():
    text = "\n".join([
        "010426 AMAZON 1,000.00",
        "020426 AMAZON REFUND 1,000.00 CR",
        "030426 BILL DESK PAYMENT 5,000.00 CR",
        "040426 IGST @ 18.00% 90.00",
    ])
    rows, _ = parser.parse_stanchart(
        _Pdf(text), "Standard Chartered Ultimate", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment", "fee"]


def test_icici_cr_typed():
    text = "\n".join([
        "01/04/2026 12345678901 AMAZON 10 1,000.00",
        "02/04/2026 12345678902 AMAZON REFUND 0 1,000.00 CR",
        "03/04/2026 12345678903 BBPS PAYMENT 0 5,000.00 CR",
        "04/04/2026 12345678904 CASHBACK 0 100.00 CR",
    ])
    rows = parser.parse_icici(_Pdf(text), "Amazon ICICI", 2026)
    assert [r["txn_type"] for r in rows] == [
        "debit", "refund", "payment", "cashback"]


def test_axis_horizon_lines_typed_and_labelled():
    text = "\n".join([
        "Axis Bank Statement",
        "05/04/2026 06/04/2026 AMAZON 1,000.00 Dr",
        "07/04/2026 08/04/2026 AMAZON REFUND 1,000.00 Cr",
        "09 Apr 2026 PAYMENT RECEIVED 5,000.00 CR",
        "10-04-2026 ANNUAL FEE 500.00 DR",
    ])
    rows = parser.parse_axis(_Pdf(text), "Axis Horizon", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "refund", "payment", "fee"]
    assert {r["card"] for r in rows} == {"Axis Horizon"}


def test_axis_detection_horizon_before_generic():
    assert detect_card_from_text(
        "Axis Bank Horizon Credit Card Statement") == "Axis Horizon"
    assert detect_card_from_text(
        "Your Horizon Card statement from Axis Bank") == "Axis Horizon"
    assert detect_card_from_text(
        "Axis Bank Amex Privilege Credit Card") == "Axis Amex"
    # Filename slug is the tiebreaker for generic Axis headers.
    assert parser._card_hint_from_filename(
        "axis_axis_horizon_2026-04-05_statement.pdf") == "Axis Horizon"
    assert parser._card_hint_from_filename(
        "axis_axis_amex_privilege_2026-04-05_statement.pdf") == "Axis Amex"
    # Generic Axis header + Horizon filename -> Horizon; explicit Amex
    # header wins over the hint.
    assert parser._resolve_card_hint(
        "Axis Amex", "AXIS BANK STATEMENT", "Axis Horizon") == "Axis Horizon"
    assert parser._resolve_card_hint(
        "Axis Amex", "AXIS BANK AMEX PRIVILEGE", "Axis Horizon") == "Axis Amex"


# --------------------------------------------------------------------------- #
# Empty-statement diagnosis
# --------------------------------------------------------------------------- #
def test_empty_statement_diagnosis():
    zero = extract_statement_summary("Total Amount Due 0.00")
    assert diagnose_empty_statement(zero, []) == "zero_total_due"
    none_text = extract_statement_summary(
        "Total Amount Due 0.00\nNo transactions during this period")
    assert diagnose_empty_statement(none_text, []) == "no_transactions_text"
    due = extract_statement_summary("Total Amount Due 1,000.00")
    assert diagnose_empty_statement(due, []) == "parser_miss_suspected"
    assert diagnose_empty_statement({}, []) == "unknown_empty"
    assert diagnose_empty_statement(due, [{"amount": 1}]) == ""

    record = build_statement_record(due, [], card="Example Card",
                                    source_file="empty.pdf")
    assert record["empty_reason"] == "parser_miss_suspected"
    assert record["parsed_net_spend"] == 0.0


def test_statement_record_typed_totals():
    summary = extract_statement_summary("Total Amount Due 1,065.00")
    rows = [
        {"description": "SHOP", "amount": 1000, "txn_type": "debit"},
        {"description": "REFUND", "amount": 400, "txn_type": "refund"},
        {"description": "ANNUAL FEE", "amount": 500, "txn_type": "fee"},
        {"description": "PAYMENT", "amount": 2000, "txn_type": "payment"},
    ]
    record = build_statement_record(summary, rows)
    assert record["parsed_gross"] == 1000
    assert record["parsed_refunds"] == 400
    assert record["parsed_net_spend"] == 600
    assert record["parsed_net_cost"] == 1100
    assert record["parsed_payments"] == 2000
    assert record["empty_reason"] == ""


# --------------------------------------------------------------------------- #
# DB migration + fingerprint type identity
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _row(description="AMAZON", amount=1000.0, date="2026-04-01",
         txn_type="debit", category="Shopping"):
    return {
        "date": date, "description": description,
        "raw_description": description, "amount": amount,
        "card": "Example Card", "category": category,
        "source_file": "statement-a.pdf", "txn_type": txn_type,
    }


def test_refund_does_not_dedupe_against_purchase(fresh_db):
    assert db.insert_transactions_detailed([_row()]) == (1, 0)
    # Same date/merchant/amount, opposite type: a distinct row.
    assert db.insert_transactions_detailed(
        [_row(txn_type="refund", date="2026-04-01")]) == (1, 0)
    # Re-parsing both (force re-parse after upgrade) adds nothing.
    assert db.insert_transactions_detailed(
        [_row(), _row(txn_type="refund")]) == (0, 2)
    rows = db.all_transactions()
    assert sorted(r["txn_type"] for r in rows) == ["debit", "unmatched_credit"]
    credit = [r for r in rows if r["txn_type"] == "unmatched_credit"][0]
    assert credit["is_credit"] == 1
    # Matched to the identical debit at read time, so it nets as refund.
    assert credit["effective_txn_type"] == "refund"
    assert credit["refund_matched"] is True


def test_migration_types_existing_rows_and_preserves_twins(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL, description TEXT, raw_description TEXT,
            amount REAL, card TEXT, category TEXT, source_file TEXT,
            parsed_at TEXT, confidence REAL DEFAULT 0.0,
            suggested_category TEXT DEFAULT '', card_number TEXT DEFAULT '',
            is_credit INTEGER DEFAULT 0, excluded INTEGER DEFAULT 0,
            fingerprint TEXT DEFAULT ''
        );
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    # Two legitimate identical purchases (distinct old fingerprints), one
    # fee debit and one stored credit, all pre-txn_type.
    conn.executemany(
        "INSERT INTO transactions (date, description, amount, card, category,"
        " source_file, is_credit, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("2026-04-01", "AMAZON", 1000.0, "Example Card", "Shopping", "a.pdf", 0, "fp-1"),
            ("2026-04-01", "AMAZON", 1000.0, "Example Card", "Shopping", "a.pdf", 0, "fp-2"),
            ("2026-04-02", "ANNUAL FEE", 500.0, "Example Card", "Fees & Charges", "a.pdf", 0, "fp-3"),
            ("2026-04-03", "AMAZON REFUND", 1000.0, "Example Card", "Shopping", "a.pdf", 1, "fp-4"),
        ],
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    db.init_db()  # idempotent

    rows = db.all_transactions()
    assert len(rows) == 4  # twins preserved
    assert [r["txn_type"] for r in rows] == ["debit", "debit", "fee", "refund"]
    # Force re-parse of the same statement adds nothing new.
    assert db.insert_transactions_detailed([_row(), _row()]) == (0, 2)


# --------------------------------------------------------------------------- #
# API net aggregation + refund category matching
# --------------------------------------------------------------------------- #
def test_api_net_spend_and_refund_category_matching(fresh_db):
    from backend import main

    db.insert_transactions([
        _row(),                                            # Shopping debit
        _row(description="AMAZON", txn_type="refund",
             date="2026-04-05", category="Refunds"),       # matched refund
        _row(description="UNKNOWN SHOP", amount=200.0,
             txn_type="refund", date="2026-04-06",
             category="Refunds"),                          # unmatched refund
        _row(description="CASHBACK", amount=50.0, txn_type="cashback",
             date="2026-04-07", category="Cashback"),
        _row(description="ANNUAL FEE", amount=500.0, txn_type="fee",
             date="2026-04-08", category="Fees & Charges"),
        _row(description="PAYMENT RECEIVED", amount=2000.0,
             txn_type="payment", date="2026-04-09", category="Payments"),
    ])

    summary = main.get_summary()
    assert summary["gross_spend"] == 1000.0
    # Only the matched refund nets; the unmatched credit is excluded
    # from net spend and surfaced for review instead.
    assert summary["refunds_total"] == 1000.0
    assert summary["unmatched_credits_total"] == 200.0
    assert summary["unmatched_credit_count"] == 1
    assert summary["unmatched_credits"][0]["amount"] == 200.0
    audit = summary["credit_audit_by_month"]["2026-04"]
    assert audit["refunds_netted"] == 1000.0
    assert audit["payments_excluded"] == 2000.0
    assert audit["unmatched_credits"] == 200.0
    assert audit["unmatched_credit_count"] == 1
    assert summary["net_spend"] == -50.0
    assert summary["total_spend"] == -50.0
    assert summary["fees_total"] == 500.0
    assert summary["net_cost"] == 450.0
    assert summary["payments_total"] == 2000.0
    assert summary["refunds_by_month"] == {"2026-04": 1000.0}
    assert summary["refunds_by_card"] == {"Example Card": 1000.0}
    assert summary["refunds_by_category"] == {"Shopping": 1000.0}
    assert summary["matched_refund_count"] == 1

    categories = {c["category"]: c for c in main.get_categories()}
    assert categories["Shopping"]["total"] == 0.0
    assert categories["Shopping"]["gross_spend"] == 1000.0
    assert categories["Shopping"]["refunds"] == 1000.0
    assert categories["Refunds"]["total"] == 0.0
    assert categories["Refunds"]["refund_unmatched"] == 200.0
    assert categories["Refunds"]["unmatched_credits"] == 200.0
    assert categories["Fees & Charges"]["fees"] == 500.0
    assert categories["Fees & Charges"]["net_cost"] == 500.0

    monthly = {(r["month"], r["category"]): r for r in main.get_monthly()}
    assert monthly[("2026-04", "Shopping")]["net_spend"] == 0.0
    assert monthly[("2026-04", "Shopping")]["refunds"] == 1000.0

    cards = main.get_cards()
    assert cards[0]["net_spend"] == -50.0
    assert cards[0]["refunds"] == 1000.0
    assert cards[0]["unmatched_credits"] == 200.0
    assert cards[0]["net_cost"] == 450.0

    merchants = {m["merchant"]: m for m in main.get_merchants()}
    assert merchants["Amazon"]["net_spend"] == 0.0
    assert merchants["Amazon"]["refunds"] == 1000.0

    # Auto-match counts pairs without excluding rows.
    result = main.post_auto_exclude_refunds()
    assert result["pairs_found"] == 1
    assert len(db.all_transactions()) == 6
