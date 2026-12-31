"""The people in a household, whose each account is, and whose a new file is."""

from __future__ import annotations

import json
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from ledgerlift import backup, store
from ledgerlift.accounts import Owner, create_account, list_accounts, list_people, savings_part, set_owner
from ledgerlift.cli import cli
from ledgerlift.detection import find_accounts
from ledgerlift.hashing import hash_file
from ledgerlift.paths import resolve_paths
from ledgerlift.services import NotPossible, people
from ledgerlift.services.people import NewPerson
from ledgerlift.store import get_connection, init_db, transaction
from tests.conftest import App
from tests.statement_files import amex, chase_card, month, sofi

JANUARY, FEBRUARY = month(2025, 1), month(2025, 2)
LUNCH = (date(2025, 1, 9), "LUNCH", 12)  # both people had it


def _send(app: App, method: str, path: str, body=None, status: int = 200):
    response = app.client.request(method, f"/api{path}", content=None if body is None else json.dumps(body))
    assert response.status_code == status, response.text
    app.wait()
    return response.json() if status == 200 else response.json()["error"]["message"]


def _household(app: App, *others: str) -> list[int]:
    """Call the first person Pat, and add the others."""
    _send(app, "PATCH", "/people/1", {"name": "Pat"})
    for name in others or ("Sam",):
        _send(app, "POST", "/people", {"name": name})
    return [person["id"] for person in _send(app, "GET", "/people")]


def _owners(app: App) -> dict[str, str]:
    with closing(get_connection(app.paths.db)) as conn:
        names = list_people(conn)
        return {account.slug: names.get(account.owner_id, "shared") for account in list_accounts(conn)}


def _rows(app: App, sql: str) -> list[tuple]:
    with closing(get_connection(app.paths.db)) as conn:
        return [tuple(row) for row in conn.execute(sql)]


def _card(folder: Path, last4: str, period=JANUARY, **kwargs) -> Path:
    return chase_card(folder, last4, period, [(period[0].replace(day=5), "SHOP", 9)], **kwargs)


def _add_for(app: App, person: int | str, *files: Path) -> dict[str, dict]:
    for path in files:
        response = app.client.post(
            "/api/imports/files", params={"name": path.name, "person": person}, content=path.read_bytes()
        )
        assert response.status_code == 201, response.text
    app.wait()
    return app.items()


# --- People and owners ----------------------------------------------------------


def test_adding_renaming_and_removing_people(app: App) -> None:
    [me] = _send(app, "GET", "/people")
    assert me == {"id": me["id"], "name": "Me", "statement_names": [], "accounts": 0}
    assert "at least one person" in _send(app, "DELETE", f"/people/{me['id']}", status=409)
    pat, sam = _household(app)
    for name in ("sam", " PAT "):
        assert "already someone" in _send(app, "POST", "/people", {"name": name}, status=409)
    for name in ("", "  ", "shared", "x" * 61):
        _send(app, "POST", "/people", {"name": name}, status=400)
    # Nothing of a request that fails is kept.
    assert "already someone" in _send(app, "PATCH", f"/people/{sam}", {"name": "Pat", "statement_names": ["X"]}, 409)
    listed = _send(app, "PATCH", f"/people/{sam}", {"name": "SAM", "statement_names": ["SAM EXAMPLE", "sam  example", " "]})
    assert [(p["name"], len(p["statement_names"])) for p in listed] == [("Pat", 0), ("SAM", 1)]
    assert [p["name"] for p in _send(app, "DELETE", f"/people/{sam}")] == ["Pat"]
    assert _send(app, "DELETE", f"/people/{sam}", status=409) == people.GONE
    [_, new] = _send(app, "POST", "/people", {"name": "Kim"})
    assert new["id"] > sam  # an old link can't mean someone else
    assert pat != new["id"]


