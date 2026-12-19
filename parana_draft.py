"""Argentina, Parana river: the draft window at Rosario (Gran Rosario grain ports).

Gran Rosario ships most of Argentina's grain, meal and oil. When the Parana runs low, ocean
ships must leave with less cargo: every foot of draft lost is about 2,000 t for a Panamax or
Supramax (Bolsa de Comercio de Rosario, BCR). The decision this supports: load now, or wait
for the river?

Level -> allowed draft (BCR figures, linear between them, capped at the trunk route's 34 ft):
  Rosario 0.08 m -> about 29 ft (BCR, 22 May 2020)
  Rosario 2.47 m -> 34 ft, "the usual height with a normal flow" (BCR, Jan 2022)
  The rule gives 29.7-30.7 ft at 0.4-0.9 m, consistent with "barely 30 ft" reported by the BCR
  in April 2020. Cargo short of a 34-ft load = (34 - draft) x 2,000 t; each tonne that cannot be
  loaded in Gran Rosario costs about US$25 more to source and ship elsewhere (BCR).

Levels (Prefectura Naval Argentina gauge at Rosario, metres above the gauge zero):
  1875-2017 and 2017-2023: Antico, Aguiar & Amsler, PANGAEA (doi 10.1594/PANGAEA.882611,
  CC BY 3.0; doi 10.1594/PANGAEA.965497, CC BY 4.0).
  2024 onwards: INA, Sistema de Informacion y Alerta Hidrologico (alerta.ina.gob.ar/a5), which
  stores the Prefectura readings (site 34 = Rosario, variable 2 = height, procedure 1 = observed).
  Only derived figures are published; the daily series is fetched again on each run.

Outlook (no model of the basin yet): analog years. For the latest reading, take every past
day (1980 on) within 21 days of the same date of the year, a similar level and a similar
10-day trend, and see how the river moved over the next 1-28 days. Each year counts once
(days of one year are weighted by 1/their number). The method is checked on 1995-2023 against
"the river stays where it is" (persistence), without using the issue year itself.

Usage: python parana_draft.py --out latambranch/parana
"""
import argparse
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import latam_common as lc

PANGAEA = [
    ("https://doi.pangaea.de/10.1594/PANGAEA.882611?format=textfile", "doi:10.1594/PANGAEA.882611", "CC-BY-3.0"),
    ("https://doi.pangaea.de/10.1594/PANGAEA.965497?format=textfile", "doi:10.1594/PANGAEA.965497", "CC-BY-4.0"),
]
A5 = "https://alerta.ina.gob.ar/a5"
ESTACION_ID, VAR_ID, PROC_ID, UNIT_M = 34, 2, 1, 11
ANCHORS = [(0.08, 29.0), (2.47, 34.0)]      # (Rosario level m, allowed draft ft), BCR
CAP_FT = 34.0
RESTRICT_M = ANCHORS[-1][0]
T_PER_FT = 2000.0
USD_PER_T = 25.0
DAY_COST_USD = 15000.0
ALERT_M, EVAC_M = 5.00, 5.25                 # INA, Rosario
K = 28
TREND_D = 10
DOY_WIN = 21
BANDS = [(0.5, 0.3), (0.8, 0.5), (1.2, 0.8), (2.0, 99.0)]
MIN_YEARS, MIN_DAYS = 8, 30
START = "1980-01-01"
BT_START, BT_STEP = "1995-01-01", 5
SOURCES = [
    {"what": "levels 1875-2017", "cite": "Antico, A.; Aguiar, R.O.; Amsler, M.L. (2017), PANGAEA",
     "url": "https://doi.org/10.1594/PANGAEA.882611", "license": "CC BY 3.0"},
    {"what": "levels 2017-2023", "cite": "Antico, A.; Aguiar, R.O. (2024), PANGAEA",
     "url": "https://doi.org/10.1594/PANGAEA.965497", "license": "CC BY 4.0"},
    {"what": "levels 2024-", "cite": "INA, Alerta Hidrologico Cuenca del Plata (Prefectura Naval Argentina readings)",
     "url": "https://alerta.ina.gob.ar/a5/secciones"},
    {"what": "draft rule, t per ft, US$/t", "cite": "Bolsa de Comercio de Rosario (BCR), 2020-2022",
     "url": "https://www.bcr.com.ar/es/print/pdf/node/79277"},
]


