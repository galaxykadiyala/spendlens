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
