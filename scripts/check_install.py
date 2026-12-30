"""Install a built release the way a user does, and use the app over made-up statements.

    python scripts/build_release.py
    python scripts/check_install.py

This runs the install script in a new home folder, where neither Python, Node.js nor uv can
be found, and then works through the app's own API: import, totals, a rule, backup, delete,
restore, a crash during an import, an update and uninstalling. It needs a network connection
to download uv and Python, and nothing but Python itself.

On Windows some folders and the user's PATH can't be redirected, so only run it there on a
machine without a LedgerLift of its own, such as a CI runner.
"""

from __future__ import annotations

import argparse
import base64
import functools
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import date
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from build_release import write_installers  # noqa: E402
from tests import statement_files as files  # noqa: E402

WINDOWS = os.name == "nt"
JANUARY, FEBRUARY = files.month(2025, 1), files.month(2025, 2)
# Developer tools that a new computer doesn't have.
_ABSENT = re.compile(r"(python|pip|pydoc|idle|node|npm|npx|corepack|uv|uvx|conda|ledgerlift)[\d.]*(-config)?(\.exe)?")

Entry = tuple[str, str, str, float]  # institution, account, day, amount. Money out is negative.


def expect(condition: object, message: object) -> None:
    if not condition:
        raise AssertionError(message)


def step(text: str) -> None:
    print(f"ok  {text}", flush=True)


# --- A computer without developer tools -----------------------------------------


def new_computer(work: Path, release_url: str) -> dict[str, str]:
    """The environment of a user who has nothing installed. Records which pages would open."""
    home, temp = work / "user", work / "temp"
    home.mkdir()
    temp.mkdir()
    env = {"LEDGERLIFT_RELEASE_URL": release_url}
    browser = work / ("browser.cmd" if WINDOWS else "browser")
    if WINDOWS:
        browser.write_text(f'@>"{work / "opened"}" echo %~1\n', encoding="ascii")
        kept = (
            "SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "OS", "ProgramData", "ProgramFiles",
            "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "USERNAME",
        )
        env |= {name: os.environ[name] for name in kept if name in os.environ}
        roaming, local = home / "AppData" / "Roaming", home / "AppData" / "Local"
        roaming.mkdir(parents=True)
        local.mkdir()
        system = Path(os.environ["SystemRoot"])
        folders = [system / "System32", system, system / "System32" / "WindowsPowerShell" / "v1.0"]
        env |= {
            "USERPROFILE": str(home), "APPDATA": str(roaming), "LOCALAPPDATA": str(local), "TEMP": str(temp), "TMP": str(temp),
            "PATH": os.pathsep.join(map(str, folders)),
            "LEDGERLIFT_HOME": str(home / "LedgerLift"),  # Windows itself says where the usual one is
            "UV_PYTHON_PREFERENCE": "only-managed",  # or uv finds others through the registry
        }
    else:
        browser.write_text(f"#!/bin/sh\necho \"$1\" > '{work / 'opened'}'\n", encoding="utf-8")
        browser.chmod(0o755)
        tools = work / "tools"
        tools.mkdir()
        for folder in ("/usr/bin", "/bin", "/usr/sbin", "/sbin"):
            for tool in Path(folder).iterdir():
                if not _ABSENT.fullmatch(tool.name) and not (tools / tool.name).is_symlink():
                    (tools / tool.name).symlink_to(tool)
        shell = "/bin/zsh" if sys.platform == "darwin" else "/bin/bash"
        env |= {"HOME": str(home), "TMPDIR": str(temp), "PATH": str(tools), "SHELL": shell}
    env["BROWSER"] = str(browser)
    for name in ("python3", "python", "node", "uv", "ledgerlift"):
        expect(shutil.which(name, path=env["PATH"]) is None, f"{name} is on the PATH")
    return env


def serve_release(folder: Path) -> str:
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(folder)))
    Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


# --- The installed app ----------------------------------------------------------