# ---------- rule ----------
def draft_ft(h):
    (h0, d0), (h1, d1) = ANCHORS
    d = d0 + (np.asarray(h, dtype=float) - h0) * (d1 - d0) / (h1 - h0)
    return np.clip(d, 20.0, CAP_FT)


def shortfall_t(h):
    return (CAP_FT - draft_ft(h)) * T_PER_FT


# ---------- data ----------
def _empty():
    return pd.Series(dtype=float, index=pd.DatetimeIndex([]))


def parse_pangaea(text):
    lines = text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == "*/") + 1
    except StopIteration:
        start = 0
    rows = list(csv.reader(io.StringIO("\n".join(lines[start:])), delimiter="\t"))
    head = rows[0] if rows else []
    try:
        dcol = next(i for i, c in enumerate(head) if c.lower().startswith("date"))
        lcol = next(i for i, c in enumerate(head)
                    if ("level" in c.lower() or "stage" in c.lower() or "height" in c.lower())
                    and "**" not in c and "flag" not in c.lower())
    except StopIteration:
        # fallback: the first column in metres that is not a discharge or a flag
        cand = [i for i, c in enumerate(head) if "[m]" in c and "**" not in c and "flag" not in c.lower()]
        if not cand or not any(c.lower().startswith("date") for c in head):
            raise ValueError(f"columns not found; header {head[:8]!r}; text starts {text[:160]!r}")
        dcol = next(i for i, c in enumerate(head) if c.lower().startswith("date"))
        lcol = cand[0]
    out = {}
    for r in rows[1:]:
        if len(r) <= max(dcol, lcol) or not r[lcol].strip():
            continue
        try:
            out[pd.Timestamp(r[dcol][:10])] = float(r[lcol])
        except ValueError:
            continue
    return pd.Series(out, dtype=float).sort_index(), head[lcol]


def fetch_pangaea(log):
    parts = []
    for url, ref, lic in PANGAEA:
        try:
            s, col = parse_pangaea(lc.http_get(url, timeout=180).decode("utf-8", "replace"))
            if s.empty:
                raise ValueError("no rows parsed")
            lc.note(log, f"{ref}: {len(s)} days {s.index.min():%Y-%m-%d}..{s.index.max():%Y-%m-%d} (column '{col}')")
            parts.append(s)
        except Exception as e:  # noqa
            lc.note(log, f"{ref}: failed {type(e).__name__}: {str(e)[:300]}")
    if not parts:
        return _empty()
    s = pd.concat(parts)
    return s[~s.index.duplicated(keep="last")].sort_index()


def _json(url):
    return json.loads(lc.http_get(url, timeout=60, accept="application/json").decode("utf-8"))


