"""The local API: responses, address checks and settings."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date

import pytest
from starlette.testclient import TestClient

from ledgerlift import pipeline, server, store
from ledgerlift.demo import CASH, CHASE_CARD, CHECKING, Entry, build_ledger, household
from ledgerlift.server import ui
from ledgerlift.server.app import create_app
from ledgerlift.services import reads
from ledgerlift.store import get_connection, get_meta, init_db
from ledgerlift.writer_lock import LedgerInUseError, writer_lock

PORT = 8437
OWN = f"http://127.0.0.1:{PORT}"
NAME = "my-mac.example.ts.net"
CHANGE = ("POST", "/api/rules/counterparties", '{"name": "Vanguard"}')


@pytest.fixture
def client(paths) -> TestClient:
    paths.db.parent.mkdir(parents=True)
    build_ledger(paths.db, household(date(2025, 1, 1), 3))
    init_db(paths=paths)
    return TestClient(create_app(paths, PORT), base_url=OWN, raise_server_exceptions=False)


def _allow(paths, *addresses: str) -> None:
    paths.settings.write_text(json.dumps({"allowed_addresses": addresses}), encoding="utf-8")


def _change(client: TestClient, **headers: str) -> int:
    method, url, body = CHANGE
    return client.request(method, url, content=body, headers=headers).status_code


# --- Responses ------------------------------------------------------------------


def test_reads_apply_the_url_parameters(client: TestClient, paths) -> None:
    def get(url: str):
        response = client.get(url)
        assert response.status_code == 200, response.text
        return response.json()

    with closing(get_connection(paths.db)) as conn:
        filters = {"institutions": ["chase"], "direction": "debit"}
        query = "institutions=chase&direction=debit"
        assert get(f"/api/transactions?{query}&page=2&sortBy=amount&sortDir=asc") == reads.transactions(
            conn, None, filters, 2, 50, "amount", "asc"
        )
        assert get(f"/api/merchants?{query}&sortBy=count") == reads.all_merchants(
            conn, None, filters, 1, 50, "count", "desc"
        )
        assert get("/api/monthly?month=2025-02&startDate=2020-01-01&direction=bad&institutions=chase") == (
            reads.monthly_overview(conn, None, "2025-02", {"institutions": ["chase"]})
        )
        overview = get(f"/api/overview?{query}")
        assert overview["metrics"] == reads.overview_metrics(conn, None, filters)
        assert len(overview["recentResult"]["data"]) == 10
        assert get("/api/categories") == reads.category_breakdown(conn, None, {})
        assert get("/api/accounts") == reads.account_summary(conn, None, {})
        assert get("/api/review/unresolved")["total"] == 3
        assert get("/api/review/transfers")["pairs"] == reads.transfer_pairs(conn, None, {})
        assert get("/api/review/categorization?page=99") == reads.categorization_review(conn, None, {}, 99)
        assert get("/api/filter-options") == reads.filter_options(conn, None)

    year = get("/api/calendar?metric=net&year=2025&day=2025-01-15")
    assert year["yearHeatmap"] and year["monthSeries"] and year["dayHeatmap"] is None
    assert {row["transaction_date"] for row in year["dayTransactions"]["data"]} == {"2025-01-15"}
    month = get("/api/calendar?year=2025&month=01")
    assert month["dayHeatmap"] and month["yearHeatmap"] is None and month["dayTransactions"] is None
    assert get("/api/calendar?year=25&month=13")["monthSeries"] is None


def test_statements_and_coverage(client: TestClient) -> None:
    statements = client.get("/api/statements").json()
    assert len(statements) == 12
    assert all(row["balance_check"]["matches"] and row["transaction_count"] for row in statements)
    coverage = client.get("/api/coverage").json()
    checking = next(row for row in coverage if row["account"]["name"] == "Chase Checking")
    assert checking["covered_months"] == ["2025-01", "2025-02", "2025-03"]
    assert checking["missing_months"][0] == "2025-04"


@pytest.mark.parametrize("page", ["0", "-3", "1.5", "x", "", "9" * 40])
def test_an_unusable_page_number_means_the_first_page(client: TestClient, page: str) -> None:
    assert client.get(f"/api/transactions?page={page}").json()["page"] == 1


def test_errors_share_one_shape(client: TestClient, paths, monkeypatch) -> None:
    def error(response, status: int) -> dict:
        assert response.status_code == status
        body = response.json()
        assert set(body) == {"error"} and set(body["error"]) == {"code", "message"}
        return body["error"]

    headers = {"Origin": OWN}
    assert error(client.get("/api/nothing"), 404)["code"] == "not_found"
    assert error(client.delete("/api/overview", headers=headers), 405)["code"] == "method_not_allowed"
    bad = client.post("/api/rules/merchants", content='{"id": "a"}', headers=headers)
    assert "priority" in error(bad, 400)["message"]
    override = client.post("/api/rules/merchant-overrides", content='{"id": "a"}', headers=headers)
    assert error(override, 400)["message"].startswith("Override requires at least one of")
    monkeypatch.setattr(reads, "filter_options", lambda conn: 1 / 0)
    failed = error(client.get("/api/filter-options"), 500)
    assert "ZeroDivision" not in failed["message"] and "division" not in failed["message"]


# --- Addresses ------------------------------------------------------------------


@pytest.mark.parametrize("host", [f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"LOCALHOST:{PORT}"])
def test_local_addresses_work(client: TestClient, host: str) -> None:
    assert client.get("/api/rules", headers={"Host": host}).status_code == 200
    assert _change(client, Host=host, Origin=f"http://{host}") == 200


@pytest.mark.parametrize(
    "host", [NAME, "localhost", "127.0.0.1", "127.0.0.1:1", f"evil.test:{PORT}", f"localhost.evil.test:{PORT}", ""]
)
def test_other_hosts_are_refused(client: TestClient, host: str) -> None:
    assert client.get("/api/rules", headers={"Host": host}).status_code == 403
    assert _change(client, Host=host, Origin=OWN) == 403
    assert _change(client, Host=host, Origin=f"https://{host}") == 403


@pytest.mark.parametrize(
    "origin", [None, "null", "", "https://evil.test", f"https://{NAME}", "http://localhost:1", "http://localhost",
               f"ftp://localhost:{PORT}", f"localhost:{PORT}", f"{OWN}, https://evil.test"],
)
def test_changes_need_our_own_origin(client: TestClient, paths, origin: str | None) -> None:
    headers = {} if origin is None else {"Origin": origin}
    for method, url in [("POST", CHANGE[1]), ("DELETE", CHANGE[1] + "?name=Ally"), ("PUT", "/api/settings")]:
        response = client.request(method, url, content=CHANGE[2], headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "origin_not_allowed"
    with closing(get_connection(paths.db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM internal_counterparties").fetchone()[0] == 0


def test_an_allowed_name_works_on_the_default_port_only(client: TestClient, paths) -> None:
    _allow(paths, NAME)
    assert client.get("/api/rules", headers={"Host": NAME}).status_code == 200
    assert _change(client, Host=NAME, Origin=f"https://{NAME}") == 200
    assert _change(client, Host=NAME, Origin=f"http://{NAME}") == 200
    for host in (f"{NAME}:8443", f"{NAME}.evil.test", f"evil-{NAME}", f"evil.{NAME}", f"{NAME}."):
        assert client.get("/api/rules", headers={"Host": host}).status_code == 403
        assert _change(client, Host=NAME, Origin=f"https://{host}") == 403
    assert _change(client, Host=NAME) == 403
    assert _change(client, Host=NAME, Origin="https://evil.test") == 403


def test_an_allowed_name_with_a_port(client: TestClient, paths) -> None:
    _allow(paths, f"{NAME}:8443")
    assert _change(client, Host=f"{NAME}:8443", Origin=f"https://{NAME}:8443") == 200
    assert client.get("/api/rules", headers={"Host": NAME}).status_code == 403


def test_forwarding_headers_are_ignored(client: TestClient, paths) -> None:
    _allow(paths, NAME)
    forwarded = {"X-Forwarded-Host": NAME, "X-Forwarded-Proto": "https", "X-Forwarded-For": "127.0.0.1"}
    assert client.get("/api/rules", headers={"Host": "evil.test", **forwarded}).status_code == 403
    assert client.get("/api/rules", headers={"Host": NAME, "X-Forwarded-Host": "evil.test"}).status_code == 200


def test_a_refused_page_explains_where_to_allow_the_address(client: TestClient, paths) -> None:
    page = client.get("/", headers={"Host": "<script>x"})
    assert page.status_code == 403 and page.headers["content-type"].startswith("text/html")
    assert "Settings, About, Other addresses" in page.text and "<script>" not in page.text
    assert str(paths.home) not in page.text


# --- Settings -------------------------------------------------------------------


def test_allowed_addresses_can_be_changed(client: TestClient, paths) -> None:
    assert client.get("/api/settings").json() == {"allowed_addresses": []}
    paths.settings.write_text('{"other": 1}', encoding="utf-8")

    def put(*addresses: str):
        body = json.dumps({"allowed_addresses": addresses})
        return client.put("/api/settings", content=body, headers={"Origin": OWN})

    saved = put(" My-Mac.Example.ts.net ", f"{NAME}:443", "other.test:8443")
    assert saved.json() == {"allowed_addresses": [NAME, "other.test:8443"]}
    assert client.get("/api/settings", headers={"Host": NAME}).json() == saved.json()
    assert json.loads(paths.settings.read_text())["other"] == 1

    for bad in ("*.ts.net", f"https://{NAME}", f"{NAME}/x", "a b", "", "name:0", "name:99999", "-a.test", "a..b"):
        assert put(bad).status_code == 400, bad
    assert client.get("/api/settings").json() == saved.json()
    assert put().json() == {"allowed_addresses": []}
    assert client.get("/api/rules", headers={"Host": NAME}).status_code == 403


@pytest.mark.parametrize("text", ["{oops", "[]", '{"allowed_addresses": "name"}'])
def test_a_damaged_settings_file_allows_nothing_and_is_kept(client: TestClient, paths, text: str) -> None:
    paths.settings.write_text(text, encoding="utf-8")
    assert client.get("/api/rules").status_code == 200
    assert client.get("/api/rules", headers={"Host": "name"}).status_code == 403
    assert client.get("/api/settings").json()["error"]["code"] == "settings_unreadable"
    body = '{"allowed_addresses": []}'
    assert client.put("/api/settings", content=body, headers={"Origin": OWN}).status_code == 500
    assert paths.settings.read_text() == text


def test_one_bad_entry_does_not_disable_the_others(client: TestClient, paths) -> None:
    _allow(paths, "*.ts.net", NAME)
    assert client.get("/api/settings").json() == {"allowed_addresses": [NAME]}


# --- The running server ---------------------------------------------------------


@contextmanager
def _running_server() -> Iterator[tuple[subprocess.Popen, int]]:
    process = subprocess.Popen(
        [sys.executable, "-m", "ledgerlift", "app", "--no-browser", "--port", "0"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""},
    )
    try:
        line = process.stdout.readline()
        yield process, int(re.search(r"http://127\.0\.0\.1:(\d+)", line)[1])
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "ledgerlift", *args], capture_output=True, text=True,
        env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""},
    )


def _request(port: int, method: str, url: str, **headers: str) -> tuple[int, bytes]:
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as connection:
        connection.request(method, url, body=CHANGE[2] if method == "POST" else None, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()


def test_the_server_keeps_other_writers_out_until_it_dies(paths) -> None:
    with _running_server() as (process, port):
        assert _request(port, "GET", "/api/overview")[0] == 200
        assert _request(port, "POST", CHANGE[1], Origin=f"http://localhost:{port}")[0] == 200
        assert _request(port, "GET", "/api/rules", Host="evil.test", **{"X-Forwarded-Host": "localhost"})[0] == 403

        refused = _cli("enrich")
        assert refused.returncode == 1 and "already open" in refused.stderr
        assert _cli("status").returncode == 0
        second = subprocess.run(
            [sys.executable, "-m", "ledgerlift", "app", "--no-browser"], capture_output=True, text=True,
            env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""}, timeout=30,
        )
        assert second.returncode == 0
        assert f"already running on http://127.0.0.1:{port}" in second.stdout

        process.send_signal(signal.SIGKILL if os.name == "posix" else signal.SIGTERM)
        process.wait()
        assert _cli("enrich").returncode == 0
    with closing(get_connection(paths.db)) as conn:
        assert get_meta(conn, "enrichment_dirty") == "0"


def test_the_server_listens_on_this_computer_only() -> None:
    try:
        with closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as probe:
            probe.connect(("192.0.2.1", 9))  # sends nothing; only picks the outward address
            outward = probe.getsockname()[0]
    except OSError:
        pytest.skip("no network address to try")
    with _running_server() as (_, port):
        with pytest.raises(OSError), closing(socket.create_connection((outward, port), timeout=2)):
            pass


# --- Rule changes apply themselves ----------------------------------------------


def _shop_rule(category: str, pattern: str = "shop") -> str:
    return json.dumps({
        "id": "shop", "priority": 900, "match": {"type": "regex", "pattern": pattern},
        "canonical_merchant": "Shop", "category": category,
    })


@pytest.fixture
def shop(paths) -> Iterator[TestClient]:
    """A running app over one purchase and one transfer between two accounts."""
    paths.db.parent.mkdir(parents=True)
    build_ledger(paths.db, [
        Entry(CHASE_CARD, date(2025, 1, 3), -5.0, "SYNTHETIC SHOP"),
        Entry(CHECKING, date(2025, 1, 4), -300.0, "ONLINE TRANSFER TO WEALTHFRONT", type="transfer"),
        Entry(CASH, date(2025, 1, 5), 300.0, "TRANSFER FROM CHASE", type="transfer"),
    ])
    init_db(paths=paths)
    with TestClient(create_app(paths, PORT), base_url=OWN, headers={"Origin": OWN}) as client:
        _wait_until_idle(client)
        yield client


def _wait_until_idle(client: TestClient) -> dict:
    deadline = time.monotonic() + 20
    while (status := client.get("/api/status").json())["refreshing"]:
        assert time.monotonic() < deadline, "the refresh did not finish"
        time.sleep(0.01)
    return status


def _category(client: TestClient) -> str:
    rows = client.get("/api/transactions").json()["data"]
    return next(row for row in rows if "SHOP" in row["description_raw"])["category_normalized"]


def test_a_rule_edit_applies_itself(shop: TestClient) -> None:
    before = shop.get("/api/status").json()["refreshes"]
    assert shop.post("/api/rules/merchants", content=_shop_rule("Gifts")).status_code == 200
    status = _wait_until_idle(shop)
    assert status["refreshes"] == before + 1 and status["error"] is None
    assert _category(shop) == "Gifts"


def test_edits_during_a_run_share_one_more_run(shop: TestClient, monkeypatch) -> None:
    from threading import Event

    started, release, runs = Event(), Event(), []
    refresh = pipeline.refresh

    def slow(*args, **kwargs) -> None:
        runs.append(1)
        started.set()
        assert release.wait(20)
        refresh(*args, **kwargs)

    monkeypatch.setattr(pipeline, "refresh", slow)
    shop.post("/api/rules/merchants", content=_shop_rule("First"))
    assert started.wait(20)
    for priority, category in enumerate(["Second", "Third", "Fourth"]):
        body = json.loads(_shop_rule(category)) | {"priority": 901 + priority}
        assert shop.post("/api/rules/merchants", content=json.dumps(body)).status_code == 200
    assert shop.get("/api/status").json()["refreshing"]
    release.set()
    _wait_until_idle(shop)
    assert len(runs) == 2 and _category(shop) == "Fourth"


def test_an_unfinished_refresh_resumes_at_startup(shop: TestClient, paths, monkeypatch) -> None:
    def fail(conn) -> None:
        raise RuntimeError("stopped before matching transfers")

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "run_transfer_matching", fail)
        shop.post("/api/rules/merchants", content=_shop_rule("Gifts"))
        assert "couldn't be updated" in _wait_until_idle(shop)["error"]
    with closing(get_connection(paths.db)) as conn:
        assert not store.rules_pending(conn) and store.refresh_pending(conn)
    with TestClient(create_app(paths, PORT), base_url=OWN) as restarted:
        assert _wait_until_idle(restarted) == {
            "refreshing": False, "refreshes": 1, "error": None, "job": None, "jobs": 0, "sample": False,
        }
    with closing(get_connection(paths.db)) as conn:
        assert not store.refresh_pending(conn)


def _user_rule(client: TestClient, kind: str, rule: dict) -> int:
    response = client.post(f"/api/rules/{kind}", content=json.dumps(rule))
    assert response.status_code == 200, response.text
    return max(row["rule_id"] for row in response.json()["rules"])


MOVE = {
    "id": "move", "priority": 900, "match": {"type": "prefix", "pattern": "move"},
    "canonical_merchant": "Own Account", "category": "Transfers", "subcategory": "Internal Transfer",
}
SWEEP = MOVE | {
    "id": "sweep", "match": {"type": "prefix", "pattern": "sweep"}, "subcategory": "Internal Sweep",
}


@pytest.mark.parametrize(
    ("change", "out", "into", "sweep", "paired", "expenses"),
    [
        ("none", ("Transfers", "Internal Transfer"), ("Transfers", "Internal Transfer"),
         ("Transfers", "Internal Sweep"), True, 0),
        ("edit rule", ("Rent", None), ("Rent", None), ("Transfers", "Internal Sweep"), False, 1800),
        ("add override", ("Rent", None), ("Transfers", "Internal Transfer"),
         ("Transfers", "Internal Sweep"), False, 1800),
        ("delete transfer rule", ("Uncategorized", None), ("Uncategorized", None),
         ("Transfers", "Internal Sweep"), False, 1800),
        ("delete sweep rule", ("Transfers", "Internal Transfer"), ("Transfers", "Internal Transfer"),
         ("Uncategorized", None), True, 40),
    ],
)
def test_one_refresh_leaves_nothing_of_the_former_rules(
    paths, change, out, into, sweep, paired, expenses
) -> None:
    paths.db.parent.mkdir(parents=True)
    build_ledger(paths.db, [
        Entry(CHECKING, date(2025, 1, 4), -1800.0, "MOVE TO HOUSE ACCOUNT"),
        Entry(CASH, date(2025, 1, 5), 1800.0, "MOVE FROM CHECKING"),
        Entry(CHECKING, date(2025, 1, 6), -40.0, "SWEEP OUT"),
    ])
    init_db(paths=paths)

    def state() -> tuple[dict, float]:
        rows = client.get("/api/transactions").json()["data"]
        volatile = {"enriched_at"}
        return (
            {row["description_raw"]: {k: v for k, v in row.items() if k not in volatile} for row in rows},
            client.get("/api/overview").json()["metrics"]["totalExpenses"],
        )

    with TestClient(create_app(paths, PORT), base_url=OWN, headers={"Origin": OWN}) as client:
        move_id = _user_rule(client, "merchants", MOVE)
        sweep_id = _user_rule(client, "merchants", SWEEP)
        _wait_until_idle(client)
        before, total = state()
        assert before["MOVE TO HOUSE ACCOUNT"]["transfer_pair_id"] and total == 0

        if change == "edit rule":
            rent = {k: v for k, v in MOVE.items() if k != "subcategory"} | {"category": "Rent"}
            _user_rule(client, "merchants", rent | {"rule_id": move_id})
        elif change == "add override":
            target = before["MOVE TO HOUSE ACCOUNT"]["transaction_id"]
            body = {"id": "rent", "transaction_id": target, "category": "Rent"}
            assert client.post("/api/rules/category-overrides", content=json.dumps(body)).status_code == 200
        elif change != "none":
            rule_id = move_id if change == "delete transfer rule" else sweep_id
            assert client.delete(f"/api/rules/merchants?rule_id={rule_id}").json()["deleted"]
        _wait_until_idle(client)

        after = state()
        names = ("MOVE TO HOUSE ACCOUNT", "MOVE FROM CHECKING", "SWEEP OUT")
        rows = [after[0][name] for name in names]
        assert [(r["category_normalized"], r["subcategory_normalized"]) for r in rows] == [out, into, sweep]
        assert [r["transfer_pair_id"] is not None for r in rows] == [paired, paired, False]
        assert after[1] == expenses

        with closing(get_connection(paths.db)) as conn:
            pipeline.enrich_all(conn, paths, force=True)
            pipeline.run_transfer_matching(conn)
        assert state() == after


@pytest.mark.parametrize("kind", ["merchants", "categories"])
def test_your_copy_of_a_built_in_rule_wins_until_it_is_deleted(paths, kind) -> None:
    description, former, rule_id = {
        "merchants": ("NETFLIX.COM", "Subscriptions", "netflix"),
        "categories": ("ZELLE TO SAM", "Transfers", "transfer_zelle"),
    }[kind]
    paths.db.parent.mkdir(parents=True)
    build_ledger(paths.db, [Entry(CHECKING, date(2025, 1, 4), -15.0, description)])
    init_db(paths=paths)

    with TestClient(create_app(paths, PORT), base_url=OWN, headers={"Origin": OWN}) as client:
        def rules_named() -> list[dict]:
            listed = client.get("/api/rules").json()["merchantRules" if kind == "merchants" else "categoryRules"]
            return [rule for rule in listed if rule["id"] == rule_id]

        def category() -> str:
            _wait_until_idle(client)
            return client.get("/api/transactions").json()["data"][0]["category_normalized"]

        (built_in,) = rules_named()
        copy = {k: v for k, v in built_in.items() if k not in ("rule_id", "source")}
        if kind == "merchants":
            copy["category"] = "Fun"
        else:
            copy["assign"] = copy["assign"] | {"category": "Fun"}
        copy_id = _user_rule(client, kind, copy)
        assert category() == "Fun"
        assert [rule["source"] for rule in rules_named()] == ["user", "base"]

        assert client.delete(f"/api/rules/{kind}?rule_id={copy_id}").json()["deleted"]
        assert category() == former and rules_named() == [built_in]


def test_an_invalid_regular_expression_is_rejected_with_the_reason(shop: TestClient) -> None:
    before = shop.get("/api/rules").json()
    override = {"id": "x", "category": "Gifts", "pattern": "(shop"}
    category_rule = {"id": "x", "priority": 1, "when": {"description_regex": "(shop"}, "category": "Gifts"}
    for url, body in [
        ("merchants", _shop_rule("Gifts", "(shop")),
        ("categories", json.dumps(category_rule)),
        ("category-overrides", json.dumps(override)),
        ("merchant-overrides", json.dumps({"id": "x", "merchant": "Shop", "pattern": "(shop"})),
    ]:
        response = shop.post(f"/api/rules/{url}", content=body)
        assert response.status_code == 400, response.text
        message = response.json()["error"]["message"]
        assert "not a valid regular expression" in message and "unterminated subpattern" in message
    assert shop.get("/api/rules").json() == before


# --- Pages and launching --------------------------------------------------------


def test_built_pages_are_served_with_their_types(paths, tmp_path, monkeypatch) -> None:
    files = {
        "index.html": "home", "rules/index.html": "rules", "404.html": "lost",
        "_next/static/a.js": "1", "_next/static/a.css": "a{}",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    monkeypatch.setattr(ui, "UI_DIR", tmp_path)
    init_db(paths=paths)
    client = TestClient(create_app(paths, PORT), base_url=OWN)

    assert client.get("/").text == "home" and client.get("/rules/?page=2").text == "rules"
    assert client.get("/").headers["cache-control"] == "no-store"
    script = client.get("/_next/static/a.js")
    assert script.headers["content-type"].startswith("text/javascript")
    assert "immutable" in script.headers["cache-control"]
    assert client.get("/_next/static/a.css").headers["content-type"].startswith("text/css")
    lost = client.get("/nowhere")
    assert lost.status_code == 404 and lost.text == "lost"
    assert client.get("/api/nowhere").json()["error"]["code"] == "not_found"
    assert client.get("/", headers={"Host": "evil.test"}).status_code == 403
    # Relative, so that it also works behind a proxy that uses https.
    redirect = client.get("/rules?page=2", follow_redirects=False)
    assert redirect.status_code == 307 and redirect.headers["location"] == "rules/?page=2"
    assert client.get("/rules?page=2").url.path == "/rules/"


def test_a_checkout_without_built_pages_says_how_to_build_them(paths, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ui, "UI_DIR", tmp_path / "missing")
    init_db(paths=paths)
    page = TestClient(create_app(paths, PORT), base_url=OWN).get("/")
    assert page.status_code == 503 and "scripts/build_release.py" in page.text

    from click.testing import CliRunner

    from ledgerlift.cli import cli

    result = CliRunner().invoke(cli, [])
    assert result.exit_code == 1 and "scripts/build_release.py" in result.output


@pytest.mark.skipif(os.name != "posix", reason="needs POSIX signals")
def test_ctrl_c_closes_the_app_cleanly(paths) -> None:
    process = subprocess.Popen(
        [sys.executable, "-m", "ledgerlift", "app", "--no-browser", "--port", "0"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""},
    )
    lines = iter(process.stdout.readline, "")
    port = next(int(m[1]) for line in lines if (m := re.search(r"http://127\.0\.0\.1:(\d+)", line)))
    assert _request(port, "GET", "/api/status")[0] == 200  # started, so it handles the signal
    process.send_signal(signal.SIGINT)
    output, _ = process.communicate(timeout=20)
    assert process.returncode == 0 and "Aborted" not in output and "Traceback" not in output
    assert server.running_port(paths) is None


def test_a_busy_default_port_is_skipped(monkeypatch) -> None:
    with server._listen(0) as taken:
        port = taken.getsockname()[1]
        monkeypatch.setattr(server, "DEFAULT_PORT", port)
        with server._listen_on_free_port() as sock:
            assert port < sock.getsockname()[1] < port + 50


def test_a_chosen_port_that_is_busy_is_an_error() -> None:
    with server._listen(0) as taken:
        port = taken.getsockname()[1]
        with pytest.raises(OSError, match=f"Port {port} is already in use"):
            server._listen(port)


def test_a_second_launch_opens_the_running_app(paths, monkeypatch) -> None:
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    with _running_server() as (_, port):
        server.launch(paths)
        assert opened == [f"http://127.0.0.1:{port}"]


def test_a_command_holding_the_ledger_is_not_mistaken_for_the_app(paths, monkeypatch) -> None:
    monkeypatch.setattr(server, "_wait_for_running_app", lambda paths: server.running_port(paths))
    with writer_lock(paths.db), pytest.raises(LedgerInUseError):
        server.launch(paths)
