#!/usr/bin/env python3
"""SpendLens CLI — hardened batch parser for credit-card PDF statements.

Validates files, skips already-parsed ones (idempotent), parses in parallel,
handles Ctrl+C gracefully, inserts each file's rows atomically, and prints a
rich summary. Behaves identically for 1 file or 100.

Usage:
    python parse.py --folder ./data/statements
    python parse.py --folder ./data/statements --income 100000
    python parse.py --folder ./data/statements --clear
    python parse.py --folder ./data/statements --force
    python parse.py --folder ./data/statements --verbose
    python parse.py --folder ./data/statements --workers 8
"""

import os
import sys

if sys.version_info < (3, 11):
    print(
        f"SpendLens needs Python 3.11 or newer (you have "
        f"{sys.version_info.major}.{sys.version_info.minor}). "
        "Create the venv with a newer python3, e.g. `python3.11 -m venv venv`, "
        "then `pip install -r requirements.txt`."
    )
    sys.exit(1)

import signal
import argparse
import logging
import multiprocessing
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# Load .env (best-effort) so DB_PATH / income / API key match the backend.
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# Make `backend` importable whether run from repo root or elsewhere.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend import db, parser, ai, categorizer  # noqa: E402
from backend.txn_types import (  # noqa: E402
    aggregate as aggregate_types,
    annotate_credit_types,
    normalize_type,
)

VERSION = "1.1"

# Set by the SIGINT handler so we can stop cleanly between files.
interrupted = False


def handle_interrupt(sig, frame):
    global interrupted
    interrupted = True
    print("\n\n⚠  Interrupted — saving progress and exiting cleanly...")


# --------------------------------------------------------------------------- #
# File validation
# --------------------------------------------------------------------------- #
def validate_files(folder):
    """Return (valid_files, skipped_files).

    Recursively finds PDFs; drops empty / unreadable ones, and warns about
    non-PDF files sitting in the folder.
    """
    valid, skipped = [], []
    for f in sorted(Path(folder).glob("**/*.pdf")):
        try:
            if f.stat().st_size == 0:
                skipped.append(f"{f.name} — empty file")
            elif not os.access(f, os.R_OK):
                skipped.append(f"{f.name} — permission denied")
            else:
                valid.append(str(f))
        except OSError as exc:
            skipped.append(f"{f.name} — {exc}")

    # Warn about non-PDF files in the top level of the folder.
    try:
        for f in sorted(Path(folder).iterdir()):
            if f.is_file() and f.suffix.lower() != ".pdf":
                print(f"⚠  Skipping non-PDF: {f.name}")
    except OSError:
        pass

    return valid, skipped


# --------------------------------------------------------------------------- #
# Parallel parsing
# --------------------------------------------------------------------------- #
def parse_all(files, workers=None):
    """Parse files concurrently. Returns [(filepath, txns)] sorted by path.

    `txns` is a list of transactions (possibly empty) on success, or ``None`` if
    that file raised. Parsing is read-only (no DB writes happen here), so it is
    thread-safe. Honors the global `interrupted` flag between completions.
    """
    if not files:
        return []
    workers = workers or min(4, multiprocessing.cpu_count())
    results = {}

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(parser.detect_and_parse, f): f for f in files}
        try:
            for i, future in enumerate(as_completed(futures), 1):
                if interrupted:
                    break
                filepath = futures[future]
                filename = Path(filepath).name
                print(f"[{i}/{len(files)}] {filename}", end=" ... ", flush=True)
                try:
                    res = future.result()
                    results[filepath] = res
                    txns = res.get("transactions", []) if res else []
                    rewards = res.get("rewards") if res else None
                    if txns:
                        tag = " +rewards" if rewards else ""
                        print(f"✓ {len(txns)} txns [{txns[0].get('card', 'unknown')}]{tag}")
                    else:
                        reason = (res or {}).get("empty_reason") or "unknown_empty"
                        card = (res or {}).get("card") or "unknown"
                        print(f"⚠ 0 txns [{card}] ({reason})")
                except Exception as e:
                    results[filepath] = None
                    print(f"✗ FAILED: {e}")
        finally:
            # Don't block on queued work when interrupted; cancel what hasn't started.
            executor.shutdown(wait=not interrupted, cancel_futures=interrupted)

    return [(f, results[f]) for f in sorted(results.keys())]