def _rows(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("rows", "series", "observaciones", "data", "features"):
            if isinstance(x.get(k), list):
                return x[k]
    return []


def fetch_ina(t0, t1, log):
    """Daily Rosario levels from INA's a5 API (Prefectura readings), or an empty series."""
    sid = None
    for q in (f"estacion_id={ESTACION_ID}&var_id={VAR_ID}&proc_id={PROC_ID}&format=json",
              f"estacion_id={ESTACION_ID}&var_id={VAR_ID}&format=json"):
        try:
            rows = _rows(_json(f"{A5}/obs/puntual/series?{q}"))
        except Exception as e:  # noqa
            lc.note(log, f"a5 series ({q}): {type(e).__name__}: {e}")
            continue
        ids = []
        for r in rows:
            r = r.get("properties", r) if isinstance(r, dict) else {}
            uid = (r.get("unidades") or {}).get("id") if isinstance(r.get("unidades"), dict) else r.get("unit_id")
            pid = (r.get("procedimiento") or {}).get("id") if isinstance(r.get("procedimiento"), dict) else r.get("proc_id")
            if r.get("id") is not None:
                ids.append((0 if pid in (None, PROC_ID) and uid in (None, UNIT_M) else 1, r["id"]))
        lc.note(log, f"a5 series ({q}): {len(rows)} rows, ids {[i for _, i in sorted(ids)][:5]}")
        if ids:
            sid = sorted(ids)[0][1]
            break
    if sid is None:
        return _empty(), None
    ts, te = t0.strftime("%Y-%m-%d"), t1.strftime("%Y-%m-%d")
    for url in (f"{A5}/obs/puntual/series/{sid}/observaciones?timestart={ts}&timeend={te}&format=json",
                f"{A5}/getObservaciones?tipo=puntual&series_id={sid}&timestart={ts}&timeend={te}&format=json"):
        try:
            rows = _rows(_json(url))
        except Exception as e:  # noqa
            lc.note(log, f"a5 obs {url.split('?')[0].rsplit('/', 2)[-2]}: {type(e).__name__}: {e}")
            continue
        vals = {}
        for r in rows:
            t, v = r.get("timestart") or r.get("fecha"), r.get("valor")
            if t is None or v is None:
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if -3.0 < v < 12.0:
                vals.setdefault(pd.Timestamp(str(t)[:10]), []).append(v)
        s = pd.Series({d: float(np.mean(v)) for d, v in vals.items()}, dtype=float).sort_index() if vals else _empty()
        lc.note(log, f"a5 obs series {sid}: {len(rows)} readings, {len(s)} days"
                   + (f" {s.index.min():%Y-%m-%d}..{s.index.max():%Y-%m-%d}" if len(s) else ""))
        if len(s):
            return s, sid
    return _empty(), sid


def probe_forecast(log):
    """Look for public INA forecast runs at Rosario (logged only; not used yet)."""
    try:
        rows = _rows(_json(f"{A5}/sim/calibrados?estacion_id={ESTACION_ID}&var_id={VAR_ID}&format=json"))
        ids = [r.get("id") for r in rows if isinstance(r, dict)][:10]
        lc.note(log, f"a5 forecasts at Rosario: {len(rows)} calibrated models {ids}")
    except Exception as e:  # noqa
        lc.note(log, f"a5 forecasts: {type(e).__name__}: {e}")


# ---------- analogs ----------
def prepare(s):
    s = s[s.index >= START].asfreq("D").interpolate(limit=3, limit_area="inside")
    h = s.to_numpy(dtype=float)
    n = len(h)
    D = np.full((n, K), np.nan)
    for k in range(1, K + 1):
        D[: n - k, k - 1] = h[k:] - h[: n - k]
    trend = np.full(n, np.nan)
    trend[TREND_D:] = h[TREND_D:] - h[: n - TREND_D]
    ok = ~np.isnan(h) & ~np.isnan(trend)
    return {"dates": s.index, "h": h, "D": D, "trend": trend, "doy": s.index.dayofyear.to_numpy(),
            "year": s.index.year.to_numpy(), "ok": ok, "full": ok & ~np.isnan(D).any(axis=1)}


def wquant(x, w, qs):
    o = np.argsort(x)
    x, w = x[o], w[o]
    c = (np.cumsum(w) - 0.5 * w) / w.sum()
    return [float(np.interp(q, c, x)) for q in qs]


def analogs(P, i0, exclude_days=None):
    h0, d0 = P["h"][i0], P["trend"][i0]
    dd = np.abs(P["doy"] - P["doy"][i0])
    dd = np.minimum(dd, 365 - dd)
    base = P["full"] & (dd <= DOY_WIN)
    if exclude_days:
        base &= np.abs(np.arange(len(base)) - i0) > exclude_days
    for band in BANDS:
        m = base & (np.abs(P["h"] - h0) <= band[0]) & (np.abs(P["trend"] - d0) <= band[1])
        yrs, cnt = np.unique(P["year"][m], return_counts=True)
        if len(yrs) >= MIN_YEARS and m.sum() >= MIN_DAYS:
            break
    per_year = dict(zip(yrs, cnt))
    w = np.array([1.0 / per_year[y] for y in P["year"][m]]) if m.any() else np.array([])
    return m, w, band, len(yrs)


def outlook(P, i0, exclude_days=None):
    m, w, band, nyears = analogs(P, i0, exclude_days)
    if not m.any() or nyears < MIN_YEARS:
        return None
    lev = P["h"][i0] + P["D"][m]                  # (analogs, K)
    sf = shortfall_t(lev)
    days = []
    for k in range(K):
        q10, q50, q90 = wquant(lev[:, k], w, (0.1, 0.5, 0.9))
        days.append({"k": k + 1, "q10": round(q10, 2), "q50": round(q50, 2), "q90": round(q90, 2),
                     "p_restricted": round(float(np.average(lev[:, k] < RESTRICT_M, weights=w)), 3),
                     "e_shortfall_t": round(float(np.average(sf[:, k], weights=w)), 0)})
    return {"analog_days": int(m.sum()), "analog_years": nyears,
            "band_m": band[0], "trend_band_m": band[1] if band[1] < 50 else None, "days": days}


def backtest(P):
    dates = P["dates"]
    i_start = int(np.searchsorted(dates, pd.Timestamp(BT_START)))
    rec = {k: {"ae": [], "ae_p": [], "cov": [], "b": [], "b_p": [], "low": []} for k in (7, 14, 28)}
    issues = 0
    for i0 in range(i_start, len(dates) - K, BT_STEP):
        if not P["full"][i0]:
            continue
        o = outlook(P, i0, exclude_days=365)
        if not o:
            continue
        issues += 1
        h0 = P["h"][i0]
        for k in rec:
            obs = h0 + P["D"][i0, k - 1]
            d = o["days"][k - 1]
            r = rec[k]
            r["ae"].append(abs(d["q50"] - obs))
            r["ae_p"].append(abs(h0 - obs))
            r["cov"].append(d["q10"] <= obs <= d["q90"])
            ev = float(obs < RESTRICT_M)
            r["b"].append((d["p_restricted"] - ev) ** 2)
            r["b_p"].append((float(h0 < RESTRICT_M) - ev) ** 2)
            r["low"].append(h0 < 3.0)
    out = {"issues": issues, "period": f"{BT_START[:4]}-{dates[-1 - K].year}", "step_days": BT_STEP,
           "rule": "issue year excluded (analogs more than 365 days away)", "by_k": {}}
    for k, r in rec.items():
        ae, aep, low = np.array(r["ae"]), np.array(r["ae_p"]), np.array(r["low"], dtype=bool)
        out["by_k"][str(k)] = {
            "mae_m": round(float(ae.mean()), 3), "mae_persistence_m": round(float(aep.mean()), 3),
            "skill_vs_persistence": round(float(1 - ae.mean() / aep.mean()), 3),
            "coverage_10_90": round(float(np.mean(r["cov"])), 3),
            "brier_restricted": round(float(np.mean(r["b"])), 4),
            "brier_restricted_persistence": round(float(np.mean(r["b_p"])), 4),
            "low_water": {"n": int(low.sum()),
                          "mae_m": round(float(ae[low].mean()), 3) if low.any() else None,
                          "mae_persistence_m": round(float(aep[low].mean()), 3) if low.any() else None}}
    return out


# ---------- ledger ----------
def ledger(s, first=1990):
    rows = []
    for y, g in s[s.index.year >= first].groupby(s[s.index.year >= first].index.year):
        g = g.dropna()
        if len(g) < 200 and y != s.index.max().year:
            continue
        sf = shortfall_t(g.to_numpy())
        rows.append({"year": int(y), "days": int(len(g)), "partial": bool(len(g) < 360),
                     "restricted_days": int((g < RESTRICT_M).sum()),
                     "mean_level_m": round(float(g.mean()), 2), "min_level_m": round(float(g.min()), 2),
                     "min_date": g.idxmin().strftime("%Y-%m-%d"),
                     "mean_draft_ft": round(float(draft_ft(g.to_numpy()).mean()), 2),
                     "mean_shortfall_t": round(float(sf.mean()), 0),
                     "mean_shortfall_restricted_t": round(float(sf[sf > 0].mean()), 0) if (sf > 0).any() else 0})
    return rows


def climate(s, first=1990):
    g = s[s.index.year >= first].dropna()
    return [{"month": int(m), "p_restricted": round(float((x < RESTRICT_M).mean()), 3),
             "median_level_m": round(float(x.median()), 2)} for m, x in g.groupby(g.index.month)]


def build(now=None, log=None):
    now = now or datetime.now(timezone.utc)
    log = [] if log is None else log
    hist = fetch_pangaea(log)
    # without PANGAEA, ask INA for the long record too (the analogs need decades)
    t_ina = pd.Timestamp("2023-10-01") if len(hist) else pd.Timestamp(START)
    ina, sid = fetch_ina(t_ina, pd.Timestamp(now.date()) + timedelta(days=1), log)
    probe_forecast(log)
    overlap = None
    if len(hist) and len(ina):
        common = hist.index.intersection(ina.index)
        if len(common) >= 5:
            overlap = {"days": int(len(common)), "mean_diff_m": round(float((ina[common] - hist[common]).mean()), 3)}
            lc.note(log, f"PANGAEA vs INA overlap: {overlap}")
    cut = ina.index.min() if len(ina) else None
    s = pd.concat([hist if cut is None else hist[hist.index < cut], ina]).sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if s.empty:
        raise SystemExit("no Rosario levels at all")
    P = prepare(s)
    if not P["ok"].any():
        raise SystemExit("no usable Rosario levels")
    i0 = int(np.flatnonzero(P["ok"])[-1])
    d0 = P["dates"][i0]
    age = (pd.Timestamp(now.date()) - d0).days
    h0 = float(P["h"][i0])
    cur = {"date": d0.strftime("%Y-%m-%d"), "level_m": round(h0, 2), "trend10_m": round(float(P["trend"][i0]), 2),
           "draft_ft": round(float(draft_ft(h0)), 2), "shortfall_t": round(float(shortfall_t(h0)), 0),
           "age_days": int(age), "stale": bool(age > 5), "source": "INA a5" if len(ina) and d0 >= ina.index.min() else "PANGAEA"}
    o = outlook(P, i0)
    if o:
        for d in o["days"]:
            d["date"] = (d0 + timedelta(days=d["k"])).strftime("%Y-%m-%d")
    bt = backtest(P) if P["full"].sum() > 3650 else None
    return {
        "issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "station": {"name": "Rosario", "river": "Parana", "lat": -32.95, "lon": -60.63,
                    "alert_m": ALERT_M, "evacuation_m": EVAC_M, "ina_series_id": sid},
        "rule": {"anchors_m_ft": ANCHORS, "cap_ft": CAP_FT, "restricted_below_m": RESTRICT_M,
                 "tonnes_per_ft": T_PER_FT, "usd_per_tonne_short": USD_PER_T, "day_cost_usd_default": DAY_COST_USD,
                 "text": "allowed draft rises linearly from 29 ft at 0.08 m to 34 ft at 2.47 m (BCR), capped at "
                         "34 ft; cargo short = (34 - draft) x 2,000 t; US$25 per tonne short (BCR)"},
        "current": cur,
        "outlook": o,
        "backtest": bt,
        "ledger": ledger(s),
        "climate": climate(s),
        "overlap": overlap,
        "sources": SOURCES,
        "log": log,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    log = []
    rep = build(log=log)
    os.makedirs(a.out, exist_ok=True)
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    c = rep["current"]
    print(f"Rosario {c['date']} ({c['source']}, {c['age_days']} d old): {c['level_m']} m, 10-day change "
          f"{c['trend10_m']:+.2f} m -> draft {c['draft_ft']} ft, short {c['shortfall_t']:,.0f} t per ship")
    if rep["outlook"]:
        o = rep["outlook"]
        print(f"  outlook from {o['analog_days']} analog days in {o['analog_years']} years (band +/-{o['band_m']} m)")
        for d in o["days"]:
            if d["k"] in (7, 14, 21, 28):
                print(f"  +{d['k']:2d} d {d['date']}: {d['q10']:.2f} / {d['q50']:.2f} / {d['q90']:.2f} m, "
                      f"P(restricted) {d['p_restricted']:.0%}, E[short] {d['e_shortfall_t']:,.0f} t")
    for k, b in (rep["backtest"] or {}).get("by_k", {}).items():
        print(f"  backtest +{k} d: MAE {b['mae_m']} m vs persistence {b['mae_persistence_m']} m "
              f"(skill {b['skill_vs_persistence']:+.0%}), 10-90 % coverage {b['coverage_10_90']:.0%}, "
              f"Brier {b['brier_restricted']} vs {b['brier_restricted_persistence']}")
    for r in rep["ledger"][-8:]:
        print(f"  {r['year']}: {r['restricted_days']:3d} restricted days, mean draft {r['mean_draft_ft']} ft, "
              f"min {r['min_level_m']} m ({r['min_date']})")


if __name__ == "__main__":
    main()
