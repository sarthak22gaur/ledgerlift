# LedgerLift

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Local-first ETL pipeline for parsing personal financial statements (PDFs/CSVs) into a canonical transaction ledger, with an app for exploring it in your browser.

Everything runs on your computer. Your statements, parsed transactions and rules stay in one folder on it, and nothing is uploaded to a third party.

## Supported Sources

| Institution | Account Type | Format | Parser | Status |
|------------|-------------|--------|--------|--------|
| Chase | Checking | PDF | `chase_checking_pdf` | Supported |
| Chase | Credit | PDF | `chase_credit_pdf` | Supported |
| Capital One | Credit | PDF | `capital_one_credit_pdf` | Supported |
| Amex | Credit | CSV | `amex_credit_csv` | Supported |
| SoFi | Checking/Savings | PDF | `sofi_pdf` | Supported |
| Wealthfront | Cash Account | PDF | `wealthfront_cash_pdf` | Supported |
| Wealthfront | Cash (Green Dot) | PDF | `wealthfront_greendot_pdf` | Supported |
| Deserve | Credit | PDF | `deserve_credit_pdf` | Supported |

Other institutions need a contributed parser before they work — see [Adding New Institutions](#adding-new-institutions).

## Quick Start

### Install

On macOS or Linux, run this in Terminal:

```bash
curl -fsSL https://github.com/sarthak22gaur/ledgerlift/releases/latest/download/install.sh | sh
```

It needs no Python, Node.js or GitHub account. It installs LedgerLift with [uv](https://docs.astral.sh/uv/) and opens the app. Next time, open a new Terminal window and run `ledgerlift`.

If you don't have uv, the script adds it in `~/.local/bin`. uv downloads Python 3.13 if you don't have that either. So that Terminal finds the `ledgerlift` command, uv may add its folder to your PATH in your shell's startup files, such as `~/.zshenv` or `~/.bashrc`.

To update, close the app and run the same line again. `uv tool upgrade` doesn't work, because LedgerLift isn't on a package index. Your ledger is in a folder of its own and is not touched. `uv tool uninstall ledgerlift` removes the program and leaves that folder.

### Add statements

Drop your PDF and CSV files on **Home** or **Statements** in the app, or click **Choose files**. LedgerLift finds out which bank and account each file belongs to, checks its balances, and shows what it would add. Nothing is saved until you click **Import**.

It only asks when it can't be sure:

- **Which account is this?** You have an account of that kind already, but the file has another number or none.
- **Are these the same purchase?** Two exports cover the same days, and a purchase in both looks slightly different.

To look around first, choose **Try sample data** on the first screen. It opens a made-up ledger in a folder of its own, and your data is not touched. To copy a ledger from another folder, choose **Bring over a ledger**.

Files that can't be read say why and change nothing. You can close the app at any time; files you haven't imported yet are still there next time.

### Run from a checkout

Needs Python 3.12+, and Node.js 20.9+ with npm to build the web interface.

```bash
git clone https://github.com/sarthak22gaur/ledgerlift.git
cd ledgerlift
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python scripts/build_release.py --ui-only   # again after every update
ledgerlift
```

A checkout keeps its files in `data/`. A `.env` file in the checkout can choose other locations; see `.env.example`.

## Commands

Everything the app does with statements can also be done with commands. Close the app first (**Settings → About**, or Ctrl+C in its Terminal window), because only one program can change the ledger at a time.

### Full pipeline

Put your files in the drop folder: `data/statements/` in a checkout, or `inbox` in the LedgerLift folder of an installed copy.

```bash
# End-to-end: intake → scan → parse → enrich → export
ledgerlift e2e

# Force full rebuild (re-parse and re-enrich everything)
ledgerlift e2e --force

# Or just run (scan + parse + enrich + export) if files are already in data/raw/
ledgerlift run

# All commands also work via python -m
python -m ledgerlift run
```

### intake — Sort statements into the right directories

```bash
# Auto-sort files from data/statements/ into data/raw/
ledgerlift intake

# Preview what would be moved without actually moving
ledgerlift intake --dry-run

# Skip unrecognized files instead of prompting
ledgerlift intake --no-interactive
```

Files that need an answer are listed and left out; add them in the app to answer. `run` and `e2e` finish all other files first, then end with an error if a statement couldn't be imported.

`intake` and `e2e` name every file they leave out and end with an error, except for files that are already in your ledger or that you removed from it. If you stop `intake` halfway, the files it already sorted stay sorted.

### scan — Discover and register source files

```bash
ledgerlift scan
ledgerlift scan --institution chase --account checking --year 2023
```

### parse — Parse statements into structured data

```bash
# Parse only new/changed statements
ledgerlift parse

# Filter by institution, account, or year
ledgerlift parse --institution chase --account credit --year 2025
ledgerlift parse --institution amex

# Force reparse everything (even already-parsed files)
ledgerlift parse --force
```

A file that can't be read again keeps the data it had.

### enrich — Apply merchant and category rules

```bash
# Enrich new transactions, or all of them if rules changed since the last run
ledgerlift enrich

# Re-enrich everything regardless
ledgerlift enrich --force
```

### export — Write canonical CSV and JSON

```bash
ledgerlift export

# Export with transfer-eliminated net files
ledgerlift export --net
```

### unresolved — Find transactions needing rules

```bash
# Show top unresolved merchants (helps you add merchant rules)
ledgerlift unresolved merchants

# Show top unresolved categories
ledgerlift unresolved categories --limit 50
```

### rules export-yaml — Back up rules to YAML

Exports the current rule state from SQLite to YAML files (useful for portability or versioning rules in a private repo):

```bash
ledgerlift rules export-yaml --out /path/to/backup/dir
# Writes: merchants.yaml, categories.yaml, merchant_overrides.yaml,
#         category_overrides.yaml, accounts.yaml, internal_counterparties.yaml
```

### backup-zip and restore — Back up the whole ledger

```bash
# Zip the database and your statement files (defaults to the Desktop; never replaces a file)
ledgerlift backup-zip --out /path/to/backups

# Check a backup, show what it holds, then swap it in after you confirm
ledgerlift restore /path/to/backups/ledgerlift-backup-2026-01-31.zip
```

The app does the same under **Settings → Backup**.

`restore` keeps the ledger it replaces. It works on LedgerLift's own folder, so it is unavailable when `LEDGERLIFT_DB` or `LEDGERLIFT_VAULT` is set, or when running from a source checkout.

### adopt — Bring over an existing ledger

```bash
# Copy a checkout's ledger (or a vault) into the installed app's folder
ledgerlift adopt --from /path/to/ledgerlift
```

The original is only read. A checkout's `.env` is honored, so a database kept in a vault is found.

### transfers — Show matched transfer pairs

```bash
ledgerlift transfers
```

### reconcile — Show balance reconciliation

```bash
ledgerlift reconcile
```

### Verbose logging

Add `-v` before any command for debug output:

```bash
ledgerlift -v parse
ledgerlift -v run
```

## The app

```bash
ledgerlift                                  # start it and open the browser
ledgerlift app --no-browser --port 9000     # choose a port, and don't open the browser
```

The app uses port 8437, or the next free one. If it is already running, `ledgerlift` opens it. It runs until you press Ctrl+C or choose **Settings → About → Close LedgerLift**.

When you change a rule or a category, the app updates every affected transaction and total by itself.

While the app is open, `ledgerlift` commands that change the ledger stop with a message. Commands that only read still work.

### Statements and accounts

For each imported file, the Statements page shows its period, its number of transactions and whether its balances match. The menu next to a file can:

- **Change account** — move it to another account, or to a new one. Later files with the same number go there too.
- **Read this file again** — for example after an update. If that fails, the earlier data stays.
- **Remove** — take it out of the ledger. The file moves to the `removed` folder and is not deleted. A copy that is still in the drop folder is left out from then on. To bring the statement back, add the file in the app, or run `ledgerlift intake` and confirm it.

A grid shows which months of each account have a statement and which are missing. A missing statement is shown in the month it would have closed in, once the bank has had a week to publish it.

The **Accounts** tab has the name, the numbers and the opening and closing dates of each account. An account can have several numbers, for example after a card was replaced, and you can have several accounts of the same kind.

### Files that overlap

Exports such as Amex CSVs often repeat days that an earlier one covers. Every purchase counts once, however many files it is in. When you remove one of those files, the purchases that are also in another one stay.

PDF statements have fixed periods, so they are not compared purchase by purchase. If one covers the same days as a statement you already have, it is skipped unless you choose **Import anyway**. Moving a statement to such an account asks first. Statements of two different card numbers never overlap, even in the same account.

Earlier versions didn't compare files. If your ledger has overlapping exports from then, the Statements page says so and lets you count each purchase once. It may ask you to read an old file again first.

Earlier versions could also save dates with the wrong year in a file that crosses a new year. The Statements page names those files and has a button to read them again, and `ledgerlift run` does it by itself. Your own categories for these purchases are kept. The original file has to be there.

### Environment variables

| Variable | Description |
|----------|-------------|
| `LEDGERLIFT_HOME` | Folder for everything LedgerLift stores. Defaults to `data/` in a checkout, or the per-user data folder. |
| `LEDGERLIFT_VAULT` | Folder that holds the database and copies of your rules as YAML. |
| `LEDGERLIFT_DB` | Path to the database file. Wins over `LEDGERLIFT_VAULT`, and turns the YAML copies off. |

### Using your own proxy

The app only listens on this computer. If you put your own proxy in front of it, such as Tailscale Serve, add the proxy's hostname under **Settings → About → Other addresses**. It is saved in `settings.json` in the LedgerLift folder (`data/state/` in a checkout), which you can also edit by hand:

```json
{"allowed_addresses": ["my-mac.example.ts.net"]}
```

A plain name means the default port; write `name:8443` for another one. **Anyone who can reach that address can read and change everything.** There is no login. The list only stops other websites from using your browser to reach LedgerLift, so limit access in the proxy itself.

### Pages

| Section | Page | URL | Description |
|------|------|-----|-------------|
| Home | | `/` | Missing statements, what needs attention, totals, cashflow, categories and top merchants |
| Transactions | | `/transactions` | Searchable, filterable transaction table |
| Spending | Month | `/monthly` | One month by category, compared with earlier months |
| | Categories | `/categories` | Spending by category |
| | Merchants | `/merchants` | Merchants ranked by total |
| | Calendar | `/calendar` | Spending or net cashflow by year, month and day |
| Statements | Statements | `/statements` | Add statements, and see which months and balances are covered |
| | Accounts | `/accounts` | Edit accounts, and see what went in and out of each |
| Review | Uncategorized | `/review/unresolved` | Transactions without a category, and merchants without a rule, grouped by description. A rule shows what it covers before it is saved |
| | Check categories | `/review/categorization` | Categorized transactions worth a second look |
| | Transfers | `/review/transfers` | Matched transfer pairs and candidates |
| Settings | Rules | `/rules` | Merchant and category rules, with export and import |
| | Data | `/settings` | Export transactions, check the drop folder, reprocess everything, and see where the data is |
| | Backup | `/settings/backup` | Download a backup, or restore one |
| | About | `/settings/about` | Version, log, other addresses, and closing the app |

### Stack

- Starlette and uvicorn serve the API and the built pages
- Next.js 16 with App Router, exported as static files
- SWR for loading data
- TypeScript
- Tailwind CSS + shadcn/ui
- ECharts for charts
- Zod for validating filters in the URL

## Architecture

```
Statements ──► pipeline ──► ledgerlift.sqlite ◄──► local server ◄──► your browser
(PDF/CSV)      (scan, parse,                       (API and pages,
                enrich, export)                     127.0.0.1 only)
```

Everything runs locally, and Python is the only thing that opens the database. There is no database server, no sync step and nothing to host.

## Purpose

LedgerLift takes raw bank statement PDFs and CSVs and converts them into clean, normalized transaction data. It's designed to be:

- **Additive**: Drop new statements in and re-run. Only new files get processed.
- **Idempotent**: Run it as many times as you want — no duplicates, no re-work.
- **Extensible**: Add new institutions by implementing a parser and registering it.

## Repository Structure

```
ledgerlift/
  src/ledgerlift/               # Python ETL pipeline
  apps/dashboard/               # Web interface (Next.js)
  scripts/                      # Release build and installer
  tests/                        # Python tests
  data/
    statements/                 # Drop folder for the `intake` command
    raw/                        # Organized source files (auto-sorted by intake)
    exports/                    # Final canonical output (CSV + JSON)
    state/                      # ledgerlift.sqlite, plus files added in the app (inbox/) or removed in it (removed/)
    rules/                      # Optional accounts.yaml / internal_counterparties.yaml, read when the ledger is created
    logs/
```

Everything the pipeline writes under `data/` is gitignored. Financial data stays local only.

An installed copy (not run from a checkout) keeps its files in the per-user data folder instead, such as `~/Library/Application Support/LedgerLift` on macOS. Set `LEDGERLIFT_HOME` to choose another folder.

## How files are recognized

By their name, then by the text in them:

| Pattern | Institution | Account |
|---------|------------|---------|
| `YYYYMMDD-statements-LAST4-.pdf` | Chase | Checking/Credit (by last-4) |
| `Statement_MMYYYY_LAST4.pdf` | Capital One | Credit |
| `GREEN_DOT_STATEMENT_YYYY-MM_...pdf` | Wealthfront | Cash (Green Dot) |
| `STATEMENT_YYYY-MM_...pdf` | Wealthfront | Cash |
| `Month_YYYY_STATEMENT.pdf` | Deserve | Credit |
| Any CSV with Amex's column headers | Amex | Credit |
| Any PDF with the bank's typical text | All banks with PDF statements | |

The parser for that kind of statement then reads the file. The account number it finds, or the one in the file's name, decides which of your accounts the file belongs to.

## Enrichment

After parsing, the `enrich` step applies rules-based merchant normalization and category assignment.

### How it works

1. **Manual overrides** (highest priority) — match by transaction ID or description pattern. One for a single transaction goes before patterns, and your latest category for it before everything else
2. **Merchant rules** — regex/contains/prefix/exact match on cleaned descriptions → sets `merchant_normalized` and optionally `category_normalized`
3. **Category rules** — match on merchant, description, transaction type, direction, institution → sets `category_normalized`
4. **Fuzzy matching** — rapidfuzz token_set_ratio against known merchants
5. **Heuristic fallback** — cleaned description used as merchant candidate with low confidence
6. **Transfer detection** — cross-account transfer matching with `match_transfer_pairs()`

### Rule storage

Rules and accounts live in the SQLite database (`data/state/ledgerlift.sqlite`), not in YAML files. The packaged `src/ledgerlift/resources/*.base.yaml` files are **seed data only** — they are read once at database initialization time and inserted into the rule tables with `source='base'`. Re-seeding is idempotent (INSERT OR IGNORE), so user edits survive re-runs.

Accounts, with their names, numbers and opening and closing dates, are in the `accounts` and `account_numbers` tables. Edit them in the app under Statements → Accounts, or import a YAML file with `ledgerlift accounts import [PATH]`.

The preferred way to add or edit merchant/category rules is the app, under Settings → Rules. **Import rules** there replaces the kinds of rules a file has, and shows what would change first. `ledgerlift rules import` with a single file adds to them, and skips the ones you already have. After editing them with SQL instead, run `ledgerlift enrich --force`.

To export the current DB rule state to YAML (for backup or private versioning):

```bash
ledgerlift rules export-yaml --out /path/to/backup/dir
```

### The vault pattern

If you want to version your rules and personal data separately from this public repo, point `LEDGERLIFT_DB` at a path inside a private repository:

```bash
export LEDGERLIFT_DB=~/my-private-finances/ledgerlift.sqlite
ledgerlift e2e --force
```

The app uses the same variable, so it opens the same file.

## Output Schema

Each canonical transaction contains:

| Field | Description |
|-------|-------------|
| `transaction_id` | Stable hash-based ID |
| `transaction_date` | Date of the transaction |
| `description_raw` | Original description from statement |
| `description_normalized` | Parser-level cleaned description |
| `merchant_normalized` | Enrichment-level merchant name |
| `amount` | Signed amount (negative = debit, positive = credit) |
| `direction` | `debit` or `credit` |
| `transaction_type` | `purchase`, `ach`, `fee`, `transfer`, `atm`, `check`, etc. |
| `category_normalized` | Spending category (Groceries, Dining, etc.) |
| `is_transfer_candidate` | Likely a transfer between accounts |
| `transfer_pair_id` | Links matched transfer pairs across accounts |
| `institution` | Source institution (chase, capitalone, amex, etc.) |
| `account_name` | Account within the institution (`checking`, `credit`, or `credit-1234` for a second card) |

## Additive / Idempotent Behavior

- **Scan** registers files by SHA-256 hash. Renamed files with same content are recognized.
- **Parse** skips files already successfully parsed. Use `--force` to override.
- **Enrich** skips files already enriched, unless rules changed since the last run. Use `--force` to re-apply them anyway.
- **Export** deduplicates transactions and produces deterministic output. Uses enriched data when available.
- The SQLite database (`data/state/ledgerlift.sqlite`) tracks all state: parse status, enrichment status, timestamps, error counts, and rule tables.

## Adding New Institutions

See [CONTRIBUTING.md](CONTRIBUTING.md) for a detailed guide.

1. Create a new parser module in `src/ledgerlift/parsers/`
2. Subclass `BaseParser` from `ledgerlift.parsers.base`
3. Implement `name`, `version`, and `parse()` methods
4. Describe the kind of statement in `STATEMENT_TYPES` in `ledgerlift/parsers/__init__.py`, including how to recognize it
5. Add the institution/account to `config.py` `SUPPORTED_SOURCES`

### Parser types

- **PDF parsers** extract text with pdfplumber, then parse transaction lines with regex. See `chase_checking_pdf.py` or `capital_one_credit_pdf.py`.
- **CSV parsers** read structured data directly. See `amex_credit_csv.py` — much simpler since the data is already tabular.

## Running Tests

```bash
# Python ETL tests
pytest -v

# Web interface tests
cd apps/dashboard && npm test
```

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for setup instructions and guidelines.

## Known Limitations

- Only text-based PDF extraction — scanned/image PDFs won't work
- No OCR support yet
- Amex CSVs don't include the card number. With one Amex account they all go there; with several, LedgerLift asks
- Without reference numbers, two identical purchases on the same day in two adjacent exports look like one. The app lists what it matched before you import

## Roadmap

- [ ] OCR fallback for image-based PDFs
- [ ] Firefly III direct import
- [ ] ML-based category suggestions
- [ ] More institution parsers (contributions welcome!)

## Status & scope

LedgerLift is a personal project, released under the MIT license so others can use, fork, or contribute parsers. It is **not** a product:

- No hosted service, no signup, no managed offering.
- No support guarantees — issues and PRs are best-effort.
- Parsers exist for the institutions I personally use (Chase, Amex, Capital One, SoFi, Wealthfront, Deserve). Other institutions need a contributed parser before they work.
- Statement formats change. A parser that worked last quarter may break when your bank tweaks their PDF template. Reconciliation will catch most of these; fixing them is on you (or whoever contributes the parser).

If you want a polished, hands-off personal finance app, use Monarch, Copilot, or Tiller. If you want a hackable, local-first pipeline that never sends your financial data to anyone, this is for you.

## License

LedgerLift is released under the [MIT License](LICENSE). You're free to use, modify, and redistribute it — including commercially — as long as you retain the copyright and license notice. Provided as-is, without warranty.
