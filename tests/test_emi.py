"""Tests for EMI detection / derived plans — synthetic rows only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.emi import build_emi_plans, detect_emi


def row(id_, date, description, amount, card="Example Card", **kw):
    return {"id": id_, "date": date, "description": description,
            "amount": amount, "card": card, **kw}


def test_detect_counter_and_merchant():
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE STORE EMI 3/12", 1000))
    assert meta["merchant"] == "Example Store"
    assert meta["component"] == "combined"
    assert meta["instalment_no"] == 3 and meta["tenure_months"] == 12
    assert meta["confidence"] == "confirmed" and meta["kind"] == "instalment"


def test_detect_instalment_spellings_and_tenure():
    meta = detect_emi(row(1, "2026-02-10",
                          "EXAMPLE STORE INSTALMENT 03 OF 12", 1000))
    assert meta["instalment_no"] == 3 and meta["tenure_months"] == 12
    meta = detect_emi(row(2, "2026-02-10", "12 MONTH EMI EXAMPLE STORE", 1000))
    assert meta["instalment_no"] is None and meta["tenure_months"] == 12
    meta = detect_emi(row(3, "2026-02-10", "EXAMPLE STORE INSTALLMENT 2/6", 1000))
    assert meta["instalment_no"] == 2 and meta["tenure_months"] == 6


def test_detect_principal_interest_split():
    p = detect_emi(row(1, "2026-02-10", "EMI PRINCIPAL EXAMPLE STORE", 900))
    i = detect_emi(row(2, "2026-02-10", "EMI INTEREST EXAMPLE STORE", 100))
    assert p["component"] == "principal" and i["component"] == "interest"
    assert p["merchant"] == i["merchant"] == "Example Store"


def test_detect_via_raw_description_badge():
    # Some parsers strip an "EMI" badge from the cleaned description; the
    # raw statement line still carries it.
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE STORE", 1000,
                          raw_description="10/02/2026 EMI EXAMPLE STORE 1,000.00"))
    assert meta is not None and meta["merchant"] == "Example Store"
    assert meta["confidence"] == "possible"  # badge alone never confirms


def test_non_emi_rows_not_detected():
    assert detect_emi(row(1, "2026-02-10", "INSURANCE PREMIUM", 500)) is None
    assert detect_emi(row(2, "2026-02-10", "EXAMPLE STORE", 500)) is None
    # EMI fees / reversals / credits are not instalment debits.
    assert detect_emi(row(3, "2026-02-10", "EMI CONVERSION FEE", 199)) is None
    assert detect_emi(row(4, "2026-02-10", "EXAMPLE STORE EMI REVERSAL", 1000)) is None
    assert detect_emi(row(5, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000,
                          is_credit=1)) is None


def test_plan_grouping_schedule_and_remaining():
    rows = [
        row(1, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000),
        row(2, "2026-03-10", "EMI PRINCIPAL EXAMPLE STORE", 920),
        row(3, "2026-03-10", "EMI INTEREST EXAMPLE STORE", 80),
        row(4, "2026-04-10", "EXAMPLE STORE EMI 3/12", 1000),
        row(5, "2026-04-12", "OTHER SHOP EMI 1/6", 500, card="Sample Card"),
    ]
    data = build_emi_plans(rows, today="2026-04-20")
    assert data["summary"]["plan_count"] == 2
    assert data["summary"]["active_plans"] == 2
    assert data["summary"]["monthly_outflow"] == 1500

    plan = next(p for p in data["plans"] if p["merchant"] == "Example Store")
    assert plan["status"] == "active"
    assert plan["instalments_seen"] == 3
    assert plan["tenure_months"] == 12
    assert plan["remaining_instalments"] == 9
    assert plan["remaining_amount_estimate"] == 9000
    assert plan["total_paid"] == 3000
    assert plan["principal_paid"] == 920 and plan["interest_paid"] == 80
    assert plan["next_expected_month"] == "2026-05"
    march = plan["schedule"][1]
    assert march["amount"] == 1000
    assert march["principal"] == 920 and march["interest"] == 80
    assert march["transaction_ids"] == [2, 3]
    # Projected outflow starts next month and steps down as plans end.
    assert data["projected_monthly"][0] == {"month": "2026-05", "amount": 1500}


def test_completed_and_unknown_remaining():
    rows = [
        row(1, "2026-01-10", "EXAMPLE STORE EMI 6/6", 1000),
        row(2, "2025-01-10", "OLD SHOP EMI", 700),
    ]
    data = build_emi_plans(rows, today="2026-02-01")
    done = next(p for p in data["plans"] if p["merchant"] == "Example Store")
    assert done["status"] == "completed"
    assert done["remaining_instalments"] == 0
    assert done["next_expected_month"] is None
    # Bare "EMI" with no explicit signal is possible-only, not a plan.
    old = next(p for p in data["possible_plans"] if p["merchant"] == "Old Shop")
    assert old["remaining_instalments"] is None
    assert old["status"] == "unknown"
    assert all(p["merchant"] != "Old Shop" for p in data["plans"])
    assert data["summary"]["monthly_outflow"] == 0


def test_double_count_flagged_not_excluded():
    rows = [
        # Original purchase, then EMI debits for the same merchant.
        row(1, "2026-01-10", "EXAMPLE STORE", 12000),
        row(2, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000),
        row(3, "2026-03-10", "EXAMPLE STORE EMI 2/12", 1000),
        # Unrelated same-merchant spend: not near the full EMI value.
        row(4, "2026-03-15", "EXAMPLE STORE", 250),
    ]
    data = build_emi_plans(rows, today="2026-03-20")
    plan = data["plans"][0]
    assert data["summary"]["flagged_plans"] == 1
    risk = plan["double_count_risk"]
    assert risk["level"] == "review"
    assert [c["transaction_id"] for c in risk["candidates"]] == [1]
    # Flagging only: totals still count every EMI debit as parsed.
    assert plan["total_paid"] == 2000


def test_no_flag_for_plain_emi_plan():
    rows = [row(1, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000),
            row(2, "2026-02-12", "EXAMPLE STORE", 300)]
    data = build_emi_plans(rows, today="2026-02-20")
    assert data["plans"][0]["double_count_risk"] is None


def test_empty():
    data = build_emi_plans([], today="2026-02-20")
    assert data["plans"] == [] and data["summary"]["monthly_outflow"] == 0


def test_api_emi_route(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    from backend import db, main

    db.init_db()
    db.insert_transactions([
        {**row(1, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000),
         "raw_description": "EXAMPLE STORE EMI 1/12",
         "category": "Shopping", "source_file": "statement-a.pdf"},
        {**row(2, "2026-02-12", "EXAMPLE CAFE", 300),
         "raw_description": "EXAMPLE CAFE",
         "category": "Food & Dining", "source_file": "statement-a.pdf"},
    ])
    data = main.get_emi()
    assert data["summary"]["plan_count"] == 1
    assert data["plans"][0]["merchant"] == "Example Store"
    assert data["plans"][0]["remaining_instalments"] == 11


def test_big_purchase_badge_is_only_possible():
    # Bare EMI badge beside a large purchase: not a confirmed instalment.
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE ELECTRONICS", 85000,
                          raw_description="10/02/2026 EMI EXAMPLE ELECTRONICS 85,000.00"))
    assert meta["confidence"] == "possible" and meta["signals"] == []
    data = build_emi_plans([
        row(1, "2026-02-10", "EXAMPLE ELECTRONICS", 85000,
            raw_description="10/02/2026 EMI EXAMPLE ELECTRONICS 85,000.00"),
        row(2, "2026-03-10", "EXAMPLE ELECTRONICS", 85000,
            raw_description="10/03/2026 EMI EXAMPLE ELECTRONICS 85,000.00"),
    ], today="2026-03-20")
    assert data["plans"] == []
    assert data["summary"]["monthly_outflow"] == 0
    assert data["summary"]["possible_plans"] == 1
    assert data["possible_plans"][0]["confidence"] == "possible"


def test_big_repeated_purchase_without_marker_not_emi():
    rows = [row(i, f"2026-0{i}-10", "EXAMPLE ELECTRONICS", 25000)
            for i in (1, 2, 3)]
    data = build_emi_plans(rows, today="2026-03-20")
    assert data["plans"] == [] and data["possible_plans"] == []


def test_explicit_signals_are_confirmed():
    for desc in ("EXAMPLE STORE EMI 3/12", "EMI PRINCIPAL EXAMPLE STORE",
                 "MER EMI 1234567890 EXAMPLE STORE",
                 "EMI DEBIT EXAMPLE STORE LOAN A/C 123456",
                 "12 MONTH EMI EXAMPLE STORE"):
        meta = detect_emi(row(1, "2026-02-10", desc, 1000))
        assert meta["confidence"] == "confirmed", desc
        assert meta["signals"], desc


def test_conversion_is_not_instalment():
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE STORE EMI CONVERSION", 12000))
    assert meta["kind"] == "conversion"
    rows = [
        row(1, "2026-01-10", "EXAMPLE STORE EMI CONVERSION", 12000),
        row(2, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000),
        row(3, "2026-03-10", "EXAMPLE STORE EMI 2/12", 1000),
    ]
    data = build_emi_plans(rows, today="2026-03-20")
    plan = data["plans"][0]
    assert plan["total_paid"] == 2000  # conversion amount not counted
    assert len(plan["conversion_rows"]) == 1
    assert detect_emi(row(4, "2026-02-10", "EMI CONVERSION FEE", 199)) is None


def test_possible_review_confirm_and_dismiss():
    rows = [row(1, "2026-02-10", "EXAMPLE STORE EMI", 1000)]
    data = build_emi_plans(rows, today="2026-02-20")
    plan_id = data["possible_plans"][0]["id"]
    confirmed = build_emi_plans(rows, today="2026-02-20",
                                reviews={plan_id: "confirmed"})
    assert [p["id"] for p in confirmed["plans"]] == [plan_id]
    assert confirmed["possible_plans"] == []
    dismissed = build_emi_plans(rows, today="2026-02-20",
                                reviews={plan_id: "dismissed"})
    assert dismissed["plans"] == [] and dismissed["possible_plans"] == []


def test_misc_categorization_indian_merchants():
    from backend.categorizer import categorize
    samples = {
        "RSP*SWIGGY BENGALURU IN": "Food Delivery",
        "BUNDL TECHNOLOGIES": "Food Delivery",
        "UPI/123456/NETMEDS": "Medical",
        "PAYU*BOOKMYSHOW": "Entertainment",
        "DMART AVENUE SUPERMARTS": "Groceries",
        "LICIOUS": "Groceries",
        "BESCOM BILLDESK": "Bills & Utilities",
        "ACT FIBERNET": "Bills & Utilities",
        "YOUTUBE PREMIUM": "Subscriptions",
        "RAPIDO RIDE": "Transport",
        "MEESHO": "Shopping",
        "LENSKART": "Medical",
        "POLICYBAZAAR": "Insurance",
        "ZERODHA BROKING": "Investments",
        "PAYMENT TO ZEPTO": "Groceries",
        "BHARAT PETROLEUM FUEL": "Fuel",
        "IRCTC": "Transport",
        "URBAN COMPANY": "Personal Care",
    }
    misc = 0
    for desc, expected in samples.items():
        got = categorize(desc)["category"]
        misc += got == "Miscellaneous"
        assert got == expected, (desc, got)
    assert misc == 0


def test_rent_platform_rows_never_emi():
    # Rent rows are large, monthly, same-amount and often carry an EMI
    # badge plus a long payment reference (which reads as a loan
    # reference). None of that makes them instalments.
    descs = [
        "REDGIRRAFFE RENT EMI 123456789",
        "RSP*REDGIRAFFE EMI 3/12",
        "NOBROKER RENT PAYMENT EMI 987654321",
        "NO BROKER EMI PRINCIPAL",
        "RENTENPE EMI 12 MONTH EMI",
        "RENT EN PE HOUSE RENT EMI 555444333",
        "MAGICBRICKS RENT EMI 111222333",
        "SOCIETY MAINTENANCE CHARGES EMI 123456",
        "MONTHLY RENT EMI DEBIT",
    ]
    rows = [row(i + 1, f"2026-0{i % 3 + 1}-05", desc, 25000)
            for i, desc in enumerate(descs)]
    for r in rows:
        assert detect_emi(r) is None, r["description"]
    data = build_emi_plans(rows, today="2026-03-20")
    assert data["plans"] == [] and data["possible_plans"] == []
    assert data["summary"]["monthly_outflow"] == 0


def test_rent_row_in_statement_emi_section_still_excluded():
    # Rent exclusion applies whatever section the row was printed in;
    # only explicit merchant-EMI / loan-account wording overrides it.
    assert detect_emi(row(1, "2026-02-05", "REDGIRRAFFE EMI", 25000,
                          section="emi", emi_flag=1)) is None
    meta = detect_emi(row(2, "2026-02-05", "MER EMI REDGIRRAFFE 123456",
                          25000, section="emi", emi_flag=1))
    assert meta is not None and meta["confidence"] == "confirmed"


def test_recurring_same_amount_subscription_not_emi():
    # Same amount every month + bare badge + subscription category:
    # a subscription pattern, not an EMI — not even Possible.
    rows = [row(i + 1, f"2026-0{i + 1}-10", "EXAMPLE STREAMING EMI", 499,
                category="Subscriptions") for i in range(4)]
    data = build_emi_plans(rows, today="2026-04-20")
    assert data["plans"] == [] and data["possible_plans"] == []
    # Without a rent/subscription category the same badge rows stay
    # Possible for the user to judge — never confirmed on repetition.
    rows = [row(i + 1, f"2026-0{i + 1}-10", "EXAMPLE STORE EMI", 499)
            for i in range(4)]
    data = build_emi_plans(rows, today="2026-04-20")
    assert data["plans"] == [] and len(data["possible_plans"]) == 1


def test_rent_categorization():
    from backend.categorizer import categorize
    for desc in ["REDGIRRAFFE RENT", "RSP*REDGIRAFFE BENGALURU IN",
                 "NOBROKER RENT PAYMENT", "RENTENPE", "HOUSE RENT",
                 "SOCIETY MAINTENANCE CHARGES"]:
        assert categorize(desc)["category"] == "Rent", desc
    # The platform's surcharge row is a fee, not rent.
    assert categorize("REDGIRRAFFE RENT SURCHARGE FEE")["category"] == \
        "Fees & Charges"


def test_dismissed_confirmed_plan_stays_dismissed():
    rows = [row(1, "2026-02-10", "EXAMPLE STORE EMI 1/12", 1000),
            row(2, "2026-03-10", "EXAMPLE STORE EMI 2/12", 1000)]
    data = build_emi_plans(rows, today="2026-03-20")
    plan_id = data["plans"][0]["id"]
    dismissed = build_emi_plans(rows, today="2026-03-20",
                                reviews={plan_id: "dismissed"})
    assert dismissed["plans"] == [] and dismissed["possible_plans"] == []
    assert dismissed["summary"]["monthly_outflow"] == 0
    # Plan id derives from card + merchant only, so the same dismissal
    # applies after a re-parse that renumbers transaction ids.
    reparsed = [dict(r, id=r["id"] + 100) for r in rows]
    again = build_emi_plans(reparsed, today="2026-03-20",
                            reviews={plan_id: "dismissed"})
    assert again["plans"] == [] and again["possible_plans"] == []


def test_emi_dismissal_survives_clear_all(tmp_path, monkeypatch):
    # --clear wipes transactions for a re-parse; user EMI dismissals
    # must survive it.
    from backend import db
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    db.init_db()
    db.save_emi_review("exampleplanid", "dismissed")
    db.clear_all()
    assert db.get_emi_reviews() == {"exampleplanid": "dismissed"}


def test_mer_emi_confirmed_principal():
    # "MER EMI" is merchant-EMI statement wording: confirmed on its
    # own, reference or not, main table or not.
    meta = detect_emi(row(1, "2026-02-10", "MER EMI EXAMPLE STORE 123456789",
                          1000, section="transactions", emi_flag=0))
    assert meta["confidence"] == "confirmed"
    assert meta["merchant"] == "Example Store"
    assert meta["component"] == "combined"
    assert meta["reference"] == "123456789"
    assert "merchant EMI" in meta["signals"]
    meta = detect_emi(row(2, "2026-02-10", "MER EMI EXAMPLE STORE", 1000))
    assert meta["confidence"] == "confirmed" and meta["reference"] is None


def test_int_row_linked_to_emi_plan_by_reference():
    rows = [
        row(1, "2026-02-10", "MER EMI EXAMPLE STORE 123456789", 1000),
        row(2, "2026-02-10", "INT 123456789", 85),
        row(3, "2026-03-10", "MER EMI EXAMPLE STORE 123456789", 1000),
        row(4, "2026-03-10", "INT 123456789", 70),
    ]
    data = build_emi_plans(rows, today="2026-03-20")
    assert data["summary"]["plan_count"] == 1
    plan = data["plans"][0]
    assert plan["merchant"] == "Example Store"
    assert plan["interest_paid"] == 155
    assert plan["total_paid"] == 2155
    assert plan["schedule"][0]["interest"] == 85
    assert plan["schedule"][0]["amount"] == 1085


def test_int_row_linked_by_date_proximity_and_orphan_dropped():
    rows = [
        row(1, "2026-02-10", "MER EMI EXAMPLE STORE", 1000),
        row(2, "2026-02-12", "INT 999888777", 85),
    ]
    data = build_emi_plans(rows, today="2026-02-20")
    assert data["summary"]["plan_count"] == 1
    assert data["plans"][0]["interest_paid"] == 85
    # An INT row with no matching instalment is not a plan of its own.
    data = build_emi_plans([row(1, "2026-02-10", "INT 999888777", 85)],
                           today="2026-02-20")
    assert data["plans"] == [] and data["possible_plans"] == []


def test_int_row_typed_interest_not_spend_or_fee():
    from backend.txn_types import classify_transaction
    assert classify_transaction("INT 123456789") == "interest"
    assert classify_transaction("MER EMI INT 123456789") == "interest"
    assert classify_transaction("MER EMI EXAMPLE STORE 123456789") == "debit"
