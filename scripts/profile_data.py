import re
import pandas as pd

PATH = "data/raw/cloudnova_invoices.csv"
# dtype=str: don't let pandas guess types. keep_default_na=False: "NA" region stays "NA", blanks stay "".
df = pd.read_csv(PATH, dtype=str, keep_default_na=False)

def section(title):
    print("\n" + "=" * 70 + f"\n{title}\n" + "=" * 70)

# 1. Basic shape
section("1. SHAPE")
print("rows, cols:", df.shape)
print("unique invoice_id:", df.invoice_id.nunique())
print("unique account_id:", df.account_id.nunique())

# 2. Blanks per column
section("2. BLANK VALUES PER COLUMN")
print((df.apply(lambda c: c.str.strip() == "")).sum())

# 3. Categorical columns: every distinct spelling
section("3. CATEGORICAL VALUE COUNTS")
for c in ["plan", "status", "billing_cycle", "currency", "churned", "payment_method", "region"]:
    print(f"\n--- {c} ---")
    print(df[c].value_counts(dropna=False))

# 4. Date formats
def date_shape(s):
    s = s.strip()
    if s == "": return "blank"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s): return "YYYY-MM-DD"
    if re.fullmatch(r"\d{4}/\d{2}/\d{2}", s): return "YYYY/MM/DD"
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", s): return "NN/NN/YYYY"
    if re.fullmatch(r"\d{2}-\d{2}-\d{4}", s): return "NN-NN-YYYY"
    if re.fullmatch(r"[A-Za-z]{3} \d{1,2} \d{4}", s): return "Mon D YYYY"
    return "OTHER"

def ambiguity(s):
    m = re.fullmatch(r"(\d{2})[/-](\d{2})[/-]\d{4}", s.strip())
    if not m: return None
    a, b = int(m.group(1)), int(m.group(2))
    if a > 12: return "first part must be DAY"
    if b > 12: return "second part must be DAY"
    return "AMBIGUOUS (both <= 12)"

section("4. DATE FORMATS")
for c in ["invoice_date", "signup_date"]:
    print(f"\n--- {c}: format shapes ---")
    print(df[c].map(date_shape).value_counts())
    print(f"--- {c}: NN/NN/YYYY and NN-NN-YYYY ambiguity ---")
    print(df[c].map(ambiguity).value_counts(dropna=True))
    print("sample OTHER values:", df.loc[df[c].map(date_shape) == "OTHER", c].head(10).tolist())

# 5. Amount shapes (digits collapsed to "9" so you see the pattern, not the value)
section("5. AMOUNT PATTERNS")
shape = df.amount.str.replace(r"\d+", "9", regex=True)
print(shape.value_counts())
for pat in shape.value_counts().index[:8]:
    print(pat, "->", df.loc[shape == pat, "amount"].head(3).tolist())

# 6. Emails
section("6. EMAILS")
def email_kind(s):
    s = s.strip()
    if s == "": return "blank"
    if "_at_" in s: return "_at_ instead of @"
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", s): return "looks valid"
    return "other malformed"
print(df.contact_email.map(email_kind).value_counts())
print(df.loc[df.contact_email.map(email_kind) == "other malformed", "contact_email"].head(10).tolist())

# 7. Duplicates
section("7. DUPLICATES")
print("fully identical rows (extra copies):", df.duplicated().sum())
dedup_full = df.drop_duplicates()
ids = dedup_full.invoice_id
near = dedup_full[ids.duplicated(keep=False)].sort_values("invoice_id")
print("invoice_ids that still repeat after removing full dupes:", near.invoice_id.nunique())
print("rows involved:", len(near))
print("\nExamples: which columns differ within the same invoice_id?")
for inv_id, g in list(near.groupby("invoice_id"))[:8]:
    diff = [c for c in g.columns if g[c].nunique() > 1]
    print(inv_id, "differs in:", diff)
    print(g[diff].to_string(index=False), "\n")

# 8. Numeric columns
section("8. NUMERIC COLUMNS")
for c in ["seats", "discount_pct", "csat_score", "support_tickets"]:
    s = pd.to_numeric(df[c].replace("", pd.NA), errors="coerce")
    bad = df.loc[s.isna() & (df[c].str.strip() != ""), c].unique()[:10]
    print(f"\n--- {c} ---")
    print(s.describe())
    print("non-numeric, non-blank values:", list(bad))

# 9. Is an account's data consistent across its invoices?
section("9. PER-ACCOUNT CONSISTENCY")
for c in ["account_name", "region", "plan", "currency", "churned"]:
    n = df.groupby("account_id")[c].nunique()
    print(f"{c}: accounts with >1 distinct value = {(n > 1).sum()} of {len(n)}")