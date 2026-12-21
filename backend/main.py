"""SpendLens FastAPI backend — all routes in one module.

Reads transactions from the local SQLite DB and serves aggregates for the
dashboard. No network calls, no telemetry. CORS is opened for the Vite dev
server at http://localhost:5173.

Production mode (``SPENDLENS_SERVE_FRONTEND=1``, set by ``run.sh``) also
serves the built frontend from ``frontend/dist`` on the same port, with an
SPA fallback for client-side routes. Without that flag nothing changes:
the Vite dev server serves the frontend and proxies ``/api`` here.
"""

import os
import io
import re
import csv
import json
import sys
from datetime import date, datetime, timezone
from statistics import median

if sys.version_info < (3, 11):
    raise RuntimeError(
        f"SpendLens needs Python 3.11 or newer (you have "
        f"{sys.version_info.major}.{sys.version_info.minor}). "
        "Create the venv with a newer python3, e.g. `python3.11 -m venv venv`."
    )
from functools import wraps
from typing import List, Optional
from collections import defaultdict, OrderedDict

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

try:
    from backend import db, parser, categorizer, emi, report
    from backend import budgets as budget_service
    from backend.netting import effective_categories as _netting_effective_categories
    from backend.txn_types import (
        aggregate as aggregate_types,
        empty_totals,
        add_to_totals,
        normalize_type,
        spend_contribution,
    )
except ImportError:  # running from inside backend/
    import db
    import parser
    import categorizer
    import emi
    import report
    import budgets as budget_service
    from netting import effective_categories as _netting_effective_categories
    from txn_types import (
        aggregate as aggregate_types,
        empty_totals,
        add_to_totals,
        normalize_type,
        spend_contribution,
    )

app = FastAPI(title="SpendLens API", version="1.0")

# Bump whenever categorisation / typing / aggregation rules change in
# a way that moves figures, so a screenshot can be tied to the rules
# that produced it. Surfaced in /api/summary as ``rules_version``.
RULES_VERSION = "2026-12-21.1"

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup():
    db.init_db()


def _int_or(value, default):
    """Endpoint functions are also called directly in tests, where a
    ``Query(...)`` default arrives unresolved; fall back then."""
    return value if isinstance(value, int) else default


def _cached(name):
    """Cache a GET payload per data version + day (see db.cached_payload).

    Aggregate endpoints recompute over the full transaction set; the
    payload only changes when the data does (trigger-bumped version) or
    the calendar day rolls (due-soon / waiver / current-month fields).
    """
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            key = (name, date.today().isoformat(), args,
                   tuple(sorted(kwargs.items())))
            return db.cached_payload(key, lambda: fn(*args, **kwargs))
        return wrapper
    return decorator


# --------------------------------------------------------------------------- #
# Aggregation helpers
# --------------------------------------------------------------------------- #
def _month_of(date_str):
    """YYYY-MM from an ISO date string (or None)."""
    return date_str[:7] if date_str and len(date_str) >= 7 else None


def _sorted_months(transactions):
    return sorted({_month_of(t["date"]) for t in transactions if _month_of(t["date"])})


def _calendar_months(months):
    """Every calendar month from first to last, including empty months."""
    if not months:
        return []
    start = int(months[0][:4]) * 12 + int(months[0][5:7]) - 1
    end = int(months[-1][:4]) * 12 + int(months[-1][5:7]) - 1
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(start, end + 1)]


def _month_stats(transactions, today=None):
    """Average/median monthly net spend over complete calendar months.

    The divisor is the actual calendar-month count in range (empty
    months count as zero), and a partial current month is excluded
    from both numerator and divisor.
    """
    months = _calendar_months(_sorted_months(transactions))
    today = today or date.today()
    current = today.strftime("%Y-%m")
    # Last day check without calendar import gymnastics.
    tomorrow = date.fromordinal(today.toordinal() + 1)
    partial_month = current if months and months[-1] == current and tomorrow.month == today.month else None
    complete = [m for m in months if m != partial_month]
    totals = {m: {"net_spend": 0.0, "gross_spend": 0.0, "net_cost": 0.0}
              for m in months}
    grouped = _group_totals(
        transactions, lambda t: _month_of(t.get("date")))
    for month, values in grouped.items():
        if month in totals:
            totals[month] = values
    def stats(key):
        values = [totals[m][key] for m in complete]
        return {
            "average": sum(values) / len(values) if values else 0.0,
            "median": median(values) if values else 0.0,
        }
    return {
        "months": months,
        "complete_months": complete,
        "partial_month": partial_month,
        "net": stats("net_spend"),
        "gross": stats("gross_spend"),
        "net_cost": stats("net_cost"),
    }


def _round(x, n=2):
    try:
        return round(float(x), n)
    except (TypeError, ValueError):
        return 0.0


def _round_inr(x):
    """Round to the nearest rupee, halves up — matching the frontend's
    Math.round so a headline reconciles with the rows beneath it."""
    import math
    try:
        return float(math.floor(float(x) + 0.5))
    except (TypeError, ValueError):
        return 0.0


def _headline_totals(transactions):
    """Headline totals as the sum of per-card totals rounded to rupees.

    The Cards page shows each card rounded to the nearest rupee and
    sums those; the Overview headline must be that same sum, not the
    paise-exact total rounded once (the two can differ by a rupee).
    """
    grouped = _group_totals(
        transactions, lambda t: t.get("card") or "Unknown")
    return {
        field: sum(_round_inr(ct[field]) for ct in grouped.values())
        for field in ("net_spend", "gross_spend", "net_cost")
    }


def _known_card_names(transactions):
    """Every card the app knows about, for counts and listings.

    Union of transaction cards, statement cards (a statement may exist
    with no parsed transactions) and non-archived cards-table rows,
    minus archived cards. Overview's card_count and the Cards page
    both derive from this set so they always agree.
    """
    names = {t["card"].strip() for t in transactions
             if t.get("card") and t["card"].strip()}
    names |= {st["card"].strip() for st in db.get_statements()
              if st.get("card") and st["card"].strip()}
    archived = set()
    for card in db.list_cards(include_archived=True):
        if card.get("archived"):
            archived.add(card["name"])
        else:
            names.add(card["name"])
    return sorted(names - archived)


def _category_month_totals(transactions):
    """Return {effective category: {month: net spend}} (refunds netted)."""
    category_by_id, _ = _effective_categories(transactions)
    out = defaultdict(lambda: defaultdict(float))
    for t in transactions:
        cat = category_by_id.get(t.get("id")) or t.get("category") or "Miscellaneous"
        m = _month_of(t["date"])
        if m:
            out[cat][m] += spend_contribution(t)
    return out

def _rounded_totals(totals):
    return {k: (_round(v) if isinstance(v, float) else v)
            for k, v in totals.items()}


def _effective_categories(transactions):
    """Map transaction id -> category used for netting.

    Delegates to backend.netting so the API, month-end report and
    budget progress all net matched refunds identically. Returns
    (category_by_id, matched_refund_ids).
    """
    return _netting_effective_categories(transactions)

def _group_totals(transactions, key_fn):
    """{key: typed totals} grouping rows by key_fn(txn)."""
    groups = {}
    for t in transactions:
        key = key_fn(t)
        if key is None:
            continue
        if key not in groups:
            groups[key] = empty_totals()
        add_to_totals(groups[key], t)
    return groups


def _refunds_by(transactions, key_fn):
    out = defaultdict(float)
    for t in transactions:
        if normalize_type(t) == "refund":
            key = key_fn(t)
            if key is not None:
                out[key] += abs(t.get("amount") or 0)
    return {k: _round(v) for k, v in sorted(out.items(), key=lambda kv: str(kv[0]))}




