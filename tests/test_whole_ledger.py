"""What the app does with whole ledgers: sample data, backups, restoring, bringing one over, and files to download."""

from __future__ import annotations

import csv
import http.client
import io
import json
import os
import re
import subprocess
import sys
import textwrap
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from ledgerlift import __version__, backup, demo, store
from ledgerlift.accounts import list_people
from ledgerlift.demo import build_ledger, household
from ledgerlift.paths import resolve_paths
from ledgerlift.server.app import create_app
from ledgerlift.services.transfers import possible_transfers
from ledgerlift.services.unresolved import unresolved_groups
from ledgerlift.store import get_connection, init_db
from tests.conftest import OWN, PORT, App
from tests.statement_files import amex, chase_card, month
from tests.test_backup import contents, tree


def error(response, status: int = 409) -> str:
    assert response.status_code == status, response.text
    return response.json()["error"]["message"]


def state(folder: Path) -> dict[str, tuple[bytes, int]]:
    """Everything in a folder, with the time each file was changed."""
    return {
        p.relative_to(folder).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in folder.rglob("*") if p.is_file()
    }


@pytest.fixture
def filled(app: App, tmp_path: Path) -> App:
    """A ledger with two statements, a rule and a change to one transaction."""
    jan = month(2025, 1)
    app.add(
        chase_card(tmp_path / "in", "1234", jan, [(date(2025, 1, 5), "CORNER SHOP", 12.5)]),
        amex(tmp_path / "in", "activity.csv", [(date(2025, 1, 6), "BOOKS", 20, "R1"), (date(2025, 1, 9), "TEA", 4, "R2")]),
    )
    app.start()
    rule = {"id": "shop", "priority": 900, "match": {"type": "contains", "pattern": "shop"}, "canonical_merchant": "Shop"}
    assert app.client.post("/api/rules/merchants", content=json.dumps(rule)).status_code == 200
    override = {"id": "tea", "transaction_id": app.ledger()[0][4], "category": "Gifts"}
    assert app.client.post("/api/rules/category-overrides", content=json.dumps(override)).status_code == 200
    app.wait()
    return app


def download_backup(client: TestClient) -> bytes:
    made = client.post("/api/backup")
    assert made.status_code == 200, made.text
    response = client.get("/api/backup", params={"id": made.json()["id"]})
    assert response.headers["content-disposition"].endswith(f'"ledgerlift-backup-{date.today()}.zip"')
    assert len(response.content) == made.json()["size"]
    return response.content


def prepare(client: TestClient, archive: bytes) -> dict:
    response = client.post("/api/restore", content=archive)
    assert response.status_code == 200, response.text
    return response.json()


def replace(client: TestClient, prepared: dict):
    return client.post("/api/replace", content=json.dumps({"id": prepared["id"]}))


# --- Sample data ----------------------------------------------------------------


