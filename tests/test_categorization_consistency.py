"""Categorization consistency, card-count union and headline rounding.

Read-time recategorization (hospital rows stored as Groceries, EMI
interest/principal, generic Miscellaneous rescue), Overview/Cards card
count agreement, and headline totals as the sum of rounded card
totals. All fixtures are synthetic/generic.
"""
import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import categorizer, db


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    return tmp_path


@pytest.fixture()
def client(fresh_db):
    from fastapi.testclient import TestClient
    from backend.main import app
    with TestClient(app) as c:
        yield c


def _txn(description="EXAMPLE STORE", amount=500.0, date="2026-05-01",
         category="Miscellaneous", card="Example Card", **extra):
    row = {
        "date": date, "description": description,
        "raw_description": description, "amount": amount,
        "card": card, "category": category,
        "source_file": "statement-a.pdf",
    }
    row.update(extra)
    return row


def _categories(client):
    return {c["category"]: c for c in client.get("/api/categories").json()}


# --------------------------------------------------------------------------- #
# Priority order + generic rules (parse-time categorization)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("description,expected", [
    # Specific beats generic channel/merchant keywords.
    ("BBPS LIC PREMIUM PAYMENT", "Insurance"),          # insurance > bills
    ("BILLDESK EXAMPLE HEALTH INSURANCE", "Health Insurance"),
    ("APOLLO PHARMACY SUPERMARKET", "Medical"),         # medical > groceries
    ("CITY HOSPITAL SUPERMARKET", "Medical"),
    ("BBPS HOUSE RENT", "Rent"),                        # rent > bills
    ("MER EMI EXAMPLE MARKETPLACE", "EMI"),
    ("MER EMI INT 123456", "EMI Interest"),
    ("INTEREST CHARGE", "Interest"),
    # Word-boundary guards for short/generic keywords.
    ("LICIOUS", "Groceries"),                           # not LIC insurance
    ("PARENT STORE", "Shopping"),                       # not rent
    # Generic Miscellaneous reduction.
    ("EXAMPLE PETROLEUM", "Fuel"),
    ("MOBILE RECHARGE", "Bills & Utilities"),
    ("EXAMPLE STREAMING SUBSCRIPTION", "Subscriptions"),
    ("EXAMPLE PHARMACY", "Medical"),
    ("EXAMPLE AIRLINES FLIGHT", "Travel"),
    ("EXAMPLE FOOD COURT", "Food & Dining"),
    ("EXAMPLE DEPARTMENTAL STORE", "Shopping"),
    ("EXAMPLE GROCERY", "Groceries"),
    ("EXAMPLE TAXI", "Transport"),
    ("EXAMPLE COLLEGE FEE", "Education"),
    # Gateway descriptors resolve to the underlying merchant / biller.
    ("RAZORPAY*EXAMPLE PHARMACY", "Medical"),
    ("BILLDESK EXAMPLE ELECTRICITY BILL", "Bills & Utilities"),
    ("BILLDESK", "Bills & Utilities"),
])
def test_categorize_priority_and_generic(description, expected):
    assert categorizer.rule_category(description) == expected


def test_categorize_unknown_stays_miscellaneous(fresh_db):
    result = categorizer.categorize("ZZQ UNKNOWN THING")
    assert result == {"category": "Miscellaneous", "confidence": 0.0}


# --------------------------------------------------------------------------- #
# Read-time recategorization of stored rows
# --------------------------------------------------------------------------- #
def test_hospital_stored_as_groceries_reads_as_medical(client):
    db.insert_transactions([
        _txn("CITY HOSPITAL", amount=5000.0, category="Groceries",
             confidence=1.0),
        _txn("EXAMPLE GROCERY", amount=1000.0, date="2026-05-02",
             category="Groceries", confidence=1.0),
        _txn("EXAMPLE HEALTH INSURANCE", amount=2000.0, date="2026-05-03",
             category="Miscellaneous", confidence=0.0),
    ])
    cats = _categories(client)
    assert cats["Medical"]["total"] == 5000.0
    assert cats["Groceries"]["total"] == 1000.0
    assert cats["Health Insurance"]["total"] == 2000.0
    # Stored rows are not rewritten.
    rows, _ = db.query_transactions(order_by="id", order_dir="ASC")
    assert [r["category"] for r in rows] == [
        "Groceries", "Groceries", "Miscellaneous"]
    # The transactions list exposes and filters on the effective category.
    listed = client.get("/api/transactions",
                        params={"category": "Medical"}).json()
    assert listed["total"] == 1
    assert listed["transactions"][0]["effective_category"] == "Medical"


def test_user_override_wins_over_read_time_recategorization(client):
    db.save_override("city hospital", "Groceries")
    db.insert_transactions([
        _txn("CITY HOSPITAL", amount=5000.0, category="Groceries",
             confidence=1.0),
    ])
    cats = _categories(client)
    assert cats["Groceries"]["total"] == 5000.0
    assert "Medical" not in cats


