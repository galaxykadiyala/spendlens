"""Data-correctness guards: summary-row leakage, payment classification,
date/amount sanity, alternate ICICI layout, run.sh port fallback.

All fixtures are synthetic/generic — no real statement data.
"""
import os
import socket
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import parser
from backend.parser import extract_statement_summary
from backend.txn_types import aggregate, classify_transaction

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Page:
    def __init__(self, text="", tables=None):
        self._text = text
        self._tables = tables or []

    def extract_text(self):
        return self._text

    def extract_tables(self):
        return self._tables


class _Pdf:
    def __init__(self, text="", tables=None):
        self.pages = [_Page(text, tables)]


# --------------------------------------------------------------------------- #
# 1. Axis summary/limit rows must not become giant transactions
# --------------------------------------------------------------------------- #
def test_axis_summary_rows_excluded():
    text = "\n".join([
        "Axis Bank Statement",
        "01/04/2026 BALANCE BROUGHT FORWARD 4,00,000.00 DR",
        "01/04/2026 CREDIT LIMIT 5,00,000.00 DR",
        "01/04/2026 AVAILABLE LIMIT 1,00,000.00 DR",
        "01/04/2026 TOTAL PURCHASES 2,00,000.00 DR",
        "05/04/2026 AMAZON 1,000.00 Dr",
        "09 Apr PAYMENT RECEIVED 5,000.00 CR",
        "Rewards Summary",
        "11/04/2026 POINTS BALANCE 1,23,456.00 DR",
    ])
    rows = parser.parse_axis(_Pdf(text), "Axis Horizon", 2026)
    assert [(r["description"], r["txn_type"]) for r in rows] == [
        ("AMAZON", "debit"), ("PAYMENT RECEIVED", "payment")]
    assert aggregate(rows)["gross_spend"] == 1000


def test_credit_limit_extraction_ignores_available_and_cash():
    summary = extract_statement_summary("\n".join([
        "Credit Limit 5,00,000.00",
        "Available Credit Limit 1,00,000.00",
        "Cash Limit 50,000.00",
        "Total Amount Due 6,000.00",
    ]))
    assert summary["credit_limit"] == 500000


def test_amount_above_credit_limit_dropped_with_warning():
    txns = [
        {"date": "2026-04-05", "description": "AMAZON", "amount": 1000,
         "txn_type": "debit"},
        {"date": "2026-04-05", "description": "SUMMARY ROW", "amount": 900000,
         "txn_type": "debit"},
        {"date": "2026-04-06", "description": "PAYMENT RECEIVED",
         "amount": 900000, "txn_type": "payment"},
    ]
    summary = {"credit_limit": 500000, "period_start": "2026-04-01",
               "period_end": "2026-04-30"}
    kept, warnings = parser._apply_sanity_guards(txns, summary, "x.pdf")
    # Payment exempt; over-limit debit dropped and reported.
    assert [t["description"] for t in kept] == ["AMAZON", "PAYMENT RECEIVED"]
    assert any("credit limit" in w for w in warnings)


# --------------------------------------------------------------------------- #
# 2. Payments classified as payments (SC / IndusInd / Axis wordings)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("desc", [
    "NEFT CR EXAMPLE BANK",
    "IMPS CREDIT",
    "UPI PAYMENT RECEIVED",
    "IB FUND TRANSFER",
    "THANK YOU PAYMENT",
    "PAYMENT THANK YOU",
    "AUTOPAY",
    "INTERNET BANKING PAYMENT",
    "BILL PAYMENT",
    "ONLINE PAYMENT",
])
def test_payment_wordings_classified_payment(desc):
    assert classify_transaction(desc, True) == "payment"


@pytest.mark.parametrize("desc,expected", [
    ("AMAZON REFUND", "refund"),
    ("MERCHANT NAME", "unmatched_credit"),
    ("CASHBACK EARNED", "cashback"),
])
def test_merchant_credits_still_net(desc, expected):
    assert classify_transaction(desc, True) == expected


def test_stanchart_payments_not_refunds():
    text = "\n".join([
        "010426 AMAZON 1,000.00",
        "020426 NEFT CR EXAMPLE BANK 5,000.00 CR",
        "030426 IMPS CREDIT 2,000.00 CR",
        "040426 PAYMENT THANK YOU 3,000.00 CR",
        "050426 PREVIOUS BALANCE 9,000.00",
        "060426 FINANCE CHARGES 250.00",
    ])
    rows, _ = parser.parse_stanchart(
        _Pdf(text), "Standard Chartered Ultimate", 2026)
    totals = aggregate(rows)
    assert totals["payments"] == 10000
    assert totals["credits"] == 0
    assert totals["net_spend"] == 1000
    assert totals["interest"] == 250


