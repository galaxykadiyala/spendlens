"""Researched reward-program presets (public card products).

Values researched 2026-12-21 from issuer pages/terms where possible;
see docs/rewards-research.md for sources, caps, exclusions and
unverified/conflicting items. ``return_pct`` is the effective return
at the *best-value* redemption, by app category; ``base_return_pct``
applies elsewhere. Cashback cards use point_value_inr = 1 (rupees).
Presets only seed editable card config; user edits always win.
"""

# match: all tokens must appear in the card name (lowercase).
PRESETS = [
    {
        "key": "hdfc-diners-black", "product": "HDFC Diners Club Black",
        "match": ["diners"], "currency": "Reward Points",
        "point_value_inr": 1.00, "cash_value_inr": 0.30,
        "best_redemption": "SmartBuy flights/hotels or 1:1 miles transfer (never cashback at ₹0.30)",
        "expiry": "3 years from accrual",
        "caps": "SmartBuy bonus caps apply; catalogue up to ₹0.50/pt",
        "base_return_pct": 3.33,
        "return_pct": {"Food & Dining": 6.66, "Fuel": 0, "Rent": 0},
        "notes": "5 RP/₹150. SmartBuy hotels/flights/vouchers earn accelerated multiples. Weekend standalone dining 2X.",
    },
    {
        "key": "hdfc-swiggy", "product": "HDFC Swiggy",
        "match": ["swiggy"], "currency": "Cashback (₹)",
        "point_value_inr": 1.00, "cash_value_inr": 1.00,
        "best_redemption": "Statement credit (only route, auto-credited)",
        "expiry": "None (auto-credited next statement)",
        "caps": "₹1,500/cycle at 10%, ₹1,500 at 5%, ₹500 at 1%",
        "base_return_pct": 1.0,
        "return_pct": {"Food Delivery": 10.0, "Groceries": 10.0, "Shopping": 5.0,
                       "Fuel": 0, "Rent": 0, "Education": 0, "Jewellery": 0},
        "notes": "10% Swiggy app, 5% eligible online categories, 1% other. Card being phased out/migrated per issuer notices.",
    },
    {
        "key": "hsbc-live-plus", "product": "HSBC Live+",
        "match": ["hsbc"], "currency": "Cashback (₹)",
        "point_value_inr": 1.00, "cash_value_inr": 1.00,
        "best_redemption": "Statement credit (only route, within 45 days of statement)",
        "expiry": "None (auto-credited)",
        "caps": "10% bucket capped at ₹1,200/month combined; beyond cap may earn 0",
        "base_return_pct": 1.5,
        "return_pct": {"Food & Dining": 10.0, "Food Delivery": 10.0, "Groceries": 10.0,
                       "Shopping": 10.0, "Bills & Utilities": 10.0, "Fuel": 0,
                       "Rent": 0, "Insurance": 0, "Education": 0, "Jewellery": 0},
        "notes": "Amazon/Flipkart/Myntra earn 1.5%, not 10%. International earns 0 since Jul 2026 revamp.",
    },
    {
        "key": "idfc-power-plus", "product": "IDFC FIRST Power+",
        "match": ["power"], "currency": "Reward Points",
        "point_value_inr": 0.25, "cash_value_inr": 0.25,
        "best_redemption": "Any route at ₹0.25, in large lots (₹99+GST fee per redemption)",
        "expiry": "Marketed never-expire while card open (verify in app)",
        "caps": "HPCL fuel 2,400 RP/cycle; groceries+utilities 400 RP/cycle; FASTag 200 RP/cycle",
        "base_return_pct": 0.5,
        "return_pct": {"Fuel": 5.0, "Groceries": 5.0, "Bills & Utilities": 5.0, "Insurance": 0},
        "notes": "30 RP/₹150 in capped buckets, 3 RP/₹150 elsewhere. HP Pay adds separate Happy Coins.",
    },
    {
        "key": "idfc-select", "product": "IDFC FIRST Select",
        "match": ["select"], "currency": "Reward Points",
        "point_value_inr": 0.25, "cash_value_inr": 0.25,
        "best_redemption": "Vouchers / pay-with-points at ₹0.25, in large lots (₹99+GST fee)",
        "expiry": "24 months from credit (from Jul 2026 cycle)",
        "caps": "Earn only up to credit limit per cycle",
        "base_return_pct": 0.375,
        "return_pct": {"Food & Dining": 1.25, "Food Delivery": 1.25, "Travel": 1.25,
                       "Bills & Utilities": 0.125, "Insurance": 0.125, "Fuel": 0},
        "notes": "10X dining/travel, 3X most other, 1X utilities/insurance/railways/FASTag. International earn conflicting in sources.",
    },
    {
        "key": "indusind-cred-rupay", "product": "IndusInd CRED RuPay",
        "match": ["indusind"], "currency": "CRED Points",
        "point_value_inr": 1.00, "cash_value_inr": 0.50,
        "best_redemption": "CRED Travel/Store/CRED Pay at ₹1/pt (bill payment only ₹0.50)",
        "expiry": "24 months",
        "caps": "5,000 accelerated pts/cycle at 5 pts/₹100",
        "base_return_pct": 1.0,
        "return_pct": {"Shopping": 5.0, "Travel": 5.0, "Bills & Utilities": 1.0,
                       "Fuel": 0, "Rent": 0, "Education": 0, "Jewellery": 0},
        "notes": "5 pts/₹100 e-commerce/CRED ecosystem, 1 pt/₹100 other eligible. Excluded categories earn 0.",
    },
    {
        "key": "rbl-indianoil-xtra", "product": "RBL IndianOil XTRA",
        "match": ["rbl"], "currency": "Fuel Points",
        "point_value_inr": 0.50, "cash_value_inr": 0.10,
        "best_redemption": "Convert to XTRAREWARDS for IndianOil fuel at ₹0.50/FP (portal only ₹0.10)",
        "expiry": "2 years",
        "caps": "2,000 Fuel Points/month from IndianOil accelerated earn",
        "base_return_pct": 1.0,
        "return_pct": {"Fuel": 7.5, "Insurance": 0, "Education": 0},
        "notes": "15 FP/₹100 at select IndianOil stations, 2 FP/₹100 other eligible. Plus 1% fuel surcharge waiver (capped).",
    },
    {
        "key": "sc-ultimate", "product": "Standard Chartered Ultimate",
        "match": ["standard chartered"], "currency": "360 Rewards Points",
        "point_value_inr": 1.00, "cash_value_inr": None,
        "best_redemption": "360 Rewards catalogue at ₹1/pt (face-value vouchers/products only)",
        "expiry": "3 years",
        "caps": "No monthly earn cap found; ₹99 redemption handling fee",
        "base_return_pct": 3.33,
        "return_pct": {"Groceries": 2.0, "Bills & Utilities": 2.0, "Insurance": 2.0,
                       "Education": 2.0, "Rent": 2.0, "Fuel": 0},
        "notes": "5 pts/₹150 most spends, 3 pts/₹150 utilities/groceries/insurance/rent/education/govt. No verified statement-credit route.",
    },
    {
        "key": "axis-horizon", "product": "Axis Horizon",
        "match": ["horizon"], "currency": "EDGE Miles",
        "point_value_inr": 1.00, "cash_value_inr": 1.00,
        "best_redemption": "Travel EDGE / Pay By Rewards at ₹1/mile, or 1:1 partner transfer if mile worth >₹1",
        "expiry": "3 years (possible lapse after 365 days inactivity)",
        "caps": "Transfer caps per calendar year; min 500 miles to redeem",
        "base_return_pct": 2.0,
        "return_pct": {"Travel": 5.0, "Fuel": 0, "Bills & Utilities": 0, "Insurance": 0,
                       "Education": 0, "Rent": 0, "Transport": 0},
        "notes": "5 miles/₹100 Travel EDGE + direct airlines, 2/₹100 other eligible (incl. OTAs).",
    },
    {
        "key": "axis-amex-privilege", "product": "Axis Amex Privilege",
        "match": ["amex"], "currency": "EDGE Reward Points",
        "point_value_inr": 0.20, "cash_value_inr": 0.20,
        "best_redemption": "Vouchers / Travel EDGE at ₹0.20/pt (transfers usually worse)",
        "expiry": "3 years (possible lapse after 365 days inactivity)",
        "caps": "Milestone 10,000 pts at ₹2.5L anniversary-year spend",
        "base_return_pct": 1.0,
        "return_pct": {"Fuel": 0, "Bills & Utilities": 0, "Insurance": 0, "Education": 0,
                       "Rent": 0, "Jewellery": 0},
        "notes": "10 pts/₹200 eligible spends. Earns Axis EDGE points, not Amex Membership Rewards.",
    },
    {
        "key": "icici-amazon-pay", "product": "ICICI Amazon Pay",
        "match": ["amazon"], "currency": "Reward Points → Amazon Pay balance",
        "point_value_inr": 1.00, "cash_value_inr": None,
        "best_redemption": "Amazon Pay balance at ₹1/pt (only route)",
        "expiry": "Balance governed by Amazon Gift Card terms",
        "caps": "No earn cap stated",
        "base_return_pct": 1.0,
        "return_pct": {"Shopping": 5.0, "Fuel": 0, "Rent": 0, "Education": 0,
                       "Bills & Utilities": 0, "Jewellery": 0},
        "notes": "5% Amazon.in with Prime (3% without), 2% partner/digital, 1% other. Shopping rate assumes Amazon.in + Prime.",
    },
    {
        "key": "federal-one", "product": "Federal One (OneCard)",
        "match": ["federal"], "currency": "OneCard Reward Points",
        "point_value_inr": 0.10, "cash_value_inr": 0.10,
        "best_redemption": "Pay With Points in app at ₹0.10/pt (only material route)",
        "expiry": "Lifetime while card in use; nullified after 365 days unused",
        "caps": "Top-2 monthly categories earn 5X if ≥₹750 in ≥3 categories",
        "base_return_pct": 0.2,
        "return_pct": {"Fuel": 0, "Rent": 0, "Bills & Utilities": 0},
        "notes": "1 pt/₹50 base, 5X in top-2 categories (1% effective) — category bonus not preset per category.",
    },
]

MATRIX_CATEGORIES = [
    "Food & Dining", "Food Delivery", "Groceries", "Fuel", "Travel",
    "Shopping", "Bills & Utilities", "Subscriptions", "Entertainment",
    "Medical", "Transport", "Insurance", "Education", "Miscellaneous",
]


def preset_for_card(name):
    """Best preset whose match tokens all appear in the card name."""
    low = (name or "").lower()
    best = None
    for preset in PRESETS:
        if all(tok in low for tok in preset["match"]):
            if best is None or len(preset["match"]) > len(best["match"]):
                best = preset
    return best


def preset_return_pct(preset, category):
    if not preset:
        return None
    if category and category in preset["return_pct"]:
        return preset["return_pct"][category]
    return preset["base_return_pct"]


def preset_rate_per_100(preset, category):
    """Points per ₹100 implied by effective return and point value."""
    pct = preset_return_pct(preset, category)
    if pct is None or not preset.get("point_value_inr"):
        return None
    return round(pct / preset["point_value_inr"], 4)
