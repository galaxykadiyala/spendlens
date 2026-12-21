"""SBI Card / Kotak / Amex / AU / OneCard coverage — synthetic fixtures.

All statement text below is invented for these tests (placeholder
merchants and figures); the parsers implement the generic statement-row
shape and still need validation against real statements.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fetch_statements as fs
from backend.parser import (
    CARD_PARSER, detect_card_from_text, parse_amex, parse_au, parse_kotak,
    parse_onecard, parse_sbi_card,
)


class _Page:
    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text

    def extract_tables(self):
        return []


class _Pdf:
    """Minimal stand-in for a pdfplumber PDF with one text page."""

    def __init__(self, text):
        self.pages = [_Page(text)]


# (card label, parser, synthetic statement text, expected [(date, desc, amt)])
FIXTURES = [
    (
        "SBI Card", parse_sbi_card,
        "SBI Card Statement\n"
        "10 Jan 2026 EXAMPLE STORE 1,000.00 D\n"
        "11 Jan 2026 EXAMPLE STORE REFUND 200.00 C\n"
        "12 Jan 2026 EXAMPLE CAFE 250.50 D\n"
        "Total Amount Due 1,050.50",
        [("2026-01-10", "EXAMPLE STORE", 1000.0),
         ("2026-01-11", "EXAMPLE STORE REFUND", 200.0),
         ("2026-01-12", "EXAMPLE CAFE", 250.5)],
    ),
    (
        "Kotak", parse_kotak,
        "Kotak Mahindra Bank Credit Card Statement\n"
        "10/01/2026 EXAMPLE STORE 1,000.00 Dr\n"
        "11/01/2026 EXAMPLE STORE REFUND 200.00 Cr\n"
        "12/01/2026 EXAMPLE CAFE 250.50 Dr",
        [("2026-01-10", "EXAMPLE STORE", 1000.0),
         ("2026-01-11", "EXAMPLE STORE REFUND", 200.0),
         ("2026-01-12", "EXAMPLE CAFE", 250.5)],
    ),
    (
        "Amex", parse_amex,
        "American Express Credit Card Statement\n"
        "10/01/2026 EXAMPLE STORE 1,000.00\n"
        "11/01/2026 EXAMPLE STORE REFUND -200.00\n"
        "12/01/2026 EXAMPLE CAFE 250.50",
        [("2026-01-10", "EXAMPLE STORE", 1000.0),
         ("2026-01-11", "EXAMPLE STORE REFUND", 200.0),
         ("2026-01-12", "EXAMPLE CAFE", 250.5)],
    ),
    (
        "AU Small Finance", parse_au,
        "AU Small Finance Bank Credit Card Statement\n"
        "10-01-2026 EXAMPLE STORE 1,000.00 Dr\n"
        "11-01-2026 EXAMPLE STORE REFUND 200.00 Cr\n"
        "12-01-2026 EXAMPLE CAFE 250.50 Dr",
        [("2026-01-10", "EXAMPLE STORE", 1000.0),
         ("2026-01-11", "EXAMPLE STORE REFUND", 200.0),
         ("2026-01-12", "EXAMPLE CAFE", 250.5)],
    ),
    (
        "OneCard", parse_onecard,
        "OneCard Credit Card Statement\n"
        "10 Jan 2026 EXAMPLE STORE ₹1,000\n"
        "11 Jan 2026 EXAMPLE STORE REFUND -200.00\n"
        "12 Jan 2026 EXAMPLE CAFE ₹250.50",
        [("2026-01-10", "EXAMPLE STORE", 1000.0),
         ("2026-01-11", "EXAMPLE STORE REFUND", 200.0),
         ("2026-01-12", "EXAMPLE CAFE", 250.5)],
    ),
]


def test_detection_and_parsing_per_bank():
    for card, parser, text, expected in FIXTURES:
        assert detect_card_from_text(text) == card
        assert CARD_PARSER[card] is parser
        rows = parser(_Pdf(text), card, 2026)
        got = [(r["date"], r["description"], r["amount"]) for r in rows]
        assert got == expected, card
        assert all(r["card"] == card and r["raw_description"] for r in rows)
        # Refund rows are kept and flagged as credits so spend can net them.
        assert [r["is_credit"] for r in rows] == [False, True, False], card


def test_detection_does_not_steal_existing_cards():
    # Axis-issued Amex stays Axis (Axis markers are checked first).
    assert detect_card_from_text(
        "Axis Bank Amex Credit Card Statement American Express") == "Axis Amex"
    # SBI bank-account statements are not SBI Card.
    assert detect_card_from_text(
        "State Bank of India Account Statement") == ""
    # Federal One is issued via OneCard: Federal markers win over the
    # OneCard branding, plain OneCard stays OneCard, same parser.
    assert detect_card_from_text(
        "Federal Bank One Credit Card Statement OneCard") == "Federal One"
    assert detect_card_from_text(
        "OneCard Credit Card Statement") == "OneCard"
    assert CARD_PARSER["Federal One"] is parse_onecard


def test_fetch_bank_config_per_bank():
    cases = [
        ("sbi", "SBI Card <statements@sbicard.com>",
         "Your SBI Card Credit Card Statement", "SBI_CARD"),
        ("kotak", "Kotak <statements@kotak.com>",
         "Your Kotak Credit Card Statement", "KOTAK"),
        ("amex", "American Express <statements@americanexpress.com>",
         "Your American Express Card Statement", "AMEX"),
        ("au", "AU Bank <statements@aubank.in>",
         "Your AU Bank Credit Card Statement", "AU_SMALL_FINANCE"),
        ("onecard", "OneCard <statements@getonecard.app>",
         "Your OneCard Credit Card Statement", "ONECARD"),
    ]
    for bank, sender, subject, suffix in cases:
        assert bank in fs.BANKS
        assert fs.BANKS[bank]["env"] == f"PDF_PASSWORD_{bank.upper()}"
        assert fs.bank_for_sender(sender) == bank
        assert fs.is_statement_subject(subject, bank=bank), subject
        assert fs.detect_card(subject, bank) == suffix


def test_fetch_subject_filter_excludes_account_statements():
    # Same sender domains also mail bank-account statements; without a
    # card marker they must stay excluded.
    assert not fs.is_statement_subject("Your SBI Account Statement", bank="sbi")
    assert not fs.is_statement_subject("Kotak Bank Account Statement", bank="kotak")
    assert not fs.is_statement_subject("AU Bank Account Statement", bank="au")


def test_fetch_filename_detection():
    assert fs.bank_for_filename("sbicard_statement.pdf") == "sbi"
    assert fs.bank_for_filename("kotak_statement.pdf") == "kotak"
    assert fs.bank_for_filename("amex_statement.pdf") == "amex"
    assert fs.bank_for_filename("aubank_statement.pdf") == "au"
    assert fs.bank_for_filename("onecard_statement.pdf") == "onecard"


def test_generic_password_candidates_cover_new_banks():
    # No bank-specific password format is claimed for the new banks; the
    # bounded generic name/DOB candidate set applies.
    from datetime import date
    identity = {"name": "Example Person", "dob": date(1990, 1, 2),
                "last_digits": {}, "card_digits": {}, "bank_digits": {}}
    for bank in ("sbi", "kotak", "amex", "au", "onecard"):
        candidates = fs.candidate_passwords(bank, identity)
        assert candidates, bank
        assert len(candidates) <= 96
