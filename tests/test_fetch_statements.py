"""Tests for fetch_statements — no network, no real credentials."""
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
    "name": "Galaxy Kadiyala",
    "dob": fs.datetime(1990, 5, 17).date(),
    "last_digits": {"hsbc": "123456", "hdfc": "3143"},
}


def test_candidate_formats():
    assert "GALA1705" in fs.candidate_passwords("hdfc", IDENTITY)
    assert "17051990123456" in fs.candidate_passwords("hsbc", IDENTITY)
    assert "gala1705" in fs.candidate_passwords("icici", IDENTITY)
    assert "17051990" in fs.candidate_passwords("idfc", IDENTITY)
    assert len(fs.candidate_passwords("hdfc", IDENTITY)) <= 48
    assert fs.candidate_passwords("hdfc", None) == []


def test_hint_parsing():
    hint = ("The password is the first four letters of your name in capital "
            "followed by date and month of birth.")
    assert fs.hint_candidates(hint, IDENTITY, "hdfc")[0] == "GALA1705"
    hint2 = ("Password: your date of birth in DDMMYYYY format followed by "
             "last 6 digits of your card.")
    assert fs.hint_candidates(hint2, IDENTITY, "hsbc")[0] == "17051990123456"
    assert fs.hint_candidates("no hint here", IDENTITY, "hdfc") == []


@pytest.mark.parametrize("bank,password", [
    ("hdfc", "GALA1705"),          # HDFC-style name4 + DDMM
    ("hsbc", "17051990123456"),    # HSBC-style DOB + last6
    ("idfc", "17051990"),          # DOB only
    ("icici", "gala1705"),         # lower name4 + DDMM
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
    make_pdf(src, password="GALA1705")
    wrong = dict(IDENTITY, dob=fs.datetime(1985, 1, 2).date())
    assert fs.unlock_pdf(src, tmp_path / "o.pdf",
                         fs.candidate_passwords("hdfc", wrong)) == "wrong password"


def test_explicit_password_still_wins(tmp_path):
    src = tmp_path / "hdfc_locked.pdf"
    make_pdf(src, password="explicit-secret")
    cands = ["explicit-secret"] + fs.candidate_passwords("hdfc", IDENTITY)
    assert fs.unlock_pdf(src, tmp_path / "o.pdf", cands) == "unlocked"


def test_identity_from_env():
    env = {"STATEMENT_NAME": "Galaxy Kadiyala", "STATEMENT_DOB": "1990-05-17",
           "CARD_LAST6_HSBC": "123456"}
    ident = fs.identity_from_env(env)
    assert ident["last_digits"]["hsbc"] == "123456"
    assert fs.identity_from_env({}) is None
    assert fs.identity_from_env({"STATEMENT_NAME": "X", "STATEMENT_DOB": "junk"}) is None
