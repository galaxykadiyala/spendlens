"""Reward valuation: presets, rupee ranking, matrix, missed earnings.
Synthetic fixtures only (public product names, invented balances)."""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db
from backend.rewards_config import PRESETS, preset_for_card

TODAY = date(2026, 6, 15)


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


def _txn(card, amount=1000.0, when="2026-06-01", category="Shopping"):
    return {"date": when, "description": "EXAMPLE", "raw_description": "EXAMPLE",
            "amount": amount, "card": card, "category": category,
            "source_file": "statement.pdf"}


def test_all_presets_well_formed():
    assert len(PRESETS) == 12
    for p in PRESETS:
        assert p["point_value_inr"] > 0
        assert p["base_return_pct"] >= 0
        assert p["best_redemption"]


def test_preset_matching():
    assert preset_for_card("HDFC Diners Black")["key"] == "hdfc-diners-black"
    assert preset_for_card("Axis Horizon")["key"] == "axis-horizon"
    assert preset_for_card("Unknown Card") is None


def test_preset_seeds_config_and_valuation(fresh_db):
    db.insert_transactions([_txn("Example Diners Black")])
    card = db.list_cards(today=TODAY)[0]
    assert card["point_value_inr"] == 1.00
    assert card["cash_value_inr"] == 0.30
    assert card["base_return_pct"] == pytest.approx(3.33, abs=0.01)
    updated = db.update_card(card["id"], {"points_balance": 10000})
    assert updated["points_value_inr"] == 10000.0
    assert updated["points_cash_value_inr"] == 3000.0


def test_user_edit_not_overwritten_by_preset(fresh_db):
    db.insert_transactions([_txn("Example Diners Black")])
    card = db.list_cards(today=TODAY)[0]
    db.update_card(card["id"], {"point_value_inr": 0.5})
    again = db.list_cards(today=TODAY)[0]
    assert again["point_value_inr"] == 0.5


def test_which_card_ranks_by_rupees_not_points(fresh_db):
    # Many cheap points must lose to fewer valuable points.
    db.create_card({"name": "Cheap Points", "point_value_inr": 0.10,
                    "reward_rates": [{"category": "", "rate_per_100": 10}]})
    db.create_card({"name": "Valuable Points", "point_value_inr": 1.00,
                    "reward_rates": [{"category": "", "rate_per_100": 3}]})
    result = db.recommend_card(10000, today=TODAY)
    assert result["best_card"] == "Valuable Points"
    top, second = result["recommendations"][:2]
    assert top["estimated_value_inr"] == 300.0
    assert top["effective_return_pct"] == 3.0
    assert top["top3"] and second["top3"]
    assert second["value_diff_vs_best_inr"] == 200.0


def test_matrix_and_missed_earnings(fresh_db):
    db.insert_transactions([
        _txn("Example Diners Black", amount=10000, category="Fuel"),
        _txn("RBL Example XTRA", amount=10000, category="Shopping"),
    ])
    matrix = {r["category"]: r for r in db.reward_matrix(today=TODAY)}
    assert matrix["Fuel"]["best_card"] == "RBL Example XTRA"
    assert matrix["Fuel"]["best_return_pct"] == 7.5
    missed = db.missed_earnings(months=12, today=TODAY)
    # Fuel on Diners (0%) vs RBL 7.5% = ₹750 missed; shopping on RBL 1%
    # vs Diners 3.33% = ₹233 missed.
    assert missed["totals"]["missed_inr"] == pytest.approx(983, abs=1)
    assert missed["assumptions"]
    assert missed["by_month"] and missed["by_category"]


def test_playbook(fresh_db):
    db.insert_transactions([_txn("Example Diners Black")])
    playbook = db.reward_playbook(today=TODAY)
    assert playbook["routing_rules"]
    card = playbook["cards"][0]
    assert card["point_value_inr"] == 1.00
    assert any("Never redeem at cash value" in a for a in card["actions"])
