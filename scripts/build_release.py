"""Build the web interface and, unless --ui-only is given, the files of a release.

    python scripts/build_release.py --ui-only   # to run the app from this checkout
    python scripts/build_release.py             # also dist/*.whl and its installers

Needs Node.js and npm. The files it writes contain no data: pages load that from the
running app.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "apps" / "dashboard"
UI = ROOT / "src" / "ledgerlift" / "ui"
DIST = ROOT / "dist"


def _environment() -> dict[str, str]:
    """This environment without anything that could lead a build to someone's ledger."""
    # Blank, not removed: a build tool would fill in a missing variable from a .env file.
    names = {"LEDGERLIFT_DB", "LEDGERLIFT_VAULT", "LEDGERLIFT_HOME"}
    names |= {name for name in os.environ if name.startswith("LEDGERLIFT_")}
    return {**os.environ, **dict.fromkeys(names, ""), "NEXT_TELEMETRY_DISABLED": "1"}


def _run(*command: str, cwd: Path) -> None:
    program = shutil.which(command[0])
    if program is None:
        sys.exit(f"{command[0]} was not found. Install Node.js, which includes npm, and try again.")
    if subprocess.run([program, *command[1:]], cwd=cwd, env=_environment()).returncode:
        sys.exit(f"Stopped because this failed: {' '.join(command)}")


def build_ui() -> None:
    exported = DASHBOARD / "out"
    for generated in (DASHBOARD / ".next", exported):  # leftovers can break or enter the build
        shutil.rmtree(generated, ignore_errors=True)
    _run("npm", "ci", "--no-audit", "--no-fund", cwd=DASHBOARD)
    _run("npm", "run", "build", cwd=DASHBOARD)
    shutil.rmtree(UI, ignore_errors=True)
    shutil.copytree(exported, UI)
    print(f"Built the web interface in {UI.relative_to(ROOT)}")


def write_installers(wheel: Path, version: str) -> list[Path]:
    """Write the install scripts for exactly this wheel next to it."""
    installers = []
    for name in ("install.sh", "install.ps1"):
        script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        for placeholder, value in {
            "@TAG@": f"v{version}",
            "@WHEEL@": wheel.name,
            "@SHA256@": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        }.items():
            script = script.replace(placeholder, value)
        installer = wheel.with_name(name)
        installer.write_text(script, encoding="utf-8", newline="\n")
        installers.append(installer)
    return installers


def build_release() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    wheel = DIST / f"ledgerlift-{version}-py3-none-any.whl"
    wheel.unlink(missing_ok=True)
    _run(sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(DIST), str(ROOT), cwd=ROOT)
    with zipfile.ZipFile(wheel) as archive:
        missing = {"ledgerlift/ui/index.html", "ledgerlift/schema.sql"} - set(archive.namelist())
    if missing:
        sys.exit(f"{wheel.name} is incomplete. Missing: {', '.join(sorted(missing))}")

    files = "\n".join(f"  {path}" for path in (wheel, *write_installers(wheel, version)))
    print(f"\nAttach these files to a GitHub release with the tag v{version}:\n{files}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--ui-only", action="store_true", help="only build the web interface")
    options = parser.parse_args()
    build_ui()
    if not options.ui_only:
        build_release()
