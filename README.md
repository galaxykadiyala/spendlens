# SpendLens 💳

> Indian credit-card spending analyzer. Drop your bank statements in, get a beautiful local dashboard. Nothing is uploaded anywhere — all parsing and storage happen on your machine.

Works with HDFC (Diners Black, Swiggy, Year-End), HSBC LIVE+, IDFC First (Power+, Select), RBL (IndianOil XTRA & plain), Amazon Pay ICICI, IndusInd (CRED RuPay), Axis, Standard Chartered, SBI Card, Kotak, Amex (direct), AU Small Finance, and OneCard.

![Dashboard](docs/screenshot.png)

## What you get

A dark, local dashboard with:

- **Overview** — **net spend** headline (refunds/cashback netted) with gross/net toggle, breakdown strip, **From–To month range** and a per-month spend breakdown
- **Categories** — donut + sortable table, with **This Month / Last 3M / 6M / This Year / All** range pills
- **Monthly** — stacked-area trend by category; click a month to expand its transactions
- **Cards** — spend comparison, per-card category splits, editable card details (credit limit, annual fee, fee-waiver progress from trailing spend, points balance/expiry with ≤60-day warnings) and configurable reward rates
- **Merchants** — top merchants by spend
- **Rewards** — reward-point balances, trend, effective earn-rate per card, category optimizer, and a **“Which card should I use?”** picker that ranks cards for an amount + category by configured rates (observed statement rates fill gaps)
- **Transactions** — search/filter/sort (including by type: purchase/refund/cashback/fee/payment…), inline re-categorize, **exclude** rows from totals, **auto-match refunds**, CSV/JSON/statements export
- **Review Queue** — confirm categories for unknown merchants (safe: only saves rows you review), multi-select bulk categorize, and corrections learn merchant rules (opt-out checkbox) that apply retroactively with the re-tagged count shown
- **Rules** — edit/delete your categorization rules with match-count previews, and browse the built-in keyword rules (your rules always win)
- **Insights** — red/amber/green spending alerts
- **Statements** — latest statement per card (total/minimum due, due date) with a paid / partially paid / unpaid / unknown payment-status heuristic, overdue and days-left badges, full statement history, and a month-end markdown report generator
- **Budgets** — one monthly limit per category, progress bars against net spend (refunds/cashback netted), overspend and close-to-limit alerts, pace projection

---

## Prerequisites

- **Python 3.11+**
- **Node.js 18+** and npm — needed for the first frontend build and for
  frontend development; once `frontend/dist` is built, running SpendLens
  needs only Python
- (optional) `qpdf` if you need to bulk-unlock password-protected PDFs

---

## Quickstart (one command)

```bash
git clone https://github.com/YOUR_USERNAME/spendlens
cd spendlens
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional; defaults work, edit to customize
./run.sh                    # or: make run
```

Open **http://127.0.0.1:8000**. `run.sh` checks your Python version,
builds the frontend into `frontend/dist` if it isn't built yet (installing
npm dependencies first when needed), and serves the dashboard and API from
one process. A missing `.env` is just a reminder, not an error — the
defaults are fine to start with. Useful variants:

```bash
./run.sh --rebuild          # force a fresh frontend build
PORT=9000 ./run.sh          # serve on another port (HOST also works)
```

The manual steps below are the same thing, spelled out.

## Setup (manual)

```bash
git clone https://github.com/YOUR_USERNAME/spendlens
cd spendlens

# 1) Backend — create a virtualenv and install deps
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

# 2) Frontend — install deps
cd frontend && npm install && cd ..

# 3) Config — copy the example env and set your monthly income
cp .env.example .env
# edit .env if needed (MONTHLY_INCOME, STATEMENTS_FOLDER, DB_PATH, optional ANTHROPIC_API_KEY)
```

## Add your statements

