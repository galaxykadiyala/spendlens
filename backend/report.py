"""Month-end markdown report.

Builds a self-contained markdown summary for one calendar month
(``YYYY-MM``) from the local DB: net/gross spend with credits netted
the same way as the dashboard, category and card breakdowns, top
merchants, and the latest statement per card with its payment
status. Written to ``data/reports/spendlens-YYYY-MM.md`` by default
(override with ``REPORTS_FOLDER`` or ``--out-dir``); the folder is
git-ignored, like every other piece of local data.

Run it directly or via the repo-root wrapper::

    python report.py                  # last complete month
    python report.py --month 2026-05
    python -m backend.report --month 2026-05 --stdout
"""

import argparse
import calendar
import os
import re
import sys
from collections import defaultdict
from datetime import date

try:
    from backend import categorizer, db
    from backend.netting import effective_categories
    from backend.txn_types import aggregate as aggregate_types, normalize_type
except ImportError:  # running from inside backend/
    import categorizer
    import db
    from netting import effective_categories
    from txn_types import aggregate as aggregate_types, normalize_type

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_reports_dir():
    """``REPORTS_FOLDER`` env, else ``<repo>/data/reports``."""
    return os.environ.get(
        "REPORTS_FOLDER", os.path.join(_REPO_ROOT, "data", "reports")
    )


def validate_month(month):
    """Return ``month`` if it is a valid YYYY-MM string, else raise."""
    if not month or not _MONTH_RE.match(str(month)):
        raise ValueError(f"month must be YYYY-MM, got {month!r}")
    return str(month)


def previous_month(today=None):
    """The last complete calendar month as YYYY-MM."""
    today = today or date.today()
    year, month = today.year, today.month - 1
    if month == 0:
        year, month = year - 1, 12
    return f"{year:04d}-{month:02d}"


def _shift_month(month, delta):
    year, mon = int(month[:4]), int(month[5:7])
    total = (year * 12 + (mon - 1)) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _month_label(month):
    return f"{calendar.month_name[int(month[5:7])]} {month[:4]}"


def _inr(value):
    """₹ with Indian digit grouping, rounded to the nearest rupee."""
    amount = round(float(value or 0))
    sign = "-" if amount < 0 else ""
    digits = str(abs(amount))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts + [tail])
    return f"{sign}₹{digits}"


def _cell(value):
    """Escape a value for a markdown table cell."""
    return str(value if value is not None else "—").replace("|", "\\|")


def _group_totals(transactions, key_fn):
    groups = {}
    for t in transactions:
        key = key_fn(t)
        if key is None:
            continue
        groups.setdefault(key, []).append(t)
    return {key: aggregate_types(rows) for key, rows in groups.items()}


