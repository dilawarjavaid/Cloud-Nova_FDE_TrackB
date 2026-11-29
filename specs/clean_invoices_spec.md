\# Spec: clean\_invoices table + question agent



\## Goal

Finance asks revenue questions in plain English and gets exact, traceable answers.



\## Clean table: clean\_invoices (one row per invoice\_id)

invoice\_id, account\_id, account\_name, contact\_email, region, industry,

plan (starter|pro|enterprise), billing\_cycle (monthly|annual), seats (int),

currency (USD|EUR|GBP), amount\_usd (float), discount\_pct (float),

status (paid|pending|failed|void|refunded), payment\_method,

signup\_date (date), invoice\_date (date), churned (bool), csat\_score, support\_tickets,

mrr\_usd (float)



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

&#x20;  NN-NN-YYYY is day first. Log ambiguous dash dates (both parts <= 12).

9\. Duplicates: drop exact copies. For a repeated invoice\_id keep one row by status priority:

&#x20;  paid > refunded > pending > failed > void.

10\. email: replace "\_at\_" with "@". Leave blanks as null.

11\. mrr\_usd = list price (starter 49, pro 99, enterprise 299) x seats x (1 - discount\_pct/100).

&#x20;   Same monthly value for annual invoices.

12\. Account state (plan, churned) = the account's latest invoice.



\## Metric definitions

\- Revenue = sum(amount\_usd) where status in (paid, refunded). Refunds are negative.

\- Pending, failed and void never count.



\## Stakeholder questions (expected answers come from evals)

1\. ...

2\. ...

(paste all six from the brief)



\## Known limitations

\- Ambiguous dash dates.

\- Account IDs are unreliable (3,815 IDs, \~200 names), so per-account answers are shaky.

\- FX assumption in rule 7.

\- 95 invoices are dated in the future.

