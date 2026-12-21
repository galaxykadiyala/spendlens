"""SQLite helpers for SpendLens.

Single source of truth for the schema, connection handling, inserts, queries and
settings. Everything else in the backend talks to the database through this module.
"""

import copy
import hashlib
import os
import re
import sqlite3
import threading
from collections import Counter
from datetime import date, datetime, timedelta

try:
    from backend.txn_types import (
        aggregate as aggregate_types,
        annotate_credit_types,
        classify_transaction, is_credit_type, is_payment_like, normalize_type,
        spend_contribution,
    )
except ImportError:  # running from inside backend/
    from txn_types import (
        aggregate as aggregate_types,
        annotate_credit_types,
        classify_transaction, is_credit_type, is_payment_like, normalize_type,
        spend_contribution,
    )

try:
    from backend.rewards_config import (
        MATRIX_CATEGORIES, PRESETS, preset_for_card, preset_rate_per_100,
        preset_return_pct,
    )
except ImportError:  # running from inside backend/
    from rewards_config import (
        MATRIX_CATEGORIES, PRESETS, preset_for_card, preset_rate_per_100,
        preset_return_pct,
    )

# Resolve DB path from env, defaulting to ./data/spendlens.db relative to repo root.
_DEFAULT_DB = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "spendlens.db"
)
DB_PATH = os.environ.get("DB_PATH", _DEFAULT_DB)

DEFAULT_MONTHLY_INCOME = 100000

SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    description TEXT,
    raw_description TEXT,
    amount REAL,
    card TEXT,
    category TEXT,
    source_file TEXT,
    parsed_at TEXT,
    confidence REAL DEFAULT 0.0,
    suggested_category TEXT DEFAULT "",
    card_number TEXT DEFAULT "",
    is_credit INTEGER DEFAULT 0,
    excluded INTEGER DEFAULT 0,
    fingerprint TEXT DEFAULT '',
    txn_type TEXT DEFAULT 'debit',
    section TEXT DEFAULT '',
    emi_flag INTEGER
);
CREATE TABLE IF NOT EXISTS statements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card TEXT,
    source_file TEXT UNIQUE,
    statement_month TEXT,
    period_start TEXT,
    period_end TEXT,
    total_due REAL,
    minimum_due REAL,
    due_date TEXT,
    parsed_total REAL,
    txn_count INTEGER DEFAULT 0,
    difference REAL,
    coverage_pct REAL,
    status TEXT DEFAULT 'unknown',
    parsed_at TEXT,
    parsed_gross REAL,
    parsed_credits REAL,
    parsed_refunds REAL,
    parsed_cashback REAL,
    parsed_reversals REAL,
    parsed_fees REAL,
    parsed_interest REAL,
    parsed_payments REAL,
    parsed_net_spend REAL,
    parsed_net_cost REAL,
    empty_reason TEXT DEFAULT '' 
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL UNIQUE,
    monthly_limit REAL NOT NULL CHECK (monthly_limit > 0),
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS category_overrides (pattern TEXT PRIMARY KEY, category TEXT);
CREATE TABLE IF NOT EXISTS emi_reviews (plan_id TEXT PRIMARY KEY, decision TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS transaction_user_actions (
    fingerprint TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    paired_fingerprint TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS reward_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card TEXT NOT NULL,
    statement_month TEXT NOT NULL,
    opening_balance INTEGER DEFAULT 0,
    earned INTEGER DEFAULT 0,
    redeemed INTEGER DEFAULT 0,
    closing_balance INTEGER DEFAULT 0,
    earned_fuel INTEGER DEFAULT 0,
    earned_grocery INTEGER DEFAULT 0,
    earned_upi INTEGER DEFAULT 0,
    earned_other INTEGER DEFAULT 0,
    source_file TEXT,
    parsed_at TEXT,
    UNIQUE(card, statement_month)
);
CREATE TABLE IF NOT EXISTS transaction_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER REFERENCES transactions(id),
    points_earned INTEGER DEFAULT 0,
    card TEXT,
    date TEXT,
    description TEXT,
    amount REAL
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    credit_limit REAL,
    annual_fee REAL,
    fee_waiver_threshold REAL,
    fee_waiver_period_months INTEGER DEFAULT 12,
    points_balance INTEGER,
    points_expiry TEXT,
    point_value_inr REAL,
    cash_value_inr REAL,
    best_redemption TEXT,
    reward_preset TEXT,
    archived INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS card_reward_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER NOT NULL REFERENCES cards(id),
    category TEXT NOT NULL DEFAULT '',
    rate_per_100 REAL NOT NULL DEFAULT 0,
    UNIQUE(card_id, category)
);
CREATE INDEX IF NOT EXISTS idx_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_card ON transactions(card);
CREATE INDEX IF NOT EXISTS idx_category ON transactions(category);
CREATE INDEX IF NOT EXISTS idx_txn_card_date ON transactions(card, date);
CREATE INDEX IF NOT EXISTS idx_txn_category_date ON transactions(category, date);
CREATE INDEX IF NOT EXISTS idx_txn_source_file ON transactions(source_file);
CREATE INDEX IF NOT EXISTS idx_stmt_card_due ON statements(card, due_date);
CREATE INDEX IF NOT EXISTS idx_stmt_due_date ON statements(due_date);
"""


def get_db_path():
    """Return the active DB path (re-reads env so CLI overrides take effect)."""
    return os.environ.get("DB_PATH", DB_PATH)


def connect():
    """Open a connection with row access by column name. Caller closes it."""
    path = get_db_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


# --------------------------------------------------------------------------- #
# Data-version counter + payload cache
#
# Aggregates over the full transaction set (credit-type annotation, card
# enrichment, rewards, EMI plans, statement payment status) are cached in
# process and keyed by a cheap version query. The version is a counter in
# `settings` bumped by SQLite triggers on every table those payloads read,
# so ANY write invalidates — parse/insert, recategorize, exclude, review
# decisions, card/rate edits — including writes from another process
# (parse.py CLI), which an in-process counter would miss. The key also
# carries the DB path (tests / DB_PATH switches) plus transaction
# count/max-id, so swapping the DB file cannot serve a stale payload.
# --------------------------------------------------------------------------- #
_VERSION_TABLES = (
    "transactions", "statements", "cards", "card_reward_rates",
    "reward_points", "transaction_points", "transaction_user_actions",
    "emi_reviews", "category_overrides", "budgets",
)

_cache_lock = threading.RLock()
_cache = {}


def _install_version_triggers(conn):
    """Seed the data_version counter and (re)create its bump triggers."""
    if not _table_exists(conn, "settings"):
        return
    conn.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('data_version', '0')"
    )
    for table in _VERSION_TABLES:
        if not _table_exists(conn, table):
            continue
        for op in ("INSERT", "UPDATE", "DELETE"):
            conn.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_data_version_{table}_{op.lower()} "
                f"AFTER {op} ON {table} BEGIN "
                "INSERT INTO settings (key, value) VALUES ('data_version', '1') "
                "ON CONFLICT(key) DO UPDATE SET "
                "value = CAST(settings.value AS INTEGER) + 1; END"
            )
    # Settings writes (e.g. monthly income) also invalidate aggregates —
    # except the counter's own updates, which must not recurse.
    for op, ref in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS trg_data_version_settings_{op.lower()} "
            f"AFTER {op} ON settings WHEN {ref}.key != 'data_version' BEGIN "
            "INSERT INTO settings (key, value) VALUES ('data_version', '1') "
            "ON CONFLICT(key) DO UPDATE SET "
            "value = CAST(settings.value AS INTEGER) + 1; END"
        )


def data_version():
    """Cheap version key for cached payloads; changes on any relevant write.

    One indexed settings lookup plus transaction count/max-id. Self-heals
    on a DB that predates the triggers (installs them, then reads). If the
    schema is not there at all, returns a never-repeating key so callers
    always recompute (and surface the real error from their own query).
    """
    path = os.path.abspath(get_db_path())
    conn = connect()
    try:
        if not (_table_exists(conn, "settings")
                and _table_exists(conn, "transactions")):
            return (path, None, object())
        row = conn.execute(
            "SELECT value FROM settings WHERE key = 'data_version'"
        ).fetchone()
        if row is None:
            _install_version_triggers(conn)
            conn.commit()
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'data_version'"
            ).fetchone()
        agg = conn.execute(
            "SELECT COUNT(*) AS c, MAX(id) AS m FROM transactions"
        ).fetchone()
        return (path, row["value"] if row else None, agg["c"], agg["m"])
    except sqlite3.Error:
        return (path, None, object())
    finally:
        conn.close()


def cached_payload(key, builder, copy_fn=None):
    """Return ``builder()`` cached under ``key`` until the data version moves.

    The stored value is copied on the way out (deepcopy by default) so
    callers mutating a payload cannot pollute the cache. Builders may
    nest (RLock): e.g. missed-earnings reuses the cached card list and
    matrix. A builder that itself writes (card seeding) bumps the
    version, so its result is stored under the pre-build key and simply
    rebuilt once next call.
    """
    duplicate = copy_fn or copy.deepcopy
    with _cache_lock:
        version = data_version()
        entry = _cache.get(key)
        if entry is not None and entry[0] == version:
            return duplicate(entry[1])
        value = builder()
        if len(_cache) > 64:
            _cache.clear()
        _cache[key] = (version, value)
        return duplicate(value)


def clear_cache():
    """Drop every cached payload (tests / explicit invalidation)."""
    with _cache_lock:
        _cache.clear()


# Columns added after the initial release — migrated in safely for existing DBs.
# (col_name, column definition appended to ALTER TABLE).
_MIGRATIONS = [
    ("confidence", "confidence REAL DEFAULT 0.0"),
    ("suggested_category", 'suggested_category TEXT DEFAULT ""'),
    ("card_number", 'card_number TEXT DEFAULT ""'),
    ("is_credit", "is_credit INTEGER DEFAULT 0"),
    ("excluded", "excluded INTEGER DEFAULT 0"),
    ("fingerprint", "fingerprint TEXT DEFAULT ''"),
    ("txn_type", "txn_type TEXT DEFAULT 'debit'"),
    # Statement section the row was printed under ("transactions"/"emi"/
    # "other", "" when unknown) and the statement-native EMI flag
    # (1 = EMI section, 0 = known non-EMI section, NULL = unknown).
    ("section", "section TEXT DEFAULT ''"),
    ("emi_flag", "emi_flag INTEGER"),
]

# Columns added to `statements` after its introduction (same safe pattern).
_STATEMENT_MIGRATIONS = [
    ("difference", "difference REAL"),
    ("coverage_pct", "coverage_pct REAL"),
    ("parsed_gross", "parsed_gross REAL"),
    ("parsed_credits", "parsed_credits REAL"),
    ("parsed_refunds", "parsed_refunds REAL"),
    ("parsed_cashback", "parsed_cashback REAL"),
    ("parsed_reversals", "parsed_reversals REAL"),
    ("parsed_fees", "parsed_fees REAL"),
    ("parsed_interest", "parsed_interest REAL"),
    ("parsed_payments", "parsed_payments REAL"),
    ("parsed_net_spend", "parsed_net_spend REAL"),
    ("parsed_net_cost", "parsed_net_cost REAL"),
    ("empty_reason", "empty_reason TEXT DEFAULT ''"),
]

_CARD_MIGRATIONS = [
    ("point_value_inr", "point_value_inr REAL"),
    ("cash_value_inr", "cash_value_inr REAL"),
    ("best_redemption", "best_redemption TEXT"),
    ("reward_preset", "reward_preset TEXT"),
]


def _existing_columns(conn, table):
    cur = conn.execute(f"PRAGMA table_info({table})")
    return {row["name"] for row in cur.fetchall()}


def _migrate(conn):
    """Apply additive column migrations safely (SQLite lacks ALTER ... IF NOT EXISTS).

    We inspect the current columns and only ALTER for ones that are missing, so
    this is a no-op on already-migrated and brand-new databases alike.
    """
    cols = _existing_columns(conn, "transactions")
    for name, ddl in _MIGRATIONS:
        if name not in cols:
            conn.execute(f"ALTER TABLE transactions ADD COLUMN {ddl}")
    card_cols = _existing_columns(conn, "cards")
    for name, ddl in _CARD_MIGRATIONS:
        if card_cols and name not in card_cols:
            conn.execute(f"ALTER TABLE cards ADD COLUMN {ddl}")
    stmt_cols = _existing_columns(conn, "statements")
    for name, ddl in _STATEMENT_MIGRATIONS:
        if stmt_cols and name not in stmt_cols:
            conn.execute(f"ALTER TABLE statements ADD COLUMN {ddl}")


def _table_exists(conn, table):
    cur = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return cur.fetchone() is not None


# --------------------------------------------------------------------------- #
# Transaction fingerprints (dedupe)
# --------------------------------------------------------------------------- #
def _normalize_merchant(description):
    """Lazy import to avoid a db <-> categorizer import cycle."""
    try:
        from backend.categorizer import normalize_merchant
    except ImportError:  # running from inside backend/
        from categorizer import normalize_merchant
    return normalize_merchant(description)


def fingerprint_base(row):
    """Hash of the identity fields: date | amount (2dp) | normalized
    description | card | type class. Direction is part of identity: a
    purchase and its refund share every other field but must both
    survive. Refund / unmatched-credit / payment share one identity
    class, so reclassifying a generic credit (the refund-vs-payment
    guard) never duplicates it on re-parse."""
    amount = abs(float(row.get("amount", 0) or 0))
    identity = "|".join([
        str(row.get("date") or ""),
        f"{amount:.2f}",
        _normalize_merchant(row.get("description") or "").lower(),
        str(row.get("card") or "").strip().lower(),
        ("credit" if normalize_type(row) in
         ("refund", "unmatched_credit", "payment") else normalize_type(row)),
    ])
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def transaction_fingerprint(row, occurrence=0):
    """Stored fingerprint: sha256(base | occurrence).

    The occurrence index is the row's position among identical rows in the
    same insert batch (i.e. the same statement file). That preserves
    legitimate identical same-day purchases listed twice in one statement
    (occurrence 0 and 1) while still deduping overlapping statements,
    where the same purchase appears once per file (occurrence 0 in both).

    Known limitation: a genuinely new purchase that is identical in date,
    amount, merchant and card to one already stored, but arrives in a
    *different* batch without its twin, will be treated as a duplicate.
    Same date + amount + merchant + card across overlapping statements is
    far more often the same purchase than a second one, so dedupe wins.
    """
    base = fingerprint_base(row)
    return hashlib.sha256(f"{base}|{int(occurrence)}".encode("utf-8")).hexdigest()


def _backfill_fingerprints(conn):
    """Fill missing fingerprints on existing rows (occurrence 0).

    Rows already in the DB predate occurrence tracking; the parser has
    always collapsed exact duplicates within a file, so identical stored
    rows are double-imports, not legitimate twins. Assigning occurrence 0
    to all of them lets _dedupe_existing remove the extra copies. A later
    statement containing two legitimate twins still lands correctly:
    occurrence 0 collides with the stored row, occurrence 1 inserts.
    Returns the number of rows backfilled.
    """
    rows = conn.execute(
        "SELECT id, date, description, amount, card, txn_type, is_credit "
        "FROM transactions "
        "WHERE fingerprint IS NULL OR fingerprint = '' ORDER BY id"
    ).fetchall()
    for r in rows:
        conn.execute(
            "UPDATE transactions SET fingerprint = ? WHERE id = ?",
            (transaction_fingerprint(dict(r), 0), r["id"]),
        )
    return len(rows)


def _dedupe_existing(conn):
    """Delete exact-fingerprint duplicate rows, keeping the lowest id.

    Only rows sharing a non-empty fingerprint are touched. Returns the
    number of rows removed.
    """
    dupes = conn.execute(
        "SELECT fingerprint, MIN(id) AS keep_id, COUNT(*) AS c "
        "FROM transactions WHERE fingerprint IS NOT NULL AND fingerprint != '' "
        "GROUP BY fingerprint HAVING c > 1"
    ).fetchall()
    removed = 0
    for d in dupes:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM transactions WHERE fingerprint = ? AND id != ?",
            (d["fingerprint"], d["keep_id"]),
        ).fetchall()]
        if not ids:
            continue
        marks = ",".join("?" * len(ids))
        if _table_exists(conn, "transaction_points"):
            conn.execute(
                f"DELETE FROM transaction_points WHERE transaction_id IN ({marks})", ids
            )
        cur = conn.execute(f"DELETE FROM transactions WHERE id IN ({marks})", ids)
        removed += cur.rowcount
    return removed


def dedupe_existing():
    """Public wrapper: remove exact-fingerprint duplicates. Returns count."""
    conn = connect()
    try:
        removed = _dedupe_existing(conn)
        conn.commit()
        return removed
    finally:
        conn.close()


def _classify_existing_rows(conn):
    """Type every existing row from description + is_credit (pre-v2 DBs).

    Rows stored before txn_type existed default to 'debit', including fee
    and interest debits; classification recovers those, and any stored
    credit rows become refund/cashback/reversal/payment.
    """
    rows = conn.execute(
        "SELECT id, description, is_credit FROM transactions ORDER BY id"
    ).fetchall()
    for r in rows:
        txn_type = classify_transaction(r["description"] or "", bool(r["is_credit"]))
        conn.execute(
            "UPDATE transactions SET txn_type = ?, is_credit = ? WHERE id = ?",
            (txn_type, 1 if is_credit_type(txn_type) else 0, r["id"]),
        )
    return len(rows)


def _fill_missing_types(conn):
    """Fill blank/inconsistent txn_type values on an already-migrated DB."""
    rows = conn.execute(
        "SELECT id, description, amount, txn_type, is_credit FROM transactions "
        "WHERE txn_type IS NULL OR txn_type = '' "
        "OR (is_credit = 1 AND txn_type = 'debit') ORDER BY id"
    ).fetchall()
    for r in rows:
        txn_type = classify_transaction(r["description"] or "", bool(r["is_credit"]))
        conn.execute(
            "UPDATE transactions SET txn_type = ?, is_credit = ? WHERE id = ?",
            (txn_type, 1 if is_credit_type(txn_type) else 0, r["id"]),
        )
    return len(rows)


def _recompute_fingerprints(conn, preserve_group_counts):
    """Recompute all fingerprints under the typed identity.

    When the DB already had fingerprints, identical rows still present are
    legitimate twins (double-imports were already deduped), so each group
    keeps its count via occurrence indexes. When it had none, identical
    rows are double-imports: all get occurrence 0 and _dedupe_existing
    removes the extras.
    """
    rows = conn.execute(
        "SELECT id, date, description, amount, card, txn_type, is_credit "
        "FROM transactions ORDER BY id"
    ).fetchall()
    occurrences = Counter()
    for r in rows:
        row = dict(r)
        base = fingerprint_base(row)
        occurrence = occurrences[base] if preserve_group_counts else 0
        occurrences[base] += 1
        fingerprint = hashlib.sha256(
            f"{base}|{occurrence}".encode("utf-8")
        ).hexdigest()
        conn.execute(
            "UPDATE transactions SET fingerprint = ? WHERE id = ?",
            (fingerprint, r["id"]),
        )
    return len(rows)


def _reclassify_generic_refunds(conn):
    """Schema v3: stored generic "refund" rows get the guard treatment.

    Explicit refunds stay refunds; payment-channel credits become
    payments; other unexplained credits become unmatched credits
    (promoted back to refund at read time only when matched to an
    original debit).
    """
    rows = conn.execute(
        "SELECT id, description FROM transactions "
        "WHERE txn_type IN ('refund', 'unmatched_credit') ORDER BY id"
    ).fetchall()
    for r in rows:
        txn_type = classify_transaction(r["description"] or "", True)
        conn.execute(
            "UPDATE transactions SET txn_type = ?, is_credit = 1 WHERE id = ?",
            (txn_type, r["id"]),
        )
    return len(rows)


def init_db():
    """Create tables/indexes if missing, migrate older DBs, seed default settings.

    Also backfills transaction fingerprints and removes exact-fingerprint
    duplicates left by double imports before the unique index is (re)built.
    The index is dropped first so backfilling duplicate rows cannot violate
    it mid-migration; it is recreated once the data is clean.
    """
    conn = connect()
    try:
        # Capture pre-migration state: schema version 2 = typed transactions
        # with type-aware fingerprints.
        pre_version = conn.execute("PRAGMA user_version").fetchone()[0]
        had_fingerprints = False
        if _table_exists(conn, "transactions"):
            cols = _existing_columns(conn, "transactions")
            if "fingerprint" in cols:
                had_fingerprints = conn.execute(
                    "SELECT 1 FROM transactions "
                    "WHERE fingerprint IS NOT NULL AND fingerprint != '' LIMIT 1"
                ).fetchone() is not None
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.execute("DROP INDEX IF EXISTS idx_txn_fingerprint")
        if pre_version < 2:
            _classify_existing_rows(conn)
            _recompute_fingerprints(conn, preserve_group_counts=had_fingerprints)
            _dedupe_existing(conn)
        else:
            _fill_missing_types(conn)
            _backfill_fingerprints(conn)
            _dedupe_existing(conn)
        if pre_version < 3:
            _reclassify_generic_refunds(conn)
            _recompute_fingerprints(conn, preserve_group_counts=True)
            _dedupe_existing(conn)
            conn.execute("PRAGMA user_version = 3")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_txn_fingerprint "
            "ON transactions(fingerprint) WHERE fingerprint != ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_txn_type ON transactions(txn_type)"
        )
        # Composite indexes for the aggregate/list query shapes. Created
        # here (after _migrate) because excluded/txn_type are migrated
        # columns an old DB may not have when SCHEMA first runs.
        for ddl in (
            "CREATE INDEX IF NOT EXISTS idx_txn_excluded_date "
            "ON transactions(excluded, date)",
            "CREATE INDEX IF NOT EXISTS idx_txn_excluded_type_date "
            "ON transactions(excluded, txn_type, date)",
            "CREATE INDEX IF NOT EXISTS idx_txn_card_excluded_date "
            "ON transactions(card, excluded, date)",
        ):
            conn.execute(ddl)
        _install_version_triggers(conn)
        _seed_cards(conn)
        # Seed default monthly income only if not already set.
        cur = conn.execute("SELECT value FROM settings WHERE key = 'monthly_income'")
        if cur.fetchone() is None:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('monthly_income', ?)",
                (str(DEFAULT_MONTHLY_INCOME),),
            )
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def get_setting(key, default=None):
    conn = connect()
    try:
        cur = conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_setting(key, value):
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()
    finally:
        conn.close()


def get_monthly_income():
    """Return monthly income as a float (falls back to the default)."""
    raw = get_setting("monthly_income", str(DEFAULT_MONTHLY_INCOME))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_MONTHLY_INCOME)


# --------------------------------------------------------------------------- #
# Category overrides
# --------------------------------------------------------------------------- #
def get_overrides():
    """Return list of (pattern, category) override tuples."""
    conn = connect()
    try:
        cur = conn.execute("SELECT pattern, category FROM category_overrides")
        return [(r["pattern"], r["category"]) for r in cur.fetchall()]
    finally:
        conn.close()


def save_override(pattern, category):
    """Persist a pattern→category override (upsert)."""
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO category_overrides (pattern, category) VALUES (?, ?) "
            "ON CONFLICT(pattern) DO UPDATE SET category = excluded.category",
            (pattern.lower().strip(), category),
        )
        conn.commit()
    finally:
        conn.close()


def delete_override(pattern):
    """Delete a pattern→category override. Returns True if one existed.
    Already-categorized transactions keep their category; only future
    categorization stops matching the rule."""
    conn = connect()
    try:
        cur = conn.execute(
            "DELETE FROM category_overrides WHERE pattern = ?",
            (pattern.lower().strip(),),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def rename_override(old_pattern, new_pattern, category):
    """Move an override to a new pattern (and category). Returns True if the
    old pattern existed. A rule already at the new pattern is overwritten."""
    conn = connect()
    try:
        cur = conn.execute(
            "DELETE FROM category_overrides WHERE pattern = ?",
            (old_pattern.lower().strip(),),
        )
        existed = cur.rowcount > 0
        conn.execute(
            "INSERT INTO category_overrides (pattern, category) VALUES (?, ?) "
            "ON CONFLICT(pattern) DO UPDATE SET category = excluded.category",
            (new_pattern.lower().strip(), category),
        )
        conn.commit()
        return existed
    finally:
        conn.close()


def count_override_matches(pattern):
    """How many transactions a pattern would retroactively re-tag."""
    conn = connect()
    try:
        like = f"%{pattern.lower().strip()}%"
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM transactions "
            "WHERE lower(description) LIKE ? OR lower(raw_description) LIKE ?",
            (like, like),
        ).fetchone()
        return int(row["c"] or 0)
    finally:
        conn.close()


def apply_override_retroactively(pattern, category):
    """Re-tag existing transactions whose description matches the pattern."""
    conn = connect()
    try:
        like = f"%{pattern.lower().strip()}%"
        # Overrides are user-confirmed, so matched rows become high-confidence
        # and drop out of the review queue.
        cur = conn.execute(
            "UPDATE transactions SET category = ?, confidence = 1.0 "
            "WHERE lower(description) LIKE ? OR lower(raw_description) LIKE ?",
            (category, like, like),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Transactions
# --------------------------------------------------------------------------- #
def source_already_parsed(source_file):
    """True if this source file was already parsed.

    Checks transactions and the statements table, so a statement that
    yielded 0 transactions (but was recorded) is not re-parsed every run.
    """
    conn = connect()
    try:
        cur = conn.execute(
            "SELECT 1 FROM transactions WHERE source_file = ? LIMIT 1", (source_file,)
        )
        if cur.fetchone() is not None:
            return True
        if _table_exists(conn, "statements"):
            cur = conn.execute(
                "SELECT 1 FROM statements WHERE source_file = ? LIMIT 1",
                (source_file,),
            )
            return cur.fetchone() is not None
        return False
    finally:
        conn.close()


def insert_transactions_detailed(rows):
    """Bulk-insert transaction dicts, skipping fingerprint duplicates.

    Returns ``(inserted, duplicates_skipped)``. Each row dict needs: date,
    description, raw_description, amount, card, category, source_file.
    Identical rows within the batch get increasing occurrence indexes (see
    transaction_fingerprint), so legitimate twins in one statement are
    kept while re-imports / overlapping statements dedupe.
    """
    if not rows:
        return 0, 0
    conn = connect()
    try:
        parsed_at = datetime.now().isoformat(timespec="seconds")
        user_actions = {}
        if _table_exists(conn, "transaction_user_actions"):
            user_actions = {r["fingerprint"]: r["action"] for r in conn.execute(
                "SELECT fingerprint, action FROM transaction_user_actions")}
        occurrences = Counter()
        inserted = 0
        for r in rows:
            base = fingerprint_base(r)
            occurrence = occurrences[base]
            occurrences[base] += 1
            fingerprint = hashlib.sha256(
                f"{base}|{occurrence}".encode("utf-8")
            ).hexdigest()
            txn_type = normalize_type(r)
            user_action = user_actions.get(fingerprint)
            excluded = 1 if user_action == "excluded" else 0
            if user_action == "refund_pair":
                txn_type = "refund"
            cur = conn.execute(
                "INSERT OR IGNORE INTO transactions "
                "(date, description, raw_description, amount, card, category, "
                " source_file, parsed_at, confidence, suggested_category, "
                " card_number, is_credit, fingerprint, txn_type, section, "
                " emi_flag, excluded) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    r.get("date"),
                    r.get("description"),
                    r.get("raw_description", r.get("description")),
                    abs(float(r.get("amount", 0) or 0)),
                    r.get("card"),
                    r.get("category", "Miscellaneous"),
                    r.get("source_file"),
                    parsed_at,
                    float(r.get("confidence", 0.0) or 0.0),
                    r.get("suggested_category", "") or "",
                    r.get("card_number", "") or "",
                    1 if is_credit_type(txn_type) else 0,
                    fingerprint,
                    txn_type,
                    r.get("section", "") or "",
                    r.get("emi_flag"),
                    excluded,
                ),
            )
            inserted += cur.rowcount
        conn.commit()
        return inserted, len(rows) - inserted
    finally:
        conn.close()


def insert_transactions(rows):
    """Bulk-insert transaction dicts. Returns the number inserted.

    Duplicates (same fingerprint) are skipped silently; use
    insert_transactions_detailed to also get the duplicate count.
    """
    inserted, _ = insert_transactions_detailed(rows)
    return inserted


def clear_all():
    """Wipe transactions and statement records (used by --clear).

    Keeps settings, category overrides, budgets and reward summaries.
    """
    conn = connect()
    try:
        conn.execute("DELETE FROM transactions")
        if _table_exists(conn, "statements"):
            conn.execute("DELETE FROM statements")
        if _table_exists(conn, "transaction_points"):
            conn.execute("DELETE FROM transaction_points")
        conn.commit()
    finally:
        conn.close()


def update_transaction_category(txn_id, category):
    """Set the category for a single transaction. Returns rows affected."""
    conn = connect()
    try:
        cur = conn.execute(
            "UPDATE transactions SET category = ? WHERE id = ?", (category, txn_id)
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_transaction(txn_id):
    conn = connect()
    try:
        cur = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,))
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def confirm_category(txn_id, category):
    """Confirm a category for a transaction: sets category + confidence=1.0.

    Returns rows affected (0 if the id was not found).
    """
    conn = connect()
    try:
        cur = conn.execute(
            "UPDATE transactions SET category = ?, confidence = 1.0 WHERE id = ?",
            (category, txn_id),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def set_suggestion(txn_id, suggested_category, confidence):
    """Store an AI/heuristic suggestion (suggested_category + confidence).

    Does not change the committed `category`; the user confirms via the review
    queue. Returns rows affected.
    """
    conn = connect()
    try:
        cur = conn.execute(
            "UPDATE transactions SET suggested_category = ?, confidence = ? WHERE id = ?",
            (suggested_category or "", float(confidence or 0.0), txn_id),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


_REVIEW_QUEUE_WHERE = (
    "WHERE excluded = 0 "
    "AND COALESCE(txn_type, 'debit') = 'debit' "
    "AND ( "
    "    (category IN ('Miscellaneous', 'Refunds') AND confidence < 1.0) "
    "    OR (confidence < 0.7 AND category NOT IN ('Miscellaneous', 'Refunds')) "
    ") "
)


def get_review_queue(limit=None, offset=0):
    """Transactions needing review: Miscellaneous OR confidence < 0.7.

    Only debits queue — payments, refunds, cashback, reversals, fees
    and interest never need a category prompt (a refund nets against
    its purchase; a payment settles the bill). Ordered by amount DESC
    so the highest-impact items surface first. ``limit``/``offset``
    page the result; the default returns the whole queue.
    """
    conn = connect()
    try:
        sql = (
            "SELECT id, date, description, amount, card, category, "
            "suggested_category, confidence, txn_type, is_credit "
            f"FROM transactions {_REVIEW_QUEUE_WHERE}"
            "ORDER BY amount DESC, id DESC"
        )
        params = []
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([int(limit), int(offset)])
        cur = conn.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def review_queue_count():
    """Total rows in the review queue (for paginated responses)."""
    conn = connect()
    try:
        row = conn.execute(
            f"SELECT COUNT(*) AS c FROM transactions {_REVIEW_QUEUE_WHERE}"
        ).fetchone()
        return int(row["c"] or 0)
    finally:
        conn.close()


def low_confidence_transactions(threshold=0.0):
    """Return transactions at or below a confidence threshold (default exactly 0.0).

    Used by the AI pass to find rule-uncategorized rows.
    """
    conn = connect()
    try:
        cur = conn.execute(
            "SELECT id, description FROM transactions "
            "WHERE confidence <= ? AND excluded = 0 "
            "AND COALESCE(txn_type, 'debit') = 'debit'",
            (float(threshold),),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def query_transactions(card=None, category=None, month=None, q=None,
                       min_amount=None, max_amount=None, limit=None, offset=0,
                       order_by="date", order_dir="DESC", excluded=None,
                       include_excluded=False, txn_type=None):
    """Flexible transaction query. Returns (rows, total_count).

    `month` is matched as a YYYY-MM prefix on the ISO date string.
    `excluded`: explicit filter — None → use default; 0 → only active; 1 → only excluded.
    By default (excluded=None, include_excluded=False) excluded rows are HIDDEN;
    pass include_excluded=True to show everything.
    """
    where = []
    params = []
    eff_excluded = excluded
    if eff_excluded is None and not include_excluded:
        eff_excluded = 0  # default: hide excluded rows
    if eff_excluded is not None:
        where.append("excluded = ?")
        params.append(int(eff_excluded))
    if card:
        where.append("card = ?")
        params.append(card)
    if category:
        where.append("category = ?")
        params.append(category)
    if txn_type:
        where.append("COALESCE(txn_type, 'debit') = ?")
        params.append(txn_type)
    if month:
        where.append("substr(date, 1, 7) = ?")
        params.append(month)
    if q:
        where.append("(lower(description) LIKE ? OR lower(raw_description) LIKE ?)")
        like = f"%{q.lower()}%"
        params.extend([like, like])
    if min_amount is not None:
        where.append("amount >= ?")
        params.append(float(min_amount))
    if max_amount is not None:
        where.append("amount <= ?")
        params.append(float(max_amount))

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    # Whitelist order columns to avoid SQL injection.
    allowed_cols = {"date", "amount", "description", "card", "category", "id", "txn_type"}
    if order_by not in allowed_cols:
        order_by = "date"
    order_dir = "DESC" if str(order_dir).upper() != "ASC" else "ASC"

    conn = connect()
    try:
        count_cur = conn.execute(
            f"SELECT COUNT(*) AS c FROM transactions {where_sql}", params
        )
        total = count_cur.fetchone()["c"]

        sql = f"SELECT * FROM transactions {where_sql} ORDER BY {order_by} {order_dir}, id DESC"
        page_params = list(params)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            page_params.extend([int(limit), int(offset)])
        cur = conn.execute(sql, page_params)
        rows = [dict(r) for r in cur.fetchall()]
        return rows, total
    finally:
        conn.close()


def all_transactions(include_excluded=False):
    """Return transactions ordered by date (used for aggregates / CSV export).

    Excludes ``excluded = 1`` rows by default so all dashboard aggregates ignore
    them; pass ``include_excluded=True`` for a complete raw dump. The
    annotated set is cached per data version (see ``cached_payload``);
    rows are shallow-copied out so callers may annotate/mutate freely.
    """
    return cached_payload(
        ("all_transactions", bool(include_excluded)),
        lambda: _all_transactions_uncached(include_excluded),
        copy_fn=lambda rows: [dict(r) for r in rows],
    )


def _all_transactions_uncached(include_excluded=False):
    rows, _ = query_transactions(order_by="date", order_dir="ASC",
                                 include_excluded=include_excluded)
    conn = connect()
    try:
        if _table_exists(conn, "transaction_user_actions"):
            actions = {r["fingerprint"]: r["action"] for r in conn.execute(
                "SELECT fingerprint, action FROM transaction_user_actions")}
            for row in rows:
                row["user_action"] = actions.get(row.get("fingerprint"))
                row["user_refund_pair"] = row["user_action"] == "refund_pair"
    finally:
        conn.close()
    # Resolve refund/payment/unmatched over the full set so every
    # aggregate slice nets only explicit or debit-matched refunds.
    return annotate_credit_types(rows)


def toggle_excluded(txn_id, excluded):
    """Set excluded persistently (fingerprint-keyed, survives --clear)."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT fingerprint FROM transactions WHERE id = ?",
            (txn_id,)).fetchone()
        if row is None:
            return 0
        cur = conn.execute(
            "UPDATE transactions SET excluded = ? WHERE id = ?",
            (1 if excluded else 0, txn_id),
        )
        if row["fingerprint"]:
            if excluded:
                conn.execute(
                    "INSERT INTO transaction_user_actions "
                    "(fingerprint, action, updated_at) VALUES (?, 'excluded', ?) "
                    "ON CONFLICT(fingerprint) DO UPDATE SET action='excluded', "
                    "updated_at=excluded.updated_at",
                    (row["fingerprint"], datetime.now().isoformat(timespec="seconds")))
            else:
                conn.execute(
                    "DELETE FROM transaction_user_actions "
                    "WHERE fingerprint = ? AND action = 'excluded'",
                    (row["fingerprint"],))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def set_refund_pair(txn_id, enabled=True):
    """Mark/unmark a credit as a user-confirmed refund pair.

    Persisted by fingerprint so it survives a clear/re-parse. The best
    same-card/same-amount debit candidate is recorded as the pair when
    one exists; the credit nets either way. Returns dict or None.
    """
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
        if row is None:
            return None
        row = dict(row)
        if not enabled:
            if row.get("fingerprint"):
                conn.execute(
                    "DELETE FROM transaction_user_actions "
                    "WHERE fingerprint = ? AND action = 'refund_pair'",
                    (row["fingerprint"],))
            txn_type = classify_transaction(
                row.get("description") or "", bool(row.get("is_credit")))
            conn.execute(
                "UPDATE transactions SET txn_type = ? WHERE id = ?",
                (txn_type, txn_id))
            conn.commit()
            return {"id": txn_id, "refund_pair": False, "paired_id": None}
        paired = conn.execute(
            "SELECT id, fingerprint FROM transactions "
            "WHERE id != ? AND card IS ? AND ABS(amount - ?) < 0.01 "
            "AND COALESCE(is_credit, 0) = 0 "
            "ORDER BY ABS(julianday(date) - julianday(?)) LIMIT 1",
            (txn_id, row.get("card"), abs(row.get("amount") or 0),
             row.get("date"))).fetchone()
        if row.get("fingerprint"):
            conn.execute(
                "INSERT INTO transaction_user_actions "
                "(fingerprint, action, paired_fingerprint, updated_at) "
                "VALUES (?, 'refund_pair', ?, ?) "
                "ON CONFLICT(fingerprint) DO UPDATE SET action='refund_pair', "
                "paired_fingerprint=excluded.paired_fingerprint, "
                "updated_at=excluded.updated_at",
                (row["fingerprint"],
                 paired["fingerprint"] if paired else None,
                 datetime.now().isoformat(timespec="seconds")))
        conn.execute(
            "UPDATE transactions SET txn_type = 'refund', is_credit = 1, "
            "excluded = 0 WHERE id = ?", (txn_id,))
        conn.commit()
        return {"id": txn_id, "refund_pair": True,
                "paired_id": paired["id"] if paired else None}
    finally:
        conn.close()


