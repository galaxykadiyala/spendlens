"""PDF statement parser for SpendLens — hardened edition.

All PDFs are assumed to be unlocked/unencrypted — no decryption is attempted.
For every bank we try two extraction strategies in order:

  Strategy A — pdfplumber table extraction (``page.extract_tables()``)
  Strategy B — raw text, line-by-line with regex (fallback if A finds nothing)

Every parser iterates **all** pages, runs inside a ``with pdfplumber.open(...)``
context manager (the pdf object is never stored outside the block), skips bad
rows instead of crashing, and de-duplicates before returning.

Public surface used by the rest of the app:
  - ``detect_and_parse(pdf_path)`` → list of enriched transaction dicts
  - ``parse_file(pdf_path)``       → {"ok", "card", "transactions", "error"}
  - ``detect_bank(pdf_path)``      → card name string ("" if unrecognized)
  - ``test_parser(pdf_path)``      → human-readable debug dump (no DB writes)
"""

import os
import re
import logging
from datetime import datetime, timedelta

import pdfplumber

try:
    from backend import categorizer
    from backend.txn_types import (
        aggregate as aggregate_types,
        classify_transaction,
        is_credit_type,
        normalize_type,
    )
except ImportError:  # running from inside backend/
    import categorizer
    from txn_types import (
        aggregate as aggregate_types,
        classify_transaction,
        is_credit_type,
        normalize_type,
    )

logger = logging.getLogger("spendlens.parser")

# Suppress noisy "Could not get FontBBox" warnings from the PDF backends without
# hiding real errors.
logging.getLogger("pdfplumber").setLevel(logging.ERROR)
logging.getLogger("pdfminer").setLevel(logging.ERROR)

# --------------------------------------------------------------------------- #
# Patterns
# --------------------------------------------------------------------------- #
# Date patterns: 20 Dec 25, 20/12/2025, 20-12-2025, 05FEB, 20DEC25
DATE_PATTERN = r'(\d{1,2}[\s/-]?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[\s/-]?\d{0,4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})'
# Amount pattern: 4,259.68 or 4,259.68 DR or 35.00DR
AMOUNT_PATTERN = r'([\d,]+\.?\d*)\s*(DR|CR)?'

_DATE_RE = re.compile(DATE_PATTERN, re.IGNORECASE)
# For locating the transaction amount we require a decimal part, so reference
# numbers / dates are not mistaken for amounts.
_AMOUNT_TOKEN = re.compile(r'([\d,]+\.\d{1,2})\s*(DR|CR)?', re.IGNORECASE)

# Summary/balance rows that are never transactions. Payment, refund,
# cashback, reversal, fee and interest rows ARE captured (typed) — they
# are how net spend is computed — so they must not appear here.
SKIP_KEYWORDS = [
    "opening balance", "closing balance", "total amount due", "minimum amount due",
    "reward points summary", "previous balance", "available credit", "credit limit",
    "statement summary", "amount due", "finance charge summary",
    "mer emi", "consolidated fcy markup",
    # Summary-box rows that carry a date and a large amount and otherwise
    # leak in as giant "transactions" (limits, balances brought forward,
    # section totals, points balances, loan/EMI outstanding summaries).
    "balance brought forward", "balance carried forward", "balance b/f",
    "balance c/f", "brought forward", "carried forward",
    "available limit", "cash limit", "total limit", "limit utilised",
    "limit utilized", "utilised limit", "utilized limit",
    "total purchases", "total credits", "total debits", "total payments",
    "total outstanding", "outstanding balance", "net outstanding",
    "minimum due", "total due", "payment due date", "due date",
    "points balance", "reward points balance", "closing points",
    "opening points", "points earned", "points redeemed",
    "principal outstanding", "loan outstanding", "emi outstanding",
    "account summary", "transaction summary", "credit summary",
    "statement date", "billing period", "statement period",
    "valid thru", "valid through", "expiry date", "date of birth",
]

# Bank detection markers, checked across the first 3 pages (upper-cased text).
DETECTION = {
    # Year End statements (different layout) must be matched before the monthly
    # HDFC markers, which also appear in these files.
    "HDFC Year End":     ["YEAR END STATEMENT"],
    "HDFC Diners Black": ["DINERS BLACK CREDIT CARD", "DINERS BLACK"],
    # Includes the BLCK variant branding; both map to the same card label so
    # history stays continuous across a card reissue/upgrade.
    "HDFC Swiggy":       ["SWIGGY HDFC BANK CREDIT CARD",
                          "SWIGGY BLCK HDFC BANK CREDIT CARD",
                          "SWIGGY BLCK CREDIT CARD", "SWIGGY BLCK",
                          "BLCK HDFC BANK CREDIT CARD"],
    "HSBC Live+":        ["HSBC LIVE+ CREDIT CARD", "HSBC LIVE+"],
    # IDFC Select is checked before Power+ so its specific marker wins; Power+
    # carries the generic IDFC markers and acts as the default IDFC card.
    "IDFC Select":       ["FIRST SELECT CREDIT CARD", "FIRST SELECT"],
    "IDFC Power+":       ["FIRST POWER+", "FIRST POWER PLUS", "POWER PLUS CREDIT CARD",
                          "XX9359", "IDFCFIRSTBANK", "IDFCFIRST"],
    # Plain RBL card checked before the IndianOil co-brand (more specific marker).
    "RBL Bank":          ["RBL BANK CREDIT CARD"],
    "RBL IndianOil":     ["INDIANOIL RBL", "XTRA CREDIT"],
    "Amazon ICICI":      ["AMAZON PAY ICICI", "AMAZON PAY ICICI BANK",
                          "AMAZON PAY CREDIT CARD", "AMAZONPAYCC@ICICIBANK"],
    "IndusInd":          ["INDUSIND BANK CREDIT CARD", "INDUSIND BANK"],
    # Horizon One Glance statements may brand the card without the words
    # "Axis Bank" adjacent to "Horizon"; the generic "AXIS BANK" marker
    # below would otherwise swallow them as Amex. Filename hints (see
    # detect_bank) cover statements whose header omits the card name.
    "Axis Horizon":      ["AXIS BANK HORIZON", "AXIS HORIZON", "HORIZON CREDIT CARD",
                          "HORIZON CREDIT", "HORIZON CARD", "YOUR HORIZON",
                          "CARD NAME HORIZON", "HORIZON -", "HORIZON –"],
    # No bare "AMERICAN EXPRESS" marker here: direct Amex statements use it
    # too, and Axis-issued statements carry Axis markers below.
    "Axis Amex":         ["AXIS BANK AMEX", "AMEX PRIVILEGE",
                          "PRIVILEGE CREDIT CARD", "AXIS BANK"],
    "Standard Chartered Ultimate": ["STANDARD CHARTERED", "STANCHART",
                                    "ULTIMATE MASTERCARD", "SC.COM/IN"],
    # SBI Card (the card subsidiary), not SBI bank-account statements:
    # markers require the card brand, never bare "STATE BANK OF INDIA".
    "SBI Card":          ["SBI CARD", "SBICARD", "SBI CARDS"],
    "Kotak":             ["KOTAK MAHINDRA BANK", "KOTAK BANK", "KOTAK811"],
    # Direct American Express. Checked after the Axis entries above so an
    # Axis-issued Amex statement still maps to Axis.
    "Amex":              ["AMERICAN EXPRESS", "AMERICANEXPRESS",
                          "AMEX CREDIT CARD"],
    "AU Small Finance":  ["AU SMALL FINANCE", "AUBANK", "AU BANK"],
    # Federal One is issued via the OneCard app, so its statements carry
    # OneCard branding too; the Federal markers are checked first so the
    # card is labelled Federal One, not generic OneCard.
    "Federal One":       ["FEDERAL BANK ONE", "FEDERAL ONE",
                          "FEDERAL BANK CREDIT CARD"],
    "OneCard":           ["ONECARD CREDIT CARD", "GETONECARD", "ONECARD"],
}


