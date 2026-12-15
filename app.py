# -*- coding: utf-8 -*-
"""
app.py
NYC Council Schedule C Spending Explorer

Every Schedule C expense award (FY2015-present), broken down by type of
spending, over time, and by Council district.

Data: data/schedule_c_awards.csv.gz, built by build_dataset.py.

Run:
    streamlit run app.py
"""
import os

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

DATA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "schedule_c_awards.csv.gz")
OPEN_DATA_CONTRACTS_URL = "https://data.cityofnewyork.us/resource/qyyg-4tf5.json"

# Categorical palette, assigned in fixed order to a dimension's 8 largest
# groups (ranked over the whole dataset, so a filter never repaints them).
# Everything else folds into "Other" (gray).
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER = "Other"
OTHER_COLOR = "#a3a3a3"
UP_COLOR, DOWN_COLOR = "#257de0", "#ec4647"   # diverging poles (own chart, not mixed with the palette)
MAX_SLICES = len(PALETTE)

DIMENSIONS = {
    "Spending area": "spending_area",
    "Schedule C category": "category",
    "City agency": "agency",
    "Funding stream": "stream",
}
STREAM_HELP = {
    "Citywide Initiative": "Named Council initiatives (body of Schedule C)",
    "Speaker's Initiative": "Speaker's Initiative to Address Citywide Needs",
    "Local Discretionary": "Member items, Appendix B",
    "Aging Discretionary": "Member items for older adults, Appendix A",
    "Youth Discretionary": "Member items for youth, Appendix C",
    "Borough Delegation": "Boroughwide Needs, allocated by delegations",
}


# ------------------------------------------------------------------
# DATA
# ------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_awards():
    df = pd.read_csv(DATA_PATH, dtype={"ein": str, "district": "Int64"})
    for c in ["stream", "spending_area", "category", "initiative", "attribution",
              "member_name", "borough", "organization", "agency", "purpose"]:
        df[c] = df[c].fillna("")
    df.loc[df["agency"] == "", "agency"] = "Unspecified"
    return df


@st.cache_data(show_spinner=False)
def color_map(dim):
    """Fixed colors for the dimension's largest groups across all years."""
    top = load_awards().groupby(dim)["amount"].sum().sort_values(ascending=False)
    top = [g for g in top.index if g][:MAX_SLICES]
    return {g: PALETTE[i] for i, g in enumerate(top)}


@st.cache_data(show_spinner=False)
def district_members():
    df = load_awards()
    d = df[df["district"].notna() & (df["attribution"] == "Council Member")]
    latest = d.sort_values("fiscal_year").groupby("district").tail(1)
    return {int(r.district): r.member_name for r in latest.itertuples()}


def fold(series, dim):
    cmap = color_map(dim)
    return series.where(series.isin(cmap.keys()), OTHER)


def order_groups(groups, dim):
    cmap = color_map(dim)
    known = [g for g in cmap if g in groups]
    return known + ([OTHER] if OTHER in groups else [])


def colors_for(groups, dim):
    cmap = color_map(dim)
    return [cmap.get(g, OTHER_COLOR) for g in groups]


def money(x):
    x = float(x)
    if abs(x) >= 1e9:
        return f"${x / 1e9:.2f}B"
    if abs(x) >= 1e6:
        return f"${x / 1e6:.1f}M"
    if abs(x) >= 1e3:
        return f"${x / 1e3:.0f}K"
    return f"${x:,.0f}"


def fy(y):
    return f"FY{int(y)}"


# ------------------------------------------------------------------
# CHARTS
# ------------------------------------------------------------------
LAYOUT = dict(
    font=dict(family="Inter, system-ui, sans-serif", size=13),
    margin=dict(l=10, r=10, t=40, b=10),
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
    hoverlabel=dict(font_size=13),
)