def _credit_audit_by_month(transactions):
    """Per month: refunds netted vs payments/unmatched excluded."""
    out = {}
    for t in transactions:
        month = _month_of(t.get("date"))
        if not month:
            continue
        row = out.setdefault(month, {
            "refunds_netted": 0.0, "payments_excluded": 0.0,
            "unmatched_credits": 0.0, "unmatched_credit_count": 0,
            "duplicate_credits": 0.0, "duplicate_credit_count": 0,
        })
        amount = abs(t.get("amount") or 0)
        txn_type = normalize_type(t)
        if txn_type == "refund":
            row["refunds_netted"] += amount
        elif txn_type == "payment":
            row["payments_excluded"] += amount
        elif txn_type == "unmatched_credit":
            row["unmatched_credits"] += amount
            row["unmatched_credit_count"] += 1
        elif txn_type == "duplicate_credit":
            row["duplicate_credits"] += amount
            row["duplicate_credit_count"] += 1
    return {
        month: {k: (_round(v) if isinstance(v, float) else v)
                for k, v in row.items()}
        for month, row in sorted(out.items())
    }


def _rent_warnings(transactions, category_by_id):
    """Flag months with multiple Rent debits; never auto-delete either."""
    by_month = defaultdict(list)
    for t in transactions:
        if (normalize_type(t) == "debit"
                and category_by_id.get(t.get("id")) == "Rent"):
            month = _month_of(t.get("date"))
            if month:
                by_month[month].append(abs(t.get("amount") or 0))
    return [
        {"month": month, "count": len(amounts),
         "total": _round(sum(amounts)),
         "message": f"{len(amounts)} rent payments in {month}; "
                    "check for a duplicate or overlap."}
        for month, amounts in sorted(by_month.items()) if len(amounts) > 1
    ]



def _detected_subscriptions(transactions):
    """Recurring same-merchant debits that look like subscriptions.

    One computation shared by /api/summary (count + list) and
    /api/insights (messages), so the two can never disagree about
    how many subscriptions there are. A merchant qualifies when it
    appears in at least 3 distinct months with monthly totals within
    ±10% of their average.
    """
    merchant_months = defaultdict(list)
    for t in transactions:
        if normalize_type(t) != "debit":
            continue
        name = (t.get("description") or "").strip().lower()
        m = _month_of(t["date"])
        if name and m:
            merchant_months[name].append((m, t.get("amount") or 0))
    found = []
    for name, entries in merchant_months.items():
        by_month = defaultdict(float)
        for m, amt in entries:
            by_month[m] += amt
        if len(by_month) >= 3:
            amounts = list(by_month.values())
            avg = sum(amounts) / len(amounts)
            if avg > 0 and all(abs(a - avg) <= 0.10 * avg for a in amounts):
                found.append({
                    "name": name,
                    "months": len(by_month),
                    "monthly_amount": _round(avg),
                })
    found.sort(key=lambda x: x["name"])
    return found


def _monthly_rows(transactions):
    """Per month+category typed totals; ``total`` is net spend.

    Shared by /api/monthly and embedded in /api/summary so the
    Overview banner, KPIs, chart and table all read one payload
    computed in one pass, instead of reconciling two endpoints.
    """
    category_by_id, _ = _effective_categories(transactions)
    grouped = _group_totals(
        transactions,
        lambda t: (_month_of(t.get("date")),
                   category_by_id.get(t.get("id")) or "Miscellaneous")
        if _month_of(t.get("date")) else None,
    )
    unmatched = defaultdict(float)
    for t in transactions:
        if normalize_type(t) == "unmatched_credit":
            key = (_month_of(t.get("date")),
                   category_by_id.get(t.get("id")) or "Refunds")
            unmatched[key] += abs(t.get("amount") or 0)
    out = []
    for (month, cat), cat_totals in grouped.items():
        out.append({
            "month": month,
            "category": cat,
            "total": _round(cat_totals["net_spend"]),
            "net_spend": _round(cat_totals["net_spend"]),
            "gross_spend": _round(cat_totals["gross_spend"]),
            "refunds": _round(cat_totals["refunds"]),
            "cashback": _round(cat_totals["cashback"]),
            "reversals": _round(cat_totals["reversals"]),
            "credits": _round(cat_totals["credits"]),
            "fees": _round(cat_totals["fees"]),
            "interest": _round(cat_totals["interest"]),
            "payments": _round(cat_totals["payments"]),
            "unmatched_credits": _round(cat_totals.get("unmatched_credits", 0.0)),
            "net_cost": _round(cat_totals["net_cost"]),
            "refund_unmatched": _round(unmatched.get((month, cat), 0.0)),
            "count": cat_totals["count"],
        })
    out.sort(key=lambda r: (r["month"], r["category"]))
    return out


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@app.get("/api/summary")
@_cached("summary")
def get_summary():
    txns = db.all_transactions()
    income = db.get_monthly_income()
    totals = aggregate_types(txns)
    total = totals["net_spend"]
    month_stats = _month_stats(txns)
    months = month_stats["months"]
    num_months = len(months)
    avg_months = len(month_stats["complete_months"]) or 1
    monthly_avg = month_stats["net"]["average"]
    cards = _known_card_names(txns)
    headline = _headline_totals(txns)
    category_by_id, matched_refunds = _effective_categories(txns)

    # Savings rate over the observed period: income vs net cost of cards.
    total_income = income * avg_months
    savings_rate = ((income - monthly_avg) / income * 100) if income else 0

    dates = sorted(t["date"] for t in txns if t.get("date"))
    # Freshness stamp: the newest parse time or transaction date in
    # the data behind every figure below.
    stamps = [t.get("parsed_at") for t in txns if t.get("parsed_at")]
    stamps += dates[-1:] if dates else []
    subscriptions = _detected_subscriptions(txns)
    return {
        "data_as_of": max(stamps) if stamps else None,
        "rules_version": RULES_VERSION,
        "monthly_rows": _monthly_rows(txns),
        "subscriptions": subscriptions,
        "subscriptions_count": len(subscriptions),
        # Headline is NET spend: debits - refunds - cashback - reversals,
        # summed from per-card totals rounded to rupees (see
        # _headline_totals) so Overview and Cards reconcile exactly.
        "total_spend": headline["net_spend"],
        "net_spend": headline["net_spend"],
        "gross_spend": headline["gross_spend"],
        "refunds_total": _round(totals["refunds"]),
        "cashback_total": _round(totals["cashback"]),
        "reversals_total": _round(totals["reversals"]),
        "credits_total": _round(totals["credits"]),
        "fees_total": _round(totals["fees"]),
        "interest_total": _round(totals["interest"]),
        "payments_total": _round(totals["payments"]),
        "unmatched_credits_total": _round(totals.get("unmatched_credits", 0.0)),
        "unmatched_credit_count": totals.get("unmatched_credit_count", 0),
        "unmatched_credits": [
            {
                "id": t.get("id"), "date": t.get("date"),
                "description": t.get("description"),
                "amount": _round(abs(t.get("amount") or 0)),
                "card": t.get("card"),
            }
            for t in sorted(
                (t for t in txns
                 if normalize_type(t) == "unmatched_credit"),
                key=lambda t: abs(t.get("amount") or 0), reverse=True)[:20]
        ],
        "credit_audit_by_month": _credit_audit_by_month(txns),
        "net_cost": headline["net_cost"],
        "breakdown": _rounded_totals(totals),
        "refunds_by_month": _refunds_by(txns, lambda t: _month_of(t.get("date"))),
        "refunds_by_card": _refunds_by(txns, lambda t: t.get("card") or "Unknown"),
        "refunds_by_category": _refunds_by(
            txns, lambda t: category_by_id.get(t.get("id")) or "Refunds"),
        "matched_refund_count": len(matched_refunds),
        "monthly_avg": _round(monthly_avg),
        "monthly_avg_gross": _round(month_stats["gross"]["average"]),
        "monthly_avg_net_cost": _round(month_stats["net_cost"]["average"]),
        "monthly_median": _round(month_stats["net"]["median"]),
        "monthly_median_gross": _round(month_stats["gross"]["median"]),
        "monthly_median_net_cost": _round(month_stats["net_cost"]["median"]),
        "avg_month_count": len(month_stats["complete_months"]),
        "partial_month": month_stats["partial_month"],
        "duplicate_credits_total": _round(totals.get("duplicate_credits", 0.0)),
        "duplicate_credit_count": totals.get("duplicate_credit_count", 0),
        "savings_rate": _round(savings_rate, 1),
        "monthly_income": _round(income),
        "card_count": len(cards),
        "cards": cards,
        "transaction_count": len(txns),
        "num_months": num_months,
        "date_range": {
            "start": dates[0] if dates else None,
            "end": dates[-1] if dates else None,
        },
        "months": months,
        "rent_warnings": _rent_warnings(txns, category_by_id),
        "due_soon": db.get_due_soon(),
    }