# --------------------------------------------------------------------------- #
# Core helpers
# --------------------------------------------------------------------------- #
def clean_description(text):
    """Collapse whitespace and trim."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def parse_amount(raw):
    """Parse an amount string. Returns ``(amount: float, is_credit: bool)``.

    Returns ``(0.0, False)`` on failure so the caller simply skips the row.
    Handles ``4,259.68``, ``4,259.68 DR``, ``35.00DR``, ``₹ 1,200.00 CR`` etc.
    """
    raw = (raw or "").strip()
    up = raw.upper()
    is_credit = up.endswith("CR") or up.endswith(" CR")
    cleaned = re.sub(r"[^\d.]", "", up.replace("DR", "").replace("CR", "").replace(",", ""))
    if not cleaned:
        return 0.0, False
    try:
        return float(cleaned), is_credit
    except ValueError:
        return 0.0, False


def parse_date(raw, statement_year=None):
    """Parse a date string to ISO ``YYYY-MM-DD``. Returns "" on failure.

    Tries the common Indian-statement formats, then the compact ``DDMON`` /
    ``DDMONYY`` forms (e.g. ``05FEB``, ``20DEC25``).
    """
    raw = (raw or "").strip()
    if not raw:
        return ""

    formats = [
        "%d %b %y",   # 20 Dec 25
        "%d %b %Y",   # 20 Dec 2025
        "%d/%m/%Y",   # 20/12/2025
        "%d-%m-%Y",   # 20-12-2025
        "%d/%m/%y",   # 20/12/25
        "%d-%m-%y",   # 20-12-25
        "%d%b%Y",     # 20Dec2025
        "%d%b%y",     # 20Dec25
    ]
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    # Handle DDMON or DDMONYY (e.g. "05FEB", "20DEC25"), with optional separators.
    match = re.match(r"(\d{1,2})[\s/-]?([A-Za-z]{3})[\s/-]?(\d{2,4})?", raw)
    if match:
        day, mon, yr = match.groups()
        yr = yr or str(statement_year or datetime.now().year)
        yr = ("20" + yr) if len(yr) == 2 else yr
        try:
            return datetime.strptime(f"{day} {mon} {yr}", "%d %b %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass

    return ""  # caller skips this row


def clean_idfc_description(raw):
    """Clean an IDFC description.

    Only UPI strings (starting with ``UPICC/`` or ``UPI/``) are split on ``/``;
    the 4th segment is the merchant. Non-UPI descriptions (e.g.
    ``SRI SATHYA SAI FUELS``, ``HindustanPetroleumCor``) are kept as-is, trimmed.
    """
    raw = (raw or "").strip()
    if raw.upper().startswith(("UPICC/", "UPI/")):
        parts = raw.split("/")
        # parts[3] is the merchant, parts[4] is the bank — use parts[3].
        merchant = parts[3] if len(parts) > 3 else raw
        # Remove UPI reference numbers (runs of 6+ digits).
        return re.sub(r"\b\d{6,}\b", "", merchant).strip()
    return raw


def dedup(transactions):
    """Drop exact duplicate rows keyed on (date, description, amount, type).

    Type is part of the key: a purchase and its same-day refund share date,
    description and amount but are opposite rows, not duplicates.
    """
    seen = {}
    result = []
    for t in transactions:
        key = (t["date"], t["description"], t["amount"], normalize_type(t))
        if key not in seen:
            seen[key] = t
            result.append(t)
        elif t.get("section") == SECTION_EMI and seen[key].get("section") != SECTION_EMI:
            # Same debit repeated in the EMI section: the statement's own
            # placement wins over the main-table copy.
            tag_section(seen[key], SECTION_EMI)
    return result


def should_skip(text):
    low = (text or "").lower()
    return any(k in low for k in SKIP_KEYWORDS)


# --------------------------------------------------------------------------- #
# Statement sections — the statement's own ground truth for EMI rows.
#
# Banks print dedicated EMI/loan sections ("EMI Transactions", "Smart EMI
# Loan Summary", "Instalment Schedule", ...) separate from the main
# transaction table, and merely badge ordinary large purchases with an
# "EMI" eligibility flag inside that main table. So every parsed row is
# tagged with the section it was printed under: rows in an EMI section
# are confirmed instalments, badge rows in the main table are not EMIs,
# and rows with no section information fall back to description heuristics
# in backend.emi.
# --------------------------------------------------------------------------- #
SECTION_TRANSACTIONS = "transactions"
SECTION_EMI = "emi"
SECTION_OTHER = "other"

_EMI_SECTION_RE = re.compile(
    r"\b(?:smart\s+emi|merchant\s+emi|emi|instal{1,2}ment|loan)\b"
    r"[^0-9]{0,40}\b(?:transactions?|details?|summary|schedule|statement|account)\b"
    r"|\b(?:transactions?|details?|summary|schedule)\b[^0-9]{0,20}\b(?:emi|loan)\b"
    r"|\b(?:smart|merchant)\s+emi\b",
    re.IGNORECASE,
)
_MAIN_SECTION_RE = re.compile(
    r"\btransaction\s+(?:details|history|statement)\b"
    r"|\b(?:domestic|international)\s+transactions?\b"
    r"|\bpurchases\b[^0-9]{0,30}\b(?:transactions?|debits?)\b"
    r"|\bpayments?\s+(?:details|&\s*credits?)\b"
    r"|\bcredits?\s*&\s*payments?\b"
    r"|\bthe month gone by\b|\baccount activity\b"
    r"|\bstatement of transactions?\b|^\s*transactions?\s*:?\s*$",
    re.IGNORECASE,
)
_OTHER_SECTION_RE = re.compile(
    r"\brewards?\b[^0-9]{0,30}\b(?:summary|points)\b"
    r"|\b(?:gst|cash\s?back|finance charge|transaction|account|credit)\s+summary\b"
    r"|\bimportant information\b|\bterms and conditions\b"
    r"|\bspending pattern\b|\bschedule of charges\b"
    r"|\bmost important terms\b",
    re.IGNORECASE,
)
# Marketing lines that mention EMI but open no section.
_EMI_PROMO_RE = re.compile(
    r"eligible|offer|convert your|pre-?approved|apply now", re.IGNORECASE)


def classify_section_header(line):
    """Return the section a header line opens, or None if not a header.

    A header is a short line with no amount and no leading date — a
    transaction row that merely mentions EMI/loan never qualifies.
    """
    s = clean_description(line)
    if not s or len(s) > 90:
        return None
    if _AMOUNT_TOKEN.search(s) or _DATE_RE.match(s):
        return None
    if _EMI_PROMO_RE.search(s):
        return None
    if _EMI_SECTION_RE.search(s):
        return SECTION_EMI
    if _OTHER_SECTION_RE.search(s):
        return SECTION_OTHER
    if _MAIN_SECTION_RE.search(s):
        return SECTION_TRANSACTIONS
    return None


class SectionTracker:
    """Tracks the statement section as lines stream past.

    ``feed(line)`` returns the newly opened section when the line is a
    header, else None; ``section`` is the current section ("" until the
    first header is seen, i.e. unknown). ``tag(row)`` stamps a parsed
    transaction dict with ``section`` and ``emi_flag`` (1 in an EMI
    section, 0 in a known non-EMI section, None when unknown).
    """

    def __init__(self):
        self.section = ""

    def feed(self, line):
        opened = classify_section_header(line)
        if opened:
            self.section = opened
        return opened

    def tag(self, row):
        return tag_section(row, self.section)


def tag_section(row, section):
    """Stamp section/emi_flag on a transaction dict and return it."""
    row["section"] = section or ""
    row["emi_flag"] = (1 if section == SECTION_EMI
                       else 0 if section else None)
    return row


# Rows inside a summary-style EMI section (HDFC/Axis loan summaries) are
# only captured when they carry an instalment signal — the rest of that
# table is outstanding/tenure summary figures, not debits.
_EMI_SECTION_ROW_RE = re.compile(
    r"\bprincipal\b|\binterest\b|\binstal{1,2}ment\b|\bconversion\b"
    r"|\bforeclos|\bprepay|\bemi\s+(?:debit|due|payment)\b"
    r"|\bemi\b[^0-9]{0,12}\d{1,2}\s*(?:/|of)\s*\d{1,2}\b",
    re.IGNORECASE,
)
_EMI_SUMMARY_ROW_RE = re.compile(
    r"outstanding|balance|limit|tenure|remaining|total", re.IGNORECASE)


def _emi_section_row_ok(text):
    """True if an EMI-summary-section row is an instalment debit, not a
    summary figure. Summary wording (outstanding/balance/tenure/...)
    vetoes a bare principal/interest label — "PRINCIPAL OUTSTANDING" is
    a balance, not a debit — unless the row carries debit wording, a
    counter, a conversion or a foreclosure."""
    text = text or ""
    if _EMI_SUMMARY_ROW_RE.search(text):
        return bool(re.search(
            r"\bconversion\b|\bforeclos|\bprepay"
            r"|\bemi\s+(?:debit|due|payment)\b"
            r"|\bemi\b[^0-9]{0,12}\d{1,2}\s*(?:/|of)\s*\d{1,2}\b",
            text, re.IGNORECASE))
    return bool(_EMI_SECTION_ROW_RE.search(text))


def _statement_year_from_text(text):
    """Find a plausible 4-digit year to anchor year-less dates (e.g. 05FEB)."""
    m = re.search(r"\b(20\d{2})\b", text or "")
    return int(m.group(1)) if m else None


def _find_amount(text):
    """Return ``(amount, is_credit, span)`` for the LAST decimal amount in text.

    Returns ``(0.0, False, None)`` when no amount is present. Taking the last
    amount matches the typical ``<date> <description> <amount>`` row layout.
    """
    last = None
    for m in _AMOUNT_TOKEN.finditer(text or ""):
        last = m
    if not last:
        return 0.0, False, None
    amount, is_credit = parse_amount(last.group(0))
    # Negative / parenthesised amounts are credits on layouts without CR.
    before = (text or "")[:last.start()].rstrip()
    if before.endswith(("-", "(")):
        is_credit = True
    return amount, is_credit, last.span()


# --------------------------------------------------------------------------- #
# Extraction strategies
# --------------------------------------------------------------------------- #
def _row_from_text(line, statement_year, clean_desc, section=""):
    """Build a transaction dict from a single text line, or None to skip it."""
    if should_skip(line):
        return None
    dm = _DATE_RE.search(line)
    if not dm:
        return None
    date = parse_date(dm.group(0), statement_year)
    if not date:
        return None

    amount, is_credit, span = _find_amount(line)
    if span is None or amount == 0.0:
        return None

    # Description is whatever sits between the date and the amount.
    if span[0] >= dm.end():
        desc = line[dm.end():span[0]]
    else:
        desc = (line[:dm.start()] + " " + line[span[1]:])
    desc = clean_desc(desc.strip(" -|\t"))
    if not desc:
        return None
    txn_type = classify_transaction(desc, is_credit)
    return tag_section({"date": date, "description": desc, "amount": amount,
            "txn_type": txn_type, "is_credit": is_credit_type(txn_type)}, section)


def _row_from_cells(cells, statement_year, clean_desc, section=""):
    """Build a transaction dict from one extracted table row, or None to skip."""
    text_cells = [str(c).strip() for c in cells if c is not None and str(c).strip()]
    if not text_cells:
        return None
    joined = " ".join(text_cells)
    if should_skip(joined):
        return None

    # Locate the date cell.
    date, date_idx = "", -1
    for i, c in enumerate(text_cells):
        dm = _DATE_RE.search(c)
        if dm:
            d = parse_date(dm.group(0), statement_year)
            if d:
                date, date_idx = d, i
                break
    if not date:
        return None

    # Locate the amount — scan right-to-left so the rightmost amount wins.
    amount, is_credit, amt_idx = 0.0, False, -1
    for i in range(len(text_cells) - 1, -1, -1):
        a, cr, span = _find_amount(text_cells[i])
        if span is not None and a > 0.0:
            amount, is_credit, amt_idx = a, cr, i
            break
    if amount == 0.0:
        return None
    # Separate DR/CR column (common Axis layout): a standalone marker cell
    # decides direction when the amount cell itself carries no suffix.
    markers = {c.strip().upper() for c in text_cells}
    if markers & {"CR", "CREDIT"}:
        is_credit = True
    elif markers & {"DR", "DEBIT"}:
        is_credit = False

    # Description = the most alphabetic cell that isn't the date or amount cell.
    desc, best = "", -1
    for i, c in enumerate(text_cells):
        if i in (date_idx, amt_idx):
            continue
        if c.strip().upper() in ("CR", "DR", "CREDIT", "DEBIT"):
            continue
        alpha = sum(ch.isalpha() for ch in c)
        if alpha > best:
            best, desc = alpha, c
    desc = clean_desc(desc.strip())
    if not desc:
        return None
    txn_type = classify_transaction(desc, is_credit)
    return tag_section({"date": date, "description": desc, "amount": amount,
            "txn_type": txn_type, "is_credit": is_credit_type(txn_type)}, section)


def _line_sections(pdf):
    """(normalized line, section) pairs from page text, in order.

    Lets table-extracted rows (which carry no line context) inherit the
    section their description was printed under.
    """
    tracker = SectionTracker()
    pairs = []
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            continue
        for line in text.splitlines():
            if not line.strip():
                continue
            tracker.feed(line)
            pairs.append((clean_description(line).upper(), tracker.section))
    return pairs


def _section_for_description(desc, line_sections):
    """Section of the first text line containing the description, else ""."""
    needle = clean_description(desc).upper()
    if len(needle) < 4:
        return ""
    for line, section in line_sections:
        if needle in line:
            return section
    return ""


def _parse_bank(pdf, card, statement_year, clean_desc):
    """Run the dual strategy over an open pdf and return deduped raw rows.

    `clean_desc` is the bank-specific description cleaner. The pdf object is
    owned by the caller's ``with`` block; this function only reads from it.
    """
    # Strategy A — table extraction across all pages. Table rows inherit
    # their statement section from the page text (see _line_sections).
    line_sections = _line_sections(pdf)
    rows = []
    for page in pdf.pages:
        try:
            tables = page.extract_tables() or []
        except Exception as exc:  # never crash on one bad page
            logger.debug("%s: table extraction failed on a page: %s", card, exc)
            tables = []
        for table in tables:
            for cells in table:
                try:
                    r = _row_from_cells(cells, statement_year, clean_desc)
                except Exception:
                    r = None  # bad row → skip, never crash
                if r:
                    tag_section(r, _section_for_description(
                        r["description"], line_sections))
                    rows.append(r)
    strategy = "table"

    # Strategy B — raw text fallback if tables yielded nothing.
    if not rows:
        tracker = SectionTracker()
        for page in pdf.pages:
            try:
                txt = page.extract_text() or ""
            except Exception as exc:
                logger.debug("%s: text extraction failed on a page: %s", card, exc)
                txt = ""
            for line in txt.splitlines():
                if not line.strip():
                    continue
                tracker.feed(line)
                try:
                    r = _row_from_text(line, statement_year, clean_desc,
                                       tracker.section)
                except Exception:
                    r = None
                if r:
                    rows.append(r)
        strategy = "text"

    logger.debug("%s: strategy '%s' extracted %d transactions", card, strategy, len(rows))
    return dedup(rows)


# --------------------------------------------------------------------------- #
# Per-bank parsers — each iterates all pages (via _parse_bank) and dedups.
# --------------------------------------------------------------------------- #
# HDFC Diners Black / Swiggy. Rows look like:
#   14/04/2026| 07:42 WWW MYNTRA COMGURGAON + 55 C 1,785.00 l
# The ₹ glyph extracts as 'C'. The REWARDS column ("+ 55" / "- 55") sits just
# before the amount. A '+' IMMEDIATELY before the amount (e.g. "+ C 14,000.00")
# marks a CREDIT — payment, refund, earned cashback, or EMI reversal —
# captured and typed so it can net against spend. International rows show "<FCY> <amt> ... C <INR amt>"; requiring the
# 'C' glyph means we always capture the INR amount.
_HDFC_DATE_RE = re.compile(r'^(\d{2}/\d{2}/\d{4})\s*\|?\s*(?:\d{1,2}:\d{2})?\s*(.*)$')
_HDFC_AMOUNT_RE = re.compile(r'([+\-])?\s*[C₹]\s*([\d,]+\.\d{2})(?:\s+l)?\s*$', re.IGNORECASE)
# Once any of these summary sections begins, no more transactions follow — their
# dates/amounts (loan rows, reward tables) must not be parsed as spends.
# Non-EMI summary sections: no transactions follow. The Smart/Merchant EMI
# loan summaries are NOT stops any more — they open the EMI section, whose
# instalment rows (principal/interest/conversion/foreclosure) are captured
# and tagged; pure summary figures inside are skipped.
_HDFC_STOP = [
    "rewards program points summary", "cash back summary", "gst summary",
]


def parse_hdfc(pdf, card, statement_year):
    """HDFC Diners Black / Swiggy: line-based, ₹-glyph ('C') amounts.

    Credits (a '+' before the amount) are captured and typed; stops before
    the rewards/EMI loan summaries, and strips the time, rewards column and
    trailing PI bullet from descriptions.
    """
    rows = []
    stop = False
    tracker = SectionTracker()
    for page in pdf.pages:
        if stop:
            break
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            logger.debug("%s: text extraction failed: %s", card, exc)
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            low = s.lower()
            if any(k in low for k in _HDFC_STOP):
                stop = True
                break
            if tracker.feed(s):
                continue  # section header (incl. EMI loan summary)
            if tracker.section == SECTION_EMI and not _emi_section_row_ok(s):
                continue  # loan-summary figure, not an instalment debit

            m = _HDFC_DATE_RE.match(s)
            if not m:
                continue
            date = parse_date(m.group(1), statement_year)
            if not date:
                continue

            rest = m.group(2)
            am = _HDFC_AMOUNT_RE.search(rest)
            if not am:
                continue
            sign, amount_str = am.group(1), am.group(2)
            is_credit = sign == "+"
            amount = float(amount_str.replace(",", ""))
            if amount <= 0:
                continue

            before = rest[:am.start()].strip()
            before = re.sub(r'\s*[+\-]\s*\d+\s*$', '', before)          # rewards column
            before = re.sub(r'\s+[A-Z]{3}\s+[\d,]+\.\d{2}\s*$', '', before)  # FCY amount
            before = re.sub(r'\s+\d{6,}\s*$', '', before)               # trailing ref
            before = re.sub(r'^EMI\s+', '', before, flags=re.IGNORECASE)  # EMI badge
            desc = clean_description(before)
            if not desc:
                continue
            txn_type = classify_transaction(desc, is_credit)
            rows.append(tag_section({
                "date": date,
                "description": desc,
                "raw_description": s,
                "amount": amount,
                "card": card,
                "txn_type": txn_type,
                "is_credit": is_credit_type(txn_type),
            }, tracker.section))
    return dedup(rows)


# HDFC Year End statement: "DD-Mon-YYYY <desc> <amount> DR|CR <card no>".
# DR/CR is a separate column (not an amount suffix); CR rows are typed credits.
_HDFC_YE_DATE_RE = re.compile(
    r'^(\d{2}-(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-\d{4})'
    r'\s+(.+?)\s+([\d,]+\.\d{2})\s+(DR|CR)',
    re.IGNORECASE,
)


def parse_hdfc_yearend(pdf, card, statement_year):
    """HDFC Year End statement (annual, different layout from monthly).

    Card name is inferred from the card number present in the full text.
    """
    transactions = []
    full_text = ""
    tracker = SectionTracker()
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            continue
        full_text += text
        for line in text.splitlines():
            tracker.feed(line)
            m = _HDFC_YE_DATE_RE.match(line.strip())
            if not m:
                continue
            date_str, desc_raw, amount_str, dr_cr = m.groups()
            is_credit = dr_cr.upper() == "CR"
            if should_skip(desc_raw):
                continue
            date = parse_date(date_str, statement_year)
            if not date:
                continue
            amount = float(amount_str.replace(",", ""))
            if amount <= 0:
                continue
            desc = clean_description(re.sub(r'\s+[A-Z]{4,}$', '', desc_raw).strip())
            if not desc:
                continue
            # Classify on the raw description: cleanup strips trailing
            # words (e.g. RECEIVED) that carry the payment signal.
            txn_type = classify_transaction(desc_raw, is_credit)
            transactions.append(tag_section({
                "date": date,
                "description": desc,
                "raw_description": line.strip(),
                "amount": amount,
                "card": card,
                "txn_type": txn_type,
                "is_credit": is_credit_type(txn_type),
            }, tracker.section))

    # Override the card name based on the card number in the statement.
    if "360886" in full_text:
        inferred = "HDFC Diners Black"
    elif "526873" in full_text:
        inferred = "HDFC Swiggy"
    else:
        inferred = "HDFC"
    for t in transactions:
        t["card"] = inferred

    return dedup(transactions)


def parse_hsbc(pdf, card, statement_year):
    return _parse_bank(pdf, card, statement_year, clean_description)


# Header/summary keywords that must never be treated as IDFC transactions.
# Payment/fee/cashback wording is absent on purpose: those rows are typed.
_IDFC_SKIP_KEYWORDS = [
    "opening balance", "closing balance",
    "total amount", "minimum amount", "payments & other credits",
    "purchases, emis", "available credit",
    "statement period",
    "interest rate", "congratulations", "please note", "card number",
    "relationship no", "transaction date", "transaction details",
    "share your credit", "refer this", "convert your", "apply now",
    "special benefits", "important information", "insurance details",
    "schedule of charges", "grievance", "your card information",
    "payment modes", "pay via", "pay through", "pay now",
    "r1,", "r0.", "r13,", "r28,",  # summary amounts with rupee symbol
]

# A transaction date at the start of a line ("20 Dec 25" or "20/12/2025").
_IDFC_DATE_RE = re.compile(
    r'^(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{2,4}'
    r'|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})',
    re.IGNORECASE,
)
# An amount immediately followed by DR (debit) at the end of a line.
_IDFC_AMOUNT_DR_RE = re.compile(r'([\d,]+\.\d{2})\s+DR\s*$', re.IGNORECASE)
# An amount followed by DR or CR at the end of a line (any settled amount).
_IDFC_AMOUNT_ANY_RE = re.compile(r'([\d,]+\.\d{2})\s+(DR|CR)\s*$', re.IGNORECASE)
# A credit (CR) amount at the end of a line (payment/refund/cashback/reversal).
_IDFC_AMOUNT_CR_RE = re.compile(r'([\d,]+\.\d{2})\s+CR\s*$', re.IGNORECASE)


def _parse_idfc_lines(text, card_name, statement_year=None):
    """Parse IDFC statement text, reconstructing transactions split across lines.

    IDFC's extracted text wraps long UPI descriptions across 2-3 physical lines,
    e.g. the date + amount land on their own line while the merchant string is
    split before and after it::

        UPICC/DR/572105501400/MEDPLUS/HD
        21 Dec 25 159.00 DR
        FC/medplus/Paid v

    The anchor is the line carrying both a leading date and a trailing
    ``amount DR|CR``. When that anchor has no text between the date and the amount,
    its description is rebuilt from the buffered fragment(s) before it plus the
    continuation fragment(s) after it. Single-line rows
    (``20 Dec 25 SBT FILLING STATION Convert 4,259.68 DR``) are handled directly.
    Credits (CR) are captured and typed; header/summary lines are skipped.
    """
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    transactions = []
    pending = []  # buffered description fragments seen before the current anchor
    tracker = SectionTracker()

    def _is_skip(s):
        low = s.lower()
        return any(kw in low for kw in _IDFC_SKIP_KEYWORDS)

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]

        # Statement section header (main table / EMI section / other):
        # tag following rows, never buffer the header as a fragment.
        if tracker.feed(line):
            pending = []
            i += 1
            continue

        # Header / footer / summary line — drop any buffered fragments at the boundary.
        if _is_skip(line):
            pending = []
            i += 1
            continue

        dr = _IDFC_AMOUNT_ANY_RE.search(line)
        if dr:
            remainder = line[:dr.start()].strip()
            date_m = _IDFC_DATE_RE.match(remainder)
            if not date_m:
                # Amount+DR/CR with no leading date — not a usable row on its own.
                pending = []
                i += 1
                continue

            middle = remainder[date_m.end():].strip()
            middle = re.sub(r'\s+Convert\s*$', '', middle, flags=re.IGNORECASE).strip()

            raw_lines = list(pending)
            consumed_to = i
            if middle:
                # Self-contained row; prepend any buffered fragments (wrapped name).
                desc_parts = pending + [middle]
            else:
                # Split row: gather continuation fragments that follow the anchor.
                post = []
                j = i + 1
                while j < n:
                    nxt = lines[j]
                    if _is_skip(nxt) or _IDFC_DATE_RE.match(nxt) or _IDFC_AMOUNT_ANY_RE.search(nxt):
                        break
                    post.append(nxt)
                    j += 1
                desc_parts = pending + post
                raw_lines = pending + [line] + post
                consumed_to = j - 1

            amount = float(dr.group(1).replace(",", ""))
            date = parse_date(date_m.group(1), statement_year=statement_year)
            desc = clean_idfc_description(" ".join(p for p in desc_parts if p).strip())

            pending = []
            i = consumed_to + 1

            if amount <= 0 or not date or not desc:
                continue
            txn_type = classify_transaction(desc, dr.group(2).upper() == "CR")
            transactions.append(tag_section({
                "date": date,
                "description": desc,
                "raw_description": " ".join(raw_lines) if raw_lines else line,
                "amount": amount,
                "card": card_name,
                "txn_type": txn_type,
                "is_credit": is_credit_type(txn_type),
            }, tracker.section))
            continue

        # A bare date line (no amount yet) or a plain text fragment: buffer it as
        # a description fragment for the next anchor.
        pending.append(line)
        i += 1

    return transactions


def parse_idfc(pdf, card, statement_year):
    """IDFC (Power+/Select): table extraction first, dedicated line parser as fallback."""
    # Strategy A — table extraction across all pages.
    line_sections = _line_sections(pdf)
    rows = []
    for page in pdf.pages:
        try:
            tables = page.extract_tables() or []
        except Exception as exc:
            logger.debug("%s: table extraction failed on a page: %s", card, exc)
            tables = []
        for table in tables:
            for cells in table:
                try:
                    r = _row_from_cells(cells, statement_year, clean_idfc_description)
                except Exception:
                    r = None
                if r:
                    tag_section(r, _section_for_description(
                        r["description"], line_sections))
                    rows.append(r)
    strategy = "table"

    # Strategy B — dedicated IDFC line parser over all pages' raw text.
    if not rows:
        text = ""
        for page in pdf.pages:
            try:
                text += (page.extract_text() or "") + "\n"
            except Exception as exc:
                logger.debug("%s: text extraction failed on a page: %s", card, exc)
        rows = _parse_idfc_lines(text, card, statement_year)
        strategy = "text"

    logger.debug("%s: strategy '%s' extracted %d transactions", card, strategy, len(rows))
    return dedup(rows)


# RBL IndianOil XTRA. Transactions are listed under "THE MONTH GONE BY!" with
# columns: Date | Description | Amount. Dates are "DD Mon YYYY"; amounts have no
# DR/CR marker, so credits are identified by description keyword. We scope strictly
# to that section so the page-2 fees/illustration tables (2018-2019 sample rows)
# are never parsed as real transactions.
# RBL's two-column layout concatenates the transaction onto the account-summary
# line, so the date sits mid-line, e.g.
#   "Total Amount Due PAY NOW 4,184.00 3 May 2026 SREE KODANDARAMA SERV ... 4,184.12"
# We search for "DD Mon YYYY <desc> <amount>" with the amount anchored at the end
# (the trailing INR amount), ignoring any summary figure before the date.
_RBL_TXN_RE = re.compile(r'(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+(.+?)\s+(-?[\d,]+\.\d{2})\s*(CR|DR)?\s*$', re.IGNORECASE)
_RBL_START = "the month gone by"
_RBL_STOP = ("eligible for emi", "your spending pattern", "look out for exclusive",
             "reward summary")
# No DR/CR marker on this layout: credit wording in the description (or a
# negative/CR amount when present) decides direction.
_RBL_CREDIT_WORDS = ("payment received", "payment", "reversal", "refund",
                     "cashback", "cash back", "waiver", "credit")


def parse_rbl(pdf, card, statement_year):
    """RBL IndianOil XTRA: parse only the 'THE MONTH GONE BY!' table.

    Plain amounts (usually no DR/CR); credits are recognised by keyword,
    sign or suffix and captured typed. Zero-amount rows are skipped.
    """
    rows = []
    in_txn = False
    tracker = SectionTracker()
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            logger.debug("%s: text extraction failed: %s", card, exc)
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            low = s.lower()
            if _RBL_START in low:
                in_txn = True
                tracker.section = SECTION_TRANSACTIONS
                continue
            opened = tracker.feed(s)
            if opened == SECTION_EMI:
                in_txn = True  # EMI section rows are instalments
                continue
            if not in_txn:
                continue
            if opened == SECTION_OTHER or any(k in low for k in _RBL_STOP):
                in_txn = False
                continue
            if tracker.section == SECTION_EMI and not _emi_section_row_ok(s):
                continue
            if low.startswith("date") and "description" in low:
                continue  # column header
            m = _RBL_TXN_RE.search(s)
            if not m:
                continue
            date = parse_date(m.group(1), statement_year)
            if not date:
                continue
            amount = abs(float(m.group(3).replace(",", "")))
            if amount <= 0:
                continue
            desc = clean_description(m.group(2))
            if not desc:
                continue
            marker = (m.group(4) or "").upper()
            is_credit = (
                marker == "CR"
                or m.group(3).strip().startswith("-")
                or (marker != "DR"
                    and any(k in desc.lower() for k in _RBL_CREDIT_WORDS))
            )
            txn_type = classify_transaction(desc, is_credit)
            rows.append(tag_section({
                "date": date,
                "description": desc,
                "raw_description": s,
                "amount": amount,
                "card": card,
                "txn_type": txn_type,
                "is_credit": is_credit_type(txn_type),
            }, tracker.section))
    return dedup(rows)


# --------------------------------------------------------------------------- #
# IndusInd CRED RuPay. Table: Date | Details | Merchant Category | CRED Points |
# Amount, with explicit DR/CR. Long UPI rows wrap the merchant-category across
# 2-3 physical lines (amount on its own line). We scope to the "Purchases & Cash
# Transactions" / "Payment Details" sections so the page-1 summary block can't
# fabricate transactions, and reassemble wrapped rows via a line buffer.
# --------------------------------------------------------------------------- #
_INDUS_DATE_RE = re.compile(r'^(\d{2}/\d{2}/\d{4})')
_INDUS_TERM_RE = re.compile(r'(\d{1,6})\s+([\d,]+\.\d{2})\s+(DR|CR)\s*$', re.IGNORECASE)
# Payment-section rows often omit the points column entirely:
#   "03/04/2026 PAYMENT RECEIVED MISCELLANEOUS 5,000.00 CR"
_INDUS_TERM_NOPOINTS_RE = re.compile(r'([\d,]+\.\d{2})\s+(DR|CR)\s*$', re.IGNORECASE)
_INDUS_CATEGORIES = sorted([
    "GROCERY & SUPERMARKET", "CONSUMER DURABLES", "CONSUMER ELECTRONICS",
    "FINANCIAL SERVICES", "APPAREL & ACCESSORIES", "HEALTH & WELLNESS",
    "DEPARTMENT STORES", "DEPARTMENTAL STORES", "MISCELLANEOUS", "RESTAURANTS",
    "AUTOMOTIVE", "ELECTRONICS", "ENTERTAINMENT", "SUPERMARKET", "JEWELLERY",
    "UTILITIES", "EDUCATION", "INSURANCE", "AIRLINES", "RAILWAYS", "TELECOM",
    "MEDICAL", "APPARELS", "APPAREL", "HOTELS", "TRAVEL", "FUEL", "FOOD",
], key=len, reverse=True)
_INDUS_CAT_RE = re.compile(
    r'\s+(?:' + '|'.join(re.escape(c) for c in _INDUS_CATEGORIES) + r')\s*$',
    re.IGNORECASE,
)


def _indusind_desc(prefix):
    """Extract a merchant from the IndusInd 'details + category' segment.

    UPI rows are "UPI <merchant> <ref-digits> <category>" — take the merchant
    between 'UPI' and the reference number. Otherwise strip a trailing known
    merchant-category label.
    """
    prefix = clean_description(prefix)
    m = re.match(r'(?i)^UPI\s+(.+?)\s+\d{8,}\b', prefix)
    if m:
        return clean_description(m.group(1))
    prev = None
    while prev != prefix:
        prev = prefix
        prefix = _INDUS_CAT_RE.sub('', prefix).strip()
    return prefix


def parse_indusind(pdf, card, statement_year):
    """IndusInd CRED RuPay: section-scoped, multi-line-aware. CR rows typed."""
    rows = []
    in_txn = False
    buffer = []
    tracker = SectionTracker()
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            logger.debug("%s: text extraction failed: %s", card, exc)
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            low = s.lower()
            if ("purchases & cash transactions" in low
                    or "payment details" in low
                    or "payments & credits" in low
                    or "credits & payments" in low
                    or "payment & credit details" in low):
                in_txn = True
                tracker.section = SECTION_TRANSACTIONS
                buffer = []
                continue
            opened = tracker.feed(s)
            if opened == SECTION_EMI:
                in_txn = True
                buffer = []
                continue
            if opened == SECTION_OTHER:
                in_txn = False
                buffer = []
                continue
            if not in_txn:
                continue
            if low.startswith("total ") or "how to make payments" in low:
                in_txn = False
                buffer = []
                continue

            if _INDUS_DATE_RE.match(s):
                buffer = [s]
            elif buffer:
                buffer.append(s)
            else:
                continue

            combined = " ".join(buffer)
            term = _INDUS_TERM_RE.search(combined)
            if term:
                amount_raw, drcr = term.group(2), term.group(3).upper()
            else:
                term = _INDUS_TERM_NOPOINTS_RE.search(combined)
                if not term:
                    continue
                amount_raw, drcr = term.group(1), term.group(2).upper()
            # Completed transaction.
            dm = _INDUS_DATE_RE.match(combined)
            date = parse_date(dm.group(1), statement_year) if dm else ""
            amount = float(amount_raw.replace(",", ""))
            prefix = combined[dm.end():term.start()] if dm else combined[:term.start()]
            desc = _indusind_desc(prefix)
            buffer = []
            if amount <= 0 or not date or not desc:
                continue
            txn_type = classify_transaction(desc, drcr == "CR")
            rows.append(tag_section({
                "date": date,
                "description": desc,
                "raw_description": combined,
                "amount": amount,
                "card": card,
                "txn_type": txn_type,
                "is_credit": is_credit_type(txn_type),
            }, tracker.section))
    return dedup(rows)


# Header/footer lines that are never transactions in a SC statement.
_SC_SKIP_KEYWORDS = [
    "rewards points summary", "previous balance", "payments/credits",
    "total payment due", "minimum payment due", "statement date",
    "statement period", "payment due date", "credit limit", "cash limit",
    "making only the minimum", "disclaimer", "most important terms",
    "date description",  # header row
    "balance brought forward", "balance carried forward", "brought forward",
    "available limit", "total purchases", "total credits", "total debits",
    "total outstanding", "outstanding balance", "account summary",
    "transaction summary", "points balance", "minimum due", "total due",
]

# Merchant-prefix noise to strip from SC descriptions (longest/most specific first).
_SC_PREFIXES = ["PAY*", "RAZ*", "CAS*", "PHP*", "IAP ", "WWW "]

# A SC transaction line: 6-digit date + description + trailing INR amount.
_SC_ROW_RE = re.compile(r'^(\d{6})\s+(.+?)\s+(-?[\d,]+\.\d{2})\s*(CR|DR)?\s*$', re.IGNORECASE)


def _parse_stanchart_date(raw):
    """Parse SC's DDMMYY format, e.g. ``230326`` → ``2026-03-23``. "" on failure."""
    raw = (raw or "").strip()
    if re.match(r'^\d{6}$', raw):
        day, mon, yr = raw[0:2], raw[2:4], raw[4:6]
        try:
            return datetime.strptime(f"{day}/{mon}/20{yr}", "%d/%m/%Y").strftime("%Y-%m-%d")
        except ValueError:
            return ""
    return ""


