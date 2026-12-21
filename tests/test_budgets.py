"""Category budgets: CRUD, progress vs net spend (credits netted),
overspend/warning status, pace projection, and Insights alerts.

All fixtures are synthetic/generic — no real statement data.
"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import budgets as budget_service
from backend import db


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _row(description="SWIGGY", amount=500.0, date="2026-05-01",
         category="Food Delivery", txn_type="debit",
         source_file="statement-a.pdf"):
    return {
        "date": date,
        "description": description,
        "raw_description": description,
        "amount": amount,
        "card": "Example Card",
        "category": category,
        "source_file": source_file,
        "txn_type": txn_type,
        "is_credit": txn_type in ("refund", "cashback", "reversal", "payment"),
    }


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #
def test_budget_crud(fresh_db):
    created = db.create_budget("Food Delivery", 10000)
    assert created["category"] == "Food Delivery"
    assert created["monthly_limit"] == 10000.0
    assert [b["category"] for b in db.list_budgets()] == ["Food Delivery"]
    assert db.get_budget(created["id"])["id"] == created["id"]

    updated = db.update_budget(created["id"], monthly_limit=12000.5)
    assert updated["monthly_limit"] == 12000.5
    assert updated["category"] == "Food Delivery"
    renamed = db.update_budget(created["id"], category="Groceries")
    assert renamed["category"] == "Groceries"

    assert db.delete_budget(created["id"]) is True
    assert db.list_budgets() == []
    assert db.delete_budget(created["id"]) is False
    assert db.get_budget(created["id"]) is None
    assert db.update_budget(9999, monthly_limit=1) is None


def test_budget_validation(fresh_db):
    with pytest.raises(ValueError):
        db.create_budget("", 1000)
    with pytest.raises(ValueError):
        db.create_budget("Groceries", 0)
    with pytest.raises(ValueError):
        db.create_budget("Groceries", -500)
    with pytest.raises(ValueError):
        db.create_budget("Groceries", "not-a-number")
    db.create_budget("Groceries", 5000)
    with pytest.raises(ValueError, match="already exists"):
        db.create_budget("Groceries", 6000)
    other = db.create_budget("Fuel", 3000)
    with pytest.raises(ValueError, match="already exists"):
        db.update_budget(other["id"], category="Groceries")
    # Whitespace is trimmed so the UI/API cannot create near-dupes.
    assert db.create_budget("  Travel  ", 20000)["category"] == "Travel"


def test_budgets_survive_clear_all(fresh_db):
    db.create_budget("Groceries", 5000)
    db.insert_transactions([_row()])
    db.clear_all()
    assert db.all_transactions() == []
    assert [b["category"] for b in db.list_budgets()] == ["Groceries"]


def test_budgets_table_created_on_old_db(tmp_path, monkeypatch):
    # A DB from before budgets existed: init_db adds the table, and
    # CRUD also works if it is somehow called first.
    path = tmp_path / "old.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    conn = db.connect()
    conn.execute("DROP TABLE budgets")
    conn.commit()
    conn.close()
    assert db.create_budget("Fuel", 3000)["category"] == "Fuel"


# --------------------------------------------------------------------------- #
# Progress vs net spend
# --------------------------------------------------------------------------- #
def _seed_may():
    db.insert_transactions([
        _row(description="SWIGGY", amount=4000.0, date="2026-05-02"),
        _row(description="ZOMATO", amount=3000.0, date="2026-05-03"),
        # Matched refund nets in Food Delivery, not a Refunds bucket.
        _row(description="ZOMATO", amount=3000.0, date="2026-05-04",
             category="Refunds", txn_type="refund"),
        # Cashback stored in the category nets too.
        _row(description="CASHBACK CREDIT", amount=500.0, date="2026-05-05",
             category="Food Delivery", txn_type="cashback"),
        # Fees and payments never count toward a budget.
        _row(description="ANNUAL FEE", amount=999.0, date="2026-05-06",
             category="Food Delivery", txn_type="fee"),
        _row(description="PAYMENT RECEIVED", amount=8000.0, date="2026-05-07",
             category="Payments", txn_type="payment"),
        # Other month / other category noise.
        _row(description="SWIGGY", amount=7777.0, date="2026-04-02"),
        _row(description="BIGBASKET", amount=9000.0, date="2026-05-08",
             category="Groceries"),
    ])


def test_progress_nets_credits(fresh_db):
    _seed_may()
    db.create_budget("Food Delivery", 5000)
    db.create_budget("Groceries", 8000)
    rows = {r["category"]: r
            for r in budget_service.budget_progress(month="2026-05")}
    food = rows["Food Delivery"]
    # Gross 7000 - refund 3000 - cashback 500 = net 3500.
    assert food["gross_spend"] == 7000.0
    assert food["refunds"] == 3000.0
    assert food["cashback"] == 500.0
    assert food["spent"] == 3500.0
    assert food["remaining"] == 1500.0
    assert food["pct_used"] == 70.0
    assert food["status"] == "ok"
    assert food["overspent"] is False

    groceries = rows["Groceries"]
    assert groceries["spent"] == 9000.0
    assert groceries["overspent"] is True
    assert groceries["over_by"] == 1000.0
    assert groceries["remaining"] == -1000.0
    assert groceries["status"] == "over"
    # Most-at-risk first: the over-budget row leads.
    ordered = budget_service.budget_progress(month="2026-05")
    assert ordered[0]["category"] == "Groceries"


def test_progress_warning_and_empty_month(fresh_db):
    _seed_may()
    db.create_budget("Food Delivery", 4000)  # 3500/4000 = 87.5%
    row = budget_service.budget_progress(month="2026-05")[0]
    assert row["status"] == "warning"
    assert row["pct_used"] == 87.5

    empty = budget_service.budget_progress(month="2026-03")[0]
    assert empty["spent"] == 0.0
    assert empty["pct_used"] == 0.0
    assert empty["status"] == "ok"
    assert empty["projected_spend"] is None  # not the current month


def test_progress_projection_current_month(fresh_db):
    _seed_may()
    db.create_budget("Food Delivery", 10000)
    # 2026-05-10: spent 3500 in 10 days -> projected 3500/10*31.
    row = budget_service.budget_progress(
        month="2026-05", today=date(2026, 5, 10))[0]
    assert row["projected_spend"] == 10850.0
    assert row["projected_over"] is True
    assert row["status"] == "ok"  # not over yet, just on pace


def test_progress_month_validation(fresh_db):
    db.create_budget("Fuel", 3000)
    for bad in ("2026-13", "2026-5", "May"):
        with pytest.raises(ValueError):
            budget_service.budget_progress(month=bad)
    assert budget_service.current_month(date(2026, 5, 10)) == "2026-05"


def test_no_budgets_no_rows(fresh_db):
    assert budget_service.budget_progress(month="2026-05") == []
    assert budget_service.budget_alerts(month="2026-05") == []


# --------------------------------------------------------------------------- #
# Alerts + API
# --------------------------------------------------------------------------- #
def test_budget_alerts(fresh_db):
    _seed_may()
    db.create_budget("Groceries", 8000)       # over
    db.create_budget("Food Delivery", 4000)   # warning (87.5%)
    db.create_budget("Travel", 50000)         # fine, no spend
    alerts = budget_service.budget_alerts(month="2026-05")
    assert [(a["level"], a["amount"]) for a in alerts] == [
        ("red", 1000.0), ("amber", 500.0)]
    assert "Groceries is over budget" in alerts[0]["message"]
    assert "Food Delivery budget is 88% used" in alerts[1]["message"] \
        or "87" in alerts[1]["message"]


def test_budget_api(fresh_db):
    from fastapi import HTTPException
    from backend import main

    _seed_may()
    created = main.post_budget(
        main.BudgetBody(category="Food Delivery", monthly_limit=5000))
    assert created["category"] == "Food Delivery"

    with pytest.raises(HTTPException) as exc:
        main.post_budget(
            main.BudgetBody(category="Food Delivery", monthly_limit=1))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        main.post_budget(main.BudgetBody(category="Fuel", monthly_limit=0))
    assert exc.value.status_code == 400

    rows = main.get_budgets(month="2026-05")
    assert rows[0]["spent"] == 3500.0
    one = main.get_budget(created["id"], month="2026-05")
    assert one["pct_used"] == 70.0
    with pytest.raises(HTTPException) as exc:
        main.get_budget(9999, month="2026-05")
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        main.get_budgets(month="2026-13")
    assert exc.value.status_code == 400

    updated = main.put_budget(
        created["id"], main.BudgetUpdateBody(monthly_limit=3000))
    assert updated["monthly_limit"] == 3000.0
    assert main.get_budgets(month="2026-05")[0]["status"] == "over"

    # The Insights feed leads with current-month budget alerts.
    db.insert_transactions([
        _row(description="AIRLINE", amount=6000.0,
             date=date.today().isoformat(), category="Travel")])
    db.create_budget("Travel", 5000)
    insights = main.get_insights()
    assert insights[0]["level"] == "red"
    assert "over budget" in insights[0]["message"]

    assert main.delete_budget(created["id"]) == {
        "ok": True, "id": created["id"]}
    with pytest.raises(HTTPException) as exc:
        main.delete_budget(created["id"])
    assert exc.value.status_code == 404