def test_a_removed_person_leaves_their_accounts_to_someone(app: App) -> None:
    pat, sam, kim = _household(app, "Sam", "Kim")
    for person, kind in ((pat, "chase_credit"), (sam, "amex_credit"), (kim, "deserve_credit"), (None, "chase_checking")):
        _send(app, "POST", "/rules/accounts", {"statement_type": kind, "owner_id": person})
    assert "Choose who gets" in _send(app, "DELETE", f"/people/{sam}", status=409)
    assert "Choose who gets" in _send(app, "DELETE", f"/people/{sam}?to={sam}", status=409)
    assert _send(app, "DELETE", f"/people/{sam}?to=999", status=409) == people.GONE
    _send(app, "DELETE", f"/people/{sam}?to=shared")
    assert _owners(app) == {
        "chase/credit": "Pat", "amex/credit": "shared", "deserve/credit": "Kim", "chase/checking": "shared",
    }
    # Whoever is left has everything, including what was shared.
    _send(app, "DELETE", f"/people/{pat}")
    assert set(_owners(app).values()) == {"Kim"}


def test_changing_an_owner_leaves_transactions_and_categories_alone(app: App, tmp_path: Path) -> None:
    app.add(
        _card(tmp_path, "1234"),
        sofi(tmp_path, "sofi.pdf", JANUARY, [(date(2025, 1, 3), "GUSTO PAY", 500)], [(date(2025, 1, 4), "Interest", 2)]),
    )
    app.start()
    _household(app)
    before = _rows(app, "SELECT * FROM transactions ORDER BY 1")
    files = _rows(app, "SELECT file_hash, relative_path, enriched_at FROM source_files ORDER BY 1")
    runs = _rows(app, "SELECT value FROM pipeline_meta WHERE key = 'last_enriched_at'")
    sam = _send(app, "GET", "/people")[1]["id"]
    # Either part of a SoFi statement takes the other along.
    for name, owner in (("sofi/savings", sam), ("sofi/bank", None), ("chase/credit", sam)):
        _send(app, "PUT", "/people/owners", {"accounts": [{"id": app.account(name), "owner_id": owner}]})
        owners = _owners(app)
        assert owners["sofi/bank"] == owners["sofi/savings"]
    assert _owners(app) == {"sofi/bank": "shared", "sofi/savings": "shared", "chase/credit": "Sam"}
    assert _rows(app, "SELECT * FROM transactions ORDER BY 1") == before
    assert _rows(app, "SELECT file_hash, relative_path, enriched_at FROM source_files ORDER BY 1") == files
    assert _rows(app, "SELECT value FROM pipeline_meta WHERE key = 'last_enriched_at'") == runs
    assert _rows(app, "SELECT 1 FROM pipeline_meta WHERE key = 'transfers_pending'") == []  # they were matched again

    # All or none.
    wrong = [{"id": app.account("chase/credit"), "owner_id": None}, {"id": 999, "owner_id": None}]
    _send(app, "PUT", "/people/owners", {"accounts": wrong}, status=409)
    assert _owners(app)["chase/credit"] == "Sam"


def test_with_one_person_everything_is_theirs(app: App) -> None:
    _send(app, "POST", "/rules/accounts", {"statement_type": "chase_credit"})
    account = {"id": app.account("chase/credit"), "owner_id": None}
    assert "only one person" in _send(app, "PUT", "/people/owners", {"accounts": [account]}, status=409)
    _household(app)
    # From now on somebody has to say so.
    assert "whose account" in _send(app, "POST", "/rules/accounts", {"statement_type": "amex_credit"}, status=409)


def test_a_statement_can_move_to_a_new_account_of_someone_else(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path, "1234"))
    app.start()
    _, sam = _household(app)
    [statement], before = app.statements(), app.ledger()
    path = f"/statements/{statement['file_hash']}"
    assert "whose account" in _send(app, "PATCH", path, {"account": {"name": "Card"}}, status=409)
    _send(app, "PATCH", path, {"account": {"name": "Card", "owner_id": sam}})
    assert app.statements()[0]["account"]["ownerId"] == sam
    assert [row[1:] for row in app.ledger()] == [row[1:] for row in before]


