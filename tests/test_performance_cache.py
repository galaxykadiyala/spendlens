"""Performance work: data-version cache, indexes, batched enrichment,
statement fast path and list pagination. All fixtures are synthetic."""
import os
import sqlite3
import sys
import time
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db, emi, main, netting

TODAY = date(2026, 6, 15)


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.clear_cache()
    db.init_db()
    yield tmp_path
    db.clear_cache()


def _txn(description="EXAMPLE STORE", amount=1000.0, when="2026-06-01",
         card="Example Card", category="Shopping", txn_type="debit",
         source_file="statement-a.pdf"):
    return {
        "date": when, "description": description,
        "raw_description": description, "amount": amount, "card": card,
        "category": category, "source_file": source_file,
        "txn_type": txn_type,
        "is_credit": txn_type in ("refund", "cashback", "reversal", "payment"),
        "confidence": 0.9,
    }


def _statement(source_file="statement-a.pdf", total_due=10000.0):
    return {
        "card": "Example Card", "source_file": source_file,
        "statement_month": "2026-05", "period_start": "2026-04-05",
        "period_end": "2026-05-04", "due_date": "2026-05-24",
        "total_due": total_due, "minimum_due": 500.0,
        "parsed_total": total_due, "txn_count": 3, "status": "ok",
    }


# --------------------------------------------------------------------------- #
# Cache invalidation: every write path must move the version
# --------------------------------------------------------------------------- #
def test_cache_invalidates_on_insert_recategorize_exclude(fresh_db):
    db.insert_transactions([_txn()])
    rows = db.all_transactions()
    assert [r["category"] for r in rows] == ["Shopping"]
    version = db.data_version()
    # A pure read does not move the version (cache stays warm).
    db.all_transactions()
    assert db.data_version() == version

    # Recategorize (review-queue confirm path).
    db.confirm_category(rows[0]["id"], "Groceries")
    assert db.data_version() != version
    assert db.all_transactions()[0]["category"] == "Groceries"

    # Exclude / include.
    db.toggle_excluded(rows[0]["id"], True)
    assert db.all_transactions() == []
    db.toggle_excluded(rows[0]["id"], False)
    assert len(db.all_transactions()) == 1

    # Parse-style insert of a new row.
    db.insert_transactions([_txn(description="OTHER STORE", amount=250.0)])
    assert len(db.all_transactions()) == 2


def test_cache_invalidates_on_external_process_write(fresh_db):
    """parse.py runs as a separate process; triggers must catch its writes."""
    db.insert_transactions([_txn()])
    assert db.all_transactions()[0]["category"] == "Shopping"
    raw = sqlite3.connect(str(fresh_db / "spendlens.db"))
    raw.execute("UPDATE transactions SET category = 'Travel'")
    raw.commit()
    raw.close()
    assert db.all_transactions()[0]["category"] == "Travel"


def test_cache_invalidates_on_review_and_settings_writes(fresh_db):
    db.insert_transactions([_txn()])
    db.all_transactions()
    version = db.data_version()
    db.save_emi_review("plan-1", "dismissed")
    assert db.data_version() != version
    version = db.data_version()
    db.set_setting("monthly_income", "123456")
    assert db.data_version() != version
    assert db.get_monthly_income() == 123456.0


def test_effective_categories_cache_invalidates_on_rule_write(fresh_db):
    db.insert_transactions([_txn(description="ZZQQ UNKNOWN",
                                 category="Miscellaneous")])
    rows = db.all_transactions()
    by_id, _ = netting.effective_categories(rows)
    assert by_id[rows[0]["id"]] == "Miscellaneous"
    db.save_override("zzqq", "Groceries")
    by_id, _ = netting.effective_categories(db.all_transactions())
    assert by_id[rows[0]["id"]] == "Groceries"


def test_cached_payloads_are_copies(fresh_db):
    db.insert_transactions([_txn()])
    rows = db.all_transactions()
    rows[0]["category"] = "MUTATED"
    cards = db.list_cards(today=TODAY)
    cards[0]["total_spend"] = -1
    assert db.all_transactions()[0]["category"] == "Shopping"
    assert db.list_cards(today=TODAY)[0]["total_spend"] == 1000.0


