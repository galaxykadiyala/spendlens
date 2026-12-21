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
import base64
import email
import getpass
import hashlib
import imaplib
import json
import os
import quopri
import re
import shutil
import socket
import sys
import time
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
# Body-only statements (e.g. Federal One: no PDF, amount in the email
# body) are recorded here so they still feed bills tracking.
BODY_STATEMENTS_PATH = ROOT / "data" / "body_statements.json"

# IMAP socket timeout: without one a stalled connection hangs forever with
# no output. 60s is generous for a header batch or one PDF part.
IMAP_TIMEOUT_SECONDS = 60
# Candidates scanned per batched FETCH (headers + BODYSTRUCTURE only).
SCAN_BATCH_SIZE = 25
PROGRESS_EVERY = 25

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
        # "federalbank" as a bare substring covers every Federal domain
        # variant (federalbank.co.in, mail.federalbank.co.in,
        # federalbank.com, ...) in both IMAP FROM search and sender
        # matching; the subject filter still requires a card marker.
        # Federal One is issued via the OneCard app and its statement
        # mail comes from statement@getonecard.app (body-only, no PDF).
        # The exact sender is listed here, and "federal" precedes
        # "onecard" in this registry, so bank_for_sender labels that
        # mail Federal One instead of generic OneCard.
        "senders": ["statement@getonecard.app", "federalbank",
                    "federal.bank.in"],
        "filename_markers": ["federal", "fedone"],
        "env": "PDF_PASSWORD_FEDERAL",
    },
    "sbi": {
        # SBI Card is the card subsidiary; sbi.co.in senders also mail
        # bank-account statements, so the subject pattern below requires
        # a card marker.
        "senders": ["sbicard.com", "sbicards.com", "sbi.co.in",
                    "sbi.bank.in"],
        "filename_markers": ["sbicard"],
        "env": "PDF_PASSWORD_SBI",
    },
    "kotak": {
        "senders": ["kotak.com", "kotak.bank.in"],
        "filename_markers": ["kotak"],
        "env": "PDF_PASSWORD_KOTAK",
    },
    "amex": {
        # Direct American Express only; Axis-issued Amex statements come
        # from Axis senders and stay under "axis".
        "senders": ["americanexpress.com", "aexp.com"],
        "filename_markers": ["amex", "americanexpress"],
        "env": "PDF_PASSWORD_AMEX",
    },
    "au": {
        "senders": ["aubank.in", "au.bank.in"],
        "filename_markers": ["aubank", "ausmallfinance"],
        "env": "PDF_PASSWORD_AU",
    },
    "onecard": {
        # Generic OneCard senders. statement@getonecard.app is claimed
        # by "federal" above (Federal One), so it never lands here.
        "senders": ["getonecard.app", "onecard.app"],
        "filename_markers": ["onecard"],
        "env": "PDF_PASSWORD_ONECARD",
    },
    "sc": {
        # Card eStatement subjects may have no "credit card" wording;
        # the IN-CC marker in the subject ID identifies them as card
        # (not account) statements. See CARD_SUBJECT_PATTERNS.
        "senders": ["global.e-statement-in@sc.com", "sc.com",
                    "standardchartered.com", "sc.bank.in"],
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
    ("AXIS_HORIZON", "Axis Horizon", "axis",
     ["horizon", "interactiveoneglance", "oneglance"]),
    ("AXIS_AMEX_PRIVILEGE", "Axis Amex Privilege", "axis",
     ["amex", "privilege"]),
    ("FEDERAL_ONE", "Federal One", "federal", ["federal"]),
    ("STANDARD_CHARTERED", "Standard Chartered", "sc",
     ["standardchartered", "stanchart", "ultimate", "incc"]),
    ("SBI_CARD", "SBI Card", "sbi", ["sbicard", "sbi"]),
    ("KOTAK", "Kotak", "kotak", ["kotak"]),
    # After the Axis Amex entry above: an unscoped "amex" subject keeps
    # mapping to Axis; bank-scoped detection (bank="amex") finds this.
    ("AMEX", "Amex", "amex", ["amex", "americanexpress"]),
    ("AU_SMALL_FINANCE", "AU Small Finance", "au",
     ["aubank", "ausmallfinance"]),
    ("ONECARD", "OneCard", "onecard", ["onecard"]),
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
# Non-card / overlapping statements seen in real mailboxes. Combined Email
# Statement is the HDFC bank-account statement, not a credit card. Year-End
# overlaps the monthly card statements (double-count risk, see README), so
# it is opt-in via --include-year-end.
COMBINED_SUBJECT_RE = re.compile(r"combined (email )?statement", re.IGNORECASE)
YEAR_END_SUBJECT_RE = re.compile(r"year[\s-]*end statement", re.IGNORECASE)
# Attachments that ride along with a statement email but are not statements.
ATTACHMENT_EXCLUDE_RE = re.compile(
    r"most important terms|terms (and|&) conditions|\bmitc\b|key fact|"
    r"schedule of charges|welcome (letter|kit)|cardmember agreement|"
    r"product features|fees and charges",
    re.IGNORECASE,
)


# Per-bank allow patterns: a statement subject must carry a credit-card
# marker (card name or "credit card"), not just the word "statement" —
# every bank also emails bank-account statements (HDFC Combined, ICICI
# "ICICI Bank Statement from ... to ...", ...), which must not be fetched.
CARD_SUBJECT_PATTERNS = {
    "hdfc": r"diners|swiggy|credit card",
    "hsbc": r"credit card|live\+",
    "idfc": r"credit card|power ?plus|first select|first power",
    "rbl": r"credit card|indianoil|xtra",
    "icici": r"amazon pay|credit card",
    "indusind": r"credit card",
    "axis": r"credit card|one glance|horizon|amex",
    # Federal One is the card name ("Federal Bank One Credit Card
    # statement for <Month YYYY>"); Signet/Imperio/Celesta are
    # Federal's other card lines. A bank-account statement subject
    # carries none of these.
    "federal": r"credit card|federal bank one|federal one|one card|signet|imperio|celesta",
    # SC card eStatements have no "credit card" wording: "Your eStatement
    # for Nov is now available ID:<IN-CC-E-...>". The IN-CC marker in the
    # ID is the discriminator — an account eStatement would carry a
    # different ID pattern and stays excluded.
    "sc": r"credit card|ultimate|in-cc",
    # New banks: require an explicit card marker so bank-account
    # statements from the same sender domains stay excluded. Patterns
    # are generic and unverified against real statement mail.
    "sbi": r"sbi card|credit card",
    "kotak": r"credit card",
    "amex": r"credit card|card statement|american express",
    "au": r"credit card",
    "onecard": r"onecard|credit card",
}
_CARD_SUBJECT_RES = {bank: re.compile(pat, re.IGNORECASE)
                     for bank, pat in CARD_SUBJECT_PATTERNS.items()}
_GENERIC_CARD_RE = re.compile(
    r"credit card|card statement|one glance|diners|swiggy|amazon pay|"
    r"live\+|indianoil", re.IGNORECASE)


def classify_subject(subject, include_year_end=False, bank=None):
    """Return (keep, reason). Reason names the exclusion category."""
    if not subject:
        return False, "no subject"
    if COMBINED_SUBJECT_RE.search(subject):
        return False, "bank-account combined statement"
    if YEAR_END_SUBJECT_RE.search(subject) and not include_year_end:
        return False, "year-end statement (overlaps monthly)"
    if SUBJECT_EXCLUDE_RE.search(subject):
        return False, "payment/alert/offer mail"
    if not STATEMENT_SUBJECT_RE.search(subject):
        return False, "not a statement subject"
    allow = _CARD_SUBJECT_RES.get(bank, _GENERIC_CARD_RE)
    if not allow.search(subject):
        return False, "no credit-card marker (likely bank-account statement)"
    return True, ""


def is_statement_attachment(filename):
    """False for MITC/terms/key-facts PDFs attached to statement emails."""
    return not ATTACHMENT_EXCLUDE_RE.search(filename or "")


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


def is_statement_subject(subject, include_year_end=False, bank=None):
    return classify_subject(subject, include_year_end, bank)[0]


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
    try:
        conn = imaplib.IMAP4_SSL("imap.gmail.com", 993,
                                 timeout=IMAP_TIMEOUT_SECONDS)
        conn.login(user, app_password)
    except imaplib.IMAP4.error as exc:
        sys.exit(imap_login_error_message(user, app_password, exc))
    except (TimeoutError, socket.timeout, OSError) as exc:
        sys.exit(imap_timeout_message(exc))
    return conn


def imap_timeout_message(exc=None):
    """Clear timeout text with the resume hint; manifest makes re-run safe."""
    detail = f" ({exc})" if exc else ""
    return (
        f"✗ Gmail IMAP timed out after {IMAP_TIMEOUT_SECONDS}s{detail}.\n"
        "  Nothing is lost: already-downloaded statements are recorded in "
        "the manifest, so just re-run the same command and it resumes "
        "where it left off.\n"
        "  If it keeps timing out, check your connection and try "
        "--bank <bank> to fetch one bank at a time."
    )


def imap_login_error_message(user, app_password, exc):
    """Actionable login-failure text; never includes the password itself."""
    detail = str(exc).strip()
    if app_password:
        detail = detail.replace(app_password, "***")
    lines = [
        "✗ Gmail IMAP login failed.",
        f"  Address in .env: {_mask_email(user)}",
        f"  App password length: {len(app_password)} chars "
        "(a Google app password is 16, spaces removed).",
    ]
    if detail:
        lines.append(f"  Gmail said: {detail}")
    if len(app_password) != 16:
        lines.append(
            "  That length is wrong for an app password — create a fresh "
            "one at https://myaccount.google.com/apppasswords and re-run "
            "--setup. Your normal Google password will not work here.")
    elif "AUTHENTICATIONFAILED" in detail.upper() or "Invalid credentials" in detail:
        lines.append(
            "  Length looks right, so the password itself was rejected: "
            "it may have been revoked (Google password change, or 2-Step "
            "Verification toggled), or created under a different Google "
            "account than GMAIL_ADDRESS. Delete it, create a fresh app "
            "password under that exact account, and re-run --setup.")
    else:
        lines.append(
            "  Check GMAIL_ADDRESS is the account the app password was "
            "created under, 2-Step Verification is on, and IMAP is enabled "
            "in Gmail Settings → See all settings → Forwarding and POP/IMAP.")
    return "\n".join(lines)


def _progress(message):
    print(message, flush=True)


class ImapSearchError(Exception):
    """Gmail rejected/throttled a SEARCH even after retries."""


def _or_search_key(key, values):
    """IMAP OR chain for one key: OR FROM "a" (OR FROM "b" FROM "c")."""
    quoted = [f'{key} "{v}"' for v in values]
    expr = quoted[-1]
    for item in reversed(quoted[:-1]):
        expr = f"OR {item} ({expr})" if "OR " in expr else f"OR {item} {expr}"
    return f"({expr})" if len(quoted) > 1 else expr


def bank_search_criteria(bank, since):
    """One SEARCH criteria per bank: any sender, any subject term.

    SUBJECT narrows server-side: without it every bank email is a
    "candidate" (2000+ in a real mailbox). "eStatement" (one word)
    included explicitly: Gmail subject tokenisation may not match it
    via "statement". No attachment filter: some banks send the amount
    in the body with no PDF, and a non-standard search key makes Gmail
    answer BAD, which after enough repetitions ends the session with
    "Too many protocol errors".
    """
    senders = _or_search_key("FROM", BANKS[bank]["senders"])
    subjects = _or_search_key(
        "SUBJECT", ("statement", "e-statement", "eStatement"))
    return f'(SINCE {since.strftime("%d-%b-%Y")} {senders} {subjects})'


def imap_search_error_message(exc=None):
    detail = f" ({exc})" if exc else ""
    return (
        f"✗ Gmail IMAP search timed out or failed{detail}.\n"
        "  Gmail throttles or drops sessions that issue too many search "
        "commands; this is not a password problem.\n"
        "  Wait a few minutes and re-run the same command — the manifest "
        "means it resumes where it left off — or fetch one bank at a "
        "time with --bank <bank>."
    )


def search_statement_messages(conn, banks, since, progress=None,
                              reconnect=None, sleep=time.sleep,
                              conn_holder=None, retries=2):
    """Return [(uid, bank)] for candidate statement emails.

    One SEARCH per bank, sequentially, UIDs unioned and de-duplicated.
    The previous per-sender-per-subject-term loop issued dozens of
    searches (each first with a non-standard key Gmail rejects), and
    Gmail eventually dropped the session with "Too many protocol
    errors" — while a single-bank run worked fine. A failed search is
    retried with backoff, reconnecting first when a reconnect callable
    is supplied (a dropped session cannot be reused).
    """
    progress = progress or (lambda *_: None)
    conn.select("INBOX", readonly=True)
    seen_uids, results = set(), []
    for bank in banks:
        progress(f"  searching {bank}…")
        criteria = bank_search_criteria(bank, since)
        data = None
        for attempt in range(retries + 1):
            try:
                status, data = conn.uid("SEARCH", None, criteria)
                if status != "OK":
                    raise imaplib.IMAP4.error(
                        f"SEARCH {bank} returned {status}")
                break
            except (imaplib.IMAP4.error, TimeoutError, socket.timeout,
                    OSError) as exc:
                if attempt >= retries:
                    raise ImapSearchError(str(exc)) from exc
                delay = 2 * (attempt + 1)
                progress(f"  {bank} search failed ({exc}); "
                         f"retrying in {delay}s…")
                sleep(delay)
                if reconnect is not None:
                    conn = reconnect()
                    conn.select("INBOX", readonly=True)
                    if conn_holder is not None:
                        conn_holder["conn"] = conn
        found = 0
        if data and data[0]:
            for uid in data[0].split():
                uid = uid.decode()
                if uid not in seen_uids:
                    seen_uids.add(uid)
                    results.append((uid, bank))
                    found += 1
        progress(f"  {bank}: {found} candidate email(s)")
    return results


# --------------------------------------------------------------------------- #
# Header + BODYSTRUCTURE scan. The old code FETCHed RFC822 (the whole
# message, PDF attachments included) for every candidate, one round trip
# each, even in --dry-run: 195 candidates meant downloading every statement
# just to print a preview, silently, with no timeout. Now the scan fetches
# only headers + BODYSTRUCTURE (attachment names/sizes/sections) in
# batches, and attachment bodies are fetched part-by-part only in a real
# run, only for messages that pass the subject filter.
# --------------------------------------------------------------------------- #
_HEADER_FIELDS = "(FROM SUBJECT DATE)"
SCAN_FETCH_ITEMS = f"(UID BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS {_HEADER_FIELDS}])"


def _parse_sexpr(text, pos=0):
    """Parse one IMAP S-expression at pos; return (node, next_pos).

    NIL -> None, numbers -> int, quoted strings unescaped, lists -> list.
    """
    while pos < len(text) and text[pos] in " \t\r\n":
        pos += 1
    if pos >= len(text):
        return None, pos
    ch = text[pos]
    if ch == "(":
        items, pos = [], pos + 1
        while True:
            while pos < len(text) and text[pos] in " \t\r\n":
                pos += 1
            if pos < len(text) and text[pos] == ")":
                return items, pos + 1
            item, pos = _parse_sexpr(text, pos)
            items.append(item)
    if ch == '"':
        out, pos = [], pos + 1
        while pos < len(text) and text[pos] != '"':
            if text[pos] == "\\" and pos + 1 < len(text):
                pos += 1
            out.append(text[pos])
            pos += 1
        return "".join(out), pos + 1
    m = re.match(r"[^\s()]+", text[pos:])
    token = m.group(0)
    pos += len(token)
    if token.upper() == "NIL":
        return None, pos
    return (int(token) if token.isdigit() else token), pos


def _params_dict(node):
    """IMAP parameter list ('name' 'x.pdf' 'charset' 'utf-8') -> dict."""
    out = {}
    if isinstance(node, list):
        for i in range(0, len(node) - 1, 2):
            if isinstance(node[i], str) and isinstance(node[i + 1], str):
                out[node[i].lower()] = node[i + 1]
    return out


def _leaf_filename(leaf):
    """Attachment filename from a BODYSTRUCTURE leaf, or ''."""
    params = _params_dict(leaf[2]) if len(leaf) > 2 else {}
    if params.get("name"):
        return params["name"]
    # Disposition ("attachment" ("filename" "x.pdf")) sits after the size,
    # at a type-dependent index; scan the tail for it.
    for item in leaf[7:]:
        if (isinstance(item, list) and item
                and isinstance(item[0], str)
                and item[0].lower() in ("attachment", "inline")):
            disp = _params_dict(item[1]) if len(item) > 1 else {}
            if disp.get("filename"):
                return disp["filename"]
    return ""


def parts_from_bodystructure(node, prefix=""):
    """Flatten BODYSTRUCTURE into part dicts with IMAP section numbers.

    Each part: section, content_type, filename, encoding, size (encoded
    octets), charset. Multipart children are 1, 2, ...; nested 2.1, 2.2.
    A single-part message gets section '' (fetch BODY[TEXT]).
    """
    if not isinstance(node, list) or not node:
        return []
    if isinstance(node[0], list):  # multipart: leading lists are children
        parts = []
        children = [c for c in node if isinstance(c, list)]
        # The parameter/disposition lists after the subtype also are lists;
        # children are only the leading run before the subtype string.
        children = []
        for item in node:
            if isinstance(item, list):
                children.append(item)
            else:
                break
        for i, child in enumerate(children, 1):
            section = f"{prefix}.{i}" if prefix else str(i)
            parts.extend(parts_from_bodystructure(child, section))
        return parts
    # Leaf: type subtype params id description encoding size ...
    maintype = str(node[0]).lower() if node else ""
    subtype = str(node[1]).lower() if len(node) > 1 and node[1] else ""
    params = _params_dict(node[2]) if len(node) > 2 else {}
    return [{
        "section": prefix,
        "content_type": f"{maintype}/{subtype}",
        "filename": _decode(_leaf_filename(node)),
        "encoding": (str(node[5]).lower() if len(node) > 5 and node[5] else ""),
        "size": node[6] if len(node) > 6 and isinstance(node[6], int) else 0,
        "charset": params.get("charset", "utf-8"),
    }]


def _structure_from_meta(meta_text):
    idx = meta_text.upper().find("BODYSTRUCTURE")
    if idx < 0:
        return []
    start = meta_text.find("(", idx)
    if start < 0:
        return []
    node, _ = _parse_sexpr(meta_text, start)
    return parts_from_bodystructure(node)


def parse_scan_fetch(data):
    """Parse a batched header+BODYSTRUCTURE FETCH response.

    Returns {uid: {"headers": email.message.Message, "parts": [...]}}.
    Handles both item orders (BODYSTRUCTURE before/after the header
    literal); imaplib returns each literal as (meta, bytes) plus a
    trailing bytes item with the rest of that message's meta.
    """
    out, current_uid = {}, None
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0].decode("utf-8", errors="replace") \
                if isinstance(item[0], bytes) else str(item[0])
            m = re.search(r"UID (\d+)", meta)
            current_uid = m.group(1) if m else current_uid
            if current_uid is None:
                continue
            entry = out.setdefault(current_uid, {"headers": None, "parts": []})
            entry["headers"] = email.message_from_bytes(item[1])
            parts = _structure_from_meta(meta)
            if parts:
                entry["parts"] = parts
        elif isinstance(item, bytes):
            meta = item.decode("utf-8", errors="replace")
            m = re.search(r"UID (\d+)", meta)
            uid = m.group(1) if m else current_uid
            if uid is None:
                continue
            entry = out.setdefault(uid, {"headers": None, "parts": []})
            parts = _structure_from_meta(meta)
            if parts:
                entry["parts"] = parts
    return out