def test_miscellaneous_generic_rescue_and_confirmed_misc_kept(client):
    db.insert_transactions([
        _txn("EXAMPLE FOOD COURT", amount=800.0, confidence=0.0),
        _txn("EXAMPLE PETROLEUM", amount=1500.0, date="2026-05-02",
             confidence=0.0),
        # User-confirmed Miscellaneous is left alone.
        _txn("EXAMPLE FOOD COURT", amount=300.0, date="2026-05-03",
             confidence=1.0),
        _txn("ZZQ UNKNOWN THING", amount=100.0, date="2026-05-04",
             confidence=0.0),
    ])
    cats = _categories(client)
    assert cats["Food & Dining"]["total"] == 800.0
    assert cats["Fuel"]["total"] == 1500.0
    assert cats["Miscellaneous"]["total"] == 400.0
    # Resolved rows leave the review queue; unresolved ones stay.
    queue = client.get("/api/review-queue").json()
    assert [t["description"] for t in queue["transactions"]] == [
        "ZZQ UNKNOWN THING"]


def test_emi_interest_and_principal_categories(client):
    db.insert_transactions([
        _txn("MER EMI EXAMPLE MARKETPLACE", amount=10000.0,
             category="Shopping", confidence=1.0),
        _txn("MER EMI INT 123456", amount=450.0, date="2026-05-02",
             category="Miscellaneous", txn_type="interest"),
        _txn("INTEREST CHARGE", amount=200.0, date="2026-05-03",
             category="Miscellaneous", txn_type="interest"),
    ])
    cats = _categories(client)
    assert cats["EMI"]["total"] == 10000.0
    assert cats["EMI Interest"]["interest"] == 450.0
    assert cats["Interest"]["interest"] == 200.0
    assert "Shopping" not in cats


def test_refund_nets_in_effective_category(client):
    db.insert_transactions([
        _txn("CITY HOSPITAL", amount=5000.0, category="Groceries",
             confidence=1.0),
        _txn("CITY HOSPITAL REFUND", amount=5000.0, date="2026-05-10",
             category="Refunds", txn_type="refund", is_credit=1),
    ])
    cats = _categories(client)
    assert cats["Medical"]["total"] == 0.0
    assert cats["Medical"]["refunds"] == 5000.0


# --------------------------------------------------------------------------- #
# Card count: transaction + statement + cards-table union
# --------------------------------------------------------------------------- #
def test_card_count_union_overview_and_cards_agree(client):
    db.insert_transactions([_txn(card="Alpha Card")])
    # Statement-only card: a statement record with no transactions.
    db.upsert_statement({
        "card": "Beta Card", "source_file": "beta-2026-05.pdf",
        "statement_month": "2026-05", "total_due": 1000.0,
        "due_date": "2026-06-01", "txn_count": 0,
    })
    # Cards-table-only card.
    db.create_card({"name": "Gamma Card"})
    # Archived card with transactions stays hidden everywhere.
    db.insert_transactions([
        _txn(card="Delta Card", date="2026-05-02", amount=700.0)])
    delta = [c for c in db.list_cards() if c["name"] == "Delta Card"][0]
    assert db.delete_card(delta["id"]) is True

    summary = client.get("/api/summary").json()
    cards = client.get("/api/cards").json()
    assert summary["cards"] == ["Alpha Card", "Beta Card", "Gamma Card"]
    assert summary["card_count"] == 3
    assert sorted(c["card"] for c in cards) == summary["cards"]
    beta = [c for c in cards if c["card"] == "Beta Card"][0]
    assert beta["total"] == 0.0


# --------------------------------------------------------------------------- #
# Headline rounding: sum of rounded card totals
# --------------------------------------------------------------------------- #
def test_headline_is_sum_of_rounded_card_totals(client):
    # Same month, two cards: paise-exact total 301.20 rounds to 301,
    # but the rounded card totals (101 + 201) sum to 302.
    db.insert_transactions([
        _txn(card="Alpha Card", amount=100.60),
        _txn(card="Beta Card", amount=200.60, date="2026-05-02"),
    ])
    summary = client.get("/api/summary").json()
    cards = client.get("/api/cards").json()
    rounded_card_sum = sum(math.floor(c["total"] + 0.5) for c in cards)
    assert rounded_card_sum == 302
    assert summary["total_spend"] == rounded_card_sum
    assert summary["net_spend"] == rounded_card_sum
    assert summary["gross_spend"] == rounded_card_sum
    assert summary["net_cost"] == rounded_card_sum
    # The exact breakdown is still available at paise precision.
    assert summary["breakdown"]["net_spend"] == 301.2