def pie_chart(df, dim, year):
    g = df[df["fiscal_year"] == year].assign(group=lambda d: fold(d[dim], dim))
    totals = g.groupby("group")["amount"].sum()
    groups = order_groups(set(totals.index), dim)
    vals = [totals[x] for x in groups]
    # Hover for "Other" lists what it contains
    inner = g[g["group"] == OTHER].groupby(dim)["amount"].sum().sort_values(ascending=False)
    other_detail = "<br>".join(f"  {k or 'Unspecified'}: {money(v)}" for k, v in inner.head(8).items())
    if len(inner) > 8:
        other_detail += f"<br>  + {len(inner) - 8} more"
    hover = [money(v) + (f"<br>{other_detail}" if grp == OTHER else "") for grp, v in zip(groups, vals)]
    fig = go.Figure(go.Pie(
        labels=groups, values=vals, hole=0.55, sort=False, direction="clockwise",
        marker=dict(colors=colors_for(groups, dim), line=dict(color="white", width=2)),
        textinfo="percent", textposition="inside", insidetextorientation="horizontal",
        hovertemplate="<b>%{label}</b><br>%{customdata}<br>%{percent} of total<extra></extra>",
        customdata=hover,
    ))
    total = sum(vals)
    fig.update_layout(
        **LAYOUT, title=dict(text=fy(year), x=0.5, xanchor="center"), height=420,
        showlegend=False,
        annotations=[dict(text=f"<b>{money(total)}</b><br><span style='font-size:11px'>total</span>",
                          showarrow=False, font=dict(size=18))],
    )
    return fig


def legend_html(groups, dim):
    items = "".join(
        f"<span style='display:inline-flex;align-items:center;margin:2px 14px 2px 0'>"
        f"<span style='width:10px;height:10px;border-radius:2px;background:{c};margin-right:6px'></span>{g}</span>"
        for g, c in zip(groups, colors_for(groups, dim))
    )
    return f"<div style='font-size:13px;line-height:1.8'>{items}</div>"


def trend_chart(df, dim, years, as_share, chart_type):
    g = df[df["fiscal_year"].between(*years)].assign(group=lambda d: fold(d[dim], dim))
    pv = g.pivot_table(index="fiscal_year", columns="group", values="amount", aggfunc="sum").fillna(0)
    pv = pv.reindex(range(years[0], years[1] + 1), fill_value=0)
    groups = order_groups(set(pv.columns), dim)
    totals = pv.sum(axis=1)
    fig = go.Figure()
    for grp, color in zip(groups, colors_for(groups, dim)):
        y = pv[grp] / totals.replace(0, 1) * 100 if as_share else pv[grp]
        custom = [[money(v), (v / t * 100 if t else 0)] for v, t in zip(pv[grp], totals)]
        common = dict(
            x=[fy(v) for v in pv.index], y=y, name=grp, customdata=custom,
            hovertemplate=f"<b>{grp}</b>: %{{customdata[0]}} (%{{customdata[1]:.1f}}%)<extra></extra>",
        )
        if chart_type == "Stacked area":
            fig.add_trace(go.Scatter(**common, mode="lines", stackgroup="one",
                                     line=dict(width=1.5, color=color), fillcolor=color))
        elif chart_type == "Stacked bars":
            fig.add_trace(go.Bar(**common, marker=dict(color=color, line=dict(color="white", width=1))))
        else:
            fig.add_trace(go.Scatter(**common, mode="lines+markers", line=dict(width=2, color=color),
                                     marker=dict(size=8, line=dict(color="white", width=2))))
    fig.update_layout(
        **LAYOUT, height=520, barmode="stack", bargap=0.25, hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title_text=""),
        yaxis=dict(title="Share of year's total (%)" if as_share else "Amount awarded",
                   ticksuffix="%" if as_share else "", tickprefix="" if as_share else "$",
                   gridcolor="rgba(128,128,128,0.18)", zeroline=False,
                   range=[0, 100] if as_share and chart_type != "Lines" else None),
        xaxis=dict(showgrid=False),
    )
    fig.update_layout(margin=dict(l=10, r=10, t=90, b=10))
    return fig, pv[groups]