def scan_candidates(conn, uids, progress=_progress):
    """Batched header+BODYSTRUCTURE scan. Never downloads bodies.

    Returns {uid: {"headers": Message, "parts": [...]}} and prints
    progress every PROGRESS_EVERY messages (and at the end).
    """
    scanned = {}
    total = len(uids)
    for start in range(0, total, SCAN_BATCH_SIZE):
        batch = uids[start:start + SCAN_BATCH_SIZE]
        status, data = conn.uid("FETCH", ",".join(batch), SCAN_FETCH_ITEMS)
        if status == "OK":
            scanned.update(parse_scan_fetch(data))
        done = min(start + len(batch), total)
        if done % PROGRESS_EVERY == 0 or done == total:
            progress(f"  scanned {done}/{total} candidate email(s)…")
    return scanned


def fetch_part(conn, uid, section, encoding=""):
    """Download one MIME part (BODY.PEEK[section]) and decode it."""
    item = f"(BODY.PEEK[{section}])" if section else "(BODY.PEEK[TEXT])"
    status, data = conn.uid("FETCH", uid, item)
    if status != "OK" or not data:
        return None
    raw = None
    for entry in data:
        if isinstance(entry, tuple) and len(entry) >= 2:
            raw = entry[1]
            break
    if raw is None:
        return None
    enc = (encoding or "").lower()
    if enc == "base64":
        return base64.b64decode(re.sub(rb"\s+", b"", raw))
    if enc == "quoted-printable":
        return quopri.decodestring(raw)
    return raw


