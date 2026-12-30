# LedgerLift reference

How LedgerLift works, and how to use it from the command line. For everyday use, the
[README](../README.md) is enough.

## Starting the app

```bash
ledgerlift                                  # start it and open the browser
ledgerlift app --no-browser --port 9000     # choose a port, and don't open the browser
```

The app uses port 8437, or the next free one. If it is already running, `ledgerlift` opens it. While it is open, commands that change the ledger stop with a message. Commands that only read still work.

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
ledgerlift scan --account chase/checking --year 2023
```

### people and accounts — Say whose accounts these are

```bash
ledgerlift people list
ledgerlift people add Sam
ledgerlift people rename Me Pat
ledgerlift people remove Sam --to Pat     # or --shared. Statements always stay

# Give an account with all of its history to someone, or share it
ledgerlift accounts set-owner chase/credit --person Sam
ledgerlift accounts set-owner chase/checking --shared

# Add an account before putting its files into raw/amex/credit-2
ledgerlift accounts add amex/credit-2 --person Sam
```

`intake` and `e2e` take `--person NAME` or `--shared` too, for the files in the drop folder. An account number that the ledger knows goes before that. With several people, files that could belong to more than one of them wait in the drop folder until someone says whose they are, and files in a folder of `raw/` that has no account are left out.

### parse — Parse statements into structured data

```bash
# Parse only new/changed statements
ledgerlift parse

# Filter by institution, account, or year
ledgerlift parse --account chase/credit --year 2025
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

# Only one person's accounts, with or without the shared ones, or only the shared ones
ledgerlift export --person Sam
ledgerlift export --person Sam --shared
ledgerlift export --shared
```

`--person` and `--shared` write files of their own, such as `canonical_transactions-sam.csv`. The usual files always have everyone. `--net` leaves out transfers only if both sides are among the accounts exported.

### unresolved — Find transactions needing rules

```bash
# Show top unresolved merchants (helps you add merchant rules)
ledgerlift unresolved merchants

# Show top unresolved categories
ledgerlift unresolved categories --limit 50
```

`unresolved`, `coverage` and `transfers` take `--person` and `--shared` in the same way.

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

### Environment variables

| Variable | Description |
|----------|-------------|
| `LEDGERLIFT_HOME` | Folder for everything LedgerLift stores. Defaults to `data/` in a checkout, or the per-user data folder. |
| `LEDGERLIFT_VAULT` | Folder that holds the database and copies of your rules as YAML. |
| `LEDGERLIFT_DB` | Path to the database file. Wins over `LEDGERLIFT_VAULT`, and turns the YAML copies off. |

## Architecture

```
Statements ──► pipeline ──► ledgerlift.sqlite ◄──► local server ◄──► your browser
(PDF/CSV)      (scan, parse,                       (API and pages,
                enrich, export)                     127.0.0.1 only)
```

Everything runs locally, and Python is the only thing that opens the database. There is no database server, no sync step and nothing to host.

- Starlette and uvicorn serve the API and the built pages
- Next.js 16 with App Router, exported as static files
- SWR for loading data
- TypeScript
- Tailwind CSS + shadcn/ui
- ECharts for charts
- Zod for validating filters in the URL

## Where files are kept

A checkout keeps everything in `data/`, which git ignores:

```
  data/
    statements/                 # Drop folder for the `intake` command
    raw/                        # Organized source files (auto-sorted by intake)
    exports/                    # Final canonical output (CSV + JSON)
    state/                      # ledgerlift.sqlite, plus files added in the app (inbox/) or removed in it (removed/)
    rules/                      # Optional accounts.yaml / internal_counterparties.yaml, read when the ledger is created
    logs/
```

An installed copy uses the per-user data folder:

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/LedgerLift` |
| Linux | `~/.local/share/LedgerLift` |
| Windows | `%LOCALAPPDATA%\LedgerLift` |

In it, `ledger/` has the database and the statement files, `inbox/` is the drop folder, `removed/` has statements removed in the app, and `backups/` has the copies LedgerLift makes before it upgrades or replaces a ledger.

### Ledgers from an older version

LedgerLift doesn't open a ledger or a backup with an older schema than 5, and leaves it as it is. `scripts/convert_ledger.py` in the source converts one with schema 4, once. Close LedgerLift, then:

```bash
python scripts/convert_ledger.py --check --ledger LEDGER.sqlite --raw RAW_FOLDER --vault RULES_FOLDER
```

`--check` says what is in the way. `--try` converts a private copy and compares it with the original. `--apply` does that too, keeps a safety copy in the folder given with `--backups`, and converts the ledger. Leave out `--vault` if there are no YAML copies of your rules.