class App:
    """The app of one user, used through the requests its pages make."""

    def __init__(self, work: Path, env: dict[str, str]) -> None:
        self.work, self.env = work, env
        self.log = work / "app.log"
        self.process: subprocess.Popen | None = None
        self.url = ""
        home = Path(env["USERPROFILE" if WINDOWS else "HOME"])
        self.programs = home / ".local" / "bin"
        if WINDOWS:
            self.data = Path(env["LEDGERLIFT_HOME"])
        elif sys.platform == "darwin":
            self.data = home / "Library" / "Application Support" / "LedgerLift"
        else:
            self.data = home / ".local" / "share" / "LedgerLift"
        self.db = self.data / "ledger" / "ledgerlift.sqlite"

    # --- Its process ---

    def _start(self, command: list[str], seconds: float) -> None:
        opened = self.work / "opened"
        opened.unlink(missing_ok=True)
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(
                command, env=self.env, cwd=self.work, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=not WINDOWS,
            )
        found = self._wait(lambda: re.search(r"LedgerLift is running on (http://127\.0\.0\.1:\d+)", self.output()), seconds)
        self.url = found[1]
        self._wait(lambda: opened.is_file() and opened.read_text(encoding="utf-8").strip() == self.url, 30)
        self.wait()

    def _wait(self, ready: Callable[[], Any], seconds: float) -> Any:
        deadline = time.monotonic() + seconds
        while not (result := ready()):
            expect(self.process.poll() is None, f"It ended with {self.process.returncode}:\n{self.output()}")
            expect(time.monotonic() < deadline, f"Nothing happened for {seconds} seconds:\n{self.output()}")
            time.sleep(0.1)
        return result

    def output(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def _install_command(self, release_url: str) -> list[str]:
        if WINDOWS:
            script = f"irm {release_url}/install.ps1 | iex"
            return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]
        return ["sh", "-c", f"curl -fsSL {release_url}/install.sh | sh"]

    def install(self) -> None:
        self._start(self._install_command(self.env["LEDGERLIFT_RELEASE_URL"]), seconds=600)

    def refused_install(self) -> str:
        """Run the installer when it has to refuse, and return what it says."""
        command = self._install_command(self.env["LEDGERLIFT_RELEASE_URL"])
        result = subprocess.run(command, env=self.env, cwd=self.work, capture_output=True, timeout=120)
        expect(result.returncode, "the installer didn't refuse")
        return (result.stdout + result.stderr).decode("utf-8", "replace")

    def start(self) -> None:
        self._start([str(self.programs / ("ledgerlift.exe" if WINDOWS else "ledgerlift"))], seconds=60)

    def quit(self) -> None:
        self.request("POST", "/api/quit")
        self.process.wait(30)

    def kill(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.process.pid)], capture_output=True)
        else:
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(30)

    # --- Its API ---

    def fetch(self, method: str, path: str, body: bytes | None = None) -> tuple[bytes, str]:
        request = urllib.request.Request(self.url + path, data=body, method=method, headers={"Origin": self.url})
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with direct.open(request, timeout=120) as response:
                return response.read(), response.headers.get_content_type()
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"{method} {path}: {exc.code} {exc.read().decode()}") from exc

    def request(self, method: str, path: str, body: Any = None) -> Any:
        content = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        return json.loads(self.fetch(method, path, content)[0])

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def wait(self) -> None:
        def idle() -> bool:
            status = self.get("/api/status")
            expect(status["error"] is None, status)
            return not status["refreshing"] and status["job"] is None

        self._wait(idle, 300)

    def items(self) -> dict[str, dict]:
        return {item["name"]: item for item in self.get("/api/imports")["items"]}

    def add(self, *paths: Path) -> dict[str, dict]:
        for path in paths:
            name = urllib.parse.quote(path.name)
            self.request("POST", f"/api/imports/files?name={name}", path.read_bytes())
        self.wait()
        return self.items()

    def import_all(self) -> dict[str, dict]:
        self.request("POST", "/api/imports/start")
        self.wait()
        return self.items()

    def entries(self) -> Counter[Entry]:
        return Counter(
            (row["institution"], row["account_name"], row["transaction_date"], round(float(row["amount"]), 2))
            for row in self.get("/api/export?format=json")
        )

    def check_ledger(self, expected: Counter[Entry]) -> None:
        """Compare every transaction, and the totals on the Home page, with the known answer."""
        found = self.entries()
        expect(found == expected, f"missing: {expected - found}\nunexpected: {found - expected}")
        metrics = self.get("/api/overview")["metrics"]
        spent = -sum(entry[3] * count for entry, count in expected.items() if entry[3] < 0)
        earned = sum(entry[3] * count for entry, count in expected.items() if entry[3] > 0)
        expect(abs(metrics["totalExpenses"] - spent) < 0.005, f"spent {spent}, but shown: {metrics}")
        expect(abs(metrics["totalIncome"] - earned) < 0.005, f"earned {earned}, but shown: {metrics}")

    def content(self) -> dict[str, Any]:
        """Everything a user would miss, from the files of the closed app."""
        tables = {
            "source_files": "file_hash, relative_path, institution, account_name, parse_status",
            "statements": "id, source_file_hash, institution, account_name, account_numbers",
            "raw_transactions": "statement_id, line_number, description, amount, transaction_id",
            "transactions": "transaction_id, source_file_hash, statement_id, institution, account_name, "
            "transaction_date, amount, merchant_normalized, category_normalized",
            "merchant_rules": "id, priority, match_pattern, canonical_merchant, category, source",
            "category_rules": "id, priority, assign_category, source",
            "merchant_overrides": "*",
            "category_overrides": "*",
            "accounts": "*",
            "account_numbers": "*",
        }
        expect(not self.db.with_name(self.db.name + "-wal").exists(), "the app didn't close its database")
        with closing(sqlite3.connect(self.db)) as conn:
            content: dict[str, Any] = {
                table: sorted(conn.execute(f"SELECT {columns} FROM {table}").fetchall(), key=repr)
                for table, columns in tables.items()
            }
        raw = self.db.parent / "raw"
        content["raw"] = {
            path.relative_to(raw).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in raw.rglob("*") if path.is_file()
        }
        return content