@app.get("/api/transactions")
def get_transactions(
    card: str = Query(None),
    category: str = Query(None),
    month: str = Query(None),
    q: str = Query(None),
    min_amount: float = Query(None),
    max_amount: float = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=1000),
    sort: str = Query("date"),
    dir: str = Query("DESC"),
    excluded: int = Query(None),
    txn_type: str = Query(None),
):
    offset = (page - 1) * per_page
    # When the client doesn't specify `excluded`, this list route shows all rows
    # (the page renders excluded ones greyed out); an explicit excluded=0/1 filters.
    # Category filtering uses the effective (read-time) category, so a
    # hospital row stored as Groceries is found under Medical.
    annotated_rows = db.all_transactions(include_excluded=True)
    annotated = {t.get("id"): t for t in annotated_rows}
    category_by_id, _ = _effective_categories(annotated_rows)
    if category:
        rows, _ = db.query_transactions(
            card=card, month=month, q=q,
            min_amount=min_amount, max_amount=max_amount,
            order_by=sort, order_dir=dir,
            excluded=excluded, include_excluded=(excluded is None),
            txn_type=txn_type,
        )
        rows = [r for r in rows
                if category_by_id.get(r.get("id")) == category]
        total = len(rows)
        rows = rows[offset:offset + per_page]
    else:
        rows, total = db.query_transactions(
            card=card, month=month, q=q,
            min_amount=min_amount, max_amount=max_amount,
            limit=per_page, offset=offset, order_by=sort, order_dir=dir,
            excluded=excluded, include_excluded=(excluded is None),
            txn_type=txn_type,
        )
    for row in rows:
        row["effective_category"] = category_by_id.get(
            row.get("id")) or row.get("category") or "Miscellaneous"
        full = annotated.get(row.get("id"), row)
        row["effective_txn_type"] = full.get("effective_txn_type")
        row["refund_matched"] = bool(full.get("refund_matched"))
        row["user_action"] = full.get("user_action")
        row["user_refund_pair"] = bool(full.get("user_refund_pair"))
        row["txn_type"] = normalize_type(full)
        row["is_credit"] = row["txn_type"] in (
            "refund", "cashback", "reversal", "payment", "unmatched_credit",
            "duplicate_credit")
        row["signed_amount"] = _round(spend_contribution(full))
    return {
        "transactions": rows,
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": (total + per_page - 1) // per_page if per_page else 1,
    }


class ExcludeBody(BaseModel):
    excluded: bool = True


@app.post("/api/transactions/{txn_id}/exclude")
def post_exclude(txn_id: int, body: ExcludeBody):
    """Exclude/include a transaction from all dashboard aggregates."""
    n = db.toggle_excluded(txn_id, body.excluded)
    if n == 0:
        raise HTTPException(status_code=404, detail="transaction not found")
    return {"ok": True, "id": txn_id, "excluded": body.excluded}


class RefundPairBody(BaseModel):
    enabled: bool = True


@app.post("/api/transactions/{txn_id}/refund-pair")
def post_refund_pair(txn_id: int, body: RefundPairBody):
    """User-confirmed refund pair: credit nets against spend, persistently."""
    result = db.set_refund_pair(txn_id, body.enabled)
    if result is None:
        raise HTTPException(status_code=404, detail="transaction not found")
    return {"ok": True, **result}


@app.post("/api/transactions/auto-exclude-refunds")
def post_auto_exclude_refunds():
    """Count refunds matched to original purchases (category netting).

    Rows are not excluded: refunds already net against spend by type.
    """
    pairs = db.auto_match_refunds()
    return {"ok": True, "pairs_found": pairs, "matched_refunds": pairs,
            "excluded": 0}


@app.get("/api/categories")
@_cached("categories")
def get_categories():
    txns = db.all_transactions()
    income = db.get_monthly_income()
    totals = aggregate_types(txns)
    total_net = totals["net_spend"]
    months = _sorted_months(txns)
    last_month = months[-1] if months else None
    prev_month = months[-2] if len(months) >= 2 else None
    category_by_id, matched_refunds = _effective_categories(txns)

    cat_month = _category_month_totals(txns)
    grouped = _group_totals(
        txns, lambda t: category_by_id.get(t.get("id")) or "Miscellaneous")
    unmatched_refunds = defaultdict(float)
    for t in txns:
        if normalize_type(t) == "unmatched_credit":
            unmatched_refunds[category_by_id.get(t.get("id")) or "Refunds"] += abs(t.get("amount") or 0)

    result = []
    for cat, cat_totals in sorted(
            grouped.items(), key=lambda kv: kv[1]["net_spend"], reverse=True):
        mom = None
        if last_month and prev_month:
            cur = cat_month[cat].get(last_month, 0)
            prev = cat_month[cat].get(prev_month, 0)
            if prev > 0:
                mom = (cur - prev) / prev * 100
            elif cur > 0:
                mom = 100.0
            else:
                mom = 0.0
        result.append({
            "category": cat,
            # total = net spend in the category (refunds netted).
            "total": _round(cat_totals["net_spend"]),
            "net_spend": _round(cat_totals["net_spend"]),
            "gross_spend": _round(cat_totals["gross_spend"]),
            "refunds": _round(cat_totals["refunds"]),
            "cashback": _round(cat_totals["cashback"]),
            "reversals": _round(cat_totals["reversals"]),
            "credits": _round(cat_totals["credits"]),
            "fees": _round(cat_totals["fees"]),
            "interest": _round(cat_totals["interest"]),
            "payments": _round(cat_totals["payments"]),
            "unmatched_credits": _round(cat_totals.get("unmatched_credits", 0.0)),
            "net_cost": _round(cat_totals["net_cost"]),
            "refund_unmatched": _round(unmatched_refunds.get(cat, 0.0)),
            "count": cat_totals["count"],
            "pct_of_total": _round(cat_totals["net_spend"] / total_net * 100, 1) if total_net > 0 else 0,
            "pct_of_income": _round(cat_totals["net_spend"] / (income * (len(months) or 1)) * 100, 1) if income else 0,
            "mom_change": _round(mom, 1) if mom is not None else None,
        })
    return result