def fetch_text_body(conn, uid, parts):
    """Text body of a message (text/plain preferred, else stripped HTML).

    Text parts only — never attachments. Used for the password hint and
    for body-only statements (no PDF, amount in the body).
    """
    for wanted in ("text/plain", "text/html"):
        texts = []
        for part in parts:
            if part["content_type"] != wanted or part["filename"]:
                continue
            payload = fetch_part(conn, uid, part["section"], part["encoding"])
            if not payload:
                continue
            text = payload.decode(part.get("charset") or "utf-8",
                                  errors="replace")
            if wanted == "text/html":
                text = re.sub(r"<[^>]+>", " ", text)
            texts.append(text)
        if texts:
            return "\n".join(texts)
    return ""


def fetch_password_hint(conn, uid, parts):
    """Password-format hint from text parts only — never attachments."""
    return hint_from_texts([fetch_text_body(conn, uid, parts)])


_AMOUNT = r"(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d{1,2})?)"


def _amount_after(patterns, text):
    for pat in patterns:
        m = re.search(pat + r"\s*[:\-]?\s*" + _AMOUNT, text, re.IGNORECASE)
        if m:
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def extract_statement_amounts(text):
    """Total/minimum due + due date from a statement email body.

    For body-only statements (Federal One sends no PDF; the amount is in
    the body). Returns dict with float amounts / ISO due date, values
    None when not parseable. Generic across banks.
    """
    flat = re.sub(r"\s+", " ", text or "")
    total = _amount_after([
        r"total amount due", r"total due", r"amount payable",
        r"total outstanding", r"outstanding amount",
    ], flat)
    minimum = _amount_after([
        r"minimum amount due", r"minimum due", r"min\.? amount due",
    ], flat)
    due_date = None
    m = re.search(
        r"(?:payment )?due date\s*[:\-]?\s*"
        r"(\d{1,2}[-/ ](?:\d{1,2}|[A-Za-z]{3,9})[-/ ]\d{2,4}|\d{4}-\d{2}-\d{2})",
        flat, re.IGNORECASE)
    if m:
        raw = m.group(1).replace("/", "-").replace(" ", "-")
        for fmt in ("%d-%m-%Y", "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d",
                    "%d-%m-%y"):
            try:
                due_date = datetime.strptime(raw, fmt).date().isoformat()
                break
            except ValueError:
                continue
    return {"total_due": total, "minimum_due": minimum,
            "due_date": due_date}


