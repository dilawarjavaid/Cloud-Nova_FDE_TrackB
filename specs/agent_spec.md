# Spec: NL-to-SQL question agent

Status: APPROVED 2026-11-29.

## Goal
Finance asks a revenue question in plain English. The agent turns it into one read-only SQLite
query over `data/clean/cloudnova.db`, runs it, and shows the SQL, the result table and a one-line
answer, so every number can be traced back to the query that produced it.

## Modes
- **LLM mode**: used when `ANTHROPIC_API_KEY` is set. The model writes the SQL, as described
  under "Model and API".
- **Offline mode**: used when the key is not set, or when `--offline` is passed. No API calls.
  The question is keyword-matched to one of the six stakeholder SQL templates
  (see "Offline mode"). The output starts with `offline mode: template <name>`. A question that
  doesn't match exactly one template gets a clear "I can't answer that offline" message and
  exit 3. The agent never guesses.

## Interface
```
python -m app.ask "your question"
python -m app.ask --offline "your question"     # force offline mode even with a key
```
Output, in this order:
```
offline mode: template <name>        (offline mode only)
SQL:
  SELECT ...
RESULT (N rows[, truncated to max_rows]):
  <column-aligned table>
ANSWER: <one line, using only numbers that appear in the result table>
```

Exit codes:
| Code | Meaning |
|------|---------|
| 0 | Answered |
| 1 | Setup or API error (missing `.env` / key, missing DB, bad config, API unreachable or rejecting the call) |
| 2 | SQL rejected by a guardrail, or failed to run after the retry |
| 3 | Model said the question can't be answered from the schema, the model refused, or (offline) no single template matched |

## Model and API
- Anthropic Python SDK (`anthropic`), calling the Messages API directly. This is a fixed
  two-call workflow driven by our code (generate SQL, then summarize). It is not a tool-use loop
  and not a Managed Agent, because the steps never change and every step must be checkable.
- Model comes from `config/settings.yaml` (`agent.model`). It must be `claude-opus-5-5`
  (the default) or `claude-sonnet-5-5`, and any other value is a setup error.
- Effort is set explicitly from config (`agent.effort`, default `medium`). Thinking is left at
  the model default (adaptive). Temperature is not sent.
- No refusal fallback (fewer moving parts). If `stop_reason` is `refusal`, print a clear error
  naming the refusal category (when given) and exit 3.
- Call 1 (SQL) uses structured output (`output_config.format`, JSON schema):
  `{"answerable": bool, "sql": string, "reason": string}`. If `answerable` is false, print
  `reason` and exit 3. The agent never guesses.
- Call 2 (answer) gets the question, the SQL, the result rows (at most `max_rows`) and the metric
  definitions, and returns one line of plain text. It must not state a number that isn't in the
  result table. When a metric definition carries a scope note that applies (e.g. exposed $
  includes future-dated invoices), the answer says so.

## Offline mode
- Templates live in `config/sql_templates.yaml` (path in `agent.offline_templates`). Each one
  holds a name, the stakeholder question, keyword groups, allowed filters, the SQL and a one-line
  answer sentence.
- **Matching**: lower case, whole words, and a trailing `*` means "word starting with". A
  template matches only if every keyword group has at least one of its terms in the question.
- **Exactly one** template must match. If none or several match, the agent refuses.
- **No silent filters**: if the question mentions a filter term (region, plan, status, billing
  cycle, from `filter_terms`) or a year that the template doesn't already apply (`allows`), the
  agent refuses. Answering would drop that filter.
- The template SQL runs through the same guardrails as LLM SQL.
- The one-line answer is the template's answer sentence filled from the result rows. There is
  no LLM in this path.
- The refusal message names the reason (no match, several matches, or the unsupported
  filter) and says that setting `ANTHROPIC_API_KEY` enables the LLM.

## Secrets
- The key is read from `ANTHROPIC_API_KEY` in `.env` (loaded with `python-dotenv`) and passed
  explicitly to the client. It is never hardcoded, never in config, never printed or logged.
- No key means offline mode, not an error. In LLM-only paths (the `llm` eval mode) a missing
  key is reported as a skip with the reason.
- Commit `.env.example` with `ANTHROPIC_API_KEY=` (empty). `.env` is already gitignored.

## Prompt (system prompt, built at runtime so it can't drift)
1. Role: you write one SQLite SELECT query that answers a finance question over the tables
   below. Return JSON only, matching the schema.
2. **Schema**: read from the DB at startup (`PRAGMA table_info` for `invoices` and `accounts`),
   with column types. Not hardcoded.
3. **Column notes** (from `specs/clean_invoices_spec.md`):
   - one row per invoice in `invoices`, one row per `account_id` in `accounts`
     (latest invoice per account)
   - dates are TEXT `YYYY-MM-DD`; use `invoice_year` for year filters
   - booleans (`churned`, `is_revenue`, `*_ambiguous`, ...) are INTEGER 0/1
   - category values are lower case (status, plan, billing_cycle, payment_method); region is
     upper case
   - `amount_usd` is already in USD and refunds are negative
