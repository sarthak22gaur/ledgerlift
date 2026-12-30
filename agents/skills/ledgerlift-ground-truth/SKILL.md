---
name: ledgerlift-ground-truth
description: LedgerLift architecture, entry points, shared SQLite schema, and verification commands. Load before non-trivial work.
---

# LedgerLift Ground Truth

LedgerLift turns personal PDF and CSV statements into a canonical ledger. The Python pipeline parses, enriches, reconciles, and exports it. A local Python server serves the web interface and its API over the same ledger. Python is the only thing that opens the database.

## Entry points

- `src/ledgerlift/cli.py` is the Click CLI. `pipeline.py` orchestrates scan, parse, enrichment, transfers, and export. `intake.py` handles statement intake and `coverage.py` reports statement coverage.
- `src/ledgerlift/parsers/` contains institution parsers. `models.py`, `normalize.py`, `validation.py`, and `reconciliation.py` define and check parsed and canonical records. Use `pipeline-patterns` for pipeline changes.
- `src/ledgerlift/store.py` handles SQLite and vault YAML import/export. `schema.sql` is the DDL, `migrations.py` owns the schema version and upgrades, and `paths.py` resolves every location.
- `src/ledgerlift/server/` is the app: `__init__.py` launches it, `app.py` has the API routes, `worker.py` re-enriches after rule edits, `ui.py` serves the built pages, and `addresses.py` checks `Host` and `Origin`. `src/ledgerlift/services/` holds the reads and rule edits behind the API.
- `apps/dashboard/` uses Next.js 16, React 19, TypeScript, ECharts, shadcn/ui, and Tailwind 4. It is exported as static files, copied to `src/ledgerlift/ui/` (not in git) by `scripts/build_release.py`. Use `dashboard-patterns` for dashboard changes.
- `scripts/` holds the release build and the installer. `tests/` holds the pytest suite. `agents/` holds the agent sources. `data/` holds runtime data and base rule seeds.

## Storage contracts

- `resolve_paths()` picks the home folder from `LEDGERLIFT_HOME`, then `data/` in a checkout, then the per-user data folder. The DB is `LEDGERLIFT_DB`, then `LEDGERLIFT_VAULT/ledgerlift.sqlite`, then a file in the home folder.
- One process may write at a time (`writer_lock.py`). The app holds the lock while it is open, so CLI commands that write refuse to run.
- The vault holds the DB and rule YAMLs. SQLite owns live rules and account mappings. Rule reads honor user rows over base rows. Check import and export behavior in `store.py` before changing this contract.
- For schema changes, update `schema.sql`, add a migration step, and keep `CURRENT_SCHEMA_VERSION`, the services, and the dashboard's `types.ts` aligned.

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
| Release files | repo root | `python scripts/build_release.py` writes the wheel and `install.sh` to `dist/` |
| Agent sync | repo root | `bash agents/scripts/sync_agents.sh` |

Use synthetic statement fixtures and temporary SQLite databases for tests. Run live ETL commands only when the task calls for changes to the user's ledger. `ledgerlift e2e --force` rebuilds derived state. Set `LEDGERLIFT_HOME` to a temporary folder and `LEDGERLIFT_DB` and `LEDGERLIFT_VAULT` to empty for manual runs, or they open the user's ledger.
