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
3. Unlocks each PDF using pikepdf. An explicit per-bank password from
   ``.env`` (``PDF_PASSWORD_HDFC``, ...) is tried first; otherwise the
   password is derived locally from ``STATEMENT_NAME`` + ``STATEMENT_DOB``
   (+ optional card digits) using each bank's known name/DOB combination,
   preferring the format hinted in the statement email itself when present.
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
import getpass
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

ROOT = Path(__file__).resolve().parent

# Placeholder values shipped in .env.example — treated as unset everywhere,
# so copying the example can never look like a configured .env.
ENV_PLACEHOLDERS = {
    "you@gmail.com", "your-16-char-app-password", "your-key-here",
}


def clean_env_value(value):
    """Normalise an .env value: strip whitespace/quotes, drop placeholders."""
    v = (value or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        v = v[1:-1].strip()
    return "" if v in ENV_PLACEHOLDERS else v


def parse_env_text(text):
    """Parse .env content into a dict (comments/blank lines ignored)."""
    out = {}
    for line in (text or "").lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, value = line.split("=", 1)
        out[key.strip()] = clean_env_value(value)
    return out


def load_local_env(env_path=None, environ=None):
    """Load ROOT/.env into environ without needing python-dotenv.

    Real environment variables win, except empty/placeholder ones, which
    the .env value replaces. Returns the parsed dict.
    """
    env_path = Path(env_path) if env_path else ROOT / ".env"
    environ = os.environ if environ is None else environ
    if not env_path.exists():
        return {}
    values = parse_env_text(env_path.read_text(encoding="utf-8-sig"))
    for key, value in values.items():
        if value and not clean_env_value(environ.get(key)):
            environ[key] = value
    return values


load_local_env()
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
    "federal": {
        "senders": ["federalbank.co.in", "federal.bank.in"],
        "filename_markers": ["federal"],
        "env": "PDF_PASSWORD_FEDERAL",
    },
    "sc": {
        "senders": ["sc.com", "standardchartered.com", "sc.bank.in"],
        "filename_markers": ["stanchart", "standardchartered", "scstatement"],
        "env": "PDF_PASSWORD_SC",
    },
}

# --------------------------------------------------------------------------- #
# Card registry: identity is per CARD, not per bank (two IDFC cards, two
# HDFC, two Axis...). env suffix -> CARD_LAST6_<suffix> in .env. Markers are
# matched against normalised subject/filename text to pick the right card.
# --------------------------------------------------------------------------- #
CARDS = [
    # (env suffix, label, bank, markers)
    ("HDFC_DINERS_BLACK", "HDFC Diners Black", "hdfc", ["diners"]),
    ("HDFC_SWIGGY", "HDFC Swiggy", "hdfc", ["swiggy"]),
    ("HSBC_LIVE_PLUS", "HSBC Live+", "hsbc", ["liveplus", "live+"]),
    ("IDFC_POWER_PLUS", "IDFC FIRST Power Plus", "idfc",
     ["powerplus", "power+", "firstpower"]),
    ("IDFC_SELECT", "IDFC FIRST Select", "idfc", ["select"]),
    ("RBL_INDIANOIL_XTRA", "RBL IndianOil XTRA", "rbl", ["indianoil", "xtra"]),
    ("ICICI_AMAZON_PAY", "ICICI Amazon Pay", "icici", ["amazonpay", "amazon"]),
    ("INDUSIND", "IndusInd", "indusind", ["indusind"]),
    ("AXIS_HORIZON", "Axis Horizon", "axis", ["horizon"]),
    ("AXIS_AMEX_PRIVILEGE", "Axis Amex Privilege", "axis",
     ["amex", "privilege"]),
    ("FEDERAL_ONE", "Federal One", "federal", ["federal"]),
    ("STANDARD_CHARTERED", "Standard Chartered", "sc",
     ["standardchartered", "stanchart", "ultimate"]),
]
CARD_BY_SUFFIX = {suffix: (label, bank, markers)
                  for suffix, label, bank, markers in CARDS}


def _normalise(text):
    return re.sub(r"[^a-z0-9+]", "", (text or "").lower())


def detect_card(text, bank=None):
    """Return card env-suffix detected in subject/filename text, or None."""
    norm = _normalise(text)
    if not norm:
        return None
    for suffix, _label, card_bank, markers in CARDS:
        if bank and card_bank != bank:
            continue
        if any(_normalise(m) in norm for m in markers):
            return suffix
    return None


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