def record_body_statement(record):
    """Append a body-only statement to data/body_statements.json (dedup
    by Gmail UID). Returns True if newly recorded."""
    path = BODY_STATEMENTS_PATH
    existing = []
    if path.exists():
        try:
            existing = json.loads(path.read_text())
        except (ValueError, OSError):
            existing = []
    if any(r.get("uid") == record["uid"] for r in existing):
        return False
    existing.append(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existing, indent=2, sort_keys=True))
    return True


def hint_from_texts(texts):
    """Window of text around the first "password" mention.

    Format instructions often span several sentences (rule, then an
    example), so capture a window rather than a single sentence.
    """
    body = re.sub(r"\s+", " ", " ".join(texts))
    m = re.search(r"password", body, re.IGNORECASE)
    if not m:
        return ""
    start = max(0, m.start() - 200)
    return body[start:m.start() + 600].strip()


def _card_label(bank, card):
    if card and card in CARD_BY_SUFFIX:
        return CARD_BY_SUFFIX[card][0]
    return f"{bank.upper()} (card not identified)"


def print_fetch_summary(planned, excluded, already, dry_run, per_card_cap=5,
                        body_statements=()):
    """Grouped counts + a few examples per card, never a full dump."""
    from collections import Counter, defaultdict
    verb = "would download" if dry_run else "downloaded"
    print(f"Statement PDFs to fetch: {len(planned)} ({verb})"
          + (f", {already} already fetched" if already else ""))
    by_card = defaultdict(list)
    for item in planned:
        by_card[_card_label(item["bank"], item["card"])].append(item)
    for label in sorted(by_card):
        items = sorted(by_card[label], key=lambda i: i["dest_name"])
        print(f"  {label}: {len(items)}")
        for item in items[:per_card_cap]:
            print(f"    - {item['dest_name']} ({item['size_kb']:.0f} KB)")
        if len(items) > per_card_cap:
            print(f"    … and {len(items) - per_card_cap} more")
    if body_statements:
        # No PDF attached; amount lives in the email body (Federal One).
        verb = "would record" if dry_run else "recorded"
        print(f"Body-only statements ({verb} to "
              f"data/body_statements.json): {len(body_statements)}")
        for rec in sorted(body_statements,
                          key=lambda r: (r["bank"], r["date"])):
            amount = (f"₹{rec['total_due']:,.2f}"
                      if rec.get("total_due") is not None
                      else "amount not parseable")
            due = f", due {rec['due_date']}" if rec.get("due_date") else ""
            print(f"  {_card_label(rec['bank'], rec.get('card'))} "
                  f"{rec['date']}: {amount}{due} — {rec['subject']}")
    if excluded:
        print("Excluded:")
        for reason, count in Counter(excluded).most_common():
            print(f"  {reason}: {count}")


