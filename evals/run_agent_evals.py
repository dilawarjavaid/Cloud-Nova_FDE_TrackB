"""Agent evals: the six stakeholder questions plus one expected-fail case, in two modes.

Implements specs/agent_spec.md, "Evals". For each case in evals/agent_cases.yaml:
  - ground truth = expected_sql run (through the same guardrails) on data/clean/cloudnova.db
  - the agent (app.ask) answers the question; its result table is compared with the truth

Modes:
  - offline: always runs, no key and no API calls. Also checks that questions in
    `offline_must_refuse` are refused rather than guessed.
  - llm: runs only when ANTHROPIC_API_KEY is set (about 2 API calls per case);
    otherwise every LLM case is reported as SKIP with the reason.

Run from the repo root:
    python -m evals.run_agent_evals                 # offline, plus llm if a key is set
    python -m evals.run_agent_evals --mode offline
    python -m evals.run_agent_evals --only Q1 Q3
    python -m evals.run_agent_evals --dry-run       # ground truth only

Statuses: PASS, FAIL, ERROR (agent raised), XFAIL (expected fail, failed), XPASS (expected
fail, passed - look at it), SKIP. Exit code is 0 only when there is no FAIL, ERROR or XPASS.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from app.ask import (AgentContext, AskResult, SetupError, UnanswerableError, api_key, ask,
                     build_context, load_agent_config)
from app.clean import DEFAULT_CONFIG
from app.sql_guard import QueryResult, open_readonly, run_query

CASES_FILE = Path(__file__).with_name("agent_cases.yaml")
TOLERANCE = 0.01


# ---------------------------------------------------------------- comparison (pure)

def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _decimals(x: float) -> int:
    s = repr(float(x))
    return 0 if "e" in s or s.endswith(".0") else len(s.split(".")[1])


def cell_match(expected, actual) -> bool:
    """Numbers: within TOLERANCE, or equal once the agent value is rounded to the expected
    value's decimals. Text: equal ignoring case and surrounding spaces. NULL only matches NULL."""
    if expected is None or actual is None:
        return expected is None and actual is None
    if _is_number(expected):
        if isinstance(actual, str):
            try:
                actual = float(actual.replace(",", ""))
            except ValueError:
                return False
        if not _is_number(actual):
            return False
        return (abs(expected - actual) <= TOLERANCE
                or round(actual, _decimals(expected)) == round(expected, _decimals(expected)))
    return str(expected).strip().lower() == str(actual).strip().lower()


def row_match(expected_row: tuple, actual_row: tuple) -> bool:
    """Every expected value appears in the agent row (column order ignored, extras allowed)."""
    unused = list(actual_row)
    for e in expected_row:
        hit = next((i for i, a in enumerate(unused) if cell_match(e, a)), None)
        if hit is None:
            return False
        unused.pop(hit)
    return True


def compare(expected_rows: list[tuple], actual_rows: list[tuple], ordered: bool) -> tuple[bool, str]:
    """Compare result tables per specs/agent_spec.md. Returns (passed, reason)."""
    if len(expected_rows) != len(actual_rows):
        return False, f"expected {len(expected_rows)} rows, agent returned {len(actual_rows)}"
    if ordered:
        for i, (e, a) in enumerate(zip(expected_rows, actual_rows), 1):
            if not row_match(e, a):
                return False, f"row {i} differs: expected {e}, agent {a}"
        return True, "match"
    unused = list(actual_rows)
    for e in expected_rows:
        hit = next((i for i, a in enumerate(unused) if row_match(e, a)), None)
        if hit is None:
            return False, f"expected row {e} not found in agent result"
        unused.pop(hit)
    return True, "match"


# ---------------------------------------------------------------- runner

def load_cases(only: list[str] | None) -> tuple[list[dict], list[dict]]:
    """Return (cases, offline_must_refuse), filtered by --only ids."""
    data = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
    cases, refuse = data["cases"], data.get("offline_must_refuse", [])
    if only:
        wanted = {c.upper() for c in only}
        cases = [c for c in cases if c["id"].upper() in wanted]
        refuse = [c for c in refuse if c["id"].upper() in wanted]
        if not cases and not refuse:
            raise SystemExit(f"No cases match {only}")
    return cases, refuse


def ground_truth(case: dict, db_path: Path, agent_cfg: dict) -> QueryResult:
    con = open_readonly(db_path, guarded=True)
    try:
        return run_query(con, case["expected_sql"], agent_cfg["max_rows"],
                         agent_cfg["query_timeout_s"])
    finally:
        con.close()