def test_people_and_owners_survive_a_backup_and_rebuilding_from_files(app: App, paths, tmp_path: Path) -> None:
    app.add(
        _card(tmp_path, "1234"),
        sofi(tmp_path, "sofi.pdf", JANUARY, [(date(2025, 1, 3), "GUSTO PAY", 500)], [(date(2025, 1, 4), "Interest", 2)]),
    )
    app.start()
    _, sam, kim = _household(app, "Sam", "Kim")  # Kim has no account
    _send(app, "PATCH", f"/people/{sam}", {"statement_names": ["SAM EXAMPLE"]})
    _send(app, "PUT", "/people/owners", {"accounts": [
        {"id": app.account("chase/credit"), "owner_id": sam}, {"id": app.account("sofi/bank"), "owner_id": None},
    ]})
    owners, listed, ledger = _owners(app), _send(app, "GET", "/people"), app.ledger()
    assert owners == {"chase/credit": "Sam", "sofi/bank": "shared", "sofi/savings": "shared"}

    counts = backup.create_backup(paths, tmp_path / "backup.zip")
    assert counts["people"] == 3
    copy = resolve_paths({"LEDGERLIFT_HOME": str(tmp_path / "copy")})
    assert backup.prepare_restore(copy, tmp_path / "backup.zip") == counts
    backup.activate(copy)
    with closing(get_connection(copy.db)) as conn:
        assert people.list_people(conn) == listed

    # From accounts.yaml and the statement files alone.
    new = resolve_paths({"LEDGERLIFT_HOME": str(tmp_path / "new")})
    with closing(get_connection(paths.db)) as conn:
        store._write_vault_yamls(conn, new.rules)
    new.raw.parent.mkdir(parents=True, exist_ok=True)
    paths.raw.rename(new.raw)
    result = CliRunner(env={"LEDGERLIFT_HOME": str(new.home)}).invoke(cli, ["run"])
    assert result.exit_code == 0, result.output
    rebuilt = App(new, app.client)
    assert (_owners(rebuilt), rebuilt.ledger()) == (owners, ledger)
    with closing(get_connection(new.db)) as conn:
        assert [(p["name"], p["statement_names"]) for p in people.list_people(conn)] == [
            (p["name"], p["statement_names"]) for p in listed
        ]


def test_an_accounts_file_never_separates_the_parts_of_a_statement(tmp_db, tmp_path: Path) -> None:
    _, conn = tmp_db
    with conn:
        bank = create_account(conn, 1, "sofi_bank", None)
        savings_part(conn, bank)
        conn.execute("INSERT INTO category_rules (id, priority, when_account_id, assign_category) "
                     "SELECT 'r', 1, id, 'X' FROM accounts WHERE savings_of IS NOT NULL")  # so that it stays
    data = {"people": [{"name": "Me"}, {"name": "Sam"}], "accounts": [{"account": "sofi/bank", "owner": "Sam"}]}
    (tmp_path / "accounts.yaml").write_text(yaml.safe_dump(data))
    store.import_rules_dir(conn, tmp_path)
    assert [list_people(conn)[account.owner_id] for account in list_accounts(conn)] == ["Sam", "Sam"]


# --- Whose is this? -------------------------------------------------------------


@pytest.fixture
def owned(tmp_db):
    """A ledger of Pat and Sam."""
    _, conn = tmp_db
    sam = people.add_person(conn, NewPerson(name="Sam"))
    people.change_person(conn, 1, people.PersonChange(name="Pat"))
    return conn, Owner(1), Owner(sam)


def test_only_a_certain_account_is_found(owned) -> None:
    conn, pat, sam = owned
    kind, shared = ["chase_credit"], Owner(None)

    def found(numbers: tuple[str, ...], owner: Owner | None = None):
        result = find_accounts(conn, kind, numbers, owner)
        return result.account.id if result.account else result.new_for

    with conn:
        first = create_account(conn, pat.id, kind[0], None, ("1111",)).id
    assert found(("1111",)) == found(("1111",), sam) == first  # the number wins
    assert found(("2222",)) is None and found(("2222",), pat) is None  # it can be a renewed card
    assert found(("2222",), sam) == sam and found(("2222",), shared) == shared
    with conn:
        second = create_account(conn, sam.id, kind[0], None, ("1111",)).id
    assert found(("1111",)) is None and found(("1111",), shared) is None  # two cards with the same digits
    assert found(("1111",), sam) == second
    assert find_accounts(conn, ["chase_credit", "chase_checking"], (), sam).account is None