def fetch_from_gmail(banks, since, manifest, dry_run=False,
                     include_year_end=False, conn=None, progress=_progress):
    """Download new statement PDFs to LOCKED_DIR. Returns count downloaded.

    Only monthly credit-card statements: bank-account combined statements,
    year-end summaries (unless include_year_end), payment/alert mail and
    non-statement attachments (MITC/terms/key facts) are excluded and
    counted in the summary. Axis "Interactive One Glance Statement" mail is
    kept: it is the monthly Axis Horizon card statement (the Amex Privilege
    statement arrives separately), and the parser handles Axis statements.

    Scan (headers + BODYSTRUCTURE, batched) is separate from download
    (one BODY.PEEK[section] per PDF): --dry-run therefore never downloads
    an attachment body, and progress prints throughout both phases.
    """
    own_conn = conn is None
    if own_conn:
        conn = imap_connect()
    planned, excluded, already = [], [], 0
    timed_out = False
    try:
        progress(f"Searching Gmail for statement emails since "
                 f"{since.isoformat()}…")
        holder = {}
        candidates = search_statement_messages(
            conn, banks, since, progress=progress,
            reconnect=imap_connect if own_conn else None,
            conn_holder=holder)
        conn = holder.get("conn", conn)
        progress(f"Gmail: {len(candidates)} candidate statement email(s) "
                 f"since {since.isoformat()}")
        todo = []
        for uid, bank_hint in candidates:
            if uid in manifest["messages"]:
                already += 1
            else:
                todo.append((uid, bank_hint))
        if already:
            progress(f"  {already} already fetched, skipping")
        scanned = scan_candidates(conn, [uid for uid, _ in todo],
                                  progress=progress) if todo else {}
        kept_messages = {}  # uid -> info, for body-only detection
        for uid, bank_hint in todo:
            entry = scanned.get(uid)
            if not entry or entry["headers"] is None:
                continue
            msg = entry["headers"]
            subject = _decode(msg.get("Subject", ""))
            bank = bank_for_sender(msg.get("From", "")) or bank_hint
            keep, reason = classify_subject(subject, include_year_end, bank)
            if not keep:
                excluded.append(reason)
                continue
            try:
                msg_date = email.utils.parsedate_to_datetime(msg.get("Date"))
                stamp = msg_date.strftime("%Y-%m-%d")
            except Exception:
                stamp = date.today().isoformat()
            kept_messages[uid] = {
                "bank": bank, "subject": subject, "stamp": stamp,
                "parts": entry["parts"],
                "card": detect_card(subject, bank),
            }
            for part in entry["parts"]:
                filename = safe_filename(part["filename"]) \
                    if part["filename"] else ""
                if (part["content_type"] != "application/pdf"
                        and not filename.lower().endswith(".pdf")):
                    continue
                if not filename:
                    filename = "statement.pdf"
                if not is_statement_attachment(filename):
                    excluded.append("non-statement attachment (terms/MITC/etc.)")
                    continue
                card = detect_card(f"{subject} {filename}", bank)
                prefix = f"{bank}_{card.lower()}" if card else bank
                # BODYSTRUCTURE size is encoded octets; base64 inflates ~4/3.
                approx = part["size"] * (0.75 if part["encoding"] == "base64"
                                         else 1)
                planned.append({
                    "uid": uid, "bank": bank, "card": card,
                    "subject": subject, "section": part["section"],
                    "encoding": part["encoding"], "parts": entry["parts"],
                    "dest_name": f"{prefix}_{stamp}_{filename}",
                    "prefix": prefix, "stamp": stamp, "filename": filename,
                    "size_kb": approx / 1024,
                })
        # Body-only statements: kept subject but no statement PDF (e.g.
        # Federal One — amount is in the email body). Fetch the text
        # body (small, never attachments) and extract amounts; dry-run
        # lists them with the amount, a real run records them to
        # data/body_statements.json + manifest so re-runs skip them.
        planned_uids = {item["uid"] for item in planned}
        body_statements = []
        for uid, info in kept_messages.items():
            if uid in planned_uids:
                continue
            amounts = extract_statement_amounts(
                fetch_text_body(conn, uid, info["parts"]))
            body_statements.append({
                "uid": uid, "bank": info["bank"], "card": info["card"],
                "subject": info["subject"], "date": info["stamp"],
                **amounts,
            })
        print_fetch_summary(planned, excluded, already, dry_run,
                            body_statements=body_statements)
        if dry_run:
            return len(planned)
        for rec in body_statements:
            record_body_statement(rec)
            manifest["messages"].setdefault(rec["uid"], {
                "bank": rec["bank"], "subject": rec["subject"],
                "files": [], "body_statement": True,
                "total_due": rec["total_due"],
                "minimum_due": rec["minimum_due"],
                "due_date": rec["due_date"],
            })
            save_manifest(manifest)
        downloaded, hints = 0, {}
        for i, item in enumerate(planned, 1):
            progress(f"  downloading {i}/{len(planned)} {item['dest_name']} "
                     f"({item['size_kb']:.0f} KB)…")
            if item["uid"] not in hints:
                hints[item["uid"]] = fetch_password_hint(
                    conn, item["uid"], item["parts"])
            payload = fetch_part(conn, item["uid"], item["section"],
                                 item["encoding"])
            if not payload:
                progress(f"  ✗ {item['dest_name']}: download came back empty, "
                         "skipping (re-run to retry)")
                continue
            digest = sha256_bytes(payload)
            if digest in manifest["files"]:
                already += 1
                continue
            dest_name = item["dest_name"]
            dest = LOCKED_DIR / dest_name
            if dest.exists() and sha256_bytes(dest.read_bytes()) != digest:
                dest_name = (f"{item['prefix']}_{item['stamp']}_"
                             f"{digest[:8]}_{item['filename']}")
                dest = LOCKED_DIR / dest_name
            LOCKED_DIR.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(payload)
            manifest["files"][digest] = {
                "file": dest_name, "bank": item["bank"],
                "card": item["card"], "hint": hints[item["uid"]],
                "subject": item["subject"],
                "fetched": datetime.now().isoformat(),
            }
            entry = manifest["messages"].setdefault(
                item["uid"], {"bank": item["bank"],
                              "subject": item["subject"], "files": []})
            if dest_name not in entry["files"]:
                entry["files"].append(dest_name)
            # Save after every file: a timeout/crash mid-run resumes
            # instead of re-downloading everything.
            save_manifest(manifest)
            downloaded += 1
        return downloaded
    except ImapSearchError as exc:
        timed_out = True
        sys.exit(imap_search_error_message(exc))
    except (TimeoutError, socket.timeout) as exc:
        timed_out = True
        sys.exit(imap_timeout_message(exc))
    except imaplib.IMAP4.abort as exc:
        timed_out = True
        if "protocol" in str(exc).lower():
            sys.exit(imap_search_error_message(exc))
        sys.exit(imap_timeout_message(exc))
    finally:
        if own_conn and not timed_out:
            try:
                conn.logout()
            except Exception:
                pass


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
        for key in (f"CARD_LAST8_{suffix}", f"CARD_LAST6_{suffix}",
                    f"CARD_LAST4_{suffix}"):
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
    return [cand for _label, cand in candidate_passwords_labeled(
        bank, identity, hint=hint, card=card, subject=subject,
        filename=filename)]


