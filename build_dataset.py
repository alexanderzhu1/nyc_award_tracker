# -*- coding: utf-8 -*-
"""
build_dataset.py

Builds data/schedule_c_awards.csv.gz: every NYC Council Schedule C expense
award BetaNYC has parsed (FY2015-present), one row per award, with each
award's spending category, funding stream, agency, sponsoring Council
Member and that member's district.

Sources
  * BetaNYC/New-York-City-Budget
      - data/fyNN/pdf/schedule_c/fyNN_sc_awards.csv   FY2018+ (body + appendices)
      - data/combined/all_years_awards.csv            FY2015-FY2017 body
      - data/recovered/schedule_c_appendix_recovered.csv
                                                      FY2015-FY2017 appendices
      - data/disclosure_council_member_crosswalk.csv  member name -> Legistar id
  * NYC Open Data "City Council Members (1999 to Present)" (uvw5-9znb)
      Legistar id -> district and term dates

Run (needs network):
    python build_dataset.py
"""

import io
import os
import re
import sys
from datetime import date

import pandas as pd
import requests

BETANYC = "https://raw.githubusercontent.com/BetaNYC/New-York-City-Budget/main/data"
ROSTER_URL = "https://data.cityofnewyork.us/resource/uvw5-9znb.json?$limit=5000"
OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "schedule_c_awards.csv.gz")

FIRST_PDF_YEAR = 2018    # years with a full PDF parse (body + appendices)
EARLY_YEARS = [2015, 2016, 2017]

STREAM_BY_SECTION = {
    "appendix_a": "Aging Discretionary",
    "appendix_b": "Local Discretionary",
    "appendix_c": "Youth Discretionary",
}
STREAM_BY_RECOVERED = {
    "appendix_a_aging": "Aging Discretionary",
    "appendix_b_local": "Local Discretionary",
    "appendix_c_youth": "Youth Discretionary",
}

# Schedule C category spellings drift year to year; fold them together.
CATEGORY_FIXES = {
    "cultural organization": "Cultural Organizations",
    "domestic violence": "Domestic Violence Services",
    "senior services": "Older Adult Services",
    "senior services initiatives": "Older Adult Services",
    "older adult services (formerly senior services)": "Older Adult Services",
    "mental health": "Mental Health Services",
    "veterans services": "Veteran Services",
    "higher education initiatives": "Higher Education",
    "youth and community development": "Youth Services",
    "public safety initiative": "Public Safety",
    "anti-gun violence initiative": "Public Safety",
    "parks and recreation": "Parks and Recreation Services",
    "health services and prevention": "Health Services",
    "anti-poverty initiative": "Anti-Poverty",
}

# Broad spending areas: exactly 8, so every area keeps its own color.
AREA_BY_CATEGORY = {
    "Aging Discretionary": "Older Adults",
    "Older Adult Services": "Older Adults",
    "Youth Discretionary": "Youth & Education",
    "Youth Services": "Youth & Education",
    "Education": "Youth & Education",
    "Higher Education": "Youth & Education",
    "Children's Services": "Youth & Education",
    "Young Women's Initiative": "Youth & Education",
    "Health Services": "Health & Human Services",
    "Mental Health Services": "Health & Human Services",
    "Food Initiatives": "Health & Human Services",
    "Anti-Poverty": "Health & Human Services",
    "Housing": "Health & Human Services",
    "Homeless Services": "Health & Human Services",
    "Veteran Services": "Health & Human Services",
    "Criminal Justice Services": "Public Safety & Justice",
    "Public Safety": "Public Safety & Justice",
    "Community Safety and Victim Services": "Public Safety & Justice",
    "Domestic Violence Services": "Public Safety & Justice",
    "Legal Services": "Legal & Immigrant Services",
    "Immigrant Services": "Legal & Immigrant Services",
    "Cultural Organizations": "Arts, Culture & Parks",
    "Libraries": "Arts, Culture & Parks",
    "Environmental Initiatives": "Arts, Culture & Parks",
    "Parks and Recreation Services": "Arts, Culture & Parks",
    "Community Development": "Community & Economic Development",
    "Small Business Services and Workforce Development": "Community & Economic Development",
    # Not tied to one service area: general member, Speaker and delegation funds
    "Local Discretionary": "General Discretionary (Local, Speaker, Borough)",
    "Speaker's Initiative to Address Citywide Needs": "General Discretionary (Local, Speaker, Borough)",
    "Boroughwide Needs": "General Discretionary (Local, Speaker, Borough)",
    "Government Officials": "General Discretionary (Local, Speaker, Borough)",
}