# --- Made-up statements and what is in them -------------------------------------


def _day(month: int, day: int) -> date:
    return date(2025, month, day)


def _entries(institution: str, account: str, rows: list[files.Row], sign: int = 1) -> Counter[Entry]:
    return Counter((institution, account, row[0].isoformat(), round(sign * row[2], 2)) for row in rows)


def every_format(folder: Path) -> tuple[list[Path], Counter[Entry]]:
    """One statement of each supported kind, except for Amex."""
    pay = [(_day(1, 3), "EXAMPLE EMPLOYER PAYROLL", 2500.0), (_day(1, 9), "EXAMPLE POWER CO", -81.25)]
    card = [(_day(1, 5), "EXAMPLE GROCER", 20.0), (_day(1, 8), "CORNER BOOKSHOP", 12.5)]
    venture = [(_day(1, 6), "EXAMPLE CAFE", 7.75), (_day(1, 20), "EXAMPLE RAILWAY", 1033.1)]
    student = [(_day(1, 11), "EXAMPLE STATIONER", 9.99)]
    checking = [(_day(1, 12), "Debit Card EXAMPLE BAKERY", -6.4)]
    savings = [(_day(1, 31), "Interest Earned Interest earned", 3.21)]
    cash = [(_day(1, 14), "EXAMPLE REFUND DEPOSIT", 60.0), (_day(1, 15), "EXAMPLE INSURANCE", -44.0)]
    sweep = [(_day(1, 16), "EXAMPLE WATER CO", -31.3)]
    paths = [
        files.chase_checking(folder, "1111", JANUARY, pay),
        files.chase_card(folder, "1234", JANUARY, card),
        files.capital_one(folder, "9000", JANUARY, venture),
        files.deserve(folder, "4321", JANUARY, student),
        files.sofi(folder, "sofi.pdf", JANUARY, checking, savings),
        files.wealthfront_cash(folder, JANUARY, cash),
        files.green_dot(folder, JANUARY, sweep),
    ]
    entries = (
        _entries("chase", "checking", pay) + _entries("chase", "credit", card, -1)
        + _entries("capitalone", "credit", venture, -1) + _entries("deserve", "credit", student, -1)
        + _entries("sofi", "bank", checking) + _entries("sofi", "savings", savings)
        + _entries("wealthfront", "cash", cash) + _entries("wealthfront", "cash_greendot", sweep)
    )
    return paths, entries


