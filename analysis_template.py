#!/usr/bin/env python3
"""Revenue-performance analysis from a CRM opportunity export.

Reads one opportunity-level CSV (plus optional targets and ARR-snapshot CSVs)
and prints markdown tables for the metrics defined in the README.

PUBLISH-SAFE BY DESIGN: output contains only ratios, percentages, counts and
indexes (first period of a series = 100), with relative period labels
(Y1 = first fiscal year in the window). No currency amounts, names or calendar
dates are printed. Pipeline counts are indexed unless you pass --raw-counts.
Sample sizes (n) and the data-checks table show raw counts because you need
them to judge noise; add --hide-n to remove them before publishing.

Requires: Python 3.9+, pandas, numpy.   (pip install pandas numpy)

Quick start
  python analysis_template.py --demo
  python analysis_template.py --csv opps.csv --start-year 2020 --through 2023Q4

Mapping your columns / values (only needed when names differ from ours)
  --map opp_id="Opportunity ID" --map bookings="New Bookings"
  --value-map stage:"Closed Won"=won --value-map opp_type:"Upsell/Expansion"=upsell_expansion

Run with --help for all options. See README.md for definitions.
"""
import argparse
import os
import re
import sys
import tempfile

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------
# 1. Input specification
# --------------------------------------------------------------------------
# field name -> (required?, description)
FIELDS = {
    "opp_id":         (True,  "unique opportunity id"),
    "opp_type":       (True,  "new_business | upsell_expansion | renewal (others ignored)"),
    "stage":          (True,  "won | lost | open"),
    "close_date":     (True,  "close date (won/lost) or expected close date (open)"),
    "bookings":       (True,  "net ARR booked; new/upsell: new ARR (clawbacks negative); lost rows may be blank"),
    "qualified_date": (False, "date the opportunity became sales-qualified (needed for funnel/cycle)"),
    "amount":         (False, "opportunity amount incl. lost/open deals (needed for win rate $ and pipeline $)"),
    "account_id":     (False, "parent account id (needed for concentration)"),
    "segment":        (False, "customer size segment"),
    "industry":       (False, "industry bucket"),
    "loss_reason":    (False, "reason for lost deals"),
    "prior_arr":      (False, "renewals: ARR expiring (needed for retention)"),
    "renewal_arr":    (False, "renewals: ARR after renewal; blank/0 if not renewed"),
    "renewal_due_date": (False, "renewals: contract end date; falls back to close_date"),
    "is_renewal":     (False, "true/false: row is a renewal even if typed upsell (e.g. 'renewal with upsell'); default = opp_type is renewal"),
}

STAGE_SYNONYMS = {
    "won": "won", "closed won": "won", "closedwon": "won", "closed_won": "won", "closed-won": "won",
    "lost": "lost", "closed lost": "lost", "closedlost": "lost", "closed_lost": "lost", "closed-lost": "lost",
}
TYPE_SYNONYMS = {
    "new_business": "new_business", "new business": "new_business", "newbusiness": "new_business", "new": "new_business",
    "upsell_expansion": "upsell_expansion", "upsell/expansion": "upsell_expansion", "upsell": "upsell_expansion",
    "expansion": "upsell_expansion",
    "renewal": "renewal",
}
GROWTH_TYPES = ["new_business", "upsell_expansion"]


# --------------------------------------------------------------------------
# 2. Loading, mapping and checks
# --------------------------------------------------------------------------
def _norm(v):
    return re.sub(r"\s+", " ", str(v).strip().lower())


def parse_kv(items, sep="="):
    out = {}
    for it in items or []:
        k, _, v = it.partition(sep)
        if not v:
            sys.exit(f"Bad mapping '{it}': expected key{sep}value")
        out[k.strip()] = v.strip()
    return out


def parse_value_map(items):
    """'stage:Closed Won=won' -> {'stage': {'closed won': 'won'}}"""
    out = {}
    for it in items or []:
        field, _, rest = it.partition(":")
        src, _, dst = rest.rpartition("=")
        if not (field and src and dst):
            sys.exit(f"Bad value map '{it}': expected field:source=target")
        out.setdefault(field.strip(), {})[_norm(src)] = dst.strip()
    return out