@app.get("/api/monthly")
@_cached("monthly")
def get_monthly():
    """Per month+category typed totals; ``total`` is net spend."""
    return _monthly_rows(db.all_transactions())

@app.get("/api/merchants")
@_cached("merchants")
def get_merchants(limit: int = Query(20, ge=1, le=200)):
    """Top merchants by net spend, grouped by normalized name so gateway/
    city variants count as one merchant and refunds net against it."""
    txns = db.all_transactions()
    category_by_id, _ = _effective_categories(txns)
    agg = {}
    for t in txns:
        if normalize_type(t) == "payment":
            continue
        name = categorizer.normalize_merchant(t.get("description") or "") or "Unknown"
        a = agg.setdefault(name, {
            "totals": empty_totals(),
            "categories": defaultdict(int),
            "last_seen": None,
        })
        add_to_totals(a["totals"], t)
        a["categories"][category_by_id.get(t.get("id")) or "Miscellaneous"] += 1
        d = t.get("date")
        if d and (a["last_seen"] is None or d > a["last_seen"]):
            a["last_seen"] = d
    ranked = sorted(
        agg.items(), key=lambda kv: kv[1]["totals"]["net_spend"],
        reverse=True)[:_int_or(limit, 20)]
    return [
        {
            "merchant": name,
            "category": max(a["categories"].items(), key=lambda kv: kv[1])[0],
            "total": _round(a["totals"]["net_spend"]),
            "net_spend": _round(a["totals"]["net_spend"]),
            "gross_spend": _round(a["totals"]["gross_spend"]),
            "refunds": _round(a["totals"]["refunds"]),
            "cashback": _round(a["totals"]["cashback"]),
            "reversals": _round(a["totals"]["reversals"]),
            "fees": _round(a["totals"]["fees"]),
            "interest": _round(a["totals"]["interest"]),
            "net_cost": _round(a["totals"]["net_cost"]),
            "count": a["totals"]["count"],
            "last_seen": a["last_seen"],
        }
        for name, a in ranked
    ]


@app.get("/api/statements")
def get_statements(card: str = Query(None),
                   limit: int = Query(None, ge=1, le=1000),
                   offset: int = Query(0, ge=0)):
    """Statement records, newest due date first.

    Each row carries its reconciliation ``status`` plus the
    payment-status heuristic fields (``payment_status``:
    paid/partial/unpaid/unknown, ``amount_paid``,
    ``amount_remaining``, ``days_until``, ``is_overdue``).
    """
    return db.get_statements_with_payment_status(
        card=card, limit=_int_or(limit, None), offset=_int_or(offset, 0))


@app.get("/api/statements/latest")
def get_latest_statements():
    """Latest statement per card (total/minimum due, due date, payment
    status), soonest due date first — the Statements view payload."""
    return db.get_latest_statement_per_card()


@app.get("/api/reports/monthly")
def get_monthly_report(month: str = Query(None)):
    """Month-end markdown report (default: last complete month)."""
    try:
        resolved = report.validate_month(month or report.previous_month())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return PlainTextResponse(
        report.build_month_report(resolved),
        media_type="text/markdown",
        headers={
            "Content-Disposition":
                f"attachment; filename=spendlens-{resolved}.md",
        },
    )


@app.post("/api/reports/monthly")
def post_monthly_report(month: str = Query(None)):
    """Generate the month-end report and write it to data/reports/."""
    try:
        resolved = report.validate_month(month or report.previous_month())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    path, markdown = report.write_month_report(resolved)
    return {"ok": True, "month": resolved, "path": path, "markdown": markdown}


@app.get("/api/cards")
@_cached("cards")
def get_cards():
    """Card entities enriched with netted spend, waiver progress and points.

    Backward compatible aggregate shape (``card``/``total``/``pct``/
    ``categories``) with totals net of refunds/cashback/reversals and
    gross/refund/fee breakdowns; entity fields are additive. Cards are
    seeded from distinct transaction card names.
    """
    txns = db.all_transactions()
    totals = aggregate_types(txns)
    total_net = totals["net_spend"]
    category_by_id, _ = _effective_categories(txns)
    grouped = _group_totals(txns, lambda t: t.get("card") or "Unknown")
    # Masked card identity: last 4 digits only, when statements carried a
    # card number. Never expose more of the number than that.
    last4_by_card = {}
    for t in txns:
        digits = re.sub(r"\D", "", str(t.get("card_number") or ""))
        if len(digits) >= 4:
            last4_by_card[t.get("card") or "Unknown"] = digits[-4:]
    txns_by_card = defaultdict(list)
    for t in txns:
        txns_by_card[t.get("card") or "Unknown"].append(t)
    result = []
    seen = set()
    archived = {c["name"] for c in db.list_cards(include_archived=True)
                if c.get("archived")}
    for c in db.list_cards():
        name = c["name"]
        seen.add(name)
        entry = dict(c)
        entry["card"] = name
        entry["last4"] = last4_by_card.get(name)
        ct = grouped.get(name)
        if ct is not None:
            card_txns = txns_by_card.get(name, [])
            cat_grouped = _group_totals(
                card_txns,
                lambda t: category_by_id.get(t.get("id")) or "Miscellaneous")
            entry["categories"] = [
                {"category": cat, "total": _round(v["net_spend"]),
                 "net_spend": _round(v["net_spend"]),
                 "gross_spend": _round(v["gross_spend"]),
                 "refunds": _round(v["refunds"]),
                 "net_cost": _round(v["net_cost"])}
                for cat, v in sorted(cat_grouped.items(),
                                     key=lambda kv: kv[1]["net_spend"],
                                     reverse=True)
            ]
            for field in ("net_spend", "gross_spend", "refunds", "cashback",
                          "reversals", "credits", "fees", "interest",
                          "payments", "unmatched_credits", "net_cost"):
                entry[field] = _round(ct[field])
            entry["total"] = entry["net_spend"]
            entry["total_spend"] = entry["net_spend"]
            entry["count"] = ct["count"]
            entry["pct"] = (_round(ct["net_spend"] / total_net * 100, 1)
                            if total_net > 0 else 0)
        else:
            entry["total"] = _round(c["total_spend"])
            entry["pct"] = 0
        result.append(entry)
    # Transaction cards with no entity row (should be seeded, but be
    # safe). Archived cards stay hidden even though their transactions
    # remain, matching the summary card count.
    for card, ct in grouped.items():
        if card not in seen and card not in archived:
            result.append({
                "card": card, "name": card,
                "last4": last4_by_card.get(card),
                "total": _round(ct["net_spend"]),
                "net_spend": _round(ct["net_spend"]),
                "gross_spend": _round(ct["gross_spend"]),
                "refunds": _round(ct["refunds"]),
                "cashback": _round(ct["cashback"]),
                "fees": _round(ct["fees"]),
                "interest": _round(ct["interest"]),
                "net_cost": _round(ct["net_cost"]),
                "count": ct["count"],
                "pct": (_round(ct["net_spend"] / total_net * 100, 1)
                        if total_net > 0 else 0),
                "categories": [],
            })
    for name in _known_card_names(txns):
        if name not in seen and name not in grouped:
            result.append({
                "card": name, "name": name, "last4": None,
                "total": 0.0, "net_spend": 0.0, "gross_spend": 0.0,
                "refunds": 0.0, "cashback": 0.0, "fees": 0.0,
                "interest": 0.0, "net_cost": 0.0, "count": 0,
                "pct": 0, "categories": [],
            })
    result.sort(key=lambda e: e.get("net_spend", e.get("total", 0)),
                reverse=True)
    return result


