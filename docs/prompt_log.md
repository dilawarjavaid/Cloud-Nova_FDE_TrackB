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