def load_opportunities(path, colmap, valmap):
    raw = pd.read_csv(path)
    rename = {}
    for f in FIELDS:
        src = colmap.get(f, f)
        if src in raw.columns:
            rename[src] = f
    d = raw.rename(columns=rename)
    missing = [f for f, (req, _) in FIELDS.items() if req and f not in d.columns]
    if missing:
        sys.exit("Missing required columns: " + ", ".join(missing) +
                 "\nUse --map field=your_column. Required fields:\n" +
                 "\n".join(f"  {f}: {t}" for f, (r, t) in FIELDS.items() if r))
    d = d[[c for c in FIELDS if c in d.columns]].copy()

    # normalise categorical values (user map wins over synonyms)
    smap = {**STAGE_SYNONYMS, **valmap.get("stage", {})}
    tmap = {**TYPE_SYNONYMS, **valmap.get("opp_type", {})}
    d["stage"] = d["stage"].map(lambda v: smap.get(_norm(v), "open"))
    d["opp_type"] = d["opp_type"].map(lambda v: tmap.get(_norm(v), "other"))

    for c in ["close_date", "qualified_date", "renewal_due_date"]:
        if c in d.columns:
            d[c] = pd.to_datetime(d[c], errors="coerce")
    if "is_renewal" in d.columns:
        d["is_renewal"] = d["is_renewal"].map(lambda v: _norm(v) in {"true", "1", "yes", "y", "t"})
    else:
        d["is_renewal"] = d["opp_type"] == "renewal"
    for c in ["bookings", "amount", "prior_arr", "renewal_arr"]:
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    return d


def add_periods(d, fy_start_month, start_year, through):
    """Add fiscal-quarter columns, relative year labels and apply the window."""
    shift = pd.DateOffset(months=fy_start_month - 1)

    def fq(s):
        return (s - shift).dt.to_period("Q")

    d["close_q"] = fq(d["close_date"])
    if "qualified_date" in d.columns:
        d["qual_q"] = fq(d["qualified_date"])
    if "renewal_due_date" in d.columns:
        d["due_q"] = fq(d["renewal_due_date"])
    d = d[d["close_q"].notna()].copy()

    if start_year:
        d = d[d["close_q"].dt.year >= start_year]
    if through:
        end = pd.Period(through.replace("-", ""), freq="Q")
        d = d[d["close_q"] <= end]
    if d.empty:
        sys.exit("No rows left after applying --start-year / --through.")
    return d


class Labeller:
    """Relative labels: Y1 = first fiscal year present in the window."""

    def __init__(self, periods):
        self.y0 = min(p.year for p in periods)

    def q(self, p):
        return f"Y{p.year - self.y0 + 1} Q{p.quarter}"

    def y(self, year):
        return f"Y{year - self.y0 + 1}"


def data_checks(d, raw_rows):
    rows = [("rows read", raw_rows), ("rows inside window", len(d))]
    for t in ["new_business", "upsell_expansion", "renewal", "other"]:
        rows.append((f"opp_type = {t}", int((d.opp_type == t).sum())))
    for s in ["won", "lost", "open"]:
        rows.append((f"stage = {s}", int((d.stage == s).sum())))
    rows.append(("duplicate opp_id", int(d.opp_id.duplicated().sum())))
    if "qualified_date" in d.columns:
        g = d[d.opp_type.isin(GROWTH_TYPES)]
        rows.append(("growth opps missing qualified_date", int(g.qualified_date.isna().sum())))
        rows.append(("qualified_date after close_date", int((g.qualified_date > g.close_date).sum())))
    rows.append(("negative bookings on won growth opps (clawbacks)",
                 int(((d.stage == "won") & d.opp_type.isin(GROWTH_TYPES) & (d.bookings < 0)).sum())))
    return pd.DataFrame(rows, columns=["check", "count"])


# --------------------------------------------------------------------------
# 3. Helpers
# --------------------------------------------------------------------------
def to_index(s):
    """Index to the first non-zero value = 100."""
    s = pd.Series(s, dtype=float)
    nz = s[s.fillna(0).ne(0)]
    if nz.empty:
        return s * np.nan
    return (s / nz.iloc[0] * 100).round(0)


