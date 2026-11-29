# CloudNova invoice ledger: cleaned data + question agent

## 1. What this is
Finance's invoice export (5,125 messy rows from three systems) is cleaned into one trusted row
per invoice: amounts in USD, duplicates resolved, monthly recurring revenue (MRR) worked out by
the pricing rules. You can then ask questions in plain English, like "What was total paid revenue
in 2024?", and get a one-line answer. Every answer comes with the exact SQL query and table
behind it, so any number can be checked.

## 2. Quick start (Windows PowerShell, from the repo folder)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m app                                           # one command: cleans the data and runs every check
python -m app.ask "What was total paid revenue in 2024?"
```
`python -m app` is the same as `python -m app.run_all`. It prints a one-screen summary and
exits with an error if anything unexpected fails.
**No API key needed.** Without one, the agent runs in **offline mode**: it recognises the six
questions below and answers them from fixed, reviewed SQL. It prints `offline mode: template <name>`,
and if it doesn't recognise a question it says so instead of guessing. To let it answer any
question with Claude, put `ANTHROPIC_API_KEY=...` in a `.env` file (see `.env.example`).

## 3. The six questions and their answers
Answers come from the current data (5,000 invoices after cleaning, as of 2026-11-29).

| # | Question | Answer |
|---|----------|--------|
| 1 | Total recognised revenue (USD) for paid invoices in 2024? | **$27,823,962.36** (paid minus refunds) |
| 2 | Which region has the highest average MRR per account? | **APAC, $6,147.30** per active account (then NA $5,632.84, EMEA $5,327.66, LATAM $5,187.55) |
| 3 | How much have we given back in refunds? | **−$8,200,645.87** (money given back) across 292 invoices |
| 4 | Churn rate, Enterprise vs Starter? | **Enterprise 21.9%** (171 of 780) vs **Starter 18.8%** (354 of 1,882) ⚠️ see limitations |
| 5 | Top 5 accounts by revenue; flag CSAT ≤ 2? | Oscorp Industries ($1.91M), Nakatomi Labs ($1.63M), Acme Partners ($1.48M), Prestige Partners ($1.43M), Umbrella Group ($1.43M). **None flagged** (lowest average CSAT 3.35) |
| 6 | Invoices stuck in pending/failed, and the $ exposed? | **894 invoices, $26,458,551.07** (includes future-dated invoices) |

## 4. Key decisions and assumptions
- **Currency (FX): we divide.** EUR and GBP amounts in the export already include the exchange
  rate, so USD = amount ÷ rate (EUR 1.08, GBP 1.27). *Assumption, to confirm with CloudNova.*
  Checked: with this rule, all 5,000 cleaned invoices match list price × seats × months ×
  (1 − discount) to within $1.
- **Dates:** `01/05/2024` is read month first; `05-01-2024` is read **day first**. 81 invoice
  dates could be read either way and are flagged, not dropped.
- **Duplicates:** exact copies are dropped (82). When one invoice appears twice with different
  details (43), we keep one by status: **refunded > paid > pending > failed > void**, then the
  latest date, then the first in the file. Refunded comes first so refunds are never lost.
- **Revenue = paid + refunded invoices**, with refunds as negative amounts, so it is net of
  refunds. Pending, failed and void never count.
- **MRR** = list price ($49 / $99 / $299) × seats × (1 − discount). Annual invoices get the same
  monthly figure.

**Trade-offs we chose**
- **Stop rather than guess.** An unknown plan, status, date or amount stops the cleaning with
  the bad value named. That's slower to get running, but no number is quietly wrong.
- **Offline templates vs AI.** Without a key, only six reviewed questions are answered, so
  answers are trustworthy but coverage is narrow. The AI path covers any question, at the cost
  of needing a key and needing review.
- **Flag, don't drop.** Ambiguous and future-dated invoices are kept and flagged, so totals stay
  complete and the doubtful rows stay visible.

## 5. Known limitations
- **Customer IDs are unreliable.** There are 3,815 account IDs for only 200 customer names, so
  anything "per account" (questions 2 and 4) is shaky. Our deliberately failing check shows the
  size of it: "How many customers churned?" is **753 counted by ID but 40 counted by name**.
- **Ambiguous dates:** 81 invoice dates could be read day-month or month-day. Year totals
  are safe, because swapping day and month never changes the year; monthly views are not.
- **Offline mode only knows the six questions.** Anything else needs an API key. With no key,
  the AI path itself hasn't been tested on real questions yet.
- **Future-dated invoices:** 95 invoices are dated after 2026-11-29. They are kept and counted
  (and included in question 6's exposure), not removed.

**What happens when something goes wrong (failure modes)**
- New messy value in a future export → cleaning **stops and names the value**. Add it to
  `config/settings.yaml` (and the spec) if it's legitimate.
- Question it can't answer → **"I can't answer that offline"** (or the AI says it can't), never
  a guess.
- AI writes a bad or unsafe query → it is **blocked**. The database is opened read-only, only one
  SELECT query is allowed, and results are capped at 200 rows and 10 seconds. A broken query
  gets one retry, then a clear error showing the SQL.
- Any check fails → `python -m app` **exits with an error** and shows the failing step's output.

## 6. How it was built
- **Spec first.** The rules were written in [`specs/`](specs/) before the code:
  [`clean_invoices_spec.md`](specs/clean_invoices_spec.md) for cleaning and metrics, and
  [`agent_spec.md`](specs/agent_spec.md) for the question agent. Where code and spec disagree,
  the spec wins.
- **[`CLAUDE.md`](CLAUDE.md)** sets the working rules for the AI assistant (Claude Code): no
  invented business rules, every constant in config, fail loudly.
- **[`docs/prompt_log.md`](docs/prompt_log.md)** records every prompt, what the AI produced and
  what was accepted or overridden, and why.
- **Checks (evals):** 23 cleaning checks, 19 safety checks on the SQL (read-only, one query at a
  time) and the six questions plus refusal tests. One check is **expected to fail** on purpose
  ("How many customers churned?"), with its reason recorded: account IDs are unreliable.
  `python -m app` runs them all.
- **Architecture diagram:** [`docs/architecture.md`](docs/architecture.md).

## 7. Next steps with more time
1. **Confirm the FX direction** and the **day-first date rule** with CloudNova finance.
2. **Fix customer identity:** map the 3,815 account IDs to real customers, then re-answer
   questions 2 and 4.
3. **Run the AI path with an API key** and add reworded versions of the six questions, so the
   agent is tested on phrasing it hasn't seen.
4. **Decide what future-dated invoices mean** (typos, or scheduled invoices?) and whether they
   should count toward exposure.
5. **Run `python -m app` automatically on every change** (CI), so a broken rule is caught before
   anyone sees a wrong number.
