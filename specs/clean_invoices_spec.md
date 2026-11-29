\# Spec: clean invoices (invoices + accounts tables) + question agent



\## Goal

Finance asks revenue questions in plain English and gets exact, traceable answers.



\## Output tables

SQLite database data/clean/cloudnova.db holds two tables: invoices and accounts.

data/clean/clean\_invoices.csv is the same data as the invoices table.



\### invoices (one row per invoice\_id)

invoice\_id, account\_id, account\_name, contact\_email, region (NA|EMEA|APAC|LATAM), industry,

plan (starter|pro|enterprise), billing\_cycle (monthly|annual), seats (int),

currency (USD|EUR|GBP), amount\_usd (float), discount\_pct (float),

status (paid|pending|failed|void|refunded), payment\_method (credit\_card|ach|wire|invoice|null),

signup\_date (date), invoice\_date (date), churned (bool), csat\_score (int 1-5 or null), support\_tickets (int >= 0),

mrr\_usd (float)

Audit columns (traceability only, never business rules): email\_valid, list\_price\_usd, amount\_local,

fx\_rate, amount\_matches\_pricing, is\_revenue, signup\_date\_ambiguous, invoice\_date\_ambiguous, invoice\_year.



\### accounts (one row per account\_id, built from the account's latest invoice, rule 12)

account\_id, account\_name, region, industry, plan, billing\_cycle, seats, discount\_pct, churned,

csat\_score, latest\_invoice\_date, current\_mrr\_usd (float)



\## Cleaning rules

1\. Trim and lowercase all text before mapping.

2\. plan: starter/start/tier 1 -> starter; pro/professional/tier 2 -> pro; enterprise/ent/tier 3 -> enterprise.

3\. status: paid/completed/complete/success -> paid; pending/in\_review/awaiting -> pending;

&#x20;  failed/declined/error -> failed; void/cancelled/canceled -> void; refund/refunded/charged\_back -> refunded.

4\. billing\_cycle: monthly -> monthly; annual/annually/yearly -> annual.

5\. churned: 1/y/yes/true -> true; 0/n/no/false -> false.

6\. amount: strip $, €, £, commas and currency codes, then parse as float. Keep the sign.

7\. amount\_usd: EUR and GBP amounts already carry FX, so divide by the rate (EUR 1.08, GBP 1.27) from config.

&#x20;  ASSUMPTION, to confirm with CloudNova.

8\. Dates: YYYY-MM-DD, YYYY/MM/DD and "Mon D YYYY" parse directly. NN/NN/YYYY is month first.

&#x20;  NN-NN-YYYY is day first. Log ambiguous dash dates: both parts <= 12 and the parts differ.

&#x20;  Equal day and month (e.g. 05-05-2024) is not ambiguous.

9\. Duplicates: drop exact copies. For a repeated invoice\_id keep one row by status priority:

&#x20;  refunded > paid > pending > failed > void (refunded first so refunds are not lost).

&#x20;  Tie-break within the same status: latest invoice\_date, then first in file.

10\. email: replace "\_at\_" with "@". Leave blanks as null.

11\. mrr\_usd = list price (starter 49, pro 99, enterprise 299) x seats x (1 - discount\_pct/100).

&#x20;   Same monthly value for annual invoices.

12\. Account state (plan, churned) = the account's latest invoice. The accounts table takes every

&#x20;   column from that invoice. current\_mrr\_usd = that invoice's mrr\_usd, or 0 if churned = true.

13\. payment\_method: credit\_card/credit card -> credit\_card; ach -> ach; wire/wire transfer -> wire;

&#x20;   invoice -> invoice. Blank stays null.

14\. region must be NA, EMEA, APAC or LATAM (upper case). Any other value raises an error.

15\. industry and csat\_score stay null when blank. csat\_score must be an integer 1 to 5;

&#x20;   any other value raises an error.

16\. Future-dated invoices = invoice\_date > as\_of\_date (2026-11-29, from config). Counted in the

&#x20;   report, not dropped. Never use the run date.

17\. support\_tickets must be a non-negative whole number and is never null. A blank, negative or

&#x20;   non-integer value raises an error.



\## Metric definitions

\- Paid revenue = sum(amount\_usd) where status in (paid, refunded), net of refunds (refunds are negative).

&#x20; "Revenue for paid invoices" (Q1) means this.

\- Pending, failed and void never count as revenue.

\- Churn rate by plan = share of accounts whose latest invoice has churned = true, grouped by latest plan.

\- Average MRR per account = mean mrr\_usd of each non-churned account's latest invoice

&#x20; (accounts where churned = false). Grouped by the region on that latest invoice for Q2.

\- Refunds total = sum(amount\_usd) where status = refunded, reported as a negative USD number.

\- Exposed $ = sum(amount\_usd) where status in (pending, failed). Includes future-dated invoices

&#x20; (invoice\_date after as\_of\_date); say so when reporting it.

\- Top 5 accounts = by account\_name, ranked by paid revenue. CSAT = mean of non-null csat\_score

&#x20; over that account\_name's invoices; flag when CSAT <= 2.



\## Stakeholder questions (expected answers come from evals)

1\. What was our total recognized revenue in USD for paid invoices in 2024? (Paid revenue, invoice\_date in 2024)

2\. Which region has the highest average MRR per account? (Average MRR per account)

3\. How much have we given back in refunds? (Refunds total)

4\. What's the churn rate among Enterprise accounts vs Starter? (Churn rate by plan)

5\. List the top 5 accounts by revenue, and flag any with CSAT <= 2. (Top 5 accounts)

6\. How many invoices are stuck in pending/failed and what's the exposed $? (Count + Exposed $)



\## Known limitations

\- Ambiguous dash dates.

\- Account IDs are unreliable (3,815 IDs, \~200 names), so per-account answers are shaky.

\- FX assumption in rule 7.

\- 95 invoices are dated after as\_of\_date 2026-11-29.

\- Rule 9 keeps only the refunded row when an invoice\_id has both a paid and a refunded row. If the

&#x20; two rows ever disagree on amount, only the refund is kept. In this export both such pairs

&#x20; (INV-102076, INV-102708) have identical negative amounts, so no payment is lost.