4. **Metric definitions**: the `## Metric definitions` section of
   `specs/clean_invoices_spec.md`, copied in verbatim at runtime, so the spec stays the single
   source.
5. Rules: use only the listed tables and columns; one statement; SELECT or WITH only; round
   money to 2 dp; if the question needs data that isn't in the schema, set `answerable=false`.

The question goes in the user message, never in the system prompt.

## Guardrails (applied to the model's SQL before and while it runs)
1. **Single statement**: strip whitespace and one trailing `;`. Any other `;` outside a string
   literal means reject. The driver's one-statement rule (`sqlite3` `execute`) is the backstop.
2. **SELECT only**: after stripping comments, the first keyword must be `SELECT` or `WITH`,
   otherwise reject.
3. **Read-only connection**: open the DB as `file:...?mode=ro` (URI) and run
   `PRAGMA query_only = ON`. A `set_authorizer` callback allows only read and select actions
   (`SQLITE_SELECT`, `SQLITE_READ`, `SQLITE_FUNCTION`, `SQLITE_RECURSIVE`) and denies everything
   else (writes, `ATTACH`, `PRAGMA`, DDL).
4. **Row limit**: fetch at most `agent.max_rows + 1` rows (default 200) with `fetchmany`. If
   more exist, show `max_rows` and mark the result "truncated". The SQL is not rewritten.
5. **Time limit**: a progress handler aborts queries that run longer than
   `agent.query_timeout_s` (default 10 s).
6. **Clear error on bad SQL**: a `sqlite3.Error` prints `SQL error: <sqlite message>` together
   with the SQL. The error is sent back to the model once (`agent.max_sql_retries`, default 1)
   for a corrected query. If that also fails, exit 2. A guardrail rejection prints which rule
   failed and is not retried.

## Config (new `agent:` block in `config/settings.yaml`)
```yaml
agent:
  model: claude-opus-5-5        # claude-opus-5-5 | claude-sonnet-5-5
  effort: medium
  max_rows: 200
  query_timeout_s: 10
  max_sql_retries: 1
  metrics_spec: specs/clean_invoices_spec.md
  offline_templates: config/sql_templates.yaml
```
The DB path reuses `paths.sqlite_db`.

## Files
- `app/ask.py`: CLI entry point (argparse) and output formatting
- `app/sql_guard.py`: guardrails 1–5; pure functions, so they can be tested without the API
- `app/prompt.py`: builds the system prompt (schema + metric definitions)
- `app/offline.py` + `config/sql_templates.yaml`: offline mode (template matching and answers)
- `evals/agent_cases.yaml`: the six questions below with their expected SQL, plus one
  expected-fail case
- `evals/run_agent_evals.py`: for each case, runs the expected SQL (ground truth) and the agent,
  then compares the result tables
- `evals/run_guard_evals.py`: guardrail evals, no API calls
- `requirements.txt`: add `anthropic`, `python-dotenv`

## Evals
- **Ground truth is the expected SQL below, run against the current DB.** It is not a hardcoded
  number, so it follows the data if cleaning changes.
- The agent passes a case if its result has the same number of rows and every expected row's
  values appear in the matching agent row. Numbers match within 0.01, or when the agent value
  rounded to the expected value's decimals is equal. Column names and column order are ignored,
  and extra agent columns are allowed. Row order is compared only for cases marked `ordered`.
- Expected-fail cases are reported as XFAIL when they fail and as XPASS (counted as a problem
  to look at) when they unexpectedly pass.
- **Two modes.** Every case always runs in **offline** mode, with no key and no API calls. It
  runs in **llm** mode only when `ANTHROPIC_API_KEY` is set; otherwise each llm case is
  reported as SKIP with the reason.
- **Offline must-refuse cases** (`offline_must_refuse` in `agent_cases.yaml`) are questions
  close to a template whose answer would drop a filter or answer a different question: another
  year, a region, a plan, an uncovered plan, an unknown metric. Each passes only if offline mode
  refuses it.
- **Limitation**: the offline template SQL is an independent copy of the expected SQL, so
  offline passes prove routing, the guardrails and answer formatting, not SQL writing. Only
  llm mode tests SQL generation.
- The one-line answer is not graded automatically. It is printed for review.
- Each full agent eval run costs about 12 API calls; the runner prints the token usage.
- Guardrail evals (no API): `DROP`, `INSERT`, `ATTACH`, `PRAGMA`, two statements, a
  `;`-smuggled second statement, a comment-hidden write, a runaway recursive CTE (timeout) and
  invalid SQL. Each must be rejected with the right message.

## Stakeholder questions and expected SQL
Values shown are what the SQL returns on the current DB (as_of 2026-11-29). They are a
reference, not the ground truth.

