"""
Batimetrix - Chile: can open Copernicus wave data explain port closures from swell?

Chilean ports close when swell ("marejadas") makes berthing unsafe. Day-by-day closure
records are not open (DIRECTEMAR issues them as paid certificates), but yearly closure
counts are published, so this script calibrates first:

  labels   Camport (Camara Maritima y Portuaria de Chile) report, Aug 2021: average closure
           days per year by port (period not stated in the press coverage);
           AFP, 2021: San Antonio closed 74 days in 2021.
  waves    Copernicus Marine global wave model (MFWAM): significant wave height VHM0, peak
           period VTPK and mean direction VMDR, 3-hourly, at a point just off each port.
  method   for each port, the offshore wave height X at which the number of days with a
           daily maximum VHM0 >= X equals the label. A port that closes often at a low X
           is badly exposed; ports in the same bay should get similar X. The monthly
           distribution of the days above X shows whether it matches the winter swell
           season. Published berthing limits (San Antonio: Hm0 1.8-2.0 m at the berth,
           period <= 12 s; Ventanas: 1.0-1.4 m; Arica: 1.5-1.75 m) are inside the harbour,
           so X / limit is the sheltering the harbour gives.

This is a calibration, not a validation: a yearly count cannot show which days were
right. The next step is day-by-day labels (our own log of the live port status, or the
records themselves) to measure hits, misses and lead time.

Usage (Copernicus login needed, as for the other workflows):
    python chile_backtest.py --years 2016-2021 --out chile_out
Data: E.U. Copernicus Marine Service Information (GLOBAL_MULTIYEAR_WAV_001_032,
GLOBAL_ANALYSISFORECAST_WAV_001_027).
"""
import argparse
import json
import math
import os
import time
from datetime import datetime, timezone

import numpy as np

# Wave datasets, tried in order for each period (multi-year reanalysis, its interim
# extension, then the analysis/forecast product, which starts in June 2022).
DS_MY = ["cmems_mod_glo_wav_my_0.2deg_PT3H-i", "cmems_mod_glo_wav_myint_0.2deg_PT3H-i"]
DS_NRT = ["cmems_mod_glo_wav_anfc_0.083deg_PT3H-i"]
VARS = ["VHM0", "VTPK", "VMDR"]
BOX_DEG = 0.35
X_GRID = np.round(np.arange(1.0, 6.01, 0.05), 2)

# Ports: offshore point (lat, lon) a few miles seaward, labels and published limits.
# Ports in one bay share a point (Quintero/Ventanas, Mejillones/Angamos, Lirquen/Penco).
PORTS = {
    "Arica":          {"pt": (-18.47, -70.42), "camport_days": 27.5, "limit_hs_m": "1.5-1.75"},
    "Iquique":        {"pt": (-20.20, -70.26), "camport_days": 16.9},
    "Mejillones":     {"pt": (-22.95, -70.55), "camport_days": 43.1},
    "Puerto Angamos": {"pt": (-22.95, -70.55), "camport_days": 29.5},
    "Antofagasta":    {"pt": (-23.65, -70.52), "camport_days": 72.8},
    "Quintero":       {"pt": (-32.73, -71.62), "camport_days": 132.4},
    "Ventanas":       {"pt": (-32.73, -71.62), "camport_days": 120.8, "limit_hs_m": "1.0-1.4"},
    "Valparaiso":     {"pt": (-32.98, -71.72), "camport_days": 4.7, "sheltered": True},   # inside a breakwater
    "San Antonio":    {"pt": (-33.58, -71.74), "camport_days": 80.1, "days_2021": 74, "limit_hs_m": "1.8-2.0"},
    "Lirquen":        {"pt": (-36.55, -73.08), "camport_days": 18.8},
    "Penco":          {"pt": (-36.55, -73.08), "camport_days": 18.8},
    "Coronel":        {"pt": (-37.02, -73.28), "camport_days": 19.9},
}
SOURCES = {
    "camport_days": "Camport report via MundoMaritimo, 6 Aug 2021 (average closure days per year; period not stated)",
    "days_2021": "AFP via Excelsior: San Antonio closed 74 days in 2021",
    "limit_hs_m": "SIOP 2024 (Perez et al.): berthing limits inside the harbour",
}


def _iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


NOTICES = []        # producer warnings seen while reading ("... is currently being updated ...")


def _notice_hook():
    """Keep the toolbox's warnings about a dataset being updated, once, for the output."""
    import logging

    class Keep(logging.Handler):
        def emit(self, rec):
            m = rec.getMessage()
            if "being updated" in m or "will be retired" in m:
                m = m.split(" - ", 2)[-1].strip()
                if m not in NOTICES:
                    NOTICES.append(m[:300])
    lg = logging.getLogger("copernicusmarine")
    if not any(isinstance(h, logging.Handler) and h.__class__.__name__ == "Keep" for h in lg.handlers):
        lg.addHandler(Keep(level=logging.WARNING))