def pct(x, digits=0):
    return x.map(lambda v: "" if pd.isna(v) else f"{v * 100:.{digits}f}%")


def partial_years(periods):
    """Set of fiscal years with fewer than four quarters present."""
    ps = pd.Series(sorted(set(periods)))
    n = ps.groupby(ps.map(lambda p: p.year)).size()
    return set(n[n < 4].index)


def _fmt(v):
    if isinstance(v, (float, np.floating)):
        if np.isnan(v):
            return ""
        return str(int(v)) if float(v).is_integer() else f"{v:g}"
    return str(v)


def md_table(df):
    """Markdown table. A plain range index is dropped; any other index becomes the first column."""
    if not isinstance(df.index, pd.RangeIndex):
        df = df.rename_axis(df.index.name or "Period").reset_index()
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(_fmt(v) for v in r) + " |")
    return "\n".join(out)


def won_growth(d):
    return d[(d.stage == "won") & d.opp_type.isin(GROWTH_TYPES)]


def counts(s, raw):
    return s if raw else to_index(s)


# --------------------------------------------------------------------------
# 4. Metrics
# --------------------------------------------------------------------------
def m_new_arr_quarterly(d, L):
    w = won_growth(d)
    p = w.pivot_table(index="close_q", columns="opp_type", values="bookings", aggfunc="sum", observed=False)
    p = p.reindex(columns=GROWTH_TYPES).fillna(0)
    p["new_arr"] = p.sum(axis=1)
    out = pd.DataFrame(index=[L.q(i) for i in p.index])
    out["New ARR (index)"] = to_index(p["new_arr"]).values
    out["New-business share of New ARR"] = pct(p["new_business"] / p["new_arr"]).values
    return out


def m_arr_snapshots(snap_path, L):
    s = pd.read_csv(snap_path)
    s["q"] = s["quarter"].map(lambda v: pd.Period(str(v).replace("-", ""), freq="Q"))
    s = s.sort_values("q").set_index("q")
    out = pd.DataFrame(index=[L.q(i) for i in s.index])
    out["Ending ARR (index)"] = to_index(s["ending_arr"]).values
    yoy = s["ending_arr"] / s["ending_arr"].shift(4) - 1
    out["Ending ARR YoY"] = pct(yoy, 1).values
    return out


def retention_base(d):
    window_end = d["close_q"].max()
    r = d[d.is_renewal & d.stage.isin(["won", "lost"])].copy()
    if r.empty or "prior_arr" not in r.columns or "renewal_arr" not in r.columns:
        return None
    r["renewal_arr"] = r["renewal_arr"].fillna(0)
    r.loc[r.stage == "lost", "renewal_arr"] = 0
    r["period"] = r["due_q"] if "due_q" in r.columns and r["due_q"].notna().any() else r["close_q"]
    r["period"] = r["period"].fillna(r["close_q"])
    r = r[r["period"] <= window_end]          # renewals due after the window end are incomplete
    r["expiring"] = r["prior_arr"].fillna(0)
    r["churn"] = (r["prior_arr"].fillna(0) - r["renewal_arr"]).clip(lower=0)  # churn + downsell; expansion excluded
    return r[r.expiring > 0]


def m_retention(d, L, grr_target):
    r = retention_base(d)
    if r is None:
        return None
    q = r.groupby("period")[["expiring", "churn"]].sum()
    out = pd.DataFrame(index=[L.q(i) for i in q.index])
    out["Expiring ARR (index)"] = to_index(q.expiring).values
    out["Churn + downsell (index)"] = to_index(q.churn).values
    out["GRR"] = pct(1 - q.churn / q.expiring).values
    if grr_target:
        out["% of target"] = pct((1 - q.churn / q.expiring) / grr_target).values
    y = r.assign(year=r.period.map(lambda p: p.year)).groupby("year")[["expiring", "churn"]].sum()
    part = partial_years(r.period)
    annual = pd.DataFrame(index=[L.y(i) + (" (partial)" if i in part else "") for i in y.index])
    annual["GRR"] = pct(1 - y.churn / y.expiring, 1).values
    # renewal calendar: share of each year's expiring ARR by fiscal quarter
    cal = r.assign(year=r.period.map(lambda p: p.year), qn=r.period.map(lambda p: p.quarter))
    cal = cal.pivot_table(index="year", columns="qn", values="expiring", aggfunc="sum", observed=False).fillna(0)
    cal = cal.div(cal.sum(axis=1), axis=0)
    cal.index = [L.y(i) + (" (partial)" if i in part else "") for i in cal.index]
    cal.columns = [f"Q{c}" for c in cal.columns]
    cal = cal.apply(pct)
    return out, annual, cal


