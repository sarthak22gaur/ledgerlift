"""Run the TypeScript data layer over made-up databases and save what it returns."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from tests.parity.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = Path(__file__).parent / "expected"


def record(name: str, folder: Path) -> None:
    scenario = SCENARIOS[name]
    db = folder / f"{name}.synthetic.sqlite"
    calls, results = folder / f"{name}.calls.json", folder / f"{name}.results.json"
    scenario.build(db)
    calls.write_text(json.dumps(scenario.calls()), encoding="utf-8")
    # Start from an environment that can't point at a real ledger.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LEDGERLIFT_", "LIBSQL_", "APP_"))}
    env |= {"LEDGERLIFT_DB": str(db), "PARITY_CALLS": str(calls), "PARITY_RESULTS": str(results)}
    subprocess.run(
        ["npx", "vitest", "run", "--config", "parity/vitest.config.ts"],
        cwd=ROOT / "apps" / "dashboard", env=env, check=True,
    )
    recorded = json.loads(results.read_text(encoding="utf-8"))
    lines = [json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in recorded["results"]]
    head = json.dumps(
        {"columns": recorded["columns"], "rows": recorded["rows"]}, ensure_ascii=False, separators=(",", ":")
    )
    # One call per line keeps later diffs readable.
    text = head[:-1] + ',\n"results":[\n' + ",\n".join(lines) + "\n]}\n"
    (EXPECTED / f"{name}.json").write_text(text, encoding="utf-8")


def main() -> None:
    EXPECTED.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ledgerlift-parity-") as folder:
        for name in SCENARIOS:
            record(name, Path(folder))


if __name__ == "__main__":
    main()