## Files that overlap

Exports such as Amex CSVs often repeat days that an earlier one covers. Every purchase counts once, however many files it is in. When you remove one of those files, the purchases that are also in another one stay.

PDF statements have fixed periods, so they are not compared purchase by purchase. If one covers the same days as a statement you already have, it is skipped unless you choose **Import anyway**. Moving a statement to such an account asks first. Statements of two different card numbers never overlap, even in the same account.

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

The parser for that kind of statement then reads the file. The account number it finds, or the one in the file's name, decides which of your accounts the file belongs to. If that isn't certain, LedgerLift asks. With several people, it doesn't compare such a file with anything before it knows whose it is.

## Enrichment

After parsing, the `enrich` step applies rules-based merchant normalization and category assignment.

### How it works

1. **Manual overrides** (highest priority) — match by transaction ID or description pattern. One for a single transaction goes before patterns, and your latest category for it before everything else
2. **Merchant rules** — regex/contains/prefix/exact match on cleaned descriptions → sets `merchant_normalized` and optionally `category_normalized`
3. **Category rules** — match on merchant, description, transaction type, direction, institution, account → sets `category_normalized`
4. **Fuzzy matching** — rapidfuzz token_set_ratio against known merchants
5. **Heuristic fallback** — cleaned description used as merchant candidate with low confidence
6. **Transfer detection** — cross-account transfer matching with `match_transfer_pairs()`

### Transfers between people

Two transactions are matched if they are in different accounts, have opposite amounts and are at most five days apart. Both must look like a transfer or card payment, or name the person who owns the other account, as listed in `statement_names`. A name followed by `'s` doesn't count, because `SAM'S CLUB` is a shop. Between accounts of different owners, a pair counts as if it were a day further apart, so transfers between one's own accounts go first.

Payments that could belong together but don't meet this are listed under Review → Transfers. A yes or no there is kept in the ledger and goes before everything else. Until then, both count as income and spending.

**This was a transfer** in the menu of a transaction saves such a yes for two transactions up to 60 days apart, also between one person's own accounts. **Not a transfer** saves a no for a matched pair. Each of the two can then match another one. When an account gets another owner or a person is removed, in the app or with a command, pairs that only a name held together are saved as a yes.

A transfer between two people is neither income nor spending. For everyone, the two sides cancel out. For one person, it is listed on its own as received or sent within the household.

### Rule storage

Rules and accounts live in the SQLite database (`data/state/ledgerlift.sqlite`), not in YAML files. The packaged `src/ledgerlift/resources/*.base.yaml` files are **seed data only** — they are read once at database initialization time and inserted into the rule tables with `source='base'`. Re-seeding is idempotent (INSERT OR IGNORE), so user edits survive re-runs.

Accounts, with their names, numbers and opening and closing dates, are in the `accounts` and `account_numbers` tables. Edit them in the app under Statements → Accounts, or import a YAML file with `ledgerlift accounts import [PATH]`:

```yaml
people:
  - name: Me
    statement_names: ["MY NAME"]   # how banks write it, optional
accounts:
  - account: chase/credit          # the bank and the account's short name, which never changes
    owner: Me                      # one of the people, or "shared"
    statement_type: chase_credit
    display_name: Everyday card
    opened_date: "2019-01-05"
    numbers:
      - last4: "1111"
        closed_date: "2025-02-28"
      - last4: "2222"
  - account: sofi/bank
    statement_type: sofi_bank
  - account: sofi/savings
    savings_of: sofi/bank          # its rows are in the statements of this account
```

Only `account` is required, and `owner` if there are several people. Category rules in YAML name an account the same way: `when: {account: chase/checking}`.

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
| `account` | Bank and short name of the account, such as `chase/checking`, or `chase/credit-1234` for a second card |
| `account_label` | Name of the account as the app shows it |
| `person` | Who owns the account |
| `household_transfer` | `sent` or `received` for a transfer to or from an account of the household that isn't in the export. Otherwise empty |

## Additive / Idempotent Behavior

- **Scan** registers files by SHA-256 hash. Renamed files with same content are recognized.
- **Parse** skips files already successfully parsed. Use `--force` to override.
- **Enrich** skips files already enriched, unless rules changed since the last run. Use `--force` to re-apply them anyway.
- **Export** deduplicates transactions and produces deterministic output. Uses enriched data when available.
- The SQLite database (`data/state/ledgerlift.sqlite`) tracks all state: parse status, enrichment status, timestamps, error counts, and rule tables.