def _clean_stanchart_desc(raw):
    """Trim a SC description: drop trailing city, then a known merchant prefix."""
    raw = (raw or "").strip()
    # Remove a short city suffix after the last comma (e.g. ", Bangalore").
    parts = raw.rsplit(",", 1)
    if len(parts) == 2 and len(parts[1].strip()) < 20:
        raw = parts[0].strip()
    # Remove a known aggregator/prefix (PAY*, RAZ*, CAS*, PHP*, IAP , WWW ).
    for prefix in _SC_PREFIXES:
        if raw.upper().startswith(prefix.upper()):
            raw = raw[len(prefix):].strip()
            break
    return raw.strip()


# A transaction-section header naming the active sub-card, e.g.
#   "Ultimate Mastercard 544438XXXXXX2349"
_SC_CARD_HEADER_RE = re.compile(r'Ultimate Mastercard\s+(5\d{5}[Xx]+\d{4})', re.IGNORECASE)
# A REWARDS POINTS SUMMARY row, e.g.
#   "544438XXXXXX6700 Ultimate Mastercard points 95982.00 1362.00 0.00 97344.00 0.00"
_SC_SUMMARY_RE = re.compile(
    r'(\d{6}[Xx]+\d{4})\s+(.+?)\s+points\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)',
    re.IGNORECASE,
)