def amex_exports(folder: Path) -> tuple[Path, Path, Counter[Entry], Counter[Entry]]:
    """Two exports that share a week with the same purchase twice in it. Returns the entries of both, and the later's."""
    coffees = [(_day(1, 28), "EXAMPLE COFFEE", 4.5)] * 2
    shared = [*coffees, (_day(1, 30), "EXAMPLE THEATRE", 55.0, "T1")]
    earlier = [(_day(1, 10), "EXAMPLE FLORIST", 18.0, "F1"), *shared]
    # The third coffee of that day is new.
    later = [*shared, coffees[0], (_day(2, 14), "EXAMPLE BISTRO", 73.6, "B1")]
    paths = files.amex(folder, "amex-january.csv", earlier), files.amex(folder, "amex-february.csv", later)
    return *paths, _entries("amex", "credit", [earlier[0], *later], -1), _entries("amex", "credit", later, -1)


# --- The steps ------------------------------------------------------------------


def check_pages(app: App, wheel: Path) -> None:
    """Every page, script, style and font comes from the app itself, so it works offline."""
    kinds = Counter()
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            path = name.removeprefix("ledgerlift/ui/")
            if path == name or name.endswith("/"):
                continue
            content = archive.read(name)
            served, media_type = app.fetch("GET", "/" + urllib.parse.quote(path.removesuffix("index.html")))
            expect(served == content, f"{path} is served with other content")
            kinds[Path(path).suffix] += 1
            wanted = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
            expect(media_type == wanted.get(Path(path).suffix, media_type), f"{path} is served as {media_type}")
            if path.endswith((".html", ".css")):
                loaded = re.findall(
                    r"<(?:script|link|img|iframe)\b[^>]*?(?:src|href)=\"((?:https?:)?//[^\"]+)"
                    r"|url\([\"']?((?:https?:)?//[^)\"']+)|@import\s+[\"']((?:https?:)?//[^\"']+)",
                    content.decode(),
                )
                expect(not loaded, f"{path} loads from the network: {loaded}")
    expect(all(kinds[kind] for kind in (".html", ".js", ".css", ".woff2")), kinds)
    step(f"all pages and what they load come from the app itself ({sum(kinds.values())} files)")


def check_imports(app: App, folder: Path) -> Counter[Entry]:
    paths, expected = every_format(folder)
    items = app.add(*paths)
    expect({item["state"] for item in items.values()} == {"ready"}, items)
    app.import_all()
    app.check_ledger(expected)
    step(f"one statement of each PDF format imports, and all {expected.total()} transactions and the totals are right")

    second = files.chase_card(folder, "5678", JANUARY, [(_day(1, 5), "EXAMPLE GROCER", 20.0)])
    corrupt = folder / "corrupt.pdf"
    corrupt.write_bytes(b"%PDF-1.4\nnothing else")
    unbalanced = files.chase_card(
        folder, "1234", FEBRUARY, [(_day(2, 5), "EXAMPLE GROCER", 1.0)], off_by=12.4, name="unbalanced.pdf"
    )
    january, february, amex, later = amex_exports(folder)
    items = app.add(paths[1], corrupt, unbalanced, second, february, january)
    states = {path.name: items[path.name]["state"] for path in (paths[1], corrupt, unbalanced, second, february, january)}
    expect(states == {
        paths[1].name: "duplicate", corrupt.name: "unreadable", unbalanced.name: "unreadable",
        second.name: "needs_account", february.name: "ready", january.name: "ready",
    }, states)
    choice = {"account": {"statement_type": "chase_credit", "name": "Second card"}}
    app.request("PATCH", f"/api/imports/{items[second.name]['id']}", choice)
    preview = app.items()
    expect(preview[second.name]["state"] == "ready", preview[second.name])
    names = (second.name, february.name, january.name)
    promised = {name: preview[name]["counts"] for name in names}
    before = app.entries().total()
    items = app.import_all()
    expect({name: items[name]["counts"] for name in names} == promised, (promised, items))
    expect(app.entries().total() - before == sum(counts["new"] for counts in promised.values()), promised)
    [card] = [a for a in app.get("/api/rules/accounts")["accounts"] if a.get("display_name") == "Second card"]
    others = expected + _entries("chase", card["account"], [(_day(1, 5), "", 20.0)], -1)
    expected = others + amex
    app.check_ledger(expected)
    step("in a mixed batch the good files import as previewed, and the corrupt, unbalanced and repeated ones add nothing")
    step("two cards of one kind stay separate, and purchases in two overlapping exports count once")

    saved = {Path(s["relative_path"]).name: s["file_hash"] for s in app.get("/api/statements")}
    app.request("DELETE", f"/api/statements/{saved[january.name]}")
    app.wait()
    app.check_ledger(others + later)
    app.add(january)
    app.import_all()
    app.check_ledger(expected)
    step("removing the earlier export keeps the shared purchases, and adding it back doubles none")
    return expected


