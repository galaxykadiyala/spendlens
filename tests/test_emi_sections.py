"""Statement-section EMI ground truth — synthetic statement texts only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import parser
from backend.emi import build_emi_plans, detect_emi


def row(id_, date, description, amount, card="Example Card", **kw):
    return {"id": id_, "date": date, "description": description,
            "amount": amount, "card": card, **kw}


class FakePage:
    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text

    def extract_tables(self):
        return []


class FakePdf:
    def __init__(self, *pages):
        self.pages = [FakePage(p) for p in pages]


# --------------------------------------------------------------------------- #
# Section header classification
# --------------------------------------------------------------------------- #
def test_section_headers():
    c = parser.classify_section_header
    assert c("EMI Transactions") == "emi"
    assert c("Smart EMI Loan Summary") == "emi"
    assert c("Merchant EMI Loan Summary") == "emi"
    assert c("Instalment Schedule") == "emi"
    assert c("Loan Details") == "emi"
    assert c("Transaction Details") == "transactions"
    assert c("Purchases & Cash Transactions") == "transactions"
    assert c("Purchases, EMIs & Other Debits") == "transactions"
    assert c("Payment Details") == "transactions"
    assert c("Rewards Program Points Summary") == "other"
    # Promo / row lines never open a section.
    assert c("You are eligible for EMI on large purchases") is None
    assert c("Convert your purchases to EMI") is None
    assert c("10/02/2026 EMI EXAMPLE STORE 1,000.00") is None
    assert c("EXAMPLE STORE EMI 3/12 1,000.00") is None


# --------------------------------------------------------------------------- #
# detect_emi: statement structure wins
# --------------------------------------------------------------------------- #
def test_emi_section_row_confirmed_without_wording():
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE STORE", 1000,
                          section="emi", emi_flag=1))
    assert meta["confidence"] == "confirmed"
    assert meta["signals"] == ["statement EMI section"]
    assert meta["merchant"] == "Example Store"


def test_main_table_badge_row_is_not_emi_at_all():
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE ELECTRONICS", 85000,
                          raw_description="EMI EXAMPLE ELECTRONICS",
                          section="transactions", emi_flag=0))
    assert meta is None
    data = build_emi_plans([
        row(1, "2026-02-10", "EXAMPLE ELECTRONICS", 85000,
            raw_description="EMI EXAMPLE ELECTRONICS",
            section="transactions", emi_flag=0),
    ], today="2026-02-20")
    assert data["plans"] == [] and data["possible_plans"] == []


def test_main_table_explicit_counter_still_confirmed():
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE STORE EMI 3/12", 1000,
                          section="transactions", emi_flag=0))
    assert meta["confidence"] == "confirmed"


def test_no_section_info_falls_back_to_heuristics():
    meta = detect_emi(row(1, "2026-02-10", "EXAMPLE STORE EMI", 1000))
    assert meta["confidence"] == "possible"


def test_foreclosure_completes_plan():
    rows = [
        row(1, "2026-02-10", "EXAMPLE STORE", 1000, section="emi", emi_flag=1),
        row(2, "2026-03-10", "EXAMPLE STORE EMI FORECLOSURE", 9500,
            section="emi", emi_flag=1),
    ]
    data = build_emi_plans(rows, today="2026-03-20")
    plan = data["plans"][0]
    assert plan["status"] == "completed"
    assert plan["remaining_instalments"] == 0
    assert plan["source"] == "statement section"
    assert plan["total_paid"] == 10500


def test_conversion_in_emi_section_not_counted():
    rows = [
        row(1, "2026-01-10", "EXAMPLE STORE CONVERSION", 12000,
            section="emi", emi_flag=1),
        row(2, "2026-02-10", "EXAMPLE STORE", 1000, section="emi", emi_flag=1),
    ]
    plan = build_emi_plans(rows, today="2026-02-20")["plans"][0]
    assert plan["total_paid"] == 1000
    assert len(plan["conversion_rows"]) == 1


# --------------------------------------------------------------------------- #
# Per-bank parsers tag sections
# --------------------------------------------------------------------------- #
def test_hdfc_emi_loan_summary_section():
    text = "\n".join([
        "Transaction Details",
        "10/02/2026| 10:00 EMI EXAMPLE ELECTRONICS + 100 C 85,000.00 l",
        "11/02/2026| 10:00 EXAMPLE CAFE + 10 C 500.00 l",
        "Smart EMI Loan Summary",
        "12/02/2026| 10:00 EXAMPLE STORE EMI PRINCIPAL C 920.00 l",
        "12/02/2026| 10:00 EXAMPLE STORE EMI INTEREST C 80.00 l",
        "12/02/2026| 10:00 EXAMPLE STORE PRINCIPAL OUTSTANDING C 10,000.00 l",
        "Rewards Program Points Summary",
        "13/02/2026| 10:00 SHOULD NOT PARSE C 1.00 l",
    ])
    rows = parser.parse_hdfc(FakePdf(text), "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS"]["section"] == "transactions"
    assert by_desc["EXAMPLE ELECTRONICS"]["emi_flag"] == 0
    assert by_desc["EXAMPLE STORE EMI PRINCIPAL"]["section"] == "emi"
    assert by_desc["EXAMPLE STORE EMI PRINCIPAL"]["emi_flag"] == 1
    assert "SHOULD NOT PARSE" not in by_desc
    # Badge row in main table is not an EMI; section rows form the plan.
    data = build_emi_plans(
        [dict(r, id=i) for i, r in enumerate(rows)], today="2026-02-20")
    assert [p["merchant"] for p in data["plans"]] == ["Example Store"]
    assert data["possible_plans"] == []
    assert data["plans"][0]["principal_paid"] == 920
    assert data["plans"][0]["interest_paid"] == 80


def test_axis_emi_summary_section():
    text = "\n".join([
        "Transaction Details",
        "10/02/2026 EXAMPLE ELECTRONICS EMI 85,000.00 DR",
        "EMI Summary",
        "12/02/2026 EXAMPLE STORE EMI PRINCIPAL 920.00 DR",
        "12/02/2026 EXAMPLE STORE EMI INTEREST 80.00 DR",
        "12/02/2026 EXAMPLE STORE LOAN OUTSTANDING 10,000.00 DR",
        "Rewards Summary",
        "13/02/2026 SHOULD NOT PARSE 1.00 DR",
    ])
    rows = parser._parse_axis_lines(text, "Example Card", 2026)
    sections = {r["description"]: r["section"] for r in rows}
    assert sections["EXAMPLE ELECTRONICS EMI"] == "transactions"
    assert sections["EXAMPLE STORE EMI PRINCIPAL"] == "emi"
    assert all("OUTSTANDING" not in d and "SHOULD" not in d for d in sections)


def test_idfc_emi_section():
    text = "\n".join([
        "Purchases, EMIs & Other Debits",
        "10 Feb 26 EXAMPLE ELECTRONICS Convert 85,000.00 DR",
        "EMI Transactions",
        "12 Feb 26 EXAMPLE STORE 1,000.00 DR",
    ])
    rows = parser._parse_idfc_lines(text, "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS"]["section"] == "transactions"
    assert by_desc["EXAMPLE STORE"]["section"] == "emi"
    assert by_desc["EXAMPLE STORE"]["emi_flag"] == 1


def test_icici_fallback_emi_section():
    lines = [
        "Transaction Details",
        "10/02/2026 EXAMPLE ELECTRONICS EMI 85,000.00",
        "EMI Transactions",
        "12/02/2026 EXAMPLE STORE 1,000.00",
    ]
    rows = parser._parse_icici_fallback_lines(lines, "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS EMI"]["emi_flag"] == 0
    assert by_desc["EXAMPLE STORE"]["emi_flag"] == 1


def test_generic_lines_emi_section():
    text = "\n".join([
        "Transaction Details",
        "10/02/2026 EXAMPLE ELECTRONICS EMI 85,000.00 DR",
        "Instalment Schedule",
        "12/02/2026 EXAMPLE STORE 1,000.00 DR",
    ])
    rows = parser._parse_lines(FakePdf(text), "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS EMI"]["section"] == "transactions"
    assert by_desc["EXAMPLE STORE"]["section"] == "emi"


def test_rbl_emi_section():
    text = "\n".join([
        "THE MONTH GONE BY!",
        "10 Feb 2026 EXAMPLE ELECTRONICS EMI 85,000.00",
        "EMI Transactions",
        "12 Feb 2026 EXAMPLE STORE EMI PRINCIPAL 920.00",
        "Reward Summary",
        "13 Feb 2026 SHOULD NOT PARSE 1.00",
    ])
    rows = parser.parse_rbl(FakePdf(text), "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS EMI"]["section"] == "transactions"
    assert by_desc["EXAMPLE STORE EMI PRINCIPAL"]["section"] == "emi"
    assert "SHOULD NOT PARSE" not in by_desc


def test_indusind_emi_section():
    text = "\n".join([
        "Purchases & Cash Transactions",
        "10/02/2026 EXAMPLE ELECTRONICS EMI MISCELLANEOUS 100 85,000.00 DR",
        "EMI Transactions",
        "12/02/2026 EXAMPLE STORE MISCELLANEOUS 10 1,000.00 DR",
    ])
    rows = parser.parse_indusind(FakePdf(text), "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS EMI"]["section"] == "transactions"
    assert by_desc["EXAMPLE STORE"]["section"] == "emi"


def test_sc_emi_section():
    text = "\n".join([
        "Transaction Details",
        "100226 EXAMPLE ELECTRONICS EMI 85,000.00",
        "EMI Transactions",
        "120226 EXAMPLE STORE 1,000.00",
    ])
    rows, _ = parser.parse_stanchart(FakePdf(text), "Example Card", 2026)
    by_desc = {r["description"]: r for r in rows}
    assert by_desc["EXAMPLE ELECTRONICS EMI"]["section"] == "transactions"
    assert by_desc["EXAMPLE STORE"]["section"] == "emi"


def test_dedup_upgrades_to_emi_section():
    rows = [
        row(1, "2026-02-10", "EXAMPLE STORE", 1000,
            section="transactions", emi_flag=0, txn_type="debit"),
        row(2, "2026-02-10", "EXAMPLE STORE", 1000,
            section="emi", emi_flag=1, txn_type="debit"),
    ]
    out = parser.dedup(rows)
    assert len(out) == 1 and out[0]["section"] == "emi"
    assert out[0]["emi_flag"] == 1


def test_db_roundtrip_section(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "spendlens.db"))
    from backend import db, main

    db.init_db()
    db.insert_transactions([
        {**row(1, "2026-02-10", "EXAMPLE STORE", 1000, section="emi",
               emi_flag=1),
         "raw_description": "EXAMPLE STORE", "category": "Shopping",
         "source_file": "statement-a.pdf"},
        {**row(2, "2026-02-11", "EXAMPLE ELECTRONICS", 85000,
               section="transactions", emi_flag=0),
         "raw_description": "EMI EXAMPLE ELECTRONICS",
         "category": "Shopping", "source_file": "statement-a.pdf"},
    ])
    stored = {r["description"]: r for r in db.all_transactions()}
    assert stored["EXAMPLE STORE"]["section"] == "emi"
    assert stored["EXAMPLE STORE"]["emi_flag"] == 1
    assert stored["EXAMPLE ELECTRONICS"]["emi_flag"] == 0
    data = main.get_emi()
    assert [p["merchant"] for p in data["plans"]] == ["Example Store"]
    assert data["possible_plans"] == []
