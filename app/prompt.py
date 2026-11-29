"""Prompts for the NL-to-SQL agent (specs/agent_spec.md, "Prompt").

The schema is read from the database and the metric definitions from
specs/clean_invoices_spec.md at runtime, so neither can drift from the source.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

TABLES = ("invoices", "accounts")

# Structured output for call 1 (specs/agent_spec.md, "Model and API").
SQL_SCHEMA = {
    "type": "object",
    "properties": {
        "answerable": {"type": "boolean"},
        "sql": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["answerable", "sql", "reason"],
    "additionalProperties": False,
}

COLUMN_NOTES = """\
- `invoices` has one row per invoice. `accounts` has one row per account_id, built from that
  account's latest invoice (current_mrr_usd = mrr_usd, or 0 if churned).
- Dates are TEXT in YYYY-MM-DD form. Use `invoice_year` (INTEGER) for year filters.
- Booleans (churned, is_revenue, email_valid, amount_matches_pricing, *_ambiguous) are INTEGER 0/1.
- Category values are lower case: status (paid, pending, failed, void, refunded),
  plan (starter, pro, enterprise), billing_cycle (monthly, annual),
  payment_method (credit_card, ach, wire, invoice, or NULL). region is upper case
  (NA, EMEA, APAC, LATAM). currency is upper case (USD, EUR, GBP).
- `amount_usd` is already converted to USD. Refunded invoices have negative amount_usd."""


class PromptError(Exception):
    """The schema or the metric definitions could not be loaded."""


def schema_text(con: sqlite3.Connection) -> str:
    """Describe each table as `name(column TYPE, ...)` from PRAGMA table_info."""
    lines = []
    for table in TABLES:
        cols = con.execute(f"PRAGMA table_info({table})").fetchall()
        if not cols:
            raise PromptError(f"Table '{table}' not found in the database (run python -m app.clean)")
        lines.append(f"{table}(" + ", ".join(f"{c[1]} {c[2]}" for c in cols) + ")")
    return "\n".join(lines)


def _unescape_md(text: str) -> str:
    """Undo the escaping the spec editor writes (\\_, \\-, \\#, &#x20;)."""
    text = text.replace("&#x20;", " ")
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!~|>$])", r"\1", text)


def metric_definitions(spec_path: Path) -> str:
    """Return the '## Metric definitions' section of the cleaning spec, verbatim but unescaped."""
    if not spec_path.exists():
        raise PromptError(f"Metrics spec not found: {spec_path}")
    text = _unescape_md(spec_path.read_text(encoding="utf-8"))
    m = re.search(r"^##\s+Metric definitions\s*$(.*?)(?=^##\s|\Z)", text, flags=re.M | re.S)
    if not m or not m.group(1).strip():
        raise PromptError(f"No '## Metric definitions' section in {spec_path}")
    lines = [ln.rstrip() for ln in m.group(1).strip().splitlines() if ln.strip()]
    return "\n".join(lines)


def sql_system_prompt(schema: str, metrics: str) -> str:
    """System prompt for call 1: write one SQLite SELECT for the question."""
    return f"""You write one SQLite query that answers a finance question about CloudNova's \
invoice data. Return JSON matching the given schema.

## Tables
{schema}

## Column notes
{COLUMN_NOTES}

## Metric definitions (use these exactly when the question names one of these metrics)
{metrics}

## Rules
- Use only the tables and columns listed above.
- Write exactly one statement. It must start with SELECT or WITH. Never modify data.
- Round money to 2 decimal places. Give columns short, readable aliases.
- Return the rows a reader needs to see the answer (e.g. every group when comparing groups).
- If the question needs data that is not in these tables, set answerable to false, leave sql
  empty and explain why in reason. Do not guess.
- Otherwise set answerable to true and use reason for any assumption you made (or leave it empty)."""


def answer_system_prompt(metrics: str) -> str:
    """System prompt for call 2: one-line answer from the result table."""
    return f"""You answer a finance question in exactly one line of plain text, using only the \
result table you are given.

- Use only numbers that appear in the result table. Do not compute new numbers.
- Format money as USD with thousands separators.
- If a metric definition below carries a scope note that applies to the question (for example
  that exposed $ includes future-dated invoices), say so briefly in the same line.
- If the result is marked truncated, say the table was cut off.
- No markdown, no preamble.

## Metric definitions
{metrics}"""


def answer_user_message(question: str, sql: str, columns: list[str], rows: list[tuple],
                        truncated: bool) -> str:
    """User message for call 2: question, SQL and the result as tab-separated text."""
    table = "\t".join(columns) + "\n" + "\n".join("\t".join("NULL" if v is None else str(v)
                                                            for v in r) for r in rows)
    note = " (truncated)" if truncated else ""
    return f"Question: {question}\n\nSQL:\n{sql}\n\nResult{note}:\n{table}"