# The Open Data roster leaves district blank for a few members.
# Legistar person id -> district.
DISTRICT_OVERRIDES = {
    "7805": 9,    # Kristin Richardson Jordan
    "7807": 13,   # Marjorie Velazquez
    "7830": 47,   # Ari Kagan
}
# Members whose district changed with the 2023 redistricting: roster office id -> district.
OFFICE_DISTRICT_OVERRIDES = {
    "3789": 43,   # Justin L. Brannan, 2018-2021
    "4480": 43,   # Justin L. Brannan, 2022-2023
    "5218": 47,   # Justin L. Brannan, 2024-2025 (moved to District 47)
}
# (fiscal year, name as printed) -> (member, district), where the roster can't decide.
NAME_OVERRIDES = {
    # Two "Diaz" members were seated on July 1, 2021. Darma V. Diaz (District 37) is printed with
    # her first name; plain "Diaz" is Ruben Diaz Sr., and District 18 has no other awards that year.
    (2022, "diaz"): ("Ruben Diaz, Sr.", 18),
    # Carl Wilson succeeded Erik Bottcher in District 3 in 2026 and is not in the Open Data roster
    # yet. His FY2027 awards are printed "Council District 3".
    (2027, "wilson"): ("Carl Wilson", 3),
    # Misspelled in the FY2022 PDF.
    (2022, "rodrigiez"): ("Ydanis A. Rodriguez", 10),
}

AGENCY_ALIASES = {"DOHMH": "DHMH", "HRA": "DSS/HRA", "HRA/DSS": "DSS/HRA", "DSBS": "SBS", "NYPL-R": "NYPL"}

BOROUGHS = ["Manhattan", "Bronx", "Brooklyn", "Queens", "Staten Island"]


def borough_for_district(d):
    if d is None or pd.isna(d):
        return None
    d = int(d)
    if d <= 10:
        return "Manhattan"
    if d <= 18:
        return "Bronx"
    if d <= 32:
        return "Queens"
    if d <= 48:
        return "Brooklyn"
    return "Staten Island"


def fetch_csv(url, **kw):
    print("  GET", url, file=sys.stderr)
    r = requests.get(url, timeout=180)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text), dtype=str, **kw)


def clean_text(s):
    if s is None or (isinstance(s, float) and pd.isna(s)):
        return ""
    s = str(s).replace("’", "'").replace("‘", "'").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()


def canon_category(raw):
    c = clean_text(raw)
    if not c:
        return ""
    fixed = CATEGORY_FIXES.get(c.lower())
    if fixed:
        return fixed
    # ALL-CAPS early-year labels -> Title Case
    if c.isupper():
        c = c.title().replace(" And ", " and ").replace("'S", "'s")
    return c


def to_amount(s):
    return pd.to_numeric(pd.Series(s).astype(str).str.replace(r"[$,\s]", "", regex=True), errors="coerce")


# ------------------------------------------------------------------
# LOADERS
# ------------------------------------------------------------------
def load_pdf_years():
    frames = []
    y = FIRST_PDF_YEAR
    while True:
        url = f"{BETANYC}/fy{y % 100:02d}/pdf/schedule_c/fy{y % 100:02d}_sc_awards.csv"
        try:
            d = fetch_csv(url)
        except requests.HTTPError:
            break
        d = d.rename(columns={"org": "organization"})
        d["fiscal_year"] = y
        d["stream"] = d["section"].map(STREAM_BY_SECTION).fillna("")
        frames.append(d)
        y += 1
    df = pd.concat(frames, ignore_index=True)
    return pd.DataFrame({
        "fiscal_year": df["fiscal_year"],
        "section": df["section"],
        "stream": df["stream"],
        "category": df["category"],
        "initiative": df["initiative"],
        "member": df["member"],
        "sponsor": df["sponsor"],
        "delegation": df["delegation"],
        "organization": df["organization"],
        "ein": df["ein"],
        "amount": df["amount"],
        "agency": df["agency"],
        "purpose": df["purpose"],
        "source": "BetaNYC Schedule C PDF parse",
    })