def imap_connect(env=None):
    env = os.environ if env is None else env
    user = clean_env_value(env.get("GMAIL_ADDRESS"))
    app_password = clean_env_value(env.get("GMAIL_APP_PASSWORD")).replace(" ", "")
    missing = [k for k, v in (("GMAIL_ADDRESS", user),
                              ("GMAIL_APP_PASSWORD", app_password)) if not v]
    if missing:
        sys.exit(
            f"✗ {' and '.join(missing)} missing or empty in .env "
            f"({ROOT / '.env'}).\n"
            "  Run: python fetch_statements.py --setup\n"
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
            hint = extract_password_hint(msg)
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
                card = detect_card(f"{subject} {filename}", bank)
                prefix = f"{bank}_{card.lower()}" if card else bank
                dest_name = f"{prefix}_{stamp}_{filename}"
                dest = LOCKED_DIR / dest_name
                if dest.exists() and sha256_bytes(dest.read_bytes()) != digest:
                    dest_name = f"{prefix}_{stamp}_{digest[:8]}_{filename}"
                    dest = LOCKED_DIR / dest_name
                if dry_run:
                    print(f"  [dry-run] would download {dest_name} "
                          f"({len(payload) / 1024:.0f} KB) — {subject[:60]}")
                else:
                    LOCKED_DIR.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(payload)
                    manifest["files"][digest] = {
                        "file": dest_name, "bank": bank, "card": card,
                        "hint": hint,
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
# Derived passwords: name + DOB (+ card digits), all local
# --------------------------------------------------------------------------- #
def identity_from_env(env=None):
    """Read STATEMENT_NAME / STATEMENT_DOB / per-card digits from .env.

    Per-card: CARD_LAST6_<CARD> (e.g. CARD_LAST6_IDFC_POWER_PLUS), with
    CARD_LAST4_<CARD> accepted. Legacy per-bank CARD_LAST6_<BANK> still
    works as a fallback. Values are never logged anywhere.
    Returns dict or None if name/DOB are missing/unparseable.
    """
    env = os.environ if env is None else env
    name = clean_env_value(env.get("STATEMENT_NAME"))
    dob_raw = clean_env_value(env.get("STATEMENT_DOB"))
    if not name or not dob_raw:
        return None
    dob = None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d%m%Y"):
        try:
            dob = datetime.strptime(dob_raw, fmt).date()
            break
        except ValueError:
            continue
    if dob is None:
        return None

    def digits_for(suffix):
        for key in (f"CARD_LAST6_{suffix}", f"CARD_LAST4_{suffix}"):
            val = re.sub(r"\D", "", clean_env_value(env.get(key)))
            if val:
                return val
        return ""

    card_digits = {}
    for suffix, _label, _bank, _markers in CARDS:
        val = digits_for(suffix)
        if val:
            card_digits[suffix] = val
    bank_digits = {}   # bank -> [digit sets, per-card first, legacy last]
    for suffix, _label, bank, _markers in CARDS:
        if suffix in card_digits:
            bank_digits.setdefault(bank, []).append(card_digits[suffix])
    last_digits = {}
    for bank in BANKS:
        legacy = digits_for(bank.upper())
        if legacy and legacy not in bank_digits.get(bank, []):
            bank_digits.setdefault(bank, []).append(legacy)
        if bank_digits.get(bank):
            last_digits[bank] = bank_digits[bank][0]
    return {"name": name, "dob": dob, "last_digits": last_digits,
            "card_digits": card_digits, "bank_digits": bank_digits}


def _digit_sets(bank, identity, card=None):
    """Ordered digit sets to try: detected card, sibling cards, legacy."""
    if not identity:
        return [""]
    card_digits = identity.get("card_digits", {})
    ordered = []
    if card and card_digits.get(card):
        ordered.append(card_digits[card])
    for val in identity.get("bank_digits", {}).get(bank, []):
        if val not in ordered:
            ordered.append(val)
    legacy = identity.get("last_digits", {}).get(bank, "")
    if legacy and legacy not in ordered:
        ordered.append(legacy)
    return ordered or [""]


def _name_parts(name):
    words = [w for w in re.split(r"[^A-Za-z]+", name) if w]
    first = words[0] if words else ""
    last = words[-1] if len(words) > 1 else ""
    compact = "".join(words)
    return first, last, compact


def _dob_formats(dob):
    return {
        "DDMM": dob.strftime("%d%m"),
        "DDMMYY": dob.strftime("%d%m%y"),
        "DDMMYYYY": dob.strftime("%d%m%Y"),
        "YYYYMMDD": dob.strftime("%Y%m%d"),
        "MMDD": dob.strftime("%m%d"),
        "DDMMM": dob.strftime("%d%b").upper(),
    }


def candidate_passwords(bank, identity, hint=None, card=None, subject=None,
                        filename=None):
    """Ordered, de-duplicated password candidates derived from name+DOB.

    Bank-known formats first (and email-hint format before those), then a
    bounded generic combination set. When the card is known (detected from
    subject/filename) its digits are tried first; otherwise every card of
    that bank contributes its digits (bounded). Candidates are secrets:
    never log them.
    """
    if not identity:
        return []
    if card is None:
        card = detect_card(f"{subject or ''} {filename or ''}", bank)
    first, last, compact = _name_parts(identity["name"])
    d = _dob_formats(identity["dob"])
    f4u, f4l = first[:4].upper(), first[:4].lower()
    l4u, l4l = last[:4].upper(), last[:4].lower()
    ordered_all = []
    for digits in _digit_sets(bank, identity, card):
        ordered_all += _candidates_for_digits(
            bank, identity, hint, digits, first, last, compact, d,
            f4u, f4l, l4u, l4l)
    seen, out = set(), []
    for cand in ordered_all:
        if cand and cand not in seen:
            seen.add(cand)
            out.append(cand)
    return out[:72]


def _candidates_for_digits(bank, identity, hint, digits, first, last,
                           compact, d, f4u, f4l, l4u, l4l):
    last4, last6 = digits[-4:], digits[-6:]

    known = {
        # HDFC: first 4 letters of name (upper) + DDMM of DOB
        "hdfc": [f4u + d["DDMM"], f4l + d["DDMM"]],
        # HSBC: DOB DDMMYYYY + last 6 digits of card
        "hsbc": [d["DDMMYYYY"] + last6, d["DDMMYYYY"] + last4],
        # ICICI: first 4 letters of name (lower) + DDMM
        "icici": [f4l + d["DDMM"], f4u + d["DDMM"]],
        # Axis: first 4 letters of name (upper) + DDMM
        "axis": [f4u + d["DDMM"], f4l + d["DDMM"]],
        # IDFC FIRST / RBL / IndusInd / SC: DOB-led variants commonly used
        "idfc": [d["DDMMYYYY"], f4u + d["DDMM"]],
        "rbl": [f4u + d["DDMM"], d["DDMMYYYY"] + last4],
        "indusind": [d["DDMMYYYY"] + last4, f4u + d["DDMM"]],
        "sc": [d["DDMMYYYY"] + last4, f4u + d["DDMM"]],
        "federal": [f4u + d["DDMM"], d["DDMMYYYY"]],
    }
    generic = [
        f4u + d["DDMM"], f4l + d["DDMM"], l4u + d["DDMM"], l4l + d["DDMM"],
        first.upper() + d["DDMM"], first.lower() + d["DDMM"],
        f4u + d["DDMMYYYY"], f4l + d["DDMMYYYY"],
        d["DDMM"] + f4u, d["DDMM"] + f4l,
        d["DDMMYYYY"], d["YYYYMMDD"], d["DDMMYY"],
        d["DDMMYYYY"] + last4, d["DDMMYYYY"] + last6,
        f4u + last4, f4l + last4, last4 + d["DDMM"],
        compact.upper()[:4] + d["DDMMYY"],
        first.capitalize() + d["DDMM"],
        f4u + d["DDMMM"], d["DDMMM"] + f4u,
    ]
    return hint_candidates(hint, identity, bank, digits=digits) + \
        known.get(bank, []) + generic


def hint_candidates(hint, identity, bank, digits=None):
    """Parse a password-format hint from the statement email body.

    Recognises common phrasings, e.g. "first four letters of your name in
    capital followed by date and month of birth", "date of birth in
    DDMMYYYY format followed by last 6 digits of your card".
    Returns [] when no hint / nothing recognisable.
    """
    if not hint or not identity:
        return []
    h = hint.lower()
    if "password" not in h:
        return []
    first, last, _ = _name_parts(identity["name"])
    d = _dob_formats(identity["dob"])
    if digits is None:
        digits = identity["last_digits"].get(bank, "")
    last4, last6 = digits[-4:], digits[-6:]

    name_bit = ""
    if re.search(r"first (four|4) (letters|characters)", h):
        name_bit = first[:4].upper() if re.search(r"capital|upper", h) else first[:4].lower()
        if "surname" in h or "last name" in h:
            name_bit = last[:4].upper() if re.search(r"capital|upper", h) else last[:4].lower()
    elif "first name" in h:
        name_bit = first.upper() if re.search(r"capital|upper", h) else first.lower()

    dob_bit = ""
    if "ddmmyyyy" in h:
        dob_bit = d["DDMMYYYY"]
    elif "yyyymmdd" in h:
        dob_bit = d["YYYYMMDD"]
    elif "ddmmyy" in h:
        dob_bit = d["DDMMYY"]
    elif re.search(r"date and month|ddmm|day and month", h):
        dob_bit = d["DDMM"]
    elif "date of birth" in h or "dob" in h:
        dob_bit = d["DDMMYYYY"]

    digits_bit = ""
    if re.search(r"last (six|6) digits", h):
        digits_bit = last6
    elif re.search(r"last (four|4) digits", h):
        digits_bit = last4

    # Order follows whichever element the hint mentions first.
    def _pos(*keys):
        found = [h.find(k) for k in keys if h.find(k) >= 0]
        return min(found) if found else 10 ** 6
    parts = [(_pos("first", "surname", "last name"), name_bit),
             (_pos("date of birth", "dob", "date and month"), dob_bit),
             (_pos("last six", "last 6", "last four", "last 4"), digits_bit)]
    parts = [(pos, v) for pos, v in parts if v]
    if not parts:
        return []
    parts.sort()
    combo = "".join(v for _, v in parts)
    out = [combo]
    # Also try the natural name+DOB / DOB+digits orderings as fallbacks.
    for alt in (name_bit + dob_bit, dob_bit + digits_bit, name_bit + dob_bit + digits_bit):
        if alt and alt not in out:
            out.append(alt)
    return [c for c in out if c]


def extract_password_hint(msg):
    """Pull the password-format sentence(s) from a statement email body."""
    texts = []
    for part in msg.walk():
        if part.get_content_type() == "text/plain":
            payload = part.get_payload(decode=True)
            if payload:
                texts.append(payload.decode("utf-8", errors="replace"))
        elif part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True)
            if payload:
                html = payload.decode("utf-8", errors="replace")
                texts.append(re.sub(r"<[^>]+>", " ", html))
    body = re.sub(r"\s+", " ", " ".join(texts))
    m = re.search(r"[^.]{0,200}password[^.]{0,300}\.", body, re.IGNORECASE)
    return m.group(0).strip() if m else ""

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
    candidates = [password] if isinstance(password, str) and password else \
        list(password or [])
    if not candidates:
        return "no password configured"
    for cand in candidates:
        try:
            with pikepdf.open(src, password=cand) as pdf:
                pdf.save(dest)
            return "unlocked"
        except pikepdf.PasswordError:
            continue
        except Exception as exc:  # corrupt file etc. — report, keep going
            return f"error: {exc}"
    return "wrong password"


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

    identity = identity_from_env()
    meta = {v.get("file"): v
            for v in (manifest or {}).get("files", {}).values()}
    warned_identity = False
    for src in sorted(LOCKED_DIR.glob("*.pdf")):
        bank = bank_for_filename(src.name)
        if banks and bank not in banks:
            continue
        dest = UNLOCKED_DIR / src.name
        if dest.exists():
            stats["skipped"] += 1
            continue
        explicit = clean_env_value(os.environ.get(BANKS[bank]["env"])) if bank else ""
        entry = meta.get(src.name, {})
        derived = candidate_passwords(
            bank, identity, entry.get("hint", ""), card=entry.get("card"),
            subject=entry.get("subject", ""), filename=src.name) if bank else []
        candidates = ([explicit] if explicit else []) + \
            [c for c in derived if c != explicit]
        if dry_run:
            label = bank or "unknown bank"
            have = ("explicit password set" if explicit else
                    f"{len(derived)} derived candidate(s)" if derived else
                    "NO password / identity in .env")
            print(f"  [dry-run] would unlock {src.name} [{label}, {have}]")
            continue
        if not candidates and not warned_identity:
            warned_identity = True
            print("  ℹ No explicit password and no STATEMENT_NAME/STATEMENT_DOB "
                  "in .env for derivation. Run: python fetch_statements.py --setup")
        result = unlock_pdf(src, dest, candidates)
        if result in ("unlocked", "already-open"):
            stats[result] += 1
            print(f"  🔓 {src.name} ({result})")
        else:
            stats["failed"] += 1
            hint = ""
            if bank:
                hint = (f" — check {BANKS[bank]['env']} or STATEMENT_NAME/"
                        f"STATEMENT_DOB in .env")
            elif result == "no password configured":
                hint = " — bank not recognized from filename; rename with bank prefix"
            print(f"  ✗ {src.name}: {result}{hint}")
            if dest.exists():  # partial write from a failed save
                dest.unlink()
    return stats



def _mask_email(value):
    local, _, domain = value.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def run_setup(env_path=None, input_fn=input, getpass_fn=None, max_attempts=3):
    """Interactive setup: validated, masked confirmations, per-card digits.

    Required fields (name, DOB, Gmail address, app password) must be
    non-empty: empty/placeholder existing values are treated as unset and
    re-prompted; after max_attempts blank answers setup aborts WITHOUT
    writing, instead of silently saving empties. Card last-6 prompts are
    per card (two IDFC cards get separate prompts) and skippable.
    Secrets use getpass, are never printed, .env is written 0600.
    Returns the updates dict.
    """
    getpass_fn = getpass_fn or getpass.getpass
    env_path = Path(env_path) if env_path else ROOT / ".env"
    existing = parse_env_text(env_path.read_text(encoding="utf-8-sig")) if env_path.exists() else {}
    print("SpendLens setup — values go only into your local .env (never printed).")
    print("Required fields cannot be blank. Card digits: Enter skips a card.")
    updates = {}

    def ask_required(key, prompt, hidden, validate, describe):
        current = existing.get(key, "")
        if current:
            print(f"  {key}: already saved ({describe(current)}). "
                  "Enter keeps it, or type a new value.")
        else:
            if key in existing:
                print(f"  {key}: found empty in .env — needs a value.")
        for _ in range(max_attempts):
            raw = (getpass_fn(prompt) if hidden else input_fn(prompt)).strip()
            if not raw and current:
                print(f"  ✓ {key} kept ({describe(current)})")
                return
            value, error = validate(raw)
            if value:
                updates[key] = value
                print(f"  ✓ {key} saved ({describe(value)})")
                return
            print(f"  ✗ {error} Try again.")
        raise SystemExit(
            f"✗ Setup aborted: {key} is required and was left blank. "
            "Nothing was written. Re-run: python fetch_statements.py --setup")

    def v_name(raw):
        return (raw, "") if len(raw) >= 3 else ("", "Name looks empty.")
    def v_dob(raw):
        try:
            datetime.strptime(raw, "%Y-%m-%d")
            return raw, ""
        except ValueError:
            return "", "DOB must be YYYY-MM-DD."
    def v_gmail(raw):
        return (raw, "") if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", raw) \
            else ("", "That does not look like an email address.")
    def v_app_pw(raw):
        value = raw.replace(" ", "")
        return (value, "") if len(value) >= 8 else \
            ("", "App password looks empty/too short (it is 16 characters).")

    ask_required("STATEMENT_NAME", "Name as on card (e.g. GALAXY KADIYALA): ",
                 False, v_name, lambda v: f"{len(v)} chars")
    ask_required("STATEMENT_DOB", "Date of birth YYYY-MM-DD (hidden): ",
                 True, v_dob, lambda v: "hidden")
    ask_required("GMAIL_ADDRESS", "Gmail address: ",
                 False, v_gmail, _mask_email)
    ask_required("GMAIL_APP_PASSWORD", "Gmail app password (hidden): ",
                 True, v_app_pw, lambda v: f"{len(v)} chars")

    print("Card last 6 digits, per card (Enter skips; only needed where a "
          "bank uses card digits, e.g. HSBC):")
    for suffix, label, _bank, _markers in CARDS:
        key = f"CARD_LAST6_{suffix}"
        current = re.sub(r"\D", "", existing.get(key, ""))
        keep = f" [saved …{current[-2:]}; Enter keeps]" if current else ""
        for _ in range(max_attempts):
            raw = getpass_fn(f"  {label} last 6 digits (hidden){keep}: ").strip()
            if not raw:
                break
            digits = re.sub(r"\D", "", raw)
            if 4 <= len(digits) <= 6:
                updates[key] = digits
                print(f"  ✓ {label} saved (…{digits[-2:]})")
                break
            print("  ✗ Enter 4-6 digits, or Enter to skip.")
        else:
            print(f"  ⚠ {label} skipped (invalid digits).")

    merged = {k: v for k, v in existing.items() if v}
    merged.update(updates)
    lines = [f"{k}={v}" for k, v in sorted(merged.items())]
    env_path.write_text("\n".join(lines) + "\n")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
    print(f"✓ Saved {len(updates)} value(s) to {env_path} (permissions 0600). "
          "Next: python fetch_statements.py --dry-run")
    return updates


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
    ap.add_argument("--setup", action="store_true",
                    help="Interactive setup: save name/DOB/card digits to local .env")
    ap.add_argument("--parse", action="store_true",
                    help="After fetch+unlock, run the SpendLens parser")
    args = ap.parse_args()
    if args.setup:
        run_setup()
        return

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