def _versions(ds_id):
    """Other published versions of a dataset (newest first), for when the default one has no data."""
    try:
        import copernicusmarine
        cat = copernicusmarine.describe(dataset_id=ds_id, disable_progress_bar=True)
        out = []
        for prod in getattr(cat, "products", []) or []:
            for ds in getattr(prod, "datasets", []) or []:
                if getattr(ds, "dataset_id", None) == ds_id:
                    out += [getattr(v, "label", None) for v in getattr(ds, "versions", []) or []]
        return sorted({v for v in out if v}, reverse=True)
    except Exception:  # noqa: describe is a convenience, never a reason to fail
        return []


def _open(ds_id, pt, a, b, version=None):
    import copernicusmarine
    lat, lon = pt
    kw = dict(dataset_id=ds_id, variables=VARS,
              minimum_longitude=lon - BOX_DEG, maximum_longitude=lon + BOX_DEG,
              minimum_latitude=lat - BOX_DEG, maximum_latitude=lat + BOX_DEG,
              start_datetime=_iso(a), end_datetime=_iso(b))
    if version:
        kw["dataset_version"] = version
    return copernicusmarine.open_dataset(**kw).load()


def _pick(ds, pt):
    """The ocean cell nearest to pt and its series, judged only on the time steps that hold data
    (a dataset being updated can have empty steps at its end)."""
    lat, lon = pt
    hs = ds["VHM0"].transpose("time", "latitude", "longitude").values
    la, lo = ds["latitude"].values, ds["longitude"].values
    has = np.isfinite(hs).any(axis=(1, 2))           # time steps with any value in the box
    if has.sum() < 8:
        raise ValueError(f"only {int(has.sum())} of {len(has)} time steps hold data")
    ok = np.isfinite(hs[has]).mean(axis=0) > 0.9
    if not ok.any():
        raise ValueError("no ocean cell in the box")
    d = np.full(ok.shape, np.inf)
    for i in range(len(la)):
        for j in range(len(lo)):
            if ok[i, j]:
                d[i, j] = math.hypot(la[i] - lat, (lo[j] - lon) * math.cos(math.radians(lat)))
    i, j = np.unravel_index(np.argmin(d), d.shape)
    tt = np.array([datetime.fromisoformat(str(x)[:19]).replace(tzinfo=timezone.utc).timestamp()
                   for x in ds["time"].values])
    got = {"t": tt[has], "cells": [(float(la[i]), float(lo[j]))], "empty_steps": int((~has).sum())}
    for v in VARS:
        got[v] = ds[v].transpose("time", "latitude", "longitude").values[has, i, j].astype("float32")
    return got


def fetch_ids(pt, a, b, ids, log):
    """3-hourly VHM0/VTPK/VMDR from the first dataset in ids that works, at the ocean cell
    nearest to pt: dict(t, VHM0, VTPK, VMDR, cells=[cell], datasets=[id]) or None. Empty time steps
    are dropped; when the default version holds no usable data, the other published versions are tried."""
    _notice_hook()
    for ds_id in ids:
        for version in [None] + _versions_cached(ds_id):
            try:
                got = _pick(_open(ds_id, pt, a, b, version), pt)
                got["datasets"] = [ds_id + (f" (version {version})" if version else "")]
                log(f"    {got['datasets'][0]}: {len(got['t'])} times, cell {got['cells'][0]}"
                    + (f", {got['empty_steps']} empty steps dropped" if got["empty_steps"] else ""))
                return got
            except Exception as e:  # noqa
                log(f"    {ds_id}{' version ' + version if version else ''}: {str(e)[:150]}")
                if version is None and "no ocean cell" not in str(e) and "hold data" not in str(e):
                    break          # a real error (login, network): other versions will not help
    return None


_VERS = {}


def _versions_cached(ds_id):
    if ds_id not in _VERS:
        _VERS[ds_id] = _versions(ds_id)[:3]
    return _VERS[ds_id]


def fetch_forecast(pt, a, b, ids, log, shrink_d=(0, 2, 4)):
    """fetch_ids for a forecast window that may reach past the producer's newest run: when the full
    window fails (a late or short run makes a strict subset fail), the end is pulled in by 2 and then
    4 days. Returns (data or None, the last error lines seen)."""
    seen = []

    def say(msg):
        seen.append(msg)
        log(msg)
    for d in shrink_d:
        got = fetch_ids(pt, a, b - d * 86400, ids, say)
        if got:
            if d:
                log(f"    window shortened by {d} days")
            return got, []
    return None, [m.strip() for m in seen[-2:]]