def test_card_and_statement_writes_invalidate(fresh_db):
    db.insert_transactions([_txn()])
    db.upsert_statement(_statement())
    assert db.get_statements_with_payment_status(
        today=TODAY)[0]["payment_status"] in ("unpaid", "unknown")
    # A payment arriving via a later parse flips the status.
    db.insert_transactions([_txn(
        description="PAYMENT RECEIVED - THANK YOU", amount=10000.0,
        when="2026-05-10", category="Payments", txn_type="payment")])
    row = db.get_statements_with_payment_status(today=TODAY)[0]
    assert row["payment_status"] == "paid"

    card = db.list_cards(today=TODAY)[0]
    db.update_card(card["id"], {
        "reward_rates": [{"category": "", "rate_per_100": 3}]})
    assert db.list_cards(today=TODAY)[0]["base_rate_per_100"] == 3


# --------------------------------------------------------------------------- #
# Batched enrichment + statement fast path keep the old answers
# --------------------------------------------------------------------------- #
def test_list_cards_batched_values(fresh_db):
    db.insert_transactions([
        _txn(amount=1000.0, when="2026-06-01"),
        _txn(description="GROCER", amount=500.0, when="2026-06-02",
             category="Groceries"),
        _txn(description="EXAMPLE STORE REFUND", amount=200.0,
             when="2026-06-03", category="Refunds", txn_type="refund"),
        _txn(description="OTHER CARD STORE", amount=700.0,
             card="Second Card"),
    ])
    db.insert_reward_summary("Example Card", "2026-05", {
        "opening_balance": 0, "earned": 120, "redeemed": 0,
        "closing_balance": 120})
    db.insert_reward_summary("Example Card", "2026-06", {
        "opening_balance": 120, "earned": 30, "redeemed": 0,
        "closing_balance": 150})
    cards = {c["name"]: c for c in db.list_cards(today=TODAY)}
    example = cards["Example Card"]
    assert example["total_spend"] == 1300.0
    assert example["transaction_count"] == 3
    assert example["points_balance"] == 150
    assert example["points_balance_source"] == "statement"
    assert example["points_earned_total"] == 150
    # Trailing spend excludes the credit refund row.
    assert example["trailing_spend"] == 1500.0
    assert cards["Second Card"]["total_spend"] == 700.0
    assert cards["Second Card"]["points_balance"] is None


def test_statement_fast_path_matches_full_enrichment(fresh_db):
    db.upsert_statement(_statement())
    db.upsert_statement(_statement(source_file="statement-b.pdf",
                                   total_due=4000.0))
    db.insert_transactions([
        _txn(amount=9000.0, when="2026-04-20"),
        # Typed payment.
        _txn(description="PAYMENT RECEIVED - THANK YOU", amount=6000.0,
             when="2026-05-10", category="Payments", txn_type="payment"),
        # Payment-channel credit stored as a generic refund.
        _txn(description="BBPS PAYMENT 123456789", amount=4000.0,
             when="2026-05-12", category="Refunds", txn_type="refund"),
        # Ordinary refund that must not count as a bill payment.
        _txn(description="EXAMPLE STORE REFUND", amount=300.0,
             when="2026-05-13", category="Refunds", txn_type="refund"),
        _txn(description="LATER STORE", amount=100.0, when="2026-06-01"),
    ])
    fast = db.get_statements_with_payment_status(today=TODAY)
    full = db.enrich_statements_with_payment_status(
        db.get_statements(), db.all_transactions(), today=TODAY)
    keys = ("source_file", "payment_status", "amount_paid",
            "amount_remaining", "payment_count", "last_payment_date")
    assert [{k: s[k] for k in keys} for s in fast] == \
        [{k: s[k] for k in keys} for s in full]


def test_indexes_exist(fresh_db):
    conn = db.connect()
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'")}
    finally:
        conn.close()
    assert {
        "idx_txn_card_date", "idx_txn_category_date", "idx_txn_source_file",
        "idx_stmt_card_due", "idx_stmt_due_date", "idx_txn_excluded_date",
        "idx_txn_excluded_type_date", "idx_txn_card_excluded_date",
        "idx_txn_type",
    } <= names


