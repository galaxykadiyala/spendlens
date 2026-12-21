"""Tests for fetch_statements — no network, no real credentials."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pikepdf
import pytest

import fetch_statements as fs


def make_pdf(path, password=None):
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(200, 200))
    if password:
        pdf.save(path, encryption=pikepdf.Encryption(owner=password, user=password))
    else:
        pdf.save(path)
    pdf.close()


def test_bank_detection():
    assert fs.bank_for_sender("HDFC Bank <emailstatements@hdfcbank.net>") == "hdfc"
    assert fs.bank_for_sender("HSBC <hsbc@informationservices.hsbc.bank.in>") == "hsbc"
    assert fs.bank_for_sender("IDFC FIRST <statement@idfcfirst.bank.in>") == "idfc"
    assert fs.bank_for_sender("Someone <x@example.com>") is None
    assert fs.bank_for_filename("hdfc_2026-12-01_statement.pdf") == "hdfc"
    assert fs.bank_for_filename("DinersBlack_Dec.pdf") == "hdfc"
    assert fs.bank_for_filename("random.pdf") is None


def test_subject_filter():
    assert fs.is_statement_subject("Your HDFC Bank Credit Card Statement")
    assert fs.is_statement_subject("e-Statement for your HSBC LIVE+ card")
    assert not fs.is_statement_subject("Payment received for your card")
    assert not fs.is_statement_subject("50% cashback offer on your card")
    assert not fs.is_statement_subject("Your OTP is 123456")


def test_unlock_roundtrip(tmp_path):
    src = tmp_path / "hdfc_locked.pdf"
    dest = tmp_path / "out.pdf"
    make_pdf(src, password="test-pass-123")
    assert fs.unlock_pdf(src, dest, "test-pass-123") == "unlocked"
    with pikepdf.open(dest) as pdf:
        assert not pdf.is_encrypted


def test_unlock_wrong_and_missing_password(tmp_path):
    src = tmp_path / "hsbc_locked.pdf"
    make_pdf(src, password="right-pass")
    assert fs.unlock_pdf(src, tmp_path / "a.pdf", "wrong-pass") == "wrong password"
    assert fs.unlock_pdf(src, tmp_path / "b.pdf", "") == "no password configured"


def test_unlock_already_open(tmp_path):
    src = tmp_path / "idfc_open.pdf"
    dest = tmp_path / "out.pdf"
    make_pdf(src)
    assert fs.unlock_pdf(src, dest, "") == "already-open"
    assert dest.exists()


def test_safe_filename():
    assert fs.safe_filename("../../etc/passwd") == "passwd.pdf"
    assert fs.safe_filename("my statement (1).pdf") == "my statement _1_.pdf"
    assert fs.safe_filename("") == "statement.pdf"


def test_manifest_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "MANIFEST_PATH", tmp_path / ".fetch_manifest.json")
    m = {"messages": {"1": {"bank": "hdfc"}}, "files": {"abc": {"file": "x.pdf"}}}
    fs.save_manifest(m)
    assert fs.load_manifest() == m


IDENTITY = {
    "name": "Asha Rao",
    "dob": fs.datetime(1988, 3, 9).date(),
    "last_digits": {"hsbc": "123456", "hdfc": "9876"},
}


def test_candidate_formats():
    assert "ASHA0903" in fs.candidate_passwords("hdfc", IDENTITY)
    assert "09031988123456" in fs.candidate_passwords("hsbc", IDENTITY)
    assert "asha0903" in fs.candidate_passwords("icici", IDENTITY)
    assert "09031988" in fs.candidate_passwords("idfc", IDENTITY)
    assert len(fs.candidate_passwords("hdfc", IDENTITY)) <= 48
    assert fs.candidate_passwords("hdfc", None) == []


def test_hint_parsing():
    hint = ("The password is the first four letters of your name in capital "
            "followed by date and month of birth.")
    assert fs.hint_candidates(hint, IDENTITY, "hdfc")[0] == "ASHA0903"
    hint2 = ("Password: your date of birth in DDMMYYYY format followed by "
             "last 6 digits of your card.")
    assert fs.hint_candidates(hint2, IDENTITY, "hsbc")[0] == "09031988123456"
    assert fs.hint_candidates("no hint here", IDENTITY, "hdfc") == []


@pytest.mark.parametrize("bank,password", [
    ("hdfc", "ASHA0903"),          # HDFC-style name4 + DDMM
    ("hsbc", "09031988123456"),    # HSBC-style DOB + last6
    ("idfc", "09031988"),          # DOB only
    ("icici", "asha0903"),         # lower name4 + DDMM
])
def test_derived_unlock(tmp_path, bank, password):
    src = tmp_path / f"{bank}_locked.pdf"
    dest = tmp_path / "out.pdf"
    make_pdf(src, password=password)
    cands = fs.candidate_passwords(bank, IDENTITY)
    assert fs.unlock_pdf(src, dest, cands) == "unlocked"
    with pikepdf.open(dest) as pdf:
        assert not pdf.is_encrypted


def test_wrong_identity_fails_gracefully(tmp_path):
    src = tmp_path / "hdfc_locked.pdf"
    make_pdf(src, password="ASHA0903")
    wrong = dict(IDENTITY, dob=fs.datetime(1985, 1, 2).date())
    assert fs.unlock_pdf(src, tmp_path / "o.pdf",
                         fs.candidate_passwords("hdfc", wrong)) == "wrong password"


def test_explicit_password_still_wins(tmp_path):
    src = tmp_path / "hdfc_locked.pdf"
    make_pdf(src, password="explicit-secret")
    cands = ["explicit-secret"] + fs.candidate_passwords("hdfc", IDENTITY)
    assert fs.unlock_pdf(src, tmp_path / "o.pdf", cands) == "unlocked"


def test_identity_from_env():
    env = {"STATEMENT_NAME": "Asha Rao", "STATEMENT_DOB": "1988-03-09",
           "CARD_LAST6_HSBC": "123456"}
    ident = fs.identity_from_env(env)
    assert ident["last_digits"]["hsbc"] == "123456"
    assert fs.identity_from_env({}) is None
    assert fs.identity_from_env({"STATEMENT_NAME": "X", "STATEMENT_DOB": "junk"}) is None


# --- setup validation / env parsing / per-card identity ------------------- #

def test_env_parsing_quotes_and_placeholders():
    env = fs.parse_env_text(
        '# comment\nGMAIL_ADDRESS="a@gmail.com"\n'
        "GMAIL_APP_PASSWORD='abcd efgh'\nSTATEMENT_NAME=  Asha Rao \n"
        "EMPTY=\nPLACEHOLDER=you@gmail.com\n")
    assert env["GMAIL_ADDRESS"] == "a@gmail.com"
    assert env["GMAIL_APP_PASSWORD"] == "abcd efgh"
    assert env["STATEMENT_NAME"] == "Asha Rao"
    assert env["EMPTY"] == "" and env["PLACEHOLDER"] == ""


def test_imap_missing_var_named(monkeypatch):
    with pytest.raises(SystemExit) as exc:
        fs.imap_connect({"GMAIL_ADDRESS": "a@gmail.com", "GMAIL_APP_PASSWORD": ""})
    assert "GMAIL_APP_PASSWORD" in str(exc.value)
    assert "GMAIL_ADDRESS and" not in str(exc.value)


def test_imap_login_error_message_is_specific_and_masked():
    msg = fs.imap_login_error_message(
        "user@example.com", "abcdefghijklmnop",
        fs.imaplib.IMAP4.error(
            "[AUTHENTICATIONFAILED] Invalid credentials (Failure)"))
    assert "u***@example.com" in msg
    assert "16 chars" in msg
    assert "AUTHENTICATIONFAILED" in msg
    assert "revoked" in msg
    assert "abcdefghijklmnop" not in msg
    short = fs.imap_login_error_message(
        "user@example.com", "short", fs.imaplib.IMAP4.error("nope"))
    assert "5 chars" in short and "length is wrong" in short
    assert "short" not in short.split("Gmail said:")[0]


def _setup_inputs(visible, hidden):
    visible, hidden = iter(visible), iter(hidden)
    return (lambda prompt="": next(visible)), (lambda prompt="": next(hidden))


def test_setup_reprompts_empty_then_saves(tmp_path, capsys):
    env_path = tmp_path / ".env"
    env_path.write_text("GMAIL_ADDRESS=\nGMAIL_APP_PASSWORD=\n")
    inp, gp = _setup_inputs(
        ["", "Asha Rao", "user@example.com"],
        ["1988-03-09", "abcd efgh ijkl mnop"] + [""] * len(fs.CARDS))
    updates = fs.run_setup(env_path, input_fn=inp, getpass_fn=gp)
    saved = fs.parse_env_text(env_path.read_text())
    assert saved["GMAIL_ADDRESS"] == "user@example.com"
    assert saved["GMAIL_APP_PASSWORD"] == "abcdefghijklmnop"  # spaces stripped
    assert updates["STATEMENT_NAME"] == "Asha Rao"
    out = capsys.readouterr().out
    assert "u***@example.com" in out and "16 chars" in out
    assert "abcdefghijklmnop" not in out and "1988-03-09" not in out


def test_setup_aborts_on_blank_required_without_writing(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("GMAIL_ADDRESS=\n")
    inp, gp = _setup_inputs(["", "", ""], [])
    with pytest.raises(SystemExit):
        fs.run_setup(env_path, input_fn=inp, getpass_fn=gp)
    assert env_path.read_text() == "GMAIL_ADDRESS=\n"  # untouched


def test_setup_keeps_existing_valid_values(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "STATEMENT_NAME=Asha Rao\nSTATEMENT_DOB=1988-03-09\n"
        "GMAIL_ADDRESS=user@example.com\nGMAIL_APP_PASSWORD=abcdefghijklmnop\n")
    inp, gp = _setup_inputs(["", ""], ["", ""] + [""] * len(fs.CARDS))
    fs.run_setup(env_path, input_fn=inp, getpass_fn=gp)
    saved = fs.parse_env_text(env_path.read_text())
    assert saved["GMAIL_APP_PASSWORD"] == "abcdefghijklmnop"


def test_per_card_identity_and_candidates():
    env = {"STATEMENT_NAME": "Asha Rao", "STATEMENT_DOB": "1988-03-09",
           "CARD_LAST6_IDFC_POWER_PLUS": "111111",
           "CARD_LAST6_IDFC_SELECT": "222222",
           "CARD_LAST6_HDFC_DINERS_BLACK": "333333",
           "CARD_LAST6_HDFC_SWIGGY": "444444"}
    ident = fs.identity_from_env(env)
    assert ident["card_digits"]["IDFC_POWER_PLUS"] == "111111"
    assert ident["card_digits"]["IDFC_SELECT"] == "222222"
    # Detected card's digits come first in DOB+digits candidates.
    cands = fs.candidate_passwords(
        "idfc", ident, subject="Your IDFC FIRST Select Credit Card Statement")
    assert "09031988222222" in cands
    assert cands.index("09031988222222") < cands.index("09031988111111")
    # Unknown card: both siblings tried, bounded.
    cands = fs.candidate_passwords("idfc", ident, filename="idfc_statement.pdf")
    assert "09031988111111" in cands and "09031988222222" in cands
    assert len(cands) <= 72
    assert fs.detect_card("HDFC Diners Black statement", "hdfc") == "HDFC_DINERS_BLACK"
    assert fs.detect_card("Swiggy HDFC statement", "hdfc") == "HDFC_SWIGGY"
    assert fs.detect_card("Axis Horizon statement", "axis") == "AXIS_HORIZON"


def test_legacy_bank_last6_still_works():
    env = {"STATEMENT_NAME": "Asha Rao", "STATEMENT_DOB": "1988-03-09",
           "CARD_LAST6_HSBC": "123456"}
    ident = fs.identity_from_env(env)
    assert "09031988123456" in fs.candidate_passwords("hsbc", ident)


def test_loader_realistic_setup_file(tmp_path):
    # Exactly the shape --setup writes: sorted keys, unquoted name with a
    # space, no trailing spaces. Loader must read it from any cwd.
    env_path = tmp_path / ".env"
    env_path.write_text(
        "CARD_LAST6_IDFC_POWER_PLUS=111935\n"
        "CARD_LAST6_IDFC_SELECT=222352\n"
        "GMAIL_ADDRESS=user@example.com\n"
        "GMAIL_APP_PASSWORD=abcdefghijklmnop\n"
        "STATEMENT_DOB=1988-03-09\n"
        "STATEMENT_NAME=ASHA RAO\n")
    environ = {}
    fs.load_local_env(env_path, environ)
    assert environ["GMAIL_ADDRESS"] == "user@example.com"
    assert environ["GMAIL_APP_PASSWORD"] == "abcdefghijklmnop"
    assert environ["STATEMENT_NAME"] == "ASHA RAO"


def test_loader_crlf_bom_export_quotes(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_bytes(
        b"\xef\xbb\xbfexport GMAIL_ADDRESS='user@example.com'\r\n"
        b'GMAIL_APP_PASSWORD="abcd efgh ijkl mnop"\r\n'
        b"STATEMENT_NAME = ASHA RAO \r\n")
    environ = {"GMAIL_ADDRESS": ""}  # empty shell var must not shadow .env
    fs.load_local_env(env_path, environ)
    assert environ["GMAIL_ADDRESS"] == "user@example.com"
    assert environ["GMAIL_APP_PASSWORD"] == "abcd efgh ijkl mnop"
    assert environ["STATEMENT_NAME"] == "ASHA RAO"


# --- statement filtering: common mailbox noise -------------------------- #

def test_classify_subject_excludes_non_card_statements():
    # HDFC bank-account statement, not a credit card
    assert fs.classify_subject(
        "HDFC Bank Combined Email Statement for December-2025") == (
        False, "bank-account combined statement")
    # Year-End overlaps monthly -> excluded unless opted in
    keep, reason = fs.classify_subject(
        "HDFC BANK Credit Card Year End Statement Summary")
    assert not keep and "year-end" in reason
    assert fs.is_statement_subject(
        "HDFC BANK Credit Card Year End Statement Summary",
        include_year_end=True)
    # Real monthly card statements kept
    assert fs.is_statement_subject(
        "Your HDFC Bank - Diners Black Credit Card Statement - December")
    assert fs.is_statement_subject(
        "Your HDFC Bank - Swiggy BLCK HDFC Bank Credit Card Statement")
    assert fs.is_statement_subject(
        "Your HSBC Credit Card statement (HSBC LIVE+ CREDIT CARD)")
    assert fs.is_statement_subject(
        "Your Axis Bank Amex Privilege Credit Card Statement ending XX1234")


def test_axis_one_glance_is_horizon_statement():
    subject = ("Access your Interactive One Glance Statement "
               "for November 2026")
    assert fs.is_statement_subject(subject)
    assert fs.detect_card(subject, "axis") == "AXIS_HORIZON"


def test_statement_attachment_filter():
    assert not fs.is_statement_attachment(
        "Most Important Terms & Conditions.pdf")
    assert not fs.is_statement_attachment("MITC.pdf")
    assert not fs.is_statement_attachment("Key Facts Statement.pdf")
    assert not fs.is_statement_attachment("Schedule of Charges.pdf")
    assert fs.is_statement_attachment("20260304.pdf")
    assert fs.is_statement_attachment("Credit Card Statement.pdf")
    assert fs.is_statement_attachment(
        "1234XXXXXXXXXX56_13-12-2025_280.pdf")


def test_fetch_summary_groups_and_caps(capsys):
    planned = [
        {"bank": "hdfc", "card": "HDFC_DINERS_BLACK",
         "dest_name": f"hdfc_diners_{i:02d}.pdf", "size_kb": 300}
        for i in range(13)
    ] + [{"bank": "hsbc", "card": "HSBC_LIVE_PLUS",
          "dest_name": "hsbc_20260304.pdf", "size_kb": 3279}]
    fs.print_fetch_summary(
        planned,
        ["bank-account combined statement"] * 26
        + ["non-statement attachment (terms/MITC/etc.)"] * 13,
        already=4, dry_run=True)
    out = capsys.readouterr().out
    assert "Statement PDFs to fetch: 14 (would download), 4 already fetched" in out
    assert "HDFC Diners Black: 13" in out
    assert "HSBC Live+: 1" in out
    assert "… and 8 more" in out
    assert "bank-account combined statement: 26" in out
    assert out.count("hdfc_diners_") == 5  # capped examples


def test_icici_bank_account_statement_excluded():
    # Savings-account statement, not the card.
    keep, reason = fs.classify_subject(
        "ICICI Bank Statement from October 01, 2026 to October 31, 2026",
        bank="icici")
    assert not keep and "bank-account" in reason
    assert fs.is_statement_subject(
        "Your Amazon Pay ICICI Bank Credit Card Statement", bank="icici")
    # Same rule generalised: generic "statement" with no card marker is out
    # for every bank; card-marked subjects stay in.
    for bank, account_subject, card_subject in [
        ("hdfc", "HDFC Bank Statement for October 2026",
         "Your HDFC Bank - Diners Black Credit Card Statement"),
        ("idfc", "IDFC FIRST Bank Statement for October 2026",
         "Your IDFC FIRST Select Credit Card Statement"),
        ("rbl", "RBL Bank Statement for October 2026",
         "Your RBL IndianOil XTRA Credit Card Statement"),
        ("indusind", "IndusInd Bank Statement for October 2026",
         "Your IndusInd Bank Credit Card Statement"),
        ("federal", "Federal Bank Statement for October 2026",
         "Your Federal Bank Credit Card Statement"),
        ("sc", "Standard Chartered Statement for October 2026",
         "Your Standard Chartered Ultimate Credit Card Statement"),
        ("axis", "Axis Bank Statement for October 2026",
         "Access your Interactive One Glance Statement for November 2026"),
        ("hsbc", "HSBC Statement for October 2026",
         "Your HSBC Credit Card statement (HSBC LIVE+ CREDIT CARD)"),
    ]:
        assert not fs.is_statement_subject(account_subject, bank=bank), bank
        assert fs.is_statement_subject(card_subject, bank=bank), bank


def test_sc_estatement_detected_by_in_cc_marker():
    # No "credit card" wording; the IN-CC marker in the ID
    # identifies it as a card statement.
    subject = ("Your eStatement for Nov is now available "
               "ID:<IN-CC-E-0000000000-0000000000>")
    assert fs.bank_for_sender("Global.E-Statement-IN@sc.com") == "sc"
    assert fs.is_statement_subject(subject, bank="sc")
    assert fs.detect_card(subject, "sc") == "STANDARD_CHARTERED"
    # An account eStatement (different ID pattern) stays excluded.
    account = ("Your eStatement for Nov is now available "
               "ID:<IN-AC-E-0000000000-0000000000>")
    keep, reason = fs.classify_subject(account, bank="sc")
    assert not keep and "bank-account" in reason


def test_federal_card_subject_variants():
    # Federal One statement mail comes from the OneCard app domain;
    # the exact sender must resolve to federal, not generic onecard,
    # while other OneCard senders stay onecard.
    assert fs.bank_for_sender(
        "OneCard <statement@getonecard.app>") == "federal"
    assert fs.bank_for_sender(
        "OneCard <statements@getonecard.app>") == "onecard"
    assert "statement@getonecard.app" in fs.bank_search_criteria(
        "federal", fs.date(2025, 12, 1))
    assert fs.detect_card(
        "Federal Bank One Credit Card statement for December 2026",
        "federal") == "FEDERAL_ONE"
    assert fs.bank_for_sender("alerts@federalbank.co.in") == "federal"
    assert fs.bank_for_sender("statements@federal.bank.in") == "federal"
    assert fs.bank_for_sender("estatement@mail.federalbank.co.in") == "federal"
    assert fs.bank_for_sender("estatement@federalbank.com") == "federal"
    for subject in (
        # Card-name subject variant.
        "Federal Bank One Credit Card statement for December 2026",
        "Your Federal Bank Credit Card Statement",
        "Your Federal One e-statement for November 2026",
        "Federal Bank Celesta Credit Card eStatement",
    ):
        assert fs.is_statement_subject(subject, bank="federal"), subject
    assert not fs.is_statement_subject(
        "Your Federal Bank eStatement for November 2026", bank="federal")


FEDERAL_BODY = (
    "Dear Customer, Your Federal Bank One Credit Card statement for "
    "December 2026 is ready. Total Amount Due: Rs. 12,345.67. "
    "Minimum Amount Due: Rs. 620.00. Payment Due Date: 31-Dec-2026. "
    "Please pay before the due date to avoid charges.")


def test_extract_statement_amounts_federal_body():
    amounts = fs.extract_statement_amounts(FEDERAL_BODY)
    assert amounts == {"total_due": 12345.67, "minimum_due": 620.0,
                       "due_date": "2026-12-31"}
    assert fs.extract_statement_amounts("no amounts here") == {
        "total_due": None, "minimum_due": None, "due_date": None}


class FederalBodyIMAP:
    """One Federal One statement email, text body only, no PDF."""

    def select(self, mailbox, readonly=False):
        return "OK", [b"1"]

    def uid(self, command, *args):
        if command == "SEARCH":
            criteria = args[-1]
            if ("statement@getonecard.app" in criteria
                    and 'SUBJECT "statement"' in criteria):
                return "OK", [b"777"]
            return "OK", [b""]
        uid_set, items = args
        if "BODYSTRUCTURE" in items:
            structure = ('(("text" "plain" ("charset" "utf-8") NIL NIL '
                         '"7bit" 300 5 NIL NIL NIL NIL) "mixed" '
                         '("boundary" "b") NIL NIL NIL)')
            headers = (b"From: OneCard <statement@getonecard.app>\r\n"
                       b"Subject: Federal Bank One Credit Card statement "
                       b"for December 2026\r\n"
                       b"Date: Sun, 14 Dec 2026 10:00:00 +0530\r\n\r\n")
            meta = (f'1 (UID 777 BODYSTRUCTURE {structure} '
                    f'BODY[HEADER.FIELDS (FROM SUBJECT DATE)] '
                    f'{{{len(headers)}}}').encode()
            return "OK", [(meta, headers), b")"]
        body = FEDERAL_BODY.encode()
        return "OK", [(f"1 (UID 777 BODY[1] {{{len(body)}}})".encode(),
                       body), b")"]

    def logout(self):
        return "OK", [b"bye"]


def test_federal_body_only_statement_recorded(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fs, "LOCKED_DIR", tmp_path / "locked")
    monkeypatch.setattr(fs, "MANIFEST_PATH", tmp_path / ".fetch_manifest.json")
    monkeypatch.setattr(fs, "BODY_STATEMENTS_PATH",
                        tmp_path / "body_statements.json")
    manifest = {"messages": {}, "files": {}}
    # Dry-run lists it separately with the extracted amount, writes nothing.
    n = fs.fetch_from_gmail(["federal"], fs.date(2025, 12, 1), manifest,
                            dry_run=True, conn=FederalBodyIMAP(),
                            progress=lambda *_: None)
    out = capsys.readouterr().out
    assert n == 0
    assert "Body-only statements" in out and "Federal One" in out
    assert "₹12,345.67" in out and "due 2026-12-31" in out
    assert not (tmp_path / "body_statements.json").exists()
    # Real run records it + manifest entry; re-run is idempotent.
    fs.fetch_from_gmail(["federal"], fs.date(2025, 12, 1), manifest,
                        dry_run=False, conn=FederalBodyIMAP(),
                        progress=lambda *_: None)
    records = json.loads((tmp_path / "body_statements.json").read_text())
    assert len(records) == 1
    assert records[0]["bank"] == "federal"
    assert records[0]["card"] == "FEDERAL_ONE"
    assert records[0]["total_due"] == 12345.67
    assert manifest["messages"]["777"]["body_statement"] is True
    fs.fetch_from_gmail(["federal"], fs.date(2025, 12, 1), manifest,
                        dry_run=False, conn=FederalBodyIMAP(),
                        progress=lambda *_: None)
    assert len(json.loads(
        (tmp_path / "body_statements.json").read_text())) == 1


def test_search_includes_estatement_term():
    criteria_seen = []

    class SearchOnlyIMAP:
        def select(self, mailbox, readonly=False):
            return "OK", [b"1"]

        def uid(self, command, *args):
            criteria_seen.append(args[-1])
            return "OK", [b""]

    list(fs.search_statement_messages(
        SearchOnlyIMAP(), ["sc"], fs.date(2025, 12, 1)))
    assert any('FROM "global.e-statement-in@sc.com"' in c
               and 'SUBJECT "eStatement"' in c for c in criteria_seen)


def test_search_is_one_query_per_bank():
    criteria_seen = []

    class SearchOnlyIMAP:
        def select(self, mailbox, readonly=False):
            return "OK", [b"1"]

        def uid(self, command, *args):
            criteria_seen.append(args[-1])
            # Overlapping UID across banks must be de-duplicated.
            return "OK", [b"10 11"] if len(criteria_seen) == 1 else [b"11 12"]

    lines = []
    results = fs.search_statement_messages(
        SearchOnlyIMAP(), ["hdfc", "hsbc", "sc"], fs.date(2025, 12, 1),
        progress=lines.append)
    # Exactly one SEARCH per bank, senders/subjects combined with OR,
    # and no non-standard key Gmail rejects with BAD.
    assert len(criteria_seen) == 3
    for criteria in criteria_seen:
        assert "HASATTACHMENT" not in criteria
        assert "SINCE 01-Dec-2025" in criteria
        assert 'SUBJECT "statement"' in criteria
        assert 'SUBJECT "eStatement"' in criteria
    assert 'FROM "hdfcbank.net"' in criteria_seen[0]
    assert "OR" in criteria_seen[0]
    assert results == [("10", "hdfc"), ("11", "hdfc"), ("12", "hsbc")]
    assert any("searching hdfc" in line for line in lines)
    assert any("sc: 0 candidate" in line for line in lines)


def test_search_retries_after_protocol_error_with_reconnect():
    import imaplib as _imaplib

    class DroppingIMAP:
        def select(self, mailbox, readonly=False):
            return "OK", [b"1"]

        def uid(self, command, *args):
            raise _imaplib.IMAP4.abort("Too many protocol errors")

    class GoodIMAP:
        def select(self, mailbox, readonly=False):
            return "OK", [b"1"]

        def uid(self, command, *args):
            return "OK", [b"42"]

    sleeps, holder = [], {}
    results = fs.search_statement_messages(
        DroppingIMAP(), ["hdfc"], fs.date(2025, 12, 1),
        reconnect=GoodIMAP, sleep=sleeps.append, conn_holder=holder)
    assert results == [("42", "hdfc")]
    assert sleeps == [2]
    assert isinstance(holder["conn"], GoodIMAP)


def test_search_persistent_failure_raises_clear_error():
    import imaplib as _imaplib
    import pytest as _pytest

    class DroppingIMAP:
        def select(self, mailbox, readonly=False):
            return "OK", [b"1"]

        def uid(self, command, *args):
            raise _imaplib.IMAP4.abort("Too many protocol errors")

    with _pytest.raises(fs.ImapSearchError):
        fs.search_statement_messages(
            DroppingIMAP(), ["hdfc"], fs.date(2025, 12, 1),
            sleep=lambda *_: None)
    message = fs.imap_search_error_message("Too many protocol errors")
    assert "not a password problem" in message
    assert "--bank" in message


# --- fetch performance: scan must not download bodies --------------------- #

import base64 as _b64


class FakeIMAP:
    """Records every FETCH item string; serves canned scan/part responses."""

    def __init__(self, messages, fail_timeout=False):
        # messages: {uid: (subject, [(filename, payload_bytes), ...])}
        self.messages = messages
        self.fetch_items = []
        self.fail_timeout = fail_timeout

    def select(self, mailbox, readonly=False):
        return "OK", [b"1"]

    def uid(self, command, *args):
        if self.fail_timeout:
            raise TimeoutError("timed out")
        if command == "SEARCH":
            criteria = args[-1]
            if "hdfcbank" not in criteria or "statement\"" not in criteria:
                return "OK", [b""]
            return "OK", [" ".join(self.messages).encode()]
        if command == "FETCH":
            uid_set, items = args
            self.fetch_items.append(items)
            if "BODYSTRUCTURE" in items:
                data = []
                for uid in uid_set.split(","):
                    subject, atts = self.messages[uid]
                    parts = ['("text" "plain" ("charset" "utf-8") NIL NIL '
                             '"7bit" 120 3 NIL NIL NIL NIL)']
                    for filename, payload in atts:
                        enc_size = len(_b64.b64encode(payload))
                        parts.append(
                            f'("application" "pdf" ("name" "{filename}") NIL '
                            f'NIL "base64" {enc_size} NIL '
                            f'("attachment" ("filename" "{filename}")) '
                            f'NIL NIL)')
                    structure = ("(" + "".join(parts) +
                                 ' "mixed" ("boundary" "b") NIL NIL NIL)')
                    headers = (f"From: HDFC <emailstatements@hdfcbank.net>\r\n"
                               f"Subject: {subject}\r\n"
                               f"Date: Sun, 14 Dec 2025 10:00:00 +0530\r\n"
                               f"\r\n").encode()
                    meta = (f'1 (UID {uid} BODYSTRUCTURE {structure} '
                            f'BODY[HEADER.FIELDS (FROM SUBJECT DATE)] '
                            f'{{{len(headers)}}}').encode()
                    data.append((meta, headers))
                    data.append(b")")
                return "OK", data
            # Part download: BODY.PEEK[<section>] or BODY.PEEK[TEXT]
            uid = uid_set
            section = items.split("[", 1)[1].split("]", 1)[0]
            _subject, atts = self.messages[uid]
            if section == "1":  # text/plain part
                body = (b"Your password is the first four letters of your "
                        b"name in capital followed by date and month of "
                        b"birth.")
                return "OK", [(f"1 (UID {uid} BODY[1] {{{len(body)}}})".encode(),
                               body), b")"]
            payload = atts[int(section) - 2][1]
            encoded = _b64.b64encode(payload)
            return "OK", [(f"1 (UID {uid} BODY[{section}] "
                           f"{{{len(encoded)}}})".encode(), encoded), b")"]
        raise AssertionError(command)

    def logout(self):
        return "OK", [b"bye"]


def _fake_messages(n=30):
    return {
        str(1000 + i): (
            "Your HDFC Bank - Diners Black Credit Card Statement",
            [("statement.pdf", b"%PDF-fake-" + str(i).encode())],
        ) for i in range(n)
    }


def test_dry_run_never_downloads_bodies(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "LOCKED_DIR", tmp_path / "locked")
    monkeypatch.setattr(fs, "MANIFEST_PATH", tmp_path / ".fetch_manifest.json")
    conn = FakeIMAP(_fake_messages(30))
    lines = []
    n = fs.fetch_from_gmail(
        ["hdfc"], fs.date(2025, 12, 1), {"messages": {}, "files": {}},
        dry_run=True, conn=conn, progress=lines.append)
    assert n == 30
    # Every FETCH was a batched header+BODYSTRUCTURE scan: no RFC822, no
    # part/body downloads at all in dry-run.
    assert conn.fetch_items, "expected scan fetches"
    for items in conn.fetch_items:
        assert "BODYSTRUCTURE" in items
        assert "HEADER.FIELDS" in items
        assert "RFC822" not in items
    # Batched: 30 candidates in batches of 25 -> 2 scan FETCHes, not 30.
    assert len(conn.fetch_items) == 2
    # Progress printed during the scan, not just at the end.
    assert any("scanned 25/30" in line for line in lines)
    assert any("scanned 30/30" in line for line in lines)
    assert not (tmp_path / "locked").exists()


def test_real_run_downloads_parts_with_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "LOCKED_DIR", tmp_path / "locked")
    monkeypatch.setattr(fs, "MANIFEST_PATH", tmp_path / ".fetch_manifest.json")
    conn = FakeIMAP(_fake_messages(3))
    manifest = {"messages": {}, "files": {}}
    lines = []
    n = fs.fetch_from_gmail(
        ["hdfc"], fs.date(2025, 12, 1), manifest,
        dry_run=False, conn=conn, progress=lines.append)
    assert n == 3
    saved = sorted((tmp_path / "locked").glob("*.pdf"))
    assert len(saved) == 3
    assert saved[0].read_bytes().startswith(b"%PDF-fake-")
    # Per-file download progress + hint captured from text part only.
    assert any("downloading 1/3" in line for line in lines)
    assert any("downloading 3/3" in line for line in lines)
    hints = [v["hint"] for v in manifest["files"].values()]
    assert all("first four letters" in h for h in hints)
    # Manifest saved incrementally (resumable), on disk already.
    assert fs.load_manifest()["messages"].keys() == manifest["messages"].keys()


def test_bodystructure_parsing_nested_and_mitc():
    structure = (
        '(("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 100 2 NIL NIL NIL NIL)'
        '(("text" "html" ("charset" "utf-8") NIL NIL "quoted-printable" 500 10 NIL NIL NIL NIL)'
        ' "alternative" ("boundary" "a") NIL NIL NIL)'
        '("application" "pdf" ("name" "20260304.pdf") NIL NIL "base64" 4000000 NIL '
        '("attachment" ("filename" "20260304.pdf")) NIL NIL)'
        '("application" "pdf" ("name" "Most Important Terms & Conditions.pdf") NIL NIL '
        '"base64" 300000 NIL ("attachment" '
        '("filename" "Most Important Terms & Conditions.pdf")) NIL NIL)'
        ' "mixed" ("boundary" "b") NIL NIL NIL)')
    node, _ = fs._parse_sexpr(structure)
    parts = fs.parts_from_bodystructure(node)
    by_section = {p["section"]: p for p in parts}
    assert by_section["1"]["content_type"] == "text/plain"
    assert by_section["2.1"]["content_type"] == "text/html"
    assert by_section["3"]["filename"] == "20260304.pdf"
    assert by_section["3"]["size"] == 4000000
    assert not fs.is_statement_attachment(by_section["4"]["filename"])


def test_imap_timeout_is_clear_and_resumable():
    conn = FakeIMAP(_fake_messages(1), fail_timeout=True)
    with pytest.raises(SystemExit) as exc:
        fs.fetch_from_gmail(
            ["hdfc"], fs.date(2025, 12, 1), {"messages": {}, "files": {}},
            dry_run=True, conn=conn, progress=lambda *_: None)
    msg = str(exc.value)
    assert "timed out" in msg and "re-run" in msg and "resumes" in msg


def test_imap_connect_sets_socket_timeout(monkeypatch):
    seen = {}

    class FakeSSL:
        def __init__(self, host, port, timeout=None):
            seen["timeout"] = timeout

        def login(self, user, password):
            seen["user"] = user

    monkeypatch.setattr(fs.imaplib, "IMAP4_SSL", FakeSSL)
    fs.imap_connect({"GMAIL_ADDRESS": "a@gmail.com",
                     "GMAIL_APP_PASSWORD": "abcdefghijklmnop"})
    assert seen["timeout"] == fs.IMAP_TIMEOUT_SECONDS == 60


# --- HSBC / IDFC derived-password formats -------------------------------- #

def test_hsbc_candidate_families():
    cands = fs.candidate_passwords("hsbc", IDENTITY)
    # DOB + last6, older last4 + name4(lower) + DDMM, reverse orders.
    assert "09031988123456" in cands
    assert "3456asha0903" in cands
    assert "12345609031988" in cands
    labels = [label for label, _ in
              fs.candidate_passwords_labeled("hsbc", IDENTITY)]
    assert "last4+name4-lower+DDMM" in labels
    assert len(cands) <= 96


def test_idfc_candidate_families():
    ident = dict(IDENTITY, last_digits={"idfc": "123456"})
    cands = fs.candidate_passwords("idfc", ident)
    for expected in ("ASHA0903", "ASHA09031988", "09031988", "asha0903",
                     "34560903", "09033456", "ASHA3456", "3456asha0903",
                     "ASHA09033456", "090319883456", "345609031988"):
        assert expected in cands, expected


@pytest.mark.parametrize("bank,password", [
    ("hsbc", "3456asha0903"),     # last4 + name4 lower + DDMM
    ("idfc", "ASHA09031988"),     # name4 upper + full DOB
    ("idfc", "ASHA09033456"),     # name4 + DDMM + last4
])
def test_new_format_unlock(tmp_path, bank, password):
    ident = dict(IDENTITY, last_digits={"hsbc": "123456", "idfc": "123456"})
    src = tmp_path / f"{bank}_locked.pdf"
    make_pdf(src, password=password)
    assert fs.unlock_pdf(src, tmp_path / "out.pdf",
                         fs.candidate_passwords(bank, ident)) == "unlocked"


def test_hint_three_element_order():
    hint = ("Password protection: your password will be a combination of "
            "the last 4 digits of the primary card number followed by the "
            "first 4 letters of your name as it appears on your credit "
            "card followed by your date and month of birth (in DDMM "
            "format). For example, the password will be shown in the "
            "covering email.")
    assert fs.hint_candidates(hint, IDENTITY, "hsbc")[0] == "3456asha0903"


def test_hint_window_spans_sentences():
    body = ("Dear customer, your statement is attached. "
            "To open it, use the password described here. "
            "It is the first four letters of your name in capital "
            "followed by date and month of birth. Thank you.")
    hint = fs.hint_from_texts([body])
    assert "first four letters" in hint
    assert fs.hint_candidates(hint, IDENTITY, "hdfc")[0] == "ASHA0903"


def test_last8_digits_from_env():
    env = {"STATEMENT_NAME": "Asha Rao", "STATEMENT_DOB": "1988-03-09",
           "CARD_LAST8_HSBC_LIVE_PLUS": "12345678"}
    ident = fs.identity_from_env(env)
    assert ident["card_digits"]["HSBC_LIVE_PLUS"] == "12345678"
    cands = fs.candidate_passwords("hsbc", ident, card="HSBC_LIVE_PLUS")
    assert "HLCC12345678" in cands
    assert "09031988345678" in cands


def test_unlock_failure_diagnostic_and_retry(tmp_path, monkeypatch, capsys):
    locked = tmp_path / "locked"
    unlocked = tmp_path / "unlocked"
    locked.mkdir()
    make_pdf(locked / "hsbc_statement.pdf", password="not-derivable")
    monkeypatch.setattr(fs, "LOCKED_DIR", locked)
    monkeypatch.setattr(fs, "UNLOCKED_DIR", unlocked)
    monkeypatch.setattr(fs, "identity_from_env", lambda: dict(
        IDENTITY, card_digits={}, bank_digits={"hsbc": ["123456"]}))
    stats = fs.unlock_all({"hsbc"}, {"files": {}})
    out = capsys.readouterr().out
    assert stats["failed"] == 1
    assert "last4+name4-lower+DDMM" in out
    assert "no email password hint captured" in out
    assert "6 card digits configured" in out
    # No candidate value is ever printed.
    for cand in fs.candidate_passwords("hsbc", IDENTITY):
        assert cand not in out
    # Failed file is not marked done: a re-run retries it.
    stats = fs.unlock_all({"hsbc"}, {"files": {}})
    assert stats["failed"] == 1 and stats["skipped"] == 0


def test_hsbc_ddmmyy_last6_format_first(tmp_path):
    labeled = fs.candidate_passwords_labeled("hsbc", IDENTITY)
    assert labeled[0] == ("DDMMYY+last6", "090388123456")
    assert ("DDMMYY+last4", "0903883456") in labeled
    assert ("last6+DDMMYY", "123456090388") in labeled
    src = tmp_path / "hsbc_locked.pdf"
    dest = tmp_path / "out.pdf"
    make_pdf(src, password="090388123456")
    assert fs.unlock_pdf(src, dest, fs.candidate_passwords("hsbc", IDENTITY)) == "unlocked"


def test_last6_candidates_skipped_with_only_4_digits():
    ident = dict(IDENTITY, last_digits={"hsbc": "3456"},
                 card_digits={}, bank_digits={"hsbc": ["3456"]})
    labeled = fs.candidate_passwords_labeled("hsbc", ident)
    labels = [label for label, _ in labeled]
    assert not any("last6" in label or "last8" in label for label in labels)
    assert ("DDMMYY+last4", "0903883456") in labeled
    # Hint asking for last 6 must not fabricate one from 4 digits.
    hint = "Password: date of birth in DDMMYY format followed by last 6 digits."
    assert "0903883456" not in fs.hint_candidates(hint, ident, "hsbc")


def test_unlock_diagnostic_warns_only_4_digits(tmp_path, monkeypatch, capsys):
    locked = tmp_path / "locked"
    unlocked = tmp_path / "unlocked"
    locked.mkdir()
    make_pdf(locked / "hsbc_statement.pdf", password="not-derivable")
    monkeypatch.setattr(fs, "LOCKED_DIR", locked)
    monkeypatch.setattr(fs, "UNLOCKED_DIR", unlocked)
    monkeypatch.setattr(fs, "identity_from_env", lambda: dict(
        IDENTITY, card_digits={}, bank_digits={"hsbc": ["3456"]},
        last_digits={"hsbc": "3456"}))
    stats = fs.unlock_all({"hsbc"}, {"files": {}})
    out = capsys.readouterr().out
    assert stats["failed"] == 1
    assert "only 4 card digits configured" in out
    assert "DDMMYY+last6" in out
    assert "last 8" in out


def test_idfc_ddmm_only_format_first(tmp_path):
    labeled = fs.candidate_passwords_labeled("idfc", IDENTITY)
    assert labeled[0] == ("DDMM", "0903")
    assert ("MMDD", "0309") in labeled
    src = tmp_path / "idfc_locked.pdf"
    dest = tmp_path / "out.pdf"
    make_pdf(src, password="0903")
    assert fs.unlock_pdf(src, dest, fs.candidate_passwords("idfc", IDENTITY)) == "unlocked"
