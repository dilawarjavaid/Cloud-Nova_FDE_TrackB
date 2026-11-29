# CLAUDE.md — CloudNova FDE take-home (Track B)

## What this project is
CloudNova's finance team exported a dirty invoice ledger (`data/raw/cloudnova_invoices.csv`, ~5k rows).
We are building two things:
1. **A cleaning pipeline** (`app/clean.py`) that turns the raw export into one trusted row per invoice,
   with amounts in USD and MRR derived per the business rules.
2. **A natural-language-to-SQL agent** that answers stakeholder questions over the cleaned SQLite
   database and always shows the SQL it ran.

Business rules come from `BUSINESS_CONTEXT.md` (the customer briefing).

## Source of truth
- **`specs/clean_invoices_spec.md` is the source of truth for cleaning.** Implement exactly what it says.
- If the code and the spec disagree, the spec wins. If the spec is wrong or silent, **stop and say so**,
  propose the change to the spec, and wait for approval before changing the code.
- Never invent a business rule. If a rule isn't in the spec or `BUSINESS_CONTEXT.md`, ask.

## Repo layout
```
data/raw/            raw CSV (input, never modified)
data/clean/          pipeline outputs: clean_invoices.csv, cloudnova.db, cleaning_report.json
specs/               specs that drive the build (clean_invoices_spec.md, ...)
config/settings.yaml all paths, prices, FX rates, category maps, dedup priority
app/clean.py         cleaning pipeline (python -m app.clean)
app/                 NL-to-SQL agent code
evals/               eval cases + runner (question -> expected answer, pass/fail)
docs/                architecture diagram, prompt_log.md
scripts/             helper scripts
.claude/             Claude Code settings
```

## How to run (Windows PowerShell)
```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m app.clean            # writes data\clean\*
python -m app                  # same as python -m app.run_all: clean + all three eval suites,
                               # one-screen summary, exit 1 on unexpected failure
```
Always run commands from the repo root. Use `pathlib` for every path so the code works on Windows and Linux.

## Conventions
- **No hardcoded business constants.** Prices, FX rates, months billed, category maps, status priority,
  revenue statuses and file paths live in `config/settings.yaml`. Code reads them from there.
- **Log counts at every step** (rows in/out, duplicates dropped, ambiguous dates, unmapped values).
  The cleaning report is part of the output, not debug noise.
- **Fail loudly.** An unmapped category, unparseable amount or unparseable date raises an error that
  names the value. Never silently drop or guess.
- **Keep the raw file read-only.** Write outputs only to `data/clean/`.
- **Secrets:** API keys go in `.env` (gitignored). Commit `.env.example` with empty values. Never commit `.env`,
  never print keys, never put keys in code or config.
- Small functions, type hints, docstrings that say which spec rule a function implements.
- Any change to a business rule needs a matching change in the spec and an eval case.

## Known assumptions (keep these visible in the README)
- EUR/GBP amounts in the export equal the USD amount × 1.08 / × 1.27, so `amount_usd = amount / fx_rate`
  (divide). Flagged as an assumption, configurable via `fx_method`.
- Dates written `dd-mm-yyyy` are parsed day first; ones where both parts are ≤ 12 are counted as ambiguous.
- `account_id` is unstable (3,815 ids, 200 names), so account-level answers (churn, MRR per account) are fragile.

## Prompt log
After each meaningful Claude Code session, append to `docs/prompt_log.md`:
the date, the prompt (trimmed), what Claude produced, and **what I accepted, changed or rejected and why**.
Overrides of the AI are the most important part to record.

## Before you say a task is done
1. `python -m app.clean` runs with exit code 0 and the report counts look right.
2. The evals in `evals/` run and the results are reported honestly, including expected failures.
3. Nothing under `data/clean/` or `.env` is staged for commit unless intended.
