"""Clean the CloudNova invoice export.

Implements specs/clean_invoices_spec.md. Every business constant (prices, FX,
category maps, paths) comes from config/settings.yaml.

Run from the repo root:
    python -m app.clean
    python -m app.clean --config config/settings.yaml

Outputs:
    data/clean/clean_invoices.csv     one row per invoice_id
    data/clean/cloudnova.db           SQLite with tables `invoices` and `accounts`
    data/clean/cleaning_report.json   the counts printed at the end
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "config" / "settings.yaml"

EXPECTED_COLUMNS = [
    "invoice_id", "account_id", "account_name", "contact_email", "region",
    "industry", "plan", "billing_cycle", "seats", "currency", "amount",
    "discount_pct", "status", "payment_method", "signup_date", "invoice_date",
    "churned", "csat_score", "support_tickets",
]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

log = logging.getLogger("clean")


class CleaningError(Exception):
    """Raised when the input breaks a rule in the spec. The message says which."""


# ---------------------------------------------------------------- config

def load_config(path: Path) -> dict:
    if not path.exists():
        raise CleaningError(f"Config file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    for key in ["paths", "list_price_usd", "months_billed", "fx_to_usd", "plan_map",
                "status_map", "billing_cycle_map", "status_priority", "revenue_statuses",
                "date_formats"]:
        if key not in cfg:
            raise CleaningError(f"Config is missing required key '{key}'")
    return cfg


def resolve(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else REPO_ROOT / path


def invert(mapping: dict[str, list[str]]) -> dict[str, str]:
    """{canonical: [variants]} -> {variant: canonical}."""
    return {str(v).strip().lower(): canon for canon, variants in mapping.items() for v in variants}


# ---------------------------------------------------------------- helpers

def norm_text(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().str.lower()


def map_category(s: pd.Series, mapping: dict, col: str, report: dict, allow_blank=False) -> pd.Series:
    lookup = invert(mapping)
    raw = norm_text(s)
    out = raw.map(lookup)
    bad = raw[out.isna() & ~(allow_blank & (raw.fillna("") == ""))]
    if len(bad):
        report["unmapped_values"][col] = bad.value_counts().to_dict()
    return out


def parse_amount(raw: str) -> float | None:
    """'$4,900.00', '1,200.00 EUR', '€-490.00', '31432' -> float. Keeps the sign."""
    if raw is None or pd.isna(raw):
        return None
    s = str(raw).strip()
    s = re.sub(r"(USD|EUR|GBP)", "", s, flags=re.IGNORECASE)
    s = s.replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse_date(raw, formats: list[str]) -> tuple[date | None, bool]:
    """Return (date, is_ambiguous). Ambiguous = dd-mm-yyyy where both parts <= 12 and differ."""
    if raw is None or pd.isna(raw) or str(raw).strip() == "":
        return None, False
    s = re.sub(r"\s+", " ", str(raw).strip())
    for fmt in formats:
        try:
            d = datetime.strptime(s, fmt).date()
        except ValueError:
            continue
        ambiguous = False
        if fmt == "%d-%m-%Y":
            a, b, _ = s.split("-")
            ambiguous = int(a) <= 12 and int(b) <= 12 and a != b
        return d, ambiguous
    return None, False


# ---------------------------------------------------------------- pipeline

def clean(df: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    report: dict = {"rows_in": len(df), "unmapped_values": {}, "warnings": []}

    missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise CleaningError(f"Input CSV is missing columns: {missing}")
    df = df[EXPECTED_COLUMNS].copy()
    for c in EXPECTED_COLUMNS:
        df[c] = df[c].astype("string").str.strip()
        df.loc[df[c] == "", c] = pd.NA

    # 1. Exact duplicates (every raw column identical).
    before = len(df)
    df = df.drop_duplicates().reset_index(drop=True)
    report["exact_duplicates_dropped"] = before - len(df)

    # 2. Categories.
    df["plan"] = map_category(df["plan"], cfg["plan_map"], "plan", report)
    df["status"] = map_category(df["status"], cfg["status_map"], "status", report)
    df["billing_cycle"] = map_category(df["billing_cycle"], cfg["billing_cycle_map"], "billing_cycle", report)
    if "payment_method_map" in cfg:
        df["payment_method"] = map_category(df["payment_method"], cfg["payment_method_map"],
                                            "payment_method", report, allow_blank=True)
    df["currency"] = norm_text(df["currency"])
    bad_ccy = df.loc[~df["currency"].isin(cfg["fx_to_usd"].keys()), "currency"]
    if len(bad_ccy):
        report["unmapped_values"]["currency"] = bad_ccy.value_counts(dropna=False).to_dict()
    df["region"] = df["region"].str.upper()

    churn_map = {**{v: True for v in cfg["churned_true"]}, **{v: False for v in cfg["churned_false"]}}
    churn_raw = norm_text(df["churned"])
    df["churned"] = churn_raw.map(churn_map).astype("boolean")
    bad_churn = churn_raw[df["churned"].isna()]
    if len(bad_churn):
        report["unmapped_values"]["churned"] = bad_churn.value_counts(dropna=False).to_dict()

    # 3. Emails: fix '_at_', lowercase, flag what is still invalid.
    email = df["contact_email"].str.lower()
    report["emails_fixed_at"] = int(email.str.contains("_at_", na=False).sum())
    email = email.str.replace("_at_", "@", regex=False)
    df["contact_email"] = email
    df["email_valid"] = email.fillna("").map(lambda e: bool(EMAIL_RE.match(e))).astype("boolean")
    df.loc[email.isna(), "email_valid"] = pd.NA
    report["emails_blank"] = int(email.isna().sum())
    report["emails_still_invalid"] = int((df["email_valid"] == False).sum())  # noqa: E712

    # 4. Numbers.
    for c in ["seats", "discount_pct", "csat_score", "support_tickets"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["seats"] = df["seats"].astype("Int64")
    df["csat_score"] = df["csat_score"].astype("Int64")
    df["support_tickets"] = df["support_tickets"].astype("Int64")
    df["discount_pct"] = df["discount_pct"].astype("Float64")
    if df["seats"].isna().any() or df["discount_pct"].isna().any():
        report["warnings"].append("Some seats or discount_pct values are blank or not numeric")

    # 5. Amount -> amount_local (keeps sign) -> amount_usd.
    df["amount_local"] = df["amount"].map(parse_amount).astype("Float64")
    bad_amt = df.loc[df["amount_local"].isna(), "amount"]
    if len(bad_amt):
        report["unmapped_values"]["amount"] = bad_amt.value_counts(dropna=False).to_dict()
    df["fx_rate"] = df["currency"].map(cfg["fx_to_usd"]).astype("Float64")
    df["currency"] = df["currency"].str.upper()
    if cfg.get("fx_method", "divide") == "divide":
        df["amount_usd"] = (df["amount_local"] / df["fx_rate"]).round(2)
    else:
        df["amount_usd"] = (df["amount_local"] * df["fx_rate"]).round(2)

    # 6. Dates.
    for col in ["signup_date", "invoice_date"]:
        parsed = df[col].map(lambda v: parse_date(v, cfg["date_formats"]))
        bad = df.loc[parsed.map(lambda t: t[0] is None) & df[col].notna(), col]
        if len(bad):
            report["unmapped_values"][col] = bad.value_counts().to_dict()
        df[f"{col}_ambiguous"] = parsed.map(lambda t: t[1]).astype("boolean")
        df[col] = pd.to_datetime(parsed.map(lambda t: t[0]), errors="coerce")
        report[f"{col}_ambiguous"] = int(df[f"{col}_ambiguous"].sum())
    today = pd.Timestamp(date.today())
    report["invoice_date_in_future"] = int((df["invoice_date"] > today).sum())

    # Fail loudly before deduplicating on bad data.
    if report["unmapped_values"] and cfg.get("fail_on_unmapped", True):
        raise CleaningError("Unmapped values found (add them to config/settings.yaml or fix the "
                            f"spec): {json.dumps(report['unmapped_values'], default=str)}")

    # 7. Conflicting duplicates: same invoice_id, keep the row with the best status.
    priority = {s: i for i, s in enumerate(cfg["status_priority"])}
    df["_rank"] = df["status"].map(priority).fillna(len(priority))
    dup_mask = df["invoice_id"].duplicated(keep=False)
    groups = df[dup_mask].groupby("invoice_id")
    report["conflicting_duplicate_groups"] = int(groups.ngroups)
    report["conflicting_duplicate_groups_status_differs"] = int((groups["status"].nunique() > 1).sum())
    before = len(df)
    df = (df.sort_values(["invoice_id", "_rank"], kind="stable")
            .drop_duplicates("invoice_id", keep="first")
            .drop(columns="_rank")
            .reset_index(drop=True))
    report["conflicting_duplicates_dropped"] = before - len(df)

    # 8. Derived business columns.
    months = df["billing_cycle"].map(cfg["months_billed"])
    price = df["plan"].map(cfg["list_price_usd"]).astype("Float64")
    df["list_price_usd"] = price
    df["mrr_usd"] = (price * df["seats"] * (1 - df["discount_pct"] / 100)).round(2)
    expected = (df["mrr_usd"] * months).round(2)
    df["amount_matches_pricing"] = ((df["amount_usd"].abs() - expected).abs() <= 1.0).astype("boolean")
    df["is_revenue"] = df["status"].isin(cfg["revenue_statuses"]).astype("boolean")
    df["invoice_year"] = df["invoice_date"].dt.year.astype("Int64")

    neg_paid = df[(df["status"] == "paid") & (df["amount_local"] < 0)]
    report["negative_amount_on_paid"] = len(neg_paid)
    if len(neg_paid):
        report["warnings"].append(f"Paid invoices with a negative amount: {neg_paid['invoice_id'].tolist()}")
    pos_refund = df[(df["status"] == "refunded") & (df["amount_local"] > 0)]
    report["positive_amount_on_refunded"] = len(pos_refund)
    report["amount_mismatch_vs_pricing"] = int((~df["amount_matches_pricing"].fillna(False)).sum())

    if df["invoice_id"].duplicated().any():
        raise CleaningError("invoice_id is still not unique after dedup")

    # 9. Accounts: state from each account's latest invoice.
    latest = (df.sort_values(["account_id", "invoice_date", "invoice_id"])
                .groupby("account_id", as_index=False).tail(1))
    accounts = latest[["account_id", "account_name", "region", "industry", "plan", "billing_cycle",
                       "seats", "discount_pct", "churned", "csat_score", "mrr_usd",
                       "invoice_date"]].rename(columns={"invoice_date": "latest_invoice_date"})
    accounts["current_mrr_usd"] = accounts["mrr_usd"].where(~accounts["churned"].fillna(False), 0.0)
    accounts = accounts.drop(columns="mrr_usd").reset_index(drop=True)
    report["accounts"] = len(accounts)
    report["account_names"] = int(df["account_name"].nunique())

    report["rows_out"] = len(df)
    report["revenue_usd_paid_and_refunded"] = round(float(df.loc[df["is_revenue"], "amount_usd"].sum()), 2)

    out_cols = ["invoice_id", "account_id", "account_name", "contact_email", "email_valid", "region",
                "industry", "plan", "billing_cycle", "seats", "list_price_usd", "discount_pct",
                "currency", "amount_local", "fx_rate", "amount_usd", "mrr_usd",
                "amount_matches_pricing", "status", "is_revenue", "payment_method",
                "signup_date", "signup_date_ambiguous", "invoice_date", "invoice_date_ambiguous",
                "invoice_year", "churned", "csat_score", "support_tickets"]
    return df[out_cols], accounts, report


# ---------------------------------------------------------------- io

def write_outputs(invoices: pd.DataFrame, accounts: pd.DataFrame, report: dict, cfg: dict) -> None:
    paths = cfg["paths"]
    clean_csv = resolve(paths["clean_csv"])
    clean_csv.parent.mkdir(parents=True, exist_ok=True)

    invoices.to_csv(clean_csv, index=False, date_format="%Y-%m-%d")
    log.info("Wrote %s (%d rows)", clean_csv, len(invoices))

    if paths.get("sqlite_db"):
        db = resolve(paths["sqlite_db"])
        db.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db) as con:
            for name, frame in [("invoices", invoices), ("accounts", accounts)]:
                f = frame.copy()
                for c in f.select_dtypes(include=["datetime64"]).columns:
                    f[c] = f[c].dt.strftime("%Y-%m-%d")
                f.to_sql(name, con, if_exists="replace", index=False)
        log.info("Wrote %s (tables: invoices, accounts)", db)

    if paths.get("report_json"):
        rp = resolve(paths["report_json"])
        rp.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        log.info("Wrote %s", rp)


def print_report(r: dict) -> None:
    lines = [
        "",
        "================ CLEANING REPORT ================",
        f"Rows in:                               {r['rows_in']}",
        f"Exact duplicates dropped:              {r['exact_duplicates_dropped']}",
        f"Conflicting duplicate invoice_ids:     {r['conflicting_duplicate_groups']}"
        f"  (status really differs in {r['conflicting_duplicate_groups_status_differs']})",
        f"Rows dropped resolving those:          {r['conflicting_duplicates_dropped']}",
        f"Rows out (one per invoice_id):         {r['rows_out']}",
        f"Ambiguous invoice dates (dd-mm, day first): {r['invoice_date_ambiguous']}",
        f"Ambiguous signup dates (dd-mm, day first):  {r['signup_date_ambiguous']}",
        f"Invoice dates in the future:           {r['invoice_date_in_future']}",
        f"Emails fixed (_at_ -> @):              {r['emails_fixed_at']}",
        f"Emails blank / still invalid:          {r['emails_blank']} / {r['emails_still_invalid']}",
        f"Paid rows with negative amount:        {r['negative_amount_on_paid']}",
        f"Amounts that don't match pricing:      {r['amount_mismatch_vs_pricing']}",
        f"Unmapped values:                       {r['unmapped_values'] or 'none'}",
        f"Accounts (account_id) / account names: {r['accounts']} / {r['account_names']}",
        f"Revenue USD (paid + refunded, net):    {r['revenue_usd_paid_and_refunded']:,.2f}",
        "=================================================",
    ]
    print("\n".join(lines))
    for w in r["warnings"]:
        log.warning(w)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clean the CloudNova invoice export.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        cfg = load_config(args.config)
        raw_path = resolve(cfg["paths"]["raw_csv"])
        if not raw_path.exists():
            raise CleaningError(f"Raw CSV not found: {raw_path}")
        raw = pd.read_csv(raw_path, dtype=str, keep_default_na=False, encoding="utf-8")
        log.info("Read %s (%d rows)", raw_path, len(raw))
        invoices, accounts, report = clean(raw, cfg)
        write_outputs(invoices, accounts, report, cfg)
        print_report(report)
    except CleaningError as exc:
        log.error("Cleaning failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