def parse_stanchart(pdf, card, statement_year):
    """Standard Chartered Ultimate (one account, possibly two sub-cards).

    Two-pass over all lines: phase 1 extracts transactions (attributing each to
    the active sub-card number), phase 2 reads the REWARDS POINTS SUMMARY table.
    Returns ``(transactions, rewards_list)`` where rewards_list has one entry per
    sub-card. INR (last) amount; CR rows captured and typed.
    """
    transactions = []
    rewards_list = []
    stop_parsing = False
    in_rewards_summary = False
    current_card_number = ""
    tracker = SectionTracker()

    all_lines = []
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            logger.debug("%s: text extraction failed on a page: %s", card, exc)
            continue
        all_lines.extend(l.strip() for l in text.split("\n") if l.strip())

    for line in all_lines:
        line_lower = line.lower()
        tracker.feed(line)

        if "rewards points summary" in line_lower:
            stop_parsing = True
            in_rewards_summary = True
            continue

        if in_rewards_summary:
            sm = _SC_SUMMARY_RE.match(line)
            if sm:
                rewards_list.append({
                    "card_number": sm.group(1),
                    "card_name": sm.group(2).strip(),
                    "opening_balance": int(float(sm.group(3))),
                    "earned": int(float(sm.group(4))),
                    "redeemed": int(float(sm.group(5))),
                    "closing_balance": int(float(sm.group(6))),
                })
            continue

        if stop_parsing:
            continue

        # Transaction section header names the active sub-card.
        hdr = _SC_CARD_HEADER_RE.search(line)
        if hdr:
            current_card_number = hdr.group(1)
            continue

        if any(kw in line_lower for kw in _SC_SKIP_KEYWORDS):
            continue

        m = _SC_ROW_RE.match(line)
        if not m:
            continue
        date_str, desc_raw, amount_str, marker = m.groups()

        date = _parse_stanchart_date(date_str)
        if not date:
            continue

        # Strip the columns between description and INR amount: transaction
        # reference (long digit run), rewards earned + type, and the
        # "<N> points [USD x.xx]" / "0" reward fragments.
        desc_raw = re.sub(r'\s+\d{20,}\s+', ' ', desc_raw)
        desc_raw = re.sub(r'\s+\d{1,4}\s+\d{3}\s*$', '', desc_raw)
        desc_raw = re.sub(r'\s+\d{3}\s*$', '', desc_raw)
        desc_raw = re.sub(r'\s+\d+\s+points(?:\s+USD\s+[\d.]+)?\s*$', '', desc_raw,
                          flags=re.IGNORECASE)
        desc_raw = re.sub(r'\s+0\s*$', '', desc_raw).strip()

        desc = _clean_stanchart_desc(desc_raw)
        if not desc or re.match(r'^\d+$', desc):
            continue

        amount = abs(float(amount_str.replace(",", "")))
        if amount <= 0:
            continue
        is_credit = (marker or "").upper() == "CR" or amount_str.strip().startswith("-")
        txn_type = classify_transaction(desc, is_credit)
        transactions.append(tag_section({
            "date": date,
            "description": desc,
            "raw_description": line,
            "amount": amount,
            "card": card,
            "card_number": current_card_number,
            "txn_type": txn_type,
            "is_credit": is_credit_type(txn_type),
        }, tracker.section))

    return dedup(transactions), rewards_list


# --------------------------------------------------------------------------- #
# ICICI Amazon Pay — line-based parser (multi-line descriptions, extra columns).
# --------------------------------------------------------------------------- #
# Date + SerNo (11-13 digits) anywhere on the line — some rows carry a stray
# leading token (e.g. "100% ") before the date, so this is not anchored at ^.
_ICICI_DATE_RE = re.compile(r'(\d{2}/\d{2}/\d{4})\s+(\d{10,13})\s*(.*)')
_ICICI_AMOUNT_RE = re.compile(r'([\d,]+\.\d{2})\s*(CR)?\s*$', re.IGNORECASE)
_ICICI_SKIP = [
    "opening balance", "closing balance", "credit limit",
    "available credit", "minimum amount", "total amount",
    "international spends", "credit summary", "earnings",
]