def fetch_point(pt, t0, t1, log):
    """Reanalysis before June 2022, the analysis/forecast product after, joined in time order."""
    cut = datetime(2022, 6, 1, tzinfo=timezone.utc).timestamp()
    pieces = []
    for ids, a, b in ((DS_MY, t0, min(t1, cut)), (DS_NRT, max(t0, cut), t1)):
        if a < b:
            got = fetch_ids(pt, a, b, ids, log)
            if got:
                pieces.append(got)
    if not pieces:
        return None
    out = {"t": np.concatenate([p["t"] for p in pieces]), "cells": [c for p in pieces for c in p["cells"]],
           "datasets": [d for p in pieces for d in p["datasets"]]}
    for v in VARS:
        out[v] = np.concatenate([p[v] for p in pieces])
    order = np.argsort(out["t"])
    for k in ["t"] + VARS:
        out[k] = out[k][order]
    return out


def daily(series):
    """Per UTC day: max VHM0, VTPK at that time, VMDR at that time."""
    days = {}
    for t, h, tp, d in zip(series["t"], series["VHM0"], series["VTPK"], series["VMDR"]):
        if not np.isfinite(h):
            continue
        k = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")
        if k not in days or h > days[k][0]:
            days[k] = (float(h), float(tp), float(d))
    return days


def mean_counts(days_by_year):
    """Mean yearly number of days with daily max >= x, for every x in X_GRID."""
    years = sorted(days_by_year)
    counts = np.array([[sum(1 for v in days_by_year[y].values() if v[0] >= x) for x in X_GRID] for y in years])
    return counts, years


def calibrate(days_by_year, target_per_year):
    """X with mean yearly count of days (daily max >= X) closest to the target."""
    counts, years = mean_counts(days_by_year)
    mean = counts.mean(axis=0)
    k = int(np.argmin(np.abs(mean - target_per_year)))
    return float(X_GRID[k]), float(mean[k]), {y: int(counts[i, k]) for i, y in enumerate(years)}


def leave_one_out(results, curves):
    """Out-of-sample test across ports: each port's closure days predicted with the median X
    of the ports at other offshore points (no tuning on the port itself)."""
    rows = []
    for r in results:
        if "camport" not in r:
            continue
        others = [o["camport"]["x_m"] for o in results
                  if "camport" in o and tuple(o["point"]) != tuple(r["point"]) and not o.get("sheltered")]
        if len(others) < 3:
            continue
        x = float(np.median(others))
        k = int(np.argmin(np.abs(X_GRID - x)))
        pred = float(curves[r["port"]][k])
        rows.append({"port": r["port"], "x_from_others_m": round(x, 2), "predicted_days": round(pred, 1),
                     "camport_days": r["camport"]["target_days"], "sheltered": bool(r.get("sheltered"))})
    exposed = [x for x in rows if not x["sheltered"]]
    out = {"rows": rows}
    if len(exposed) >= 4:
        a = np.array([x["predicted_days"] for x in exposed])
        b = np.array([x["camport_days"] for x in exposed])
        ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
        out["spearman_exposed"] = round(float(np.corrcoef(ra, rb)[0, 1]), 2)
        out["median_abs_error_days_exposed"] = round(float(np.median(np.abs(a - b))), 1)
        out["range_camport_days_exposed"] = [float(b.min()), float(b.max())]
    return out