1. **Unlock** any password-protected PDFs (see [PDF unlocking](#pdf-unlocking) below).
2. Put the unlocked PDFs in **`data/statements/`** (create it if it doesn't exist):

   ```bash
   mkdir -p data/statements
   cp /path/to/*.pdf data/statements/
   ```

   This folder is **git-ignored**, so your statements never get committed.

## Parse

With the virtualenv active:

```bash
python parse.py --folder ./data/statements
```

This reads every PDF, detects the bank, extracts **all** rows — purchases, refunds, cashback, reversals, fees, interest and payments, each stored with a `txn_type` — categorizes them, and writes to a local SQLite DB at `data/spendlens.db`. Re-running is **idempotent** — already-parsed files are skipped unless you pass `--force` or `--clear`.

### Net spend: refunds and cashback count

Spend figures are **net** by default:

- **Net spend** = debits − refunds − cashback − reversals
- **Net cost** = net spend + fees + interest (shown separately)
- **Payments** (paying the bill) are never spend and are excluded from both
- A refund matched to its original purchase (same card, merchant and amount) nets in that purchase's category; unmatched refunds sit in a **Refunds** category and are flagged in the API (`refund_unmatched`)
- The Overview has a **net/gross toggle**; API responses carry `gross_spend`, `refunds`, `cashback`, `reversals`, `fees`, `interest`, `payments`, `net_spend` and `net_cost` per month, category, card and merchant

**Upgrading an existing database:** existing rows are typed automatically on first start. To capture credits from statements parsed before this feature, re-parse them:

```bash
python parse.py --folder ./data/statements --force   # dedupe-safe: adds credits, skips known debits
```

Use `--clear` instead for a clean rebuild — recommended if a parser label fix (e.g. Axis Horizon vs Amex) needs to relabel rows already stored under the wrong card, since fingerprints include the card.

### Trust checks: dedupe + reconciliation

- **Duplicate protection** — every transaction gets a fingerprint (hash of date, amount, normalized merchant, card and transaction type, plus an occurrence index for identical purchases listed twice in one statement). Re-importing a file, or importing overlapping statements, skips duplicates instead of double-counting; the parse summary reports how many were skipped. Known limitation: a genuinely new purchase identical in date, amount, merchant, and card to one already stored, arriving in a different file without its twin, is treated as a duplicate — that combination across overlapping statements is far more often the same purchase.
- **Statement reconciliation** — for each file, the statement header (total due, minimum due, due date, period) is extracted where possible and stored alongside the parsed total. The parse summary reports `ok` (parsed spend within ₹100 / 2% of total due), `warn` (larger gap — worth checking for missed pages, though a previous balance or payments also cause gaps), and `unknown` (no total due found). Records are available at `GET /api/statements`, and `/api/summary` includes `due_soon` (latest statement per card, soonest due date first).
- **Merchant normalization** — gateway prefixes (`RSP*`, `PAYU*`, `RAZORPAY*`, …), city suffixes, and reference numbers are stripped for categorization and merchant grouping, so `RSP*SWIGGY BENGALURU IN` and `SWIGGY` count as one merchant. Stored descriptions are unchanged.

## Run

**One command** (production-style, single process on port 8000):

```bash
./run.sh        # or: make run
```

This serves the built frontend and the API together at
**http://127.0.0.1:8000** (interactive API docs at `/docs`). The frontend
is rebuilt only when `frontend/dist` is missing, or with `./run.sh --rebuild`.

**Development (two terminals, hot reload):**

**Terminal 1 — backend API** (from the repo root, venv active):

```bash
uvicorn backend.main:app --reload
```

Serves the API at `http://localhost:8000` (interactive docs at `/docs`).

**Terminal 2 — frontend**:

```bash
cd frontend && npm run dev
```

Open **http://localhost:5173**. The dev server proxies `/api` to the backend on port 8000, so **both must be running**.

---

## Using it on another machine

The code is in git, but your **data is not** (`data/`, `.env`, `node_modules/` are git-ignored). So on a new system:

```bash
git clone <your-repo> && cd spendlens
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cd frontend && npm install && cd ..
cp .env.example .env                 # set income / API key again
mkdir -p data/statements             # copy your unlocked PDFs back in
python parse.py --folder ./data/statements --clear
./run.sh                             # builds the frontend, serves on :8000
```

Your statements and the parsed `spendlens.db` don't travel with the repo — copy the PDFs over and re-parse (or copy `data/spendlens.db` manually if you want the exact same DB).

---

## Optional: AI-assisted categorization

SpendLens can use Claude to suggest categories for unknown merchants.

1. Get an API key at [console.anthropic.com](https://console.anthropic.com)
2. Add it to `.env`: `ANTHROPIC_API_KEY=sk-ant-...`
3. Re-run `python parse.py --folder ./data/statements`

**Without a key:** unknown merchants go to the Review Queue for manual categorization.
**With a key:** Claude suggests a category; you confirm/change it in the Review Queue.

Your key stays in your local `.env` and is never committed.

---

## Supported banks

| Bank | Cards / formats |
|---|---|
| HDFC Bank | Diners Black, Swiggy, **Year-End statement** |
| HSBC | LIVE+ |
| IDFC First Bank | Power+, Select |
| RBL Bank | IndianOil XTRA, plain RBL |
| ICICI Bank | Amazon Pay |
| IndusInd Bank | CRED RuPay |
| Axis Bank | Amex / generic |
| Standard Chartered | Ultimate (multi-card accounts) |
| SBI Card | Generic rows (D/C amount suffix) |
| Kotak | Generic rows |
| Amex (direct) | Generic rows (negative amounts are credits) |
| AU Small Finance | Generic rows |
| OneCard | Generic rows (whole-rupee amounts) |

> The SBI Card / Kotak / Amex / AU / OneCard parsers use the generic
> statement-row shape and are validated on synthetic fixtures only —
> check the reconciliation status on your first real statement from
> each bank before relying on its totals.

> ⚠️ A **Year-End** statement covers a full financial year and overlaps your monthly statements for the same period. Keep **either** the year-end **or** the monthly files for a given card — not both — or spend will be double-counted.

## Fetch + unlock automatically (recommended)

`fetch_statements.py` downloads statement PDFs from Gmail and unlocks them
with per-bank passwords stored in your local `.env`, so the whole flow is
one command. Passwords never leave your machine and are never committed
(`.env`, `data/statements_locked/` and the fetch manifest are git-ignored).

**One-time setup**

1. Turn on 2-Step Verification for your Google account, then create a Gmail
   **app password** at https://myaccount.google.com/apppasswords
   (this is not your Google password).
2. In `.env` (copy from `.env.example` if needed), set:
   - `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`
   - `STATEMENT_NAME` (name as on card) and `STATEMENT_DOB` (YYYY-MM-DD),
     plus per-card `CARD_LAST8_<CARD>` (last 6/4 also accepted; e.g. `CARD_LAST8_IDFC_POWER_PLUS`
     and `CARD_LAST8_IDFC_SELECT` are separate cards) where a bank uses
     card digits (e.g. HSBC). The card is detected from the statement
     email subject/filename; if it can't be, every card of that bank is
     tried. Most banks form the statement password from name + date of
     birth, so the fetcher derives candidates locally per bank —
     preferring the format hinted in the statement email itself — and you
     never maintain per-bank passwords. Easiest: run
     `python fetch_statements.py --setup` (hidden input, validates
     required fields, confirms each value masked, asks card by card,
     writes `.env` with 0600 permissions).
   - Or set explicit `PDF_PASSWORD_HDFC`, `PDF_PASSWORD_HSBC`, etc. —
     an explicit password is always tried before derived candidates.
3. `pip install -r requirements.txt` (adds `pikepdf`).

**Run**

```bash
python fetch_statements.py            # fetch new statements + unlock
python fetch_statements.py --parse    # fetch + unlock + parse into the DB
python fetch_statements.py --since 2026-01-01 --bank hdfc   # narrow it down
python fetch_statements.py --dry-run  # preview, change nothing
python fetch_statements.py --unlock-only  # unlock PDFs already downloaded
python fetch_statements.py --setup        # save name/DOB/card digits to .env
python fetch_statements.py --include-year-end  # also fetch HDFC Year-End (see warning above)
```

Only monthly **credit-card** statements are fetched: a subject must carry a
card marker (card name or "credit card" — Standard Chartered's card
eStatements carry an `IN-CC` marker in the subject ID instead,
which counts), so bank-account statements (HDFC
Combined Email Statement, ICICI Bank Statement, …), HDFC Year-End summaries
(unless `--include-year-end`), payment/alert mail, and non-statement
attachments (Most Important Terms & Conditions / MITC / key facts) are
excluded. Statement emails with no PDF attached (Federal One puts the
amount in the email body) are captured separately: total/minimum due and
due date are extracted from the body and recorded to
`data/body_statements.json` (git-ignored), and `--dry-run` lists them with
the extracted amount. `--dry-run` prints grouped counts per card plus excluded-category
counts instead of listing every file. The scan fetches only headers +
attachment metadata in batches (progress prints as it goes), so `--dry-run`
never downloads a PDF; a real run downloads one PDF part at a time with
per-file progress, saves the manifest after each file, and a 60s IMAP
timeout means a stalled connection fails with a resume hint instead of
hanging — just re-run the same command.

It searches Gmail (IMAP) for statement emails from HDFC, HSBC, IDFC First,
RBL, ICICI, IndusInd, Axis, Federal, Standard Chartered, SBI Card, Kotak,
Amex, AU Small Finance and OneCard, saves attachments to
`data/statements_locked/`, and writes unlocked copies to
`data/statements/` for `parse.py`. Re-runs are idempotent — already-fetched
emails and already-unlocked files are skipped. A wrong or missing password
is reported per file and doesn't stop the batch.


### Scheduled fetch (launchd on macOS, cron on Linux)

Fetching is idempotent, so scheduling it is safe: already-fetched
emails and already-parsed files are skipped, and a failed run simply
resumes on the next one. Schedule `fetch_statements.py --parse` so new
statements land in the dashboard without you touching anything.
Weekly is plenty for monthly statements; daily is harmless too.
Replace `/path/to/spendlens` with your clone's path in the examples
below (use absolute paths — schedulers do not start in your shell's
working directory, and the venv's Python must be named explicitly).
Credentials stay in the local `.env`; nothing here needs them inline.
Note the machine must be awake and online at the scheduled time —
launchd runs a missed job when the Mac next wakes, cron does not.

**macOS (launchd)** — save as
`~/Library/LaunchAgents/com.spendlens.fetch.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.spendlens.fetch</string>
  <key>ProgramArguments</key>
  <array>
    <string>/path/to/spendlens/venv/bin/python</string>
    <string>/path/to/spendlens/fetch_statements.py</string>
    <string>--parse</string>
  </array>
  <key>WorkingDirectory</key>
  <string>/path/to/spendlens</string>
  <!-- Mondays at 09:00 local time. Weekday: 0/7 = Sunday ... 6 = Saturday.
       Use an array of dicts for several times, or StartInterval (seconds)
       for a plain every-N-seconds schedule. -->
  <key>StartCalendarInterval</key>
  <dict>
    <key>Weekday</key>
    <integer>1</integer>
    <key>Hour</key>
    <integer>9</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>/path/to/spendlens/data/fetch.log</string>
  <key>StandardErrorPath</key>
  <string>/path/to/spendlens/data/fetch.log</string>
</dict>
</plist>
```

Then load it (and unload to stop it):

```bash
launchctl load ~/Library/LaunchAgents/com.spendlens.fetch.plist
launchctl start com.spendlens.fetch   # optional: run once now to test
launchctl unload ~/Library/LaunchAgents/com.spendlens.fetch.plist
```

**Linux (cron)** — `crontab -e`, then add (Mondays 09:00; fields are
minute hour day-of-month month day-of-week):

```cron
0 9 * * 1 cd /path/to/spendlens && ./venv/bin/python fetch_statements.py --parse >> data/fetch.log 2>&1
```

Check `data/fetch.log` after the first scheduled run to confirm it
worked; the log is under the git-ignored `data/` folder.

## Statements view, payment status & month-end report

The **Statements** page shows the latest statement per card — total
due, minimum due, due date, days left (or days overdue) — plus the
full statement history. Overview's **Due Soon** uses the same data
and drops bills it is confident are paid.

Payment status is a heuristic, because a bill payment only becomes
visible once a later statement listing it has been parsed:

- **paid** — payment rows (typed `payment`, or credit rows whose
  description reads like a payment) allocated to the statement cover
  the total due. Payments are matched oldest-bill-first per card, so
  one payment never settles two statements.
- **partially paid** — some payment matched, less than the total due;
  the remaining amount is shown.
- **unpaid** — no payment matched *and* parsed data covers past the
  due date, so a payment would have been seen by now.
- **unknown** — no total due was extracted, or no payment has been
  seen yet and the data does not cover past the due date. Unknown
  does **not** mean unpaid — the payment may simply not be in a
  parsed statement yet.

**Month-end report** — a markdown summary for one month (net/gross
spend with credits netted, category and card breakdowns, top
merchants, latest statement per card with payment status), written
to `data/reports/spendlens-YYYY-MM.md` (git-ignored; override the
folder with `REPORTS_FOLDER`):

```bash
python report.py                    # last complete month
python report.py --month 2026-05    # a specific month
python report.py --stdout           # print instead of writing a file
```

The Statements page can also generate/download it. To automate it,
add a second scheduled job for the 1st of each month, e.g. cron:

```cron
0 9 1 * * cd /path/to/spendlens && ./venv/bin/python report.py >> data/fetch.log 2>&1
```

(launchd: same plist shape as above with `report.py` as the script
and a `StartCalendarInterval` of `Day` 1, `Hour` 9, `Minute` 0.)

## PDF unlocking (manual alternative)

Statements must be **unlocked/unencrypted** before parsing.

On Mac: open in Preview → enter password → File → Export as PDF (leave password blank).

Bulk unlock in a terminal:

```bash
brew install qpdf
for f in locked/*.pdf; do
  qpdf --password=YOUR_PASSWORD --decrypt "$f" "data/statements/$(basename "$f")"
done
```

## Export & backup

Your data stays yours, in open formats. From the **Transactions** page
(or the API directly):

- **Export CSV** (`GET /api/export/csv`) — active transactions
  (excluded rows omitted), for spreadsheets.
- **Export JSON** (`GET /api/export/json`) — full-fidelity dump: every
  transaction (excluded rows included and flagged), statement records,
  and reward summaries, with export metadata and counts.
- **Statements CSV** (`GET /api/export/statements.csv`) — one row per
  statement: card, period, total/minimum due, due date, reconciliation
  status.

For a restorable backup of the whole database:

```bash
python backup_db.py              # -> data/backups/spendlens-<timestamp>.db
python backup_db.py --keep 7     # also prune to the newest 7 backups
python backup_db.py --out-dir ~/backups --db data/spendlens.db
```

`backup_db.py` uses SQLite's online backup API (consistent even while
the backend is running), verifies the copy with `integrity_check`, and
never overwrites an existing backup. The DB path defaults to `$DB_PATH`
from `.env`, else `data/spendlens.db`. To restore, stop the backend and
copy a backup over the live DB:

```bash
cp data/backups/spendlens-<timestamp>.db data/spendlens.db
```

Backups contain your full transaction history — keep them somewhere
private (`data/backups/` is git-ignored). A cron/Task Scheduler entry
running `python backup_db.py --keep 14` gives you rolling backups.

## CLI reference

```bash
python parse.py --folder ./data/statements              # parse new files (idempotent)
python parse.py --folder ./data/statements --income 100000   # set monthly income
python parse.py --folder ./data/statements --clear      # wipe transactions + statement records, re-parse everything
python parse.py --folder ./data/statements --force      # re-parse known files too (dedupe adds only new rows, e.g. credits)
python parse.py --folder ./data/statements --verbose    # DEBUG logging (which strategy won)
python parse.py --folder ./data/statements --workers 8  # parallel parsing workers

python fetch_statements.py --parse        # fetch + unlock + parse (schedule this; see above)
python report.py                          # month-end markdown report -> data/reports/
python report.py --month 2026-05 --stdout # print a specific month's report

# Debug a single file without touching the DB:
python -c "from backend.parser import test_parser; test_parser('data/statements/yourfile.pdf')"

python backup_db.py                  # timestamped, verified DB backup
python backup_db.py --keep 7         # backup + prune to newest 7
```

## API reference

Backend at `http://localhost:8000` (docs at `/docs`). Aggregate endpoints ignore excluded transactions.

| Method | Route | Description |
|---|---|---|
| GET | `/api/summary` | Totals, savings rate, card count, date range, `due_soon` payments |
| GET | `/api/statements` | Statement records with reconciliation + payment status (optional `card` filter) |
| GET | `/api/statements/latest` | Latest statement per card with payment status, soonest due first |
| GET | `/api/reports/monthly?month=YYYY-MM` | Month-end markdown report (download; default last complete month) |
| POST | `/api/reports/monthly?month=YYYY-MM` | Generate the report and write it to `data/reports/` |
| GET | `/api/transactions` | Filter by `card`, `category`, `month`, `q`, amount, `excluded`; paginated |
| GET | `/api/categories` | Per-category totals, % of total/income, MoM change |
| GET | `/api/monthly` | `{month, category, total}` rows for the stacked chart |
| GET | `/api/merchants` | Top merchants (grouped by normalized name) |
| GET | `/api/cards` | Card entities (seeded from transaction cards) with totals, category splits, fee-waiver progress, points and reward rates |
| POST | `/api/cards` | Create a card (restores an archived card of the same name) |
| GET/PUT/DELETE | `/api/cards/{id}` | Fetch / partially update (rename carries history) / archive a card |
| GET | `/api/rewards/which-card?amount=&category=` | Rank cards for a purchase by configured, then observed, reward rates |
| GET | `/api/emi` | Derived EMI plans: schedule, monthly outflow, remaining estimate, double-count flags |
| GET | `/api/insights` | Red / amber / green spending insights |
| GET | `/api/rewards/summary` | Reward-point summaries per card/month |
| GET | `/api/rewards/rates` | Effective earn rate (points per ₹100) per card |
| GET | `/api/rewards/optimize` | Best card per category, where data allows |
| POST | `/api/recategorize` | `{id, category}` or `{pattern, category}` — applies retroactively |
| GET | `/api/review-queue` | Transactions needing categorization (Miscellaneous or confidence < 0.7) |
| POST | `/api/bulk-categorize` | `[{id, category, learn}]` — confirm many at once; learns merchant rules unless `learn: false`, reports retroactive re-tags |
| GET/POST/PUT/DELETE | `/api/rules` | List (user + built-in rules) / create / edit / delete categorization rules |
| GET | `/api/rules/preview?pattern=` | How many transactions a pattern would re-tag |
| POST | `/api/transactions/{id}/exclude` | `{excluded: true/false}` — exclude/include a row |
| POST | `/api/transactions/auto-exclude-refunds` | Count refunds matched to original purchases (rows are not excluded; refunds net by type) |
| POST | `/api/parse` | Re-parse the statements folder |
| GET | `/api/budgets?month=YYYY-MM` | Budgets with progress vs net spend (default current month) |
| GET | `/api/budgets/{id}` | One budget with progress |
| POST | `/api/budgets` | `{category, monthly_limit}` — create (409 if the category already has one) |
| PUT | `/api/budgets/{id}` | Update category and/or monthly limit |
| DELETE | `/api/budgets/{id}` | Delete a budget |
| GET | `/api/export/csv` | Download active transactions as CSV |
| GET | `/api/export/json` | Download full JSON export (all transactions incl. excluded, statements, reward summaries) |
| GET | `/api/export/statements.csv` | Download statement records as CSV |


## Category budgets

Set a monthly limit per category on the **Budgets** page (or via the
API below). Progress is measured against **net spend** for the month:
debits minus refunds, cashback and reversals, with a refund matched
to its original purchase counting in that purchase's category — the
same netting as every other dashboard figure. Fees, interest and
bill payments are not spend and never count toward a budget.

- **Over budget** — spent exceeds the limit: red progress bar, an
  alert banner on the Budgets page, and a red Insights alert.
- **Close to the limit** — 80% or more used: amber bar and alerts.
- **Pace projection** — for the current month, a linear projection
  (`spent ÷ day-of-month × days-in-month`) flags categories heading
  over budget before they get there. It is a rough pace estimate,
  not a forecast: one big purchase early in the month skews it.

Budgets are stored in the local DB (`budgets` table: category +
monthly limit, one per category) and survive `--clear` re-parses,
like settings and category overrides. Any month can be viewed
(`?month=YYYY-MM`); limits themselves are not month-specific.

## Adding a new bank

1. Add a detection marker + card name to the `DETECTION` dict in `backend/parser.py`.
2. Write a `parse_<bank>(pdf, card, statement_year)` function returning a list of `{date, description, amount}` dicts (use the existing parsers as templates).
3. Map the card name → your function in `CARD_PARSER`.
4. Add relevant merchant keywords to `CATEGORY_RULES` in `backend/categorizer.py`.
5. Test with `test_parser(...)`, then open a PR.

## Roadmap

SpendLens is local-first today: statements, the SQLite database, and all
parsing stay on your machine. Possible future directions, none of which
exist yet:

- **Hosted / SaaS option** — an optional managed deployment for people who
  don't want to run anything locally. This would need authentication,
  per-user data isolation, and a clear answer on statement handling before
  it could be offered responsibly.
- **End-to-end encrypted sync** — sync the database between your own
  machines with client-side encryption, so the sync server only ever sees
  ciphertext and the local-first privacy model is preserved.
- **PWA / mobile** — installable progressive-web-app packaging of the
  dashboard for phones, likely building on the encrypted-sync work.

Until then, the supported way to use SpendLens on another machine is the
clone-and-re-parse flow above (or copying `data/spendlens.db` yourself).

## Privacy

- `data/statements/`, `data/reports/`, `data/*.db`, and `.env` are git-ignored — PDFs, your transaction DB, and your API key stay local.
- No analytics, no telemetry, no outbound network calls from the backend (the only optional network call is to the Anthropic API, and only if you set `ANTHROPIC_API_KEY`).

## License

MIT
