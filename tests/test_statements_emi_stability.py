"""Statements dues, EMI rent exclusion and figure stability.

All fixtures are synthetic/generic — no real statement data.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db
from backend.emi import build_emi_plans, detect_emi
from backend.parser import extract_statement_summary


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _statement(source_file="a.pdf", card="Example Card", month="2026-05",
               start="2026-04-05", end="2026-05-04", due="2026-05-24",
               total=10000.0, minimum=500.0):
    return {
        "card": card, "source_file": source_file,
        "statement_month": month, "period_start": start,
        "period_end": end, "due_date": due, "total_due": total,
        "minimum_due": minimum, "parsed_total": total, "txn_count": 3,
        "difference": 0.0, "coverage_pct": 100.0, "status": "ok",
    }


def _payment(amount, date, card="Example Card"):
    return {
        "date": date, "description": "PAYMENT RECEIVED - THANK YOU",
        "raw_description": "PAYMENT RECEIVED - THANK YOU",
        "amount": amount, "card": card, "category": "Payments",
        "source_file": "b.pdf", "txn_type": "payment", "is_credit": 1,
    }


def _row(date, card="Example Card"):
    return {
        "date": date, "description": "EXAMPLE STORE",
        "raw_description": "EXAMPLE STORE", "amount": 100.0,
        "card": card, "category": "Shopping", "source_file": "b.pdf",
        "txn_type": "debit", "is_credit": 0,
    }


# --- statements ----------------------------------------------------------- #
def test_minimum_above_total_is_unknown(fresh_db):
    db.upsert_statement(_statement(total=1000.0, minimum=5000.0))
    row = db.get_latest_statement_per_card(today="2026-05-20")[0]
    assert row["minimum_due"] is None
    assert row["minimum_due_unknown"] is True


def test_parser_minimum_above_total_is_unknown():
    summary = extract_statement_summary(
        "Total Amount Due 1,000.00\nMinimum Amount Due 5,000.00\n"
        "Payment Due Date 24 May 2026")
    assert summary["total_due"] == 1000.0
    assert summary["minimum_due"] is None
    assert summary["minimum_due_unknown"] is True


def test_upfront_payment_during_period_counts(fresh_db):
    # No earlier statement: a payment inside the period is upfront
    # toward this bill, not lost.
    db.upsert_statement(_statement())
    db.insert_transactions([_payment(10000.0, "2026-04-20")])
    row = db.get_latest_statement_per_card(today="2026-05-20")[0]
    assert row["amount_paid"] == 10000.0
    assert row["payment_status"] == "paid"


def test_payment_after_previous_period_end_allocates_to_next(fresh_db):
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(
        source_file="b.pdf", month="2026-06", start="2026-05-05",
        end="2026-06-04", due="2026-06-24", total=5000.0, minimum=250.0))
    # First bill settled, then an upfront payment during the second
    # period (after the first period ended, before the second ends).
    db.insert_transactions([
        _payment(10000.0, "2026-05-10"),
        _payment(5000.0, "2026-05-20"),
    ])
    rows = {r["statement_month"]: r
            for r in db.get_statements_with_payment_status(today="2026-06-10")}
    assert rows["2026-05"]["payment_status"] == "paid"
    assert rows["2026-06"]["amount_paid"] == 5000.0
    assert rows["2026-06"]["payment_status"] == "paid"


def test_card_name_mismatch_still_allocates(fresh_db):
    db.upsert_statement(_statement(card="Example Card"))
    db.insert_transactions([_payment(10000.0, "2026-05-10",
                                     card="example-card")])
    row = db.get_latest_statement_per_card(today="2026-05-20")[0]
    assert row["payment_status"] == "paid"


def test_unknown_status_past_due_is_not_overdue(fresh_db):
    db.upsert_statement(_statement())
    row = db.get_latest_statement_per_card(today="2026-06-05")[0]
    assert row["payment_status"] == "unknown"
    assert row["is_overdue"] is False
    assert db.get_due_soon(today="2026-06-05") == []


def test_zero_and_credit_balance_never_overdue_or_due_soon(fresh_db):
    db.upsert_statement(_statement(total=0.0, minimum=0.0))
    db.upsert_statement(_statement(
        source_file="c.pdf", card="Other Card", total=-500.0,
        minimum=0.0))
    rows = db.get_latest_statement_per_card(today="2026-06-05")
    assert all(r["is_overdue"] is False for r in rows)
    assert all(r["payment_status"] == "paid" for r in rows)
    assert db.get_due_soon(today="2026-06-05") == []


def test_identical_dues_consecutive_months_flagged_stale(fresh_db):
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(
        source_file="b.pdf", month="2026-06", start="2026-05-05",
        end="2026-06-04", due="2026-06-24"))  # same total/min/due day
    db.insert_transactions([_row("2026-07-01")])  # coverage past due
    rows = {r["statement_month"]: r
            for r in db.get_statements_with_payment_status(today="2026-07-05")}
    assert rows["2026-05"]["stale_suspected"] is False
    assert rows["2026-06"]["stale_suspected"] is True
    assert rows["2026-06"]["is_overdue"] is False
    assert rows["2026-06"]["payment_status"] == "unknown"
    assert all(r["statement_month"] != "2026-06"
               for r in db.get_due_soon(today="2026-07-05"))


def test_missing_due_date_estimated_never_overdue(fresh_db):
    db.upsert_statement(_statement(due=None))
    db.insert_transactions([_payment(4000.0, "2026-05-10"),
                            _row("2026-08-01")])
    row = db.get_latest_statement_per_card(today="2026-08-05")[0]
    assert row["due_date"] is None
    assert row["due_date_is_estimated"] is True
    assert row["due_date_estimated"] == "2026-05-24"  # period end + 20d
    assert row["days_until"] is None
    assert row["is_overdue"] is False
    assert row["payment_status"] == "partial"


def test_due_soon_only_known_remaining(fresh_db):
    db.upsert_statement(_statement())
    db.insert_transactions([_payment(4000.0, "2026-05-10")])
    due = db.get_due_soon(today="2026-05-20")
    assert [r["card"] for r in due] == ["Example Card"]
    assert due[0]["amount_remaining"] == 6000.0


# --- EMI ------------------------------------------------------------------ #
def _emi_row(i, date, desc, amount=1000, **kw):
    row = {"id": i, "date": date, "description": desc,
           "raw_description": desc, "amount": amount,
           "card": "Example Card", "is_credit": 0,
           "category": kw.pop("category", "Shopping")}
    row.update(kw)
    return row


def test_rent_in_emi_section_still_excluded():
    assert detect_emi(_emi_row(
        1, "2026-02-05", "EXAMPLE RENT PLATFORM EMI 123456789", 25000,
        section="emi", emi_flag=1)) is None


def test_bbps_rent_descriptors_excluded():
    for desc in ("BBPS RENT PAYMENT EMI 123456",
                 "BBPS LANDLORD PAYMENT EMI 3/12",
                 "RENT VIA BBPS EMI DEBIT"):
        assert detect_emi(_emi_row(1, "2026-02-05", desc, 25000,
                                   section="emi", emi_flag=1)) is None, desc


def test_rent_category_excluded_whatever_descriptor():
    assert detect_emi(_emi_row(
        1, "2026-02-05", "BBPS PAYMENT EMI 123456", 25000,
        category="Rent", section="emi", emi_flag=1)) is None


def test_merchant_emi_wording_overrides_rent_word():
    meta = detect_emi(_emi_row(
        1, "2026-02-05", "MER EMI RENTOMOJO 123456", 1000,
        section="emi", emi_flag=1))
    assert meta is not None and meta["confidence"] == "confirmed"


def test_next_expected_never_in_past_for_active():
    rows = [_emi_row(1, "2026-01-10", "EXAMPLE STORE EMI 1/12"),
            _emi_row(2, "2026-02-10", "EXAMPLE STORE EMI 2/12")]
    plan = build_emi_plans(rows, today="2026-05-20")["plans"][0]
    assert plan["status"] == "active"
    assert plan["next_expected_month"] >= "2026-05"


def test_next_expected_capped_by_remaining_becomes_unknown():
    rows = [_emi_row(1, "2026-01-10", "EXAMPLE STORE EMI 11/12")]
    plan = build_emi_plans(rows, today="2026-06-20")["plans"][0]
    assert plan["status"] == "unknown"
    assert plan["next_expected_month"] is None


def test_emi_summary_matches_plans_shown():
    rows = [_emi_row(1, "2026-04-10", "EXAMPLE STORE EMI 1/12", 1000),
            _emi_row(2, "2026-05-10", "EXAMPLE STORE EMI 2/12", 1000),
            _emi_row(3, "2026-05-11", "EXAMPLE RENT EMI 999999", 25000,
                     section="emi", emi_flag=1)]
    data = build_emi_plans(rows, today="2026-05-20")
    assert data["summary"]["plan_count"] == len(data["plans"]) == 1
    assert data["summary"]["total_paid"] == sum(
        p["total_paid"] for p in data["plans"])


# --- stability ------------------------------------------------------------ #
def test_summary_stamps_and_single_payload(fresh_db):
    from backend import main

    db.insert_transactions([
        _row("2026-03-05"), _row("2026-04-05"), _row("2026-05-05")])
    summary = main.get_summary()
    assert summary["rules_version"] == main.RULES_VERSION
    assert summary["data_as_of"] is not None
    assert summary["data_as_of"] >= "2026-05-05"
    # Monthly rows ride in the summary and match the monthly endpoint.
    assert summary["monthly_rows"] == main.get_monthly()
    # Subscription count in summary matches insights messages.
    insights = main.get_insights()
    sub_insights = [i for i in insights
                    if "Detected subscription" in i["message"]]
    assert summary["subscriptions_count"] == len(sub_insights)
    assert summary["subscriptions_count"] == len(summary["subscriptions"])
