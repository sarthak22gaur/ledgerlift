---
name: pipeline-patterns
description: Conventions for the ledgerlift Python ETL pipeline — enrichment ordering, transfer matching, net filtering, and reconciliation rules. Use before modifying parsing, enrichment, normalization, or reconciliation code.
---

# Pipeline Patterns

Conventions specific to the `src/ledgerlift/` Python pipeline. For repo-wide orientation see `ledgerlift-ground-truth`.

## Enrichment Order (do not reorder without cause)

`enrich/engine.py` `RuleEngine` applies, in sequence:
manual overrides → merchant rules → fuzzy merchant match or heuristic merchant fallback → category rules → source category map → type fallback → the fuzzy match's category → default "Uncategorized" → transfer/payment detection.

Each run starts from the imported fields and the current rules. Results of an earlier run must not affect it.

Preserve explicit overrides. One for a single transaction goes before text patterns, and the one with `category_choice_id` (the user's latest category for it) before all others; save through `services/rules.py`, which assigns that ID. A fuzzy match's category is used only when nothing else resolved one. Rules with equal priority apply user rules first, then in `rule_id` order (`store.RULE_ORDER`). Fuzzy matching uses rapidfuzz `token_set_ratio` over `clean_for_matching()` output (`enrich/text_cleaning.py`).

## Transfer Matching & Net Filtering

- `match_transfer_pairs()` (`enrich/transfers.py`): considers flagged candidates across accounts with opposite directions, within 5 days and $0.01 by default. Scores by date distance, payment-flag agreement, and description similarity. Greedily matches eligible edges and writes a stable pair ID and a score-based confidence bucket.
- Between accounts of different owners, a pair ranks as if it were a day further apart, and an unflagged payment can pair if it names the other account's owner (`Household`). The user's answers (`transfer_answers`) go before everything. With one person, none of this changes a result.
- `possible_transfers()` (`services/transfers.py`) lists what only the user can confirm. Never pair on such a guess: it would hide a payment to an outsider.
- `save_answers()` is the only way to pair or separate two transactions by hand. It checks both again, and a no also undoes a pair. Changes of owners run within `keeping_named_pairs()`, which saves the pairs that only a name held together.
- `filter_net_transactions()`: excludes both rows of each pair ID with exactly two rows. Unpaired rows and incomplete groups pass through.

## Accounts

- Use `account_id` everywhere. An account's `institution` and `short_name` never change, because transaction IDs are made from them (`normalize.py`). Show people `Account.label`. A second account of the same kind gets a short name such as `credit-1234`.
- `create_account` needs the owner. Ask `owner_of_new` (`services/people.py`) for it, which refuses to guess when there are several people. The rows of a SoFi savings account come with the bank account's statements, and `savings_part` finds it through `savings_of`.
- `statement_type` selects the parser and the balance check. Don't derive either from `short_name`.
- `accounts.account_of_folder` is the only place that turns a folder under `raw/` into an account. With several people it returns None for a folder without one, and the file is left out. For a file the ledger knows, the DB decides the account and statement ID. Its folder under `raw/` can be out of date after a move.
- `detection.find_accounts` returns an account only if it is certain: by its number, or among the accounts of the only person or of the owner the user named. Otherwise the user is asked, and nothing is compared before that.

## Files that share transactions (`overlaps.py`, `linking.py`)

- Each file has one statement and keeps all its rows in `raw_transactions`. `raw_transactions.transaction_id` links every row to its transaction, and rows of overlapping CSVs can share one. Count a file's rows there, not through `transactions.source_file_hash`.
- `transactions.source_file_hash` and `statement_id` name the owner: the linked file with the latest end date. Before deleting or moving a file, hand over what others share. Deleting a `source_files` row cascades.
- Matching never changes a transaction ID, so exact overrides keep working. An uncertain match becomes a question, and `NeedsAnswers` leaves the ledger as it was.
- PDFs are never matched by row. One that covers more than a day of a saved statement is reported as an overlap, unless both have numbers and share none.
- Two rows of one file are never the same purchase, and neither are two that the user called different (`different_transactions`). A reference counts from every file a transaction is in, not only from its owner.
- A row's own year counts. Without one, `date_in_statement` picks the last year that doesn't put the row after the statement.
- After changing `match`, try many random histories against the true purchases, as `tests/test_overlaps.py` does with a few.
- The preview runs the real import and undoes it. Keep one code path for both, or the counts shown before importing drift.

## Reconciliation (`reconciliation.py`)

- Checking: `begin + credits − debits = ending`
- Credit cards: `begin + debits − credits = ending`
- Tolerance `0.02`. Integrated into `validation.py`, which also rejects a statement whose balances or totals show activity when no transactions were found.

## Models

`models.py` holds the canonical types: `CanonicalTransaction`, `ParsedStatement`, `StatementMetadata`. A new transaction field must be added in lockstep across the pydantic model, `schema.sql` (the `transactions` table), and the dashboard `types.ts`.

## Storage (SQLite, single source of truth)

The pipeline reads and writes SQLite directly. `store.py` owns the connection, schema init/migration, and vault import/export; DDL lives in `schema.sql` (version tracked in `schema_versions`). Paths resolve in `paths.py`. When DDL changes, bump `CURRENT_SCHEMA_VERSION` in `migrations.py` and add a step there. SQLite has no boolean type — flags are `INTEGER` 0/1, confidences `REAL`.

## Conventions

- pydantic v2 throughout; click commands defined in `cli.py` (`@cli.command()`); rule moves via the `rules` group (`import`, `export-yaml`).
- Parsers are institution-specific under `parsers/` — add a new module per institution, describe it in `STATEMENT_TYPES` (`parsers/__init__.py`) and add it to `config.py` `SUPPORTED_SOURCES`. `CONTRIBUTING.md` lists every step.
- Pipeline stages run on a live connection: `run` = scan → parse → enrich → transfers → export; `e2e` prepends intake. `e2e --force` reads every file again. A file that fails keeps its data, the rest still run, and the command ends with an error.
- Use focused pytest cases for the affected stage. Run `python -m pytest tests/ -q` for changes to shared transaction, storage, or pipeline behavior.
