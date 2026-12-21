#!/usr/bin/env python3
"""SpendLens fetch + unlock — download statement PDFs from Gmail and unlock them.

One command, all local:

    python fetch_statements.py                 # fetch new + unlock
    python fetch_statements.py --parse         # fetch + unlock + parse
    python fetch_statements.py --since 2026-01-01 --bank hdfc
    python fetch_statements.py --dry-run       # show what would happen
    python fetch_statements.py --unlock-only   # skip Gmail, unlock what's here

How it works
------------
1. Connects to Gmail over IMAP (imap.gmail.com:993, SSL) using an *app
   password* from your local ``.env`` — no Google Cloud project or OAuth
   client setup needed for a personal local tool. Create one at
   https://myaccount.google.com/apppasswords (requires 2-Step Verification).
2. Searches for statement emails from known bank senders, downloads PDF
   attachments into ``data/statements_locked/`` (git-ignored). A manifest
   (``data/.fetch_manifest.json``) records Gmail message IDs + attachment
   hashes so re-runs are idempotent.
3. Unlocks each PDF with the per-bank password from ``.env``
   (``PDF_PASSWORD_HDFC``, ``PDF_PASSWORD_HSBC``, ...) using pikepdf,
   writing the result to ``data/statements/`` where ``parse.py`` expects it.
   Already-unlocked PDFs are copied through. A wrong/missing password is
   reported per file and never stops the batch.

Secrets policy: passwords and the Gmail app password are read only from the
local ``.env`` (git-ignored), are never logged, never committed, and never
sent anywhere except the IMAP login to Google. Nothing else leaves the
machine.
"""

import argparse
import email
import hashlib
import imaplib
import json
import os
import re
import shutil
import sys
from datetime import date, datetime
from email.header import decode_header
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
LOCKED_DIR = ROOT / "data" / "statements_locked"
UNLOCKED_DIR = Path(os.environ.get("STATEMENTS_FOLDER", ROOT / "data" / "statements"))
if not UNLOCKED_DIR.is_absolute():
    UNLOCKED_DIR = ROOT / UNLOCKED_DIR
MANIFEST_PATH = ROOT / "data" / ".fetch_manifest.json"

# --------------------------------------------------------------------------- #
# Bank registry: sender patterns (IMAP search), filename markers, env var.
# Sender domains are matched as substrings of the From header. Statement
# emails only — the subject filter below keeps marketing mail out.
# --------------------------------------------------------------------------- #
BANKS = {
    "hdfc": {
        "senders": ["hdfcbank.net", "hdfcbank.bank.in", "hdfcbank.com"],
        "filename_markers": ["hdfc", "diners", "swiggy"],
        "env": "PDF_PASSWORD_HDFC",
    },
    "hsbc": {
        "senders": ["hsbc.co.in", "hsbc.bank.in", "hsbc.com"],
        "filename_markers": ["hsbc"],
        "env": "PDF_PASSWORD_HSBC",
    },
    "idfc": {
        "senders": ["idfcfirst.bank.in", "idfcfirstbank.com"],
        "filename_markers": ["idfc", "firstpower", "firstselect"],
        "env": "PDF_PASSWORD_IDFC",
    },
    "rbl": {
        "senders": ["rblbank.com", "rbl.bank.in"],
        "filename_markers": ["rbl"],
        "env": "PDF_PASSWORD_RBL",
    },
    "icici": {
        "senders": ["icicibank.com", "icici.bank.in"],
        "filename_markers": ["icici", "amazonpay"],
        "env": "PDF_PASSWORD_ICICI",
    },
    "indusind": {
        "senders": ["indusind.com", "indusind.bank.in"],
        "filename_markers": ["indusind"],
        "env": "PDF_PASSWORD_INDUSIND",
    },
    "axis": {
        "senders": ["axisbank.com", "axis.bank.in"],
        "filename_markers": ["axis"],
        "env": "PDF_PASSWORD_AXIS",
    },
    "sc": {
        "senders": ["sc.com", "standardchartered.com", "sc.bank.in"],
        "filename_markers": ["stanchart", "standardchartered", "scstatement"],
        "env": "PDF_PASSWORD_SC",
    },
}

