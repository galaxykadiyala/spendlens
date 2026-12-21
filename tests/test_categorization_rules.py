"""Categorization quality: rules CRUD, built-in rules view, bulk categorize
with learn-from-correction and its opt-out. Fixtures are synthetic/generic."""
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
         category="Miscellaneous"):
    return {
        "date": date, "description": description,
        "raw_description": description, "amount": amount,
        "card": "Example Card", "category": category,
        "source_file": "statement-a.pdf",
    }


def _ids():
    rows, _ = db.query_transactions(order_by="id", order_dir="ASC")
    return [r["id"] for r in rows]


# --------------------------------------------------------------------------- #
# Merchant patterns + built-ins
# --------------------------------------------------------------------------- #
def test_merchant_pattern_generalizes():
    assert categorizer.merchant_pattern("RSP*SWIGGY BENGALURU IN") == "swiggy"
    assert categorizer.merchant_pattern("PAYU*NETFLIX.COM 9876543210") == "netflix"
    assert categorizer.merchant_pattern("") == ""


def test_builtin_rules_view(fresh_db):
    rules = categorizer.builtin_rules()
    by_cat = {r["category"]: r["keywords"] for r in rules}
    assert "swiggy" in by_cat["Food Delivery"]
    assert all(r["keywords"] for r in rules)


def test_user_rule_wins_over_builtin(fresh_db):
    db.save_override("swiggy", "Groceries")
    assert categorizer.categorize("RSP*SWIGGY BENGALURU IN")["category"] == "Groceries"


# --------------------------------------------------------------------------- #
# Rules API CRUD
# --------------------------------------------------------------------------- #
def test_rules_crud_api(client):
    db.insert_transactions([
        _txn("ACME WIDGETS"), _txn("ACME WIDGETS ONLINE", date="2026-05-02"),
        _txn("OTHER SHOP", date="2026-05-03"),
    ])

    preview = client.get("/api/rules/preview", params={"pattern": "acme"})
    assert preview.json() == {"pattern": "acme", "match_count": 2}
    assert client.get("/api/rules/preview",
                      params={"pattern": "a"}).status_code == 400

    created = client.post("/api/rules",
                          json={"pattern": "Acme", "category": "Shopping"})
    assert created.status_code == 201
    assert created.json()["retroactive_updated"] == 2
    rows, _ = db.query_transactions(category="Shopping")
    assert len(rows) == 2

    listed = client.get("/api/rules").json()
    assert listed["user_rules"] == [
        {"pattern": "acme", "category": "Shopping", "match_count": 2}]
    assert any(r["category"] == "Fuel" for r in listed["builtin_rules"])
    assert "Shopping" in listed["categories"]

    edited = client.put("/api/rules", json={
        "pattern": "acme", "category": "Education"})
    assert edited.json()["retroactive_updated"] == 2
    rows, _ = db.query_transactions(category="Education")
    assert len(rows) == 2

    renamed = client.put("/api/rules", json={
        "pattern": "acme", "new_pattern": "acme widgets",
        "category": "Shopping"})
    assert renamed.json()["pattern"] == "acme widgets"
    assert dict(db.get_overrides()) == {"acme widgets": "Shopping"}

    assert client.put("/api/rules", json={
        "pattern": "nope", "category": "Shopping"}).status_code == 404
    assert client.post("/api/rules", json={
        "pattern": "x", "category": "Shopping"}).status_code == 400
    assert client.post("/api/rules", json={
        "pattern": "ok pattern", "category": ""}).status_code == 400

    deleted = client.delete("/api/rules", params={"pattern": "acme widgets"})
    assert deleted.status_code == 200
    assert db.get_overrides() == []
    # Deleting a rule does not un-categorize history.
    rows, _ = db.query_transactions(category="Shopping")
    assert len(rows) == 2
    assert client.delete("/api/rules",
                         params={"pattern": "acme widgets"}).status_code == 404


def test_rule_without_retroactive_apply(client):
    db.insert_transactions([_txn("BETA MART")])
    resp = client.post("/api/rules", json={
        "pattern": "beta mart", "category": "Groceries",
        "apply_retroactively": False})
    assert resp.json()["retroactive_updated"] == 0
    rows, _ = db.query_transactions()
    assert rows[0]["category"] == "Miscellaneous"
    # ...but future categorization uses it.
    assert categorizer.categorize("BETA MART")["category"] == "Groceries"


# --------------------------------------------------------------------------- #
# Learn-from-correction (bulk + single) and opt-out
# --------------------------------------------------------------------------- #
def test_bulk_learns_merchant_rule_retroactively(client):
    db.insert_transactions([
        _txn("RSP*EXAMPLE EATS BENGALURU IN"),
        _txn("EXAMPLE EATS MUMBAI", date="2026-05-02", amount=700.0),
        _txn("UNRELATED PLACE", date="2026-05-03", amount=900.0),
    ])
    first = _ids()[0]
    resp = client.post("/api/bulk-categorize",
                       json=[{"id": first, "category": "Food & Dining"}])
    body = resp.json()
    assert body["updated"] == 1
    assert body["learned"] == [{
        "pattern": "example eats", "category": "Food & Dining",
        "retroactive_updated": 2}]
    assert body["retroactive_updated"] == 2
    rows, _ = db.query_transactions(category="Food & Dining")
    assert len(rows) == 2  # sibling re-tagged without being in the request
    assert dict(db.get_overrides()) == {"example eats": "Food & Dining"}