def test_with_one_person_nothing_new_is_asked(tmp_db) -> None:
    _, conn = tmp_db
    assert find_accounts(conn, ["amex_credit"], ()).new_for == Owner(1)
    with conn:
        card = create_account(conn, 1, "amex_credit", None)
    assert find_accounts(conn, ["amex_credit"], ()).account == card
    with conn:
        create_account(conn, 1, "amex_credit", None)
    result = find_accounts(conn, ["amex_credit"], ())
    assert (result.account, result.new_for) == (None, None)


def test_a_second_persons_file_asks_before_anything_is_compared(app: App, tmp_path: Path) -> None:
    app.add(amex(tmp_path, "pat.csv", [LUNCH]))
    app.start()
    pat, sam = _household(app)
    item = app.add(amex(tmp_path, "sam.csv", [LUNCH, (date(2025, 1, 10), "BOOKS", 5)]))["sam.csv"]
    assert item["state"] == "needs_account" and not item["owner_known"]
    assert not item.keys() & {"questions", "counts", "matched", "account"}
    assert [account["ownerId"] for account in item["accounts"]] == [pat]
    new = {"statement_type": "amex_credit", "name": "Sam's card"}
    message = _send(app, "PATCH", f"/imports/{item['id']}", {"account": new}, status=409)
    assert message == "Choose whose account this is."
    item = app.change(item, account=new | {"owner_id": sam})["sam.csv"]
    assert item["state"] == "ready" and item["counts"]["new"] == 2 and item["account"]["ownerId"] == sam
    app.start()
    assert [row[2] for row in app.ledger()].count("LUNCH") == 2
    # The same file again needs no answer.
    assert app.add(tmp_path / "sam.csv")["sam.csv"]["state"] == "duplicate"


def test_the_choice_for_a_batch_counts_for_its_files_only(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path, "1234"))
    app.start()
    _, sam = _household(app)
    march = _card(tmp_path, "1234", month(2025, 3))
    items = _add_for(app, sam, amex(tmp_path, "a.csv", [LUNCH]), amex(tmp_path, "b.csv", [(date(2025, 2, 1), "X", 1)]),
                     _card(tmp_path, "7777"), march)
    assert [item["state"] for item in items.values()].count("ready") == 4
    # Pat's number says whose the last one is, and the page can explain it.
    assert items[march.name]["account"]["ownerId"] != sam and items[march.name]["by_number"] == "1234"
    assert all("by_number" not in item for name, item in items.items() if name != march.name)
    app.start()
    assert _owners(app) == {"chase/credit": "Pat", "chase/credit-7777": "Sam", "amex/credit": "Sam"}
    assert app.add(amex(tmp_path, "next.csv", [(date(2025, 3, 1), "Y", 1)]))["next.csv"]["state"] == "needs_account"
    # Dropping a waiting file again with a choice answers for it.
    assert _add_for(app, sam, tmp_path / "next.csv")["next.csv"]["state"] == "ready"
    _send(app, "POST", "/imports/files?name=x.csv&person=999", status=409)


def test_one_answer_can_count_for_the_same_kind_of_files(app: App, tmp_path: Path) -> None:
    _, sam = _household(app)
    files = [amex(tmp_path, f"{n}.csv", [(date(2025, n, 3), "X", n)]) for n in (1, 2, 3)]
    card = _card(tmp_path, "7777")
    items = app.add(*files, card)
    assert {item["state"] for item in items.values()} == {"needs_account"}
    items = app.change(
        items["2.csv"], account={"statement_type": "amex_credit", "owner_id": sam},
        same_for=[items["1.csv"]["id"], items[card.name]["id"]],  # which is another kind
    )
    assert {name: item["state"] for name, item in items.items()} == {
        "1.csv": "ready", "2.csv": "ready", "3.csv": "needs_account", card.name: "needs_account",
    }
    [offered] = items["3.csv"]["accounts"]  # the new account exists now
    assert offered["id"] == app.account("amex/credit")
    app.start()
    assert _owners(app) == {"amex/credit": "Sam"} and len(app.statements()) == 2


