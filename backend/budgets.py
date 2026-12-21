"""Category budget progress.

Progress is measured against **net spend** for the month — debits
minus refunds, cashback and reversals, with a refund matched to its
original purchase netting in that purchase's category (the same
netting as every dashboard aggregate, via ``backend.netting``).
Fees, interest and bill payments are not spend and never count
toward a budget, so a "Fees & Charges" budget would always read
zero; budget the purchase categories instead.
"""

import calendar
import re
from datetime import date

try:
    from backend import db
    from backend.netting import effective_categories
    from backend.txn_types import aggregate as aggregate_types
except ImportError:  # running from inside backend/
    import db
    from netting import effective_categories
    from txn_types import aggregate as aggregate_types

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# At/above this share of the limit (but not over it) a budget warns.
WARNING_PCT = 80.0


def validate_month(month):
    """Return ``month`` if it is a valid YYYY-MM string, else raise."""
    if not month or not _MONTH_RE.match(str(month)):
        raise ValueError(f"month must be YYYY-MM, got {month!r}")
    return str(month)


def current_month(today=None):
    today = today or date.today()
    return f"{today.year:04d}-{today.month:02d}"


def _round(value):
    return round(float(value or 0), 2)


def budget_progress(month=None, today=None):
    """Every budget with its progress for ``month`` (default: current).

    Each row: the budget fields plus ``month``, ``spent`` (net),
    ``gross_spend``, ``refunds``, ``cashback``, ``reversals``,
    ``remaining`` (negative when over), ``pct_used``, ``overspent``,
    ``over_by``, ``status`` (``ok`` / ``warning`` at >=80% /
    ``over``), ``count`` and, for the current month only,
    ``projected_spend`` (linear pace projection) with
    ``projected_over``. Rows sort most-at-risk first: over budget,
    then highest percentage used.
    """
    today = today or date.today()
    month = validate_month(month or current_month(today))
    budgets = db.list_budgets()
    if not budgets:
        return []

    all_txns = db.all_transactions()
    # Refund matching needs history before the month, so resolve
    # effective categories over everything, then slice the month.
    category_by_id, _ = effective_categories(all_txns)
    month_txns = [t for t in all_txns if (t.get("date") or "")[:7] == month]
    by_category = {}
    for t in month_txns:
        cat = category_by_id.get(t.get("id")) or "Miscellaneous"
        by_category.setdefault(cat, []).append(t)

    is_current = month == current_month(today)
    days_in_month = calendar.monthrange(int(month[:4]), int(month[5:7]))[1]

    rows = []
    for budget in budgets:
        totals = aggregate_types(by_category.get(budget["category"], []))
        spent = totals["net_spend"]
        limit = float(budget["monthly_limit"])
        pct_used = spent / limit * 100 if limit else 0.0
        overspent = spent > limit
        if overspent:
            status = "over"
        elif pct_used >= WARNING_PCT:
            status = "warning"
        else:
            status = "ok"
        projected = None
        if is_current and today.day > 0:
            projected = spent / today.day * days_in_month
        rows.append({
            **budget,
            "monthly_limit": _round(limit),
            "month": month,
            "spent": _round(spent),
            "net_spend": _round(spent),
            "gross_spend": _round(totals["gross_spend"]),
            "refunds": _round(totals["refunds"]),
            "cashback": _round(totals["cashback"]),
            "reversals": _round(totals["reversals"]),
            "remaining": _round(limit - spent),
            "pct_used": round(pct_used, 1),
            "overspent": overspent,
            "over_by": _round(max(spent - limit, 0.0)),
            "status": status,
            "count": totals["count"],
            "projected_spend": _round(projected) if projected is not None else None,
            "projected_over": bool(projected is not None and projected > limit),
        })
    rows.sort(key=lambda r: (not r["overspent"], -r["pct_used"],
                             r["category"].lower()))
    return rows


def budget_alerts(month=None, today=None):
    """Overspend/warning alerts for the Insights feed.

    Red when over budget, amber at >=80% used or projected to go
    over at the current pace. Shape matches ``/api/insights`` rows.
    """
    alerts = []
    for row in budget_progress(month=month, today=today):
        cat, spent, limit = row["category"], row["spent"], row["monthly_limit"]
        if row["overspent"]:
            alerts.append({
                "level": "red",
                "message": (
                    f"🚨 {cat} is over budget: ₹{spent:,.0f} of "
                    f"₹{limit:,.0f} ({row['pct_used']:.0f}%) this month"
                ),
                "amount": row["over_by"],
            })
        elif row["status"] == "warning":
            alerts.append({
                "level": "amber",
                "message": (
                    f"⚠️ {cat} budget is {row['pct_used']:.0f}% used: "
                    f"₹{spent:,.0f} of ₹{limit:,.0f} this month"
                ),
                "amount": row["remaining"],
            })
        elif row["projected_over"]:
            alerts.append({
                "level": "amber",
                "message": (
                    f"⚠️ {cat} is on pace to exceed its budget: "
                    f"projected ₹{row['projected_spend']:,.0f} vs "
                    f"₹{limit:,.0f} limit"
                ),
                "amount": row["projected_spend"],
            })
    return alerts