def _icici_strip_columns(before_amt):
    """Drop trailing reward-points / international-amount numeric columns.

    Rows read ``<merchant> <reward-pts> <amount>``; this removes the numeric
    column(s) between the merchant name and the INR amount.
    """
    return re.sub(r'(?:\s+\d[\d,]*\.?\d*)+\s*$', '', (before_amt or "")).strip()



# Alternate ICICI layouts seen when the primary SerNo-anchored regex finds
# nothing: date in DD-Mon-YYYY / DD/MM/YY form, no serial number, amount
# with a currency marker or DR/CR suffix, or a trailing points column after
# the amount. Only used as a fallback so the primary layout is untouched.
_ICICI_ALT_DATE_RE = re.compile(
    r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{1,2}[\s-](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"[\s-]\d{2,4})",
    re.IGNORECASE,
)
_ICICI_ALT_AMOUNT_RE = re.compile(
    r"(?:₹|Rs\.?|INR)?\s*(-?[\d,]+\.\d{2})\s*(CR|DR)?"
    r"(?:\s+\d[\d,]*)?\s*$",
    re.IGNORECASE,
)


def _parse_icici_fallback_lines(lines, card, statement_year):
    rows = []
    tracker = SectionTracker()
    for raw in lines:
        line = (raw or "").strip()
        if not line:
            continue
        if tracker.feed(line):
            continue
        if should_skip(line):
            continue
        low = line.lower()
        if any(kw in low for kw in _ICICI_SKIP):
            continue
        dm = _ICICI_ALT_DATE_RE.search(line)
        if not dm:
            continue
        date = parse_date(dm.group(1), statement_year)
        if not date:
            continue
        rest = line[dm.end():].strip()
        # Drop a leading serial/reference number column when present.
        rest = re.sub(r"^\d{6,}\s+", "", rest)
        am = _ICICI_ALT_AMOUNT_RE.search(rest)
        if not am:
            continue
        amount = abs(float(am.group(1).replace(",", "")))
        if amount <= 0:
            continue
        marker = (am.group(2) or "").upper()
        is_credit = marker == "CR" or am.group(1).strip().startswith("-")
        desc = _icici_strip_columns(rest[:am.start()])
        desc = clean_description(desc.strip(" -|\t"))
        if not desc or not any(ch.isalpha() for ch in desc):
            continue
        txn_type = classify_transaction(desc, is_credit)
        rows.append(tag_section({
            "date": date,
            "description": desc,
            "raw_description": line,
            "amount": amount,
            "card": card,
            "txn_type": txn_type,
            "is_credit": is_credit_type(txn_type),
        }, tracker.section))
    return dedup(rows)


def parse_icici(pdf, card, statement_year):
    """ICICI Amazon Pay: line-based parser handling multi-line descriptions.

    ICICI table layout: Date | SerNo(11-13 digits) | Description (wraps to
    next line with 'IN' suffix noise) | Reward Pts | Intl Amt | Amount
    Credits end with ' CR' and are captured typed. Debits have no suffix.
    """
    transactions = []
    full_lines = []
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            logger.debug("%s: text extraction failed: %s", card, exc)
            continue
        full_lines.extend(text.splitlines())

    # Section in force at each line, so rows inherit where they were printed.
    line_sections = []
    _tracker = SectionTracker()
    for _l in full_lines:
        _tracker.feed(_l)
        line_sections.append(_tracker.section)

    i = 0
    while i < len(full_lines):
        line = full_lines[i].strip()
        row_section = line_sections[i]
        m = _ICICI_DATE_RE.search(line)
        if not m:
            i += 1
            continue

        date_str, ser_no, rest = m.groups()
        date = parse_date(date_str, statement_year)
        if not date:
            i += 1
            continue

        desc_parts = [rest.strip()] if rest.strip() else []
        amount = 0.0
        is_credit = False

        amt_m = _ICICI_AMOUNT_RE.search(rest)
        if amt_m:
            amount, is_credit = parse_amount(amt_m.group(0))
            desc_parts = [_icici_strip_columns(rest[:amt_m.start()])]
        else:
            j = i + 1
            while j < len(full_lines):
                nxt = full_lines[j].strip()
                if not nxt:
                    j += 1
                    continue
                if _ICICI_DATE_RE.search(nxt):
                    break
                amt_m = _ICICI_AMOUNT_RE.search(nxt)
                if amt_m:
                    amount, is_credit = parse_amount(amt_m.group(0))
                    before_amt = _icici_strip_columns(nxt[:amt_m.start()])
                    if before_amt and not re.match(
                        r'^(IN|#.*|\d[\d,]*\.?\d*)$', before_amt, re.IGNORECASE
                    ):
                        desc_parts.append(before_amt)
                    i = j
                    break
                if re.match(
                    r'^(IN|#\s*International Spends|\d[\d,]*\.?\d*)$',
                    nxt, re.IGNORECASE
                ):
                    j += 1
                    continue
                desc_parts.append(nxt)
                j += 1

        desc = clean_description(" ".join(p for p in desc_parts if p))

        if amount <= 0:
            i += 1
            continue
        if any(kw in desc.lower() for kw in _ICICI_SKIP):
            i += 1
            continue
        if date and desc:
            txn_type = classify_transaction(desc, is_credit)
            transactions.append(tag_section({
                "date": date,
                "description": desc,
                "raw_description": line,
                "amount": amount,
                "card": card,
                "txn_type": txn_type,
                "is_credit": is_credit_type(txn_type),
            }, row_section))
        i += 1

    rows = dedup(transactions)
    if rows:
        return rows
    # Primary layout matched nothing — try alternate row shapes, then
    # generic table extraction, before declaring the statement empty.
    rows = _parse_icici_fallback_lines(full_lines, card, statement_year)
    if rows:
        return rows
    generic = _parse_bank(pdf, card, statement_year, clean_description)
    for r in generic:
        r.setdefault("card", card)
    return dedup(generic)


# Axis (Horizon One Glance / Amex Privilege). Layouts seen in the wild:
#   05/04/2026 06/04/2026 MERCHANT NAME 1,234.00 Dr
#   05 Apr 2026 MERCHANT NAME 1,234.00 CR
#   05-04-2026 MERCHANT NAME -500.00
# i.e. an optional posting date, a single amount column and direction in a
# separate DR/CR column (or a sign). The generic parser labelled every Axis
# file Amex because detection fell through to the bare "AXIS BANK" marker;
# detection now separates Horizon first (see DETECTION / detect_bank).
_AXIS_DATE = (
    r"(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{1,2}[\s-](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[\s-]\d{2,4}"
    r"|\d{1,2}[\s-](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"|\d{1,2}/\d{1,2})"
)
# Non-EMI summary sections that follow the transaction table; dated rows
# inside them are not transactions. EMI/loan summary sections instead open
# the EMI section: instalment rows there are captured and tagged, summary
# figures skipped (see _emi_section_row_ok).
_AXIS_STOP_SECTIONS = (
    "rewards summary", "reward points summary", "gst summary",
    "important information", "terms and conditions",
)
_AXIS_ROW_RE = re.compile(
    r"^(" + _AXIS_DATE + r")\s+"
    r"(?:(" + _AXIS_DATE + r")\s+)?"
    r"(.+?)\s+"
    r"(?:₹|Rs\.?|INR)?\s*(-?[\d,]+\.\d{2})\s*(DR|CR)?"
    r"(?:\s+[\d,]+\.\d{2}\s*(?:DR|CR)?){0,2}\s*$",
    re.IGNORECASE,
)


def _parse_axis_lines(text, card, statement_year=None):
    rows = []
    tracker = SectionTracker()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        opened = tracker.feed(line)
        if opened == SECTION_OTHER and rows:
            break  # trailing summary section: no more transactions
        if opened:
            continue  # section header (main table / EMI section / other)
        if should_skip(line):
            continue
        low = line.lower()
        if rows and any(sec in low for sec in _AXIS_STOP_SECTIONS):
            break  # summary sections after the table: no more transactions
        if tracker.section == SECTION_EMI and not _emi_section_row_ok(line):
            continue  # loan-summary figure, not an instalment debit
        if "transaction" in low and "description" in low and "amount" in low:
            continue  # column header
        m = _AXIS_ROW_RE.match(line)
        if not m:
            continue
        date = parse_date(m.group(1), statement_year)
        if not date and statement_year:
            # Year-less dates ("05 Apr", "05/04"): anchor to statement year.
            date = parse_date(f"{m.group(1)} {statement_year}", statement_year) \
                or parse_date(f"{m.group(1)}/{statement_year}", statement_year)
        if not date:
            continue
        desc = clean_description(m.group(3))
        # Drop trailing reference numbers the layout appends to merchants.
        desc = re.sub(r"\s+\d{8,}\s*$", "", desc).strip()
        if not desc or _is_noise_desc(desc):
            continue
        amount = abs(float(m.group(4).replace(",", "")))
        if amount <= 0:
            continue
        marker = (m.group(5) or "").upper()
        is_credit = marker == "CR" or m.group(4).strip().startswith("-")
        txn_type = classify_transaction(desc, is_credit)
        rows.append(tag_section({
            "date": date,
            "description": desc,
            "raw_description": line,
            "amount": amount,
            "card": card,
            "txn_type": txn_type,
            "is_credit": is_credit_type(txn_type),
        }, tracker.section))
    return rows


def parse_axis(pdf, card, statement_year):
    """Axis Horizon / Amex: dedicated line parser, generic strategies as backup."""
    text = ""
    for page in pdf.pages:
        try:
            text += (page.extract_text() or "") + "\n"
        except Exception as exc:
            logger.debug("%s: text extraction failed on a page: %s", card, exc)
    rows = _parse_axis_lines(text, card, statement_year)
    if rows:
        return dedup(rows)
    # Fall back to table/text generic extraction, relabelled to this card.
    generic = _parse_bank(pdf, card, statement_year, clean_description)
    for r in generic:
        r.setdefault("card", card)
    return dedup(generic)


def parse_generic(pdf, card, statement_year):
    return _parse_bank(pdf, card, statement_year, clean_description)


# --------------------------------------------------------------------------- #
# SBI Card / Kotak / Amex (direct) / AU Small Finance / OneCard.
#
# Generic-row parsers: statement rows in the common
# "<date> <description> <amount> [DR|CR]" shape are reused via
# _row_from_text, with a small per-bank line normalisation for the amount
# suffix each bank prints. Table extraction (_parse_bank) is the fallback
# when no line rows match. These formats are implemented from the generic
# row shape and synthetic fixtures; validate against a real statement
# before relying on totals (reconciliation status will flag a mismatch).
# --------------------------------------------------------------------------- #
def _clean_currency_tail(desc):
    """Drop a trailing currency marker left before the amount column."""
    return clean_description(re.sub(r'\s*(?:₹|Rs\.?|INR)$', '', desc or '',
                                    flags=re.IGNORECASE))


def _parse_lines(pdf, card, statement_year, normalise=None):
    """Line-based parse over all pages, then table/text fallback."""
    rows = []
    tracker = SectionTracker()
    for page in pdf.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            logger.debug("%s: text extraction failed: %s", card, exc)
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            tracker.feed(s)
            try:
                r = _row_from_text(normalise(s) if normalise else s,
                                   statement_year, _clean_currency_tail,
                                   tracker.section)
            except Exception:
                r = None  # bad row -> skip, never crash
            if r:
                r["raw_description"] = s
                r["card"] = card
                rows.append(r)
    if rows:
        return dedup(rows)
    return _parse_bank(pdf, card, statement_year, clean_description)


# SBI Card prints a bare D/C suffix after the amount ("1,000.00 D").
_SBI_DC_RE = re.compile(r'([\d,]+\.\d{2})\s+([DC])\s*$', re.IGNORECASE)


def _normalise_sbi(line):
    return _SBI_DC_RE.sub(
        lambda m: f"{m.group(1)} {'DR' if m.group(2).upper() == 'D' else 'CR'}",
        line)


def parse_sbi_card(pdf, card, statement_year):
    """SBI Card: generic rows with D/C amount suffixes normalised to DR/CR."""
    return _parse_lines(pdf, card, statement_year, _normalise_sbi)


def parse_kotak(pdf, card, statement_year):
    """Kotak: generic rows (amounts already carry Dr/Cr)."""
    return _parse_lines(pdf, card, statement_year)


# Amex (direct) prints credits as negative amounts ("-1,000.00").
_AMEX_NEG_RE = re.compile(r'-\s*([\d,]+\.\d{2})\s*$')


