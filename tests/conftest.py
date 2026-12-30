"""Shared test fixtures."""

from __future__ import annotations

import json
import os
import textwrap
import time
from contextlib import closing
from pathlib import Path

import pytest
from starlette.testclient import TestClient

# Importing the CLI loads the checkout's .env, which can name a real ledger. Variables that
# are already set win, so blank them and import it once here, before any test runs.
for _name in ("LEDGERLIFT_HOME", "LEDGERLIFT_VAULT", "LEDGERLIFT_DB"):
    os.environ[_name] = ""

import ledgerlift.cli  # noqa: E402, F401
from ledgerlift.accounts import find_by_slug  # noqa: E402
from ledgerlift.paths import resolve_paths  # noqa: E402
from ledgerlift.server.app import create_app  # noqa: E402
from ledgerlift.store import get_connection, init_db  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_ledger_environment(monkeypatch, tmp_path_factory):
    """Give every test its own home folder, with no configured database or vault."""
    monkeypatch.setenv("LEDGERLIFT_HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.delenv("LEDGERLIFT_VAULT")
    monkeypatch.delenv("LEDGERLIFT_DB")


@pytest.fixture
def paths():
    """The isolated home folder's locations."""
    return resolve_paths()


@pytest.fixture
def tmp_db(tmp_path: Path):
    """Initialise a temporary SQLite database and return (db_path, connection)."""
    db_file = tmp_path / "test.sqlite"
    init_db(db_file)
    conn = get_connection(db_file)
    return db_file, conn


@pytest.fixture
def sample_chase_text() -> str:
    """Sample Chase checking statement text matching real Chase PDF structure."""
    return textwrap.dedent("""\
        000000001231234
        CUSTOMER SERVICE INFORMATION
        12000000010106167130
        January 1, 2023 through January 31, 2023
        JPMorgan Chase Bank, N.A.
        Account Number:
        *start*summary
        Chase Total Checking
        CHECKING SUMMARY
        AMOUNT
        Beginning Balance $5,000.00
        Deposits and Additions 3,500.00
        Electronic Withdrawals -2,100.00
        ATM & Debit Card Withdrawals -630.01
        Fees & Other Withdrawals -7.50
        Ending Balance $5,762.49
        *end*summary
        *start*transaction detail
        TRANSACTION DETAIL
        DATE DESCRIPTION AMOUNT BALANCE
        Beginning Balance $5,000.00

        Deposits and Additions

        01/05 DIRECT DEP ACME CORP PAYROLL 2,500.00 7,500.00
        01/15 Online Transfer from SAV...1111 500.00 8,000.00
        01/20 Zelle payment from JOHN DOE 500.00 8,500.00

        Electronic Withdrawals

        01/03 CHASE CREDIT CRD AUTOPAY -500.00 4,500.00
        01/10 ACH Debit COMCAST CABLE -150.00 4,350.00
        Internet Service
        01/15 ACH Debit STATE FARM INSURANCE -200.00 4,150.00
        01/22 Online Transfer to SAV...2222 -250.00 3,900.00
        01/28 VENMO PAYMENT -100.00 3,800.00
        01/31 ACH Debit SPOTIFY USA -14.99 3,785.01

        ATM & Debit Card Withdrawals

        01/08 ATM WITHDRAWAL 123 MAIN ST -200.00 5,300.00
        01/17 DEBIT CARD PURCHASE WHOLE FOODS -85.01 5,214.99
        01/25 DEBIT CARD PURCHASE AMAZON.COM -300.00 4,914.99
        01/30 DEBIT CARD PURCHASE SHELL OIL -45.00 4,869.99

        Fees & Other Withdrawals

        01/31 SERVICE CHARGE -5.00 5,762.49
        01/31 ATM FEE -2.50 5,759.99
        Ending Balance $5,762.49
        *end*transaction detail
        *start*dre portrait disclosure message area
        IN CASE OF ERRORS OR QUESTIONS...
        *end*dre portrait disclosure message area
        Page of
        1 2
    """)


@pytest.fixture
def sample_chase_pdf(tmp_path: Path, sample_chase_text: str) -> Path:
    """Create a minimal PDF fixture from sample text using pdfplumber-compatible format."""
    text_path = tmp_path / "sample_statement.txt"
    text_path.write_text(sample_chase_text)
    return text_path


PORT = 8437
OWN = f"http://127.0.0.1:{PORT}"


class App:
    """The running app, used as the page uses it."""

    def __init__(self, paths, client: TestClient) -> None:
        self.paths, self.client = paths, client

    def wait(self) -> dict:
        deadline = time.monotonic() + 30
        while True:
            status = self.client.get("/api/status").json()
            if not status["refreshing"] and status["job"] is None:
                return status
            assert time.monotonic() < deadline, status
            time.sleep(0.01)

    def upload(self, path: Path, name: str | None = None):
        return self.client.post("/api/imports/files", params={"name": name or path.name}, content=path.read_bytes())

    def add(self, *files: Path) -> dict[str, dict]:
        for path in files:
            response = self.upload(path)
            assert response.status_code == 201, response.text
        self.wait()
        return self.items()

    def items(self) -> dict[str, dict]:
        return {item["name"]: item for item in self.client.get("/api/imports").json()["items"]}

    def change(self, item: dict, **body) -> dict[str, dict]:
        response = self.client.patch(f"/api/imports/{item['id']}", content=json.dumps(body))
        assert response.status_code == 200, response.text
        return self.items()

    def start(self) -> dict[str, dict]:
        assert self.client.post("/api/imports/start").status_code == 200
        self.wait()
        return self.items()

    def statements(self) -> list[dict]:
        return self.client.get("/api/statements").json()

    def ledger(self) -> list[tuple]:
        with closing(get_connection(self.paths.db)) as conn:
            return [tuple(r) for r in conn.execute(
                "SELECT short_name, transaction_date, description_normalized, amount, transaction_id "
                "FROM transactions JOIN accounts ON accounts.id = account_id ORDER BY 1, 2, 3, 5"
            )]

    def account(self, slug: str) -> int:
        """The ID of an account such as chase/checking."""
        with closing(get_connection(self.paths.db)) as conn:
            return find_by_slug(conn, slug).id


@pytest.fixture
def start_app(paths):
    """Start the app over the same folders, as often as a test needs."""

    def start() -> TestClient:
        paths.db.parent.mkdir(parents=True, exist_ok=True)
        init_db(paths=paths)
        return TestClient(create_app(paths, PORT), base_url=OWN, headers={"Origin": OWN})

    return start


@pytest.fixture
def app(paths, start_app):
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        yield app