@app.get("/api/emi")
@_cached("emi")
def get_emi():
    """Derived EMI plans: schedule, monthly outflow and remaining estimate.

    Computed from stored transactions on each request (no separate table),
    so exclusions apply immediately. Possible original-purchase + EMI
    double counts are flagged per plan, never silently excluded.
    """
    return emi.build_emi_plans(db.all_transactions(),
                               reviews=db.get_emi_reviews())


class EmiReviewBody(BaseModel):
    plan_id: str
    decision: str  # "confirmed" | "dismissed"


@app.post("/api/emi/review")
def review_emi(body: EmiReviewBody):
    """Persist a confirm/dismiss decision on a possible EMI plan."""
    if body.decision not in ("confirmed", "dismissed"):
        raise HTTPException(status_code=422,
                            detail="decision must be confirmed or dismissed")
    db.save_emi_review(body.plan_id, body.decision)
    return {"plan_id": body.plan_id, "decision": body.decision}


class RewardRateBody(BaseModel):
    category: str = ""
    rate_per_100: float


class CardBody(BaseModel):
    name: Optional[str] = None
    credit_limit: Optional[float] = None
    annual_fee: Optional[float] = None
    fee_waiver_threshold: Optional[float] = None
    fee_waiver_period_months: Optional[int] = None
    points_balance: Optional[int] = None
    points_expiry: Optional[str] = None
    point_value_inr: Optional[float] = None
    cash_value_inr: Optional[float] = None
    best_redemption: Optional[str] = None
    reward_rates: Optional[List[RewardRateBody]] = None


def _card_payload(body):
    """Validate a CardBody and return a plain dict of the fields actually set
    (explicit nulls clear a value; omitted fields are left alone)."""
    try:
        data = body.model_dump(exclude_unset=True)
    except AttributeError:  # pydantic v1
        data = body.dict(exclude_unset=True)
    if "name" in data and not str(data["name"] or "").strip():
        raise HTTPException(status_code=400, detail="name must not be empty")
    for field in ("credit_limit", "annual_fee", "fee_waiver_threshold",
                  "points_balance"):
        value = data.get(field)
        if value is not None and value < 0:
            raise HTTPException(status_code=400,
                                detail=f"{field} must be >= 0")
    period = data.get("fee_waiver_period_months")
    if period is not None and not (1 <= period <= 36):
        raise HTTPException(status_code=400,
                            detail="fee_waiver_period_months must be 1-36")
    expiry = data.get("points_expiry")
    if expiry:
        from datetime import date as _date
        try:
            _date.fromisoformat(str(expiry)[:10])
        except ValueError:
            raise HTTPException(status_code=400,
                                detail="points_expiry must be YYYY-MM-DD")
        data["points_expiry"] = str(expiry)[:10]
    for rate in data.get("reward_rates") or []:
        if rate.get("rate_per_100") is None or rate["rate_per_100"] < 0:
            raise HTTPException(status_code=400,
                                detail="rate_per_100 must be >= 0")
    return data


@app.post("/api/cards", status_code=201)
def post_card(body: CardBody):
    """Create a card entity (restores an archived card of the same name)."""
    data = _card_payload(body)
    if not data.get("name"):
        raise HTTPException(status_code=400, detail="name is required")
    try:
        return db.create_card(data)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.get("/api/cards/{card_id}")
def get_card(card_id: int):
    card = db.get_card(card_id)
    if card is None or card.get("archived"):
        raise HTTPException(status_code=404, detail="card not found")
    return card


