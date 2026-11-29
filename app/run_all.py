"""One entry point: clean the data, run all three eval suites, print a one-screen summary.

Run from the repo root:
    python -m app.run_all

Steps (each runs as its own process, exactly as you would run it by hand):
    1. python -m app.clean                  cleaning pipeline -> data/clean/*
    2. python -m evals.run_cleaning_evals   cleaning rule evals
    3. python -m evals.run_guard_evals      SQL guardrail evals (no API)
    4. python -m evals.run_agent_evals      agent evals (offline always; llm only with a key)

A step fails when its exit code is non-zero. The eval suites exit non-zero only for
unexpected outcomes: FAIL, ERROR or XPASS. XFAIL (expected fail) and SKIP (llm mode without
a key) do not fail the run. If cleaning fails, the evals are not run because they need
its output. Full output of every step is saved in data/clean/run_all/<step>.log.

Exit code: 0 if every step passed, 1 otherwise.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.clean import DEFAULT_CONFIG, REPO_ROOT, load_config, resolve

STEPS = [
    ("clean", "app.clean", "cleaning pipeline"),
    ("cleaning_evals", "evals.run_cleaning_evals", "cleaning rule evals"),
    ("guard_evals", "evals.run_guard_evals", "SQL guardrail evals"),
    ("agent_evals", "evals.run_agent_evals", "agent evals"),
]
TAIL_LINES = 15


@dataclass
class StepResult:
    key: str
    label: str
    code: int
    seconds: float
    output: str
    log: Path


def run_step(key: str, module: str, label: str, log_dir: Path) -> StepResult:
    """Run `python -m <module>` from the repo root and save its combined output."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    start = time.monotonic()
    proc = subprocess.run([sys.executable, "-m", module], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = (proc.stdout or "") + (proc.stderr or "")
    log = log_dir / f"{key}.log"
    log.write_text(output, encoding="utf-8")
    return StepResult(key, label, proc.returncode, time.monotonic() - start, output, log)


def last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1] if lines else "(no output)"


def clean_summary(cfg: dict) -> str:
    """Headline counts from the cleaning report written by step 1."""
    report = json.loads(resolve(cfg["paths"]["report_json"]).read_text(encoding="utf-8"))
    return (f"rows {report['rows_in']} -> {report['rows_out']}, "
            f"dupes dropped {report['exact_duplicates_dropped']} exact + "
            f"{report['conflicting_duplicates_dropped']} conflicting, "
            f"ambiguous dates {report['invoice_date_ambiguous']}, "
            f"future-dated {report['invoice_date_in_future']}, "
            f"unmapped {'none' if not report['unmapped_values'] else 'SOME'}")


def step_summary(r: StepResult, cfg: dict) -> str:
    if r.code != 0:
        return last_line(r.output)
    if r.key == "clean":
        try:
            return clean_summary(cfg)
        except (OSError, KeyError, json.JSONDecodeError) as exc:
            return f"ran, but the report could not be read ({exc})"
    return last_line(r.output)


def main() -> int:
    cfg = load_config(DEFAULT_CONFIG)
    log_dir = resolve(cfg["paths"]["clean_csv"]).parent / "run_all"
    log_dir.mkdir(parents=True, exist_ok=True)

    results: list[StepResult] = []
    for key, module, label in STEPS:
        print(f"running {label} ...", flush=True)
        r = run_step(key, module, label, log_dir)
        results.append(r)
        if key == "clean" and r.code != 0:
            break                                   # evals need the cleaned DB

    ran = {r.key for r in results}
    width = max(len(label) for _, _, label in STEPS)
    print("\n" + "=" * 78)
    print("CLOUDNOVA RUN-ALL SUMMARY")
    print("=" * 78)
    for key, _, label in STEPS:
        if key not in ran:
            print(f"{'SKIP':4}  {label:<{width}}  not run (cleaning failed)")
            continue
        r = next(x for x in results if x.key == key)
        status = "OK" if r.code == 0 else "FAIL"
        print(f"{status:4}  {label:<{width}}  {r.seconds:5.1f}s  {step_summary(r, cfg)}")
    print("=" * 78)

    failed = [r for r in results if r.code != 0] + [None] * (len(STEPS) - len(results))
    if not any(failed):
        print(f"ALL OK. Expected fails (XFAIL) and llm skips without a key are not failures.\n"
              f"Logs: {log_dir}")
        return 0
    for r in (x for x in failed if x is not None):
        print(f"\n--- {r.label} failed (exit {r.code}); last {TAIL_LINES} lines, full log {r.log}:")
        print("\n".join(r.output.rstrip().splitlines()[-TAIL_LINES:]))
    print("\nRUN FAILED.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