def _normalise_amex(line):
    return _AMEX_NEG_RE.sub(r'\1 CR', line)


def parse_amex(pdf, card, statement_year):
    """Amex (direct): generic rows; negative amounts are credits."""
    return _parse_lines(pdf, card, statement_year, _normalise_amex)


def parse_au(pdf, card, statement_year):
    """AU Small Finance: generic rows (amounts already carry Dr/Cr)."""
    return _parse_lines(pdf, card, statement_year)


# OneCard may print whole-rupee amounts with a currency marker and no
# decimal part ("₹1,000"); give those a decimal part so the generic
# amount token can see them. Bare trailing integers are left alone
# (they are usually reference numbers).
_ONECARD_WHOLE_RE = re.compile(r'(?:₹|Rs\.?|INR)\s*([\d,]+)(?!\.\d)\s*$',
                               re.IGNORECASE)
_ONECARD_NEG_RE = re.compile(r'-\s*(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d{2})?)\s*$',
                             re.IGNORECASE)


def _normalise_onecard(line):
    if _ONECARD_NEG_RE.search(line) and "-" in line.rsplit(" ", 2)[-1]:
        return _ONECARD_NEG_RE.sub(r'\1 CR', line)
    return _ONECARD_WHOLE_RE.sub(r'\1.00', line)


def parse_onecard(pdf, card, statement_year):
    """OneCard: generic rows; whole-rupee and negative-credit amounts."""
    return _parse_lines(pdf, card, statement_year, _normalise_onecard)


CARD_PARSER = {
    "HDFC Year End": parse_hdfc_yearend,
    "HDFC Diners Black": parse_hdfc,
    "HDFC Swiggy": parse_hdfc,
    "HSBC Live+": parse_hsbc,
    "IDFC Power+": parse_idfc,
    "IDFC Select": parse_idfc,
    "RBL Bank": parse_rbl,
    "RBL IndianOil": parse_rbl,
    "Amazon ICICI": parse_icici,
    "IndusInd": parse_indusind,
    "Axis Horizon": parse_axis,
    "Axis Amex": parse_axis,
    "Standard Chartered Ultimate": parse_stanchart,
    "SBI Card": parse_sbi_card,
    "Kotak": parse_kotak,
    "Amex": parse_amex,
    "AU Small Finance": parse_au,
    # Same OneCard statement layout; only the card label differs.
    "Federal One": parse_onecard,
    "OneCard": parse_onecard,
}


# --------------------------------------------------------------------------- #
# Reward points extraction
# --------------------------------------------------------------------------- #
_RW_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}


def _rw_int(s):
    """Parse a reward count like '20,354' or '75362.00' to int. 0 on failure."""
    if s is None:
        return 0
    s = str(s).replace(",", "").strip()
    if not s:
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _rw_find(pattern, text, group=1):
    m = re.search(pattern, text, re.IGNORECASE)
    return _rw_int(m.group(group)) if m else 0


def _statement_month_from_text(text):
    """Extract 'YYYY-MM' from a statement-date line. '' if not found.

    Handles 'May 18, 2026', '23 Apr 2026', and 'Statement Date: 18/05/2026'.
    """
    if not text:
        return ""

    def _mk(year, month):
        try:
            mo = int(month)
        except (TypeError, ValueError):
            mo = _RW_MONTHS.get(str(month)[:3].lower(), 0)
        if 1 <= mo <= 12:
            return f"{int(year):04d}-{mo:02d}"
        return ""

    # Anchored on "Statement Date" (handles SC and numeric forms).
    anchored = [
        r'statement date[^A-Za-z0-9]{0,4}([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(20\d{2})',  # Mon DD, YYYY
        r'statement date[^A-Za-z0-9]{0,4}(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(20\d{2})',     # DD Mon YYYY
        r'statement date[^0-9]{0,4}(\d{1,2})[/-](\d{1,2})[/-](20\d{2})',                  # DD/MM/YYYY
    ]
    for i, pat in enumerate(anchored):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            if i == 0:
                return _mk(m.group(3), m.group(1))
            if i == 1:
                return _mk(m.group(3), m.group(2))
            return _mk(m.group(3), m.group(2))

    # Unanchored fallbacks (first occurrence — usually the statement date).
    m = re.search(r'\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),\s*(20\d{2})\b', text)
    if m and m.group(1)[:3].lower() in _RW_MONTHS:
        return _mk(m.group(3), m.group(1))
    m = re.search(r'\b(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(20\d{2})\b', text)
    if m and m.group(2)[:3].lower() in _RW_MONTHS:
        return _mk(m.group(3), m.group(2))
    return ""


def _rewards_icici(text):
    """ICICI Amazon Pay: EARNINGS block with a '<earned> <transferred>' data row."""
    m = re.search(r'EARNINGS', text)
    if not m:
        return None
    dm = re.search(r'(\d{1,7})\s+(\d{1,7})', text[m.end():m.end() + 250])
    if not dm:
        return None
    earned = _rw_int(dm.group(1))
    return {"opening_balance": 0, "earned": earned, "redeemed": 0,
            "closing_balance": earned, "earned_fuel": 0, "earned_grocery": 0,
            "earned_upi": 0, "earned_other": earned}


def _rewards_idfc(text):
    """IDFC FIRST: rewards summary with category breakdown."""
    earned = _rw_find(r'Earned this Month\s*\+?\s*([\d,]+)', text)
    closing = _rw_find(r'Total Reward Points Available[^\d=]*=?\s*([\d,]+)', text)
    # Points opening balance is an integer (the rupee one is 'Opening Balance r419.58').
    om = re.search(r'Opening Balance\s+([\d,]+)(?!\s*\.\d)', text)
    opening = _rw_int(om.group(1)) if om else 0
    redeemed = _rw_find(r'Adjusted/Redeemed\s*-?\s*([\d,]+)', text)
    fuel = _rw_find(r'HPCL[^\n]*?FASTag[^\n]*?([\d,]+)', text)
    grocery = _rw_find(r'Grocery\s*&\s*Utility spends[^\d]*([\d,]+)', text)
    upi = _rw_find(r'UPI spends[^\d]*([\d,]+)', text)
    other = _rw_find(r'Other retail spends[^\d]*([\d,]+)', text)
    if not (earned or closing or opening):
        return None
    if not closing and (opening or earned):
        closing = max(opening + earned - redeemed, 0)
    return {"opening_balance": opening, "earned": earned, "redeemed": redeemed,
            "closing_balance": closing, "earned_fuel": fuel, "earned_grocery": grocery,
            "earned_upi": upi, "earned_other": other}


def _rewards_hdfc(text):
    """HDFC Diners Black: 'Reward Points <closing>' + a 4-number summary row
    (opening, earned, disbursed, adjusted/lapsed). Swiggy (cashback) → None."""
    # Closing balance sits just before the 'Points Earned' label (e.g. '56,534 Points Earned').
    closing = _rw_find(r'([\d,]+)\s+Points Earned', text)
    # The 4-number summary row (opening earned disbursed adjusted) follows the
    # 'Reward Points ...' header block.
    m = re.search(
        r'Reward Points[\s\S]{0,240}?[\r\n]\s*([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\b',
        text,
    )
    if not m and not closing:
        return None
    opening = earned = redeemed = 0
    if m:
        opening = _rw_int(m.group(1))
        earned = _rw_int(m.group(2))
        redeemed = _rw_int(m.group(3))
    if not closing and (opening or earned):
        closing = max(opening + earned - redeemed, 0)
    if not (earned or closing):
        return None
    return {"opening_balance": opening, "earned": earned, "redeemed": redeemed,
            "closing_balance": closing, "earned_fuel": 0, "earned_grocery": 0,
            "earned_upi": 0, "earned_other": earned}


def _rewards_hsbc(text):
    """HSBC LIVE+ is a cashback card (no reward-point summary) → None."""
    m = re.search(r'reward points?\b[^\n]*?opening[^\d]*([\d,]+)[^\d]+([\d,]+)[^\d]+([\d,]+)',
                  text, re.IGNORECASE)
    if not m:
        return None
    opening, earned, closing = (_rw_int(m.group(i)) for i in (1, 2, 3))
    return {"opening_balance": opening, "earned": earned, "redeemed": 0,
            "closing_balance": closing, "earned_fuel": 0, "earned_grocery": 0,
            "earned_upi": 0, "earned_other": earned}


def _rewards_sc(text):
    """Standard Chartered: REWARDS POINTS SUMMARY card row(s)."""
    best = None
    for m in re.finditer(
        r'(?i)Mastercard\s+points\s+([\d.,]+)\s+([\d.,]+)\s+([\d.,]+)\s+([\d.,]+)', text
    ):
        opening = _rw_int(m.group(1))
        earned = _rw_int(m.group(2))
        adjusted = _rw_int(m.group(3))
        closing = _rw_int(m.group(4))
        if best is None or earned > best["earned"]:
            best = {"opening_balance": opening, "earned": earned, "redeemed": adjusted,
                    "closing_balance": closing, "earned_fuel": 0, "earned_grocery": 0,
                    "earned_upi": 0, "earned_other": earned}
    return best


def _rewards_generic(text):
    """Best-effort sweep for banks without a bespoke reward parser."""
    m = re.search(
        r'(?:reward|points)\s+(?:balance|earned|summary)[^\n]*\n[^\n]*?(\d[\d,]+)',
        text, re.IGNORECASE,
    )
    if not m:
        return None
    earned = _rw_int(m.group(1))
    if not earned:
        return None
    return {"opening_balance": 0, "earned": earned, "redeemed": 0,
            "closing_balance": earned, "earned_fuel": 0, "earned_grocery": 0,
            "earned_upi": 0, "earned_other": earned}


_REWARD_EXTRACTORS = {
    "Amazon ICICI": _rewards_icici,
    "IDFC Power+": _rewards_idfc,
    "IDFC Select": _rewards_idfc,
    "HSBC Live+": _rewards_hsbc,
    "Standard Chartered Ultimate": _rewards_sc,
    "HDFC Diners Black": _rewards_hdfc,
    "HDFC Swiggy": _rewards_hdfc,
}


def _extract_rewards(card, text):
    """Dispatch to a bank reward extractor. Never raises — returns dict or None."""
    try:
        fn = _REWARD_EXTRACTORS.get(card, _rewards_generic)
        rewards = fn(text)
        if rewards is None:
            return None
        # Ensure all keys present.
        for k in ("opening_balance", "earned", "redeemed", "closing_balance",
                  "earned_fuel", "earned_grocery", "earned_upi", "earned_other"):
            rewards[k] = int(rewards.get(k, 0) or 0)
        return rewards
    except Exception as exc:
        logger.debug("reward extraction failed for %s: %s", card, exc)
        return None


def _month_from_transactions(txns):
    """Most recent YYYY-MM among transaction dates (statement-period anchor)."""
    months = [t["date"][:7] for t in txns if t.get("date") and len(t["date"]) >= 7]
    return max(months) if months else ""


# --------------------------------------------------------------------------- #
# Statement summary + reconciliation
# --------------------------------------------------------------------------- #
# Generic header labels across banks. Order matters: specific labels first so
# e.g. "minimum amount due" is never read as the total.
_TOTAL_DUE_LABELS = (
    r"total\s+amount\s+due",
    r"total\s+payment\s+due",
    r"net\s+amount\s+due",
    r"total\s+amount\s+payable",
    r"amount\s+payable",
    r"total\s+payable",
    r"balance\s+due",
    r"net\s+outstanding(?:\s+balance)?",
    r"total\s+outstanding(?:\s+balance)?",
    r"total\s+due(?:\s+amount)?",
    r"total\s+bill\s+amount",
    r"statement\s+balance",
    r"new\s+balance",
    r"outstanding\s+(?:balance|amount)",
    r"closing\s+balance",
    r"balance\s+payable",
    r"net\s+payable",
    r"payable\s+amount",
    r"amount\s+to\s+pay",
    r"bill\s+amount",
    r"(?<!minimum )(?<!min\. )(?<!min )amount\s+due",
)
_MINIMUM_DUE_LABELS = (
    r"minimum\s+amount\s+due",
    r"minimum\s+payment\s+due",
    r"min\.?\s+amount\s+due",
    r"minimum\s+amount\s+payable",
    r"minimum\s+payable",
    r"minimum\s+payment",
    r"minimum\s+due",
    r"minimum\s+amount\s+to\s+pay",
    r"min\.?\s+due",
    r"minimum\s+to\s+pay",
)
_DUE_DATE_LABELS = (
    r"payment\s+due\s+date",
    r"due\s+date",
    r"pay\s+by\s+date",
    r"last\s+date\s+(?:for|of)\s+payment",
    r"payment\s+by",
    r"pay\s+by\b",
    r"due\s+on",
    r"last\s+date\s+to\s+pay",
)
# Amount with optional currency marker; Indian comma grouping included.
_SUMMARY_AMOUNT = r"(?:₹|rs\.?|inr)?[^\S\n]*(-?[\d,]+(?:\.\d{1,2})?)"
# Date shapes seen in statement headers.
_SUMMARY_DATE = (
    r"(\d{1,2}[\s/-][A-Za-z]{3,9}[\s/-]\d{2,4}"
    r"|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}"
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{4}-\d{2}-\d{2})"
)