@app.put("/api/cards/{card_id}")
def put_card(card_id: int, body: CardBody):
    """Partial update; renaming carries transaction/reward history along."""
    data = _card_payload(body)
    try:
        card = db.update_card(card_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if card is None:
        raise HTTPException(status_code=404, detail="card not found")
    return card


@app.delete("/api/cards/{card_id}")
def delete_card(card_id: int):
    """Archive the card entity. Transactions and rewards are untouched, and
    re-creating a card with the same name restores its configuration."""
    if not db.delete_card(card_id):
        raise HTTPException(status_code=404, detail="card not found")
    return {"ok": True, "id": card_id, "archived": True}


@app.get("/api/insights")
@_cached("insights")
def get_insights():
    txns = db.all_transactions()
    income = db.get_monthly_income()
    # Budget overspend/warning alerts for the current month lead the
    # feed; they exist even before any transaction this month.
    insights = budget_service.budget_alerts()
    if not txns:
        return insights

    totals = aggregate_types(txns)
    total = totals["net_spend"] or 1
    months = _sorted_months(txns)
    cat_month = _category_month_totals(txns)
    cat_total = {cat: sum(mt.values()) for cat, mt in cat_month.items()}

    # Rule 1: any category > 30% of total spend.
    for cat, ctotal in cat_total.items():
        pct = ctotal / total * 100
        if pct > 30:
            insights.append({
                "level": "red",
                "message": f"⚠️ {cat} is {pct:.0f}% of total spend",
                "amount": _round(ctotal),
            })

    # Rule 2: grocery apps count > 2.
    GROCERY_APPS = ["zepto", "blinkit", "bigbasket", "jiomart", "milkbasket",
                    "freshtohome", "fresh to home", "firstclub"]
    used = set()
    for t in txns:
        if normalize_type(t) != "debit":
            continue
        d = (t.get("description") or "").lower()
        for app in GROCERY_APPS:
            if app in d:
                used.add(app)
    if len(used) > 2:
        insights.append({
            "level": "amber",
            "message": f"💡 You use {len(used)} grocery apps — consolidating could reduce fees",
            "amount": None,
        })

    # Rule 3: recurring same-merchant ±10% appearing monthly >= 3
    # times -> subscription. Same helper /api/summary counts with.
    for sub in _detected_subscriptions(txns):
        insights.append({
            "level": "amber",
            "message": f"🔁 Detected subscription: '{sub['name']}' recurring {sub['months']} months (~₹{sub['monthly_amount']:,.0f}/mo)",
            "amount": sub["monthly_amount"],
        })

    # Rule 4: medical transactions > 5000 -> likely one-time.
    for t in txns:
        if normalize_type(t) == "debit" and (t.get("category") == "Medical") and (t.get("amount") or 0) > 5000:
            insights.append({
                "level": "amber",
                "message": f"🏥 Large medical spend of ₹{t['amount']:,.0f} on {t['date']} — likely one-time",
                "amount": _round(t["amount"]),
            })

    # Rule 5: any month net cost > monthly income -> overspent.
    month_groups = _group_totals(txns, lambda t: _month_of(t.get("date")))
    month_totals = {m: v["net_cost"] for m, v in month_groups.items()}
    for m, mt in sorted(month_totals.items()):
        if income and mt > income:
            insights.append({
                "level": "red",
                "message": f"🚨 You overspent in {m}",
                "amount": _round(mt),
            })

    # Rule 6: category with highest MoM increase (latest vs previous month).
    if len(months) >= 2:
        last_m, prev_m = months[-1], months[-2]
        best = None
        for cat, mt in cat_month.items():
            cur = mt.get(last_m, 0)
            prev = mt.get(prev_m, 0)
            if prev > 0:
                change = (cur - prev) / prev * 100
                if change > 0 and (best is None or change > best[1]):
                    best = (cat, change, cur)
        if best:
            insights.append({
                "level": "amber",
                "message": f"{best[0]} spend jumped {best[1]:.0f}% vs last month",
                "amount": _round(best[2]),
            })

    # Rule 7: savings rate > 40% -> green.
    num_months = len(months) or 1
    total_income = income * num_months
    if total_income:
        savings_rate = (total_income - totals["net_cost"]) / total_income * 100
        if savings_rate > 40:
            insights.append({
                "level": "green",
                "message": f"✅ Great job — saving {savings_rate:.0f}% of income this month",
                "amount": None,
            })

    # Order: red first, then amber, then green for a sensible default display.
    order = {"red": 0, "amber": 1, "green": 2}
    insights.sort(key=lambda i: order.get(i["level"], 3))
    return insights


class RecategorizeBody(BaseModel):
    id: int = None
    category: str
    pattern: str = None
    # Learn a merchant rule from this correction (default). Set False to
    # change only this transaction.
    learn: bool = True


@app.post("/api/recategorize")
def post_recategorize(body: RecategorizeBody):
    """Recategorize either a single transaction (by id) or a pattern.

    - If `pattern` is given, save it as an override and apply retroactively.
    - If only `id` is given and `learn` is true (default), derive a merchant
      pattern from the normalized description, save it as an override and
      apply retroactively; the response reports how many rows that touched.
    - With `learn: false`, only the one transaction changes.
    """
    if not body.category:
        raise HTTPException(status_code=400, detail="category is required")

    if body.pattern:
        updated = categorizer.recategorize(body.pattern, body.category)
        return {"ok": True, "updated": updated,
                "retroactive_updated": updated,
                "pattern": body.pattern.lower().strip(), "learned": True}

    if body.id is not None:
        txn = db.get_transaction(body.id)
        if not txn:
            raise HTTPException(status_code=404, detail="transaction not found")
        db.confirm_category(body.id, body.category)
        if not body.learn:
            return {"ok": True, "updated": 1, "retroactive_updated": 0,
                    "pattern": None, "learned": False}
        pattern, retroactive = categorizer.learn_from_correction(
            txn.get("description"), body.category)
        return {"ok": True, "updated": max(retroactive, 1),
                "retroactive_updated": retroactive,
                "pattern": pattern or None, "learned": bool(pattern)}

    raise HTTPException(status_code=400, detail="provide either id or pattern")


# --------------------------------------------------------------------------- #
# Categorization rules (user overrides + built-in keyword rules)
# --------------------------------------------------------------------------- #
class RuleBody(BaseModel):
    pattern: str
    category: str
    # PUT only: rename the rule to this pattern.
    new_pattern: str = None
    apply_retroactively: bool = True


def _validate_rule(pattern, category):
    pattern = str(pattern or "").strip().lower()
    category = str(category or "").strip()
    if len(pattern) < 2:
        raise HTTPException(status_code=400,
                            detail="pattern must be at least 2 characters")
    if not category:
        raise HTTPException(status_code=400, detail="category is required")
    return pattern, category


@app.get("/api/rules")
def get_rules():
    """User rules (editable) plus the built-in keyword rules (read-only).

    User rules are matched first and always win over built-ins.
    `match_count` previews how many transactions each user rule touches.
    """
    user_rules = [
        {"pattern": pattern, "category": category,
         "match_count": db.count_override_matches(pattern)}
        for pattern, category in sorted(db.get_overrides())
    ]
    return {
        "user_rules": user_rules,
        "builtin_rules": categorizer.builtin_rules(),
        "categories": sorted({r["category"] for r in categorizer.builtin_rules()}
                             | {"Miscellaneous"}),
    }


@app.get("/api/rules/preview")
def get_rule_preview(pattern: str = Query(...)):
    """How many existing transactions a pattern would re-tag."""
    pattern = str(pattern or "").strip().lower()
    if len(pattern) < 2:
        raise HTTPException(status_code=400,
                            detail="pattern must be at least 2 characters")
    return {"pattern": pattern,
            "match_count": db.count_override_matches(pattern)}


@app.post("/api/rules", status_code=201)
def post_rule(body: RuleBody):
    """Create/update a user rule, optionally applying it retroactively."""
    pattern, category = _validate_rule(body.pattern, body.category)
    if body.apply_retroactively:
        updated = categorizer.recategorize(pattern, category)
    else:
        db.save_override(pattern, category)
        updated = 0
    return {"ok": True, "pattern": pattern, "category": category,
            "retroactive_updated": updated}


@app.put("/api/rules")
def put_rule(body: RuleBody):
    """Edit a user rule's category and/or pattern (new_pattern)."""
    pattern, category = _validate_rule(body.pattern, body.category)
    new_pattern = pattern
    if body.new_pattern:
        new_pattern, _ = _validate_rule(body.new_pattern, category)
    if new_pattern != pattern:
        if not db.rename_override(pattern, new_pattern, category):
            raise HTTPException(status_code=404, detail="rule not found")
    else:
        if pattern not in dict(db.get_overrides()):
            raise HTTPException(status_code=404, detail="rule not found")
        db.save_override(pattern, category)
    updated = (db.apply_override_retroactively(new_pattern, category)
               if body.apply_retroactively else 0)
    return {"ok": True, "pattern": new_pattern, "category": category,
            "retroactive_updated": updated}


@app.delete("/api/rules")
def delete_rule(pattern: str = Query(...)):
    """Delete a user rule. Already-categorized rows keep their category."""
    pattern = str(pattern or "").strip().lower()
    if not db.delete_override(pattern):
        raise HTTPException(status_code=404, detail="rule not found")
    return {"ok": True, "pattern": pattern}


@app.get("/api/review-queue")
def get_review_queue(limit: int = Query(None, ge=1, le=1000),
                     offset: int = Query(0, ge=0)):
    """Transactions needing categorization (Miscellaneous or confidence < 0.7).

    Ordered by amount DESC so the highest-value items are reviewed first.
    """
    rows = db.get_review_queue()
    category_by_id, _ = _effective_categories(db.all_transactions())
    # Rows read-time recategorization resolves need no review; a
    # low-confidence stored category still queues when nothing
    # stronger replaces it.
    rows = [r for r in rows
            if category_by_id.get(r["id"], r["category"])
            in ("Miscellaneous", "Refunds")
            or ((r.get("confidence") or 0) < 0.7
                and category_by_id.get(r["id"]) == r["category"])]
    # Paginate after the effective-category filter, so pages and the
    # total describe the queue the user actually sees.
    total = len(rows)
    limit = _int_or(limit, None)
    if limit is not None:
        offset = _int_or(offset, 0)
        rows = rows[offset:offset + limit]
    return {
        "total": total,
        "transactions": [
            {
                "id": r["id"],
                "date": r["date"],
                "description": r["description"],
                "amount": _round(r["amount"]),
                "card": r["card"],
                "category": r["category"],
                "effective_category": category_by_id.get(
                    r["id"], r["category"]),
                "suggested_category": r.get("suggested_category") or "",
                "confidence": _round(r.get("confidence") or 0.0, 2),
                "txn_type": normalize_type(r),
                "is_credit": normalize_type(r) in (
                    "refund", "cashback", "reversal", "payment"),
            }
            for r in rows
        ],
    }


class BulkCategorizeItem(BaseModel):
    id: int
    category: str
    # Learn a merchant rule from this correction (default). Set False to
    # change only this transaction.
    learn: bool = True


@app.post("/api/bulk-categorize")
def post_bulk_categorize(items: List[BulkCategorizeItem]):
    """Confirm categories for many transactions at once.

    Each item sets category + confidence=1.0. Unless `learn` is false, a
    merchant rule is learned from the normalized description (deduplicated
    across items) and applied retroactively. The response reports the rules
    learned and how many existing transactions they re-tagged.
    """
    updated = 0
    to_learn = {}  # pattern -> category, first correction wins per pattern
    for item in items:
        if not item.category:
            continue
        txn = db.get_transaction(item.id)
        if not txn:
            continue
        db.confirm_category(item.id, item.category)
        updated += 1
        if item.learn:
            pattern = categorizer.merchant_pattern(txn.get("description"))
            if pattern and pattern not in to_learn:
                to_learn[pattern] = item.category
    learned = []
    retroactive_updated = 0
    for pattern, category in sorted(to_learn.items()):
        count = categorizer.recategorize(pattern, category)
        retroactive_updated += count
        learned.append({"pattern": pattern, "category": category,
                        "retroactive_updated": count})
    return {"updated": updated, "learned": learned,
            "retroactive_updated": retroactive_updated}


@app.get("/api/rewards/summary")
def get_rewards_summary(limit: int = Query(None, ge=1, le=1000),
                        offset: int = Query(0, ge=0)):
    """All reward-point summaries (one row per card+month)."""
    return db.get_reward_summary(
        limit=_int_or(limit, None), offset=_int_or(offset, 0))


@app.get("/api/rewards/rates")
@_cached("rewards_rates")
def get_rewards_rates():
    """Effective reward rate per card: total_points / net spend * 100."""
    summaries = db.get_points_by_card()
    txn_data = db.all_transactions()
    cards_by_name = {c["name"]: c for c in db.list_cards()}
    configured = {n: c["reward_rates"] for n, c in cards_by_name.items()}

    spend_by_card = {
        card: v["net_spend"]
        for card, v in _group_totals(txn_data, lambda t: t.get("card")).items()
    }

    rates = []
    for s in summaries:
        card = s["card"]
        spend = spend_by_card.get(card, 0)
        rate = (s["total_earned"] / spend * 100) if spend > 0 else 0
        rates.append({
            "card": card,
            "total_spend": _round(spend),
            "total_points": s["total_earned"],
            "latest_balance": s["latest_balance"],
            "rate_per_100": _round(rate, 1),
            "configured_rates": configured.get(card, []),
            "configured_base_rate_per_100": next(
                (r["rate_per_100"] for r in configured.get(card, [])
                 if not r["category"]), None),
            "point_value_inr": cards_by_name.get(card, {}).get("point_value_inr"),
            "best_redemption": cards_by_name.get(card, {}).get("best_redemption"),
            "balance_value_inr": cards_by_name.get(card, {}).get("points_value_inr"),
            "earned_value_inr": cards_by_name.get(card, {}).get("points_earned_value_inr"),
            "base_return_pct": cards_by_name.get(card, {}).get("base_return_pct"),
        })
    return sorted(rates, key=lambda x: -x["rate_per_100"])


@app.get("/api/rewards/optimize")
@_cached("rewards_optimize")
def get_rewards_optimize():
    """Per-category 'best card' recommendations where breakdown data exists.

    Uses the category-specific earned_fuel / earned_grocery / earned_upi figures
    (currently only IDFC provides these) against per-card+category spend. Omits a
    category entirely when data is insufficient rather than guessing.
    """
    rows = db.get_reward_summary()
    txn_data = db.all_transactions()

    category_by_id, _ = _effective_categories(txn_data)
    spend = defaultdict(float)
    for t in txn_data:
        spend[(t["card"], category_by_id.get(t.get("id"), "Miscellaneous"))] += spend_contribution(t)

    pts = defaultdict(float)
    for r in rows:
        card = r["card"]
        if r.get("earned_fuel"):
            pts[(card, "Fuel")] += r["earned_fuel"]
        if r.get("earned_grocery"):
            pts[(card, "Groceries")] += r["earned_grocery"]
        if r.get("earned_upi"):
            pts[(card, "UPI")] += r["earned_upi"]

    recommendations = []
    categories = sorted({cat for _, cat in pts.keys()})
    all_cards = {c for c, _ in spend.keys()}
    for cat in categories:
        card_rates = []
        for card in all_cards:
            cat_spend = spend.get((card, cat), 0)
            cat_pts = pts.get((card, cat), 0)
            if cat_spend > 0 and cat_pts > 0:
                card_rates.append({"card": card, "rate": _round(cat_pts / cat_spend * 100, 1)})
        if card_rates:
            card_rates.sort(key=lambda x: -x["rate"])
            best = card_rates[0]
            recommendations.append({
                "category": cat,
                "best_card": best["card"],
                "rate_per_100": best["rate"],
                "all_cards": card_rates,
            })
    # Configured category rates (Cards page) count too, even when no
    # statement breakdown exists for that category yet.
    seen = {r["category"] for r in recommendations}
    configured_by_cat = defaultdict(list)
    for card in db.list_cards():
        for rate in card["reward_rates"]:
            if rate["category"]:
                configured_by_cat[rate["category"]].append(
                    {"card": card["name"], "rate": _round(rate["rate_per_100"], 3)})
    for cat, card_rates in sorted(configured_by_cat.items()):
        if cat in seen:
            continue
        card_rates.sort(key=lambda x: -x["rate"])
        recommendations.append({
            "category": cat,
            "best_card": card_rates[0]["card"],
            "rate_per_100": card_rates[0]["rate"],
            "all_cards": card_rates,
            "source": "configured",
        })
    return recommendations


@app.get("/api/rewards/matrix")
def get_rewards_matrix():
    """Best-card matrix per category by effective return %."""
    return db.reward_matrix()


@app.get("/api/rewards/missed")
def get_rewards_missed(months: int = Query(12, ge=1, le=60)):
    """Estimated earned vs optimal-routing rewards (see assumptions)."""
    return db.missed_earnings(months=months)


@app.get("/api/rewards/playbook")
def get_rewards_playbook():
    """Routing rules + per-card redemption/caps/expiry/waiver actions."""
    return db.reward_playbook()


@app.get("/api/rewards/which-card")
def get_which_card(amount: float = Query(..., gt=0),
                   category: str = Query(None)):
    """Rank cards for a purchase of `amount` (optionally in `category`) by
    configured reward rates, falling back to observed historical rates."""
    return db.recommend_card(amount, category=category)


@app.post("/api/parse")
def post_parse(force: bool = Query(False)):
    """Parse every PDF in STATEMENTS_FOLDER and insert new transactions.

    Already-parsed files are skipped unless ``force`` is set; forcing is
    safe because fingerprint dedupe (type-aware) skips known rows and
    only adds newly captured ones such as credits. Also stores each
    statement's header summary/reconciliation record and reward summary
    (even when a statement yields 0 transactions), and reports
    fingerprint duplicates skipped per file.
    """
    folder = os.environ.get("STATEMENTS_FOLDER", "./data/statements")
    if not os.path.isdir(folder):
        raise HTTPException(status_code=400, detail=f"folder not found: {folder}")

    db.init_db()
    results = []
    total_new = 0
    total_duplicates = 0
    for fname in sorted(os.listdir(folder)):
        if not fname.lower().endswith(".pdf"):
            continue
        if not force and db.source_already_parsed(fname):
            results.append({"file": fname, "status": "skipped", "transactions": 0})
            continue
        res = parser.parse_file(os.path.join(folder, fname))
        if res["ok"]:
            inserted, duplicates = db.insert_transactions_detailed(res["transactions"])
            total_new += inserted
            total_duplicates += duplicates
            statement = res.get("statement")
            if statement and res.get("card"):
                db.upsert_statement(statement)
            rewards = res.get("rewards")
            if rewards and rewards.get("statement_month") and res.get("card"):
                db.insert_reward_summary(res["card"], rewards["statement_month"],
                                         rewards, fname)
            file_totals = aggregate_types(res["transactions"])
            results.append({
                "file": fname, "status": "parsed", "card": res["card"],
                "transactions": inserted, "duplicates_skipped": duplicates,
                "statement_status": statement.get("status") if statement else None,
                "total_due": statement.get("total_due") if statement else None,
                "due_date": statement.get("due_date") if statement else None,
                "empty_reason": res.get("empty_reason", ""),
                "gross_spend": _round(file_totals["gross_spend"]),
                "refunds": _round(file_totals["refunds"]),
                "net_spend": _round(file_totals["net_spend"]),
                "fees": _round(file_totals["fees"]),
                "interest": _round(file_totals["interest"]),
                "payments": _round(file_totals["payments"]),
                "net_cost": _round(file_totals["net_cost"]),
            })
        else:
            results.append({"file": fname, "status": "failed", "error": res["error"]})
    return {"ok": True, "total_new": total_new,
            "duplicates_skipped": total_duplicates, "files": results}


# --------------------------------------------------------------------------- #
# Export (CSV / JSON / statements) — your data, in open formats
# --------------------------------------------------------------------------- #
_TRANSACTION_EXPORT_FIELDS = [
    "id", "date", "description", "raw_description", "amount",
    "txn_type", "is_credit", "signed_amount",
    "card", "category", "source_file", "parsed_at",
]
_STATEMENT_EXPORT_FIELDS = [
    "id", "card", "source_file", "statement_month", "period_start",
    "period_end", "total_due", "minimum_due", "due_date", "parsed_total",
    "txn_count", "difference", "coverage_pct", "status", "parsed_at",
]


def _csv_response(rows, fields, filename):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([row.get(field) for field in fields])
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.get("/api/export/csv")
def export_csv():
    """Active transactions as CSV (excluded rows are omitted)."""
    txns = []
    for t in db.all_transactions():
        row = dict(t)
        row["txn_type"] = normalize_type(t)
        row["is_credit"] = 1 if row["txn_type"] in (
            "refund", "cashback", "reversal", "payment",
            "unmatched_credit") else 0
        row["signed_amount"] = _round(spend_contribution(t))
        txns.append(row)
    return _csv_response(txns, _TRANSACTION_EXPORT_FIELDS,
                         "spendlens_transactions.csv")


@app.get("/api/export/statements.csv")
def export_statements_csv():
    """Statement records (totals, due dates, reconciliation) as CSV."""
    return _csv_response(db.get_statements(), _STATEMENT_EXPORT_FIELDS,
                         "spendlens_statements.csv")


@app.get("/api/export/json")
def export_json():
    """Full-fidelity JSON export: every transaction (excluded rows included,
    flagged via ``excluded``), statement records, and reward summaries.

    Unlike the CSV export this is meant as a complete, re-importable dump
    of what SpendLens has stored, so nothing is filtered out.
    """
    transactions = db.all_transactions(include_excluded=True)
    statements = db.get_statements()
    rewards = db.get_reward_summary()
    payload = {
        "app": "SpendLens",
        "export_version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {
            "transactions": len(transactions),
            "statements": len(statements),
            "reward_summaries": len(rewards),
        },
        "transactions": transactions,
        "statements": statements,
        "reward_summaries": rewards,
    }
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False, default=str),
        media_type="application/json",
        headers={
            "Content-Disposition": "attachment; filename=spendlens_export.json"
        },
    )



