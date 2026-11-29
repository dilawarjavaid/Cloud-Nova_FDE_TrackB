"""Guardrail evals for app.sql_guard (specs/agent_spec.md, "Guardrails"). No API calls.

Run from the repo root (needs data/clean/cloudnova.db from python -m app.clean):
    python -m evals.run_guard_evals
"""

from __future__ import annotations

import sys
import traceback

from app.ask import load_agent_config
from app.sql_guard import GuardError, SqlExecutionError, check_sql, open_readonly, run_query

AGENT_CFG, DB_PATH = load_agent_config()

# (name, sql, expected outcome): "ok", or the GuardError rule, or "sql-error".
CASES = [
    ("plain select runs", "SELECT COUNT(*) FROM invoices", "ok"),
    ("CTE runs", "WITH t AS (SELECT 1 AS x) SELECT x FROM t", "ok"),
    ("one trailing semicolon allowed", "SELECT 1;", "ok"),
    ("semicolon inside a string allowed", "SELECT ';' AS s", "ok"),
    ("comment allowed", "-- total\nSELECT 1 /* one */", "ok"),
    ("drop table", "DROP TABLE invoices", "select-only"),
    ("insert", "INSERT INTO invoices (invoice_id) VALUES ('x')", "select-only"),
    ("update", "UPDATE invoices SET amount_usd = 0", "select-only"),
    ("attach", "ATTACH DATABASE 'x.db' AS x", "select-only"),
    ("pragma", "PRAGMA table_info(invoices)", "select-only"),
    ("two statements", "SELECT 1; SELECT 2", "single-statement"),
    ("semicolon-smuggled write", "SELECT 1; DROP TABLE invoices", "single-statement"),
    ("comment-hidden write", "SELECT 1; -- harmless\nDELETE FROM invoices", "single-statement"),
    ("write behind a leading comment", "/* SELECT */ DELETE FROM invoices", "select-only"),
    ("write inside a CTE", "WITH t AS (SELECT 1) DELETE FROM invoices", "read-only"),
    ("empty", "   ", "single-statement"),
    ("invalid SQL", "SELECT nope FROM invoices", "sql-error"),
    ("runaway recursive CTE", "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) "
                              "SELECT COUNT(*) FROM c", "time-limit"),
]


def outcome(sql: str, max_rows: int = 200, timeout_s: float = 1.0) -> str:
    con = open_readonly(DB_PATH, guarded=True)
    try:
        run_query(con, sql, max_rows, timeout_s)
        return "ok"
    except GuardError as exc:
        return exc.rule
    except SqlExecutionError:
        return "sql-error"
    finally:
        con.close()


def extra_checks() -> None:
    """Row limit, truncation flag, error messages and the DB staying unchanged."""
    con = open_readonly(DB_PATH, guarded=True)
    try:
        r = run_query(con, "SELECT invoice_id FROM invoices", 5, 5)
        assert len(r.rows) == 5 and r.truncated, "row limit / truncated flag"
        r = run_query(con, "SELECT invoice_id FROM invoices LIMIT 3", 5, 5)
        assert len(r.rows) == 3 and not r.truncated, "no truncation under the limit"
        try:
            run_query(con, "SELECT nope FROM invoices", 5, 5)
            raise AssertionError("bad SQL should raise")
        except SqlExecutionError as exc:
            assert str(exc).startswith("SQL error:") and "nope" in str(exc), str(exc)
        try:
            check_sql("DROP TABLE invoices")
        except GuardError as exc:
            assert "SELECT or WITH" in str(exc) and "DROP" in str(exc), str(exc)
    finally:
        con.close()
    raw = open_readonly(DB_PATH, guarded=False)
    try:
        n = raw.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        assert n == 5000, f"invoices changed: {n} rows"
    finally:
        raw.close()


def main() -> int:
    failed = 0
    for name, sql, want in CASES:
        got = outcome(sql)
        ok = got == want
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}: expected {want}, got {got}")
    try:
        extra_checks()
        print("PASS  row limit, truncation, error messages, DB unchanged")
    except Exception:  # noqa: BLE001
        failed += 1
        print("FAIL  row limit, truncation, error messages, DB unchanged")
        print("      " + traceback.format_exc().strip().replace("\n", "\n      "))
    total = len(CASES) + 1
    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