### Q1. What was our total recognized revenue in USD for paid invoices in 2024?
```sql
SELECT ROUND(SUM(amount_usd), 2) AS paid_revenue_usd
FROM invoices
WHERE status IN ('paid', 'refunded') AND invoice_year = 2024;
```
Currently **27,823,962.36**. Ambiguous dash dates can't move an invoice to another year, because
swapping day and month keeps the year, so Q1 is not affected by them.

### Q2. Which region has the highest average MRR per account? (ordered)
```sql
SELECT region, COUNT(*) AS accounts, ROUND(AVG(current_mrr_usd), 2) AS avg_mrr_usd
FROM accounts
WHERE churned = 0
GROUP BY region
ORDER BY avg_mrr_usd DESC;
```
Currently **APAC, 6,147.30** (753 accounts), then NA, EMEA, LATAM. `current_mrr_usd` equals
`mrr_usd` for non-churned accounts. Fragile because `account_id` is unstable (3,815 ids for
200 names).

### Q3. How much have we given back in refunds?
```sql
SELECT COUNT(*) AS refunded_invoices, ROUND(SUM(amount_usd), 2) AS refunds_total_usd
FROM invoices
WHERE status = 'refunded';
```
Currently **−8,200,645.87** over 292 invoices.

### Q4. What's the churn rate among Enterprise accounts vs Starter?
```sql
SELECT plan, COUNT(*) AS accounts, SUM(churned) AS churned_accounts,
       ROUND(100.0 * AVG(churned), 1) AS churn_rate_pct
FROM accounts
WHERE plan IN ('enterprise', 'starter')
GROUP BY plan
ORDER BY plan;
```
Currently **enterprise 21.9%** (171 / 780), **starter 18.8%** (354 / 1,882). Fragile for the
same `account_id` reason as Q2.

### Q5. List the top 5 accounts by revenue, and flag any with CSAT ≤ 2. (ordered)
```sql
WITH by_name AS (
  SELECT account_name,
         SUM(CASE WHEN status IN ('paid', 'refunded') THEN amount_usd ELSE 0 END) AS paid_revenue_usd,
         AVG(csat_score) AS avg_csat
  FROM invoices
  GROUP BY account_name
)
SELECT account_name,
       ROUND(paid_revenue_usd, 2) AS paid_revenue_usd,
       ROUND(avg_csat, 2) AS avg_csat,
       CASE WHEN avg_csat <= 2 THEN 1 ELSE 0 END AS low_csat_flag
FROM by_name
ORDER BY paid_revenue_usd DESC
LIMIT 5;
```
Currently Oscorp Industries 1,907,296.25 (CSAT 3.80), Nakatomi Labs, Acme Partners, Prestige
Partners, Umbrella Group. **None flagged**: the lowest mean CSAT in the top 5 is 3.35.
`AVG` skips nulls, as the spec requires, and every name has at least one non-null CSAT.
**Limitation:** "flag CSAT ≤ 2" is read as the mean CSAT per account name. The other reading
(flag a name with any single invoice rated ≤ 2) could flag different accounts and is not what
this case checks.

### Q6. How many invoices are stuck in pending/failed and what's the exposed $?
```sql
SELECT status, COUNT(*) AS invoices, ROUND(SUM(amount_usd), 2) AS exposed_usd
FROM invoices
WHERE status IN ('pending', 'failed')
GROUP BY status
UNION ALL
SELECT 'total', COUNT(*), ROUND(SUM(amount_usd), 2)
FROM invoices
WHERE status IN ('pending', 'failed');
```
Currently **894 invoices, 26,458,551.07** (pending 498 / 14,619,773.25, failed 396 / 11,838,777.82).
Exposure **includes future-dated** pending/failed invoices (invoice_date after as_of_date). The
one-line answer must say so.

### Expected fail: How many customers churned?
Marked `expected_fail`. **Reason:** `account_id` is unreliable (3,815 ids for 200 names), so any
answer that counts accounts by id overstates customers. 199 of the 200 names have both churned
and non-churned invoices. Following the spec, the agent will count `accounts` rows (753 on the
current DB). The expected SQL counts customers by `account_name`, using each name's latest
invoice (40 on the current DB):
```sql
WITH ranked AS (
  SELECT account_name, churned,
         ROW_NUMBER() OVER (PARTITION BY account_name
                            ORDER BY invoice_date DESC, invoice_id DESC) AS rn
  FROM invoices
)
SELECT COUNT(*) AS churned_customers FROM ranked WHERE rn = 1 AND churned = 1;
```
This case documents a known data limitation; it is not a target to make pass. In offline mode
it fails because no template matches (the agent refuses rather than guessing), which also counts
as XFAIL.

## Out of scope
Multi-turn chat, charts, writing to the DB, answering from anything other than the two tables.
