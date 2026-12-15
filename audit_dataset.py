# -*- coding: utf-8 -*-
"""
audit_dataset.py

Checks data/schedule_c_awards.csv.gz against BetaNYC's own files. Run it after
build_dataset.py; it exits non-zero if any check fails.

Checks
  1. FY2018+: award rows and dollars per year equal BetaNYC's reviewed totals
     (data/pdf_years.csv, the figures BetaNYC tied to the Schedule C PDFs).
  2. FY2015-FY2017: rows and dollars equal BetaNYC's files for those years
     (Schedule C body, recovered appendices, confirmed absorbed awards).
  3. Every district 1-51 has exactly one Council Member in every year
     (a vacant seat counts as its own label).
  4. Every member name resolved to a district.

Run (needs network):
    python audit_dataset.py
"""

import io
import re
import sys

import pandas as pd
import requests

from build_dataset import BETANYC, EARLY_YEARS, OUT_PATH

failures = []


def check(ok, msg):
    print(("  PASS  " if ok else "  FAIL  ") + msg)
    if not ok:
        failures.append(msg)


def fetch_csv(path):
    r = requests.get(f"{BETANYC}/{path}", timeout=180)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text), dtype=str)


def money(s):
    return pd.to_numeric(s.astype(str).str.replace(r"[$,\s]", "", regex=True), errors="coerce")


df = pd.read_csv(OUT_PATH)
print(f"Auditing {len(df):,} awards, ${df['amount'].sum():,.0f}\n")

# 1. Reviewed PDF years
print("1. FY2018+ against BetaNYC's reviewed Schedule C totals (data/pdf_years.csv)")
py = fetch_csv("pdf_years.csv")
py = py[py["family"] == "schedule_c"].sort_values("fiscal_year")
for r in py.itertuples():
    fy = int(r.fiscal_year)
    m = re.search(r"\$([\d,]+)", r.note or "")
    want_rows, want_usd = int(r.rows), int(m.group(1).replace(",", "")) if m else None
    got = df[df["fiscal_year"] == fy]
    ok = len(got) == want_rows and want_usd is not None and abs(got["amount"].sum() - want_usd) < 1
    check(ok, f"FY{fy}: {len(got):,} rows / ${got['amount'].sum():,.0f}  "
              f"(BetaNYC: {want_rows:,} / ${want_usd:,})")

# 2. Early years
print("\n2. FY2015-FY2017 against BetaNYC's files for those years")
app = fetch_csv("recovered/schedule_c_appendix_recovered.csv")
ab = fetch_csv("recovered/schedule_c_absorbed_awards.csv")
for fy in EARLY_YEARS:
    body = fetch_csv(f"fy{fy % 100:02d}/schedule_c/fy{fy % 100:02d}_schedule_c_awards.csv")
    a = app[app["fiscal_year"] == str(fy)]
    b = ab[(ab["fiscal_year"] == str(fy)) & (ab["disclosure_confirmed"] == "yes")]
    want_rows = len(body) + len(a) + len(b)
    want_usd = money(body["amount"]).sum() + money(a["amount"]).sum() + money(b["amount"]).sum()
    got = df[df["fiscal_year"] == fy]
    ok = len(got) == want_rows and abs(got["amount"].sum() - want_usd) < 1
    check(ok, f"FY{fy}: {len(got):,} rows / ${got['amount'].sum():,.0f}  "
              f"(BetaNYC body {len(body)} + appendices {len(a)} + absorbed {len(b)} = "
              f"{want_rows:,} / ${want_usd:,.0f})")

# 3. One member per district per year
print("\n3. Districts")
mem = df[(df["attribution"] == "Council Member") & df["district"].notna()]
per = mem.groupby(["fiscal_year", "district"])["member_name"].nunique()
doubles = per[per > 1]
check(doubles.empty, "no district has two members in one year"
      + ("" if doubles.empty else f": {[(int(y), int(d)) for y, d in doubles.index]}"))
for fy, g in mem.groupby("fiscal_year"):
    missing = sorted(set(range(1, 52)) - set(g["district"].astype(int)))
    check(not missing, f"FY{fy}: all 51 districts have awards" + (f" (missing {missing})" if missing else ""))

# 4. Unresolved members
print("\n4. Member names")
unres = df[df["attribution"] == "Member (district unresolved)"]
check(unres.empty, f"{len(unres)} awards name a member with no district"
      + ("" if unres.empty else f": {sorted(set(unres['member_name']))}"))

print(f"\n{'All checks passed.' if not failures else f'{len(failures)} check(s) failed.'}")
sys.exit(1 if failures else 0)