def test_the_sample_never_touches_the_real_ledger(filled: App, paths) -> None:
    client = filled.client
    with closing(get_connection(paths.db)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before, real = state(paths.db.parent), client.get("/api/transactions").json()
    inbox = tree(paths.inbox)

    assert client.post("/api/demo").status_code == 200
    assert client.get("/api/status").json()["sample"] is True
    assert client.get("/api/transactions").json()["total"] > 300
    rule = {"id": "x", "priority": 5000, "match": {"type": "contains", "pattern": "costco"}, "canonical_merchant": "X", "category": "Toys"}
    assert client.post("/api/rules/merchants", content=json.dumps(rule)).status_code == 200
    filled.wait()
    assert "Toys" in {row["category"] for row in client.get("/api/categories").json()}
    for method, url in [
        ("POST", "/api/imports/files?name=a.csv"), ("POST", "/api/imports/start"), ("POST", "/api/scan"),
        ("POST", "/api/reprocess"), ("DELETE", "/api/statements/x"), ("POST", "/api/backup"), ("POST", "/api/restore"),
        ("POST", "/api/adopt"), ("POST", "/api/replace"), ("POST", "/api/rules/import?name=a.yaml"),
    ]:
        assert "sample data" in error(client.request(method, url, content="{}"))

    assert client.delete("/api/demo").status_code == 200
    assert client.get("/api/transactions").json() == real
    assert client.get("/api/status").json()["sample"] is False
    assert state(paths.db.parent) == before and tree(paths.inbox) == inbox


def test_restarting_from_the_sample_opens_the_real_ledger(filled: App, paths, start_app) -> None:
    real = filled.client.get("/api/transactions").json()
    filled.client.post("/api/demo")
    rows = filled.client.get("/api/transactions").json()["total"]
    with start_app() as restarted:  # nothing was closed, as after a crash
        assert restarted.get("/api/status").json()["sample"] is False
        assert restarted.get("/api/transactions").json() == real
        restarted.post("/api/demo")
        assert restarted.get("/api/transactions").json()["total"] == rows


def test_an_upload_that_was_cut_off_is_removed_at_the_next_start(filled: App, paths, start_app) -> None:
    paths.backups.mkdir(parents=True, exist_ok=True)
    left = paths.backups / ".incoming-abc.zip"
    kept = paths.backups / "mine.zip"
    left.write_bytes(b"x")
    kept.write_bytes(b"x")
    with start_app():
        assert not left.exists() and kept.exists()


def test_a_page_of_another_ledger_cannot_change_this_one(filled: App) -> None:
    client = filled.client
    own = client.get("/api/rules").headers["x-ledger"]
    client.post("/api/demo")
    sample = client.get("/api/rules").headers["x-ledger"]
    assert sample != own
    add = {"content": '{"name": "Vanguard"}'}
    assert client.post("/api/rules/counterparties", headers={"X-Ledger": sample}, **add).status_code == 200
    client.delete("/api/demo")
    refused = client.post("/api/rules/counterparties", headers={"X-Ledger": sample}, **add)
    assert "Nothing was changed" in error(refused) and refused.json()["error"]["code"] == "other_ledger"
    assert client.get("/api/rules").json()["counterparties"] == []
    assert client.post("/api/rules/counterparties", headers={"X-Ledger": own}, **add).status_code == 200


def test_the_sample_stays_the_same_when_rules_run_again(paths) -> None:
    sample = demo.create_sample(paths, date(2026, 3, 9))
    assert sample.home.parent == paths.home and sample.db != paths.db and not paths.db.exists()
    with closing(get_connection(sample.db)) as conn:
        query = "SELECT transaction_id, category_normalized, transfer_pair_id FROM transactions ORDER BY 1"
        before = [tuple(row) for row in conn.execute(query)]
        store.mark_rules_changed(conn)
        demo.pipeline.refresh(conn, sample)
        assert [tuple(row) for row in conn.execute(query)] == before
        days = conn.execute("SELECT MIN(transaction_date), MAX(transaction_date) FROM transactions").fetchone()
        assert days[0] == "2025-03-01" and days[1].startswith("2026-02")

        assert list(list_people(conn).values()) == ["Alex", "Sam"]
        [question] = possible_transfers(conn, None)
        assert question["amount"] == 64.5
        between = conn.execute(
            """SELECT COUNT(*) FROM transactions a JOIN transactions b USING (transfer_pair_id)
            JOIN accounts x ON x.id = a.account_id JOIN accounts y ON y.id = b.account_id
            WHERE x.owner_id = 1 AND y.owner_id = 2"""
        ).fetchone()[0]
        assert between == 2  # a payment by Zelle, and Sam's card that Alex paid once


# --- Backup and restore ---------------------------------------------------------


def test_a_backup_from_a_vault_restores_in_a_clean_copy(monkeypatch, tmp_path: Path) -> None:
    """The ledger is in a vault and the statement files are in a checkout's own folder."""
    checkout = tmp_path / "checkout"
    env = {"LEDGERLIFT_VAULT": str(tmp_path / "vault")}
    old = resolve_paths(env, checkout=checkout)
    old.db.parent.mkdir()
    init_db(paths=old)
    with TestClient(create_app(old, PORT), base_url=OWN, headers={"Origin": OWN}) as client:
        app = App(old, client)
        app.add(chase_card(tmp_path / "in", "1234", month(2025, 1), [(date(2025, 1, 5), "CORNER SHOP", 12.5)]))
        app.start()
        info = client.get("/api/info").json()
        assert info["set_by"] == "LEDGERLIFT_VAULT" and info["locations"]["ledger"] == str(old.db)
        for url in ("/api/restore", "/api/adopt"):
            assert error(client.post(url, content=b"{}")) == info["replace_blocked"]
        assert "LEDGERLIFT_VAULT" in info["replace_blocked"] and "Unset" not in info["replace_blocked"]
        archive = download_backup(client)
        assert client.post("/api/demo").status_code == 200 and client.delete("/api/demo").status_code == 200
    before, raw = contents(old.db), tree(old.raw)
    assert before["transactions"] and raw

    new = resolve_paths({"LEDGERLIFT_HOME": str(tmp_path / "clean")})
    new.db.parent.mkdir(parents=True)
    init_db(paths=new)
    with TestClient(create_app(new, PORT), base_url=OWN, headers={"Origin": OWN}) as client:
        prepared = prepare(client, archive)
        assert prepared["current"]["transactions"] == 0 and prepared["new"]["transactions"] == 1
        assert replace(client, prepared).status_code == 200
        assert client.get("/api/transactions").json()["total"] == 1
        App(new, client).wait()
    assert contents(new.db) == before and tree(new.raw) == raw


def test_restoring_in_the_app(filled: App, paths) -> None:
    client = filled.client
    archive = download_backup(client)
    before, name = contents(paths.db), client.get("/api/rules").headers["x-ledger"]
    file = client.get("/api/statements").json()[0]["file_hash"]
    assert client.delete(f"/api/statements/{file}").status_code == 200

    prepared = prepare(client, archive)
    assert (prepared["current"]["statements"], prepared["new"]["statements"]) == (1, 2)
    assert len(client.get("/api/statements").json()) == 1  # nothing happens before the confirmation
    assert "start again" in error(client.post("/api/replace", content='{"id": "other"}'))
    previous = Path(replace(client, prepared).json()["previous"])
    filled.wait()
    assert contents(paths.db) == before
    assert len(contents(previous / "ledgerlift.sqlite")["statements"]) == 1
    assert client.get("/api/rules").headers["x-ledger"] != name
    assert "start again" in error(replace(client, prepared))  # only once
    # The new ledger is fully working.
    assert client.post("/api/rules/counterparties", content='{"name": "Vanguard"}').status_code == 200
    assert client.post(f"/api/statements/{file}/reprocess").json() == {"problem": None}
    assert not list(paths.backups.glob(".incoming-*")) and not (paths.home / "ledger.incoming").exists()


def test_cancelling_and_bad_files_change_nothing(filled: App, paths) -> None:
    client = filled.client
    archive, before = download_backup(client), contents(paths.db)
    prepared = prepare(client, archive)
    assert client.delete("/api/replace").status_code == 200
    assert "start again" in error(replace(client, prepared))
    assert "isn't a LedgerLift backup" in error(client.post("/api/restore", content=b"not a zip"))
    fake = io.BytesIO()
    with zipfile.ZipFile(fake, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": 1, "counts": {}}))
        zf.writestr("ledgerlift.sqlite", b"not a database" * 100)
    message = error(client.post("/api/restore", content=fake.getvalue()))
    assert "isn't a LedgerLift ledger" in message and "file is not" not in message
    assert "empty" in error(client.post("/api/restore", content=b""))
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as zf:
        zf.writestr("photo.jpg", "x")
    assert "not a LedgerLift backup" in error(client.post("/api/restore", content=content.getvalue()))
    assert contents(paths.db) == before and not (paths.home / "ledger.incoming").exists()


def test_a_failed_swap_leaves_a_working_app(filled: App, paths, monkeypatch) -> None:
    prepared, before = prepare(filled.client, download_backup(filled.client)), contents(paths.db)
    real = Path.rename

    def rename(self: Path, target: Path) -> Path:
        if self.name == "ledger.incoming":
            raise PermissionError("folder in use")
        return real(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", rename)
        assert "left as it was" in error(replace(filled.client, prepared))
    assert contents(paths.db) == before
    assert filled.client.post("/api/rules/counterparties", content='{"name": "Vanguard"}').status_code == 200


_KILLED_SERVER = """
import os, sys
from pathlib import Path
from ledgerlift.cli import cli

when, done, real, unlink = int(sys.argv[1]), [], Path.rename, Path.unlink

def rename(self, target):
    if "ledger" in (self.name, Path(target).name):
        if len(done) == when:
            os._exit(9)
        done.append(1)
    return real(self, target)

def remove(self, missing_ok=False):
    if self.name == "ledger.swap.json" and when == 2:
        os._exit(9)
    return unlink(self, missing_ok)

Path.rename, Path.unlink = rename, remove
cli(["app", "--no-browser", "--port", "0"])
"""


@pytest.mark.parametrize("renames", [0, 1, 2])
def test_killing_the_app_during_a_restore_leaves_a_whole_ledger(paths, tmp_path: Path, renames: int) -> None:
    paths.db.parent.mkdir(parents=True)
    build_ledger(paths.db, household(date(2025, 1, 1), 2))
    init_db(paths=paths)
    (paths.raw / "chase").mkdir(parents=True)
    (paths.raw / "chase" / "a.pdf").write_bytes(b"old")
    archive = tmp_path / "backup.zip"
    backup.create_backup(paths, archive)
    restored = contents(paths.db), tree(paths.raw)
    with closing(get_connection(paths.db)) as conn, conn:
        conn.execute("DELETE FROM source_files WHERE account_id IN (SELECT id FROM accounts WHERE institution = 'amex')")
    (paths.raw / "chase" / "a.pdf").write_bytes(b"new")
    live = contents(paths.db), tree(paths.raw)

    env = {**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""}
    process = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(_KILLED_SERVER), str(renames)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env,
    )
    try:
        port = int(re.search(r":(\d+)", process.stdout.readline().split("//")[1])[1])

        def post(url: str, body: bytes) -> dict:
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=20)) as connection:
                connection.request("POST", url, body=body, headers={"Origin": f"http://127.0.0.1:{port}"})
                return json.loads(connection.getresponse().read())

        prepared = post("/api/restore", archive.read_bytes())
        with pytest.raises((OSError, http.client.HTTPException)):
            post("/api/replace", json.dumps({"id": prepared["id"]}).encode())
        assert process.wait(20) == 9
    finally:
        process.kill()
        process.wait()
        process.stdout.close()

    status = subprocess.run([sys.executable, "-m", "ledgerlift", "status"], capture_output=True, text=True, env=env)
    assert status.returncode == 0, status.stderr
    assert (contents(paths.db), tree(paths.raw)) == (live if renames == 0 else restored)