def months_above(days_by_year, x):
    m = np.zeros(12, int)
    for days in days_by_year.values():
        for k, v in days.items():
            if v[0] >= x:
                m[int(k[5:7]) - 1] += 1
    return m.tolist()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="2016-2021", help="e.g. 2016-2021")
    ap.add_argument("--ports", default="", help="comma list; default all")
    ap.add_argument("--out", default="chile_out")
    a = ap.parse_args()
    y0, y1 = [int(x) for x in a.years.split("-")] if "-" in a.years else (int(a.years), int(a.years))
    names = [p.strip() for p in a.ports.split(",") if p.strip()] or list(PORTS)
    os.makedirs(a.out, exist_ok=True)
    lines = []
    log = lambda s: (print(s, flush=True), lines.append(s))
    cache = {}
    results, curves = [], {}
    for name in names:
        p = PORTS[name]
        log(f"{name}:")
        if p["pt"] not in cache:
            t0 = datetime(y0, 1, 1, tzinfo=timezone.utc).timestamp()
            t1 = datetime(y1, 12, 31, 21, tzinfo=timezone.utc).timestamp()
            s = time.time()
            cache[p["pt"]] = fetch_point(p["pt"], t0, t1, log)
            log(f"    read in {time.time() - s:.0f} s")
        ser = cache[p["pt"]]
        if ser is None:
            results.append({"port": name, "error": "no wave data"})
            continue
        d = daily(ser)
        by_year = {y: {k: v for k, v in d.items() if k.startswith(str(y))} for y in range(y0, y1 + 1)}
        by_year = {y: v for y, v in by_year.items() if len(v) > 300}
        r = {"port": name, "point": p["pt"], "cells": ser["cells"], "datasets": ser["datasets"],
             "years": sorted(by_year), "limit_hs_m": p.get("limit_hs_m"), "sheltered": p.get("sheltered", False)}
        curves[name] = mean_counts(by_year)[0].mean(axis=0)
        hs_all = np.array([v[0] for days in by_year.values() for v in days.values()])
        r["daily_max_hs_p50_p90_p99"] = [round(float(np.percentile(hs_all, q)), 2) for q in (50, 90, 99)]
        x, got, per_year = calibrate(by_year, p["camport_days"])
        r["camport"] = {"target_days": p["camport_days"], "x_m": x, "mean_days_at_x": round(got, 1),
                        "days_by_year": per_year, "months_above_x": months_above(by_year, x)}
        if "days_2021" in p and 2021 in by_year:
            x21, got21, _ = calibrate({2021: by_year[2021]}, p["days_2021"])
            r["year_2021"] = {"target_days": p["days_2021"], "x_m": x21, "days_at_x": round(got21, 1),
                              "days_2021_at_camport_x": sum(1 for v in by_year[2021].values() if v[0] >= x)}
        results.append(r)
        log(f"    offshore X = {x} m gives {got:.1f} days/yr (Camport {p['camport_days']}); "
            f"months above X: {r['camport']['months_above_x']}")
        if "year_2021" in r:
            y = r["year_2021"]
            log(f"    2021: X = {y['x_m']} m gives {y['days_at_x']} days (AFP {y['target_days']}); "
                f"the Camport X gives {y['days_2021_at_camport_x']} days")
    loo = leave_one_out(results, curves)
    rep = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "years": [y0, y1], "sources": SOURCES, "ports": results, "leave_one_out": loo,
           "note": "Calibration of an offshore wave-height threshold to yearly closure counts; "
                   "not a day-by-day validation.",
           "attribution": "E.U. Copernicus Marine Service Information"}
    with open(os.path.join(a.out, "chile_backtest.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    md = ["# Chile: offshore swell vs port closures (calibration)", "",
          f"Years {y0}-{y1}. Copernicus Marine global waves (MFWAM), daily maximum Hs just off each port.", "",
          "| port | Camport days/yr | offshore X (m) | days/yr at X | Hs p50 / p90 / p99 (m) | winter share (May-Aug) | berth limit (m) |",
          "|---|---|---|---|---|---|---|"]
    for r in results:
        if "error" in r:
            md.append(f"| {r['port']} | | {r['error']} | | | | |")
            continue
        c = r["camport"]
        m = c["months_above_x"]
        winter = sum(m[4:8]) / max(1, sum(m))
        md.append(f"| {r['port']} | {c['target_days']} | {c['x_m']} | {c['mean_days_at_x']} | "
                  f"{' / '.join(str(v) for v in r['daily_max_hs_p50_p90_p99'])} | {winter:.0%} | {r.get('limit_hs_m') or ''} |")
    sa = next((r for r in results if r.get("year_2021")), None)
    if sa:
        y = sa["year_2021"]
        md += ["", f"San Antonio 2021: {y['days_at_x']} days at X = {y['x_m']} m against 74 reported; "
               f"the multi-year X gives {y['days_2021_at_camport_x']} days."]
    if loo.get("rows"):
        md += ["", "Out-of-sample across ports: each port predicted with the median X of the other offshore points.", "",
               "| port | X from the others (m) | predicted days/yr | Camport days/yr |", "|---|---|---|---|"]
        md += [f"| {x['port']}{' (sheltered)' if x['sheltered'] else ''} | {x['x_from_others_m']} | "
               f"{x['predicted_days']} | {x['camport_days']} |" for x in loo["rows"]]
        if "spearman_exposed" in loo:
            md += ["", f"Exposed ports: rank correlation {loo['spearman_exposed']}, median error "
                   f"{loo['median_abs_error_days_exposed']} days/yr (closure days range "
                   f"{loo['range_camport_days_exposed'][0]:.0f}-{loo['range_camport_days_exposed'][1]:.0f})."]
        log("\n".join(md[-(len(loo["rows"]) + 6):]))
    md += ["", "Sources: " + "; ".join(SOURCES.values()) + ". E.U. Copernicus Marine Service Information."]
    with open(os.path.join(a.out, "chile_backtest.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