def _parse_any_date(raw):
    """Parse a header date in any common statement format to ISO, or None."""
    raw = re.sub(r"\s+", " ", (raw or "").strip().strip(","))
    if not raw:
        return None
    iso = parse_date(raw)
    if iso:
        return iso
    for fmt in ("%b %d %Y", "%B %d %Y", "%b %d, %Y", "%B %d, %Y",
                "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _find_labeled(text, labels, value_pattern):
    """First value for a label, in layout-preference order.

    1. label then value on the same line ("Total Amount Due: 1,234.00")
    2. value then label on the same line (table columns: "1,234.00 Total Due")
    3. label then value on the next line (stacked summary boxes)

    Keeping same-line matches ahead of next-line ones stops a label whose
    value precedes it from swallowing the next field's number.
    """
    patterns = (
        lambda label: label + r"[^\S\n]*[:=\-]?[^\S\n]*(?:\((?:₹|rs\.?|inr)\))?[^\S\n]*" + value_pattern,
        lambda label: value_pattern + r"[^\S\n]{1,4}" + label + r"\b",
        lambda label: label + r"[^\S\n]*[:=\-]?[^\S\n]*(?:\((?:₹|rs\.?|inr)\))?[^\S\n]*\n[^\S\n]*" + value_pattern,
    )
    for make in patterns:
        for label in labels:
            m = re.search(make(label), text, re.IGNORECASE)
            if m:
                return m.group(1)
    return None


def _summary_amount(text, labels):
    raw = _find_labeled(text, labels, _SUMMARY_AMOUNT)
    if raw is None:
        return None
    try:
        return round(float(raw.replace(",", "")), 2)
    except ValueError:
        return None


def _summary_column_layout(text):
    """Header box printed as a label row over a value row.

    e.g. "Total Amount Due  Minimum Amount Due  Payment Due Date" on one
    line and "12,345.00  500.00  01 Jan 2027" on the next. Label-then-value
    matching cannot read this (every label would swallow the first
    value), so map values to labels by column order instead.
    """
    lines = [ln for ln in (text or "").splitlines()]
    label_specs = (
        ("total_due", _TOTAL_DUE_LABELS),
        ("minimum_due", _MINIMUM_DUE_LABELS),
        ("due_date", _DUE_DATE_LABELS),
    )
    for i, line in enumerate(lines[:-1]):
        found = []
        for field, labels in label_specs:
            for label in labels:
                m = re.search(label, line, re.IGNORECASE)
                if m:
                    found.append((m.start(), field))
                    break
        fields = {f for _, f in found}
        if len(fields) < 2 or "total_due" not in fields:
            continue
        value_line = next((ln for ln in lines[i + 1:i + 4] if ln.strip()), "")
        amounts = [float(a.replace(",", ""))
                   for a in re.findall(r"-?[\d,]+\.\d{2}", value_line)]
        dates = re.findall(_SUMMARY_DATE, value_line)
        out = {}
        amount_fields = [f for _, f in sorted(found) if f != "due_date"]
        for field, amount in zip(amount_fields, amounts):
            out[field] = round(amount, 2)
        if "due_date" in fields and dates:
            out["due_date"] = _parse_any_date(dates[0])
        if out.get("total_due") is not None:
            return out
    return {}



def extract_statement_summary(text, card=None):
    """Extract header figures from statement text, best-effort and generic.

    Returns a dict with ``card``, ``total_due``, ``minimum_due``,
    ``due_date``, ``statement_date``, ``period_start``, ``period_end`` and
    ``statement_month`` (amounts as floats, dates as ISO strings; missing
    values are None). Patterns cover the label variants Indian banks use
    (total amount due / total payment due / net amount due / amount
    payable, minimum ..., payment due date, statement/billing period).
    """
    text = text or ""
    total_due = _summary_amount(text, _TOTAL_DUE_LABELS)
    minimum_due = _summary_amount(text, _MINIMUM_DUE_LABELS)

    due_raw = _find_labeled(text, _DUE_DATE_LABELS, _SUMMARY_DATE)
    due_date = _parse_any_date(due_raw) if due_raw else None

    column = _summary_column_layout(text)
    if column:
        total_due = column.get("total_due", total_due)
        minimum_due = column.get("minimum_due", minimum_due)
        due_date = column.get("due_date") or due_date

    # Statement period: "<label> 05 Apr 2026 to 04 May 2026" (also - / –).
    period_start = period_end = None
    m = re.search(
        r"(?:statement|billing|transaction)?\s*(?:period|cycle)(?:\s+from)?[^\n0-9A-Za-z]{0,6}"
        + _SUMMARY_DATE + r"\s*(?:to|through|[-–—])\s*" + _SUMMARY_DATE,
        text, re.IGNORECASE,
    )
    if not m:
        m = re.search(
            r"for\s+the\s+period[^\n0-9A-Za-z]{0,6}"
            + _SUMMARY_DATE + r"\s*(?:to|through|[-–—])\s*" + _SUMMARY_DATE,
            text, re.IGNORECASE,
        )
    if m:
        period_start = _parse_any_date(m.group(1))
        period_end = _parse_any_date(m.group(2))

    # Statement (generation) date.
    statement_date = None
    sd_raw = _find_labeled(
        text, (r"statement\s+date", r"billing\s+date", r"statement\s+generated\s+on"),
        _SUMMARY_DATE,
    )
    if sd_raw:
        statement_date = _parse_any_date(sd_raw)
    if period_end is None:
        period_end = statement_date

    # Credit limit (for the amount sanity guard). Only lines that say
    # "credit limit" without available/cash/utilised qualifiers; the
    # largest such figure is the total limit when sub-limits are listed.
    credit_limit = None
    for line in text.splitlines():
        low = line.lower()
        if "credit limit" not in low:
            continue
        if any(q in low for q in ("available", "cash", "utilis", "utiliz")):
            continue
        amounts = [float(a.replace(",", ""))
                   for a in re.findall(r"[\d,]+\.\d{2}", line)]
        amounts = [a for a in amounts if a >= 10000]
        if amounts:
            credit_limit = max([credit_limit or 0] + amounts)

    # Sanity: a minimum due above the total due (or negative) is an
    # extraction error (columns read in the wrong order, a credit-limit
    # figure picked up, ...). Report it as unknown rather than
    # showing an impossible minimum.
    minimum_due_unknown = False
    if minimum_due is not None and (
            minimum_due < 0
            or (total_due is not None and total_due >= 0
                and minimum_due > total_due)):
        minimum_due = None
        minimum_due_unknown = True

    month_source = period_end or statement_date
    return {
        "minimum_due_unknown": minimum_due_unknown,
        "credit_limit": credit_limit,
        "card": card,
        "no_transactions_text": bool(re.search(
            r"no\s+(?:transactions?|purchases?|activity)\b"
            r"|there\s+(?:are|were)\s+no\s+transactions?",
            text, re.IGNORECASE)),
        "total_due": total_due,
        "minimum_due": minimum_due,
        "due_date": due_date,
        "statement_date": statement_date,
        "period_start": period_start,
        "period_end": period_end,
        "statement_month": month_source[:7] if month_source else None,
    }


def diagnose_empty_statement(summary, transactions):
    """Explain a 0-transaction parse: genuinely empty vs likely parser miss.

    Returns "" when transactions were found, else one of:
    ``zero_total_due`` / ``no_transactions_text`` (genuinely empty),
    ``parser_miss_suspected`` (money is due but no rows were extracted),
    ``unknown_empty`` (no header total to judge by).
    """
    if transactions:
        return ""
    summary = summary or {}
    if summary.get("no_transactions_text"):
        return "no_transactions_text"
    total_due = summary.get("total_due")
    if total_due is not None:
        return "zero_total_due" if float(total_due) == 0 else "parser_miss_suspected"
    return "unknown_empty"



def _apply_sanity_guards(txns, summary, source_file=""):
    """Drop rows that cannot be real transactions; return (kept, warnings).

    Two guards, both counted and reported rather than silent:
    - amount above the statement's credit limit (summary/limit rows that
      leaked through a bank parser; payments are exempt — an advance
      payment can legitimately be large);
    - date far outside the statement window (period ±45 days, or an
      equivalent window around the statement/due/filename date) — these
      are misread dates (validity, date of birth, reference numbers).
    """
    summary = summary or {}
    warnings = []
    kept = list(txns or [])

    credit_limit = summary.get("credit_limit")
    if credit_limit:
        before = len(kept)
        kept = [t for t in kept
                if t.get("txn_type") == "payment"
                or abs(float(t.get("amount") or 0)) <= float(credit_limit)]
        dropped = before - len(kept)
        if dropped:
            warnings.append(
                f"{dropped} row(s) dropped: amount above credit limit "
                f"(likely summary/limit rows)")

    def _d(iso):
        try:
            return datetime.strptime(iso, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    start = end = None
    p_start, p_end = _d(summary.get("period_start")), _d(summary.get("period_end"))
    s_date, due = _d(summary.get("statement_date")), _d(summary.get("due_date"))
    if p_start and p_end and p_end >= p_start:
        start, end = p_start - timedelta(days=45), p_end + timedelta(days=45)
    elif s_date:
        start, end = s_date - timedelta(days=75), s_date + timedelta(days=45)
    elif p_end:
        start, end = p_end - timedelta(days=75), p_end + timedelta(days=45)
    elif due:
        start, end = due - timedelta(days=95), due + timedelta(days=25)
    else:
        m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", source_file or "")
        if m:
            anchor = _d("-".join(m.groups()))
            if anchor:
                start, end = anchor - timedelta(days=75), anchor + timedelta(days=45)
    if start and end:
        before = len(kept)
        kept = [t for t in kept
                if (_d(t.get("date")) is None
                    or start <= _d(t.get("date")) <= end)]
        dropped = before - len(kept)
        if dropped:
            warnings.append(
                f"{dropped} row(s) dropped: date outside statement "
                f"window {start.isoformat()} to {end.isoformat()} "
                f"(likely misread dates)")
    return kept, warnings


def build_statement_record(summary, transactions, card=None, source_file=None,
                           warnings=None):
    """Combine an extracted summary with parsed transactions + reconciliation.

    ``parsed_total`` is parsed net cost (net spend + fees + interest;
    payments excluded). Reconciliation is informative, not a hard
    assertion: a statement's total due also reflects the previous balance
    and payments, so parsed cost can legitimately differ. Status is
    ``ok`` when the difference is within max(₹100, 2% of total due),
    ``warn`` when it is larger, ``unknown`` when no total due was found.
    A 0-transaction statement also carries ``empty_reason`` (see
    diagnose_empty_statement) so a genuinely empty month is not reported
    like a parser failure.
    """
    summary = summary or {}
    txns = transactions or []
    totals = aggregate_types(txns)
    parsed_total = round(totals["net_cost"], 2)
    total_due = summary.get("total_due")
    if total_due is None:
        status, difference, coverage = "unknown", None, None
    else:
        difference = round(parsed_total - total_due, 2)
        coverage = round(parsed_total / total_due * 100, 1) if total_due > 0 else None
        tolerance = max(100.0, 0.02 * abs(total_due))
        status = "ok" if abs(difference) <= tolerance else "warn"
    statement_month = (
        summary.get("statement_month")
        or _month_from_transactions(txns)
        or None
    )
    return {
        "card": card or summary.get("card"),
        "source_file": source_file,
        "statement_month": statement_month,
        "month": statement_month,
        "period_start": summary.get("period_start"),
        "period_end": summary.get("period_end"),
        "statement_date": summary.get("statement_date"),
        "total_due": total_due,
        "minimum_due": summary.get("minimum_due"),
        "minimum_due_unknown": bool(summary.get("minimum_due_unknown")),
        "due_date": summary.get("due_date"),
        "parsed_total": parsed_total,
        "parsed_gross": round(totals["gross_spend"], 2),
        "parsed_credits": round(totals["credits"], 2),
        "parsed_refunds": round(totals["refunds"], 2),
        "parsed_cashback": round(totals["cashback"], 2),
        "parsed_reversals": round(totals["reversals"], 2),
        "parsed_fees": round(totals["fees"], 2),
        "parsed_interest": round(totals["interest"], 2),
        "parsed_payments": round(totals["payments"], 2),
        "parsed_unmatched_credits": round(
            totals.get("unmatched_credits", 0.0), 2),
        "parsed_net_spend": round(totals["net_spend"], 2),
        "parsed_net_cost": parsed_total,
        "txn_count": len(txns),
        "difference": difference,
        "coverage_pct": coverage,
        "status": status,
        "empty_reason": diagnose_empty_statement(summary, txns),
        "credit_limit": summary.get("credit_limit"),
        "warnings": list(warnings or []),
    }


# A description that is just a date, optionally prefixed with "To" (statement
# period fragments like "To 04 MAR 2026" / "04 Mar 2026" / "21/01/26").
_NOISE_DATE_RE = re.compile(
    r'^(?:to\s+)?\d{1,2}[\s/.\-]+(?:[a-z]{3,9}|\d{1,2})[\s/.\-]+\d{2,4}$', re.IGNORECASE
)
# Balance / summary phrases that are never real spends.
_NOISE_SUBSTR = (
    "net outstanding", "outstanding balance", "opening balance", "closing balance",
    "previous balance", "balance carried", "net amount due",
    "balance brought", "brought forward", "carried forward",
    "available limit", "cash limit", "credit limit", "total limit",
    "total purchases", "total credits", "total debits", "total payments",
    "points balance", "principal outstanding", "loan outstanding",
    "minimum amount due", "total amount due", "amount due",
)


def _is_noise_desc(desc):
    """True for non-merchant artifacts that leak from summary/footer rows:
    account balances, statement-period dates, 'Convert' EMI flags, and stray
    statement-text fragments. Applied to every parsed transaction."""
    if not desc:
        return True
    low = desc.strip().lower()
    if low in ("convert", "convert to emi", "balance"):
        return True
    if any(k in low for k in _NOISE_SUBSTR):
        return True
    if _NOISE_DATE_RE.match(low):
        return True
    if re.match(r'^[a-z]{1,3}\s+statement$', low):  # 'il statement', 'ch statement'
        return True
    return False


# --------------------------------------------------------------------------- #
# Detection + dispatch
# --------------------------------------------------------------------------- #
def detect_card_from_text(text):
    """Detect the card from statement header text. Returns "" if unrecognized."""
    text_upper = (text or "").upper()
    for card_name, markers in DETECTION.items():
        if any(m in text_upper for m in markers):
            return card_name
    return ""


def _card_hint_from_filename(pdf_path):
    """Card hint from a fetcher-style filename, or "".

    Statement headers do not always name the card variant (Axis One Glance
    files can fall through to the generic Axis marker and be mislabelled).
    The fetcher names files ``<bank>_<card-slug>_<date>_...``; that slug is
    a reliable tiebreaker when header detection is generic or empty. An
    explicit header match for a different card always wins over the hint.
    """
    name = os.path.basename(str(pdf_path)).lower()
    if "federal" in name:
        return "Federal One"
    if "horizon" in name:
        return "Axis Horizon"
    if "amex" in name or "privilege" in name:
        return "Axis Amex"
    return ""


def _resolve_card_hint(card, text, hint):
    """Filename slug breaks ties only for generic/empty header detection.

    The generic Axis fallback ("AXIS BANK" marker) is exactly where
    Horizon One Glance files used to land, mislabelled as Amex. An
    explicit Amex/Privilege header still wins over a filename hint.
    """
    if hint == "Axis Horizon" and card in ("", "Axis Amex"):
        explicit_amex = any(
            marker in (text or "").upper()
            for marker in ("AXIS BANK AMEX", "AMEX PRIVILEGE",
                           "AMERICAN EXPRESS", "PRIVILEGE CREDIT CARD")
        )
        if not explicit_amex:
            return hint
    # Federal One statements carry OneCard branding; a federal filename
    # slug wins over the generic OneCard header match.
    if hint == "Federal One" and card in ("", "OneCard"):
        return hint
    if hint and not card:
        return hint
    return card


def detect_bank(pdf_path):
    """Detect the card from the first 3 pages. Returns "" if unrecognized."""
    text = ""
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages[:3]:  # check first 3 pages
            text += (page.extract_text() or "")
    card = detect_card_from_text(text)
    hint = _card_hint_from_filename(pdf_path)
    return _resolve_card_hint(card, text, hint)


def detect_and_parse(pdf_path):
    """Detect the bank, parse it, and extract reward points.

    Returns ``{"transactions": [...], "rewards": dict|None,
    "statement": dict|None, "card": str}``. Each transaction
    dict has: date, description, raw_description, amount, card, category,
    confidence, suggested_category, source_file. Returns empty transactions (and
    rewards None) if the bank is unrecognized. Uses context managers throughout.
    """
    card = detect_bank(pdf_path)
    if not card:
        logger.error("Bank format not recognized: %s", os.path.basename(pdf_path))
        return {"transactions": [], "rewards": None, "statement": None,
                "card": "", "warnings": [],
                "empty_reason": "unrecognized_format"}

    with pdfplumber.open(pdf_path) as pdf:
        head = ""
        full = []
        for idx, page in enumerate(pdf.pages):
            txt = page.extract_text() or ""
            full.append(txt)
            if idx < 3:
                head += txt
        full_text = "\n".join(full)
        statement_year = _statement_year_from_text(head)
        parser_fn = CARD_PARSER.get(card, parse_generic)
        # Standard Chartered returns (transactions, rewards_list); others a list.
        sc_rewards_list = []
        if card == "Standard Chartered Ultimate":
            raw_rows, sc_rewards_list = parser_fn(pdf, card, statement_year)
        else:
            raw_rows = parser_fn(pdf, card, statement_year)
    # pdf is closed here.

    source_file = os.path.basename(pdf_path)
    txns = []
    noise_dropped = 0
    for r in raw_rows:
        desc = r["description"]
        if _is_noise_desc(desc):  # drop balances, statement dates, 'Convert' flags
            noise_dropped += 1
            continue
        txn_type = normalize_type(r)
        cat = categorizer.categorize(desc)
        category, confidence = cat["category"], cat["confidence"]
        if txn_type == "payment":
            category, confidence = "Payments", 1.0
        elif txn_type == "cashback":
            category, confidence = "Cashback", 1.0
        elif txn_type in ("fee", "interest"):
            category, confidence = "Fees & Charges", 1.0
        elif txn_type == "reversal" and confidence == 0.0:
            category, confidence = "Refunds", 1.0
        elif txn_type in ("refund", "unmatched_credit") and confidence == 0.0:
            # Merchant credit: its own bucket until aggregation matches
            # it to the original purchase category. Unmatched credits
            # do not net against spend pending that match/review.
            category, confidence = "Refunds", 0.0
        txns.append({
            "date": r["date"],
            "description": desc,
            "raw_description": r.get("raw_description", desc),
            "amount": abs(float(r["amount"] or 0)),
            "card": r.get("card", card),  # honor parser-inferred card (e.g. HDFC Year End)
            "category": category,
            "confidence": confidence,
            "suggested_category": "",
            "source_file": source_file,
            "card_number": r.get("card_number", ""),
            "txn_type": txn_type,
            "is_credit": is_credit_type(txn_type),
            "section": r.get("section", "") or "",
            "emi_flag": r.get("emi_flag"),
        })

    # Reward points (never fails the parse). SC combines its per-sub-card rows
    # into one account-level summary; other banks use the text extractors.
    if card == "Standard Chartered Ultimate":
        if sc_rewards_list:
            rewards = {
                "opening_balance": sum(r["opening_balance"] for r in sc_rewards_list),
                "earned": sum(r["earned"] for r in sc_rewards_list),
                "redeemed": sum(r["redeemed"] for r in sc_rewards_list),
                "closing_balance": sum(r["closing_balance"] for r in sc_rewards_list),
                "earned_fuel": 0, "earned_grocery": 0, "earned_upi": 0,
                "earned_other": sum(r["earned"] for r in sc_rewards_list),
                "card_breakdown": sc_rewards_list,
            }
        else:
            rewards = None
    else:
        rewards = _extract_rewards(card, full_text)
    if rewards is not None:
        month = _statement_month_from_text(full_text) or _month_from_transactions(txns)
        rewards["statement_month"] = month

    # Statement header summary + reconciliation. Header figures live on the
    # first pages; fall back to the full text for anything missing there.
    summary = extract_statement_summary(head, card=card)
    if (summary["total_due"] is None or summary["due_date"] is None
            or summary.get("credit_limit") is None
            or summary.get("period_start") is None):
        fallback = extract_statement_summary(full_text, card=card)
        for key, value in fallback.items():
            if summary.get(key) is None and value is not None:
                summary[key] = value
    # Sanity guards: drop summary/limit rows above the credit limit and
    # misread dates far outside the statement window, with warnings.
    txns, warnings = _apply_sanity_guards(txns, summary, source_file)
    if noise_dropped:
        warnings.append(
            f"{noise_dropped} summary/balance row(s) dropped")
    for w in warnings:
        logger.warning("%s: %s", source_file, w)
    statement = build_statement_record(summary, txns, card=card,
                                       source_file=source_file,
                                       warnings=warnings)

    return {"transactions": txns, "rewards": rewards,
            "statement": statement, "card": card,
            "warnings": warnings,
            "empty_reason": statement.get("empty_reason", "")}


def parse_file(pdf_path):
    """Parse one PDF into the {"ok", "card", "transactions", "rewards", "error"} envelope.

    Never raises — a bad file is reported via the dict so a batch keeps going.
    Used by the FastAPI ``/api/parse`` route.
    """
    source_file = os.path.basename(pdf_path)
    result = {"ok": False, "card": None, "transactions": [], "rewards": None,
              "statement": None, "error": None, "empty_reason": "",
              "warnings": []}
    try:
        parsed = detect_and_parse(pdf_path)
        txns = parsed["transactions"]
        result["transactions"] = txns
        result["rewards"] = parsed.get("rewards")
        result["statement"] = parsed.get("statement")
        result["card"] = (txns[0]["card"] if txns
                          else (parsed.get("card") or detect_bank(pdf_path) or None))
        result["empty_reason"] = parsed.get("empty_reason", "")
        result["warnings"] = parsed.get("warnings", [])
        result["ok"] = True
    except Exception as exc:  # never crash the batch on one file
        result["error"] = str(exc)
        logger.error("Failed to parse %s: %s", source_file, exc)
    return result


# --------------------------------------------------------------------------- #
# Debug helper
# --------------------------------------------------------------------------- #
def test_parser(pdf_path):
    """Debug a single PDF without touching the database.

    Usage: python -c "from backend.parser import test_parser; test_parser('file.pdf')"
    """
    parsed = detect_and_parse(pdf_path)
    transactions = parsed["transactions"]
    rewards = parsed.get("rewards")
    if not transactions:
        print(f"❌ No transactions extracted from {pdf_path}")
        if rewards:
            print(f"   (rewards found: {rewards})")
        return
    print(f"✅ {len(transactions)} transactions extracted")
    print(f"   Card:       {transactions[0].get('card', 'unknown')}")
    print(f"   Date range: {transactions[0]['date']} → {transactions[-1]['date']}")
    print("\nFirst 5:")
    for t in transactions[:5]:
        print(f"  {t['date']}  {t['description'][:45]:<45}  ₹{t['amount']:>10,.2f}")
    print("\nLast 3:")
    for t in transactions[-3:]:
        print(f"  {t['date']}  {t['description'][:45]:<45}  ₹{t['amount']:>10,.2f}")
    cats = {}
    for t in transactions:
        cats[t.get("category", "?")] = cats.get(t.get("category", "?"), 0) + t["amount"]
    print("\nCategories:")
    for cat, total in sorted(cats.items(), key=lambda x: -x[1]):
        print(f"  {cat:<25} ₹{total:>10,.2f}")
    if rewards:
        print("\nRewards:")
        print(f"  month={rewards.get('statement_month')} opening={rewards['opening_balance']} "
              f"earned={rewards['earned']} redeemed={rewards['redeemed']} "
              f"closing={rewards['closing_balance']} "
              f"(fuel={rewards['earned_fuel']} grocery={rewards['earned_grocery']} "
              f"upi={rewards['earned_upi']} other={rewards['earned_other']})")
