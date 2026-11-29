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
    """Load settings.yaml and check every key the spec rules depend on is present."""
    if not path.exists():
        raise CleaningError(f"Config file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    for key in ["paths", "list_price_usd", "months_billed", "fx_to_usd", "plan_map",
                "status_map", "billing_cycle_map", "status_priority", "revenue_statuses",
                "date_formats", "churned_true", "churned_false", "valid_regions",
                "csat_range", "support_tickets_min", "as_of_date"]:
        if key not in cfg:
            raise CleaningError(f"Config is missing required key '{key}'")
    try:
        cfg["as_of_date"] = pd.Timestamp(str(cfg["as_of_date"]))
    except ValueError as exc:
        raise CleaningError(f"Config as_of_date is not a date: {cfg['as_of_date']!r}") from exc
    return cfg


def resolve(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else REPO_ROOT / path


def invert(mapping: dict[str, list[str]]) -> dict[str, str]:
    """{canonical: [variants]} -> {variant: canonical}."""
    return {str(v).strip().lower(): canon for canon, variants in mapping.items() for v in variants}


# ---------------------------------------------------------------- helpers

def norm_text(s: pd.Series) -> pd.Series:
    """Spec rule 1: trim and lowercase before mapping."""
    return s.astype("string").str.strip().str.lower()


def value_counts(s: pd.Series) -> dict[str, int]:
    """Counts of each offending value, blanks included and shown as '<blank>', so errors name the value."""
    return {("<blank>" if pd.isna(k) else str(k)): int(v)
            for k, v in s.value_counts(dropna=False).items()}


def map_category(s: pd.Series, mapping: dict, col: str, report: dict, allow_blank=False) -> pd.Series:
    """Spec rules 2-4 and 13: map dirty variants to a canonical value; record anything unmapped."""
    lookup = invert(mapping)
    raw = norm_text(s)
    out = raw.map(lookup)
    bad = raw[out.isna() & ~(allow_blank & (raw.fillna("") == ""))]
    if len(bad):
        report["unmapped_values"][col] = value_counts(bad)
    return out


def parse_numeric(s: pd.Series, col: str, report: dict, *, required: bool,
                  integer: bool, valid_range: tuple[float, float] | None = None) -> pd.Series:
    """Parse a numeric column, recording (never coercing away) bad values.

    Non-numeric values are always recorded. Blanks are recorded when `required`.
    Non-integers are recorded when `integer`. Values outside `valid_range` are recorded
    (spec rule 15 for csat_score, rule 17 for support_tickets).
    """
    num = pd.to_numeric(s, errors="coerce")
    bad = s.notna() & num.isna()
    if required:
        bad |= s.isna()
    if integer:
        bad |= num.notna() & (num % 1 != 0)
    if valid_range is not None:
        lo, hi = valid_range
        bad |= num.notna() & ((num < lo) | (num > hi))
    if bad.any():
        report["unmapped_values"][col] = value_counts(s[bad])
    num = num.where(~bad)
    return num.round().astype("Int64") if integer else num.astype("Float64")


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


def resolve_duplicates(df: pd.DataFrame, status_priority: list[str], report: dict) -> pd.DataFrame:
    """Spec rule 9: keep one row per invoice_id.

    Order of preference: status earliest in `status_priority` (refunded > paid > ...),
    then latest invoice_date, then first in file. Expects `df` in file order (exact
    duplicates already dropped) with parsed, canonical `status` and `invoice_date`.
    """
    priority = {s: i for i, s in enumerate(status_priority)}
    df = df.reset_index(drop=True)
    df["_rank"] = df["status"].map(priority).fillna(len(priority))
    df["_row"] = range(len(df))
    dup_mask = df["invoice_id"].duplicated(keep=False)
    groups = df[dup_mask].groupby("invoice_id")
    report["conflicting_duplicate_groups"] = int(groups.ngroups)
    report["conflicting_duplicate_groups_status_differs"] = int((groups["status"].nunique() > 1).sum())
    before = len(df)
    df = (df.sort_values(["invoice_id", "_rank", "invoice_date", "_row"],
                         ascending=[True, True, False, True], na_position="last", kind="stable")
            .drop_duplicates("invoice_id", keep="first")
            .drop(columns=["_rank", "_row"])
            .reset_index(drop=True))
    report["conflicting_duplicates_dropped"] = before - len(df)
    return df


def parse_date(raw, formats: list[str]) -> tuple[date | None, bool]:
    """Spec rule 8. Return (date, is_ambiguous).

    Ambiguous = dd-mm-yyyy where both parts <= 12 and differ (equal day and month is not ambiguous).
    """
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
        report["unmapped_values"]["currency"] = value_counts(bad_ccy)

    # Spec rule 14: region must be one of the configured values.
    df["region"] = df["region"].str.upper()
    valid_regions = [str(r).upper() for r in cfg["valid_regions"]]
    bad_region = df.loc[~df["region"].isin(valid_regions), "region"]
    if len(bad_region):
        report["unmapped_values"]["region"] = value_counts(bad_region)

    churn_map = {**{v: True for v in cfg["churned_true"]}, **{v: False for v in cfg["churned_false"]}}
    churn_raw = norm_text(df["churned"])
    df["churned"] = churn_raw.map(churn_map).astype("boolean")
    bad_churn = churn_raw[df["churned"].isna()]
    if len(bad_churn):
        report["unmapped_values"]["churned"] = value_counts(bad_churn)

    # 3. Emails: fix '_at_', lowercase, flag what is still invalid.
    email = df["contact_email"].str.lower()
    report["emails_fixed_at"] = int(email.str.contains("_at_", na=False).sum())
    email = email.str.replace("_at_", "@", regex=False)
    df["contact_email"] = email
    df["email_valid"] = email.fillna("").map(lambda e: bool(EMAIL_RE.match(e))).astype("boolean")
    df.loc[email.isna(), "email_valid"] = pd.NA
    report["emails_blank"] = int(email.isna().sum())
    report["emails_still_invalid"] = int((df["email_valid"] == False).sum())  # noqa: E712

    # 4. Numbers. Bad values are recorded and fail the run below, never coerced to null.
    # seats and discount_pct are required by rule 11 (mrr_usd). csat_score: rule 15.
    # support_tickets: rule 17 (whole number >= support_tickets_min, never null).
    df["seats"] = parse_numeric(df["seats"], "seats", report, required=True, integer=True)
    df["discount_pct"] = parse_numeric(df["discount_pct"], "discount_pct", report,
                                       required=True, integer=False)
    lo, hi = cfg["csat_range"]
    df["csat_score"] = parse_numeric(df["csat_score"], "csat_score", report, required=False,
                                     integer=True, valid_range=(lo, hi))
    df["support_tickets"] = parse_numeric(df["support_tickets"], "support_tickets", report,
                                          required=True, integer=True,
                                          valid_range=(cfg["support_tickets_min"], float("inf")))

    # 5. Amount -> amount_local (keeps sign) -> amount_usd.
    df["amount_local"] = df["amount"].map(parse_amount).astype("Float64")
    bad_amt = df.loc[df["amount_local"].isna(), "amount"]
    if len(bad_amt):
        report["unmapped_values"]["amount"] = value_counts(bad_amt)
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
            report["unmapped_values"][col] = value_counts(bad)
        df[f"{col}_ambiguous"] = parsed.map(lambda t: t[1]).astype("boolean")
        df[col] = pd.to_datetime(parsed.map(lambda t: t[0]), errors="coerce")
        report[f"{col}_ambiguous"] = int(df[f"{col}_ambiguous"].sum())

    # Fail loudly before deduplicating on bad data.
    if report["unmapped_values"] and cfg.get("fail_on_unmapped", True):
        raise CleaningError("Unmapped values found (add them to config/settings.yaml or fix the "
                            f"spec): {json.dumps(report['unmapped_values'], default=str)}")

    # 7. Conflicting duplicates (spec rule 9).
    df = resolve_duplicates(df, cfg["status_priority"], report)

    # Spec rule 16: future-dated invoices are counted against a fixed as_of_date, not dropped.
    report["as_of_date"] = cfg["as_of_date"].date().isoformat()
    report["invoice_date_in_future"] = int((df["invoice_date"] > cfg["as_of_date"]).sum())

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
    if len(pos_refund):
        report["warnings"].append("Refunded invoices with a positive amount (would add to revenue): "
                                  f"{pos_refund['invoice_id'].tolist()}")
    report["amount_mismatch_vs_pricing"] = int((~df["amount_matches_pricing"].fillna(False)).sum())

    if df["invoice_id"].duplicated().any():
        raise CleaningError("invoice_id is still not unique after dedup")

    # 9. Accounts (spec rule 12): every column from each account's latest invoice;
    #    current_mrr_usd = mrr_usd, or 0 if churned.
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
        f"Invoice dates after {r['as_of_date']}:      {r['invoice_date_in_future']}",
        f"Emails fixed (_at_ -> @):              {r['emails_fixed_at']}",
        f"Emails blank / still invalid:          {r['emails_blank']} / {r['emails_still_invalid']}",
        f"Paid rows with negative amount:        {r['negative_amount_on_paid']}",
        f"Refunded rows with positive amount:    {r['positive_amount_on_refunded']}",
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
