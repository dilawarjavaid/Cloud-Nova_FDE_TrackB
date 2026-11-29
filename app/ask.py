"""Answer a plain-English finance question with one read-only SQL query.

Implements specs/agent_spec.md. Two fixed API calls driven by this code:
  1. question -> SQL (structured output), checked by app.sql_guard and run read-only
  2. question + SQL + result table -> one-line answer

Run from the repo root:
    python -m app.ask "What was our total recognized revenue in USD for paid invoices in 2024?"

Exit codes: 0 answered, 1 setup/API error, 2 SQL rejected or failed, 3 unanswerable or refused.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import anthropic
from dotenv import load_dotenv

from app.clean import DEFAULT_CONFIG, REPO_ROOT, CleaningError, load_config, resolve
from app.prompt import (SQL_SCHEMA, PromptError, answer_system_prompt, answer_user_message,
                        metric_definitions, schema_text, sql_system_prompt)
from app.sql_guard import GuardError, QueryResult, SqlExecutionError, open_readonly, run_query

ALLOWED_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")   # specs/agent_spec.md, Model and API
ALLOWED_EFFORT = ("low", "medium", "high", "xhigh", "max")
AGENT_KEYS = ("model", "effort", "max_tokens", "max_rows", "query_timeout_s", "max_sql_retries",
              "metrics_spec")
EXIT_OK, EXIT_SETUP, EXIT_SQL, EXIT_UNANSWERED = 0, 1, 2, 3


class SetupError(Exception):
    """Missing key, DB or config, or the API call could not complete (exit 1)."""


class UnanswerableError(Exception):
    """The model said the schema can't answer the question (exit 3)."""


class RefusalError(Exception):
    """The model declined the request (stop_reason == 'refusal', exit 3)."""


@dataclass
class AgentContext:
    client: anthropic.Anthropic
    cfg: dict
    db_path: Path
    sql_system: str
    answer_system: str


@dataclass
class AskResult:
    question: str
    sql: str
    columns: list[str]
    rows: list[tuple]
    truncated: bool
    answer: str
    reason: str = ""
    attempts: int = 1
    input_tokens: int = 0
    output_tokens: int = 0
    sql_errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- setup

def load_agent_config(config_path: Path = DEFAULT_CONFIG) -> tuple[dict, Path]:
    """Read the `agent:` block and the DB path from settings.yaml and validate them."""
    try:
        cfg = load_config(config_path)
    except CleaningError as exc:
        raise SetupError(str(exc)) from exc
    agent = cfg.get("agent")
    if not isinstance(agent, dict):
        raise SetupError("config/settings.yaml has no 'agent:' block")
    missing = [k for k in AGENT_KEYS if k not in agent]
    if missing:
        raise SetupError(f"agent config is missing keys: {missing}")
    if agent["model"] not in ALLOWED_MODELS:
        raise SetupError(f"agent.model must be one of {ALLOWED_MODELS}, not {agent['model']!r}")
    if agent["effort"] not in ALLOWED_EFFORT:
        raise SetupError(f"agent.effort must be one of {ALLOWED_EFFORT}, not {agent['effort']!r}")
    agent["metrics_spec"] = resolve(agent["metrics_spec"])
    return agent, resolve(cfg["paths"]["sqlite_db"])


def make_client() -> anthropic.Anthropic:
    """Build the client from ANTHROPIC_API_KEY in .env. The key is never printed or logged."""
    load_dotenv(REPO_ROOT / ".env")
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise SetupError("ANTHROPIC_API_KEY is not set in .env (see .env.example)")
    return anthropic.Anthropic(api_key=key)


def build_context(config_path: Path = DEFAULT_CONFIG,
                  client: anthropic.Anthropic | None = None) -> AgentContext:
    """Load config, schema and metric definitions; build both system prompts."""
    agent, db_path = load_agent_config(config_path)
    try:
        con = open_readonly(db_path, guarded=False)  # our own PRAGMA reads only
        try:
            schema = schema_text(con)
        finally:
            con.close()
        metrics = metric_definitions(agent["metrics_spec"])
    except (FileNotFoundError, PromptError) as exc:
        raise SetupError(str(exc)) from exc
    return AgentContext(client=client or make_client(), cfg=agent, db_path=db_path,
                        sql_system=sql_system_prompt(schema, metrics),
                        answer_system=answer_system_prompt(metrics))


# ---------------------------------------------------------------- API calls