def m_concentration(d):
    r = retention_base(d)
    if r is None or "account_id" not in d.columns:
        return None
    s = r.groupby("account_id").churn.sum().sort_values(ascending=False)
    s = s[s > 0]
    if s.empty:
        return None
    tot = s.sum()
    shares = pd.Series([s.iloc[:1].sum() / tot, s.iloc[:5].sum() / tot, s.iloc[:10].sum() / tot],
                       index=["largest account", "top 5 accounts", "top 10 accounts"])
    out = pd.DataFrame({"Share of churn + downsell": pct(shares)})
    out["Accounts with churn (n)"] = len(s)
    return out


def m_replacement(d, L):
    r = retention_base(d)
    if r is None:
        return None
    new = won_growth(d).assign(year=lambda x: x.close_q.map(lambda p: p.year)).groupby("year").bookings.sum()
    ch = r.assign(year=r.period.map(lambda p: p.year)).groupby("year").churn.sum()
    t = pd.concat([new, ch], axis=1, keys=["new", "churn"]).dropna()
    part = partial_years(d.close_q)
    out = pd.DataFrame(index=[L.y(i) + (" (partial)" if i in part else "") for i in t.index])
    out["Replacement ratio (New ARR / churn+downsell)"] = (t.new / t.churn.replace(0, np.nan)).round(2).values
    return out


def m_targets(d, L, targets_path):
    t = pd.read_csv(targets_path)
    t["q"] = t["quarter"].map(lambda v: pd.Period(str(v).replace("-", ""), freq="Q"))
    t = t.sort_values("q").set_index("q")
    w = won_growth(d).pivot_table(index="close_q", columns="opp_type", values="bookings",
                                  aggfunc="sum", observed=False).reindex(columns=GROWTH_TYPES).fillna(0)
    w = w.reindex(t.index).fillna(0)
    if "new_business" in t.columns and "upsell_expansion" in t.columns:
        tgt = t["new_business"] + t["upsell_expansion"]
    else:
        tgt = t["total"]
    act = w.sum(axis=1)
    out = pd.DataFrame(index=[L.q(i) for i in t.index])
    out["Target (index)"] = to_index(tgt).values
    out["Actual (index, same base quarter)"] = (act / act.iloc[0] * 100).round(0).values if act.iloc[0] else np.nan
    out["Attainment"] = pct(act / tgt).values
    for col, key in [("new_business", "New-business attainment"), ("upsell_expansion", "Upsell/expansion attainment")]:
        if col in t.columns:
            out[key] = pct(w[col] / t[col].replace(0, np.nan)).values
    ann = pd.DataFrame({"t": tgt, "a": act}).assign(year=lambda x: [p.year for p in x.index]).groupby("year")[["t", "a"]].sum()
    part = partial_years(t.index)
    annual = pd.DataFrame(index=[L.y(i) + (" (partial)" if i in part else "") for i in ann.index])
    annual["Attainment"] = pct(ann.a / ann.t, 1).values
    return out, annual


def m_pipeline(d, L, raw_counts):
    if "qual_q" not in d.columns:
        return None
    lo, hi = d.close_q.min(), d.close_q.max()          # keep qualified quarters inside the window
    g = d[d.opp_type.isin(GROWTH_TYPES) & d.qual_q.between(lo, hi)]
    if g.empty:
        return None
    grp = g.groupby("qual_q")
    out = pd.DataFrame(index=[L.q(i) for i in grp.size().index])
    out["Qualified opportunities" + (" (count)" if raw_counts else " (index)")] = counts(grp.size(), raw_counts).values
    if "amount" in g.columns:
        out["Qualified pipeline value (index)"] = to_index(grp.amount.sum()).values
    same = g.assign(sq=(g.close_q == g.qual_q) & (g.stage == "won")).groupby("qual_q").sq.mean()
    out["Share won in the same quarter they were qualified"] = pct(same).values
    return out