# --- Bringing over a ledger -----------------------------------------------------


@pytest.mark.parametrize("given", ["{}", "'{}'", "{}/ledger/ledgerlift.sqlite", " {} "])
def test_bringing_over_a_ledger_leaves_the_original_identical(app: App, paths, tmp_path: Path, given: str) -> None:
    old = resolve_paths({"LEDGERLIFT_HOME": str(tmp_path / "old place")})
    old.db.parent.mkdir(parents=True)
    build_ledger(old.db, household(date(2025, 1, 1), 2))
    (old.raw / "chase").mkdir(parents=True)
    (old.raw / "chase" / "a.pdf").write_bytes(b"statement")
    before = state(old.home)

    response = app.client.post("/api/adopt", content=json.dumps({"path": given.format(old.home)}))
    assert response.status_code == 200, response.text
    assert response.json()["current"]["transactions"] == 0 < response.json()["new"]["transactions"]
    assert replace(app.client, response.json()).status_code == 200
    app.wait()
    assert state(old.home) == before
    assert contents(paths.db)["transactions"] == contents(old.db)["transactions"]
    assert tree(paths.raw) == tree(old.raw)


@pytest.mark.parametrize(("path", "message"), [("", "full path"), ("ledger", "full path"), ("~/nowhere/x", "No ledger found")])
def test_a_wrong_folder_is_explained(app: App, path: str, message: str) -> None:
    assert message in error(app.client.post("/api/adopt", content=json.dumps({"path": path})))