def candidate_passwords_labeled(bank, identity, hint=None, card=None,
                                subject=None, filename=None):
    """Like candidate_passwords, but each entry is (family label, value).

    Labels describe the format only (e.g. "DOB+last6") and are safe to
    print in diagnostics; values are secrets and must never be logged.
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
    for label, cand in ordered_all:
        if cand and cand not in seen:
            seen.add(cand)
            out.append((label, cand))
    return out[:96]


def _candidates_for_digits(bank, identity, hint, digits, first, last,
                           compact, d, f4u, f4l, l4u, l4l):
    last4, last6, last8 = digits[-4:], digits[-6:], digits[-8:]
    c4u, c4l = compact[:4].upper(), compact[:4].lower()
    f2u, f2l = first[:2].upper(), first[:2].lower()

    known = {
        # HDFC: first 4 letters of name (upper) + DDMM of DOB
        "hdfc": [("name4-upper+DDMM", f4u + d["DDMM"]),
                 ("name4-lower+DDMM", f4l + d["DDMM"])],
        # HSBC India formats seen in statement mail over the years:
        # DDMMYY+last6, DOB+last6, and the older last4 + name4(lower) + DDMM.
        "hsbc": [("DDMMYY+last6", d["DDMMYY"] + last6),
                 ("DDMMYY+last4", d["DDMMYY"] + last4),
                 ("last6+DDMMYY", last6 + d["DDMMYY"]),
                 ("DOB+last6", d["DDMMYYYY"] + last6),
                 ("DOB+last4", d["DDMMYYYY"] + last4),
                 ("last4+name4-lower+DDMM", last4 + f4l + d["DDMM"]),
                 ("last4+name4-upper+DDMM", last4 + f4u + d["DDMM"]),
                 ("last4+compact-name4-lower+DDMM", last4 + c4l + d["DDMM"]),
                 ("last6+DOB", last6 + d["DDMMYYYY"]),
                 ("last4+DOB", last4 + d["DDMMYYYY"]),
                 ("name2-lower+DDMM+last4", f2l + d["DDMM"] + last4),
                 ("name2-upper+DDMM+last4", f2u + d["DDMM"] + last4),
                 ("card-initials+last8", "HLCC" + last8),
                 ("card-initials+last6", "HLCC" + last6)],
        # ICICI: first 4 letters of name (lower) + DDMM
        "icici": [("name4-lower+DDMM", f4l + d["DDMM"]),
                  ("name4-upper+DDMM", f4u + d["DDMM"])],
        # Axis: first 4 letters of name (upper) + DDMM
        "axis": [("name4-upper+DDMM", f4u + d["DDMM"]),
                 ("name4-lower+DDMM", f4l + d["DDMM"])],
        # IDFC FIRST: reports vary by channel; cover the published
        # name/DOB combinations plus card-digit combinations.
        "idfc": [("DDMM", d["DDMM"]),
                 ("MMDD", d["MMDD"]),
                 ("name4-upper+DDMM", f4u + d["DDMM"]),
                 ("name4-upper+DOB", f4u + d["DDMMYYYY"]),
                 ("DOB", d["DDMMYYYY"]),
                 ("name4-lower+DDMM", f4l + d["DDMM"]),
                 ("name4-lower+DOB", f4l + d["DDMMYYYY"]),
                 ("compact-name4-upper+DDMM", c4u + d["DDMM"]),
                 ("surname4-upper+DDMM", l4u + d["DDMM"]),
                 ("name4-upper+DDMMYY", f4u + d["DDMMYY"]),
                 ("last4+DDMM", last4 + d["DDMM"]),
                 ("DDMM+last4", d["DDMM"] + last4),
                 ("name4-upper+last4", f4u + last4),
                 ("last4+name4-lower+DDMM", last4 + f4l + d["DDMM"]),
                 ("name4-upper+DDMM+last4", f4u + d["DDMM"] + last4),
                 ("DOB+last4", d["DDMMYYYY"] + last4),
                 ("last4+DOB", last4 + d["DDMMYYYY"]),
                 ("DOB+last6", d["DDMMYYYY"] + last6)],
        "rbl": [("name4-upper+DDMM", f4u + d["DDMM"]),
                ("DOB+last4", d["DDMMYYYY"] + last4)],
        "indusind": [("DOB+last4", d["DDMMYYYY"] + last4),
                     ("name4-upper+DDMM", f4u + d["DDMM"])],
        "sc": [("DOB+last4", d["DDMMYYYY"] + last4),
               ("name4-upper+DDMM", f4u + d["DDMM"])],
        "federal": [("name4-upper+DDMM", f4u + d["DDMM"]),
                    ("DOB", d["DDMMYYYY"])],
    }
    generic = [
        ("name4-upper+DDMM", f4u + d["DDMM"]),
        ("name4-lower+DDMM", f4l + d["DDMM"]),
        ("surname4-upper+DDMM", l4u + d["DDMM"]),
        ("surname4-lower+DDMM", l4l + d["DDMM"]),
        ("compact-name4-upper+DDMM", c4u + d["DDMM"]),
        ("compact-name4-lower+DDMM", c4l + d["DDMM"]),
        ("first-name-upper+DDMM", first.upper() + d["DDMM"]),
        ("first-name-lower+DDMM", first.lower() + d["DDMM"]),
        ("name4-upper+DOB", f4u + d["DDMMYYYY"]),
        ("name4-lower+DOB", f4l + d["DDMMYYYY"]),
        ("DDMM+name4-upper", d["DDMM"] + f4u),
        ("DDMM+name4-lower", d["DDMM"] + f4l),
        ("DOB", d["DDMMYYYY"]),
        ("DDMM", d["DDMM"]),
        ("MMDD", d["MMDD"]),
        ("DOB-YYYYMMDD", d["YYYYMMDD"]),
        ("DOB-DDMMYY", d["DDMMYY"]),
        ("DOB+last4", d["DDMMYYYY"] + last4),
        ("DOB+last6", d["DDMMYYYY"] + last6),
        ("DDMMYY+last6", d["DDMMYY"] + last6),
        ("DDMMYY+last4", d["DDMMYY"] + last4),
        ("last6+DDMMYY", last6 + d["DDMMYY"]),
        ("last4+DOB", last4 + d["DDMMYYYY"]),
        ("last6+DOB", last6 + d["DDMMYYYY"]),
        ("name4-upper+last4", f4u + last4),
        ("name4-lower+last4", f4l + last4),
        ("last4+DDMM", last4 + d["DDMM"]),
        ("DDMM+last4", d["DDMM"] + last4),
        ("last4+name4-lower+DDMM", last4 + f4l + d["DDMM"]),
        ("last4+name4-upper+DDMM", last4 + f4u + d["DDMM"]),
        ("name4-upper+DDMM+last4", f4u + d["DDMM"] + last4),
        ("name4-lower+DDMM+last4", f4l + d["DDMM"] + last4),
        ("name4-upper+DDMMYY", f4u + d["DDMMYY"]),
        ("first-name-capitalised+DDMM", first.capitalize() + d["DDMM"]),
        ("name4-upper+DDMMM", f4u + d["DDMMM"]),
        ("DDMMM+name4-upper", d["DDMMM"] + f4u),
    ]
    # Only include digit-bearing candidates when enough digits are
    # configured: digits[-6:] of a 4-digit value is just those 4 digits,
    # which would silently produce a wrong candidate mislabeled last6.
    def _digits_ok(label):
        for need in (8, 6, 4):
            if f"last{need}" in label:
                return len(digits) >= need
        return True
    generic = [(label, cand) for label, cand in generic if _digits_ok(label)]
    known = {b: [(label, cand) for label, cand in items if _digits_ok(label)]
             for b, items in known.items()}
    hint_labeled = [("email-hint", cand) for cand in
                    hint_candidates(hint, identity, bank, digits=digits)]
    return hint_labeled + known.get(bank, []) + generic


def hint_candidates(hint, identity, bank, digits=None):
    """Parse a password-format hint from the statement email body.

    Recognises common phrasings, e.g. "first four letters of your name in
    capital followed by date and month of birth", "last 4 digits of the
    card number followed by the first 4 letters of your name followed by
    your date and month of birth", "date of birth in DDMMYYYY format
    followed by last 6 digits of your card". Element order follows the
    order the hint mentions them. Returns [] when nothing recognisable.
    """
    if not hint or not identity:
        return []
    h = hint.lower()
    if "password" not in h:
        return []
    first, last, compact = _name_parts(identity["name"])
    d = _dob_formats(identity["dob"])
    if digits is None:
        digits = identity["last_digits"].get(bank, "")
    last4, last6, last8 = digits[-4:], digits[-6:], digits[-8:]

    upper = bool(re.search(r"capital|upper|block letters", h))
    lower = bool(re.search(r"lower|small letters", h))

    def cased(text):
        if upper and not lower:
            return [text.upper()]
        if lower and not upper:
            return [text.lower()]
        return [text.lower(), text.upper()]

    name_bits = []
    m = re.search(r"first (two|2|four|4|five|5) (letters|characters)", h)
    if m:
        count = {"two": 2, "2": 2, "four": 4, "4": 4,
                 "five": 5, "5": 5}[m.group(1)]
        base = last if ("surname" in h or "last name" in h) else first
        name_bits = cased(base[:count])
        # "ignoring spaces" style hints take letters across the full name.
        if "space" in h or "initial" in h:
            name_bits += [c for c in cased(compact[:count])
                          if c not in name_bits]
    elif "first name" in h:
        name_bits = cased(first)
    elif "surname" in h or "last name" in h:
        name_bits = cased(last)

    dob_bit = ""
    if "ddmmyyyy" in h:
        dob_bit = d["DDMMYYYY"]
    elif "yyyymmdd" in h:
        dob_bit = d["YYYYMMDD"]
    elif "ddmmyy" in h:
        dob_bit = d["DDMMYY"]
    elif re.search(r"date and month|day and month|ddmm|dd/mm", h):
        dob_bit = d["DDMM"]
    elif "date of birth" in h or "dob" in h or "birth" in h:
        dob_bit = d["DDMMYYYY"]

    digits_bit = ""
    if re.search(r"last (eight|8) digits", h):
        digits_bit = last8 if len(digits) >= 8 else ""
    elif re.search(r"last (six|6) digits", h):
        digits_bit = last6 if len(digits) >= 6 else ""
    elif re.search(r"last (four|4) digits", h):
        digits_bit = last4 if len(digits) >= 4 else ""

    def _pos(*keys):
        found = [h.find(k) for k in keys if h.find(k) >= 0]
        return min(found) if found else 10 ** 6

    # Each element: (mention position, [variants]).
    elements = [
        (_pos("first two", "first 2", "first four", "first 4",
              "first five", "first 5", "first name", "surname",
              "last name"), name_bits),
        (_pos("date of birth", "dob", "date and month", "day and month",
              "ddmmyyyy", "ddmm", "birth"),
         [dob_bit] if dob_bit else []),
        (_pos("last eight", "last 8", "last six", "last 6",
              "last four", "last 4"),
         [digits_bit] if digits_bit else []),
    ]
    elements = [(pos, variants) for pos, variants in elements if variants]
    if not elements:
        return []
    elements.sort(key=lambda item: item[0])
    combos = [""]
    for _posn, variants in elements:
        combos = [prefix + variant for prefix in combos
                  for variant in variants]
    out = list(combos)
    # Natural-order fallbacks in case mention order was misread.
    name_bit = name_bits[0] if name_bits else ""
    for alt in (name_bit + dob_bit, dob_bit + digits_bit,
                digits_bit + name_bit + dob_bit,
                name_bit + dob_bit + digits_bit):
        if alt and alt not in out:
            out.append(alt)
    return [c for c in out if c]


def extract_password_hint(msg):
    """Pull the password-format text from a statement email body."""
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
    return hint_from_texts(texts)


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
    diagnosed_banks = set()
    dry_listed = 0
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
        labeled = candidate_passwords_labeled(
            bank, identity, entry.get("hint", ""), card=entry.get("card"),
            subject=entry.get("subject", ""), filename=src.name) if bank else []
        derived = [cand for _label, cand in labeled]
        candidates = ([explicit] if explicit else []) + \
            [c for c in derived if c != explicit]
        if dry_run:
            label = bank or "unknown bank"
            have = ("explicit password set" if explicit else
                    f"{len(derived)} derived candidate(s)" if derived else
                    "NO password / identity in .env")
            if dry_listed < 10:
                print(f"  [dry-run] would unlock {src.name} [{label}, {have}]")
            dry_listed += 1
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
            # One diagnostic per bank: format families tried (labels only,
            # never values), whether an email hint was captured, and how
            # many card digits are configured. Failed files stay in the
            # locked folder and are retried on the next run.
            if bank and bank not in diagnosed_banks:
                diagnosed_banks.add(bank)
                families = []
                for label, _cand in labeled:
                    if label not in families:
                        families.append(label)
                digit_sets = _digit_sets(bank, identity, entry.get("card"))
                max_digits = max((len(x) for x in digit_sets), default=0)
                if max_digits >= 6:
                    digit_note = f"{max_digits} card digits configured"
                elif max_digits:
                    digit_note = (
                        f"only {max_digits} card digits configured — "
                        "formats needing last 6 digits (e.g. DDMMYY+last6) "
                        "were skipped; run --setup and enter the last 8 "
                        "digits of the card")
                else:
                    digit_note = ("NO card digits configured for this bank "
                                  "(run --setup)")
                hint_note = ("email password hint captured"
                             if entry.get("hint") else
                             "no email password hint captured")
                print(f"    tried {len(candidates)} candidate(s): "
                      f"{', '.join(families) or 'none'}")
                print(f"    {hint_note}; {digit_note}; identity "
                      f"{'present' if identity else 'MISSING'}")
            if dest.exists():  # partial write from a failed save
                dest.unlink()
    if dry_run and dry_listed > 10:
        print(f"  [dry-run] … and {dry_listed - 10} more to unlock "
              f"({dry_listed} total)")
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

    ask_required("STATEMENT_NAME", "Name as on card (e.g. ASHA RAO): ",
                 False, v_name, lambda v: f"{len(v)} chars")
    ask_required("STATEMENT_DOB", "Date of birth YYYY-MM-DD (hidden): ",
                 True, v_dob, lambda v: "hidden")
    ask_required("GMAIL_ADDRESS", "Gmail address: ",
                 False, v_gmail, _mask_email)
    ask_required("GMAIL_APP_PASSWORD", "Gmail app password (hidden): ",
                 True, v_app_pw, lambda v: f"{len(v)} chars")

    print("Card last 8 digits, per card (Enter skips; last 6 or 4 also "
          "accepted; only needed where a bank uses card digits):")
    for suffix, label, _bank, _markers in CARDS:
        current = ""
        for existing_key in (f"CARD_LAST8_{suffix}", f"CARD_LAST6_{suffix}",
                             f"CARD_LAST4_{suffix}"):
            current = re.sub(r"\D", "", existing.get(existing_key, ""))
            if current:
                break
        keep = f" [saved …{current[-2:]}; Enter keeps]" if current else ""
        for _ in range(max_attempts):
            raw = getpass_fn(f"  {label} last 8 digits (hidden){keep}: ").strip()
            if not raw:
                break
            digits = re.sub(r"\D", "", raw)
            if 4 <= len(digits) <= 8:
                key = f"CARD_LAST{len(digits) if len(digits) in (4, 6, 8) else 8}_{suffix}"
                updates[key] = digits
                print(f"  ✓ {label} saved (…{digits[-2:]})")
                break
            print("  ✗ Enter 4-8 digits, or Enter to skip.")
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
    ap.add_argument("--include-year-end", action="store_true",
                    help="Also fetch HDFC Year-End statements (overlaps "
                         "monthly statements; double-count risk)")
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
        n = fetch_from_gmail(banks, since, manifest, dry_run=args.dry_run,
                             include_year_end=args.include_year_end)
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