def load_early_years():
    body = fetch_csv(f"{BETANYC}/combined/all_years_awards.csv")
    body["fiscal_year"] = pd.to_numeric(body["year"].str.replace("FY", ""), errors="coerce") + 2000
    body = body[body["fiscal_year"].isin(EARLY_YEARS)]
    body_df = pd.DataFrame({
        "fiscal_year": body["fiscal_year"].astype(int),
        "section": "body",
        "stream": "",
        "category": body["category_canonical"],
        "initiative": body["initiative_canonical"],
        "member": body["member"],
        "sponsor": None,
        "delegation": None,
        "organization": body["organization"],
        "ein": body["ein"],
        "amount": body["amount"],
        "agency": body["agency"],
        "purpose": body["purpose"],
        "source": "BetaNYC combined Schedule C",
    })

    app = fetch_csv(f"{BETANYC}/recovered/schedule_c_appendix_recovered.csv")
    app["fiscal_year"] = pd.to_numeric(app["fiscal_year"], errors="coerce")
    app = app[app["fiscal_year"].isin(EARLY_YEARS)]
    app_df = pd.DataFrame({
        "fiscal_year": app["fiscal_year"].astype(int),
        "section": app["stream"].str.extract(r"^(appendix_[abc])")[0],
        "stream": app["stream"].map(STREAM_BY_RECOVERED).fillna(""),
        "category": None,
        "initiative": None,
        "member": app["member"],
        "sponsor": None,
        "delegation": None,
        "organization": app["organization"],
        "ein": app["ein"],
        "amount": app["amount"],
        "agency": app["agency"],
        "purpose": app["purpose"],
        "source": "BetaNYC appendix recovered from Council disclosure",
    })

    # Awards the old parser merged into a neighbouring row (DATA-ANOMALIES §20), recovered by
    # BetaNYC and confirmed against the Council's disclosure. FY2018+ are covered by the re-parse.
    ab = fetch_csv(f"{BETANYC}/recovered/schedule_c_absorbed_awards.csv")
    ab["fiscal_year"] = pd.to_numeric(ab["fiscal_year"], errors="coerce")
    ab = ab[ab["fiscal_year"].isin(EARLY_YEARS) & (ab["disclosure_confirmed"] == "yes")]
    ab_df = pd.DataFrame({
        "fiscal_year": ab["fiscal_year"].astype(int),
        "section": "body",
        "stream": "",
        "category": ab["category"],
        "initiative": ab["initiative"],
        "member": ab["member"],
        "sponsor": None,
        "delegation": None,
        "organization": ab["organization"],
        "ein": ab["ein"],
        "amount": ab["amount"],
        "agency": ab["agency"],
        "purpose": ab["purpose"],
        "source": "BetaNYC absorbed award recovered from merged row",
    })
    return pd.concat([body_df, app_df, ab_df], ignore_index=True)


def load_member_lookup():
    """Return resolve(fy, name) -> (full_name, district) or None."""
    xw = fetch_csv(f"{BETANYC}/disclosure_council_member_crosswalk.csv")
    xw = xw[xw["council_member_type"] == "member"]
    xw_map = {
        (int(r.fiscal_year), clean_text(r.council_member).lower()): r.council_member_id
        for r in xw.itertuples()
    }

    print("  GET", ROSTER_URL, file=sys.stderr)
    roster = pd.DataFrame(requests.get(ROSTER_URL, timeout=120).json())
    roster["term_start"] = pd.to_datetime(roster["term_start"]).dt.date
    roster["term_end"] = pd.to_datetime(roster["term_end"]).dt.date
    roster["district"] = pd.to_numeric(roster["district"], errors="coerce")
    roster["district"] = roster["district"].fillna(roster["council_member_id"].map(DISTRICT_OVERRIDES))
    roster["district"] = roster["office_id"].map(OFFICE_DISTRICT_OVERRIDES).fillna(roster["district"])
    roster = roster[roster["district"].notna()]

    def seated(fy):
        # Schedule C for FY N is adopted in June of N-1 and run from July 1, N-1.
        d = date(fy - 1, 7, 1)
        return roster[(roster.term_start <= d) & (roster.term_end >= d)]

    def surname_key(full):
        parts = re.sub(r",?\s+(Jr|Sr|III|II)\.?$", "", full).split()
        return parts[-1].lower() if parts else ""

    cache = {}

    def resolve(fy, name):
        name = clean_text(name)
        key = (fy, name.lower())
        if key in cache:
            return cache[key]
        if key in NAME_OVERRIDES:
            cache[key] = NAME_OVERRIDES[key]
            return cache[key]
        out = None
        seats = seated(fy)
        mid = xw_map.get(key)
        if mid:
            hit = seats[seats.council_member_id == mid]
            if hit.empty:
                hit = roster[roster.council_member_id == mid].sort_values("term_start")
            if not hit.empty:
                h = hit.iloc[-1]
                out = (h["name"], int(h["district"]))
        if out is None and name:
            # Fallback: surname (optionally with first initial, e.g. "J. Sanchez")
            m = re.match(r"^([A-Z])\.\s*(.+)$", name)
            initial, surname = (m.group(1), m.group(2)) if m else (None, name)
            surname = surname.lower()
            norm = lambda s: re.sub(r"[^a-z]", "", s.lower()
                                    .replace("á", "a").replace("é", "e").replace("í", "i")
                                    .replace("ó", "o").replace("ú", "u").replace("ñ", "n"))
            cands = seats[seats["name"].map(lambda n: norm(surname_key(n)) == norm(surname)
                                            or norm(n).endswith(norm(surname)))]
            if initial:
                cands = cands[cands["name"].str.startswith(initial)]
            if cands["council_member_id"].nunique() == 1:
                h = cands.iloc[0]
                out = (h["name"], int(h["district"]))
        cache[key] = out
        return out

    return resolve