def check_rule(app: App) -> None:
    def spent() -> dict[str, float]:
        return {row["category"]: round(row["amount"], 2) for row in app.get("/api/categories")}

    before = spent()
    expect("Test hobby" not in before, before)
    app.request("POST", "/api/rules/merchants", {
        "id": "bookshop", "priority": 900, "match": {"type": "contains", "pattern": "corner bookshop"},
        "canonical_merchant": "Corner Bookshop", "category": "Test hobby",
    })
    app.wait()
    after = spent()
    expect(after.get("Test hobby") == 12.5, after)
    expect(abs(sum(after.values()) - sum(before.values())) < 0.005, (before, after))
    [cafe] = [row for row in app.get("/api/transactions")["data"] if "EXAMPLE CAFE" in row["description_raw"]]
    app.request("POST", "/api/rules/category-overrides", {
        "id": "cafe", "transaction_id": cafe["transaction_id"], "category": "Test treat",
    })
    app.wait()
    expect(spent().get("Test treat") == 7.75, spent())
    step("a new rule and a change to one transaction update the totals by themselves")


def check_restore(app: App, expected: Counter[Entry]) -> None:
    made = app.request("POST", "/api/backup")
    archive, _ = app.fetch("GET", f"/api/backup?id={made['id']}")
    app.quit()
    before = app.content()
    expect(app.data.is_relative_to(app.work), app.data)
    shutil.rmtree(app.data)
    app.start()
    expect(not app.entries(), "there is still data after deleting it")
    prepared = app.request("POST", "/api/restore", archive)
    app.request("POST", "/api/replace", {"id": prepared["id"]})
    app.wait()
    app.check_ledger(expected)
    app.quit()
    after = app.content()
    different = [name for name in before if before[name] != after[name]]
    expect(not different, f"different after restoring: {different}")
    step("after deleting everything, a backup restores the same transactions, IDs, rules, overrides, links and files")