def shift_chart(df, dim, year_a, year_b, measure):
    # One color per direction, so every group can be shown (no "Other" fold)
    g = df[df["fiscal_year"].isin([year_a, year_b])]
    pv = g.pivot_table(index=dim, columns="fiscal_year", values="amount", aggfunc="sum").fillna(0)
    for y in (year_a, year_b):
        if y not in pv.columns:
            pv[y] = 0.0
    share = pv / pv.sum().replace(0, 1) * 100
    if measure == "Dollars":
        delta = pv[year_b] - pv[year_a]
        labels = [("+" if v >= 0 else "−") + money(abs(v)) for v in delta]
    else:
        delta = share[year_b] - share[year_a]
        labels = [f"{v:+.1f} pts" for v in delta]
    out = pd.DataFrame({"group": [x or "Unspecified" for x in pv.index], "delta": delta.values, "label": labels,
                        "a": pv[year_a].values, "b": pv[year_b].values,
                        "sa": share[year_a].values, "sb": share[year_b].values}).sort_values("delta")
    if len(out) > 30:  # keep the 15 biggest gains and 15 biggest losses
        out = pd.concat([out.head(15), out.tail(15)]).drop_duplicates("group")
    fig = go.Figure(go.Bar(
        x=out["delta"], y=out["group"], orientation="h", text=out["label"], textposition="outside",
        cliponaxis=False,
        marker=dict(color=[UP_COLOR if v >= 0 else DOWN_COLOR for v in out["delta"]]),
        customdata=out[["a", "b", "sa", "sb"]].values,
        hovertemplate=(f"<b>%{{y}}</b><br>{fy(year_a)}: $%{{customdata[0]:,.0f}} (%{{customdata[2]:.1f}}%)"
                       f"<br>{fy(year_b)}: $%{{customdata[1]:,.0f}} (%{{customdata[3]:.1f}}%)<extra></extra>"),
    ))
    fig.update_layout(
        **LAYOUT, height=max(320, 42 * len(out) + 80), bargap=0.35,
        xaxis=dict(title=("Change in dollars" if measure == "Dollars" else "Change in share (percentage points)"),
                   zeroline=True, zerolinecolor="rgba(128,128,128,0.6)", gridcolor="rgba(128,128,128,0.18)",
                   tickprefix="$" if measure == "Dollars" else "", ticksuffix="" if measure == "Dollars" else " pts"),
        yaxis=dict(automargin=True),
    )
    return fig, out


def district_chart(df_year, selected):
    d = df_year[df_year["district"].notna()]
    tot = d.groupby("district")["amount"].sum().reindex(range(1, 52), fill_value=0)
    names = district_members()
    fig = go.Figure(go.Bar(
        x=[str(i) for i in tot.index], y=tot.values,
        marker=dict(color=["#f47230" if i == selected else "#84b9f3" for i in tot.index]),
        customdata=[[names.get(i, ""), money(v)] for i, v in zip(tot.index, tot.values)],
        hovertemplate="<b>District %{x}</b> %{customdata[0]}<br>%{customdata[1]}<extra></extra>",
    ))
    avg = tot.mean()
    fig.add_hline(y=avg, line=dict(color="rgba(100,100,100,0.7)", dash="dot", width=1.5),
                  annotation_text=f"District average {money(avg)}", annotation_position="top left")
    fig.update_layout(**LAYOUT, height=360, bargap=0.2,
                      xaxis=dict(title="Council district", type="category", showgrid=False),
                      yaxis=dict(title="Amount", tickprefix="$", gridcolor="rgba(128,128,128,0.18)"))
    return fig


# ------------------------------------------------------------------
# CONTRACT LOOKUP (award -> contract lifecycle)
# ------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_open_data_contracts(org):
    term = org.upper().split(",")[0]
    for suffix in [" INC.", " INC", " CORP"]:
        term = term.replace(suffix, "")
    term = term.strip().replace("'", "''")
    params = {"$where": f"upper(vendor_name) like '%{term}%'", "$limit": 25, "$order": "start_date DESC"}
    resp = requests.get(OPEN_DATA_CONTRACTS_URL, params=params, timeout=30)
    resp.raise_for_status()
    rows = []
    for r in resp.json():
        rows.append({
            "Start": (r.get("start_date") or "").split("T")[0],
            "End": (r.get("end_date") or "").split("T")[0],
            "Agency": r.get("agency_name", ""),
            "Amount": pd.to_numeric(r.get("contract_amount"), errors="coerce"),
            "Purpose": r.get("short_title", ""),
            "PIN": r.get("pin", ""),
        })
    return pd.DataFrame(rows)