# A subject must look like a statement, not an offer/alert. Checked locally
# after download candidates are listed, so IMAP search stays simple.
STATEMENT_SUBJECT_RE = re.compile(
    r"statement|e-?statement|bill", re.IGNORECASE
)
# Subjects that contain "statement"/"bill" but are not the statement itself.
SUBJECT_EXCLUDE_RE = re.compile(
    r"payment (received|successful|confirmation)|due reminder|"
    r"minimum amount|offer|cashback|reward|otp|alert",
    re.IGNORECASE,
)


def bank_for_sender(from_header):
    """Return bank key for a From header, or None."""
    low = (from_header or "").lower()
    for bank, cfg in BANKS.items():
        if any(s in low for s in cfg["senders"]):
            return bank
    return None


def bank_for_filename(filename):
    """Return bank key guessed from a PDF filename, or None."""
    low = re.sub(r"[^a-z0-9]", "", Path(filename).stem.lower())
    for bank, cfg in BANKS.items():
        if any(m in low for m in cfg["filename_markers"]):
            return bank
    return None


def is_statement_subject(subject):
    if not subject:
        return False
    if SUBJECT_EXCLUDE_RE.search(subject):
        return False
    return bool(STATEMENT_SUBJECT_RE.search(subject))


def safe_filename(name, fallback="statement.pdf"):
    """Strip path components and odd characters from an attachment name."""
    name = Path(name or fallback).name
    name = re.sub(r"[^\w.\- ]+", "_", name).strip()
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name or fallback


# --------------------------------------------------------------------------- #
# Manifest (idempotency)
# --------------------------------------------------------------------------- #
def load_manifest():
    if MANIFEST_PATH.exists():
        try:
            return json.loads(MANIFEST_PATH.read_text())
        except (ValueError, OSError):
            print(f"⚠  Manifest unreadable, starting fresh: {MANIFEST_PATH}")
    return {"messages": {}, "files": {}}


def save_manifest(manifest):
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, sort_keys=True))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# Gmail over IMAP
# --------------------------------------------------------------------------- #
def _decode(value):
    if not value:
        return ""
    parts = decode_header(value)
    out = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(chunk)
    return "".join(out)


def imap_connect():
    user = os.environ.get("GMAIL_ADDRESS", "").strip()
    app_password = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    if not user or not app_password:
        sys.exit(
            "✗ Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env first.\n"
            "  App password: https://myaccount.google.com/apppasswords "
            "(needs 2-Step Verification on)."
        )
    conn = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    try:
        conn.login(user, app_password)
    except imaplib.IMAP4.error:
        sys.exit(
            "✗ Gmail IMAP login failed. Check GMAIL_ADDRESS / "
            "GMAIL_APP_PASSWORD in .env (app password, not your Google "
            "password; spaces in the app password are fine to remove)."
        )
    return conn


def search_statement_messages(conn, banks, since):
    """Yield (uid, bank) for candidate statement emails, newest last."""
    conn.select("INBOX", readonly=True)
    since_str = since.strftime("%d-%b-%Y")
    seen_uids = set()
    for bank in banks:
        for sender in BANKS[bank]["senders"]:
            criteria = f'(FROM "{sender}" SINCE {since_str} HASATTACHMENT)'
            # HASATTACHMENT is a Gmail IMAP extension; fall back if rejected.
            try:
                status, data = conn.uid("SEARCH", None, criteria)
                if status != "OK":
                    raise imaplib.IMAP4.error(criteria)
            except imaplib.IMAP4.error:
                status, data = conn.uid(
                    "SEARCH", None, f'(FROM "{sender}" SINCE {since_str})'
                )
            if status != "OK" or not data or not data[0]:
                continue
            for uid in data[0].split():
                uid = uid.decode()
                if uid not in seen_uids:
                    seen_uids.add(uid)
                    yield uid, bank