def check_crash(app: App, folder: Path, expected: Counter[Entry]) -> Counter[Entry]:
    """Kill the app while it imports many files."""
    app.start()
    paths = []
    for number in range(120):
        period = files.month(2010 + number // 12, number % 12 + 1)
        rows = [(period[0].replace(day=2 + n), f"EXAMPLE SHOP {n}", 1.0 + n) for n in range(5)]
        paths.append(files.chase_card(folder, "1234", period, rows))
        expected = expected + _entries("chase", "credit", rows, -1)
    statements = len(app.get("/api/statements"))
    items = app.add(*paths)
    expect(all(items[path.name]["state"] == "ready" for path in paths), "not all files are ready")
    app.request("POST", "/api/imports/start")
    deadline = time.monotonic() + 60
    while not ((job := app.get("/api/status")["job"]) and job["kind"] == "import" and job["done"] >= 5):
        expect(time.monotonic() < deadline, "the import didn't start")
    app.kill()

    app.start()
    saved = len(app.get("/api/statements")) - statements
    expect(0 < saved < len(paths), f"it was killed too early or too late: {saved} of {len(paths)} files were saved")
    waiting = sum(item["state"] == "ready" for item in app.items().values())
    expect(waiting == len(paths) - saved, f"{saved} saved and {waiting} waiting, of {len(paths)}")
    app.import_all()
    expect(len(app.get("/api/statements")) == statements + len(paths), "a file was lost or doubled")
    app.check_ledger(expected)
    step(f"killed during an import with {saved} of {len(paths)} files saved, it goes on without losing or doubling any")
    return expected


def next_release(wheel: Path, folder: Path) -> tuple[Path, str]:
    """The same release with a higher version, and its installers."""
    version = wheel.name.split("-")[1]
    newer = f"{version}.post1"
    folder.mkdir()
    result = folder / wheel.name.replace(version, newer, 1)
    info, new_info = f"ledgerlift-{version}.dist-info/", f"ledgerlift-{newer}.dist-info/"
    records = []
    with zipfile.ZipFile(wheel) as old, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            if name == f"{info}RECORD":
                continue
            content = old.read(name)
            if name == f"{info}METADATA":
                content = content.replace(f"\nVersion: {version}".encode(), f"\nVersion: {newer}".encode(), 1)
            elif name == "ledgerlift/__init__.py":
                content = content.replace(f'"{version}"'.encode(), f'"{newer}"'.encode(), 1)
            name = name.replace(info, new_info, 1)
            new.writestr(name, content)
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
            records.append(f"{name},sha256={digest},{len(content)}")
        new.writestr(f"{new_info}RECORD", "\n".join([*records, f"{new_info}RECORD,,", ""]))
    write_installers(result, newer)
    return result, newer


def check_update(app: App, wheel: Path, expected: Counter[Entry]) -> None:
    app.request("PUT", "/api/settings", {"allowed_addresses": ["my-mac.example.test"]})
    _, newer = next_release(wheel, app.work / "next release")
    app.env["LEDGERLIFT_RELEASE_URL"] = serve_release(app.work / "next release")
    expect("it is running" in " ".join(app.refused_install().split()), "it refused for another reason")
    app.check_ledger(expected)
    app.quit()
    before = app.content()
    app.install()
    expect(app.get("/api/info")["version"] == newer, app.get("/api/info"))
    expect(app.get("/api/settings") == {"allowed_addresses": ["my-mac.example.test"]}, "the settings changed")
    app.check_ledger(expected)
    app.quit()
    expect(app.content() == before, "the data changed")
    step("the installer refuses while the app is open, then updates it in place and keeps all data and settings")


def check_uninstall(app: App) -> None:
    before = app.content()
    if not WINDOWS:  # there the PATH of new windows is in the registry
        found = subprocess.run(
            [app.env["SHELL"], "-lic", "command -v ledgerlift"], env=app.env, cwd=app.work,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True,
        )
        expect(str(app.programs / "ledgerlift") in found.stdout, f"a new shell can't find ledgerlift: {found}")
        step("a new shell finds the ledgerlift command")
    uv = app.programs / ("uv.exe" if WINDOWS else "uv")
    subprocess.run([uv, "tool", "uninstall", "ledgerlift"], env=app.env, cwd=app.work, check=True, capture_output=True)
    expect(not list(app.programs.glob("ledgerlift*")), "the command is still there")
    expect(app.content() == before, "the data changed")
    step("uninstalling removes the program and leaves the data")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("dist", nargs="?", type=Path, default=ROOT / "dist", help="folder of the built release")
    dist = parser.parse_args().dist.resolve()
    [wheel] = dist.glob("ledgerlift-*.whl")
    work = Path(tempfile.mkdtemp(prefix="ledgerlift-check-")).resolve()
    app = App(work, new_computer(work, serve_release(dist)))
    try:
        app.install()
        step("installed without Python, Node.js or uv, and opened the app in the browser")
        check_pages(app, wheel)
        expected = check_imports(app, work / "statements")
        check_rule(app)
        check_restore(app, expected)
        expected = check_crash(app, work / "statements", expected)
        check_update(app, wheel, expected)
        check_uninstall(app)
    except BaseException:
        if app.process is not None:
            print(f"--- What the app printed last\n{app.output()}", file=sys.stderr)
        raise
    finally:
        app.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