# ------------------------------------------------------------------
# UI
# ------------------------------------------------------------------
st.set_page_config(page_title="NYC Council Schedule C Explorer", page_icon="🏛️", layout="wide")

with st.spinner("Loading Schedule C awards..."):
    awards = load_awards()

all_years = sorted(awards["fiscal_year"].unique())
min_y, max_y = int(all_years[0]), int(all_years[-1])

# --- Sidebar: the selections every chart shares ---
st.sidebar.title("Filters")

geo = st.sidebar.radio("Area", ["Citywide", "Borough", "Council district"], horizontal=True)
district = borough = None
if geo == "Council district":
    names = district_members()
    district = st.sidebar.selectbox(
        "District", list(range(1, 52)),
        format_func=lambda d: f"District {d}" + (f" — {names[d]}" if d in names else ""),
    )
elif geo == "Borough":
    borough = st.sidebar.selectbox("Borough", ["Manhattan", "Bronx", "Brooklyn", "Queens", "Staten Island"])

st.sidebar.markdown("**Years to compare**")
c1, c2 = st.sidebar.columns(2)
year_a = c1.selectbox("From", all_years, index=all_years.index(max(min_y, max_y - 4)), format_func=fy)
year_b = c2.selectbox("To", all_years, index=len(all_years) - 1, format_func=fy)
if year_a > year_b:
    year_a, year_b = year_b, year_a
trend_years = st.sidebar.slider("Trend range", min_y, max_y, (min_y, max_y), format="FY%d")

dim_label = st.sidebar.selectbox("Break spending down by", list(DIMENSIONS))
dim = DIMENSIONS[dim_label]

streams = sorted(awards["stream"].unique(), key=lambda s: list(STREAM_HELP).index(s) if s in STREAM_HELP else 99)
chosen_streams = st.sidebar.multiselect(
    "Funding streams included", streams, default=streams,
    help="\n".join(f"- **{k}**: {v}" for k, v in STREAM_HELP.items()),
)

with st.sidebar.expander("More filters"):
    agencies = sorted(awards["agency"].unique())
    chosen_agencies = st.multiselect("City agency", agencies, placeholder="All agencies")
    org_search = st.text_input("Organization name contains", placeholder="e.g. YMCA")

# --- Apply filters ---
view = awards[awards["stream"].isin(chosen_streams)]
if district is not None:
    view = view[view["district"] == district]
elif borough is not None:
    view = view[view["borough"] == borough]
if chosen_agencies:
    view = view[view["agency"].isin(chosen_agencies)]
if org_search.strip():
    view = view[view["organization"].str.contains(org_search.strip(), case=False, regex=False)]

# For district comparisons: same filters, every district
cmp_view = awards[awards["stream"].isin(chosen_streams)]
if chosen_agencies:
    cmp_view = cmp_view[cmp_view["agency"].isin(chosen_agencies)]
if org_search.strip():
    cmp_view = cmp_view[cmp_view["organization"].str.contains(org_search.strip(), case=False, regex=False)]

# --- Header ---
st.title("NYC Council Schedule C Spending Explorer")
scope = ("Citywide" if geo == "Citywide" else borough if borough
         else f"Council District {district}" + (f" ({district_members().get(district)})" if district in district_members() else ""))
st.caption(f"{scope} · {len(chosen_streams)} of {len(streams)} funding streams · broken down by {dim_label.lower()}")

if view.empty:
    st.warning("No awards match these filters. Try widening the funding streams or the area.")
    st.stop()

# --- KPI row ---
a_tot = view.loc[view.fiscal_year == year_a, "amount"].sum()
b_tot = view.loc[view.fiscal_year == year_b, "amount"].sum()
b_rows = view[view.fiscal_year == year_b]
k1, k2, k3, k4 = st.columns(4)
k1.metric(f"Awarded in {fy(year_b)}", money(b_tot),
          f"{(b_tot - a_tot) / a_tot * 100:+.1f}% vs {fy(year_a)}" if a_tot else None)