def build_month_report(month=None, today=None):
    """Markdown report for ``month`` (default: last complete month)."""
    month = validate_month(month or previous_month(today))
    today = today or date.today()
    all_txns = db.all_transactions()
    txns = [t for t in all_txns if (t.get("date") or "")[:7] == month]
    prev = _shift_month(month, -1)
    prev_txns = [t for t in all_txns if (t.get("date") or "")[:7] == prev]

    totals = aggregate_types(txns)
    prev_totals = aggregate_types(prev_txns)
    income = db.get_monthly_income()
    # Refund-to-purchase matching needs history before the month too,
    # so resolve effective categories over everything, then slice.
    category_by_id, _ = effective_categories(all_txns)

    lines = [
        f"# SpendLens — {_month_label(month)}",
        "",
        f"Generated {today.isoformat()} · {totals['count']} transactions · "
        "amounts rounded to the nearest rupee",
        "",
        "## Summary",
        "",
        "| | Amount |",
        "|---|---:|",
        f"| Gross spend | {_inr(totals['gross_spend'])} |",
        f"| Refunds | −{_inr(totals['refunds'])} |",
        f"| Cashback | −{_inr(totals['cashback'])} |",
        f"| Reversals | −{_inr(totals['reversals'])} |",
        f"| **Net spend** | **{_inr(totals['net_spend'])}** |",
        f"| Fees | {_inr(totals['fees'])} |",
        f"| Interest | {_inr(totals['interest'])} |",
        f"| **Net cost** (net spend + fees + interest) | "
        f"**{_inr(totals['net_cost'])}** |",
        f"| Bill payments (not spend) | {_inr(totals['payments'])} |",
        f"| Unmatched credits (excluded, review) | "
        f"{_inr(totals.get('unmatched_credits', 0.0))} |",
        "",
    ]

    if prev_txns:
        change = totals["net_spend"] - prev_totals["net_spend"]
        pct = (change / prev_totals["net_spend"] * 100
               if prev_totals["net_spend"] else 0)
        direction = "up" if change > 0 else "down" if change < 0 else "flat"
        lines.append(
            f"Net spend is {direction} {_inr(abs(change))} ({abs(pct):.1f}%) "
            f"vs {_month_label(prev)} ({_inr(prev_totals['net_spend'])})."
        )
        lines.append("")
    if income:
        saved = income - totals["net_cost"]
        rate = saved / income * 100 if income else 0
        lines.append(
            f"Against monthly income of {_inr(income)}, net cost leaves "
            f"{_inr(saved)} ({rate:.1f}% savings rate)."
        )
        lines.append("")

    if not txns:
        lines += ["No transactions recorded for this month.", ""]

    # --- Categories (net, matched refunds in the purchase's category) ---
    cat_totals = _group_totals(
        txns, lambda t: category_by_id.get(t.get("id")) or "Miscellaneous")
    if cat_totals:
        lines += ["## Categories (net spend)", "",
                  "| Category | Net spend | Gross | Refunds | Share |",
                  "|---|---:|---:|---:|---:|"]
        for cat, ct in sorted(cat_totals.items(),
                              key=lambda kv: kv[1]["net_spend"], reverse=True):
            share = (ct["net_spend"] / totals["net_spend"] * 100
                     if totals["net_spend"] else 0)
            lines.append(
                f"| {_cell(cat)} | {_inr(ct['net_spend'])} | "
                f"{_inr(ct['gross_spend'])} | {_inr(ct['refunds'])} | "
                f"{share:.1f}% |"
            )
        lines.append("")

    # --- Cards ---
    card_totals = _group_totals(txns, lambda t: t.get("card") or "Unknown")
    if card_totals:
        lines += ["## Cards", "",
                  "| Card | Net spend | Gross | Refunds | Fees + interest | "
                  "Net cost | Txns |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for card, ct in sorted(card_totals.items(),
                               key=lambda kv: kv[1]["net_spend"], reverse=True):
            lines.append(
                f"| {_cell(card)} | {_inr(ct['net_spend'])} | "
                f"{_inr(ct['gross_spend'])} | {_inr(ct['refunds'])} | "
                f"{_inr(ct['fees'] + ct['interest'])} | "
                f"{_inr(ct['net_cost'])} | {ct['count']} |"
            )
        lines.append("")

    # --- Top merchants (net, normalized names, payments excluded) ---
    merchant_rows = defaultdict(list)
    for t in txns:
        if normalize_type(t) == "payment":
            continue
        name = categorizer.normalize_merchant(t.get("description") or "") \
            or "Unknown"
        merchant_rows[name].append(t)
    if merchant_rows:
        ranked = sorted(
            ((name, aggregate_types(rows)) for name, rows in merchant_rows.items()),
            key=lambda kv: kv[1]["net_spend"], reverse=True,
        )[:10]
        lines += ["## Top merchants (net spend)", "",
                  "| Merchant | Net spend | Txns |", "|---|---:|---:|"]
        for name, mt in ranked:
            lines.append(
                f"| {_cell(name)} | {_inr(mt['net_spend'])} | {mt['count']} |")
        lines.append("")

    # --- Latest statement per card + payment status ---
    latest = db.get_latest_statement_per_card(today=today)
    if latest:
        lines += ["## Latest statement per card", "",
                  "| Card | Statement | Total due | Minimum due | Due date | "
                  "Payment status | Remaining |",
                  "|---|---|---:|---:|---|---|---:|"]
        for stmt in latest:
            due = stmt.get("due_date") or "—"
            if stmt.get("is_overdue"):
                due += f" (overdue by {abs(stmt['days_until'])}d)"
            elif stmt.get("days_until") is not None:
                due += f" (in {stmt['days_until']}d)"
            remaining = stmt.get("amount_remaining")
            lines.append(
                f"| {_cell(stmt.get('card'))} | "
                f"{_cell(stmt.get('statement_month'))} | "
                f"{_inr(stmt['total_due']) if stmt.get('total_due') is not None else '—'} | "
                f"{_inr(stmt['minimum_due']) if stmt.get('minimum_due') is not None else '—'} | "
                f"{due} | {stmt.get('payment_status', 'unknown')} | "
                f"{_inr(remaining) if remaining is not None else '—'} |"
            )
        lines += [
            "",
            "Payment status is a heuristic from payment rows in parsed "
            "statements: `unknown` means no payment has been seen yet "
            "and the parsed data does not cover past the due date, so "
            "check before assuming it still needs paying.",
            "",
        ]

    return "\n".join(lines).rstrip() + "\n"


def write_month_report(month=None, out_dir=None, today=None):
    """Build the report and write it under ``out_dir``.

    Returns ``(path, markdown)``. The file is
    ``spendlens-YYYY-MM.md`` inside the reports folder.
    """
    month = validate_month(month or previous_month(today))
    markdown = build_month_report(month, today=today)
    folder = out_dir or default_reports_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"spendlens-{month}.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(markdown)
    return path, markdown


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Write a SpendLens month-end markdown report")
    ap.add_argument("--month", default=None, metavar="YYYY-MM",
                    help="Month to report on (default: last complete month)")
    ap.add_argument("--out-dir", default=None,
                    help="Reports folder (default: data/reports, or "
                         "$REPORTS_FOLDER)")
    ap.add_argument("--stdout", action="store_true",
                    help="Print the report instead of writing a file")
    args = ap.parse_args(argv)
    try:
        month = validate_month(args.month or previous_month())
    except ValueError as exc:
        ap.error(str(exc))
    db.init_db()
    if args.stdout:
        sys.stdout.write(build_month_report(month))
    else:
        path, _ = write_month_report(month, out_dir=args.out_dir)
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