# --- Rules as files -------------------------------------------------------------


def rules_of(client: TestClient) -> dict:
    listed = client.get("/api/rules").json()
    own = {key: [{k: v for k, v in row.items() if k not in ("rule_id", "id")} for row in listed[key]]
           for key in ("merchantRules", "categoryRules")}
    return {**own, **{key: listed[key] for key in ("merchantOverrides", "categoryOverrides", "counterparties")},
            "accounts": [{k: v for k, v in row.items() if k != "id"} for row in listed["accounts"]]}


def send_rules(client: TestClient, name: str, content: bytes, preview: bool = False):
    return client.post("/api/rules/import", params={"name": name, "preview": int(preview)}, content=content)


def test_exported_rules_import_again_as_they_were(filled: App) -> None:
    client = filled.client
    exported = client.get("/api/rules/export").content
    before = rules_of(client)
    [correction] = before["categoryOverrides"]
    client.delete("/api/rules/category-overrides", params={"id": correction["id"]})
    client.post("/api/rules/counterparties", content='{"name": "Vanguard"}')

    changes = {c["label"]: (c["current"], c["new"]) for c in send_rules(client, "r.zip", exported, True).json()["changes"]}
    assert changes["Category corrections"] == (0, 1) and changes["Merchant rules"] == (1, 1)
    assert changes["Your accounts elsewhere"] == (1, 0)
    assert client.get("/api/rules").json()["counterparties"] == ["Vanguard"]  # it was only a preview
    for _ in range(2):
        assert send_rules(client, "r.zip", exported).status_code == 200
        assert rules_of(client) == before
    filled.wait()
    assert "Gifts" in {row["category_normalized"] for row in client.get("/api/transactions").json()["data"]}