def test_an_account_that_only_the_preview_has_is_not_offered(app: App, tmp_path: Path) -> None:
    first, second = _card(tmp_path, "1111"), _card(tmp_path, "2222")
    items = app.add(first, second)
    [ready] = [item for item in items.values() if item["state"] == "ready"]
    [unclear] = [item for item in items.values() if item["state"] == "needs_account"]
    assert ready["account"]["is_new"] and unclear["accounts"] == []
    # Once it is saved, it can be chosen.
    app.start()
    [offered] = app.items()[unclear["name"]]["accounts"]
    app.change(unclear, account={"id": offered["id"]})
    app.start()
    assert len({statement["account"]["id"] for statement in app.statements()}) == 1


def test_a_restart_asks_again(paths, start_app, tmp_path: Path) -> None:
    with start_app() as client:
        app = App(paths, client)
        _, sam = _household(app)
        assert _add_for(app, sam, amex(tmp_path, "a.csv", [LUNCH]))["a.csv"]["state"] == "ready"
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        assert app.items()["a.csv"]["state"] == "needs_account"


def test_an_import_stops_if_the_owner_changed_since_the_preview(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path, "1234"))
    app.start()
    _, sam = _household(app)
    file = _card(tmp_path, "1234", FEBRUARY)
    assert app.add(file)[file.name]["state"] == "ready"
    with closing(get_connection(app.paths.db)) as conn, transaction(conn):
        set_owner(conn, app.account("chase/credit"), sam)
    item = app.start()[file.name]
    assert (item["state"], item["changed"], item["account"]["ownerId"]) == ("ready", True, sam)
    assert len(app.statements()) == 1
    assert app.start()[file.name]["state"] == "imported"


def test_a_person_who_was_removed_no_longer_decides_where_files_go(app: App, tmp_path: Path) -> None:
    _, sam, _ = _household(app, "Sam", "Kim")
    _add_for(app, sam, amex(tmp_path, "a.csv", [LUNCH]))
    _send(app, "DELETE", f"/people/{sam}")
    assert app.items()["a.csv"]["state"] == "needs_account"


def test_sofi_statements_and_removed_files_ask_too(app: App, tmp_path: Path) -> None:
    file = sofi(tmp_path, "sofi.pdf", JANUARY, [(date(2025, 1, 3), "GUSTO PAY", 500)], [(date(2025, 1, 4), "Interest", 2)])
    _, sam = _household(app)
    assert app.add(file)["sofi.pdf"]["state"] == "needs_account"
    assert _add_for(app, sam, file)["sofi.pdf"]["state"] == "ready"
    app.start()
    assert _owners(app) == {"sofi/bank": "Sam", "sofi/savings": "Sam"}
    before = app.ledger()
    _send(app, "DELETE", f"/statements/{app.statements()[0]['file_hash']}")
    app.add(file)  # its number is known now
    assert app.start()["sofi.pdf"]["state"] == "imported" and app.ledger() == before


def test_a_folder_that_belongs_to_nobody_asks_in_the_app(app: App) -> None:
    _, sam = _household(app)
    file = amex(app.paths.raw / "amex" / "credit-2" / "2025", "a.csv", [LUNCH])
    for _ in range(2):
        assert _send(app, "POST", "/scan", {}) == {"waiting": 1, "imported": 0, "failed": 0, "removed": 0}
    item = app.items()["a.csv"]
    assert item["state"] == "needs_account" and app.statements() == []
    app.change(item, account={"statement_type": "amex_credit", "owner_id": sam})
    app.start()
    [statement] = app.statements()
    assert statement["account"]["ownerId"] == sam and statement["relative_path"] == "amex/credit-2/2025/a.csv"
    # The account has the folder's name, so nobody else's can take the folder over.
    assert _owners(app) == {"amex/credit-2": "Sam"}
    assert [path for path in app.paths.raw.rglob("*") if path.is_file()] == [file]
    assert _send(app, "POST", "/scan", {})["waiting"] == 0


