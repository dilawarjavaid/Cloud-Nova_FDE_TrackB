# Claude Code prompts for the cleaning step

Open PowerShell in the repo root, activate the venv, start Claude Code with `claude`,
then paste **Prompt 1**. Paste **Prompt 2** only after Prompt 1 is finished.
Copy each prompt and what Claude did into `docs/prompt_log.md` afterwards.

---

## Prompt 1 — review and finish `app/clean.py` against the spec

```
Read CLAUDE.md, BUSINESS_CONTEXT.md and specs/clean_invoices_spec.md first. The spec is the source of truth.

app/clean.py and config/settings.yaml are a first draft of the cleaning pipeline. Your job is to make
them match the spec exactly. Do not start coding yet.

Step 1. Go through the spec rule by rule and give me a table with three columns:
  spec rule | where clean.py implements it (function / line) | matches? (yes / no / missing)
Also list anything clean.py does that the spec does NOT mention, and anything in BUSINESS_CONTEXT.md
that the spec misses. Wait for my reply before changing anything.

Step 2 (after I approve). Fix the gaps. Rules:
- Every business constant (prices, FX, months billed, category maps, status priority, revenue
  statuses, paths) must come from config/settings.yaml. No hardcoded constants in Python.
- Use pathlib for all paths. This runs on Windows PowerShell.
- Unmapped categories, unparseable amounts or dates must raise CleaningError naming the values.
- Keep the printed cleaning report: rows in/out, exact duplicates dropped, conflicting duplicates
  resolved, ambiguous dates, unmapped values, emails fixed, negative paid amounts.

Step 3. Run `python -m app.clean` against data/raw/cloudnova_invoices.csv and show me the report.
Check these numbers and tell me if any differ, and why:
  rows in 5125, exact duplicates 82, conflicting invoice_ids 43, rows out 5000, unmapped values none.

Step 4. Spot-check 5 rows from data/clean/clean_invoices.csv against the raw file: one EUR, one GBP,
one annual, one refund and one dd-mm-yyyy date. Show raw vs clean side by side.

If anything in the spec looks wrong or ambiguous, stop and tell me instead of guessing.
```

---

## Prompt 2 — eval cases for the cleaned data

```
Using specs/clean_invoices_spec.md and the stakeholder questions in BUSINESS_CONTEXT.md, write
evals/test_clean.py (pytest) that loads data/clean/cloudnova.db and checks:
1. invoice_id is unique and there are 5000 rows.
2. plan, status, billing_cycle only contain canonical values from config/settings.yaml.
3. amount_usd for EUR and GBP rows equals amount_local / fx_rate (2 dp).
4. mrr_usd = list_price_usd * seats * (1 - discount_pct/100) for every row.
5. Revenue = sum(amount_usd) where status in (paid, refunded); refunds are negative.
6. One case I EXPECT TO FAIL, marked with pytest.mark.xfail and a reason: churn rate per plan at the
   account level, because account_id is unstable (3815 ids for 200 names).
Read expected constants from config/settings.yaml, not hardcoded. Run the tests and show me the output.
```