def _call(ctx: AgentContext, system: str, messages: list, result: AskResult,
          json_schema: dict | None = None):
    """One Messages API call. Raises RefusalError on refusal, SetupError on API failure."""
    output_config: dict = {"effort": ctx.cfg["effort"]}
    if json_schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": json_schema}
    try:
        response = ctx.client.messages.create(
            model=ctx.cfg["model"],
            max_tokens=ctx.cfg["max_tokens"],
            system=system,
            messages=messages,
            output_config=output_config,
        )
    except anthropic.AuthenticationError as exc:
        raise SetupError("The API rejected ANTHROPIC_API_KEY (authentication failed)") from exc
    except anthropic.APIStatusError as exc:
        raise SetupError(f"API error {exc.status_code}: {exc.message} "
                         f"(request id {exc.request_id})") from exc
    except anthropic.APIConnectionError as exc:
        raise SetupError(f"Could not reach the Anthropic API: {exc}") from exc

    result.input_tokens += response.usage.input_tokens
    result.output_tokens += response.usage.output_tokens
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        raise RefusalError("The model declined to answer this question"
                           + (f" (refusal category: {category})" if category else ""))
    if response.stop_reason == "max_tokens":
        raise SetupError(f"The model hit max_tokens ({ctx.cfg['max_tokens']}) before finishing; "
                         "raise agent.max_tokens")
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    return response, text


def ask(ctx: AgentContext, question: str) -> AskResult:
    """Run the full flow for one question (specs/agent_spec.md)."""
    result = AskResult(question=question, sql="", columns=[], rows=[], truncated=False, answer="")
    messages: list = [{"role": "user", "content": question}]
    attempts = ctx.cfg["max_sql_retries"] + 1
    query: QueryResult | None = None

    for attempt in range(1, attempts + 1):
        result.attempts = attempt
        response, text = _call(ctx, ctx.sql_system, messages, result, json_schema=SQL_SCHEMA)
        try:
            plan = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SetupError(f"The model returned invalid JSON: {text[:200]!r}") from exc
        result.reason = plan.get("reason", "")
        if not plan.get("answerable"):
            raise UnanswerableError(result.reason or "The model says the tables can't answer this")
        result.sql = plan.get("sql", "")

        con = open_readonly(ctx.db_path, guarded=True)
        try:
            query = run_query(con, result.sql, ctx.cfg["max_rows"], ctx.cfg["query_timeout_s"])
            break
        except GuardError as exc:                            # never retried
            exc.sql = result.sql
            raise
        except SqlExecutionError as exc:
            result.sql_errors.append(str(exc))
            if attempt == attempts:
                exc.sql = result.sql
                raise
            messages += [
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": f"That query failed with: {exc}. "
                                            "Return a corrected query."},
            ]
        finally:
            con.close()

    assert query is not None
    result.sql, result.columns = query.sql, query.columns
    result.rows, result.truncated = query.rows, query.truncated
    _, answer = _call(ctx, ctx.answer_system,
                      [{"role": "user", "content": answer_user_message(
                          question, query.sql, query.columns, query.rows, query.truncated)}],
                      result)
    result.answer = next((ln.strip() for ln in answer.splitlines() if ln.strip()), "")
    return result


# ---------------------------------------------------------------- output

def format_table(columns: list[str], rows: list[tuple]) -> str:
    """Column-aligned plain-text table."""
    cells = [[str(c) for c in columns]] + [["NULL" if v is None else str(v) for v in r] for r in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in cells]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def print_result(r: AskResult) -> None:
    indent = lambda s: "\n".join("  " + ln for ln in s.splitlines())  # noqa: E731
    trunc = ", truncated to max_rows" if r.truncated else ""
    print("SQL:\n" + indent(r.sql))
    print(f"RESULT ({len(r.rows)} rows{trunc}):\n" + indent(format_table(r.columns, r.rows)))
    print(f"ANSWER: {r.answer}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask a question about the CloudNova invoices.")
    parser.add_argument("question", help="the question, in plain English")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    try:
        result = ask(build_context(args.config), args.question)
    except SetupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_SETUP
    except (GuardError, SqlExecutionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if getattr(exc, "sql", ""):
            print("SQL:\n" + "\n".join("  " + ln for ln in exc.sql.splitlines()), file=sys.stderr)
        return EXIT_SQL
    except (UnanswerableError, RefusalError) as exc:
        print(f"CANNOT ANSWER: {exc}", file=sys.stderr)
        return EXIT_UNANSWERED
    print_result(result)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