CAUCUS_WORDS = ("caucus", "jewish", "lgbt", "women's", "blac", "irish", "italian",
                "progressive", "animal", "asian", "latino", "black")


def attribute(fy, member, sponsor, delegation, resolve):
    """Return (member_name, district, attribution) for one award."""
    def one(name):
        name = clean_text(name)
        low = name.lower()
        if not name:
            return None
        if low == "speaker":
            return ("", None, "Speaker")
        if low == "citywide":
            return ("", None, "Citywide (no member)")
        m = re.match(r"^cd\s*(\d{1,2})$", low)
        if m:  # vacant seat, e.g. "CD28"
            return (f"District {int(m.group(1))} (vacant seat)", int(m.group(1)), "Council Member")
        boro = next((b for b in BOROUGHS if low.startswith(b.lower())), None)
        if boro:
            return ("", None, f"{boro} Delegation")
        if any(w in low for w in CAUCUS_WORDS):
            return (name, None, "Caucus")
        hit = resolve(fy, name)
        if hit:
            return (hit[0], hit[1], "Council Member")
        return (name, None, "Member (district unresolved)")

    def split(s):
        return [p for p in re.split(r"[;,&]| and ", clean_text(s)) if p.strip()]

    primary = one(member)
    # Speaker's Initiative rows name the requesting member(s) in "sponsor"
    if (primary is None or primary[2] == "Speaker") and sponsor:
        parts = split(sponsor)
        if len(parts) == 1:
            return one(parts[0])
        return ("", None, "Multiple members")
    if primary is None and delegation:
        return one(delegation)
    if primary is None:
        return ("", None, "Citywide (no member)")
    if primary[2] == "Member (district unresolved)" and len(split(member)) > 1:
        return ("", None, "Multiple members")
    return primary


def initiative_key(s):
    s = clean_text(s).lower()
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"\b(initiative|the)\b", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def load_initiative_agencies():
    """Schedule C lists the agency once per initiative, not on each award row.
    Return fill(fy, initiative) -> agency label or ""."""
    ini = fetch_csv(f"{BETANYC}/combined/all_years_initiatives.csv")
    ini["fy"] = pd.to_numeric(ini["year"].str.replace("FY", ""), errors="coerce") + 2000
    ini = ini[ini["agencies"].notna()].sort_values("fy")
    by_year, any_year = {}, {}
    for r in ini.itertuples():
        agencies = [a.strip().upper() for a in r.agencies.split(",") if a.strip()]
        label = agencies[0] if len(agencies) == 1 else "Multiple agencies"
        for name in (r.initiative, r.initiative_canonical):
            k = initiative_key(name)
            if k:
                by_year[(int(r.fy), k)] = label
                any_year[k] = label   # sorted by year, so the latest wins

    def fill(fy, initiative):
        k = initiative_key(initiative)
        return by_year.get((fy, k)) or any_year.get(k, "")

    return fill