# --------------------------------------------------------------------------- #
# Atomic DB insert (per file)
# --------------------------------------------------------------------------- #
def insert_file_atomic(txns):
    """Insert one file's transactions atomically.

    Returns ``(inserted, duplicates_skipped)`` — duplicates are rows whose
    fingerprint already exists (re-import / overlapping statement).
    (db.insert_transactions_detailed also commits atomically; this wraps it
    defensively and rolls back on error.)
    """
    if not txns:
        return 0, 0
    try:
        return db.insert_transactions_detailed(txns)
    except Exception as exc:
        logging.getLogger("spendlens.parse").error("Insert failed, rolled back: %s", exc)
        return 0, 0


def _count_category(category):
    """Count reviewable transactions in a category (debits/refunds only)."""
    conn = db.connect()
    try:
        cur = conn.execute(
            "SELECT COUNT(*) AS c FROM transactions WHERE category = ? "
            "AND COALESCE(txn_type, 'debit') IN ('debit', 'refund')",
            (category,),
        )
        return cur.fetchone()["c"]
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #
def _result_txns(res):
    """Transactions list from a parse_all result entry (dict | None)."""
    return res.get("transactions", []) if res else []


def print_summary(results, skipped_db, skipped_files, total_new, rewards_stored=0,
                  duplicates_skipped=0, statements=None):
    print("\n" + "=" * 55)

    failed = [(f, r) for f, r in results if r is None]
    ok = [(f, r) for f, r in results if r is not None and _result_txns(r)]
    empty = [(f, r) for f, r in results if r is not None and not _result_txns(r)]

    print(
        f"\n{total_new} new transactions | "
        f"{len(ok)} parsed | "
        f"{len(skipped_db)} skipped | "
        f"{len(empty)} empty | "
        f"{len(failed)} failed"
    )
    if rewards_stored:
        print(f"{rewards_stored} reward summaries stored")
    if duplicates_skipped:
        print(f"{duplicates_skipped} duplicate transactions skipped "
              f"(already imported / overlapping statements)")

    # Sanity-guard warnings: summary/limit rows or misread dates dropped
    # during parsing (counts only, per file).
    warned = [(f, r) for f, r in results if r and r.get("warnings")]
    if warned:
        print("\n⚠  Rows dropped by sanity guards:")
        for f, r in warned:
            for w in r["warnings"]:
                print(f"   {Path(f).name}: {w}")

    # Statement reconciliation: parsed spend vs the statement's total due.
    # Informative only — total due also reflects previous balance, payments
    # and credits, so a "warn" means "worth a look", not "parse failed".
    if statements:
        counts = {"ok": 0, "warn": 0, "unknown": 0}
        for stmt in statements:
            counts[stmt.get("status", "unknown")] = \
                counts.get(stmt.get("status", "unknown"), 0) + 1
        print(f"\nReconciliation: {counts['ok']} ok | {counts['warn']} warn | "
              f"{counts['unknown']} unknown (no total due found)")
        for stmt in statements:
            if stmt.get("status") == "warn":
                coverage = stmt.get("coverage_pct")
                coverage_txt = f"{coverage:.0f}% of total due" if coverage is not None else "n/a"
                print(f"   ⚠ {stmt.get('source_file')}: parsed "
                      f"₹{stmt.get('parsed_total', 0):,.0f} vs total due "
                      f"₹{stmt.get('total_due', 0):,.0f} ({coverage_txt}) — "
                      f"check for missed pages or a previous balance")

    # Per-card breakdown: gross, credits netted, net spend, fees/payments.
    if ok:
        print("\nBy card (net = debits - refunds - cashback - reversals):")
        by_card = {}
        for _, res in ok:
            for t in _result_txns(res):
                by_card.setdefault(t.get("card", "Unknown"), []).append(t)
        for card in sorted(by_card):
            totals = aggregate_types(by_card[card])
            print(
                f"  {card:<28} {totals['count']:>4} txns   "
                f"gross ₹{totals['gross_spend']:>12,.0f}   "
                f"credits -₹{totals['credits']:>10,.0f}   "
                f"net ₹{totals['net_spend']:>12,.0f}   "
                f"fees+interest ₹{totals['fees'] + totals['interest']:>8,.0f}   "
                f"payments ₹{totals['payments']:>10,.0f}"
            )

    # Credit audit: refunds netted vs payments/unmatched excluded, per
    # month, plus the largest unmatched credits needing review. A
    # refunds-netted figure close to payments-excluded is the smell
    # that bill payments are being typed as refunds.
    if ok:
        audit_rows = annotate_credit_types(
            [t for _, res in ok for t in _result_txns(res)])
        by_month = {}
        for t in audit_rows:
            month = (t.get("date") or "")[:7]
            if not month:
                continue
            row = by_month.setdefault(month, [0.0, 0.0, 0.0, 0])
            amount = abs(float(t.get("amount") or 0))
            txn_type = normalize_type(t)
            if txn_type == "refund":
                row[0] += amount
            elif txn_type == "payment":
                row[1] += amount
            elif txn_type == "unmatched_credit":
                row[2] += amount
                row[3] += 1
        if by_month:
            print("\nCredit audit (refunds netted | payments excluded | "
                  "unmatched credits excluded):")
            for month in sorted(by_month):
                refunds, payments, unmatched, count = by_month[month]
                print(f"  {month}  refunds -₹{refunds:>10,.0f}   "
                      f"payments ₹{payments:>10,.0f}   "
                      f"unmatched ₹{unmatched:>10,.0f} ({count})")
        largest = sorted(
            (t for t in audit_rows
             if normalize_type(t) == "unmatched_credit"),
            key=lambda t: abs(float(t.get("amount") or 0)),
            reverse=True)[:10]
        if largest:
            print("\n⚠  Largest unmatched credits (excluded from net "
                  "spend — review):")
            for t in largest:
                print(f"   {t.get('date')}  {t.get('card')}  "
                      f"₹{abs(float(t.get('amount') or 0)):,.0f}  "
                      f"{t.get('description')}")

    # Date range across everything parsed this run.
    all_dates = [t["date"] for _, res in ok for t in _result_txns(res) if t.get("date")]
    if all_dates:
        print(f"\nDate range: {min(all_dates)} → {max(all_dates)}")

    # Validation skips (empty / permission / non-PDF handled earlier).
    if skipped_files:
        print("\n⚠  Skipped during validation:")
        for s in skipped_files:
            print(f"   {s}")

    # Files that parsed but yielded nothing: genuinely empty months are
    # separated from suspected parser misses (money due, no rows found).
    if empty:
        genuine = [(f, r) for f, r in empty
                   if (r or {}).get("empty_reason") in
                   ("zero_total_due", "no_transactions_text")]
        suspect = [(f, r) for f, r in empty if (f, r) not in genuine]
        if genuine:
            print("\nℹ️  Genuinely empty statements (no transactions / zero due):")
            for f, r in genuine:
                print(f"   {Path(f).name} ({r.get('empty_reason')})")
        if suspect:
            print("\n⚠  These files parsed but found 0 transactions — check manually:")
            for f, r in suspect:
                reason = (r or {}).get("empty_reason") or "unknown_empty"
                print(f"   {Path(f).name} ({reason})")

    if failed:
        print("\n✗  These files failed to parse:")
        for f, _ in failed:
            print(f"   {Path(f).name}")

    # AI cost estimate / Review Queue hint.
    misc_count = _count_category("Miscellaneous")
    if os.getenv("ANTHROPIC_API_KEY"):
        est_cost = (misc_count / 50) * 0.001
        print(f"\n🤖 AI suggestions: {misc_count} unknown merchants → ~${est_cost:.3f} estimated")
    elif misc_count > 0:
        print(f"\nℹ️  {misc_count} transactions need categorization → Review Queue")
        print("   Optional: add ANTHROPIC_API_KEY to .env for auto-suggestions")

    # Next steps.
    print("\n→  uvicorn backend.main:app --reload")
    print("→  cd frontend && npm run dev")
    print("→  http://localhost:5173\n")


