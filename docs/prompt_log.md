# Prompt log

## 2026-11-29 — Align cleaning pipeline with the spec

**Prompt 1 (trimmed):** Read CLAUDE.md, BUSINESS_CONTEXT.md and the spec. Table every spec rule vs
where `app/clean.py` implements it (yes / no / missing), list what the code does that the spec
doesn't mention and what the business context has that the spec misses. Don't code yet.

**Claude produced:** Rule-by-rule gap table. Mismatches: SQLite table named `invoices` not
`clean_invoices`; ambiguous-date count excludes equal day/month (82 vs 88 raw); no tie-break within
the same status (27 of 43 near-dupe groups are paid vs paid); future count used `date.today()`.
Unspecified extras: `accounts` table, invented `current_mrr_usd`, payment_method mapping, audit
columns, `to_numeric(errors="coerce")` silently nulling bad numbers. Spec gaps: six stakeholder
questions missing, no metric definitions for churn / MRR per account / refunds / exposed $,
no rules for region, csat range, industry nulls.

**I decided (overrides of the draft code / spec):**
- Keep tables `invoices` + `accounts`; spec updated to match the code, not the other way round.
- Keep the `a != b` ambiguity exclusion — equal day and month is not ambiguous.
- Tie-break within the same status: latest invoice_date, then first in file.
- Priority changed to refunded > paid > pending > failed > void so refunds are not lost.
- Fixed `as_of_date: 2026-11-29` in config for the future count (reproducible runs).
- Keep accounts table, `current_mrr_usd`, payment_method mapping — written into the spec.
- Wrote metric definitions for Q1–Q6; region must be NA/EMEA/APAC/LATAM; csat 1–5; blanks stay null.

**Prompt 2:** Update the spec only, show the diff. **Claude produced:** spec diff, plus items it
had filled in itself flagged for confirmation (audit columns, Q2 grouped by latest-invoice region,
CSAT mean over the account_name's invoices, region/csat failures raise, a limitation note on
paid+refunded duplicates). **Accepted** as shown ("ok").

**Prompt 3 ("ok"):** Implement. **Claude produced:** config (`status_priority`, `as_of_date`,
`valid_regions`, `csat_range`), `resolve_duplicates()` with the tie-break, `parse_numeric()` so bad
numbers fail loudly, region/csat validation, error messages that name blank values, and
`evals/run_cleaning_evals.py` (22 cases). Pipeline exit 0, 22/22 evals pass.
Effect on data: INV-102076 and INV-102708 were each a "paid" and a "refunded" row with the same
negative amount; they now resolve to refunded (paid-with-negative warnings 2 -> 0). Net revenue unchanged.
Claude also corrected itself: it had said 1 paid+refunded group, there are 2.

**Prompt 4 (trimmed):** Apply the suggested rewording of the paid vs refunded limitation.
support_tickets must be a non-negative whole number and never null: spec, code, one eval. Run the
pipeline and evals, then commit in small logical commits and push.
**Claude produced:** spec rule 17 + reworded limitation, `support_tickets_min: 0` in config,
support_tickets parsed as required / integer / >= min, eval case for blank, -1 and 2.5.
Pipeline exit 0 (counts unchanged), 23/23 evals pass.
**My override:** Claude had left blank support_tickets as null because the spec was silent;
I made it a hard rule (never null).

## 2026-11-29 — NL-to-SQL agent: spec, build, evals

**Prompt 5 (trimmed):** Write specs/agent_spec.md before any code: question in; SQL, result table
and one-line answer out; Anthropic API (claude-opus-5-5 or claude-sonnet-5-5), key from
ANTHROPIC_API_KEY in .env; prompt includes schema + metric definitions; read-only single SELECT,
row limit, clear error on bad SQL; `python -m app.ask "..."`; exact SQL for the six questions.
**Claude produced:** spec with a two-call workflow (SQL via structured output, then a one-line
answer), guardrails (single statement, SELECT/WITH only, read-only URI + query_only + authorizer,
fetchmany row limit, time limit, one retry on SQLite errors), and the six expected queries, all
run read-only against the DB first. It proposed a server-side refusal fallback, effort medium,
and flagged the Q5 and Q6 interpretation questions.

