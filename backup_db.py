#!/usr/bin/env python3
"""Back up the SpendLens SQLite database.

Uses SQLite's online backup API, so the copy is consistent even while the
backend is running (unlike copying the file mid-write). Backups are
timestamped and verified with ``PRAGMA integrity_check``.

Examples:
    python backup_db.py                    # -> data/backups/spendlens-<ts>.db
    python backup_db.py --keep 7           # ...and prune to the newest 7
    python backup_db.py --out-dir ~/backups --db data/spendlens.db

Restore by stopping the backend and copying a backup over the live DB:
    cp data/backups/spendlens-<ts>.db data/spendlens.db

The database path defaults to $DB_PATH (from .env if present), else
data/spendlens.db next to this script — the same default the backend uses.
Backups contain your full transaction history: treat them like statements
and keep them somewhere private (data/backups/ is git-ignored).
"""

import argparse
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
BACKUP_PREFIX = "spendlens-"
BACKUP_SUFFIX = ".db"


def default_db_path():
    """$DB_PATH (loading .env like the backend does) or data/spendlens.db."""
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
    except Exception:
        pass
    env_path = os.environ.get("DB_PATH")
    if env_path:
        path = Path(env_path)
        return path if path.is_absolute() else REPO_ROOT / path
    return REPO_ROOT / "data" / "spendlens.db"


def _unique_backup_path(out_dir, now):
    stamp = now.strftime("%Y%m%d-%H%M%S")
    candidate = out_dir / f"{BACKUP_PREFIX}{stamp}{BACKUP_SUFFIX}"
    counter = 1
    while candidate.exists():
        candidate = out_dir / f"{BACKUP_PREFIX}{stamp}-{counter}{BACKUP_SUFFIX}"
        counter += 1
    return candidate


def list_backups(out_dir):
    """Existing backups in out_dir, oldest first (name sorts by timestamp)."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        return []
    return sorted(
        p for p in out_dir.glob(f"{BACKUP_PREFIX}*{BACKUP_SUFFIX}") if p.is_file()
    )


def prune_backups(out_dir, keep, protect=None):
    """Delete all but the newest ``keep`` backups. Returns deleted paths.

    ``protect`` (the just-written backup) is always kept and counts toward
    ``keep``, even if clock skew made its timestamp sort older.
    """
    if keep is None:
        return []
    if keep < 1:
        raise ValueError("--keep must be at least 1")
    backups = list_backups(out_dir)
    others = [p for p in backups if protect is None or p != Path(protect)]
    slots = keep - 1 if protect is not None else keep
    excess = others[:-slots] if slots > 0 and len(others) > slots else (
        others if slots == 0 else []
    )
    for path in excess:
        path.unlink()
    return excess


def backup_database(db_path, out_dir, keep=None, now=None):
    """Create a verified, timestamped backup. Returns the backup Path.

    Raises FileNotFoundError if the database does not exist (never creates
    an empty DB by accident) and RuntimeError if verification fails, in
    which case the bad copy is removed.
    """
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(
            f"database not found: {db_path} "
            "(parse some statements first, or pass --db)"
        )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest_path = _unique_backup_path(out_dir, now or datetime.now())

    # Read-only source so a typo'd path can't create/modify a database.
    source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        dest = sqlite3.connect(dest_path)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()

    check = sqlite3.connect(f"file:{dest_path}?mode=ro", uri=True)
    try:
        result = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if result != "ok":
        dest_path.unlink(missing_ok=True)
        raise RuntimeError(f"backup failed integrity check: {result}")

    prune_backups(out_dir, keep, protect=dest_path)
    return dest_path


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Back up the SpendLens SQLite database (verified copy)."
    )
    parser.add_argument("--db", default=None,
                        help="database to back up (default: $DB_PATH or "
                             "data/spendlens.db)")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "data" / "backups"),
                        help="where to write backups (default: data/backups)")
    parser.add_argument("--keep", "--prune", type=int, default=None,
                        metavar="N",
                        help="after backing up, delete all but the newest "
                             "N backups in --out-dir")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else default_db_path()
    try:
        backup = backup_database(db_path, args.out_dir, keep=args.keep)
    except (FileNotFoundError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Backup written: {backup} ({backup.stat().st_size:,} bytes)")
    if args.keep:
        print(f"Kept newest {args.keep} backup(s) in {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