def m_conversion(d, L):
    g = d[d.opp_type.isin(GROWTH_TYPES) & d.stage.isin(["won", "lost"])]
    if "qualified_date" in g.columns:
        g = g[g.qualified_date.notna()]
    amt = "amount" if "amount" in g.columns else "bookings"
    g = g.assign(year=g.close_q.map(lambda p: p.year))
    part = partial_years(g.close_q)
    rows = []
    for (y, t), x in g.groupby(["year", "opp_type"]):
        w, l = x[x.stage == "won"], x[x.stage == "lost"]
        n = len(w) + len(l)
        v = w[amt].sum() + l[amt].sum()
        rows.append({"Year": L.y(y) + (" (partial)" if y in part else ""), "Type": t,
                     "Close rate (#)": pct(pd.Series([len(w) / n if n else np.nan]), 1).iloc[0],
                     "Win rate ($)": pct(pd.Series([w[amt].sum() / v if v else np.nan]), 1).iloc[0],
                     "Closed deals (n)": n})
    return pd.DataFrame(rows).set_index("Year")


def m_cycle(d, L):
    w = won_growth(d)
    if "qualified_date" not in w.columns:
        return None
    w = w[w.qualified_date.notna()].assign(days=lambda x: (x.close_date - x.qualified_date).dt.days,
                                           year=lambda x: x.close_q.map(lambda p: p.year))
    part = partial_years(w.close_q)
    s = w.groupby(["year", "opp_type"]).days.agg(["mean", "median", "count"]).round(1).reset_index()
    s["Year"] = s.year.map(lambda y: L.y(y) + (" (partial)" if y in part else ""))
    return s.rename(columns={"opp_type": "Type", "mean": "Avg days", "median": "Median days", "count": "Won deals (n)"}) \
            .set_index("Year")[["Type", "Avg days", "Median days", "Won deals (n)"]]


def m_deal_bands(d, L):
    w = won_growth(d)
    w = w[w.bookings > 0].assign(year=lambda x: x.close_q.map(lambda p: p.year))
    if w.empty:
        return None
    rel = w.bookings / w.bookings.median()
    w["band"] = pd.cut(rel, [-np.inf, .5, 2, 5, np.inf], labels=["small", "core", "large", "very large"])
    part = partial_years(w.close_q)
    lab = lambda i: L.y(i) + (" (partial)" if i in part else "")
    v = w.pivot_table(index="year", columns="band", values="bookings", aggfunc="sum", observed=False).fillna(0)
    c = w.pivot_table(index="year", columns="band", values="bookings", aggfunc="count", observed=False).fillna(0)
    v = v.div(v.sum(axis=1), axis=0).apply(pct)
    c = c.div(c.sum(axis=1), axis=0).apply(pct)
    v.index = [lab(i) for i in v.index]
    c.index = [lab(i) for i in c.index]
    return v, c


def m_timing(d, L, fy_start_month):
    w = won_growth(d)
    w = w[w.bookings > 0]
    if "qual_q" not in w.columns:
        return None
    w = w[w.qual_q.notna()].assign(same_q=lambda x: x.qual_q == x.close_q,
                                   m3=lambda x: ((x.close_date.dt.month - fy_start_month) % 3) == 2,
                                   year=lambda x: x.close_q.map(lambda p: p.year))
    part = partial_years(w.close_q)
    rows = {}
    for y, x in w.groupby("year"):
        tot = x.bookings.sum()
        rows[L.y(y) + (" (partial)" if y in part else "")] = {
            "Bookings qualified and closed in same quarter": x.loc[x.same_q, "bookings"].sum() / tot,
            "Bookings closed in the last month of the quarter": x.loc[x.m3, "bookings"].sum() / tot}
    return pd.DataFrame(rows).T.apply(pct)


