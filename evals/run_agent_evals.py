"""Agent evals: the six stakeholder questions plus one expected-fail case.

Implements specs/agent_spec.md, "Evals". For each case in evals/agent_cases.yaml:
  - ground truth = expected_sql run (through the same guardrails) on data/clean/cloudnova.db
  - the agent (app.ask) answers the question; its result table is compared with the truth

Run from the repo root:
    python -m evals.run_agent_evals             # calls the API: about 2 calls per case
    python -m evals.run_agent_evals --only Q1 Q3
    python -m evals.run_agent_evals --dry-run   # ground truth only, no API calls

Statuses: PASS, FAIL, ERROR (agent raised), XFAIL (expected fail, failed), XPASS (expected
fail, passed - look at it). Exit code is 0 only when there is no FAIL, ERROR or XPASS.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from app.ask import AskResult, SetupError, ask, build_context, load_agent_config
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

def load_cases(only: list[str] | None) -> list[dict]:
    cases = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))["cases"]
    if only:
        wanted = {c.upper() for c in only}
        cases = [c for c in cases if c["id"].upper() in wanted]
        if not cases:
            raise SystemExit(f"No cases match {only}")
    return cases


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    parser.add_argument("--dry-run", action="store_true",
                        help="run the expected SQL only (no API calls)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)

    self_test()
    cases = load_cases(args.only)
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

    try:
        ctx = build_context(args.config)
    except SetupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    counts: dict[str, int] = {}
    tokens_in = tokens_out = 0
    for c in cases:
        truth, xfail = truths[c["id"]], c.get("expected_fail")
        result: AskResult | None = None
        try:
            result = ask(ctx, c["question"])
            passed, why = compare(truth.rows, result.rows, bool(c.get("ordered")))
            status = ("XPASS" if passed else "XFAIL") if xfail else ("PASS" if passed else "FAIL")
        except Exception as exc:  # noqa: BLE001 - every case must report, not crash the run
            why = f"{type(exc).__name__}: {exc}"
            status = "XFAIL" if xfail else "ERROR"
        counts[status] = counts.get(status, 0) + 1
        print(f"{status:5}  {c['id']}: {c['question']}")
        print(f"       {why}")
        if xfail:
            print(f"       expected-fail reason: {' '.join(str(xfail).split())}")
        if result is not None:
            tokens_in, tokens_out = tokens_in + result.input_tokens, tokens_out + result.output_tokens
            print("       agent SQL: " + " ".join(result.sql.split()))
            print(f"       answer: {result.answer}")
            if result.sql_errors:
                print(f"       SQL errors before the fix: {result.sql_errors}")

    print("\n" + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
          + f"  |  tokens in {tokens_in:,}, out {tokens_out:,}  |  model {agent_cfg['model']}")
    bad = sum(counts.get(s, 0) for s in ("FAIL", "ERROR", "XPASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
