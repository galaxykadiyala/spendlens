"""Card entity + rewards: seeding, CRUD, waiver progress, points expiry,
which-card ranking. All fixtures are synthetic/generic."""
import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db

TODAY = date(2026, 6, 15)


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _txn(card="Example Card", amount=1000.0, when="2026-06-01",
         description="EXAMPLE STORE", category="Shopping"):
    return {
        "date": when, "description": description,
        "raw_description": description, "amount": amount, "card": card,
        "category": category, "source_file": "statement-a.pdf",
    }


def test_seed_from_distinct_transaction_cards(fresh_db):
    db.insert_transactions([
        _txn(card="Alpha Card"), _txn(card="Beta Card", amount=2000.0),
        _txn(card="Alpha Card", amount=3000.0, when="2026-06-02"),
    ])
    cards = db.list_cards(today=TODAY)
    assert [c["name"] for c in cards] == ["Alpha Card", "Beta Card"]
    alpha = cards[0]
    assert alpha["total_spend"] == 4000.0
    assert alpha["transaction_count"] == 2
    assert alpha["categories"] == [{"category": "Shopping", "total": 4000.0}]
    # Seeding is idempotent.
    assert db.seed_cards_from_transactions() == 0
    assert len(db.list_cards(today=TODAY)) == 2


def test_card_crud_and_duplicate(fresh_db):
    card = db.create_card({
        "name": "Gamma Card", "credit_limit": 300000, "annual_fee": 999,
        "fee_waiver_threshold": 200000, "fee_waiver_period_months": 12,
        "points_balance": 4200, "points_expiry": "2027-01-31",
        "reward_rates": [{"category": "", "rate_per_100": 2},
                         {"category": "Fuel", "rate_per_100": 5}],
    })
    assert card["credit_limit"] == 300000
    assert card["base_rate_per_100"] == 2
    assert card["points_balance"] == 4200
    assert card["points_balance_source"] == "configured"
    with pytest.raises(ValueError):
        db.create_card({"name": "gamma card"})

    updated = db.update_card(card["id"], {"annual_fee": 499,
                                          "points_expiry": None})
    assert updated["annual_fee"] == 499
    assert updated["points_expiry"] is None
    assert updated["credit_limit"] == 300000  # untouched

    assert db.delete_card(card["id"]) is True
    assert db.list_cards(today=TODAY) == []
    assert db.delete_card(card["id"]) is False
    # Archived cards are not resurrected by seeding, and re-creating the
    # name restores the previous configuration.
    restored = db.create_card({"name": "Gamma Card"})
    assert restored["id"] == card["id"]
    assert restored["annual_fee"] == 499


def test_rename_carries_history(fresh_db):
    db.insert_transactions([_txn(card="Old Name")])
    db.insert_reward_summary("Old Name", "2026-05",
                             {"closing_balance": 100, "earned": 50})
    card = db.list_cards(today=TODAY)[0]
    renamed = db.update_card(card["id"], {"name": "New Name"})
    assert renamed["name"] == "New Name"
    assert renamed["total_spend"] == 1000.0
    assert renamed["points_balance"] == 100
    assert renamed["points_balance_source"] == "statement"
    rows, _ = db.query_transactions(card="New Name")
    assert len(rows) == 1


def test_fee_waiver_progress_trailing_window(fresh_db):
    db.insert_transactions([
        _txn(amount=60000.0, when="2026-01-10"),
        _txn(amount=50000.0, when="2025-06-20"),   # inside trailing 12m
        _txn(amount=99999.0, when="2025-06-10"),   # before window start
        _txn(amount=7777.0, when="2026-07-01"),    # future, excluded
    ])
    card = db.list_cards(today=TODAY)[0]
    db.update_card(card["id"], {"fee_waiver_threshold": 200000,
                                "fee_waiver_period_months": 12})
    waiver = db.get_card(card["id"], today=TODAY)["fee_waiver"]
    assert waiver["window_start"] == "2025-06-15"
    assert waiver["trailing_spend"] == 110000.0
    assert waiver["remaining"] == 90000.0
    assert waiver["pct"] == 55.0
    assert waiver["met"] is False

    db.update_card(card["id"], {"fee_waiver_threshold": 100000})
    waiver = db.get_card(card["id"], today=TODAY)["fee_waiver"]
    assert waiver["met"] is True and waiver["remaining"] == 0.0
    assert waiver["pct"] == 100.0


@pytest.mark.parametrize("days,warning,expired", [
    (60, True, False), (61, False, False), (0, True, False),
    (-5, True, True),
])
def test_points_expiry_warning_window(fresh_db, days, warning, expired):
    expiry = (TODAY + timedelta(days=days)).isoformat()
    card = db.create_card({"name": "Delta Card", "points_balance": 100,
                           "points_expiry": expiry})
    fetched = db.get_card(card["id"], today=TODAY)
    assert fetched["points_expiry_days"] == days
    assert fetched["points_expiry_warning"] is warning
    assert fetched["points_expired"] is expired