# --------------------------------------------------------------------------- #
# Optional AI pass (opt-in via ANTHROPIC_API_KEY)
# --------------------------------------------------------------------------- #
def run_ai_suggestions():
    """Store Claude category suggestions for rule-uncategorized rows, if enabled."""
    if not ai.is_enabled():
        return
    unknowns = db.low_confidence_transactions(threshold=0.0)
    if not unknowns:
        return
    print(f"\n🤖 Asking Claude to suggest categories for {len(unknowns)} unknown merchants…")
    try:
        categories = list(categorizer.CATEGORY_RULES.keys()) + [categorizer.DEFAULT_CATEGORY]
        suggestions = ai.suggest_for_transactions(unknowns, categories)
        for tid, sug in suggestions.items():
            db.set_suggestion(tid, sug["category"], sug["confidence"])
        print(f"   {len(suggestions)} suggestions stored (confirm them in the Review Queue).")
    except Exception as exc:
        # Never crash on AI failure; never print the key.
        print(f"   AI suggestions unavailable: {exc}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="SpendLens statement parser")
    ap.add_argument("--folder", default=os.environ.get("STATEMENTS_FOLDER", "./data/statements"),
                    help="Folder containing unlocked PDF statements")
    ap.add_argument("--income", type=float, default=None,
                    help="Set monthly income (saved to DB settings)")
    ap.add_argument("--clear", action="store_true",
                    help="Wipe all existing transactions before parsing "
                         "(clean rebuild; recommended after parser label fixes)")
    ap.add_argument("--force", action="store_true",
                    help="Re-parse already-parsed files too. Fingerprint "
                         "dedupe skips known rows and only adds newly "
                         "captured ones (e.g. credits after an upgrade)")
    ap.add_argument("--verbose", action="store_true",
                    help="Enable DEBUG logging (shows which extraction strategy won)")
    ap.add_argument("--workers", type=int, default=None,
                    help="Number of parallel parsing workers (default: min(4, CPUs))")
    args = ap.parse_args()

    # Logging: keep noisy third-party loggers quiet; only our parser goes DEBUG.
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if args.verbose:
        logging.getLogger("spendlens.parser").setLevel(logging.DEBUG)

    # Graceful Ctrl+C.
    signal.signal(signal.SIGINT, handle_interrupt)

    print(f"SpendLens Parser v{VERSION}")
    print("=====================")

    db.init_db()
    if args.income is not None:
        db.set_setting("monthly_income", args.income)
        print(f"Monthly income set to ₹{args.income:,.0f}")
    if args.clear:
        db.clear_all()
        print("Cleared all existing transactions and statement records.")

    folder = args.folder
    if not os.path.isdir(folder):
        print(f"✗ Folder not found: {folder}")
        sys.exit(1)

    valid, skipped_files = validate_files(folder)
    if not valid:
        print(f"No readable PDF files found in {folder}")
        if skipped_files:
            for s in skipped_files:
                print(f"   skipped: {s}")
        sys.exit(0)

    # Idempotency: skip files already in the DB unless --clear was passed.
    to_parse, skipped_db = [], []
    for f in valid:
        name = Path(f).name
        if not args.clear and not args.force and db.source_already_parsed(name):
            print(f"→ {name} already parsed, skipping")
            skipped_db.append(name)
        else:
            to_parse.append(f)

    # Parse (parallel, interruptible).
    results = parse_all(to_parse, args.workers)

    # Insert each file's rows atomically and store its statement record +
    # rewards. A statement record is stored even when 0 transactions were
    # extracted, as long as the card was recognized — that is exactly the
    # case reconciliation should flag.
    total_new = 0
    duplicates_skipped = 0
    rewards_stored = 0
    statements = []
    for f, res in results:
        if interrupted:
            break
        if not res:  # None (failed)
            continue
        txns = res.get("transactions", [])
        rewards = res.get("rewards")
        card = res.get("card") or (txns[0]["card"] if txns else "")
        if txns:
            inserted, duplicates = insert_file_atomic(txns)
            total_new += inserted
            duplicates_skipped += duplicates
        statement = res.get("statement")
        if statement and card:
            try:
                if db.upsert_statement(statement):
                    statements.append(statement)
            except Exception as exc:
                logging.getLogger("spendlens.parse").error(
                    "Statement insert failed for %s: %s", Path(f).name, exc)
        if rewards and rewards.get("statement_month") and card:
            try:
                db.insert_reward_summary(card, rewards["statement_month"],
                                         rewards, Path(f).name)
                rewards_stored += 1
            except Exception as exc:
                logging.getLogger("spendlens.parse").error(
                    "Reward insert failed for %s: %s", Path(f).name, exc)

    # Optional AI suggestions for unknown merchants.
    if not interrupted:
        run_ai_suggestions()

    print_summary(results, skipped_db, skipped_files, total_new, rewards_stored,
                  duplicates_skipped=duplicates_skipped, statements=statements)

    # Clean exit (0) even on interrupt — progress was saved.
    sys.exit(0)


if __name__ == "__main__":
    main()