# --------------------------------------------------------------------------- #
# Category budgets
# --------------------------------------------------------------------------- #
class BudgetBody(BaseModel):
    category: str
    monthly_limit: float


class BudgetUpdateBody(BaseModel):
    category: str = None
    monthly_limit: float = None


def _budget_error(exc):
    """Map a db ValueError to 409 (duplicate category) or 400."""
    status = 409 if "already exists" in str(exc) else 400
    return HTTPException(status_code=status, detail=str(exc))


@app.get("/api/budgets")
def get_budgets(month: str = Query(None)):
    """Budgets with progress vs net spend for a month (default current).

    Each row carries spent/remaining/pct_used/overspent/status
    (ok|warning|over) and, for the current month, a pace projection.
    """
    try:
        return budget_service.budget_progress(month=month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/budgets/{budget_id}")
def get_budget(budget_id: int, month: str = Query(None)):
    """One budget with its progress for the month."""
    try:
        rows = budget_service.budget_progress(month=month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    for row in rows:
        if row["id"] == budget_id:
            return row
    raise HTTPException(status_code=404, detail="budget not found")


@app.post("/api/budgets", status_code=201)
def post_budget(body: BudgetBody):
    """Create a monthly budget for a category (one per category)."""
    try:
        return db.create_budget(body.category, body.monthly_limit)
    except ValueError as exc:
        raise _budget_error(exc)


@app.put("/api/budgets/{budget_id}")
def put_budget(budget_id: int, body: BudgetUpdateBody):
    """Update a budget's category and/or monthly limit."""
    try:
        updated = db.update_budget(
            budget_id, category=body.category,
            monthly_limit=body.monthly_limit)
    except ValueError as exc:
        raise _budget_error(exc)
    if updated is None:
        raise HTTPException(status_code=404, detail="budget not found")
    return updated


@app.delete("/api/budgets/{budget_id}")
def delete_budget(budget_id: int):
    """Delete a budget."""
    if not db.delete_budget(budget_id):
        raise HTTPException(status_code=404, detail="budget not found")
    return {"ok": True, "id": budget_id}

@app.get("/")
def root():
    """API info in dev mode; the built dashboard in production mode."""
    index = _frontend_index()
    if index is not None:
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return {"name": "SpendLens API", "version": "1.0", "docs": "/docs"}


# --------------------------------------------------------------------------- #
# Production frontend serving (opt-in via SPENDLENS_SERVE_FRONTEND=1)
# --------------------------------------------------------------------------- #
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _serve_frontend_enabled():
    return os.environ.get("SPENDLENS_SERVE_FRONTEND", "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def frontend_dist_dir():
    """Built-frontend directory (``FRONTEND_DIST`` overrides the default)."""
    return os.environ.get(
        "FRONTEND_DIST", os.path.join(_REPO_ROOT, "frontend", "dist")
    )


def _frontend_index():
    """Path to dist/index.html when production serving is on and built."""
    if not _serve_frontend_enabled():
        return None
    index = os.path.join(frontend_dist_dir(), "index.html")
    return index if os.path.isfile(index) else None


class SPAStaticFiles(StaticFiles):
    """Static files with an SPA fallback.

    Unknown non-API paths return ``index.html`` so client-side routes
    (e.g. ``/transactions``) survive a refresh or deep link. Unknown
    ``/api/...`` paths stay JSON 404s — API clients must never receive
    HTML for a mistyped endpoint.
    """

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            normalized = path.replace(os.sep, "/").lstrip("/")
            if normalized == "api" or normalized.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            index = os.path.join(str(self.directory), "index.html")
            if os.path.isfile(index):
                return FileResponse(index, headers={"Cache-Control": "no-cache"})
            raise


def mount_frontend(target_app, dist_dir=None):
    """Mount the built frontend at ``/`` on ``target_app``.

    Must be called after every API route is registered so the API (and
    ``/docs``) take precedence over the static mount. Returns True when
    mounted, False when there is no build to serve.
    """
    dist_dir = dist_dir or frontend_dist_dir()
    if not os.path.isfile(os.path.join(dist_dir, "index.html")):
        return False
    target_app.mount(
        "/", SPAStaticFiles(directory=dist_dir, html=True), name="frontend"
    )
    return True


# Registered last, after all API routes, so /api/* and /docs win over the
# static mount. In dev mode (flag unset) nothing is mounted at all.
if _serve_frontend_enabled():
    mount_frontend(app)