def test_two_cards_with_the_same_digits_are_asked_about_after_a_move(app: App, tmp_path: Path) -> None:
    """A move or a choice can show that a number is on two cards. No file may then go to one of them by itself."""
    app.add(_card(tmp_path, "1234"), _card(tmp_path, "1234", FEBRUARY))
    app.start()
    _, sam = _household(app)
    file_hash = next(s["file_hash"] for s in app.statements() if s["statement_start_date"].startswith("2025-02"))
    _send(app, "PATCH", f"/statements/{file_hash}", {"account": {"name": "Sam's", "owner_id": sam}})
    march = _card(tmp_path, "1234", month(2025, 3))
    assert app.add(march)[march.name]["state"] == "needs_account"
    # When the old account has no such statement any more, the number moves along.
    [last] = [s["file_hash"] for s in app.statements() if s["account"]["ownerId"] != sam]
    [sams] = [s["account"]["id"] for s in app.statements() if s["account"]["ownerId"] == sam]
    _send(app, "PATCH", f"/statements/{last}", {"account": {"id": sams}})
    app.change(app.items()[march.name])
    assert app.items()[march.name]["account"]["ownerId"] == sam


def test_choosing_an_account_teaches_it_a_number_that_someone_else_has(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path, "1234"))
    app.start()
    _, sam = _household(app)
    _send(app, "POST", "/rules/accounts", {"statement_type": "chase_credit", "owner_id": sam})
    [sams] = [account for account, owner in _owners(app).items() if owner == "Sam"]
    february, march = _card(tmp_path, "1234", FEBRUARY), _card(tmp_path, "1234", month(2025, 3))
    app.change(app.add(february)[february.name], account={"id": app.account(sams)})
    app.start()
    assert app.add(march)[march.name]["state"] == "needs_account"


def test_whose_a_file_is_goes_before_an_attempt_that_failed(app: App, tmp_path: Path) -> None:
    app.add(amex(tmp_path, "pat.csv", [LUNCH]))
    app.start()
    _, sam = _household(app)
    file = amex(tmp_path, "sam.csv", [(date(2025, 2, 3), "BOOKS", 5)])
    with closing(get_connection(app.paths.db)) as conn, transaction(conn):
        conn.execute(
            "INSERT INTO source_files (file_hash, relative_path, account_id, parse_status) VALUES (?, ?, ?, 'failed')",
            (hash_file(file), "amex/credit/2025/sam.csv", app.account("amex/credit")),
        )
    item = _add_for(app, sam, file)["sam.csv"]
    assert (item["state"], item["account"]["ownerId"]) == ("ready", sam)


def test_an_account_suggested_for_one_person_is_asked_about_when_there_are_two(app: App, tmp_path: Path) -> None:
    items = app.add(_card(tmp_path, "7777"), amex(tmp_path, "a.csv", [LUNCH]))
    card = next(item for name, item in items.items() if name != "a.csv")
    app.change(card, account={"statement_type": "chase_credit", "name": "Card"})
    assert app.items()["a.csv"]["state"] == "ready"
    _household(app)
    assert app.items()["a.csv"]["state"] == "needs_account"


@pytest.mark.parametrize("before", ([], ["Sam"]))
def test_an_accounts_file_with_one_person_shares_nothing(tmp_db, tmp_path: Path, before: list[str]) -> None:
    _, conn = tmp_db
    for name in before:
        people.add_person(conn, NewPerson(name=name))
    data = {"people": [{"name": "Me"}], "accounts": [{"account": "amex/credit", "owner": "shared"}]}
    (tmp_path / "accounts.yaml").write_text(yaml.safe_dump(data))
    store.replace_rules(conn, tmp_path)
    assert list(list_people(conn).values()) == ["Me"]
    assert [list_people(conn)[account.owner_id] for account in list_accounts(conn)] == ["Me"]


# --- Commands -------------------------------------------------------------------


