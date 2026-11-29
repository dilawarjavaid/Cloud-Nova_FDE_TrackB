"""Eval cases for the cleaning rules in specs/clean_invoices_spec.md.

Each case builds a tiny raw frame, runs app.clean.clean() on it and checks one rule.
The last cases check the real pipeline outputs in data/clean/ (run `python -m app.clean` first).

Run from the repo root:
    python -m evals.run_cleaning_evals

Exit code is 0 only when every case passes.
"""

from __future__ import annotations

import sqlite3
import sys
import traceback
from typing import Callable

import pandas as pd

from app.clean import DEFAULT_CONFIG, CleaningError, clean, load_config, resolve

CFG = load_config(DEFAULT_CONFIG)
CASES: list[tuple[str, Callable[[], None]]] = []


def case(rule: str):
    """Register an eval case under the spec rule it checks."""
    def wrap(fn):
        CASES.append((f"{rule}: {fn.__name__}", fn))
        return fn
    return wrap


def row(**over) -> dict:
    """One valid raw row (starter, 2 seats, monthly, USD 98.00, paid). Override any field."""
    base = {
        "invoice_id": "INV-1", "account_id": "ACC-1", "account_name": "Acme",
        "contact_email": "a@acme.com", "region": "NA", "industry": "Retail",
        "plan": "Starter", "billing_cycle": "monthly", "seats": "2", "currency": "USD",
        "amount": "98.00", "discount_pct": "0", "status": "Paid", "payment_method": "ach",
        "signup_date": "2024-01-01", "invoice_date": "2024-02-01", "churned": "N",
        "csat_score": "4", "support_tickets": "0",
    }
    base.update(over)
    return base


def run(*rows: dict):
    return clean(pd.DataFrame(list(rows), dtype=str), CFG)


def expect_error(rows: list[dict], *must_contain: str) -> None:
    try:
        run(*rows)
    except CleaningError as exc:
        msg = str(exc)
        for s in must_contain:
            assert s in msg, f"error should mention {s!r}: {msg}"
        return
    raise AssertionError("expected CleaningError, pipeline succeeded")


# ---------------------------------------------------------------- rule 9: dedup

@case("rule 9")
def refunded_beats_paid():
    inv, _, _ = run(row(status="Paid", amount="98.00"), row(status="refund", amount="-98.00"))
    assert len(inv) == 1 and inv.iloc[0]["status"] == "refunded", inv[["status", "amount_usd"]]
    assert inv.iloc[0]["amount_usd"] == -98.0


@case("rule 9")
def paid_beats_pending_failed_void():
    inv, _, _ = run(row(status="void", amount="1"), row(status="failed", amount="2"),
                    row(status="pending", amount="3"), row(status="success", amount="98.00"))
    assert inv.iloc[0]["status"] == "paid"


@case("rule 9")
def same_status_latest_invoice_date_wins():
    inv, _, _ = run(row(status="Paid", invoice_date="2024-02-01", amount="1.00"),
                    row(status="complete", invoice_date="2024-03-01", amount="2.00"))
    assert inv.iloc[0]["amount_usd"] == 2.0, inv[["invoice_date", "amount_usd"]]


@case("rule 9")
def same_status_same_date_first_in_file_wins():
    inv, _, _ = run(row(status="Paid", amount="1.00"), row(status="complete", amount="2.00"))
    assert inv.iloc[0]["amount_usd"] == 1.0


@case("rule 9")
def exact_copies_dropped_and_counted():
    inv, _, rep = run(row(), row())
    assert len(inv) == 1 and rep["exact_duplicates_dropped"] == 1


# ---------------------------------------------------------------- rule 8: dates

@case("rule 8")
def dash_date_is_day_first_and_ambiguous():
    inv, _, rep = run(row(invoice_date="03-04-2024"))
    assert inv.iloc[0]["invoice_date"] == pd.Timestamp("2024-04-03")
    assert bool(inv.iloc[0]["invoice_date_ambiguous"]) and rep["invoice_date_ambiguous"] == 1


@case("rule 8")
def equal_day_and_month_not_ambiguous():
    inv, _, rep = run(row(invoice_date="05-05-2024"))
    assert not bool(inv.iloc[0]["invoice_date_ambiguous"]) and rep["invoice_date_ambiguous"] == 0


@case("rule 8")
def slash_date_is_month_first():
    inv, _, _ = run(row(invoice_date="01/05/2024"))
    assert inv.iloc[0]["invoice_date"] == pd.Timestamp("2024-01-05")


# ---------------------------------------------------------------- rule 16: as_of_date