def test_one_file_replaces_only_its_kind_and_never_doubles_it(filled: App) -> None:
    client = filled.client
    with zipfile.ZipFile(io.BytesIO(client.get("/api/rules/export").content)) as zf:
        merchants = zf.read("merchants.yaml")
    before = rules_of(client)
    for name in ("merchants.yaml", "my rules (2).yaml"):
        [change] = send_rules(client, name, merchants).json()["changes"]
        assert change == {"label": "Merchant rules", "current": 1, "new": 1}
        assert rules_of(client) == before


def test_a_file_keeps_its_kind_under_another_name_or_asks(filled: App) -> None:
    client = filled.client
    with zipfile.ZipFile(io.BytesIO(client.get("/api/rules/export").content)) as zf:
        changes = zf.read("category_overrides.yaml")
    before = rules_of(client)
    for name in ("category_overrides (1).yaml", "category_overrides copy 2.yml", "Category_Overrides-3.yaml"):
        [change] = send_rules(client, name, changes).json()["changes"]
        assert change == {"label": "Category corrections", "current": 1, "new": 1}
        assert rules_of(client) == before

    unclear = send_rules(client, "mine.yaml", changes).json()
    assert unclear["changes"] == [] and rules_of(client) == before
    assert [kind["id"] for kind in unclear["kinds"]] == ["merchant_overrides.yaml", "category_overrides.yaml"]
    answered = client.post(
        "/api/rules/import", params={"name": "mine.yaml", "kind": "category_overrides.yaml"}, content=changes
    ).json()
    assert [change["label"] for change in answered["changes"]] == ["Category corrections"]
    assert rules_of(client) == before


