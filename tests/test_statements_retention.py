"""Statements retention: payment-status heuristic, latest-per-card,
Due Soon, and the month-end markdown report.

All fixtures are synthetic/generic — no real statement data.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db, report
from backend.txn_types import is_payment_like


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _statement(source_file="statement-a.pdf", card="Example Card",
               statement_month="2026-05", period_start="2026-04-05",
               period_end="2026-05-04", due_date="2026-05-24",
               total_due=10000.0, minimum_due=500.0):
    return {
        "card": card,
        "source_file": source_file,
        "statement_month": statement_month,
        "period_start": period_start,
        "period_end": period_end,
        "total_due": total_due,
        "minimum_due": minimum_due,
        "due_date": due_date,
        "parsed_total": total_due,
        "txn_count": 3,
        "difference": 0.0,
        "coverage_pct": 100.0,
        "status": "ok",
    }


def _row(description="SWIGGY", amount=500.0, date="2026-05-01",
         card="Example Card", category="Food Delivery",
         txn_type="debit", source_file="statement-a.pdf"):
    return {
        "date": date,
        "description": description,
        "raw_description": description,
        "amount": amount,
        "card": card,
        "category": category,
        "source_file": source_file,
        "txn_type": txn_type,
        "is_credit": txn_type in ("refund", "cashback", "reversal", "payment"),
    }


def _payment(amount, date, **kw):
    return _row(description="PAYMENT RECEIVED - THANK YOU", amount=amount,
                date=date, category="Payments", txn_type="payment", **kw)


def _latest(today="2026-05-20"):
    rows = db.get_latest_statement_per_card(today=today)
    assert len(rows) == 1
    return rows[0]


# --------------------------------------------------------------------------- #
# Payment-status heuristic
# --------------------------------------------------------------------------- #
def test_paid_in_full(fresh_db):
    db.upsert_statement(_statement())
    db.insert_transactions([_payment(10000.0, "2026-05-10")])
    row = _latest()
    assert row["payment_status"] == "paid"
    assert row["amount_paid"] == 10000.0
    assert row["amount_remaining"] == 0.0
    assert row["payment_count"] == 1
    assert row["last_payment_date"] == "2026-05-10"
    assert row["days_until"] == 4
    assert row["is_overdue"] is False


def test_partial_payment(fresh_db):
    db.upsert_statement(_statement())
    db.insert_transactions([
        _payment(4000.0, "2026-05-10"),
        _payment(1000.0, "2026-05-12"),
    ])
    row = _latest()
    assert row["payment_status"] == "partial"
    assert row["amount_paid"] == 5000.0
    assert row["amount_remaining"] == 5000.0
    assert row["payment_count"] == 2


def test_unknown_when_no_coverage_past_due_date(fresh_db):
    # No payment seen, but parsed data stops before the due date: the
    # payment may simply not be in a parsed statement yet.
    db.upsert_statement(_statement())
    db.insert_transactions([_row(date="2026-05-01")])
    row = _latest(today="2026-05-20")
    assert row["payment_status"] == "unknown"
    assert row["amount_paid"] == 0.0
    assert row["amount_remaining"] == 10000.0
    assert row["is_overdue"] is False


def test_unpaid_when_data_covers_past_due_date(fresh_db):
    db.upsert_statement(_statement())
    # A later transaction proves data covers past the 2026-05-24 due
    # date, and no payment showed up.
    db.insert_transactions([_row(date="2026-06-02", source_file="statement-b.pdf")])
    row = _latest(today="2026-06-05")
    assert row["payment_status"] == "unpaid"
    assert row["days_until"] == -12
    assert row["is_overdue"] is True


def test_unknown_without_total_due(fresh_db):
    db.upsert_statement(_statement(total_due=None))
    db.insert_transactions([_payment(10000.0, "2026-05-10")])
    row = _latest()
    assert row["payment_status"] == "unknown"
    assert row["amount_remaining"] is None


def test_zero_total_due_is_paid(fresh_db):
    db.upsert_statement(_statement(total_due=0.0, minimum_due=0.0))
    assert _latest()["payment_status"] == "paid"


def test_payment_like_fallback_for_untyped_credit(fresh_db):
    # Row stored before txn_type existed: typed as a generic credit,
    # but the description reads like a bill payment.
    db.upsert_statement(_statement())
    db.insert_transactions([
        _row(description="BBPS PAYMENT RECEIVED", amount=10000.0,
             date="2026-05-10", category="Refunds", txn_type="refund"),
    ])
    assert _latest()["payment_status"] == "paid"


def test_debit_mentioning_payment_is_not_a_bill_payment(fresh_db):
    db.upsert_statement(_statement())
    db.insert_transactions([
        _row(description="PAYMENT RECEIVED FEE", amount=10000.0,
             date="2026-05-10", category="Fees & Charges", txn_type="fee"),
        _row(date="2026-06-02", source_file="statement-b.pdf"),
    ])
    assert _latest(today="2026-06-05")["payment_status"] == "unpaid"


def test_payment_during_period_settles_earlier_bill_not_this_one(fresh_db):
    # A payment inside the second statement's period settles the
    # earlier, still-unpaid bill first — it is not an upfront
    # payment toward the second bill.
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(
        source_file="statement-b.pdf", statement_month="2026-06",
        period_start="2026-05-05", period_end="2026-06-04",
        due_date="2026-06-24", total_due=5000.0, minimum_due=250.0))
    db.insert_transactions([_payment(10000.0, "2026-05-15")])
    rows = {r["statement_month"]: r
            for r in db.get_statements_with_payment_status(today="2026-06-10")}
    assert rows["2026-05"]["payment_status"] == "paid"
    assert rows["2026-06"]["amount_paid"] == 0.0


def test_allocation_oldest_first_no_double_count(fresh_db):
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(
        source_file="statement-b.pdf", statement_month="2026-06",
        period_start="2026-05-05", period_end="2026-06-04",
        due_date="2026-06-24", total_due=5000.0, minimum_due=250.0))
    # One payment overpaying the first bill during the second
    # statement's period: the excess is a credit balance the second
    # statement's total due already nets, so it must not be counted
    # again against the second bill.
    db.insert_transactions([_payment(12000.0, "2026-05-15")])
    rows = {r["statement_month"]: r
            for r in db.get_statements_with_payment_status(today="2026-06-10")}
    assert rows["2026-05"]["payment_status"] == "paid"
    assert rows["2026-05"]["amount_paid"] == 10000.0
    assert rows["2026-06"]["amount_paid"] == 0.0
    assert rows["2026-06"]["payment_status"] == "unknown"


def test_allocation_excess_rolls_when_both_bills_issued(fresh_db):
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(
        source_file="statement-b.pdf", statement_month="2026-06",
        period_start="2026-05-05", period_end="2026-06-04",
        due_date="2026-06-24", total_due=5000.0, minimum_due=250.0))
    # Paid after both statements were issued: oldest bill first,
    # remainder settles the newer one.
    db.insert_transactions([_payment(13000.0, "2026-06-10")])
    rows = {r["statement_month"]: r
            for r in db.get_statements_with_payment_status(today="2026-06-15")}
    assert rows["2026-05"]["payment_status"] == "paid"
    assert rows["2026-06"]["payment_status"] == "partial"
    assert rows["2026-06"]["amount_paid"] == 3000.0
    assert rows["2026-06"]["amount_remaining"] == 2000.0


def test_is_payment_like():
    assert is_payment_like("PAYMENT RECEIVED - THANK YOU")
    assert is_payment_like("BBPS")
    assert not is_payment_like("SWIGGY")
    assert not is_payment_like("")
    assert not is_payment_like(None)


# --------------------------------------------------------------------------- #
# Latest per card + Due Soon
# --------------------------------------------------------------------------- #
def test_latest_per_card_and_due_soon_excludes_paid(fresh_db):
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(
        source_file="other.pdf", card="Other Card", due_date="2026-05-18",
        total_due=2000.0))
    db.upsert_statement(_statement(
        source_file="nodue.pdf", card="No Due Card", due_date=None,
        total_due=3000.0))
    db.insert_transactions([
        _payment(10000.0, "2026-05-10"),
        # Coverage past Other Card's due date with no payment: unpaid.
        _row(date="2026-05-19", card="Other Card",
             source_file="other-b.pdf"),
    ])

    latest = db.get_latest_statement_per_card(today="2026-05-20")
    # Soonest due first; the card without a due date is kept, last.
    assert [r["card"] for r in latest] == [
        "Other Card", "Example Card", "No Due Card"]
    assert latest[0]["is_overdue"] is True
    assert latest[0]["days_until"] == -2

    due = db.get_due_soon(today="2026-05-20")
    # Paid Example Card and unknown-status No Due Card drop out;
    # known-unpaid overdue Other Card stays.
    assert [r["card"] for r in due] == ["Other Card"]
    assert due[0]["payment_status"] == "unpaid"


def test_api_statements_latest_and_summary(fresh_db):
    from backend import main

    db.upsert_statement(_statement(due_date="2999-05-24"))
    db.insert_transactions([_payment(4000.0, "2026-05-10")])
    latest = main.get_latest_statements()
    assert len(latest) == 1
    assert latest[0]["payment_status"] == "partial"
    assert latest[0]["amount_remaining"] == 6000.0
    statements = main.get_statements(card=None)
    assert statements[0]["payment_status"] == "partial"
    assert statements[0]["status"] == "ok"  # reconciliation untouched
    summary = main.get_summary()
    assert summary["due_soon"][0]["payment_status"] == "partial"


# --------------------------------------------------------------------------- #
# Month-end report
# --------------------------------------------------------------------------- #
def _seed_report_data():
    db.set_setting("monthly_income", "100000")
    db.insert_transactions([
        _row(description="SWIGGY", amount=1000.0, date="2026-04-10"),
        _row(description="SWIGGY", amount=2000.0, date="2026-05-01"),
        _row(description="AMAZON.IN", amount=3000.0, date="2026-05-02",
             category="Shopping"),
        # Matched refund nets in Shopping, not in a Refunds bucket.
        _row(description="AMAZON.IN", amount=3000.0, date="2026-05-03",
             category="Refunds", txn_type="refund"),
        _row(description="CASHBACK CREDIT", amount=200.0, date="2026-05-04",
             category="Cashback", txn_type="cashback"),
        _row(description="ANNUAL FEE", amount=500.0, date="2026-05-05",
             category="Fees & Charges", txn_type="fee"),
        _payment(9000.0, "2026-05-10"),
    ])
    db.upsert_statement(_statement())


def test_build_month_report(fresh_db):
    _seed_report_data()
    md = report.build_month_report("2026-05")
    assert md.startswith("# SpendLens — May 2026")
    # Gross 5000 - refund 3000 - cashback 200 = net 1800; + fee = 2300.
    assert "| Gross spend | ₹5,000 |" in md
    assert "| **Net spend** | **₹1,800** |" in md
    assert "| **Net cost** (net spend + fees + interest) | **₹2,300** |" in md
    assert "| Bill payments (not spend) | ₹9,000 |" in md
    # Category netting: Shopping fully refunded, Food Delivery intact.
    assert "| Shopping | ₹0 |" in md
    assert "| Food Delivery | ₹2,000 |" in md
    # Previous-month comparison and savings line.
    assert "vs April 2026 (₹1,000)" in md
    assert "savings rate" in md
    # Latest statement table with heuristic status (9000 of 10000 paid).
    assert "## Latest statement per card" in md
    assert "| Example Card | 2026-05 | ₹10,000 | ₹500 |" in md
    assert "partial" in md
    assert "₹1,000" in md  # remaining


def test_write_month_report_and_cli(fresh_db, tmp_path, capsys):
    _seed_report_data()
    out = tmp_path / "reports"
    path, markdown = report.write_month_report("2026-05", out_dir=str(out))
    assert path == str(out / "spendlens-2026-05.md")
    assert open(path, encoding="utf-8").read() == markdown

    assert report.main(["--month", "2026-05", "--out-dir", str(out)]) == 0
    assert "Wrote" in capsys.readouterr().out
    assert report.main(["--month", "2026-05", "--stdout"]) == 0
    assert "# SpendLens — May 2026" in capsys.readouterr().out


def test_report_month_validation(fresh_db):
    assert report.previous_month()  # smoke: returns YYYY-MM
    from datetime import date
    assert report.previous_month(date(2026, 1, 15)) == "2025-12"
    assert report.previous_month(date(2026, 5, 1)) == "2026-04"
    for bad in ("2026-13", "2026-5", "May 2026", ""):
        with pytest.raises(ValueError):
            report.validate_month(bad)


def test_report_endpoints(fresh_db, tmp_path, monkeypatch):
    from fastapi import HTTPException
    from backend import main

    _seed_report_data()
    monkeypatch.setenv("REPORTS_FOLDER", str(tmp_path / "reports"))
    response = main.get_monthly_report(month="2026-05")
    assert response.media_type == "text/markdown"
    assert b"# SpendLens" in response.body

    result = main.post_monthly_report(month="2026-05")
    assert result["ok"] is True
    assert result["month"] == "2026-05"
    assert os.path.isfile(result["path"])
    assert result["markdown"].startswith("# SpendLens — May 2026")

    with pytest.raises(HTTPException) as exc:
        main.get_monthly_report(month="2026-13")
    assert exc.value.status_code == 400
