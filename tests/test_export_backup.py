"""Export (JSON / statements CSV) and database backup.

All fixtures are synthetic/generic — no real statement data.
"""
import asyncio
import csv
import io
import json
import os
import sqlite3
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backup_db
from backend import db, main


@pytest.fixture()
def seeded_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    db.insert_transactions([
        {"date": "2026-05-01", "description": "EXAMPLE STORE",
         "raw_description": "EXAMPLE STORE", "amount": 500.0,
         "card": "Example Card", "category": "Shopping",
         "source_file": "statement-a.pdf"},
        {"date": "2026-05-02", "description": "EXAMPLE CAFE",
         "raw_description": "EXAMPLE CAFE", "amount": 250.0,
         "card": "Example Card", "category": "Food & Dining",
         "source_file": "statement-a.pdf"},
    ])
    db.upsert_statement({
        "card": "Example Card", "source_file": "statement-a.pdf",
        "statement_month": "2026-05", "total_due": 750.0,
        "minimum_due": 75.0, "due_date": "2026-05-20",
        "parsed_total": 750.0, "txn_count": 2, "status": "ok",
    })
    return tmp_path


def _body(response):
    """Collect a StreamingResponse/Response body as text."""
    if hasattr(response, "body_iterator"):
        async def collect():
            chunks = [chunk async for chunk in response.body_iterator]
            return "".join(
                c.decode() if isinstance(c, bytes) else c for c in chunks
            )
        return asyncio.run(collect())
    return response.body.decode()


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #
def test_export_json_is_full_fidelity(seeded_db):
    # Exclude one row: JSON must still contain it, flagged.
    txn_id = db.all_transactions()[0]["id"]
    db.toggle_excluded(txn_id, True)

    response = main.export_json()
    assert response.media_type == "application/json"
    assert "spendlens_export.json" in response.headers["content-disposition"]

    payload = json.loads(_body(response))
    assert payload["app"] == "SpendLens"
    assert payload["export_version"] == 1
    assert payload["counts"] == {
        "transactions": 2, "statements": 1, "reward_summaries": 0,
    }
    descriptions = {t["description"] for t in payload["transactions"]}
    assert descriptions == {"EXAMPLE STORE", "EXAMPLE CAFE"}
    excluded = [t for t in payload["transactions"] if t["excluded"]]
    assert len(excluded) == 1
    assert payload["statements"][0]["source_file"] == "statement-a.pdf"
    assert payload["statements"][0]["total_due"] == 750.0


def test_export_statements_csv(seeded_db):
    response = main.export_statements_csv()
    assert "spendlens_statements.csv" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(_body(response))))
    assert len(rows) == 1
    assert rows[0]["card"] == "Example Card"
    assert rows[0]["total_due"] == "750.0"
    assert rows[0]["due_date"] == "2026-05-20"
    assert rows[0]["status"] == "ok"


def test_export_csv_unchanged_and_omits_excluded(seeded_db):
    txn_id = db.all_transactions()[0]["id"]
    db.toggle_excluded(txn_id, True)
    rows = list(csv.DictReader(io.StringIO(_body(main.export_csv()))))
    assert len(rows) == 1
    assert list(rows[0].keys()) == main._TRANSACTION_EXPORT_FIELDS


def test_exports_on_empty_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    payload = json.loads(_body(main.export_json()))
    assert payload["counts"]["transactions"] == 0
    assert payload["transactions"] == []
    rows = list(csv.DictReader(io.StringIO(_body(main.export_statements_csv()))))
    assert rows == []


# --------------------------------------------------------------------------- #
# Backup
# --------------------------------------------------------------------------- #
def test_backup_creates_verified_timestamped_copy(seeded_db):
    out_dir = seeded_db / "backups"
    backup = backup_db.backup_database(
        seeded_db / "spendlens.db", out_dir,
        now=datetime(2026, 5, 21, 10, 30, 0),
    )
    assert backup.name == "spendlens-20260521-103000.db"
    conn = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        count = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        assert count == 2
    finally:
        conn.close()


def test_backup_same_second_does_not_overwrite(seeded_db):
    out_dir = seeded_db / "backups"
    now = datetime(2026, 5, 21, 10, 30, 0)
    first = backup_db.backup_database(seeded_db / "spendlens.db", out_dir, now=now)
    second = backup_db.backup_database(seeded_db / "spendlens.db", out_dir, now=now)
    assert first != second
    assert first.exists() and second.exists()


def test_backup_missing_db_raises_and_creates_nothing(tmp_path):
    missing = tmp_path / "nope.db"
    with pytest.raises(FileNotFoundError):
        backup_db.backup_database(missing, tmp_path / "backups")
    assert not missing.exists()


def test_backup_prune_keeps_newest(seeded_db):
    out_dir = seeded_db / "backups"
    out_dir.mkdir()
    for stamp in ("20260101-000000", "20260201-000000", "20260301-000000"):
        (out_dir / f"spendlens-{stamp}.db").write_bytes(b"old")
    (out_dir / "unrelated.txt").write_text("keep me")

    backup = backup_db.backup_database(
        seeded_db / "spendlens.db", out_dir, keep=2,
        now=datetime(2026, 5, 21, 10, 30, 0),
    )
    remaining = sorted(p.name for p in out_dir.iterdir())
    assert remaining == [
        "spendlens-20260301-000000.db", backup.name, "unrelated.txt",
    ]


def test_prune_rejects_keep_below_one(tmp_path):
    with pytest.raises(ValueError):
        backup_db.prune_backups(tmp_path, 0)


def test_backup_cli(seeded_db, capsys):
    out_dir = seeded_db / "backups"
    rc = backup_db.main([
        "--db", str(seeded_db / "spendlens.db"),
        "--out-dir", str(out_dir), "--keep", "3",
    ])
    assert rc == 0
    assert "Backup written:" in capsys.readouterr().out
    assert len(backup_db.list_backups(out_dir)) == 1

    rc = backup_db.main(["--db", str(seeded_db / "missing.db"),
                         "--out-dir", str(out_dir)])
    assert rc == 1