def self_test() -> None:
    """Sanity checks for compare() so a broken comparator can't report false passes."""
    assert compare([(1, 2.5)], [(2.5, 1)], ordered=False)[0]             # column order ignored
    assert compare([("APAC", 6147.3)], [("apac", 6147.297, 753)], True)[0]  # rounding, extras
    assert compare([(21.9,)], [(21.923,)], True)[0]                       # unrounded agent value
    assert not compare([(40,)], [(753,)], True)[0]
    assert not compare([(1,), (2,)], [(2,), (1,)], ordered=True)[0]
    assert compare([(1,), (2,)], [(2,), (1,)], ordered=False)[0]
    assert not compare([(1,)], [(1,), (2,)], ordered=False)[0]           # row count
    assert not compare([(None,)], [(0,)], True)[0]


def run_case(ctx: AgentContext, case: dict, truth: QueryResult, tally: dict) -> None:
    """Run one stakeholder case in ctx.mode, print it and count its status."""
    xfail = case.get("expected_fail")
    result: AskResult | None = None
    try:
        result = ask(ctx, case["question"])
        passed, why = compare(truth.rows, result.rows, bool(case.get("ordered")))
        status = ("XPASS" if passed else "XFAIL") if xfail else ("PASS" if passed else "FAIL")
    except Exception as exc:  # noqa: BLE001 - every case must report, not crash the run
        why = f"{type(exc).__name__}: {exc}"
        status = "XFAIL" if xfail else "ERROR"
    tally[status] = tally.get(status, 0) + 1
    print(f"{status:5}  [{ctx.mode}] {case['id']}: {case['question']}")
    print(f"       {why}")
    if xfail:
        print(f"       expected-fail reason: {' '.join(str(xfail).split())}")
    if result is not None:
        tally["tokens_in"] = tally.get("tokens_in", 0) + result.input_tokens
        tally["tokens_out"] = tally.get("tokens_out", 0) + result.output_tokens
        if result.template:
            print(f"       offline mode: template {result.template}")
        print("       agent SQL: " + " ".join(result.sql.split()))
        print(f"       answer: {result.answer}")
        if result.sql_errors:
            print(f"       SQL errors before the fix: {result.sql_errors}")


def run_must_refuse(ctx: AgentContext, case: dict, tally: dict) -> None:
    """Offline mode must refuse this question (never guess)."""
    try:
        result = ask(ctx, case["question"])
        status, why = "FAIL", f"answered with template {result.template} instead of refusing"
    except UnanswerableError as exc:
        status, why = "PASS", f"refused: {exc}"
    except Exception as exc:  # noqa: BLE001
        status, why = "ERROR", f"{type(exc).__name__}: {exc}"
    tally[status] = tally.get(status, 0) + 1
    print(f"{status:5}  [offline] {case['id']} must refuse: {case['question']}")
    print(f"       {why}")
    print(f"       why it must refuse: {case['why']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    parser.add_argument("--mode", choices=["both", "offline", "llm"], default="both",
                        help="which mode(s) to run (llm is skipped without a key)")
    parser.add_argument("--dry-run", action="store_true",
                        help="run the expected SQL only (no agent, no API calls)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)

    self_test()
    cases, must_refuse = load_cases(args.only)
    agent_cfg, db_path = load_agent_config(args.config)
    truths = {c["id"]: ground_truth(c, db_path, agent_cfg) for c in cases}

    if args.dry_run:
        for c in cases:
            t = truths[c["id"]]
            tag = " [expected fail]" if c.get("expected_fail") else ""
            print(f"{c['id']}{tag}: {c['question']}\n  columns: {t.columns}")
            for r in t.rows:
                print(f"    {r}")
        print(f"\nDry run: {len(cases)} cases, ground truth only, no API calls.")
        return 0

    tally: dict = {}
    modes = ["offline", "llm"] if args.mode == "both" else [args.mode]
    for mode in modes:
        print(f"\n=== {mode} mode ===")
        if mode == "llm" and not api_key():
            reason = "ANTHROPIC_API_KEY is not set in .env, so the LLM path can't be tested"
            for c in cases:
                print(f"SKIP   [llm] {c['id']}: {c['question']}\n       {reason}")
            tally["SKIP"] = tally.get("SKIP", 0) + len(cases)
            continue
        try:
            ctx = build_context(args.config, mode=mode)
        except SetupError as exc:
            print(f"ERROR  [{mode}] could not start: {exc}")
            tally["ERROR"] = tally.get("ERROR", 0) + 1
            continue
        for c in cases:
            run_case(ctx, c, truths[c["id"]], tally)
        if mode == "offline":
            for c in must_refuse:
                run_must_refuse(ctx, c, tally)

    statuses = {k: v for k, v in tally.items() if not k.startswith("tokens")}
    print("\n" + ", ".join(f"{k} {v}" for k, v in sorted(statuses.items()))
          + f"  |  API tokens in {tally.get('tokens_in', 0):,}, out {tally.get('tokens_out', 0):,}"
          + (f"  |  model {agent_cfg['model']}" if "llm" in modes and api_key() else ""))
    bad = sum(tally.get(s, 0) for s in ("FAIL", "ERROR", "XPASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