def auto_match_refunds():
    """Count credit rows matched to an original purchase.

    A match is a generic credit and an earlier (or same-day) debit with
    the same normalized merchant, amount and card, within 180 days.
    Matching promotes the credit to a netting refund; unmatched credits
    stay excluded from net spend. Rows are NOT excluded. Returns the
    number of pairs.
    """
    rows = annotate_credit_types(all_transactions())
    return sum(1 for r in rows if r.get("refund_matched"))


def insert_reward_summary(card, month, data, source_file=None):
    """Upsert one card+month reward summary. `data` is the rewards dict."""
    conn = connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO reward_points "
            "(card, statement_month, opening_balance, earned, redeemed, closing_balance, "
            " earned_fuel, earned_grocery, earned_upi, earned_other, source_file, parsed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                card,
                month,
                int(data.get("opening_balance", 0) or 0),
                int(data.get("earned", 0) or 0),
                int(data.get("redeemed", 0) or 0),
                int(data.get("closing_balance", 0) or 0),
                int(data.get("earned_fuel", 0) or 0),
                int(data.get("earned_grocery", 0) or 0),
                int(data.get("earned_upi", 0) or 0),
                int(data.get("earned_other", 0) or 0),
                source_file,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        return 1
    finally:
        conn.close()


def insert_transaction_points(rows):
    """Bulk-insert per-transaction reward points. Each row: {points_earned, card,
    date, description, amount, transaction_id?}. Returns count inserted."""
    if not rows:
        return 0
    conn = connect()
    try:
        conn.executemany(
            "INSERT INTO transaction_points "
            "(transaction_id, points_earned, card, date, description, amount) "
            "VALUES (:transaction_id, :points_earned, :card, :date, :description, :amount)",
            [
                {
                    "transaction_id": r.get("transaction_id"),
                    "points_earned": int(r.get("points_earned", 0) or 0),
                    "card": r.get("card"),
                    "date": r.get("date"),
                    "description": r.get("description"),
                    "amount": float(r.get("amount", 0) or 0),
                }
                for r in rows
            ],
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def get_reward_summary(limit=None, offset=0):
    """All reward_points rows ordered by card, then statement_month.

    Cached per data version; ``limit``/``offset`` page the result.
    """
    rows = cached_payload("reward_summary", _reward_summary_uncached)
    if limit is not None:
        rows = rows[int(offset):int(offset) + int(limit)]
    return rows


def _reward_summary_uncached():
    conn = connect()
    try:
        cur = conn.execute(
            "SELECT * FROM reward_points ORDER BY card, statement_month"
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_points_by_card():
    """Per-card rollup: [{card, latest_balance, total_earned, months_tracked}].

    One ordered scan (no per-card query); latest_balance is the
    closing_balance of the most recent statement_month. Cached.
    """
    def build():
        conn = connect()
        try:
            by_card = {}
            for r in conn.execute(
                "SELECT card, statement_month, earned, closing_balance "
                "FROM reward_points ORDER BY card, statement_month"
            ):
                entry = by_card.setdefault(r["card"], {
                    "card": r["card"], "latest_balance": 0,
                    "total_earned": 0, "months_tracked": 0,
                })
                entry["total_earned"] += int(r["earned"] or 0)
                entry["months_tracked"] += 1
                entry["latest_balance"] = int(r["closing_balance"] or 0)
            return list(by_card.values())
        finally:
            conn.close()

    return cached_payload("points_by_card", build)


# --------------------------------------------------------------------------- #
# Statements (header summary + reconciliation, one row per source file)
# --------------------------------------------------------------------------- #
def upsert_statement(statement):
    """Insert/update one statement record keyed by source_file.

    Accepts the dict from parser.build_statement_record. Returns 1 when
    stored, 0 when there is no source_file to key on.
    """
    if not statement or not statement.get("source_file"):
        return 0
    conn = connect()
    try:
        conn.executescript(SCHEMA)  # ensure statements exists on older DBs
        _migrate(conn)
        conn.execute(
            "INSERT INTO statements "
            "(card, source_file, statement_month, period_start, period_end, "
            " total_due, minimum_due, due_date, parsed_total, txn_count, "
            " difference, coverage_pct, status, parsed_at, parsed_gross, "
            " parsed_credits, parsed_refunds, parsed_cashback, "
            " parsed_reversals, parsed_fees, parsed_interest, "
            " parsed_payments, parsed_net_spend, parsed_net_cost, empty_reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "        ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(source_file) DO UPDATE SET "
            " card = excluded.card, statement_month = excluded.statement_month, "
            " period_start = excluded.period_start, "
            " period_end = excluded.period_end, total_due = excluded.total_due, "
            " minimum_due = excluded.minimum_due, due_date = excluded.due_date, "
            " parsed_total = excluded.parsed_total, "
            " txn_count = excluded.txn_count, difference = excluded.difference, "
            " coverage_pct = excluded.coverage_pct, status = excluded.status, "
            " parsed_at = excluded.parsed_at, "
            " parsed_gross = excluded.parsed_gross, "
            " parsed_credits = excluded.parsed_credits, "
            " parsed_refunds = excluded.parsed_refunds, "
            " parsed_cashback = excluded.parsed_cashback, "
            " parsed_reversals = excluded.parsed_reversals, "
            " parsed_fees = excluded.parsed_fees, "
            " parsed_interest = excluded.parsed_interest, "
            " parsed_payments = excluded.parsed_payments, "
            " parsed_net_spend = excluded.parsed_net_spend, "
            " parsed_net_cost = excluded.parsed_net_cost, "
            " empty_reason = excluded.empty_reason",
            (
                statement.get("card"),
                statement.get("source_file"),
                statement.get("statement_month") or statement.get("month"),
                statement.get("period_start"),
                statement.get("period_end"),
                statement.get("total_due"),
                statement.get("minimum_due"),
                statement.get("due_date"),
                statement.get("parsed_total"),
                int(statement.get("txn_count", 0) or 0),
                statement.get("difference"),
                statement.get("coverage_pct"),
                statement.get("status") or "unknown",
                datetime.now().isoformat(timespec="seconds"),
                statement.get("parsed_gross"),
                statement.get("parsed_credits"),
                statement.get("parsed_refunds"),
                statement.get("parsed_cashback"),
                statement.get("parsed_reversals"),
                statement.get("parsed_fees"),
                statement.get("parsed_interest"),
                statement.get("parsed_payments"),
                statement.get("parsed_net_spend"),
                statement.get("parsed_net_cost"),
                statement.get("empty_reason") or "",
            ),
        )
        conn.commit()
        return 1
    finally:
        conn.close()


def dedupe_statements(statements):
    """Collapse duplicate statement rows for the same card + period.

    The same statement can land twice under different source files
    (re-download, body-only capture plus PDF). Key on card + period end
    (falling back to due date, then statement month) and merge fields,
    preferring non-null values from the most complete / newest row.
    """
    def completeness(stmt):
        return (
            sum(1 for f in ("total_due", "minimum_due", "due_date",
                            "period_start", "period_end")
                if stmt.get(f) is not None),
            stmt.get("txn_count") or 0,
            stmt.get("id") or 0,
        )

    groups = {}
    order = []
    for stmt in statements or []:
        key = (
            stmt.get("card"),
            stmt.get("period_end") or stmt.get("due_date")
            or stmt.get("statement_month") or stmt.get("source_file"),
        )
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(stmt)
    out = []
    for key in order:
        rows = sorted(groups[key], key=completeness, reverse=True)
        merged = dict(rows[0])
        for row in rows[1:]:
            for field, value in row.items():
                if merged.get(field) is None and value is not None:
                    merged[field] = value
        out.append(merged)
    return out



def get_statements(card=None, limit=None):
    """All statement records, most recent due date first (undated last)."""
    conn = connect()
    try:
        if not _table_exists(conn, "statements"):
            return []
        sql = "SELECT * FROM statements"
        params = []
        if card:
            sql += " WHERE card = ?"
            params.append(card)
        sql += (" ORDER BY (due_date IS NULL), due_date DESC, "
                "statement_month DESC, id DESC")
        rows = dedupe_statements(
            [dict(r) for r in conn.execute(sql, params).fetchall()])
        if limit is not None:
            rows = rows[: int(limit)]
        return rows
    finally:
        conn.close()

# --------------------------------------------------------------------------- #
# Statement payment status (paid / partial / unpaid / unknown heuristic)
# --------------------------------------------------------------------------- #
def _as_date(value):
    """Parse an ISO date/datetime string to a date, or None."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _is_payment_row(row):
    """True for bill-payment rows.

    Primary signal is the typed ``txn_type == 'payment'`` from the
    credits work. Fallback for rows stored before typing (or typed as
    a generic credit): a credit whose description reads like a payment
    ("PAYMENT RECEIVED", "BBPS", ...). Debits never count, so a
    purchase that merely mentions "payment" is not a bill payment.
    """
    if normalize_type(row) == "payment":
        return True
    return bool(row.get("is_credit")) and is_payment_like(row.get("description"))


def _effective_period_end(stmt):
    """Period end, estimated when the header extraction missed it.

    Falls back to the end of the statement month, then to ~15 days
    before the due date (typical grace period), so payment allocation
    still works for statements with incomplete headers.
    """
    period_end = _as_date(stmt.get("period_end"))
    if period_end:
        return period_end
    month = str(stmt.get("statement_month") or "")
    if len(month) == 7:
        try:
            year, mon = int(month[:4]), int(month[5:7])
            nxt = date(year + (mon == 12), mon % 12 + 1, 1)
            return nxt - timedelta(days=1)
        except ValueError:
            pass
    due = _as_date(stmt.get("due_date"))
    return due - timedelta(days=15) if due else None


def _card_key(card):
    """Normalised card identity for matching statements to payments.

    Statement headers and transaction rows do not always spell a card
    identically (case, spacing, punctuation), so payment allocation
    groups by alphanumerics only instead of the raw string.
    """
    return re.sub(r"[^a-z0-9]+", "", str(card or "").lower())


def enrich_statements_with_payment_status(statements, transactions, today=None,
                                          latest_txn_by_card=None):
    """Return copies of statement dicts with payment-status fields added.

    Heuristic (a payment is only visible once a later statement that
    lists it has been parsed, so absence of evidence is not evidence):

    - Payment rows (see ``_is_payment_row``) are allocated per card
      (matched on a normalised card name), oldest statement first.
      A payment made after the previous statement's period end counts
      toward the next statement even when it lands before that
      statement's own period end (an upfront payment), provided no
      earlier bill was still unpaid when it was made. The excess of a
      payment that settled an earlier bill is a credit balance the
      next statement's total due already nets, so that excess is not
      counted again against a statement whose period had not ended
      when the payment was made; it only rolls forward once both
      bills had been issued.
    - ``paid``    allocated payments cover ``total_due`` (within a
      small rounding tolerance), or nothing / a credit balance was due.
    - ``partial`` some payment allocated, but less than ``total_due``.
    - ``unpaid``  no payment allocated *and* the parsed data covers
      past the due date, so a payment would have been seen by now.
    - ``unknown`` no ``total_due``, no payment seen but the data does
      not yet cover past the due date, or the header figures look
      stale (identical dues repeated in consecutive months).

    Sanity guards: a minimum due above the total due (or negative) is
    an extraction error, so it is reported as unknown
    (``minimum_due`` None, ``minimum_due_unknown`` True). Identical
    total + minimum + due-day figures in consecutive months are
    flagged ``stale_suspected``. A missing due date gets
    ``due_date_estimated`` (period end + the card's typical grace,
    else 20 days) for display ordering only — it never makes a
    statement overdue. ``is_overdue`` requires a real due date in
    the past, a known unpaid/partial status, money still remaining,
    and no stale flag; a zero or credit balance is never overdue.

    Added fields: ``payment_status``, ``amount_paid``,
    ``amount_remaining`` (None when total_due is unknown),
    ``payment_count``, ``last_payment_date``, ``days_until``
    (negative when past due; None without a real due date),
    ``is_overdue``, ``minimum_due_unknown``, ``stale_suspected``,
    ``due_date_estimated`` and ``due_date_is_estimated``.
    """
    today = _as_date(today) or date.today()
    enriched = dedupe_statements([dict(s) for s in statements])

    payments_by_card = {}
    # Callers that pass only payment-candidate rows (the fast path) supply
    # the per-card latest-transaction dates separately; otherwise derive
    # them from the full transaction set as before.
    latest_by_card = {}
    for card, value in (latest_txn_by_card or {}).items():
        parsed = _as_date(value)
        if card and parsed is not None:
            latest_by_card[_card_key(card)] = parsed
    for t in transactions:
        card = _card_key(t.get("card"))
        txn_date = _as_date(t.get("date"))
        if not card or txn_date is None:
            continue
        if latest_txn_by_card is None and (
                card not in latest_by_card or txn_date > latest_by_card[card]):
            latest_by_card[card] = txn_date
        if _is_payment_row(t):
            # (date, amount, is_excess_of_earlier_bill)
            payments_by_card.setdefault(card, []).append(
                (txn_date, abs(float(t.get("amount") or 0)), False)
            )
    for card_payments in payments_by_card.values():
        card_payments.sort()

    latest_period_end_by_card = {}
    grace_days_by_card = {}
    for stmt in enriched:
        card = _card_key(stmt.get("card"))
        period_end = _effective_period_end(stmt)
        if card and period_end:
            if (card not in latest_period_end_by_card
                    or period_end > latest_period_end_by_card[card]):
                latest_period_end_by_card[card] = period_end
            due = _as_date(stmt.get("due_date"))
            real_end = _as_date(stmt.get("period_end"))
            if due and real_end and 0 <= (due - real_end).days <= 45:
                grace_days_by_card.setdefault(card, []).append(
                    (due - real_end).days)

    by_card = {}
    for stmt in enriched:
        by_card.setdefault(_card_key(stmt.get("card")), []).append(stmt)

    for card, card_statements in by_card.items():
        ordered = sorted(
            card_statements,
            key=lambda s: (
                _effective_period_end(s) or date.min,
                s.get("id") or 0,
            ),
        )
        # Stale-header detection: identical dues repeated month after
        # month usually mean an old header was re-read, not a real bill.
        previous = None
        for stmt in ordered:
            stmt["stale_suspected"] = False
            if previous is not None:
                total, prev_total = stmt.get("total_due"), previous.get("total_due")
                due, prev_due = _as_date(stmt.get("due_date")), _as_date(previous.get("due_date"))
                end, prev_end = _effective_period_end(stmt), _effective_period_end(previous)
                consecutive = bool(
                    end and prev_end
                    and (end.year * 12 + end.month)
                    - (prev_end.year * 12 + prev_end.month) == 1)
                if (consecutive and total is not None and float(total) > 0
                        and float(total) == float(prev_total or 0)
                        and stmt.get("minimum_due") is not None
                        and previous.get("minimum_due") is not None
                        and float(stmt["minimum_due"]) == float(previous["minimum_due"])
                        and due and prev_due and due.day == prev_due.day):
                    stmt["stale_suspected"] = True
            previous = stmt

        payments = list(payments_by_card.get(card, []))
        prev_period_end = None
        for idx, stmt in enumerate(ordered):
            period_end = _effective_period_end(stmt)
            period_start = _as_date(stmt.get("period_start"))
            total_due = stmt.get("total_due")
            window_end = None
            if idx + 1 < len(ordered):
                window_end = _effective_period_end(ordered[idx + 1])
            allocated = 0.0
            count = 0
            last_payment = None
            if period_end is not None:
                remaining_payments = []
                for pay_date, amount, is_excess in payments:
                    if prev_period_end is not None and pay_date <= prev_period_end:
                        # Belongs to an earlier bill (or predates the
                        # statements we have); never this one.
                        remaining_payments.append((pay_date, amount, is_excess))
                        continue
                    if prev_period_end is None:
                        earliest = period_start or (period_end - timedelta(days=45))
                        if pay_date < earliest:
                            remaining_payments.append((pay_date, amount, is_excess))
                            continue
                    if is_excess and pay_date <= period_end:
                        # Credit balance already netted in this total.
                        remaining_payments.append((pay_date, amount, is_excess))
                        continue
                    if total_due is None and window_end is not None and pay_date > window_end:
                        remaining_payments.append((pay_date, amount, is_excess))
                        continue
                    if total_due is not None:
                        needed = float(total_due) - allocated
                        if needed <= 0:
                            remaining_payments.append((pay_date, amount, is_excess))
                            continue
                        take = min(amount, needed)
                    else:
                        take = amount
                    allocated += take
                    count += 1
                    last_payment = pay_date
                    if amount > take:
                        remaining_payments.append(
                            (pay_date, amount - take, True))
                payments = remaining_payments
            if period_end is not None:
                prev_period_end = period_end
            stmt["_allocated"] = allocated
            stmt["_payment_count"] = count
            stmt["_last_payment_date"] = last_payment

    for stmt in enriched:
        card = _card_key(stmt.get("card"))
        total_due = stmt.get("total_due")
        allocated = stmt.pop("_allocated", 0.0)
        stmt["payment_count"] = stmt.pop("_payment_count", 0)
        last_payment = stmt.pop("_last_payment_date", None)
        stmt["last_payment_date"] = (
            last_payment.isoformat() if last_payment else None
        )
        stmt["amount_paid"] = round(allocated, 2)

        # Minimum-due sanity: it can never exceed the total due.
        minimum = stmt.get("minimum_due")
        stmt["minimum_due_unknown"] = False
        if minimum is not None and (
                float(minimum) < 0
                or (total_due is not None and float(total_due) >= 0
                    and float(minimum) > float(total_due))):
            stmt["minimum_due_reported"] = minimum
            stmt["minimum_due"] = None
            stmt["minimum_due_unknown"] = True

        due = _as_date(stmt.get("due_date"))
        stmt["days_until"] = (due - today).days if due else None
        stmt["due_date_estimated"] = None
        stmt["due_date_is_estimated"] = False
        if due is None:
            period_end = _effective_period_end(stmt)
            if period_end is not None:
                graces = sorted(grace_days_by_card.get(card, []))
                grace = graces[len(graces) // 2] if graces else 20
                stmt["due_date_estimated"] = (
                    period_end + timedelta(days=grace)).isoformat()
                stmt["due_date_is_estimated"] = True

        if total_due is None:
            status = "unknown"
            stmt["amount_remaining"] = None
        elif float(total_due) <= 0:
            status = "paid"
            stmt["amount_remaining"] = 0.0
        else:
            tolerance = max(1.0, float(total_due) * 0.001)
            stmt["amount_remaining"] = round(
                max(float(total_due) - allocated, 0.0), 2
            )
            if allocated >= float(total_due) - tolerance:
                status = "paid"
            elif allocated > 0:
                status = "partial"
            elif stmt.get("stale_suspected"):
                status = "unknown"
            elif due is not None and (
                (latest_by_card.get(card) or date.min) > due
                or (latest_period_end_by_card.get(card) or date.min) > due
            ):
                status = "unpaid"
            else:
                status = "unknown"
        stmt["payment_status"] = status
        stmt["is_overdue"] = bool(
            due is not None and due < today
            and status in ("unpaid", "partial")
            and (stmt.get("amount_remaining") or 0) > 0
            and not stmt.get("stale_suspected")
        )
    return enriched



def get_statements_with_payment_status(card=None, today=None, limit=None,
                                       offset=0):
    """All statements (newest due date first) with payment status.

    Allocation runs over every statement of a card even when ``card``
    filters the result, so a payment is never double-counted.
    ``limit``/``offset`` page the enriched result. Cached per data
    version + day (``days_until``/``is_overdue`` are date-relative).
    """
    resolved_today = _as_date(today) or date.today()

    def build():
        # Fast path: payment allocation only needs payment-candidate
        # rows plus each card's latest transaction date — not the full
        # annotated transaction set. The candidate predicate is a
        # superset of _is_payment_row (typed payment/refund, any credit,
        # or a negative amount), and _is_payment_row still decides.
        conn = connect()
        try:
            if _table_exists(conn, "transactions"):
                candidates = [dict(r) for r in conn.execute(
                    "SELECT card, date, amount, description, txn_type, "
                    "is_credit FROM transactions WHERE excluded = 0 AND ("
                    "COALESCE(is_credit, 0) = 1 OR amount < 0 "
                    "OR COALESCE(txn_type, '') IN ('payment', 'refund'))"
                )]
                latest = {
                    r["card"]: r["latest"] for r in conn.execute(
                        "SELECT card, MAX(date) AS latest FROM transactions "
                        "WHERE excluded = 0 GROUP BY card"
                    ) if r["card"]
                }
            else:
                candidates, latest = [], {}
        finally:
            conn.close()
        return enrich_statements_with_payment_status(
            get_statements(), candidates, today=resolved_today,
            latest_txn_by_card=latest,
        )

    enriched = cached_payload(
        ("statements_with_payment_status", resolved_today.isoformat()), build)
    if card:
        enriched = [s for s in enriched if s.get("card") == card]
    if limit is not None:
        enriched = enriched[int(offset):int(offset) + int(limit)]
    return enriched


def get_latest_statement_per_card(today=None):
    """Latest statement per card with payment status, soonest due first.

    "Latest" is by due date (falling back to period end / statement
    month), matching the Due Soon ordering. Cards whose statements
    carry no due date at all are included last rather than dropped —
    the Statements view should show every card we know about.
    """
    latest = {}
    for stmt in get_statements_with_payment_status(today=today):
        card = _card_key(stmt.get("card"))
        if not card:
            continue
        key = (
            stmt.get("due_date") or stmt.get("due_date_estimated") or "",
            stmt.get("period_end") or "",
            stmt.get("statement_month") or "",
            stmt.get("id") or 0,
        )
        current = latest.get(card)
        if current is None or key > current[0]:
            latest[card] = (key, stmt)
    rows = [stmt for _, stmt in latest.values()]
    rows.sort(key=lambda s: (
        (s.get("due_date") or s.get("due_date_estimated")) is None,
        s.get("due_date") or s.get("due_date_estimated") or "",
        s.get("card") or ""))
    return rows


def get_due_soon(limit=5, today=None, overdue_days=30):
    """Next payments due: latest statement per card, soonest due first.

    Only statements with a known unpaid/partial status and money
    still remaining are listed: paid, zero/credit-balance,
    unknown-status and stale-suspected statements are excluded, since
    chasing those produces false alarms. Includes statements due up
    to ``overdue_days`` ago. Ordering (and the recency cutoff) may
    use ``due_date_estimated`` when no real due date was extracted,
    but an estimated date never makes a statement overdue.
    """
    today = _as_date(today) or date.today()
    cutoff = (today - timedelta(days=overdue_days)).isoformat()

    def display_due(s):
        return s.get("due_date") or s.get("due_date_estimated")

    due = [
        s for s in get_latest_statement_per_card(today=today)
        if display_due(s) and display_due(s) >= cutoff
        and s.get("payment_status") in ("unpaid", "partial")
        and (s.get("amount_remaining") or 0) > 0
        and not s.get("stale_suspected")
    ]
    due.sort(key=lambda s: display_due(s))
    return due[: int(limit)]

# --------------------------------------------------------------------------- #
# Cards (first-class entities: limits, fees, waiver, points, reward rates)
# --------------------------------------------------------------------------- #
# A card row is keyed by the same `name` string transactions/reward_points
# already carry in their `card` column, so no foreign-key migration of
# historical rows is needed. Deleting a card archives the entity (the row is
# kept, hidden from listings) so startup seeding from distinct transaction
# cards does not immediately resurrect it; re-creating the same name restores
# it with its previously configured values unless new ones are supplied.

CARD_FIELDS = (
    "name", "credit_limit", "annual_fee", "fee_waiver_threshold",
    "fee_waiver_period_months", "points_balance", "points_expiry",
    "point_value_inr", "cash_value_inr", "best_redemption", "reward_preset",
)

POINTS_EXPIRY_WARNING_DAYS = 60


def _seed_cards(conn):
    """Create a bare card entity for every distinct card name seen in
    transactions, statements or reward summaries, so a card known only
    from a statement record (no parsed transactions) still exists.
    Existing (incl. archived) rows win."""
    if not _table_exists(conn, "cards"):
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    before = conn.total_changes
    for table in ("transactions", "statements", "reward_points"):
        if _table_exists(conn, table):
            conn.execute(
                f"INSERT OR IGNORE INTO cards (name, created_at, updated_at) "
                f"SELECT DISTINCT trim(card), ?, ? FROM {table} "
                f"WHERE card IS NOT NULL AND trim(card) != ''",
                (now, now),
            )
    return conn.total_changes - before


def seed_cards_from_transactions():
    """Public wrapper around _seed_cards. Returns rows created."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        created = _seed_cards(conn)
        conn.commit()
        return created
    finally:
        conn.close()


def _subtract_months(day, months):
    """`day` minus `months` calendar months (clamped to month end)."""
    total = (day.year * 12 + day.month - 1) - int(months)
    year, month = divmod(total, 12)
    month += 1
    # Last day of the target month.
    if month == 12:
        next_first = date(year + 1, 1, 1)
    else:
        next_first = date(year, month + 1, 1)
    last_day = (next_first - timedelta(days=1)).day
    return date(year, month, min(day.day, last_day))


def _apply_reward_presets(conn):
    """Seed researched reward config onto matching cards, once per card.

    Only fills fields the user has not set and only inserts category
    rates when the card has none; reward_preset marks the card as
    seeded so later user edits (including clearing rates) stick.
    """
    if not _table_exists(conn, "cards"):
        return 0
    applied = 0
    rows = conn.execute(
        "SELECT id, name, point_value_inr, cash_value_inr, best_redemption, "
        "reward_preset FROM cards WHERE reward_preset IS NULL"
    ).fetchall()
    for row in rows:
        preset = preset_for_card(row["name"])
        if not preset:
            continue
        conn.execute(
            "UPDATE cards SET point_value_inr = COALESCE(point_value_inr, ?), "
            "cash_value_inr = COALESCE(cash_value_inr, ?), "
            "best_redemption = COALESCE(best_redemption, ?), "
            "reward_preset = ? WHERE id = ?",
            (preset["point_value_inr"], preset["cash_value_inr"],
             preset["best_redemption"], preset["key"], row["id"]),
        )
        has_rates = conn.execute(
            "SELECT 1 FROM card_reward_rates WHERE card_id = ? LIMIT 1",
            (row["id"],),
        ).fetchone()
        if not has_rates:
            cats = {"": preset["base_return_pct"], **preset["return_pct"]}
            for category, pct in cats.items():
                rate = preset_rate_per_100(preset, category or None)
                if rate is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO card_reward_rates "
                        "(card_id, category, rate_per_100) VALUES (?, ?, ?)",
                        (row["id"], category, rate),
                    )
        applied += 1
    return applied


def _card_rates(conn, card_id):
    rows = conn.execute(
        "SELECT category, rate_per_100 FROM card_reward_rates WHERE card_id = ? "
        "ORDER BY category", (card_id,),
    ).fetchall()
    return {r["category"]: float(r["rate_per_100"]) for r in rows}


def _enrich_card(conn, row, today, card_rows=None, rates=None, points=None):
    """Attach spend, waiver progress, points and rate detail to a card row.

    ``card_rows``/``rates``/``points`` let ``list_cards`` batch what used
    to be a full ``all_transactions()`` reload plus three queries PER
    card; when omitted (single-card path) they are fetched here.
    ``points`` is ``(latest_closing_balance_or_None, total_earned)``.
    """
    card = dict(row)
    name = card["name"]
    # Net spend: debits minus explicit/matched refunds, cashback and
    # reversals; payments and unmatched credits never net. Computed in
    # Python over annotated rows so the refund guard applies here too.
    if card_rows is None:
        card_rows = [r for r in all_transactions() if r.get("card") == name]
    totals = aggregate_types(card_rows)
    card["total_spend"] = round(totals["net_spend"], 2)
    card["transaction_count"] = totals["count"]
    cat_totals = {}
    for r in card_rows:
        cat = r.get("category") or "Miscellaneous"
        cat_totals[cat] = cat_totals.get(cat, 0.0) + spend_contribution(r)
    card["categories"] = [
        {"category": cat, "total": round(total, 2)}
        for cat, total in sorted(cat_totals.items(),
                                 key=lambda kv: kv[1], reverse=True)
    ]

    # Points: the manually configured balance wins; otherwise fall back to
    # the latest statement closing balance from reward_points.
    if card.get("points_balance") is not None:
        card["points_balance_source"] = "configured"
    elif points is not None:
        card["points_balance"] = points[0]
        card["points_balance_source"] = "statement" if points[0] is not None else None
    else:
        latest = conn.execute(
            "SELECT closing_balance FROM reward_points WHERE card = ? "
            "ORDER BY statement_month DESC LIMIT 1", (name,),
        ).fetchone()
        card["points_balance"] = int(latest["closing_balance"]) if latest else None
        card["points_balance_source"] = "statement" if latest else None

    expiry = card.get("points_expiry")
    days = None
    if expiry:
        try:
            days = (date.fromisoformat(str(expiry)[:10]) - today).days
        except ValueError:
            days = None
    card["points_expiry_days"] = days
    card["points_expiry_warning"] = bool(
        days is not None and days <= POINTS_EXPIRY_WARNING_DAYS
        and (card["points_balance"] or 0) > 0
    )
    card["points_expired"] = bool(days is not None and days < 0)

    # Fee-waiver progress from trailing purchase spend (credits excluded).
    period = int(card.get("fee_waiver_period_months") or 12)
    window_start = _subtract_months(today, period)
    # card_rows are already excluded-filtered; same predicate as the SQL
    # this replaces (non-credit rows inside the trailing window).
    trailing_spend = round(sum(
        float(r.get("amount") or 0) for r in card_rows
        if not r.get("is_credit")
        and window_start.isoformat() < str(r.get("date") or "") <= today.isoformat()
    ), 2)
    threshold = card.get("fee_waiver_threshold")
    if threshold:
        remaining = round(max(float(threshold) - trailing_spend, 0.0), 2)
        waiver = {
            "threshold": float(threshold),
            "period_months": period,
            "window_start": window_start.isoformat(),
            "trailing_spend": trailing_spend,
            "remaining": remaining,
            "pct": round(min(trailing_spend / float(threshold) * 100, 100.0), 1),
            "met": trailing_spend >= float(threshold),
        }
    else:
        waiver = None
    card["trailing_spend"] = trailing_spend
    card["fee_waiver"] = waiver

    if rates is None:
        rates = _card_rates(conn, card["id"])
    card["reward_rates"] = [
        {"category": cat, "rate_per_100": rate}
        for cat, rate in sorted(rates.items())
    ]
    card["base_rate_per_100"] = rates.get("")

    # Rupee valuation of points (best redemption + cash-like floor).
    preset = preset_for_card(name)
    card["reward_program"] = preset["product"] if preset else None
    card["reward_currency"] = preset["currency"] if preset else None
    card["reward_expiry"] = preset["expiry"] if preset else None
    card["reward_caps"] = preset["caps"] if preset else None
    card["reward_notes"] = preset["notes"] if preset else None
    balance = card.get("points_balance")
    pv, cv = card.get("point_value_inr"), card.get("cash_value_inr")
    card["points_value_inr"] = (
        round(balance * pv, 2) if balance is not None and pv else None)
    card["points_cash_value_inr"] = (
        round(balance * cv, 2) if balance is not None and cv else None)
    if points is not None:
        card["points_earned_total"] = int(points[1] or 0)
    else:
        earned_row = conn.execute(
            "SELECT COALESCE(SUM(earned), 0) AS earned FROM reward_points "
            "WHERE card = ?", (name,),
        ).fetchone()
        card["points_earned_total"] = int(earned_row["earned"] or 0)
    card["points_earned_value_inr"] = (
        round(card["points_earned_total"] * pv, 2) if pv else None)
    card["effective_returns"] = [
        {"category": cat, "return_pct": round(rate * pv, 3)}
        for cat, rate in sorted(rates.items()) if pv
    ]
    card["base_return_pct"] = (
        round(rates[""] * pv, 3) if pv and "" in rates else None)
    return card


def list_cards(today=None, include_archived=False):
    """All card entities enriched with spend/waiver/points, biggest spend first.

    Seeds entities from distinct transaction cards first, so a card that only
    exists as a string on transactions still shows up (and is editable).
    Cached per data version + day (waiver/expiry fields are date-relative).
    """
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    return cached_payload(
        ("list_cards", today.isoformat(), bool(include_archived)),
        lambda: _list_cards_uncached(today, include_archived),
    )


def _list_cards_uncached(today, include_archived=False):
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        _seed_cards(conn)
        _apply_reward_presets(conn)
        conn.commit()
        sql = "SELECT * FROM cards"
        if not include_archived:
            sql += " WHERE COALESCE(archived, 0) = 0"
        rows = conn.execute(sql).fetchall()
        # Batch enrichment inputs once: annotated transactions grouped by
        # card, all reward rates, and reward-point rollups. Previously
        # each card reloaded/re-annotated the full transaction set.
        rows_by_card = {}
        for r in all_transactions():
            rows_by_card.setdefault(r.get("card"), []).append(r)
        rates_by_card = {}
        for r in conn.execute(
            "SELECT card_id, category, rate_per_100 FROM card_reward_rates "
            "ORDER BY category"
        ):
            rates_by_card.setdefault(r["card_id"], {})[r["category"]] = float(
                r["rate_per_100"])
        points_by_card = {}
        if _table_exists(conn, "reward_points"):
            for r in conn.execute(
                "SELECT card, earned, closing_balance FROM reward_points "
                "ORDER BY card, statement_month"
            ):
                latest, earned = points_by_card.get(r["card"], (None, 0))
                points_by_card[r["card"]] = (
                    int(r["closing_balance"] or 0),
                    earned + int(r["earned"] or 0),
                )
        cards = [
            _enrich_card(
                conn, r, today,
                card_rows=rows_by_card.get(r["name"], []),
                rates=rates_by_card.get(r["id"], {}),
                points=points_by_card.get(r["name"], (None, 0)),
            )
            for r in rows
        ]
        cards.sort(key=lambda c: (-c["total_spend"], c["name"].lower()))
        return cards
    finally:
        conn.close()


def get_card(card_id, today=None):
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        _apply_reward_presets(conn)
        conn.commit()
        row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        return _enrich_card(conn, row, today) if row else None
    finally:
        conn.close()


def _apply_card_fields(conn, card_id, data):
    """Update whitelisted fields present in `data`; replace rates if given."""
    updates = {k: data[k] for k in CARD_FIELDS if k in data}
    if updates:
        assignments = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(
            f"UPDATE cards SET {assignments}, updated_at = ? WHERE id = ?",
            (*updates.values(),
             datetime.now().isoformat(timespec="seconds"), card_id),
        )
    if data.get("reward_rates") is not None:
        conn.execute("DELETE FROM card_reward_rates WHERE card_id = ?", (card_id,))
        for entry in data["reward_rates"]:
            category = str(entry.get("category") or "").strip()
            conn.execute(
                "INSERT INTO card_reward_rates (card_id, category, rate_per_100) "
                "VALUES (?, ?, ?) ON CONFLICT(card_id, category) "
                "DO UPDATE SET rate_per_100 = excluded.rate_per_100",
                (card_id, category, float(entry.get("rate_per_100") or 0)),
            )


def create_card(data):
    """Create (or restore an archived) card. Raises ValueError on a live
    duplicate name. Returns the enriched card."""
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        existing = conn.execute(
            "SELECT * FROM cards WHERE lower(name) = lower(?)", (name,)
        ).fetchone()
        now = datetime.now().isoformat(timespec="seconds")
        if existing and not existing["archived"]:
            raise ValueError(f"a card named {existing['name']!r} already exists")
        if existing:
            card_id = existing["id"]
            conn.execute(
                "UPDATE cards SET archived = 0, updated_at = ? WHERE id = ?",
                (now, card_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO cards (name, created_at, updated_at) VALUES (?, ?, ?)",
                (name, now, now),
            )
            card_id = cur.lastrowid
        payload = dict(data)
        payload["name"] = name
        _apply_card_fields(conn, card_id, payload)
        conn.commit()
    finally:
        conn.close()
    return get_card(card_id)


def update_card(card_id, data):
    """Partial update. Renaming also renames the card string on transactions,
    reward summaries and statements so history follows the entity.
    Returns the enriched card, or None if not found. Raises ValueError on a
    name clash with another card."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            return None
        new_name = str(data["name"]).strip() if data.get("name") else None
        if new_name and new_name.lower() != row["name"].lower():
            clash = conn.execute(
                "SELECT id FROM cards WHERE lower(name) = lower(?) AND id != ?",
                (new_name, card_id),
            ).fetchone()
            if clash:
                raise ValueError(f"a card named {new_name!r} already exists")
            for table in ("transactions", "reward_points", "statements"):
                if _table_exists(conn, table):
                    conn.execute(
                        f"UPDATE {table} SET card = ? WHERE card = ?",
                        (new_name, row["name"]),
                    )
        payload = dict(data)
        if new_name:
            payload["name"] = new_name
        _apply_card_fields(conn, card_id, payload)
        conn.commit()
    finally:
        conn.close()
    return get_card(card_id)


def delete_card(card_id):
    """Archive a card entity (transactions/rewards are untouched).
    Returns True if a live card was archived."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        cur = conn.execute(
            "UPDATE cards SET archived = 1, updated_at = ? "
            "WHERE id = ? AND COALESCE(archived, 0) = 0",
            (datetime.now().isoformat(timespec="seconds"), card_id),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def observed_rate_per_100(conn, card_name):
    """Historical points-per-₹100 from reward summaries, or None."""
    row = conn.execute(
        "SELECT COALESCE(SUM(earned), 0) AS earned FROM reward_points "
        "WHERE card = ?", (card_name,),
    ).fetchone()
    earned = float(row["earned"] or 0) if row else 0
    if not earned:
        return None
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM transactions "
        "WHERE card = ? AND excluded = 0", (card_name,),
    ).fetchone()
    spend = float(spend_row["total"] or 0)
    return round(earned / spend * 100, 3) if spend > 0 else None


def recommend_card(amount, category=None, today=None):
    """Rank cards for a hypothetical purchase ("which card should I use?").

    Rate precedence per card: configured category rate → configured base
    rate → observed historical rate (reward_points earned / spend) → 0.
    Estimated points = amount / 100 × rate_per_100. Ties break toward the
    card closest to its fee-waiver threshold (spend there is worth more),
    then by name for determinism.
    """
    amount = float(amount or 0)
    category = str(category or "").strip()
    cards = list_cards(today=today)
    conn = connect()
    try:
        ranked = []
        for card in cards:
            rates = {r["category"]: r["rate_per_100"] for r in card["reward_rates"]}
            if category and category in rates:
                rate, source = rates[category], "configured_category"
            elif "" in rates:
                rate, source = rates[""], "configured_base"
            else:
                observed = observed_rate_per_100(conn, card["name"])
                if observed is not None:
                    rate, source = observed, "observed"
                else:
                    rate, source = 0.0, "none"
            waiver = card.get("fee_waiver") or {}
            pv = card.get("point_value_inr")
            est_points = amount / 100.0 * float(rate)
            ranked.append({
                "card_id": card["id"],
                "card": card["name"],
                "rate_per_100": round(float(rate), 3),
                "rate_source": source,
                "point_value_inr": pv,
                "best_redemption": card.get("best_redemption"),
                "effective_return_pct": (
                    round(float(rate) * pv, 3) if pv else None),
                "estimated_points": round(est_points, 2),
                "estimated_value_inr": (
                    round(est_points * pv, 2) if pv else None),
                "fee_waiver_remaining": waiver.get("remaining"),
                "fee_waiver_met": waiver.get("met"),
                "points_balance": card.get("points_balance"),
                "points_expiry": card.get("points_expiry"),
                "points_expiry_warning": card.get("points_expiry_warning", False),
            })
    finally:
        conn.close()
    ranked.sort(key=lambda r: (
        -(r["estimated_value_inr"] if r["estimated_value_inr"] is not None
          else -1),
        -r["estimated_points"],
        r["fee_waiver_remaining"] if r["fee_waiver_remaining"] is not None
        else float("inf"),
        r["card"].lower(),
    ))
    best_value = ranked[0]["estimated_value_inr"] if ranked else None
    for i, entry in enumerate(ranked):
        entry["rank"] = i + 1
        entry["top3"] = i < 3
        entry["value_diff_vs_best_inr"] = (
            round(best_value - entry["estimated_value_inr"], 2)
            if best_value is not None
            and entry["estimated_value_inr"] is not None else None)
        entry["recommended"] = i == 0 and (
            (entry["estimated_value_inr"] or 0) > 0
            or entry["estimated_points"] > 0)
    return {
        "amount": amount,
        "category": category or None,
        "recommendations": ranked,
        "best_card": ranked[0]["card"] if ranked and ranked[0]["recommended"] else None,
    }


# --------------------------------------------------------------------------- #
# Category budgets (one monthly limit per category)
# --------------------------------------------------------------------------- #
def _ensure_budgets_table(conn):
    """Create the budgets table on DBs that predate it (init_db also
    does this via SCHEMA; CRUD stays safe if called first)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS budgets ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " category TEXT NOT NULL UNIQUE,"
        " monthly_limit REAL NOT NULL CHECK (monthly_limit > 0),"
        " created_at TEXT,"
        " updated_at TEXT)"
    )


def _validate_budget(category, monthly_limit):
    """Normalize/validate budget input. Raises ValueError with a
    user-facing message; returns (category, monthly_limit)."""
    category = str(category or "").strip()
    if not category:
        raise ValueError("category is required")
    try:
        monthly_limit = float(monthly_limit)
    except (TypeError, ValueError):
        raise ValueError("monthly_limit must be a number")
    if monthly_limit <= 0:
        raise ValueError("monthly_limit must be greater than 0")
    return category, round(monthly_limit, 2)


def list_budgets():
    """All budgets, ordered by category."""
    conn = connect()
    try:
        _ensure_budgets_table(conn)
        return [dict(r) for r in conn.execute(
            "SELECT * FROM budgets ORDER BY category COLLATE NOCASE"
        ).fetchall()]
    finally:
        conn.close()


def get_budget(budget_id):
    conn = connect()
    try:
        _ensure_budgets_table(conn)
        row = conn.execute(
            "SELECT * FROM budgets WHERE id = ?", (budget_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_budget(category, monthly_limit):
    """Create a budget. Raises ValueError on invalid input or when a
    budget for the category already exists (edit that one instead)."""
    category, monthly_limit = _validate_budget(category, monthly_limit)
    conn = connect()
    try:
        _ensure_budgets_table(conn)
        existing = conn.execute(
            "SELECT id FROM budgets WHERE category = ?", (category,)
        ).fetchone()
        if existing is not None:
            raise ValueError(
                f"a budget for {category!r} already exists; update it instead"
            )
        now = datetime.now().isoformat(timespec="seconds")
        cur = conn.execute(
            "INSERT INTO budgets (category, monthly_limit, created_at, updated_at) "
            "VALUES (?, ?, ?, ?)",
            (category, monthly_limit, now, now),
        )
        conn.commit()
        budget_id = cur.lastrowid
    finally:
        conn.close()
    return get_budget(budget_id)


def update_budget(budget_id, category=None, monthly_limit=None):
    """Update a budget's category and/or limit.

    Returns the updated row, or None when the id does not exist.
    Raises ValueError on invalid input or a category clash.
    """
    current = get_budget(budget_id)
    if current is None:
        return None
    new_category, new_limit = _validate_budget(
        current["category"] if category is None else category,
        current["monthly_limit"] if monthly_limit is None else monthly_limit,
    )
    conn = connect()
    try:
        _ensure_budgets_table(conn)
        clash = conn.execute(
            "SELECT id FROM budgets WHERE category = ? AND id != ?",
            (new_category, budget_id),
        ).fetchone()
        if clash is not None:
            raise ValueError(
                f"a budget for {new_category!r} already exists; update it instead"
            )
        conn.execute(
            "UPDATE budgets SET category = ?, monthly_limit = ?, updated_at = ? "
            "WHERE id = ?",
            (new_category, new_limit,
             datetime.now().isoformat(timespec="seconds"), budget_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_budget(budget_id)


def delete_budget(budget_id):
    """Delete a budget. Returns True when a row was removed."""
    conn = connect()
    try:
        _ensure_budgets_table(conn)
        cur = conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_emi_reviews():
    """Return {plan_id: "confirmed"/"dismissed"} user EMI review decisions."""
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS emi_reviews "
            "(plan_id TEXT PRIMARY KEY, decision TEXT NOT NULL, updated_at TEXT)")
        return {r["plan_id"]: r["decision"] for r in
                conn.execute("SELECT plan_id, decision FROM emi_reviews")}
    finally:
        conn.close()


def save_emi_review(plan_id, decision):
    """Persist a confirm/dismiss decision for a possible EMI plan."""
    if decision not in ("confirmed", "dismissed"):
        raise ValueError("decision must be 'confirmed' or 'dismissed'")
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS emi_reviews "
            "(plan_id TEXT PRIMARY KEY, decision TEXT NOT NULL, updated_at TEXT)")
        conn.execute(
            "INSERT INTO emi_reviews (plan_id, decision, updated_at) "
            "VALUES (?, ?, datetime('now')) "
            "ON CONFLICT(plan_id) DO UPDATE SET decision = excluded.decision, "
            "updated_at = excluded.updated_at",
            (plan_id, decision))
        conn.commit()
    finally:
        conn.close()
# --------------------------------------------------------------------------- #
# Reward valuation: category matrix, missed earnings, playbook
# --------------------------------------------------------------------------- #
def _card_return_pct(card, category):
    """Effective return % for a card+category from configured rates ×
    point value; falls back to the researched preset, else None."""
    pv = card.get("point_value_inr")
    rates = {r["category"]: r["rate_per_100"] for r in card.get("reward_rates", [])}
    if pv:
        if category and category in rates:
            return round(rates[category] * pv, 3)
        if "" in rates:
            return round(rates[""] * pv, 3)
    preset = preset_for_card(card["name"])
    return preset_return_pct(preset, category)


def reward_matrix(today=None, cards=None):
    """Best-card matrix: per category, every card ranked by effective
    return % at best-value redemption. Cached per data version + day;
    ``cards`` lets callers that already listed cards reuse them."""
    if cards is not None:
        return _reward_matrix(cards)
    resolved = today or date.today()
    if isinstance(resolved, str):
        resolved = date.fromisoformat(resolved)
    return cached_payload(
        ("reward_matrix", resolved.isoformat()),
        lambda: _reward_matrix(list_cards(today=resolved)),
    )


def _reward_matrix(cards):
    matrix = []
    for category in MATRIX_CATEGORIES:
        ranked = []
        for card in cards:
            pct = _card_return_pct(card, category)
            if pct is None:
                continue
            ranked.append({
                "card": card["name"], "card_id": card["id"],
                "return_pct": pct,
                "point_value_inr": card.get("point_value_inr"),
                "best_redemption": card.get("best_redemption"),
            })
        ranked.sort(key=lambda r: (-r["return_pct"], r["card"].lower()))
        for i, entry in enumerate(ranked):
            entry["rank"] = i + 1
        matrix.append({
            "category": category,
            "best_card": ranked[0]["card"] if ranked else None,
            "best_return_pct": ranked[0]["return_pct"] if ranked else None,
            "ranked": ranked,
        })
    return matrix


def missed_earnings(months=12, today=None):
    """Estimate rewards earned vs optimal routing from transaction history.

    Estimate only: applies current configured/preset effective returns
    (best-value redemption) to each debit's category, ignoring caps,
    minimums, merchant-specific rules, milestone bonuses and historical
    rate changes. 'Earned' is what the card actually used would return
    at today's rates, not statement-reported points.
    """
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    return cached_payload(
        ("missed_earnings", int(months), today.isoformat()),
        lambda: _missed_earnings_uncached(months, today),
    )


def _missed_earnings_uncached(months, today):
    start = _subtract_months(today, int(months))
    cards = list_cards(today=today)
    by_name = {c["name"]: c for c in cards}
    best_by_cat = {}
    for row in reward_matrix(today=today, cards=cards):
        if row["ranked"]:
            best_by_cat[row["category"]] = row["ranked"][0]
    conn = connect()
    try:
        txns = conn.execute(
            "SELECT date, amount, card, category FROM transactions "
            "WHERE excluded = 0 AND COALESCE(txn_type, 'debit') = 'debit' "
            "AND date > ? AND date <= ?",
            (start.isoformat(), today.isoformat()),
        ).fetchall()
    finally:
        conn.close()
    by_month, by_category = {}, {}
    totals = {"spend": 0.0, "earned_inr": 0.0, "optimal_inr": 0.0,
              "missed_inr": 0.0, "transactions": 0}
    for t in txns:
        amount = float(t["amount"] or 0)
        if amount <= 0:
            continue
        category = t["category"] or "Miscellaneous"
        card = by_name.get(t["card"])
        actual_pct = _card_return_pct(card, category) if card else None
        best = best_by_cat.get(category) or best_by_cat.get("Miscellaneous")
        optimal_pct = best["return_pct"] if best else None
        if actual_pct is None and optimal_pct is None:
            continue
        earned = amount * (actual_pct or 0) / 100.0
        optimal = amount * (optimal_pct or 0) / 100.0
        missed = max(optimal - earned, 0.0)
        month = str(t["date"])[:7]
        for bucket, key in ((by_month, month), (by_category, category)):
            b = bucket.setdefault(key, {"spend": 0.0, "earned_inr": 0.0,
                                        "optimal_inr": 0.0, "missed_inr": 0.0,
                                        "transactions": 0})
            b["spend"] += amount; b["earned_inr"] += earned
            b["optimal_inr"] += optimal; b["missed_inr"] += missed
            b["transactions"] += 1
        totals["spend"] += amount; totals["earned_inr"] += earned
        totals["optimal_inr"] += optimal; totals["missed_inr"] += missed
        totals["transactions"] += 1
    def finish(bucket, key_name):
        out = [{key_name: k, **{f: round(v, 2) if isinstance(v, float) else v
                                 for f, v in vals.items()}}
               for k, vals in bucket.items()]
        return out
    months_out = sorted(finish(by_month, "month"), key=lambda r: r["month"])
    cats_out = sorted(finish(by_category, "category"),
                      key=lambda r: -r["missed_inr"])
    return {
        "months": int(months),
        "window_start": start.isoformat(), "window_end": today.isoformat(),
        "totals": {k: round(v, 2) if isinstance(v, float) else v
                   for k, v in totals.items()},
        "by_month": months_out,
        "by_category": cats_out,
        "assumptions": (
            "Estimate at current configured/preset effective returns "
            "(best-value redemption). Ignores caps, minimum transaction "
            "sizes, merchant-specific rules, milestones and historical "
            "rate changes. Earned = return on the card actually used; "
            "optimal = best card for that category."),
    }


def reward_playbook(today=None):
    """Optimization playbook: routing rules, per-card redemption/caps/
    expiry/waiver actions. Computed locally from config + history.
    Cached per data version + day."""
    resolved = today or date.today()
    if isinstance(resolved, str):
        resolved = date.fromisoformat(resolved)
    return cached_payload(
        ("reward_playbook", resolved.isoformat()),
        lambda: _reward_playbook_uncached(resolved),
    )


def _reward_playbook_uncached(today):
    cards = list_cards(today=today)
    matrix = reward_matrix(today=today, cards=cards)
    routing = [{
        "category": row["category"], "use_card": row["best_card"],
        "return_pct": row["best_return_pct"],
        "runner_up": (row["ranked"][1]["card"] if len(row["ranked"]) > 1 else None),
        "runner_up_return_pct": (row["ranked"][1]["return_pct"]
                                 if len(row["ranked"]) > 1 else None),
    } for row in matrix if row["best_card"]]
    card_actions = []
    for card in cards:
        preset = preset_for_card(card["name"])
        actions = []
        if card.get("points_expiry_warning"):
            actions.append("Points expiring soon — redeem or transfer now.")
        waiver = card.get("fee_waiver") or {}
        if waiver and not waiver.get("met") and waiver.get("remaining"):
            actions.append(
                f"₹{waiver['remaining']:,.0f} more spend in the waiver "
                "window waives the annual fee — route base-rate spend here "
                "only if the fee saved beats rewards lost elsewhere.")
        if preset and preset["cash_value_inr"] is not None and \
                preset["point_value_inr"] > preset["cash_value_inr"]:
            actions.append(
                f"Never redeem at cash value ₹{preset['cash_value_inr']}/pt; "
                f"best route is worth ₹{preset['point_value_inr']}/pt.")
        card_actions.append({
            "card": card["name"],
            "program": card.get("reward_program"),
            "point_value_inr": card.get("point_value_inr"),
            "cash_value_inr": card.get("cash_value_inr"),
            "best_redemption": card.get("best_redemption"),
            "expiry": card.get("reward_expiry"),
            "caps": card.get("reward_caps"),
            "notes": card.get("reward_notes"),
            "points_balance": card.get("points_balance"),
            "points_value_inr": card.get("points_value_inr"),
            "base_return_pct": card.get("base_return_pct"),
            "fee_waiver": card.get("fee_waiver"),
            "actions": actions,
        })
    return {"routing_rules": routing, "cards": card_actions,
            "presets": [{k: p[k] for k in
                         ("key", "product", "currency", "point_value_inr",
                          "cash_value_inr", "best_redemption", "expiry", "caps")}
                        for p in PRESETS]}
