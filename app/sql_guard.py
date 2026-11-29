"""Guardrails for model-written SQL (specs/agent_spec.md, "Guardrails" 1-6).

Pure functions plus a read-only SQLite connection. No API calls, so every rule can be
tested directly (evals/run_guard_evals.py).
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

# Authorizer actions a read-only SELECT needs. Everything else is denied (guardrail 3).
_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),
}
_FIRST_WORD = re.compile(r"^\s*([A-Za-z]+)")


class GuardError(Exception):
    """SQL rejected by a guardrail. Never retried. `rule` names the guardrail."""

    def __init__(self, rule: str, detail: str):
        super().__init__(f"Rejected by guardrail '{rule}': {detail}")
        self.rule = rule


class SqlExecutionError(Exception):
    """SQL passed the guardrails but SQLite could not run it (guardrail 6). May be retried."""


@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[tuple]
    truncated: bool


def _scan(sql: str) -> tuple[str, list[int]]:
    """Return (sql with comments blanked out, positions of ';' outside literals and comments).

    Handles '...' strings (with '' escapes), "..." / `...` / [...] identifiers,
    -- line comments and /* */ block comments.
    """
    out: list[str] = []
    semis: list[int] = []
    i, n = 0, len(sql)
    closers = {"'": "'", '"': '"', "`": "`", "[": "]"}
    while i < n:
        c = sql[i]
        if c in closers:
            close = closers[c]
            j = i + 1
            while j < n:
                if sql[j] == close:
                    if close in "'\"`" and j + 1 < n and sql[j + 1] == close:  # doubled quote escape
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1])
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j == -1 else j
            out.append(" ")
            i = j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append(" ")
            i = j
        else:
            if c == ";":
                semis.append(len("".join(out)))
            out.append(c)
            i += 1
    return "".join(out), semis


def check_sql(sql: str) -> str:
    """Guardrails 1 and 2. Return the cleaned statement (comments removed, no trailing ';').

    Raises GuardError if the SQL is empty, has more than one statement or is not a SELECT/WITH.
    """
    if not sql or not sql.strip():
        raise GuardError("single-statement", "the SQL is empty")
    cleaned, _ = _scan(sql)
    cleaned = cleaned.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    _, semis = _scan(cleaned)
    if semis:
        raise GuardError("single-statement", "only one SQL statement is allowed (found ';' "
                                             "separating statements)")
    m = _FIRST_WORD.match(cleaned)
    first = m.group(1).upper() if m else ""
    if first not in {"SELECT", "WITH"}:
        raise GuardError("select-only", f"the statement must start with SELECT or WITH, not "
                                        f"{first or repr(cleaned[:20])}")
    return cleaned


def _authorizer(action, *_args) -> int:
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def open_readonly(db_path: Path, guarded: bool = True) -> sqlite3.Connection:
    """Guardrail 3: open the DB read-only (URI mode=ro + query_only), with the authorizer when
    `guarded`. Unguarded connections are only for our own code (reading the schema)."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path} (run python -m app.clean)")
    con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    con.execute("PRAGMA query_only = ON")
    if guarded:
        con.set_authorizer(_authorizer)
    return con


def run_query(con: sqlite3.Connection, sql: str, max_rows: int, timeout_s: float) -> QueryResult:
    """Guardrails 1-6: check the SQL, run it under a time limit, fetch at most max_rows (+1 to
    detect truncation). Raises GuardError or SqlExecutionError with a clear message."""
    cleaned = check_sql(sql)
    deadline = time.monotonic() + timeout_s
    timed_out = False

    def progress() -> int:
        nonlocal timed_out
        if time.monotonic() > deadline:
            timed_out = True
            return 1  # non-zero aborts the query
        return 0

    con.set_progress_handler(progress, 10_000)
    try:
        cur = con.execute(cleaned)
        rows = cur.fetchmany(max_rows + 1)
        columns = [d[0] for d in cur.description or []]
    except sqlite3.Error as exc:
        msg = str(exc)
        if timed_out:
            raise GuardError("time-limit", f"query ran longer than {timeout_s:g} s and was "
                                           "stopped") from exc
        if "not authorized" in msg or "readonly" in msg or "read-only" in msg:
            raise GuardError("read-only", f"the query tried a non-read action ({msg})") from exc
        if "one statement at a time" in msg:
            raise GuardError("single-statement", msg) from exc
        raise SqlExecutionError(f"SQL error: {msg}") from exc
    finally:
        con.set_progress_handler(None, 0)
    truncated = len(rows) > max_rows
    return QueryResult(sql=cleaned, columns=columns, rows=rows[:max_rows], truncated=truncated)