def m_mix(d, field, L):
    w = won_growth(d)
    w = w[w.bookings > 0]
    if field not in w.columns:
        return None
    w = w.assign(year=w.close_q.map(lambda p: p.year))
    part = partial_years(w.close_q)
    sh = w.pivot_table(index="year", columns=field, values="bookings", aggfunc="sum", observed=False).fillna(0)
    sh = sh.div(sh.sum(axis=1), axis=0).apply(pct)
    sh.index = [L.y(i) + (" (partial)" if i in part else "") for i in sh.index]
    g = d[d.opp_type == "new_business"]
    g = g[g.stage.isin(["won", "lost"])]
    if "qualified_date" in g.columns:
        g = g[g.qualified_date.notna()]
    cr = g.assign(won=(g.stage == "won")).groupby(field).won.mean()
    n = g.groupby(field).size()
    cr = pd.DataFrame({"New-business close rate (#)": pct(cr), "Closed deals (n)": n})
    return sh, cr


def m_loss(d, L, theme_path):
    lost = d[(d.stage == "lost") & d.opp_type.isin(GROWTH_TYPES)]
    if "loss_reason" not in lost.columns or lost.empty:
        return None
    lost = lost.assign(year=lost.close_q.map(lambda p: p.year))
    if theme_path:
        tm = pd.read_csv(theme_path).set_index("reason")["theme"].to_dict()
        lost["grp"] = lost.loss_reason.map(tm).fillna("other / unmapped")
    else:
        top = lost.loss_reason.value_counts().head(8).index
        lost["grp"] = lost.loss_reason.where(lost.loss_reason.isin(top), "all other")
    part = partial_years(lost.close_q)
    t = pd.crosstab(lost.year, lost.grp, normalize="index").apply(pct)
    t.index = [L.y(i) + (" (partial)" if i in part else "") for i in t.index]
    return t


# --------------------------------------------------------------------------
# 5. Demo data (synthetic; shaped like a real export, contains no real data)
# --------------------------------------------------------------------------
def make_demo(folder, seed=7):
    rng = np.random.default_rng(seed)
    n = 1800
    close = pd.Timestamp("2020-01-01") + pd.to_timedelta(rng.integers(0, 365 * 4, n), unit="D")
    qual = close - pd.to_timedelta(rng.gamma(1.5, 25, n).astype(int), unit="D")
    typ = rng.choice(["new_business", "upsell_expansion", "renewal"], n, p=[.45, .30, .25])
    win_p = np.select([typ == "upsell_expansion", typ == "renewal"], [.75, .85], default=.35)
    stage = np.where(rng.random(n) < win_p, "won", "lost")
    amount = rng.lognormal(9, 1.2, n).round(2)
    bookings = np.where(stage == "won", amount, 0.0)
    prior = np.where(typ == "renewal", amount, np.nan)
    renewal = np.where(typ == "renewal", np.where(stage == "won", amount * rng.uniform(.75, 1.15, n), 0.0), np.nan)
    pd.DataFrame(dict(
        opp_id=range(n), account_id=rng.integers(0, 250, n), opp_type=typ, stage=stage,
        close_date=close.date, qualified_date=pd.Series(qual).dt.date, bookings=bookings, amount=amount,
        segment=rng.choice(["commercial", "growth", "large"], n), industry=rng.choice(["education", "manufacturing", "technology"], n),
        loss_reason=np.where(stage == "lost", rng.choice(["not_qualified", "lost_budget", "no_project", "lost_sponsor"], n), ""),
        prior_arr=prior, renewal_arr=renewal)).to_csv(f"{folder}/opps.csv", index=False)
    qs = pd.period_range("2020Q1", "2023Q4", freq="Q")
    won = pd.DataFrame(dict(q=pd.PeriodIndex(close, freq="Q"), t=typ, b=bookings))
    won = won[won.t.isin(GROWTH_TYPES)].pivot_table(index="q", columns="t", values="b", aggfunc="sum").reindex(qs).fillna(0)
    pd.DataFrame(dict(quarter=qs.astype(str),
                      new_business=(won.new_business * rng.uniform(.8, 1.4, len(qs))).round(-2).values,
                      upsell_expansion=(won.upsell_expansion * rng.uniform(.8, 1.4, len(qs))).round(-2).values)
                 ).to_csv(f"{folder}/targets.csv", index=False)
    pd.DataFrame(dict(quarter=qs.astype(str), ending_arr=np.cumsum(rng.integers(50, 200, len(qs))) * 10000 + 1e6)).to_csv(f"{folder}/arr.csv", index=False)
    pd.DataFrame(dict(reason=["not_qualified", "lost_budget", "no_project", "lost_sponsor"],
                      theme=["fit", "budget_timing", "budget_timing", "sponsor"])).to_csv(f"{folder}/themes.csv", index=False)