# ------------------------------------------------------------------
# BUILD
# ------------------------------------------------------------------
def build():
    print("Downloading Schedule C award files ...", file=sys.stderr)
    df = pd.concat([load_early_years(), load_pdf_years()], ignore_index=True)

    for c in ["category", "initiative", "member", "sponsor", "delegation",
              "organization", "agency", "purpose", "stream", "section"]:
        df[c] = df[c].map(clean_text)
    df["amount"] = to_amount(df["amount"]).values
    df = df[df["amount"].notna() & (df["amount"] > 0)]

    # Category: appendix rows have none in the PDF; label them by stream.
    df["category"] = df["category"].map(canon_category)
    df.loc[df["category"] == "", "category"] = df["stream"]
    df.loc[df["category"] == "", "category"] = "Uncategorized"

    # Funding stream
    is_speaker = df["category"].str.startswith("Speaker's Initiative")
    df.loc[(df["stream"] == "") & is_speaker, "stream"] = "Speaker's Initiative"
    df.loc[(df["stream"] == "") & (df["category"] == "Boroughwide Needs"), "stream"] = "Borough Delegation"
    df.loc[df["stream"] == "", "stream"] = "Citywide Initiative"

    df["spending_area"] = df["category"].map(AREA_BY_CATEGORY).fillna("General Discretionary (Local, Speaker, Borough)")

    # Agency: appendices are fixed by definition; initiatives carry it per initiative
    df.loc[(df["agency"] == "") & (df["stream"] == "Aging Discretionary"), "agency"] = "DFTA"
    df.loc[(df["agency"] == "") & (df["stream"] == "Youth Discretionary"), "agency"] = "DYCD"
    fill = load_initiative_agencies()
    blank = (df["agency"] == "") & (df["initiative"] != "")
    df.loc[blank, "agency"] = [fill(int(y), i) for y, i in zip(df.loc[blank, "fiscal_year"], df.loc[blank, "initiative"])]

    # Who the award is attributed to
    print("Resolving Council Members to districts ...", file=sys.stderr)
    resolve = load_member_lookup()
    names, districts, attrib = [], [], []
    for r in df.itertuples():
        n, d, a = attribute(int(r.fiscal_year), r.member, r.sponsor, r.delegation, resolve)
        names.append(n), districts.append(d), attrib.append(a)
    df["member_name"] = names
    df["district"] = pd.array(districts, dtype="Int64")
    df["attribution"] = attrib
    df["borough"] = df["district"].map(borough_for_district)
    deleg_boro = df["attribution"].str.extract(r"^(.+) Delegation$")[0]
    df["borough"] = df["borough"].fillna(deleg_boro)

    cols = ["fiscal_year", "stream", "spending_area", "category", "initiative",
            "attribution", "member_name", "district", "borough",
            "organization", "ein", "amount", "agency", "purpose", "source"]
    df = df[cols].sort_values(["fiscal_year", "stream", "category", "organization"])

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    df["agency"] = df["agency"].str.upper().replace(AGENCY_ALIASES)
    # Slash lists ("DOE/DYCD") mean the award is split across agencies
    df.loc[df["agency"].str.contains("/") & (df["agency"] != "DSS/HRA"), "agency"] = "MULTIPLE AGENCIES"
    df["agency"] = df["agency"].replace({"MULTIPLE AGENCIES": "Multiple agencies"})
    df.to_csv(OUT_PATH, index=False, compression="gzip")

    # Summary
    print(f"\nWrote {len(df):,} awards to {OUT_PATH}", file=sys.stderr)
    s = df.groupby("fiscal_year").agg(awards=("amount", "size"), dollars=("amount", "sum"),
                                      with_district=("district", lambda x: x.notna().mean()))
    s["dollars"] = (s["dollars"] / 1e6).round(1).astype(str) + "M"
    s["with_district"] = (s["with_district"] * 100).round(0).astype(int).astype(str) + "%"
    print(s.to_string(), file=sys.stderr)
    print(df["attribution"].value_counts().to_string(), file=sys.stderr)
    no_agency = df.loc[df["agency"].isin(["", "UNSPECIFIED"]) | df["agency"].isna(), "amount"].sum()
    print(f"Dollars with no agency: {no_agency / df['amount'].sum():.1%}", file=sys.stderr)
    unresolved = df[df.attribution == "Member (district unresolved)"]
    if len(unresolved):
        print("\nUnresolved member names:", file=sys.stderr)
        print(unresolved.groupby(["fiscal_year", "member_name"]).size().to_string(), file=sys.stderr)


if __name__ == "__main__":
    build()