def _run(*command: str, answers: str = "", fails: bool = False) -> str:
    result = CliRunner().invoke(cli, list(command), input=answers)
    assert (result.exit_code != 0) == fails, result.output
    return result.output


def test_commands_for_people_and_owners(paths) -> None:
    assert "Me: 0 account(s)" in _run("people", "list")
    assert "All accounts still belong to Me" in _run("people", "add", "Sam")
    _run("people", "rename", "me", "Pat")
    assert "already someone called Pat" in _run("people", "rename", "Sam", "pat", fails=True)
    assert "--person NAME or --shared" in _run("accounts", "add", "amex/credit-2", fails=True)
    assert "nobody called Kim" in _run("accounts", "add", "amex/credit-2", "--person", "Kim", fails=True)
    assert "--kind" in _run("accounts", "add", "amex/gold", "--person", "Sam", fails=True)
    assert "Added amex/credit-2 for Sam" in _run("accounts", "add", "amex/credit-2", "--person", "sam")
    assert "already" in _run("accounts", "add", "amex/credit-2", "--shared", fails=True)
    assert "belongs to everyone" in _run("accounts", "set-owner", "amex/credit-2", "--shared")
    _run("accounts", "set-owner", "amex/credit-2", "--person", "Sam")
    _run("people", "add", "Kim")
    assert "Choose who gets" in _run("people", "remove", "Sam", fails=True)
    _run("people", "remove", "Sam", "--to", "Kim")
    assert "Kim: 1 account(s)" in _run("people", "list")
    assert "Everything belongs to Pat now" in _run("people", "remove", "Kim")
    assert _run("people", "list") == "Pat: 1 account(s)\n"


def _slugs(paths) -> dict[str, int | None]:
    with closing(get_connection(paths.db)) as conn:
        return {account.slug: account.owner_id for account in list_accounts(conn)}


def test_intake_leaves_unclear_files_unless_somebody_says_whose_they_are(paths) -> None:
    init_db(paths=paths)
    _run("people", "add", "Sam")
    file = amex(paths.statements, "a.csv", [LUNCH])
    for command in (["intake", "--no-interactive"], ["intake"], ["e2e"]):  # nobody answers any of them
        assert "It isn't clear whose this is" in _run(*command, fails=True)
        assert file.is_file() and _slugs(paths) == {} and not list(paths.raw.rglob("*.csv"))
    _run("intake", "--person", "Sam", "--shared", fails=True)
    _run("e2e", "--person", "Sam")
    assert _slugs(paths) == {"amex/credit": 2}
    amex(paths.statements, "b.csv", [(date(2025, 2, 1), "X", 1)])
    # The number of Sam's account comes first, then a new one for each.
    output = _run("intake", answers="4\n")
    assert "Whose is b.csv?" in output and "2. Sam: American Express credit card" in output
    assert _slugs(paths) == {"amex/credit": 2, "amex/credit-2": None}


def test_intake_follows_the_number_and_says_so(paths) -> None:
    _card(paths.statements, "1234")
    _run("e2e")
    _run("people", "add", "Sam")
    _card(paths.statements, "1234", FEBRUARY)
    assert "says that it belongs to Me, so it goes there" in _run("intake", "--person", "Sam")
    assert _slugs(paths) == {"chase/credit": 1}


def test_a_folder_without_an_account_is_left_out(paths) -> None:
    init_db(paths=paths)
    _run("people", "add", "Sam")
    amex(paths.raw / "amex" / "credit-2" / "2025", "a.csv", [LUNCH])
    hint = "`ledgerlift accounts add amex/credit-2 --person NAME`"
    assert hint in _run("scan")
    assert hint in _run("run", fails=True) and _slugs(paths) == {}
    _run("accounts", "add", "amex/credit-2", "--person", "Sam")
    assert "Exported 1 transactions" in _run("run")
    assert _slugs(paths) == {"amex/credit-2": 2}


def test_an_account_of_an_unknown_owner_is_refused(owned) -> None:
    conn, *_ = owned
    with pytest.raises(NotPossible):
        people.owner_of_new(conn, Owner(999))
    with pytest.raises(NotPossible):
        people.owner_of_new(conn, None)