def fetch_message(conn, uid):
    status, data = conn.uid("FETCH", uid, "(RFC822)")
    if status != "OK" or not data or not isinstance(data[0], tuple):
        return None
    return email.message_from_bytes(data[0][1])


def pdf_attachments(msg):
    """Yield (filename, bytes) for PDF attachments in a message."""
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        filename = _decode(part.get_filename() or "")
        ctype = part.get_content_type()
        if ctype != "application/pdf" and not filename.lower().endswith(".pdf"):
            continue
        payload = part.get_payload(decode=True)
        if payload:
            yield safe_filename(filename), payload


def fetch_from_gmail(banks, since, manifest, dry_run=False):
    """Download new statement PDFs to LOCKED_DIR. Returns count downloaded."""
    conn = imap_connect()
    downloaded = 0
    try:
        candidates = list(search_statement_messages(conn, banks, since))
        print(f"Gmail: {len(candidates)} candidate statement email(s) "
              f"since {since.isoformat()}")
        for uid, bank_hint in candidates:
            if uid in manifest["messages"]:
                continue
            msg = fetch_message(conn, uid)
            if msg is None:
                continue
            subject = _decode(msg.get("Subject", ""))
            if not is_statement_subject(subject):
                continue
            bank = bank_for_sender(msg.get("From", "")) or bank_hint
            saved = []
            for filename, payload in pdf_attachments(msg):
                digest = sha256_bytes(payload)
                if digest in manifest["files"]:
                    continue
                # Prefix with bank + date so files sort and never collide
                # across banks that reuse generic names like "statement.pdf".
                try:
                    msg_date = email.utils.parsedate_to_datetime(msg.get("Date"))
                    stamp = msg_date.strftime("%Y-%m-%d")
                except Exception:
                    stamp = date.today().isoformat()
                dest_name = f"{bank}_{stamp}_{filename}"
                dest = LOCKED_DIR / dest_name
                if dest.exists() and sha256_bytes(dest.read_bytes()) != digest:
                    dest_name = f"{bank}_{stamp}_{digest[:8]}_{filename}"
                    dest = LOCKED_DIR / dest_name
                if dry_run:
                    print(f"  [dry-run] would download {dest_name} "
                          f"({len(payload) / 1024:.0f} KB) — {subject[:60]}")
                else:
                    LOCKED_DIR.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(payload)
                    manifest["files"][digest] = {
                        "file": dest_name, "bank": bank,
                        "subject": subject, "fetched": datetime.now().isoformat(),
                    }
                    print(f"  ↓ {dest_name} ({len(payload) / 1024:.0f} KB)")
                saved.append(dest_name)
                downloaded += 1
            if saved and not dry_run:
                manifest["messages"][uid] = {
                    "bank": bank, "subject": subject, "files": saved,
                }
    finally:
        try:
            conn.logout()
        except Exception:
            pass
    return downloaded


# --------------------------------------------------------------------------- #
# Unlock
# --------------------------------------------------------------------------- #
def unlock_pdf(src, dest, password):
    """Unlock src -> dest. Returns 'unlocked' | 'already-open' | error string.

    Uses pikepdf. The password is never logged.
    """
    import pikepdf

    try:
        with pikepdf.open(src) as pdf:
            if not pdf.is_encrypted:
                shutil.copyfile(src, dest)
                return "already-open"
            # Encrypted but openable with empty user password (owner-password
            # only): re-save without encryption.
            pdf.save(dest)
            return "unlocked"
    except pikepdf.PasswordError:
        pass
    if not password:
        return "no password configured"
    try:
        with pikepdf.open(src, password=password) as pdf:
            pdf.save(dest)
        return "unlocked"
    except pikepdf.PasswordError:
        return "wrong password"
    except Exception as exc:  # corrupt file etc. — report, keep going
        return f"error: {exc}"


