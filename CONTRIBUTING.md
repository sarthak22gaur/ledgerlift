# Contributing to LedgerLift

Thanks for your interest in contributing to LedgerLift. This guide covers the essentials for getting started.

## Development Environment Setup

### Python Pipeline

Requires Python 3.12+.

```bash
git clone https://github.com/<your-fork>/ledgerlift.git
cd ledgerlift
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Web interface

Requires Node.js 20.9+. Pages load their data from the Python app, so run both. Use a separate folder with made-up data while developing:

```bash
export LEDGERLIFT_HOME=/tmp/ledgerlift-dev LEDGERLIFT_DB= LEDGERLIFT_VAULT=
mkdir -p $LEDGERLIFT_HOME
echo '{"allowed_addresses": ["localhost:4005"]}' > $LEDGERLIFT_HOME/settings.json
ledgerlift app --no-browser
```

The settings file lets the development server's pages save changes. Then, in another terminal:

```bash
cd apps/dashboard
npm install
npm run dev   # http://localhost:4005, passes /api on to http://127.0.0.1:8437
```

Set `LEDGERLIFT_DEV_URL` for `npm run dev` if the app uses another port.

Nothing in `apps/dashboard` may read the database or the environment while it is built: pages are exported as files and shipped to everyone.

### Releases

`python scripts/build_release.py` builds the web interface, a wheel that contains it, and an `install.sh` for exactly that wheel, in `dist/`. Attach both files to a GitHub release whose tag is `v` followed by the version in `pyproject.toml`.

## Adding a New Institution Parser

1. Create a new file in `src/ledgerlift/parsers/` (e.g., `mybank.py`).
2. Subclass `BaseParser` from `src/ledgerlift/parsers/base.py`.
3. Implement the required interface:
   - `name` -- institution identifier string
   - `version` -- parser version string
   - `parse()` -- accepts a file path and returns a `ParsedStatement`
4. Add a `StatementType` to `STATEMENT_TYPES` in `src/ledgerlift/parsers/__init__.py`. It names the parser and says how to recognize the bank's files: a pattern for their names, and patterns that all appear in their text. No other bank's statements may match them.
5. Add the institution to `SUPPORTED_SOURCES` in `src/ledgerlift/config.py`.
6. Add the names to show for it in `apps/dashboard/src/lib/display-names.ts`.
7. Add tests in `tests/` with made-up statements. `tests/statement_files.py` can write a PDF from text.

## Adding Merchant and Category Rules

Enrichment rules (merchant normalization and category assignment) live in the SQLite database, not in YAML files. The preferred way to add or edit them is the app's Rules page, which applies them by itself.

Default seed rules ship in `src/ledgerlift/resources/merchants.base.yaml` and `src/ledgerlift/resources/categories.base.yaml`. These are read once at database initialization and inserted with `source='base'`; edit them to contribute new defaults.

## Running Tests

### Python

```bash
pytest tests/ -q
```

### Web interface

```bash
cd apps/dashboard
npm test
npx next typegen && npm run typecheck
npm run lint
```

### Recorded results

`tests/test_parity.py` compares the data layer with results recorded from an earlier TypeScript version of it, over made-up ledgers. The databases and calls are in `tests/parity/scenarios.py`, and the results are in `tests/parity/expected/`. They can't be recorded again, so describe an intended difference in the test instead of editing them.

## Submitting a Pull Request

1. Fork the repository and create a feature branch from `main`.
2. Make your changes.
3. Run the full test suite (both Python and dashboard) and confirm everything passes.
4. Commit with a clear, descriptive message.
5. Open a pull request against `main` with a summary of what changed and why.

## Code Style

- **Python**: 3.12+, pydantic v2 for models, click for CLI commands.
- **TypeScript**: strict mode, Next.js app router. Pages load data from the API through `DataPage`.
- **SQL**: query-builder functions in `src/ledgerlift/services/queries.py`, executed via `reads.py`.
- **Filters**: parsed from URL search params and applied consistently across all queries.

Keep changes focused. One concern per PR.