@case("rule 16")
def future_count_uses_as_of_date():
    asof = CFG["as_of_date"]
    after = (asof + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    on = asof.strftime("%Y-%m-%d")
    inv, _, rep = run(row(invoice_id="INV-1", invoice_date=on),
                      row(invoice_id="INV-2", invoice_date=after))
    assert rep["invoice_date_in_future"] == 1 and rep["as_of_date"] == on
    assert len(inv) == 2, "future-dated invoices are counted, not dropped"


# ---------------------------------------------------------------- rules 13-15

@case("rule 13")
def payment_method_mapped_blank_stays_null():
    inv, _, _ = run(row(invoice_id="INV-1", payment_method="Wire Transfer"),
                    row(invoice_id="INV-2", payment_method="Credit Card"),
                    row(invoice_id="INV-3", payment_method=""))
    pm = inv.set_index("invoice_id")["payment_method"]
    assert pm["INV-1"] == "wire" and pm["INV-2"] == "credit_card" and pd.isna(pm["INV-3"])


@case("rule 14")
def invalid_region_raises_naming_value():
    expect_error([row(region="Europe")], "region", "EUROPE")


@case("rule 14")
def blank_region_raises():
    expect_error([row(region="")], "region", "<blank>")


@case("rule 15")
def csat_out_of_range_raises():
    expect_error([row(csat_score="6")], "csat_score", "6")
    expect_error([row(csat_score="0")], "csat_score", "0")


@case("rule 15")
def csat_non_integer_raises():
    expect_error([row(csat_score="4.5")], "csat_score", "4.5")


@case("rule 15")
def blank_industry_and_csat_stay_null():
    inv, _, _ = run(row(industry="", csat_score=""))
    assert pd.isna(inv.iloc[0]["industry"]) and pd.isna(inv.iloc[0]["csat_score"])


@case("rule 17")
def support_tickets_blank_negative_or_fractional_raises():
    expect_error([row(support_tickets="")], "support_tickets", "<blank>")
    expect_error([row(support_tickets="-1")], "support_tickets", "-1")
    expect_error([row(support_tickets="2.5")], "support_tickets", "2.5")
    inv, _, _ = run(row(support_tickets="0"))
    assert inv.iloc[0]["support_tickets"] == 0


# ---------------------------------------------------------------- fail loudly (CLAUDE.md)

@case("fail loudly")
def non_numeric_seats_raises():
    expect_error([row(seats="two")], "seats", "two")


@case("fail loudly")
def blank_discount_raises():
    expect_error([row(discount_pct="")], "discount_pct", "<blank>")


@case("fail loudly")
def blank_status_error_names_blank():
    expect_error([row(status="")], "status", "<blank>")


# ---------------------------------------------------------------- rules 11-12

@case("rule 11")
def mrr_same_for_annual():
    inv, _, _ = run(row(plan="pro", billing_cycle="yearly", seats="3", discount_pct="10",
                        amount="2673.00"))
    assert inv.iloc[0]["mrr_usd"] == round(99 * 3 * 0.9, 2)


@case("rule 12")
def account_from_latest_invoice_current_mrr_zero_if_churned():
    _, acc, _ = run(row(invoice_id="INV-1", invoice_date="2024-01-01", plan="pro", churned="N"),
                    row(invoice_id="INV-2", invoice_date="2024-06-01", plan="starter", churned="Y"),
                    row(invoice_id="INV-3", account_id="ACC-2", churned="no"))
    a = acc.set_index("account_id")
    assert a.loc["ACC-1", "plan"] == "starter" and bool(a.loc["ACC-1", "churned"])
    assert a.loc["ACC-1", "current_mrr_usd"] == 0.0
    assert a.loc["ACC-2", "current_mrr_usd"] == 98.0


# ---------------------------------------------------------------- real outputs

@case("output")
def sqlite_has_invoices_and_accounts_tables():
    db = resolve(CFG["paths"]["sqlite_db"])
    assert db.exists(), f"{db} missing - run python -m app.clean first"
    with sqlite3.connect(db) as con:
        names = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        assert {"invoices", "accounts"} <= names, names
        n, distinct = con.execute("select count(*), count(distinct invoice_id) from invoices").fetchone()
        assert n == distinct, "invoice_id not unique in invoices"


@case("output")
def report_future_count_is_95():
    import json
    rep = json.loads(resolve(CFG["paths"]["report_json"]).read_text(encoding="utf-8"))
    assert rep["as_of_date"] == "2026-11-29" and rep["invoice_date_in_future"] == 95, rep


def main() -> int:
    failed = 0
    for name, fn in CASES:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception:  # noqa: BLE001 - report every failure, keep going
            failed += 1
            print(f"FAIL  {name}")
            print("      " + traceback.format_exc().strip().replace("\n", "\n      "))
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
