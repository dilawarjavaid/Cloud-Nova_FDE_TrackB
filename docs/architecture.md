# Architecture

How the CloudNova take-home fits together. The diagram is drawn from the code itself (imports,
file reads and writes, and the calls in `app/ask.py`), not from the plan. Specs that drive each
part: `specs/clean_invoices_spec.md` (cleaning, metrics) and `specs/agent_spec.md` (agent).

```mermaid
flowchart TD
    subgraph inputs["Inputs, read-only"]
        RAW["data/raw/cloudnova_invoices.csv"]
        CFG["config/settings.yaml<br/>prices, FX, maps, priority, as_of_date, agent block"]
        SPEC["specs/clean_invoices_spec.md<br/>Metric definitions section"]
        TPL["config/sql_templates.yaml<br/>6 offline SQL templates"]
        ENV[".env ANTHROPIC_API_KEY<br/>optional"]
    end

    subgraph cleaning["Cleaning: python -m app.clean"]
        CLEAN["app/clean.py<br/>map categories, parse amounts and dates,<br/>FX divide, dedup by status priority,<br/>mrr_usd, accounts from latest invoice"]
    end

    subgraph outputs["data/clean, gitignored"]
        CSV["clean_invoices.csv"]
        DB[("cloudnova.db<br/>tables invoices and accounts")]
        REP["cleaning_report.json"]
    end

    RAW --> CLEAN
    CFG --> CLEAN
    CLEAN --> CSV
    CLEAN --> DB
    CLEAN --> REP

    subgraph agent["Question agent: python -m app.ask"]
        Q(["plain-English question"])
        MODE{"key set and<br/>no --offline flag?"}
        PROMPT["app/prompt.py<br/>schema via PRAGMA on a read-only connection<br/>plus metric definitions"]
        LLM1["LLM call 1, Anthropic Messages API<br/>claude-opus-5-5, effort medium<br/>structured output: answerable, sql, reason"]
        OFF["app/offline.py<br/>match exactly one template,<br/>refuse filters it cannot apply"]
        GUARD["app/sql_guard.py<br/>one statement, SELECT or WITH only,<br/>mode=ro, query_only, authorizer,<br/>row limit, time limit"]
        LLM2["LLM call 2, Messages API<br/>one-line answer from the result table"]
        FMT["offline answer sentence<br/>format_answer from the template"]
        OUT(["prints SQL, result table, ANSWER<br/>offline adds: offline mode: template name"])
        REFUSE(["exit 3<br/>cannot answer or refused"])
        REJECT(["exit 2<br/>guardrail rejection or SQL error"])
    end

    ENV --> MODE
    Q --> MODE
    MODE -- "yes: LLM mode" --> LLM1
    MODE -- "no: offline mode" --> OFF
    DB --> PROMPT
    SPEC --> PROMPT
    PROMPT --> LLM1
    PROMPT --> LLM2
    TPL --> OFF
    LLM1 -- "sql" --> GUARD
    LLM1 -- "answerable false or refusal" --> REFUSE
    OFF -- "template sql" --> GUARD
    OFF -- "no single match" --> REFUSE
    GUARD -- "SQLite error: retry once with the error" --> LLM1
    GUARD -- "rejected, or still failing" --> REJECT
    DB --> GUARD
    GUARD -- "rows, LLM mode" --> LLM2
    GUARD -- "rows, offline mode" --> FMT
    LLM2 --> OUT
    FMT --> OUT

    subgraph evals["Evals: python -m app runs every step below"]
        MAIN(["python -m app<br/>app/__main__.py"])
        RUNALL["app/run_all.py<br/>one process per step,<br/>exit 1 on any unexpected failure"]
        CE["evals/run_cleaning_evals.py<br/>23 cases"]
        GE["evals/run_guard_evals.py<br/>19 checks, no API"]
        AE["evals/run_agent_evals.py + agent_cases.yaml<br/>offline always, llm only with a key,<br/>XF1 expected fail, R1 to R5 must refuse"]
    end

    MAIN --> RUNALL
    RUNALL --> CLEAN
    RUNALL --> CE
    RUNALL --> GE
    RUNALL --> AE
    CE -. "clean on small frames, then checks outputs" .-> CLEAN
    CE -.-> DB
    CE -.-> REP
    GE -.-> GUARD
    AE -. "ask per case" .-> MODE
    AE -. "expected SQL as ground truth" .-> GUARD
```

## Components

| Part | File | What it does | Reads | Writes |
|------|------|--------------|-------|--------|
| Cleaning | `app/clean.py` | Spec rules 1–17: one row per invoice, USD amounts, `mrr_usd`, accounts table; fails loudly on unmapped values | raw CSV, `settings.yaml` | `data/clean/` CSV, SQLite, report |
| Prompt builder | `app/prompt.py` | System prompts built at runtime: live DB schema plus the spec's metric definitions | `cloudnova.db` (PRAGMA), cleaning spec | — |
| LLM path | `app/ask.py` | Call 1 writes SQL (structured output), call 2 writes the one-line answer; one retry on SQLite errors; no refusal fallback | `.env`, `settings.yaml` | stdout |
| Offline path | `app/offline.py` | Keyword-routes to exactly one of six templates; refuses unknown, ambiguous or unsupported-filter questions | `sql_templates.yaml` | — |
| Guardrails | `app/sql_guard.py` | Single statement, SELECT/WITH only, read-only connection with authorizer, row and time limits | `cloudnova.db` | — |
| Entry point | `app/__main__.py` → `app/run_all.py` | `python -m app` (or `python -m app.run_all`) runs clean and the three eval suites as subprocesses and prints the summary | — | `data/clean/run_all/*.log` |

**Mode choice** (`build_context` in `app/ask.py`): LLM mode when `ANTHROPIC_API_KEY` is set,
offline mode when it isn't or when `--offline` is passed. Both modes send their SQL through the
same `sql_guard.run_query`.

**Exit codes** (`app/ask.py`): 0 answered; 1 setup or API error; 2 guardrail rejection or SQL
error; 3 can't answer (offline no match, `answerable=false`, or a model refusal).

## Evals

| Suite | What it checks | API calls |
|-------|----------------|-----------|
| `evals/run_cleaning_evals.py` | Spec rules on small hand-built frames, plus the real SQLite tables and report | none |
| `evals/run_guard_evals.py` | Writes, `ATTACH`, `PRAGMA`, smuggled statements, comment tricks, runaway CTE, bad SQL, row limit | none |
| `evals/run_agent_evals.py` | Six stakeholder questions against ground-truth SQL; XF1 expected fail; R1–R5 offline must-refuse | llm mode only (~2 per case), skipped without a key |

`python -m app` / `run_all` treats XFAIL and llm SKIPs as expected. FAIL, ERROR and XPASS fail the run.

## Known limits, visible in the design
- **Offline evals are partly circular.** The offline evals pass because the template SQL is a
  copy of the expected SQL. They test routing, refusals, guardrails and answer wording; only
  llm mode tests SQL writing.
- **`account_id` is unreliable** (3,815 ids for 200 names). Every account-level answer (Q2, Q4)
  inherits this; XF1 shows the size of the error (753 by id vs 40 by name).
- **FX direction (divide) is an assumption** to confirm with CloudNova.
- **Ambiguous dash dates** are parsed day first and flagged; they can't change the invoice year.