def test_bulk_learn_opt_out(client):
    db.insert_transactions([
        _txn("GAMMA GOODS"), _txn("GAMMA GOODS", date="2026-05-02", amount=600.0),
    ])
    first = _ids()[0]
    resp = client.post("/api/bulk-categorize", json=[
        {"id": first, "category": "Shopping", "learn": False}])
    body = resp.json()
    assert body == {"updated": 1, "learned": [], "retroactive_updated": 0}
    assert db.get_overrides() == []
    rows, _ = db.query_transactions(category="Shopping")
    assert len(rows) == 1
    # The sibling is still in the review queue.
    assert len(db.get_review_queue()) == 1


def test_bulk_dedupes_learned_patterns(client):
    db.insert_transactions([
        _txn("DELTA DINER"), _txn("DELTA DINER", date="2026-05-02", amount=600.0),
        _txn("EPSILON BOOKS", date="2026-05-03", amount=300.0),
    ])
    ids = _ids()
    resp = client.post("/api/bulk-categorize", json=[
        {"id": ids[0], "category": "Food & Dining"},
        {"id": ids[1], "category": "Food & Dining"},
        {"id": ids[2], "category": "Education"},
    ])
    body = resp.json()
    assert body["updated"] == 3
    assert {entry["pattern"] for entry in body["learned"]} == {
        "delta diner", "epsilon books"}


def test_recategorize_learn_and_opt_out(client):
    db.insert_transactions([
        _txn("ZETA ZOO"), _txn("ZETA ZOO", date="2026-05-02", amount=600.0),
        _txn("ETA EVENTS", date="2026-05-03", amount=300.0),
        _txn("ETA EVENTS", date="2026-05-04", amount=350.0),
    ])
    ids = _ids()
    learned = client.post("/api/recategorize", json={
        "id": ids[0], "category": "Entertainment"}).json()
    assert learned["learned"] is True
    assert learned["pattern"] == "zeta zoo"
    assert learned["retroactive_updated"] == 2

    opted_out = client.post("/api/recategorize", json={
        "id": ids[2], "category": "Entertainment", "learn": False}).json()
    assert opted_out == {"ok": True, "updated": 1, "retroactive_updated": 0,
                         "pattern": None, "learned": False}
    rows, _ = db.query_transactions(category="Entertainment")
    assert len(rows) == 3  # 2 zeta + 1 eta; second eta untouched


def test_health_insurance_descriptors():
    for desc in ["HDFC GENERAL", "HDFC ERGO", "HDFC ERGO GENERAL INSURANCE",
                 "RSP*HDFC ERGO BENGALURU IN", "STAR HEALTH INSURANCE"]:
        assert categorizer.categorize(desc)["category"] == \
            "Health Insurance", desc
    # Life/general insurance stays in Insurance.
    assert categorizer.categorize("HDFC LIFE")["category"] == "Insurance"


def test_billdesk_categorization_by_biller():
    # Underlying biller wins; bare BillDesk debit is a bill payment.
    assert categorizer.categorize("BILLDESK BESCOM")["category"] == \
        "Bills & Utilities"
    assert categorizer.categorize("BILLDESK HDFC ERGO")["category"] == \
        "Health Insurance"
    assert categorizer.categorize("BILLDESK")["category"] == \
        "Bills & Utilities"
    assert categorizer.categorize("BILL DESK 123456")["category"] == \
        "Bills & Utilities"


def test_billdesk_payment_refund_typing():
    from backend.txn_types import classify_transaction
    assert classify_transaction("BILLDESK PAYMENT 123456",
                                is_credit=True) == "payment"
    assert classify_transaction("BILL DESK PYMT 123456",
                                is_credit=True) == "payment"
    assert classify_transaction("BILLDESK REFUND 123456",
                                is_credit=True) == "refund"
    assert classify_transaction("BILLDESK BESCOM") == "debit"


def test_review_queue_debits_only(fresh_db):
    # Payment/refund rows never prompt for a category, even when
    # uncategorized; only debits queue.
    rows = []
    for desc, txn_type, is_credit in [
            ("BILLDESK PAYMENT 123456", "payment", 1),
            ("BILLDESK REFUND 123456", "refund", 1),
            ("EXAMPLE STORE", "debit", 0)]:
        row = _txn(desc)
        row.update({"txn_type": txn_type, "is_credit": is_credit,
                    "confidence": 0.0})
        rows.append(row)
    db.insert_transactions(rows)
    queue = db.get_review_queue()
    assert [r["description"] for r in queue] == ["EXAMPLE STORE"]
    low = db.low_confidence_transactions()
    assert [r["description"] for r in low] == ["EXAMPLE STORE"]