**I decided (overrides):**
- **Rejected the refusal fallback**: fewer moving parts; a refusal must surface as a clear error (exit 3).
- Effort medium, kept in config.
- Q5 keeps mean CSAT per account name; the other reading (any invoice rated <= 2) is noted as a
  limitation in the spec.
- Q6 exposure includes future-dated pending/failed invoices. Stated in the agent spec, in the
  cleaning spec's metric definition (so it reaches the prompt) and in the answer prompt.
- Approved anthropic + python-dotenv; `.env.example` gets an empty ANTHROPIC_API_KEY.
- Asked for one **expected-fail** eval: "How many customers churned?". The agent counts
  account_id rows (753) while customers by account_name number 40 churned; 199 of 200 names have
  both churned and non-churned invoices.

**Prompt 6:** Build app/ask.py and evals/run_agent_evals.py, don't run the agent evals, log, commit.
**Claude produced:** `app/ask.py`, `app/sql_guard.py`, `app/prompt.py`, `agent:` config block,
`evals/agent_cases.yaml` (6 cases + XF1), `evals/run_agent_evals.py` (PASS/FAIL/XFAIL/XPASS,
`--dry-run` for ground truth without API calls), `evals/run_guard_evals.py`.
Verified without the API: guard evals 19/19, agent-eval dry run reproduces the spec values,
the missing-key path exits 1, and a fake-client run covers retry, guard, unanswerable and refusal.
Small spec additions made while building: exit code 1 also covers API errors; the comparison
rule is spelled out (column order ignored, extra agent columns allowed).
Claude also removed an account_id warning it had added to the prompt, because the spec didn't
list it and it would have steered the expected-fail case.
**Not run yet (by my instruction):** the live agent evals.

## 2026-11-29 — Offline mode (no API key)

**Prompt 7 (trimmed):** I don't have an Anthropic API key. If ANTHROPIC_API_KEY is set, use the
LLM; otherwise fall back to offline mode: keyword-match the six stakeholder SQL templates, print
"offline mode: template <name>", run it; unknown questions get a clear "I can't answer that
offline", never a guess. Agent evals run offline with no key and test the LLM path only when a
key is present (skip with a reason). Run the evals, log, commit.
**Claude produced:** `config/sql_templates.yaml` (6 templates: keyword groups, allowed filters,
SQL, answer sentence), `app/offline.py` (exactly-one-match rule; refuses if the question
mentions a year/region/plan/status filter the template doesn't apply), `--offline` flag and
auto mode selection in `app/ask.py`, eval runner with offline + llm modes and 5
`offline_must_refuse` cases (2023 revenue, EMEA refunds, MRR for enterprise, Pro churn, NPS).
**Result (no key):** `python -m evals.run_agent_evals` -> PASS 11, XFAIL 1 (XF1 refused offline),
SKIP 7 (llm mode: no key), exit 0. Guard 19/19, cleaning 23/23, fake-client LLM flow unchanged.
**Accepted.** Claude flagged a limitation, now written in the spec: the offline template SQL is
a copy of the expected SQL, so offline passes prove routing, guardrails and answer formatting,
not SQL writing. Only llm mode (needs a key) tests SQL generation.

## 2026-11-29 — Final deliverable 1: single entry point

**Prompt 8 (trimmed):** `python -m app.run_all` cleans the data, runs all three eval suites,
prints a one-screen summary, and exits non-zero if anything unexpected fails. Wait for OK after
each deliverable; commit each separately.
**Claude produced:** `app/run_all.py`. It runs each step as its own process (`app.clean`,
`evals.run_cleaning_evals`, `evals.run_guard_evals`, `evals.run_agent_evals`) and trusts each
step's exit code: the eval suites already exit non-zero only for FAIL / ERROR / XPASS, so XFAIL
and llm SKIPs don't fail the run. If cleaning fails, the evals are marked SKIP (they would test
stale data). Full logs go to `data/clean/run_all/` (gitignored).
**Result:** exit 0. Cleaning 5125 -> 5000 rows, cleaning evals 23/23, guard 19/19, agent
PASS 11 / XFAIL 1 / SKIP 7. Claude also checked the failure paths with a scratch script (a
missing eval module, and a failing clean step): both exit 1, and the second skips the evals.
**Accepted.**