k2.metric(f"Awarded in {fy(year_a)}", money(a_tot))
k3.metric(f"Awards in {fy(year_b)}", f"{len(b_rows):,}")
k4.metric(f"Organizations funded in {fy(year_b)}", f"{b_rows['organization'].nunique():,}")

tab_mix, tab_trend, tab_shift, tab_dist, tab_awards = st.tabs(
    ["Spending mix", "Over time", "What shifted", "Districts", "Awards"])

# --- Tab 1: pie charts ---
with tab_mix:
    st.markdown(f"#### Where the money went, {fy(year_a)} vs {fy(year_b)}")
    st.caption(f"Share of Schedule C dollars by {dim_label.lower()}. "
               f"The {MAX_SLICES} largest groups overall get their own color; any others are grouped as Other "
               "(hover the Other slice to see what's in it).")
    p1, p2 = st.columns(2)
    p1.plotly_chart(pie_chart(view, dim, year_a), width="stretch")
    p2.plotly_chart(pie_chart(view, dim, year_b), width="stretch")
    shown = order_groups(set(fold(view[view.fiscal_year.isin([year_a, year_b])][dim], dim)), dim)
    st.markdown(legend_html(shown, dim), unsafe_allow_html=True)

    with st.expander(f"Full breakdown table (every {dim_label.lower()}, no grouping)"):
        t = (view[view.fiscal_year.isin([year_a, year_b])]
             .pivot_table(index=dim, columns="fiscal_year", values="amount", aggfunc="sum").fillna(0))
        for y in (year_a, year_b):
            if y not in t.columns:
                t[y] = 0.0
        t = t[[year_a, year_b]] if year_a != year_b else t[[year_a]]
        t.columns = [fy(c) for c in t.columns]
        for c in list(t.columns):
            t[f"{c} share"] = t[c] / t[c].sum() * 100 if t[c].sum() else 0
        st.dataframe(
            t.sort_values(t.columns[-1 if year_a == year_b else 1], ascending=False),
            width="stretch",
            column_config={c: st.column_config.NumberColumn(format="%.1f%%" if "share" in c else "$%,.0f")
                           for c in t.columns},
        )

# --- Tab 2: trend ---
with tab_trend:
    st.markdown(f"#### How spending by {dim_label.lower()} changed, {fy(trend_years[0])}–{fy(trend_years[1])}")
    o1, o2 = st.columns([1, 1])
    measure = o1.radio("Show", ["Dollars", "Share of total"], horizontal=True, key="trend_measure")
    chart_type = o2.radio("Chart", ["Stacked area", "Stacked bars", "Lines"], horizontal=True)
    fig, pv = trend_chart(view, dim, trend_years, measure == "Share of total", chart_type)
    st.plotly_chart(fig, width="stretch")
    with st.expander("Table view"):
        tbl = pv.copy()
        tbl.index = [fy(i) for i in tbl.index]
        tbl["Total"] = tbl.sum(axis=1)
        st.dataframe(tbl, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="$%,.0f") for c in tbl.columns})

# --- Tab 3: shift between the two years ---
with tab_shift:
    st.markdown(f"#### What gained and lost ground from {fy(year_a)} to {fy(year_b)}")
    measure_s = st.radio("Measure change as", ["Dollars", "Share of total"], horizontal=True, key="shift_measure")
    if year_a == year_b:
        st.info("Pick two different years in the sidebar to see what shifted.")
    else:
        fig, out = shift_chart(view, dim, year_a, year_b, measure_s)
        st.plotly_chart(fig, width="stretch")
        st.caption("Blue = grew, red = shrank. Hover a bar for both years' dollars and shares.")
        # Detailed movers, ungrouped
        det = (view[view.fiscal_year.isin([year_a, year_b])]
               .pivot_table(index=dim, columns="fiscal_year", values="amount", aggfunc="sum").fillna(0))
        for y in (year_a, year_b):
            if y not in det.columns:
                det[y] = 0.0
        det["change"] = det[year_b] - det[year_a]
        det = det[[year_a, year_b, "change"]].rename(columns={year_a: fy(year_a), year_b: fy(year_b)})
        c_up, c_down = st.columns(2)
        fmt = {c: st.column_config.NumberColumn(format="$%,.0f") for c in det.columns}
        c_up.markdown("**Biggest increases**")
        c_up.dataframe(det.sort_values("change", ascending=False).head(10), width="stretch", column_config=fmt)
        c_down.markdown("**Biggest decreases**")
        c_down.dataframe(det.sort_values("change").head(10), width="stretch", column_config=fmt)