def test_expiry_warning_needs_positive_balance(fresh_db):
    expiry = (TODAY + timedelta(days=10)).isoformat()
    card = db.create_card({"name": "Empty Card", "points_balance": 0,
                           "points_expiry": expiry})
    assert db.get_card(card["id"], today=TODAY)["points_expiry_warning"] is False


def test_which_card_ranking(fresh_db):
    db.create_card({"name": "Base Card", "reward_rates": [
        {"category": "", "rate_per_100": 2}]})
    db.create_card({"name": "Fuel Card", "reward_rates": [
        {"category": "", "rate_per_100": 1},
        {"category": "Fuel", "rate_per_100": 6}]})
    db.create_card({"name": "Plain Card"})

    fuel = db.recommend_card(1000, category="Fuel", today=TODAY)
    assert fuel["best_card"] == "Fuel Card"
    top = fuel["recommendations"][0]
    assert top["estimated_points"] == 60.0
    assert top["rate_source"] == "configured_category"
    assert top["recommended"] is True

    shopping = db.recommend_card(1000, category="Shopping", today=TODAY)
    assert shopping["best_card"] == "Base Card"
    assert shopping["recommendations"][0]["rate_source"] == "configured_base"
    plain = shopping["recommendations"][-1]
    assert plain["card"] == "Plain Card" and plain["rate_source"] == "none"


def test_which_card_observed_fallback(fresh_db):
    db.insert_transactions([_txn(card="Observed Card", amount=10000.0)])
    db.insert_reward_summary("Observed Card", "2026-05",
                             {"closing_balance": 300, "earned": 300})
    result = db.recommend_card(2000, today=TODAY)
    top = result["recommendations"][0]
    assert top["card"] == "Observed Card"
    assert top["rate_source"] == "observed"
    assert top["rate_per_100"] == 3.0
    assert top["estimated_points"] == 60.0


def test_api_card_crud_and_which_card(fresh_db):
    from fastapi.testclient import TestClient
    from backend.main import app

    db.insert_transactions([_txn(card="Api Card", amount=5000.0)])
    with TestClient(app) as client:
        listed = client.get("/api/cards").json()
        assert listed[0]["card"] == "Api Card"  # legacy fields kept
        assert listed[0]["total"] == 5000.0 and listed[0]["pct"] == 100.0
        card_id = listed[0]["id"]

        resp = client.put(f"/api/cards/{card_id}", json={
            "credit_limit": 100000, "annual_fee": 500,
            "reward_rates": [{"category": "", "rate_per_100": 3}],
        })
        assert resp.status_code == 200
        assert resp.json()["base_rate_per_100"] == 3

        assert client.put(f"/api/cards/{card_id}",
                          json={"annual_fee": -1}).status_code == 400
        assert client.put("/api/cards/9999",
                          json={"annual_fee": 1}).status_code == 404
        assert client.post("/api/cards",
                           json={"name": "Api Card"}).status_code == 409
        assert client.post("/api/cards", json={}).status_code == 400

        created = client.post("/api/cards", json={"name": "Second Card"})
        assert created.status_code == 201
        second_id = created.json()["id"]

        which = client.get("/api/rewards/which-card",
                           params={"amount": 1000, "category": "Fuel"})
        assert which.status_code == 200
        assert which.json()["best_card"] == "Api Card"
        assert client.get("/api/rewards/which-card",
                          params={"amount": 0}).status_code == 422

        rates = client.get("/api/rewards/rates").json()
        assert isinstance(rates, list)
        optimize = client.get("/api/rewards/optimize").json()
        assert isinstance(optimize, list)

        assert client.delete(f"/api/cards/{second_id}").status_code == 200
        assert client.get(f"/api/cards/{second_id}").status_code == 404
        names = [c["name"] for c in client.get("/api/cards").json()]
        assert names == ["Api Card"]


def test_api_cards_expose_masked_last4_only(fresh_db):
    from fastapi.testclient import TestClient
    from backend.main import app

    txn = _txn(card="Masked Card", amount=1000.0)
    txn["card_number"] = "4111 1111 1111 1234"
    db.insert_transactions([txn, _txn(card="Plain Card", amount=500.0)])
    with TestClient(app) as client:
        listed = {c["card"]: c for c in client.get("/api/cards").json()}
    assert listed["Masked Card"]["last4"] == "1234"
    assert listed["Plain Card"]["last4"] is None
    # Nothing beyond the last four digits is exposed.
    assert "4111" not in str(listed["Masked Card"])