# --------------------------------------------------------------------------- #
# Pagination on previously unbounded list endpoints (defaults unchanged)
# --------------------------------------------------------------------------- #
def test_pagination(fresh_db):
    for i in range(5):
        # Distinct periods, else statement dedupe collapses them.
        db.upsert_statement({
            **_statement(source_file=f"statement-{i}.pdf"),
            "statement_month": f"2026-0{i + 1}",
            "period_start": f"2026-0{i + 1}-01",
            "period_end": f"2026-0{i + 1}-28",
            "due_date": f"2026-0{i + 1}-15",
        })
    assert len(db.get_statements_with_payment_status(today=TODAY)) == 5
    page = db.get_statements_with_payment_status(
        today=TODAY, limit=2, offset=2)
    assert len(page) == 2

    db.insert_transactions([
        _txn(description=f"MYSTERY {i}", amount=100.0 + i,
             category="Miscellaneous", source_file=f"s-{i}.pdf")
        for i in range(4)
    ])
    # Miscellaneous + low confidence queues for review.
    for row in db.all_transactions():
        db.set_suggestion(row["id"], "", 0.0)
    assert db.review_queue_count() == 4
    assert len(db.get_review_queue(limit=2, offset=0)) == 2
    payload = main.get_review_queue(limit=2, offset=2)
    assert payload["total"] == 4
    assert len(payload["transactions"]) == 2
    assert len(main.get_review_queue(limit=None, offset=0)["transactions"]) == 4

    for i in range(3):
        db.insert_reward_summary("Example Card", f"2026-0{i + 1}", {
            "earned": 10, "closing_balance": 10})
    assert len(db.get_reward_summary()) == 3
    assert len(db.get_reward_summary(limit=1, offset=1)) == 1


# --------------------------------------------------------------------------- #
# Timing sanity (generous bounds; the point is no per-card / per-plan
# full-table rescans, not a benchmark)
# --------------------------------------------------------------------------- #
def test_warm_endpoints_are_fast(fresh_db):
    rows = []
    for i in range(2000):
        card = f"Card {i % 8}"
        month = i % 12 + 1
        if i % 20 == 19:
            rows.append(_txn(
                description=f"EMI EXAMPLE STORE {i % 12 + 1}/12",
                amount=2500.0, when=f"2025-{month:02d}-05", card=card,
                source_file=f"bulk-{i}.pdf"))
        elif i % 20 == 18:
            rows.append(_txn(
                description="PAYMENT RECEIVED - THANK YOU", amount=9000.0,
                when=f"2025-{month:02d}-10", card=card,
                category="Payments", txn_type="payment",
                source_file=f"bulk-{i}.pdf"))
        else:
            rows.append(_txn(
                description=f"MERCHANT {i % 150} STORE",
                amount=100.0 + (i % 500), when=f"2025-{month:02d}-15",
                card=card, source_file=f"bulk-{i}.pdf"))
    db.insert_transactions(rows)
    for c in range(8):
        db.upsert_statement({
            **_statement(source_file=f"bulk-stmt-{c}.pdf"),
            "card": f"Card {c}"})

    calls = [
        lambda: db.all_transactions(),
        lambda: db.list_cards(today=TODAY),
        lambda: db.get_statements_with_payment_status(today=TODAY),
        lambda: db.reward_matrix(today=TODAY),
        lambda: db.missed_earnings(today=TODAY),
        lambda: db.reward_playbook(today=TODAY),
        lambda: emi.build_emi_plans(db.all_transactions(), today=TODAY),
        lambda: main.get_emi(),
        lambda: main.get_cards(),
    ]
    for call in calls:
        call()  # warm
    for call in calls:
        start = time.perf_counter()
        call()
        assert time.perf_counter() - start < 2.0
    # Cold EMI build must not rescan every transaction per plan either.
    db.clear_cache()
    start = time.perf_counter()
    main.get_emi()
    assert time.perf_counter() - start < 5.0