# --- Tab 4: districts ---
with tab_dist:
    st.markdown(f"#### Member-attributed awards by district, {fy(year_b)}")
    st.caption("Counts awards each Council Member sponsored (member items, initiative designations, and "
               "Speaker's Initiative awards made at their request). Citywide awards with no member and "
               "borough delegation awards are not tied to one district.")
    st.plotly_chart(district_chart(cmp_view[cmp_view.fiscal_year == year_b], district), width="stretch")

    if district is not None:
        st.markdown(f"#### District {district} compared with the average district")
        dd = cmp_view[cmp_view.district.notna()]
        mine = dd[dd.district == district]
        rows = []
        for y in range(trend_years[0], trend_years[1] + 1):
            yr = dd[dd.fiscal_year == y]
            n = yr["district"].nunique() or 1
            rows.append({"Fiscal year": fy(y),
                         f"District {district}": mine.loc[mine.fiscal_year == y, "amount"].sum(),
                         "Average district": yr["amount"].sum() / n})
        cmp = pd.DataFrame(rows)
        fig = go.Figure()
        for col, color in [(f"District {district}", "#f47230"), ("Average district", "#257de0")]:
            fig.add_trace(go.Scatter(x=cmp["Fiscal year"], y=cmp[col], name=col, mode="lines+markers",
                                     line=dict(width=2, color=color),
                                     marker=dict(size=8, line=dict(color="white", width=2)),
                                     hovertemplate=f"{col}: $%{{y:,.0f}}<extra></extra>"))
        fig.update_layout(**LAYOUT, height=360, hovermode="x unified",
                          legend=dict(orientation="h", y=1.1, x=0),
                          yaxis=dict(tickprefix="$", gridcolor="rgba(128,128,128,0.18)"),
                          xaxis=dict(showgrid=False))
        st.plotly_chart(fig, width="stretch")
    else:
        top = (cmp_view[(cmp_view.fiscal_year == year_b) & cmp_view.district.notna()]
               .groupby(["district", "member_name"])["amount"].sum().reset_index()
               .sort_values("amount", ascending=False))
        top["district"] = top["district"].astype(int)
        st.dataframe(top.rename(columns={"district": "District", "member_name": "Member", "amount": "Amount"}),
                     hide_index=True, width="stretch",
                     column_config={"Amount": st.column_config.NumberColumn(format="$%,.0f")})