# --------------------------------------------------------------------------
# 6. Report
# --------------------------------------------------------------------------
def build_report(a):
    colmap = parse_kv(a.map)
    valmap = parse_value_map(a.value_map)
    raw_rows = len(pd.read_csv(a.csv, usecols=[0]))
    d = load_opportunities(a.csv, colmap, valmap)
    d = add_periods(d, a.fy_start_month, a.start_year, a.through)
    L = Labeller(d.close_q.unique())
    parts_ = sorted(partial_years(d.close_q))
    sections = []

    def add(title, obj, note=None):
        if obj is None:
            sections.append((title, "_Skipped: required columns or files not provided._", None))
        else:
            sections.append((title, obj, note))

    add("Data checks (read these first; INTERNAL, raw counts)", data_checks(d, raw_rows),
        "Partial fiscal years in the window: " + (", ".join(L.y(y) for y in parts_) or "none") +
        ". Do not compare a partial year with a full year.")
    add("New ARR by quarter", m_new_arr_quarterly(d, L), "Index: first quarter = 100. Read early quarters from a small base with care.")
    if a.arr:
        add("Ending ARR (from your snapshot file)", m_arr_snapshots(a.arr, L))
    ret = m_retention(d, L, a.grr_target)
    if ret:
        add("Retention by quarter (GRR)", ret[0], "GRR = 1 - (churn + downsell) / expiring ARR; expansion excluded.")
        add("GRR by year", ret[1])
        add("Renewal calendar: share of each year's expiring ARR by fiscal quarter", ret[2])
    else:
        add("Retention", None)
    add("Churn concentration", m_concentration(d), "Share of total churn + downsell over the whole window.")
    add("Replacement ratio by year", m_replacement(d, L), "New ARR / churn + downsell. Below 1.0 the base shrinks.")
    if a.targets:
        tq = m_targets(d, L, a.targets)
        add("Target attainment by quarter", tq[0])
        add("Target attainment by year", tq[1])
    add("Pipeline by qualified quarter", m_pipeline(d, L, a.raw_counts),
        "Latest quarters may include open, long-dated opportunities; treat them as incomplete.")
    add("Conversion by year", m_conversion(d, L),
        "Qualified opportunities only. Prefer close rate (#) for trend; win rate ($) is distorted by clawbacks and unvalued lost deals.")
    add("Sales cycle (days from qualified to won)", m_cycle(d, L))
    bands = m_deal_bands(d, L)
    if bands:
        add("Deal-size bands: share of bookings", bands[0],
            "Bands are multiples of the median won deal in the window: small <0.5x, core 0.5-2x, large 2-5x, very large >5x.")
        add("Deal-size bands: share of won deals", bands[1])
    else:
        add("Deal-size bands", None)
    add("Timing within the quarter", m_timing(d, L, a.fy_start_month),
        "Last month of the fiscal quarter = month 3.")
    for f, name in [("segment", "segment"), ("industry", "industry")]:
        mix = m_mix(d, f, L)
        if mix:
            add(f"Share of bookings by {name}", mix[0])
            add(f"New-business close rate by {name}", mix[1], "Treat differences under ~10 points with fewer than ~30 deals as noise.")
        else:
            add(f"Mix by {name}", None)
    add("Why deals are lost (share of losses)", m_loss(d, L, a.themes))
    return sections