@pytest.mark.parametrize("content", [
    b"", b"hello", b"{oops", b"\xff\xfe\x00", b"rules: [1, 2]", b"rules: [{canonical_merchant: A}]", b"PK\x05\x06" + bytes(18),
])
def test_other_files_are_not_rules(filled: App, content: bytes) -> None:
    before = rules_of(filled.client)
    message = error(send_rules(filled.client, "a.yaml", content))
    assert "/" not in message
    assert rules_of(filled.client) == before


def test_the_command_does_not_double_a_file_either(paths, tmp_path: Path) -> None:
    from click.testing import CliRunner

    from ledgerlift.cli import cli

    merchants, categories = tmp_path / "merchants.yaml", tmp_path / "categories.yaml"
    rule = "{id: a, priority: 1, match: {type: contains, pattern: x}, canonical_merchant: X}"
    merchants.write_text(f"rules: [{rule}]")
    categories.write_text("rules: [{id: b, priority: 1, when: {direction: debit}, assign: {category: Y, confidence: 0.7}}]")
    for expected in ("Imported 1", "Imported 0"):
        for path in (merchants, categories):
            assert expected in CliRunner().invoke(cli, ["rules", "import", str(path)]).output
    with closing(get_connection(paths.db)) as conn:
        for table in ("merchant_rules", "category_rules"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE source = 'user'").fetchone()[0] == 1


# --- Other downloads ------------------------------------------------------------


@pytest.fixture
def client(paths) -> TestClient:
    paths.db.parent.mkdir(parents=True)
    build_ledger(paths.db, household(date(2025, 1, 1), 3))
    init_db(paths=paths)
    return TestClient(create_app(paths, PORT), base_url=OWN, headers={"Origin": OWN})


def test_exports_have_what_the_command_writes(client: TestClient, paths) -> None:
    from click.testing import CliRunner

    from ledgerlift.cli import cli

    assert CliRunner().invoke(cli, ["export", "--net"]).exit_code == 0
    for kind in ("csv", "json"):
        for net, suffix in ((0, ""), (1, "_net")):
            response = client.get("/api/export", params={"format": kind, "net": net})
            assert response.content == (paths.exports / f"canonical_transactions{suffix}.{kind}").read_bytes()
            assert f".{kind}" in response.headers["content-disposition"]


def test_text_in_exports_never_runs_as_a_formula(app: App, tmp_path: Path) -> None:
    rows = [(date(2025, 1, 6), '=HYPERLINK("x")', 20, "R1"), (date(2025, 1, 9), "-5 OFF", 4, "R2"), (date(2025, 1, 9), "ZORB", -9, "R3")]
    app.add(amex(tmp_path, "january.csv", rows))
    app.start()
    found = list(csv.DictReader(io.StringIO(app.client.get("/api/export").text)))
    assert {row["description_raw"] for row in found} == {"'=HYPERLINK(\"x\")", "'-5 OFF", "ZORB"}
    assert {float(row["amount"]) for row in found} == {-20, -4, 9}
    unresolved = csv.DictReader(io.StringIO(app.client.get("/api/review/unresolved/export").text))
    assert {row["description"] for row in unresolved} >= {"'-5 OFF", "ZORB"}
    raw = {row["description_raw"] for row in app.client.get("/api/export?format=json").json()}
    assert '=HYPERLINK("x")' in raw  # nothing runs there


def test_a_link_only_downloads_from_the_ledger_it_was_shown_for(filled: App) -> None:
    client = filled.client
    own = client.get("/api/status").headers["x-ledger"]
    links = ("/api/export", "/api/rules/export", "/api/review/unresolved/export")
    assert all("sample" not in client.get(f"{link}?ledger={own}").headers["content-disposition"] for link in links)
    client.post("/api/demo")
    for link in links:
        assert "another ledger" in error(client.get(f"{link}?ledger={own}"))
        assert "ledgerlift-sample-" in client.get(f"{link}?ledger=sample").headers["content-disposition"]


def test_unresolved_groups_match_the_command(client: TestClient, paths) -> None:
    with closing(get_connection(paths.db)) as conn:
        for what in ("categories", "merchants"):
            groups = unresolved_groups(conn, None, what)
            page = client.get("/api/review/unresolved/groups", params={"what": what}).json()
            assert [(g["description"], g["count"]) for g in page["data"]] == [(g.description, g.count) for g in groups]
            assert page["total"] == len(groups) and page["transactions"] == sum(g.count for g in groups)
            rows = list(csv.reader(io.StringIO(client.get("/api/review/unresolved/export", params={"what": what}).text)))
            assert len(rows) == len(groups) + 1
    counts = client.get("/api/review/counts").json()
    assert counts["unresolved"] == 3 and counts["transfers"] == 0
    assert counts["categorization"] == client.get("/api/review/categorization").json()["total"]


def test_results_count_what_has_no_category(app: App, tmp_path: Path) -> None:
    def new() -> int:
        return app.client.get("/api/imports/uncategorized").json()["count"]

    rows = [(date(2025, 1, 6), "ZORB WIDGETS", 20, "R1"), (date(2025, 1, 9), "QUUX MARKETPLACE", 4, "R2")]
    app.add(amex(tmp_path, "january.csv", rows))
    assert new() == 0  # not imported yet
    app.start()
    assert new() == 2
    rule = {"id": "zorb", "priority": 900, "match": {"type": "contains", "pattern": "zorb"}, "canonical_merchant": "Zorb",
            "category": "Shopping"}
    assert app.client.post("/api/rules/merchants", content=json.dumps(rule)).status_code == 200
    app.wait()
    assert new() == 1


def test_only_completed_months_can_be_missing(client: TestClient) -> None:
    for account in client.get("/api/coverage").json():
        assert "2025-04" in account["missing_months"]
        assert f"{date.today():%Y-%m}" not in account["missing_months"]


def test_about(client: TestClient, paths) -> None:
    info = client.get("/api/info").json()
    assert info["version"] == __version__ and info["set_by"] is None and info["replace_blocked"] is None
    assert "no log" in error(client.get("/api/log"))
    paths.logs.mkdir(parents=True)
    (paths.logs / "ledgerlift.log").write_bytes(b"line\n")
    assert client.get("/api/log").text == "line\n"


def test_the_app_can_be_closed_from_its_page(paths) -> None:
    process = subprocess.Popen(
        [sys.executable, "-m", "ledgerlift", "app", "--no-browser", "--port", "0"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""},
    )
    try:
        port = int(re.search(r"http://127\.0\.0\.1:(\d+)", process.stdout.readline())[1])
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as connection:
            connection.request("POST", "/api/quit", headers={"Origin": f"http://127.0.0.1:{port}"})
            assert connection.getresponse().status == 200
        assert process.wait(20) == 0
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def test_requests_wait_for_a_swap(filled: App, paths) -> None:
    """Requests that arrive during a swap are answered from the new ledger, not refused."""
    from concurrent.futures import ThreadPoolExecutor

    client = filled.client
    prepared = prepare(client, download_backup(client))
    with ThreadPoolExecutor(8) as pool:
        reads = [pool.submit(client.get, "/api/transactions") for _ in range(20)]
        swapped = pool.submit(replace, client, prepared)
        reads += [pool.submit(client.get, "/api/transactions") for _ in range(40)]
        assert swapped.result().status_code == 200
        assert {(r.result().status_code, r.result().json()["total"]) for r in reads} == {(200, 3)}
