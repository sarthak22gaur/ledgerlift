---
name: ledgerlift-ground-truth
description: LedgerLift architecture, entry points, shared SQLite schema, and verification commands. Load before non-trivial work.
---

# LedgerLift Ground Truth

LedgerLift turns personal PDF and CSV statements into a canonical ledger. The Python pipeline parses, enriches, reconciles, and exports it. A local Python server serves the web interface and its API over the same ledger. Python is the only thing that opens the database.

## Entry points

- `src/ledgerlift/cli.py` is the Click CLI. `pipeline.py` orchestrates scan, parse, enrichment, transfers, and export. `intake.py` is the CLI's way to add files and `coverage.py` reports statement coverage.
- `src/ledgerlift/parsers/` contains institution parsers. `models.py`, `normalize.py`, `validation.py`, and `reconciliation.py` define and check parsed and canonical records. Use `pipeline-patterns` for pipeline changes.
- `src/ledgerlift/detection.py` finds out what a file is, `accounts.py` owns accounts, `overlaps.py` matches the rows of overlapping exports, and `linking.py` saves, moves and removes statements that share transactions. The app adds files through `services/imports.py` and manages saved ones through `services/statements.py`.
- `src/ledgerlift/store.py` handles SQLite and vault YAML import/export. `schema.sql` is the DDL, `migrations.py` owns the schema version and upgrades, and `paths.py` resolves every location.
- `src/ledgerlift/server/` is the app: `__init__.py` launches it, `app.py` has the API routes, `ledgers.py` picks the user's or the sample ledger for each request and backs up, restores or brings over whole ledgers, `worker.py` runs imports and re-enrichment one at a time, `ui.py` serves the built pages, and `addresses.py` checks `Host` and `Origin`. `src/ledgerlift/services/` holds the reads and rule edits behind the API.
- `apps/dashboard/` uses Next.js 16, React 19, TypeScript, ECharts, shadcn/ui, and Tailwind 4. It is exported as static files, copied to `src/ledgerlift/ui/` (not in git) by `scripts/build_release.py`. Use `dashboard-patterns` for dashboard changes.
- `scripts/` holds the release build, the installers (`install.sh` and `install.ps1`, which have to behave the same) and `check_install.py`, which installs a built release without Python, Node.js or uv and works through the app. `tests/` holds the pytest suite, and `tests/statement_files.py` writes made-up statements in every supported format. `agents/` holds the agent sources. `data/` holds runtime data. `src/ledgerlift/resources/` holds the base rule seeds.
- `README.md` is for people who only use the app. `docs/reference.md` covers the commands, storage and enrichment, and `CONTRIBUTING.md` covers setup, new banks and releases.
- `.github/workflows/ci.yml` runs the Python tests, the dashboard checks and the install check on Linux for pushes and pull requests. Start it by hand for macOS or Windows. Nothing publishes a release by itself.

## Storage contracts

- `resolve_paths()` picks the home folder from `LEDGERLIFT_HOME`, then `data/` in a checkout, then the per-user data folder. The DB is `LEDGERLIFT_DB`, then `LEDGERLIFT_VAULT/ledgerlift.sqlite`, then a file in the home folder.
- One process may write at a time (`writer_lock.py`). The app holds the lock while it is open, so CLI commands that write refuse to run.
- The app's sample data (`demo.py`) is a ledger in a home folder of its own, `demo/` next to `settings.json`. It is made new each time, and a restart always opens the user's ledger.
- A restore or bring-over is prepared in `ledger.incoming` and swapped in by `backup.activate`. It is refused when an environment variable or a checkout decides where the ledger is.
- Files added in the app wait in `Paths.inbox` until they are imported. Removed statements move to `Paths.removed` and are never deleted. `removed_files` keeps their hashes, so that a copy in the drop folder doesn't return by itself.
- `accounts.id` is the only key for an account in the database, the API, URLs and the dashboard. Files and transactions have it as `account_id`. A category rule names an account with `when_account_id`. The API describes an account as `{id, name, institution, ownerId}`.
- IDs mean nothing outside a ledger, so YAML files, CLI options and exports write an account as `chase/checking`: its bank and `short_name`. `accounts.yaml` lists `people` and one entry per account with its `numbers`.
- Every account has an owner: one of `people`, or nobody for a shared one. `savings_of` links a SoFi savings account to the account whose statements include it, and both always have the same owner. Change people and owners through `services/people.py`: that matches transfers again and leaves transaction IDs and categories alone, so it must not call `mark_rules_changed`.
- Every read takes a scope: the account IDs whose numbers to show, or None for all. `services/views.py` is the only place that turns `person=2`, `person=2&shared=1` or `person=shared` into one. Somebody unknown is an error and never everyone's numbers. In `server/app.py`, `VIEW_READS` follow the view and `READS` are the same for the whole household.
- The vault holds the DB and rule YAMLs. SQLite owns live rules and accounts. Rule reads honor user rows over base rows. Check import and export behavior in `store.py` before changing this contract.
- For schema changes, update `schema.sql`, add a step to `STEPS` in `migrations.py`, and keep `CURRENT_SCHEMA_VERSION`, the services, and the dashboard's `types.ts` aligned. The app refuses ledgers and backups with a schema before 5 and changes nothing. `scripts/convert_ledger.py` converts a ledger with schema 4 once.

## Commands

| Area | From | Command |
|---|---|---|
| Pipeline setup | repo root | `python -m pip install -e ".[dev]"` using Python 3.12+ |
| Pipeline tests | repo root | `python -m pytest tests/ -q` or `python -m pytest tests/<file>.py::<test> -q` |
| Dashboard setup | `apps/dashboard/` | `npm ci` |
| Dashboard tests | `apps/dashboard/` | `npm test` or `npm test -- <file>` |
| Dashboard type-check | `apps/dashboard/` | `npx next typegen && npm run typecheck` |
| Dashboard lint, build, dev | `apps/dashboard/` | `npm run lint`, `npm run build`, `npm run dev` (port 4005) |
| App | repo root | `python scripts/build_release.py --ui-only`, then `ledgerlift` |
| Release files | repo root | `python scripts/build_release.py` writes the wheel, `install.sh` and `install.ps1` to `dist/` |
| Install check | repo root | `python scripts/check_install.py` after building the release files. It starts the app on port 8437, or the next free one |
| Agent sync | repo root | `bash agents/scripts/sync_agents.sh` |

The installed app runs on Python 3.13, and 3.12 is supported too, so don't rely on a newer local Python. Code also has to work on Windows: pass `encoding="utf-8"` for text files, and close files and databases before moving or deleting them.

Use synthetic statement fixtures and temporary SQLite databases for tests. Run live ETL commands only when the task calls for changes to the user's ledger. `ledgerlift e2e --force` rebuilds derived state. Set `LEDGERLIFT_HOME` to a temporary folder and `LEDGERLIFT_DB` and `LEDGERLIFT_VAULT` to empty for manual runs, or they open the user's ledger.
