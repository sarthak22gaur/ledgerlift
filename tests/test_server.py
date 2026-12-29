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
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date

import pytest
from starlette.testclient import TestClient

from ledgerlift.demo import build_ledger, household
from ledgerlift.server.app import create_app
from ledgerlift.services import reads
from ledgerlift.store import get_connection, get_meta, init_db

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
            conn, filters, 2, 50, "amount", "asc"
        )
        assert get(f"/api/merchants?{query}&sortBy=count") == reads.all_merchants(
            conn, filters, 1, 50, "count", "desc"
        )
        assert get("/api/monthly?month=2025-02&startDate=2020-01-01&direction=bad&institutions=chase") == (
            reads.monthly_overview(conn, "2025-02", {"institutions": ["chase"]})
        )
        overview = get(f"/api/overview?{query}")
        assert overview["metrics"] == reads.overview_metrics(conn, filters)
        assert len(overview["recentResult"]["data"]) == 10
        assert get("/api/categories") == reads.category_breakdown(conn, {})
        assert get("/api/accounts") == reads.account_summary(conn, {})
        assert get("/api/review/unresolved")["total"] == 3
        assert get("/api/review/transfers")["pairs"] == reads.transfer_pairs(conn, {})
        assert get("/api/review/categorization?page=99") == reads.categorization_review(conn, {}, 99)
        assert get("/api/filter-options") == reads.filter_options(conn)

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
    checking = next(row for row in coverage if row["account_name"] == "checking")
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
    assert "settings.json" in page.text and "<script>" not in page.text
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
        [sys.executable, "-m", "ledgerlift.server", "--port", "0"],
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
            [sys.executable, "-m", "ledgerlift.server", "--port", "0"], capture_output=True, text=True,
            env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""}, timeout=30,
        )
        assert second.returncode == 1 and "already open" in second.stderr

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
