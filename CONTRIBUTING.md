# Contributing to LedgerLift

Bug reports, fixes and readers for more banks are welcome. For anything larger, please open an issue first, so that we can agree on it before you spend time on it. Answers are best-effort.

## Never share real statements

This repository, its issues and its pull requests are public, and what was published once can't be taken back.

- Don't add or attach a real statement, not even with parts blacked out: the text is often still in the file. The same goes for backups, ledgers, exports, logs, and screenshots with real transactions.
- Make up everything in tests: names, account numbers, merchants, dates and amounts. Don't edit a real statement into a fixture. Write the lines you need from scratch.
- Before you commit, look at `git diff --staged` for anything real. `data/` is ignored by git for this reason.

## Set up

You need git, Python 3.12 or newer, and Node.js 20.9 or newer with npm to build the web interface.

```bash
git clone https://github.com/sarthak22gaur/ledgerlift.git
cd ledgerlift
python3 -m venv .venv
source .venv/bin/activate                   # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
python scripts/build_release.py --ui-only   # again after every update
ledgerlift
```

A checkout keeps its files in `data/`. A `.env` file in the checkout can choose other locations; see `.env.example`. The [reference](docs/reference.md) describes the commands and how everything fits together.

### Work on the web interface

Its pages load their data from the Python app, so run both. Use a separate folder with made-up data while developing:

```bash
export LEDGERLIFT_HOME=/tmp/ledgerlift-dev LEDGERLIFT_DB= LEDGERLIFT_VAULT=
mkdir -p $LEDGERLIFT_HOME
echo '{"allowed_addresses": ["localhost:4005"]}' > $LEDGERLIFT_HOME/settings.json
ledgerlift app --no-browser
```

The settings file lets the development server's pages save changes. Then, in another terminal:

```bash
cd apps/dashboard
npm ci
npm run dev   # http://localhost:4005, passes /api on to http://127.0.0.1:8437
```

Set `LEDGERLIFT_DEV_URL` for `npm run dev` if the app uses another port. **Try sample data** on the first page gives you something to look at.

Nothing in `apps/dashboard` may read the database or the environment while it is built: pages are exported as files and shipped to everyone.

## Adding a bank

A bank needs a parser, which reads the text of one kind of statement, and a description of how to recognize its files. `chase_credit_pdf.py` and `capital_one_credit_pdf.py` are good examples for PDFs, and `amex_credit_csv.py` for CSV files.

1. Look at your own statement's text on your computer, and don't share the output:

   ```bash
   python -c "import sys; from pathlib import Path; from ledgerlift.utils.pdf import extract_text_pages; print('\n'.join(extract_text_pages(Path(sys.argv[1]))))" statement.pdf
   ```

2. Create a module in `src/ledgerlift/parsers/` with a subclass of `BaseParser` (`base.py`). It has a `name`, a `version`, and `parse(path, file_hash)`, which returns a `ParsedStatement`. Fill in the period and the beginning and ending balances whenever the statement has them, because LedgerLift uses them to find missed transactions. Raise `ParseError` for a file it can't read. Never guess.
3. Add a `StatementType` to `STATEMENT_TYPES` in `parsers/__init__.py`. It names the parser and says how to recognize the bank's files: a pattern for their names, and patterns that all appear in their text. No other bank's statements may match them.
4. Add the institution to `SUPPORTED_SOURCES` in `src/ledgerlift/config.py`.
5. Add the names to show for it in `apps/dashboard/src/lib/display-names.ts` and `src/ledgerlift/accounts.py`.
6. Add a function to `tests/statement_files.py` that writes a made-up statement with the same layout, and use it in tests of the parser. Cover money in and out, several pages, and a period that crosses a new year.
7. Add that statement and its transactions to `every_format` in `scripts/check_install.py`, and the bank to the table in the README.

Then import your real statements into a separate folder (`LEDGERLIFT_HOME`), and see whether every balance check matches. In the pull request, say how many statements you tried and whether they matched, and nothing else about them.

## Default rules

`src/ledgerlift/resources/merchants.base.yaml` and `categories.base.yaml` hold the rules that every new ledger starts with. Add merchants that many people know. A rule for a local shop belongs in your own ledger, under **Settings → Rules**.

## Tests

```bash
python -m pytest tests/ -q

cd apps/dashboard
npm test
npx next typegen && npm run typecheck
npm run lint
```

GitHub runs these for every pull request, the Python tests on macOS, Linux and Windows. It also builds a release on each system, installs it the way a user does, and checks it with made-up statements. To do that yourself on macOS or Linux:

```bash
python scripts/build_release.py
python scripts/check_install.py
```

It uses a temporary home folder and leaves your own LedgerLift alone. The app it starts takes port 8437, or the next free one. On Windows, only run it on a machine without a LedgerLift of its own.

`tests/test_parity.py` compares the data layer with results recorded from an earlier TypeScript version of it, over made-up ledgers. The databases and calls are in `tests/parity/scenarios.py`, and the results are in `tests/parity/expected/`. They can't be recorded again, so describe an intended difference in the test instead of editing them.

## Pull requests

1. Create a branch from `main` in your fork.
2. Keep to one concern, and add a test for anything that could break.
3. Run the tests above.
4. Say what changed and why.

## Style

- **Python**: 3.12, pydantic v2 for models, click for commands. Always pass `encoding="utf-8"` for text files, use `pathlib`, and close files and databases before moving or deleting them. Windows needs all three.
- **TypeScript**: strict mode, Next.js App Router. Pages load data from the API through `DataPage`.
- **SQL**: built in `src/ledgerlift/services/queries.py` and run by `reads.py`.
- **Filters**: parsed from the URL and applied the same way in all queries.
- **Text in the app**: plain words, and never a command to run.

## Releases

1. Set the new version in `pyproject.toml` and `src/ledgerlift/__init__.py`, and wait until all checks on `main` pass.
2. Run `python scripts/build_release.py` in a clean checkout of that commit. It writes a wheel, `install.sh` and `install.ps1` to `dist/`. Both scripts install exactly that wheel.
3. Create a GitHub release with the tag `v` followed by the version, and attach all three files. Don't mark it as a pre-release, or the install lines in the README won't find it.
4. Run the install line from the README.