# --- Tab 5: award records ---
with tab_awards:
    st.markdown(f"#### Award records, {fy(year_a)}–{fy(year_b)}")
    rec = view[view.fiscal_year.between(year_a, year_b)]
    st.caption(f"{len(rec):,} awards totaling {money(rec['amount'].sum())}. "
               "Use **Organization name contains** in the sidebar to narrow this list.")
    cols = ["fiscal_year", "organization", "amount", "category", "initiative", "stream",
            "agency", "member_name", "district", "purpose"]
    st.dataframe(
        rec[cols].sort_values(["fiscal_year", "amount"], ascending=[False, False]),
        hide_index=True, width="stretch", height=460,
        column_config={
            "fiscal_year": st.column_config.NumberColumn("FY", format="%d"),
            "organization": "Organization", "amount": st.column_config.NumberColumn("Amount", format="$%,.0f"),
            "category": "Category", "initiative": "Initiative", "stream": "Stream", "agency": "Agency",
            "member_name": "Council Member", "district": st.column_config.NumberColumn("District", format="%d"),
            "purpose": "Purpose",
        },
    )
    st.download_button("Download these awards (CSV)", rec[cols].to_csv(index=False).encode(),
                       file_name=f"schedule_c_awards_FY{year_a}-FY{year_b}.csv", mime="text/csv")

    st.markdown("#### Follow an award to its contract")
    orgs = rec.groupby("organization")["amount"].sum().sort_values(ascending=False)
    org = st.selectbox("Organization", [""] + list(orgs.index[:2000]),
                       format_func=lambda o: o if not o else f"{o} — {money(orgs[o])}")
    if org:
        try:
            with st.spinner("Searching NYC Open Data contracts..."):
                contracts = fetch_open_data_contracts(org)
            if contracts.empty:
                st.caption("No contracts found for this vendor name in the Open Data feed.")
            else:
                st.dataframe(contracts, hide_index=True, width="stretch",
                             column_config={"Amount": st.column_config.NumberColumn(format="$%,.0f")})
        except Exception as e:
            st.error(f"Contract lookup failed: {e}")

# --- About the data ---
st.divider()
with st.expander("About this data and its gaps"):
    st.markdown(
        """
**What's here.** Every expense award in the Council's Schedule C (the list of discretionary
funding the Council adopts with each budget), FY2015 to the latest adopted year, as parsed by
[BetaNYC's New-York-City-Budget project](https://github.com/BetaNYC/New-York-City-Budget):
the body (citywide initiatives, Speaker's Initiative, Boroughwide Needs) and the three
appendices (Local, Aging and Youth Discretionary member items). FY2018 onward uses BetaNYC's
reviewed re-parse of each year's PDF; every year's award count and dollar total match BetaNYC's
own figures exactly (`audit_dataset.py` checks this).

**Awards, not whole budgets.** The dollars here are awards to named organizations. A Schedule C
category's printed TOTAL is often larger, because some initiative money goes straight to City
agencies (for example libraries or CUNY) or is held in reserve, with no award row. So a
category here can be smaller than the total printed in the PDF, especially before FY2024.

**Districts.** Each award's Council Member is matched to their district using BetaNYC's
member crosswalk and NYC Open Data's [City Council Members roster](https://data.cityofnewyork.us/d/uvw5-9znb),
using the member seated when the fiscal year began (July 1). The district is the member's
seat, not where the organization is located. A few members are matched by hand where the roster
is blank or can't decide (for example Justin Brannan, District 43 until 2023 and District 47
after redistricting; Carl Wilson, District 3 from 2026).

**Known gaps.**
- FY2015–FY2017 come from BetaNYC's older parse of the Schedule C body, which BetaNYC has not
  yet re-checked. The appendices for those years were recovered from the Council's disclosure
  workbooks, and awards the old parse merged into a neighboring row (BetaNYC's DATA-ANOMALIES
  §20) are added back where the disclosure confirms them. Totals for those years are still lower
  than the Council's own figures, so be careful reading growth from FY2017 to FY2018.
- **Compare district and borough totals across years with care.** Before FY2024 (except
  FY2020), the Schedule C named a sponsoring member on only a few citywide-initiative awards.
  District and borough totals for those years are mostly member items (Local, Aging, Youth
  Discretionary), so they look smaller than later years, and some of the jump into FY2024 comes
  from this change in format, not from new money. To compare like with like, include only the
  Local, Aging and Youth Discretionary funding streams.
- Agency comes from the award row, or, for initiative awards that don't list one, from the
  initiative's agency in BetaNYC's initiative table. Initiatives run by several agencies show as
  "Multiple agencies".
- Spending area is a grouping of Schedule C categories made for this app; the category itself
  is shown in the award table.
- Some awards are requested by several members at once or by a caucus, so they aren't tied to
  one district.
- This is not an official City source. Verify figures against the Council's Schedule C PDFs.

**Refreshing.** Run `python build_dataset.py` to rebuild `data/schedule_c_awards.csv.gz`
from the latest BetaNYC files, then `python audit_dataset.py` to check it.
        """
    )