## 2026-11-29 — Final deliverable 2: architecture doc

**Prompt 9 (trimmed):** OK on run_all. Add `python -m app.run_all` to CLAUDE.md "How to run".
Write docs/architecture.md with a Mermaid diagram that matches the real code (raw CSV ->
clean.py -> SQLite -> ask.py (LLM or offline templates) -> sql_guard -> answer, plus evals),
commit each change separately, push.
**Claude produced:** the CLAUDE.md line (own commit), then `docs/architecture.md`. Before drawing,
it pulled the real imports and I/O calls from the code. The diagram therefore shows details the
plan didn't: the schema is read through an *unguarded* read-only connection in prompt building,
the metric definitions feed both LLM calls, SQLite errors loop back to call 1 once, and the
evals touch the code at the actual seams (clean(), sql_guard, ask(), expected SQL through the
guard). Also includes component, exit-code and eval tables, and the known limits.
**Caveat:** no Node or Mermaid CLI on this machine, so the diagram wasn't rendered locally. It
uses conservative syntax (quoted labels, standard shapes); check it renders on GitHub.
**Accepted.**

## 2026-11-29 — Final deliverable 3: README

**Prompt 10 (trimmed):** README.md for a non-technical finance lead with 3 minutes: what this is,
Windows quick start (mention offline mode), the six answers as a table, key decisions (FX divide,
dates, dedup priority, revenue), known limitations (account_id / expected-fail eval, ambiguous
dates, offline covers six questions, future-dated invoices), how it was built, next steps.
Log, commit, push.
**Claude produced:** `README.md` (~870 words). Before writing, it checked that the quick-start
question ("What was total paid revenue in 2024?") routes offline (template paid_revenue_2024,
$27,823,962.36). After drafting, it checked every number against cleaning_report.json and the
eval output.
**Claude corrected itself:** the first draft repeated the config comment "5,018 of 5,125 rows
match pricing; the rest are rounding", which was never verified. It was replaced with the
verified report figure: 0 of 5,000 cleaned invoices miss list pricing by more than $1. Also
fixed refunds to show as a negative number (per the metric definition) and a date typo.
**Accepted.**

## 2026-11-29 — `python -m app` and rubric audit

**Prompt 11 (trimmed):** Write README if missing; add app/__main__.py so `python -m app` runs
run_all; audit the repo against the rubric (README contents, CLAUDE.md, prompt log, architecture
matching the code, specs, evals with one expected fail, a hardening touch, .env.example, no
secrets); fix gaps, log, commit, push.
**Claude produced:** `app/__main__.py` (`python -m app` exits 0 with the same summary). README
already existed (852d28d), so it wasn't rewritten. Audit, with real checks: secret scan of all
git history (only placeholder matches), `.env` never tracked, `data/clean/` and `.venv/` ignored.
**Gaps found and fixed:** README had no explicit trade-offs and no failure modes (added both,
including the guardrails as the hardening touch, and named the expected-fail eval). `python -m
app` added to README, CLAUDE.md and architecture.md (diagram node + components table).
**Flagged, not changed:** `claude_code_prompt.md` (my planning file) describes a pytest
`evals/test_clean.py` that was never built; the evals took a different form
(`evals/run_*.py`). Left as is because it's my own file.
**Accepted.**