def test_indusind_payment_without_points_column():
    text = "\n".join([
        "Purchases & Cash Transactions for Example",
        "01/04/2026 AMAZON SHOPPING 10 1,000.00 DR",
        "Payment Details for Example",
        "03/04/2026 PAYMENT RECEIVED MISCELLANEOUS 5,000.00 CR",
        "04/04/2026 NEFT CR EXAMPLE BANK 2,000.00 CR",
    ])
    rows = parser.parse_indusind(_Pdf(text), "IndusInd", 2026)
    totals = aggregate(rows)
    assert totals["payments"] == 7000
    assert totals["gross_spend"] == 1000


# --------------------------------------------------------------------------- #
# 3. Misread dates outside the statement window are dropped
# --------------------------------------------------------------------------- #
def test_out_of_window_dates_dropped_with_warning():
    txns = [
        {"date": "2026-04-05", "description": "AMAZON", "amount": 1000,
         "txn_type": "debit"},
        {"date": "2017-11-27", "description": "VALID THRU ROW", "amount": 500,
         "txn_type": "debit"},
        {"date": "2026-03-20", "description": "LATE POSTING", "amount": 300,
         "txn_type": "debit"},
    ]
    summary = {"period_start": "2026-04-01", "period_end": "2026-04-30"}
    kept, warnings = parser._apply_sanity_guards(txns, summary, "x.pdf")
    # In-period and within-45-days rows kept; the 2017 misread dropped.
    assert [t["description"] for t in kept] == ["AMAZON", "LATE POSTING"]
    assert any("date outside statement window" in w for w in warnings)


def test_date_window_from_statement_date():
    txns = [
        {"date": "2026-04-05", "description": "AMAZON", "amount": 1000,
         "txn_type": "debit"},
        {"date": "2017-11-27", "description": "OLD ROW", "amount": 500,
         "txn_type": "debit"},
    ]
    summary = {"statement_date": "2026-04-30"}
    kept, warnings = parser._apply_sanity_guards(txns, summary, "x.pdf")
    assert [t["description"] for t in kept] == ["AMAZON"]
    assert warnings


# --------------------------------------------------------------------------- #
# 4. Alternate ICICI layout (no serial number, DR/CR, trailing points)
# --------------------------------------------------------------------------- #
def test_icici_alternate_layout_fallback():
    text = "\n".join([
        "Amazon Pay ICICI Bank Credit Card Statement",
        "Total Amount Due 6,000.00",
        "01-Dec-2026 AMAZON Rs. 1,000.00 DR 10",
        "02-Dec-2026 AMAZON REFUND 1,000.00 CR",
        "03/12/26 BBPS PAYMENT 5,000.00 CR",
        "04-Dec-2026 CASHBACK 100.00 CR",
    ])
    rows = parser.parse_icici(_Pdf(text), "Amazon ICICI", 2026)
    assert [(r["date"], r["txn_type"]) for r in rows] == [
        ("2026-12-01", "debit"),
        ("2026-12-02", "refund"),
        ("2026-12-03", "payment"),
        ("2026-12-04", "cashback"),
    ]


def test_icici_primary_layout_still_wins():
    text = "\n".join([
        "01/04/2026 12345678901 AMAZON 10 1,000.00",
        "02/04/2026 12345678902 BBPS PAYMENT 0 5,000.00 CR",
    ])
    rows = parser.parse_icici(_Pdf(text), "Amazon ICICI", 2026)
    assert [r["txn_type"] for r in rows] == ["debit", "payment"]


# --------------------------------------------------------------------------- #
# 5. run.sh picks the next free port instead of crashing
# --------------------------------------------------------------------------- #
def test_run_sh_port_fallback(tmp_path):
    # Minimal sandbox: run.sh + prebuilt frontend + stub python that
    # satisfies preflight and echoes the uvicorn invocation.
    (tmp_path / "frontend" / "dist").mkdir(parents=True)
    (tmp_path / "frontend" / "dist" / "index.html").write_text("<html/>")
    stub = tmp_path / "stub-python"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        "if [ \"$1\" = \"-c\" ]; then exit 0; fi\n"
        "if [ \"$1\" = \"-\" ]; then exec " + sys.executable + " \"$@\"; fi\n"
        "echo \"UVICORN ARGS: $@\"\n"
    )
    stub.chmod(0o755)
    (tmp_path / "run.sh").write_text(
        open(os.path.join(REPO, "run.sh")).read())
    (tmp_path / "run.sh").chmod(0o755)
    (tmp_path / ".env").write_text("")

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        env = dict(os.environ, PYTHON=str(stub), PORT=str(port),
                   HOST="127.0.0.1")
        out = subprocess.run(
            ["bash", "run.sh"], cwd=tmp_path, env=env,
            capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert f"port {port} is already in use" in out.stdout
    assert f"--port {port + 1}" in out.stdout
    assert "Traceback" not in out.stdout + out.stderr