def unlock_all(banks, manifest, dry_run=False):
    """Unlock every PDF in LOCKED_DIR into UNLOCKED_DIR. Returns stats dict."""
    try:
        import pikepdf  # noqa: F401
    except ImportError:
        sys.exit("✗ pikepdf is not installed. Run: pip install -r requirements.txt")

    stats = {"unlocked": 0, "already-open": 0, "skipped": 0, "failed": 0}
    if not LOCKED_DIR.exists():
        print(f"No locked statements folder yet: {LOCKED_DIR}")
        return stats
    UNLOCKED_DIR.mkdir(parents=True, exist_ok=True)

    for src in sorted(LOCKED_DIR.glob("*.pdf")):
        bank = bank_for_filename(src.name)
        if banks and bank not in banks:
            continue
        dest = UNLOCKED_DIR / src.name
        if dest.exists():
            stats["skipped"] += 1
            continue
        password = ""
        if bank:
            password = os.environ.get(BANKS[bank]["env"], "").strip()
        if dry_run:
            label = bank or "unknown bank"
            have = "password set" if password else "NO password in .env"
            print(f"  [dry-run] would unlock {src.name} [{label}, {have}]")
            continue
        result = unlock_pdf(src, dest, password)
        if result in ("unlocked", "already-open"):
            stats[result] += 1
            print(f"  🔓 {src.name} ({result})")
        else:
            stats["failed"] += 1
            hint = ""
            if bank:
                hint = f" — check {BANKS[bank]['env']} in .env"
            elif result == "no password configured":
                hint = " — bank not recognized from filename; rename with bank prefix"
            print(f"  ✗ {src.name}: {result}{hint}")
            if dest.exists():  # partial write from a failed save
                dest.unlink()
    return stats


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(
        description="Fetch credit-card statement PDFs from Gmail and unlock them")
    ap.add_argument("--since", default=None, metavar="YYYY-MM-DD",
                    help="Only emails on/after this date (default: 13 months ago)")
    ap.add_argument("--bank", action="append", choices=sorted(BANKS),
                    help="Limit to one bank (repeatable). Default: all")
    ap.add_argument("--dry-run", action="store_true",
                    help="Show what would be downloaded/unlocked, change nothing")
    ap.add_argument("--unlock-only", action="store_true",
                    help="Skip Gmail; just unlock PDFs already in data/statements_locked/")
    ap.add_argument("--parse", action="store_true",
                    help="After fetch+unlock, run the SpendLens parser")
    args = ap.parse_args()

    if args.since:
        try:
            since = datetime.strptime(args.since, "%Y-%m-%d").date()
        except ValueError:
            sys.exit(f"✗ --since must be YYYY-MM-DD, got {args.since!r}")
    else:
        today = date.today()
        since = date(today.year - 1, today.month, 1)  # ~13 months of statements

    banks = args.bank or sorted(BANKS)
    manifest = load_manifest()

    if not args.unlock_only:
        n = fetch_from_gmail(banks, since, manifest, dry_run=args.dry_run)
        print(f"Downloaded {n} new PDF(s)" + (" (dry-run)" if args.dry_run else ""))
        if not args.dry_run:
            save_manifest(manifest)

    print("Unlocking…")
    stats = unlock_all(set(banks) if args.bank else None, manifest,
                       dry_run=args.dry_run)
    print(f"Unlock: {stats['unlocked']} unlocked, {stats['already-open']} "
          f"already open, {stats['skipped']} already done, {stats['failed']} failed")

    if args.parse and not args.dry_run:
        print("\nParsing…")
        sys.path.insert(0, str(ROOT))
        import parse as spend_parse
        sys.argv = [sys.argv[0], "--folder", str(UNLOCKED_DIR)]
        spend_parse.main()


if __name__ == "__main__":
    main()
