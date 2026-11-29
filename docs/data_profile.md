
======================================================================
1. SHAPE
======================================================================
rows, cols: (5125, 19)
unique invoice_id: 5000
unique account_id: 3815

======================================================================
2. BLANK VALUES PER COLUMN
======================================================================
invoice_id           0
account_id           0
account_name         0
contact_email      292
region               0
industry           422
plan                 0
billing_cycle        0
seats                0
currency             0
amount               0
discount_pct         0
status               0
payment_method     637
signup_date          0
invoice_date         0
churned              0
csat_score         623
support_tickets      0
dtype: int64

======================================================================
3. CATEGORICAL VALUE COUNTS
======================================================================

--- plan ---
plan
starter         458
 Starter        444
Starter         426
Tier 1          408
STARTER         406
Start           403
Professional    282
PRO             277
pro             271
Tier 2          247
Pro             244
Pro             229
Enterprise      183
enterprise      177
Tier 3          176
Enterprise      173
enterprise      165
ENT             156
Name: count, dtype: int64

--- status ---
status
completed       600
Complete        590
paid            590
Paid            586
PAID            586
success         564
PENDING         110
in_review       107
Pending         105
pending          97
awaiting         94
REFUND           94
declined         91
cancelled        90
FAILED           86
VOID             84
failed           82
canceled         82
refunded         75
Void             74
error            74
Failed           71
void             68
charged_back     64
Refunded         61
Name: count, dtype: int64

--- billing_cycle ---
billing_cycle
Monthly     1251
monthly     1241
Annual       687
annual       684
annually     636
yearly       626
Name: count, dtype: int64

--- currency ---
currency
USD    3559
EUR    1080
GBP     486
Name: count, dtype: int64

--- churned ---
churned
0        875
N        837
FALSE    818
false    817
No       788
TRUE     211
Yes      208
1        206
Y        187
true     178
Name: count, dtype: int64

--- payment_method ---
payment_method
ACH              672
credit_card      662
Wire Transfer    649
ach              641
invoice          639
                 637
Credit Card      625
wire             600
Name: count, dtype: int64

--- region ---
region
EMEA     1309
NA       1288
LATAM    1264
APAC     1264
Name: count, dtype: int64

======================================================================
4. DATE FORMATS
======================================================================

--- invoice_date: format shapes ---
invoice_date
YYYY-MM-DD    2324
NN/NN/YYYY    1320
YYYY/MM/DD     733
Mon D YYYY     509
NN-NN-YYYY     239
Name: count, dtype: int64
--- invoice_date: NN/NN/YYYY and NN-NN-YYYY ambiguity ---
invoice_date
second part must be DAY    786
AMBIGUOUS (both <= 12)     622
first part must be DAY     151
Name: count, dtype: int64
sample OTHER values: []

--- signup_date: format shapes ---
signup_date
YYYY-MM-DD    2354
NN/NN/YYYY    1259
YYYY/MM/DD     753
Mon D YYYY     466
NN-NN-YYYY     293
Name: count, dtype: int64
--- signup_date: NN/NN/YYYY and NN-NN-YYYY ambiguity ---
signup_date
second part must be DAY    746
AMBIGUOUS (both <= 12)     644
first part must be DAY     162
Name: count, dtype: int64
sample OTHER values: []

======================================================================
5. AMOUNT PATTERNS
======================================================================
amount
9.9           2671
$9,9.9         594
9              480
$9.9           231
9,9.9 USD      215
Γé¼9,9.9         179
-9.9           161
9.9 USD        102
┬ú9,9.9          98
9,9.9 EUR       86
Γé¼9.9            68
9,9.9 GBP       43
-9              29
$-9,9.9         27
┬ú9.9            27
9.9 EUR         23
-9,9.9 USD      21
$-9.9           15
Γé¼-9,9.9         12
9.9 GBP         12
-9.9 USD        10
┬ú-9,9.9          6
-9,9.9 EUR       6
Γé¼-9.9            5
-9.9 EUR         2
-9,9.9 GBP       1
┬ú-9.9            1
Name: count, dtype: int64
9.9 -> ['52920.00', '12250.00', '245.00']
$9,9.9 -> ['$4,900.00', '$247,500.00', '$2,990.00']
9 -> ['31432', '12446', '12250']
$9.9 -> ['$841.50', '$147.00', '$990.00']
9,9.9 USD -> ['4,165.00 USD', '299,000.00 USD', '2,450.00 USD']
Γé¼9,9.9 -> ['Γé¼5,292.00', 'Γé¼1,069.20', 'Γé¼13,230.00']
-9.9 -> ['-1495.00', '-4165.00', '-10692.00']
9.9 USD -> ['49.00 USD', '245.00 USD', '299.00 USD']

======================================================================
6. EMAILS
======================================================================
contact_email
looks valid          4691
blank                 292
_at_ instead of @     142
Name: count, dtype: int64
[]

======================================================================
7. DUPLICATES
======================================================================
fully identical rows (extra copies): 82
invoice_ids that still repeat after removing full dupes: 43
rows involved: 86

Examples: which columns differ within the same invoice_id?
INV-100071 differs in: ['status']
   status
completed
     paid 

INV-100152 differs in: ['status']
   status
     PAID
completed 

INV-100362 differs in: ['status']
   status
 Complete
completed 

INV-100630 differs in: ['status']
  status
Complete
    void 

INV-100666 differs in: ['status']
  status
Complete
 success 

INV-100829 differs in: ['status']
   status
cancelled
     PAID 

INV-100838 differs in: ['status']
  status
    Paid
Complete 

INV-101010 differs in: ['status']
   status
completed
cancelled 


======================================================================
8. NUMERIC COLUMNS
======================================================================

--- seats ---
count    5125.000000
mean       50.630439
std        76.984137
min         1.000000
25%         5.000000
50%        10.000000
75%        50.000000
max       250.000000
Name: seats, dtype: float64
non-numeric, non-blank values: []

--- discount_pct ---
count    5125.000000
mean        4.871220
std         8.016194
min         0.000000
25%         0.000000
50%         0.000000
75%        10.000000
max        25.000000
Name: discount_pct, dtype: float64
non-numeric, non-blank values: []

--- csat_score ---
count    4502.000000
mean        3.644602
std         1.266119
min         1.000000
25%         3.000000
50%         4.000000
75%         5.000000
max         5.000000
Name: csat_score, dtype: float64
non-numeric, non-blank values: []

--- support_tickets ---
count    5125.000000
mean        1.081171
std         1.844577
min         0.000000
25%         0.000000
50%         0.000000
75%         2.000000
max         8.000000
Name: support_tickets, dtype: float64
non-numeric, non-blank values: []

======================================================================
9. PER-ACCOUNT CONSISTENCY
======================================================================
account_name: accounts with >1 distinct value = 976 of 3815
region: accounts with >1 distinct value = 774 of 3815
plan: accounts with >1 distinct value = 930 of 3815
currency: accounts with >1 distinct value = 504 of 3815
churned: accounts with >1 distinct value = 860 of 3815