def render(sections, hide_n=False):
    out = ["# Analysis output", "", "_Ratios, percentages and indexes only. Y1 = first fiscal year in the window._", ""]
    for title, obj, note in sections:
        if hide_n and title.startswith("Data checks"):
            continue
        if hide_n and isinstance(obj, pd.DataFrame):
            obj = obj[[c for c in obj.columns if "(n)" not in str(c)]]
        out += [f"## {title}", ""]
        out.append(obj if isinstance(obj, str) else md_table(obj))
        if note:
            out += ["", f"*{note}*"]
        out.append("")
    return "\n".join(out)


def selftest():
    """Known-answer test on a tiny hand-made dataset. Run: --selftest"""
    rows = [
        # id, type, stage, close, qualified, bookings, amount, prior, renewal
        (1, "new_business", "won", "2020-03-20", "2020-03-10", 100, 100, None, None),
        (2, "new_business", "won", "2020-03-25", "2020-03-15", 300, 300, None, None),
        (3, "new_business", "lost", "2020-04-10", "2020-03-30", 0, 200, None, None),
        (4, "new_business", "lost", "2020-04-12", "2020-04-02", 0, 400, None, None),
        (5, "renewal", "won", "2020-05-01", "2020-04-20", 0, 1000, 1000, 900),
        (6, "renewal", "lost", "2020-05-02", "2020-04-20", 0, 1000, 1000, None),
    ]
    cols = ["opp_id", "opp_type", "stage", "close_date", "qualified_date", "bookings", "amount", "prior_arr", "renewal_arr"]
    path = os.path.join(tempfile.mkdtemp(), "t.csv")
    pd.DataFrame(rows, columns=cols).to_csv(path, index=False)
    d = add_periods(load_opportunities(path, {}, {}), 1, None, None)
    L = Labeller(d.close_q.unique())
    conv = m_conversion(d, L)
    assert conv["Close rate (#)"].iloc[0] == "50.0%", conv
    assert conv["Win rate ($)"].iloc[0] == "40.0%", conv
    q, a, _ = m_retention(d, L, None)
    assert a["GRR"].iloc[0] == "45.0%", a            # 1 - (100 + 1000) / 2000
    rr = m_replacement(d, L)
    assert rr.iloc[0, 0] == round(400 / 1100, 2), rr    # new ARR 400 / churn 1100
    assert m_cycle(d, L)["Avg days"].iloc[0] == 10.0
    print("selftest passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", help="opportunity-level CSV")
    ap.add_argument("--demo", action="store_true", help="run on synthetic data")
    ap.add_argument("--selftest", action="store_true", help="run a known-answer test and exit")
    ap.add_argument("--targets", help="CSV: quarter,new_business,upsell_expansion (or quarter,total)")
    ap.add_argument("--arr", help="CSV: quarter,ending_arr (finance snapshot)")
    ap.add_argument("--themes", help="CSV: reason,theme (groups loss reasons)")
    ap.add_argument("--map", action="append", help="field=your_column (repeatable)")
    ap.add_argument("--value-map", action="append", help="field:source_value=target_value (repeatable)")
    ap.add_argument("--start-year", type=int, help="first fiscal year in the window (Y1)")
    ap.add_argument("--through", help="last quarter to include, e.g. 2023Q4")
    ap.add_argument("--fy-start-month", type=int, default=1, help="first month of your fiscal year (default 1)")
    ap.add_argument("--grr-target", type=float, help="GRR target as a fraction, e.g. 0.80")
    ap.add_argument("--hide-n", action="store_true",
                    help="drop the raw-count data-checks table and all sample-size (n) columns (use before publishing)")
    ap.add_argument("--raw-counts", action="store_true", help="show counts instead of indexed counts")
    ap.add_argument("--out", help="write the markdown report to this file")
    a = ap.parse_args()

    if a.selftest:
        selftest()
        return
    tmp = None
    if a.demo:
        tmp = tempfile.mkdtemp()
        make_demo(tmp)
        a.csv, a.targets, a.arr, a.themes = (f"{tmp}/opps.csv", f"{tmp}/targets.csv", f"{tmp}/arr.csv", f"{tmp}/themes.csv")
        a.grr_target = a.grr_target or 0.80
    if not a.csv:
        ap.error("provide --csv or --demo")

    text = render(build_report(a), a.hide_n)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"Wrote {a.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
