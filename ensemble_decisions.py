"""Probabilistic decisions: the chance that a port closes or a strait stops, from 50 forecasts.

A single forecast says "closed" or "open". The ECMWF wave ensemble runs the same forecast 50
times from slightly different starts, so the share of runs that reach a location's threshold
is a probability. A user then acts (waits, delays, reroutes) when that probability is at least
their cost/loss ratio C/L: C is what acting costs (say a day of ship time), L what being caught
costs (say three lost days). That threshold is the optimal one for a user who knows C and L
(the cost-loss model, Thompson 1952; Murphy 1977; Richardson 2000).

Locations and thresholds come from the calibrated models already running:
  Chile ports  - chile_forecast.py (chile-data branch), threshold X in Copernicus Marine scale
  Cook Strait  - cook_strait.py (oceania-data branch), X calibrated on reported cancellations
Ensemble: ECMWF ENS-WAM open data (stream waef, 50 perturbed members, significant wave height
swh, 0.25 deg), steps 0-144 h every 6 h and 156-240 h every 12 h, latest 00/12 UTC run.
The two wave models differ in level, so each location's ensemble is scaled to the Copernicus
forecast: k = (mean Copernicus Hs over the first 24 h) / (mean ensemble-mean Hs over the same
hours), kept between 0.6 and 1.6, and every member is multiplied by k. The ensemble's own
timing and spread are kept; only its level is matched to the scale X was calibrated on.

Outputs (decisions-data branch):
  latest.json            per location: 6-hourly and daily probabilities, the single Copernicus
                         forecast's yes/no, the scale k
  archive/<day>/<HHMM>.json.gz   what was issued, as issued (point in time)
  truth.json             daily maximum Hs from the Copernicus analysis, per location and day
  verification.json      Relative Economic Value (Richardson 2000) of acting on the ensemble
                         probability vs acting on the single forecast, for C/L from 0.05 to
                         0.95, by lead time; Brier score and reliability. Truth is the analysis
                         reaching X (a model world), not a reported closure.

Data: Contains modified ECMWF open data (CC BY 4.0) and E.U. Copernicus Marine Service
Information. Needs ecmwf-opendata, eccodes, copernicusmarine (installed by the workflow) and
the Copernicus secrets.

Usage: python ensemble_decisions.py --out decisionsbranch
"""
import argparse
import glob
import gzip
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone

import numpy as np

import latam_common as lc

CHILE_URL = "https://raw.githubusercontent.com/Batimetrix/batimetrix/chile-data/latest.json"
COOK_URL = "https://raw.githubusercontent.com/Batimetrix/batimetrix/oceania-data/cook/latest.json"
ENS_STEPS = list(range(0, 145, 6)) + list(range(156, 241, 12))
CHUNK = 6                      # steps per download request
SOURCES = ("azure", "aws", "ecmwf")
SOURCE_MAX_S = 900
SCALE_LIMITS = (0.6, 1.6)
CL_GRID = [round(0.05 * i, 2) for i in range(1, 20)]
LEAD_GROUPS = {"1-3": (1, 3), "4-7": (4, 7), "8-10": (8, 10)}
KEEP_DAYS = 120
ATTR = "Contains modified ECMWF open data (CC BY 4.0) and E.U. Copernicus Marine Service Information"


def _iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def slug(name):
    s = name.lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def nz_offset_h(t):
    m = datetime.fromtimestamp(t, tz=timezone.utc).month
    return 13 if m >= 10 or m <= 3 else 12


def day_of(t, tz):
    off = nz_offset_h(t) if tz == "nz" else 0
    return datetime.fromtimestamp(t + off * 3600, tz=timezone.utc).strftime("%Y-%m-%d")


# ---------- locations ----------
def locations(log):
    out = []
    try:
        ch = json.loads(lc.http_get(CHILE_URL, timeout=60).decode("utf-8"))
        for p in ch.get("ports", []):
            st = [[_ts(s[0]), float(s[1])] for s in p.get("steps", []) if s[1] is not None]
            if not st:
                continue
            out.append({"id": "cl_" + slug(p["port"]), "name": p["port"], "region": "Chile", "kind": "port",
                        "event": "port_closed", "point": p["point"], "x_m": float(p["x_m"]), "tz": "utc",
                        "sheltered": bool(p.get("sheltered")), "steps": st, "issued": ch.get("issued_utc")})
        lc.note(log, f"Chile: {sum(1 for o in out if o['region'] == 'Chile')} ports")
    except Exception as e:  # noqa
        lc.note(log, f"Chile forecast not read: {type(e).__name__}: {str(e)[:120]}")
    try:
        ck = json.loads(lc.http_get(COOK_URL, timeout=60).decode("utf-8"))
        st = [[_ts(s[0]), float(s[1])] for s in (ck.get("outlook") or {}).get("steps", []) if s[1] is not None]
        if st:
            out.append({"id": "nz_cook_strait", "name": "Cook Strait", "region": "New Zealand", "kind": "strait",
                        "event": "sailings_cancelled", "point": list(ck["point"]), "x_m": float(ck["calibration"]["x_m"]),
                        "tz": "nz", "sheltered": False, "steps": st, "issued": ck.get("issued_utc")})
            lc.note(log, "Cook Strait: read")
        else:
            lc.note(log, "Cook Strait: no forecast steps yet (cook_strait.py keeps them from its next run)")
    except Exception as e:  # noqa
        lc.note(log, f"Cook Strait forecast not read: {type(e).__name__}: {str(e)[:120]}")
    return out


# ---------- ECMWF ensemble ----------
def candidate_runs(now):
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for back in range(0, 3):
        for hh in (12, 0):
            run = day - timedelta(days=back) + timedelta(hours=hh)
            if run <= now - timedelta(hours=9):
                out.append(run)
    return out


def download(run, steps, target, log):
    from ecmwf.opendata import Client
    from fetch_wind import _limited
    last = None
    for src in SOURCES:
        for typ in ("pf", "ef"):
            try:
                _limited(SOURCE_MAX_S, lambda: Client(source=src).retrieve(
                    date=run.strftime("%Y%m%d"), time=run.hour, stream="waef", type=typ,
                    step=steps, param="swh", target=target))
                return src, typ
            except Exception as e:  # noqa
                last = e
                lc.note(log, f"  {src}/{typ} {run:%Y-%m-%d %H}z steps {steps[0]}-{steps[-1]}: {str(e)[:120]}")
    raise RuntimeError(last)


def nearest_ocean(lats, lons, vals2d, pt, box=0.5):
    """Index of the nearest grid cell with a value, within +/- box degrees of pt."""
    la, lo = pt
    best, bd = None, 9e9
    for j in np.flatnonzero(np.abs(lats - la) <= box):
        dlon = np.abs(((lons - lo) + 180) % 360 - 180)
        for i in np.flatnonzero(dlon <= box):
            if np.isfinite(vals2d[j, i]):
                d = (lats[j] - la) ** 2 + dlon[i] ** 2
                if d < bd:
                    best, bd = (j, i), d
    return best


def read_points(path, pts, cache):
    """{(member, step): [Hs at each point]} from an ENS-WAM GRIB file."""
    import eccodes
    from fetch_wind import grid_axes
    out = {}
    with open(path, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                if eccodes.codes_get(gid, "shortName") != "swh":
                    continue
                num = int(eccodes.codes_get(gid, "number"))
                step = int(eccodes.codes_get(gid, "endStep"))
                ni, nj = int(eccodes.codes_get(gid, "Ni")), int(eccodes.codes_get(gid, "Nj"))
                if "idx" not in cache:
                    lats, lons = grid_axes(ni, nj, float(eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")),
                                           float(eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")),
                                           float(eccodes.codes_get(gid, "iDirectionIncrementInDegrees")),
                                           float(eccodes.codes_get(gid, "jDirectionIncrementInDegrees")),
                                           int(eccodes.codes_get(gid, "jScansPositively")),
                                           int(eccodes.codes_get(gid, "iScansNegatively")))
                    cache["grid"] = (lats, lons)
                vals = np.asarray(eccodes.codes_get_array(gid, "values"), dtype=float)
                if int(eccodes.codes_get(gid, "bitmapPresent")):
                    vals[vals == float(eccodes.codes_get(gid, "missingValue"))] = np.nan
                v2 = vals.reshape(nj, ni)
                if "idx" not in cache:
                    lats, lons = cache["grid"]
                    cache["idx"] = [nearest_ocean(lats, lons, v2, p) for p in pts]
                out[(num, step)] = [float(v2[ji]) if ji else np.nan for ji in cache["idx"]]
            finally:
                eccodes.codes_release(gid)
    return out


def fetch_ensemble(pts, now, log):
    """(run, members array [M, S, P], step hours, source) for the newest complete run."""
    for run in candidate_runs(now):
        data, cache, src = {}, {}, None
        try:
            for i in range(0, len(ENS_STEPS), CHUNK):
                steps = ENS_STEPS[i:i + CHUNK]
                with tempfile.TemporaryDirectory() as td:
                    target = os.path.join(td, "ens.grib2")
                    src, typ = download(run, steps, target, log)
                    data.update(read_points(target, pts, cache))
        except Exception as e:  # noqa
            lc.note(log, f"ENS-WAM {run:%Y-%m-%d %H}z not complete: {str(e)[:120]}")
            continue
        members = sorted({m for m, _ in data})
        steps = sorted({s for _, s in data})
        arr = np.full((len(members), len(steps), len(pts)), np.nan)
        for (m, s), v in data.items():
            arr[members.index(m), steps.index(s), :] = v
        lc.note(log, f"ENS-WAM {run:%Y-%m-%d %H}z from {src}: {len(members)} members x {len(steps)} steps; "
                     f"grid cells {[None if c is None else [round(float(cache['grid'][0][c[0]]), 2), round(float(cache['grid'][1][c[1]]), 2)] for c in cache.get('idx', [])][:3]}...")
        return run, arr, steps, src, cache
    return None


# ---------- probabilities ----------
def location_probs(loc, run, arr_p, steps, now_ts):
    """arr_p: [M, S] ensemble Hs at this location."""
    t_ens = np.array([run.timestamp() + s * 3600 for s in steps])
    ok_m = np.isfinite(arr_p).all(axis=1)
    if ok_m.sum() < 10:
        return None
    ens = arr_p[ok_m]
    mean = ens.mean(axis=0)
    ct = np.array([s[0] for s in loc["steps"]])
    ch = np.array([s[1] for s in loc["steps"]])
    w0 = (t_ens >= max(now_ts - 6 * 3600, ct.min())) & (t_ens <= now_ts + 24 * 3600) & (t_ens <= ct.max())
    if w0.sum() < 2:
        w0 = (t_ens >= ct.min()) & (t_ens <= ct.min() + 24 * 3600)
    cop = np.interp(t_ens[w0], ct, ch)
    k = float(np.clip(cop.mean() / max(1e-6, mean[w0].mean()), *SCALE_LIMITS)) if w0.any() else 1.0
    a = ens * k
    x = loc["x_m"]
    keep = t_ens >= now_ts - 6 * 3600
    slots = [{"t": _iso(t), "p": round(float((a[:, j] >= x).mean()), 3),
              "hs_p10": round(float(np.percentile(a[:, j], 10)), 2), "hs_p50": round(float(np.median(a[:, j])), 2),
              "hs_p90": round(float(np.percentile(a[:, j], 90)), 2)}
             for j, t in enumerate(t_ens) if keep[j]]
    issue_day = day_of(now_ts, loc["tz"])
    days = {}
    for j, t in enumerate(t_ens):
        if not keep[j]:
            continue
        days.setdefault(day_of(t, loc["tz"]), []).append(j)
    cop_day = {}
    for t, h in zip(ct, ch):
        d = day_of(t, loc["tz"])
        cop_day[d] = max(cop_day.get(d, 0.0), h)
    dlist = []
    for d, js in sorted(days.items()):
        lead = (datetime.fromisoformat(d) - datetime.fromisoformat(issue_day)).days
        mx = a[:, js].max(axis=1)
        dlist.append({"date": d, "lead": lead, "p": round(float((mx >= x).mean()), 3),
                      "hs_max_p50": round(float(np.median(mx)), 2), "hs_max_p90": round(float(np.percentile(mx, 90)), 2),
                      "det": None if d not in cop_day else bool(cop_day[d] >= x),
                      "det_hs_max": None if d not in cop_day else round(float(cop_day[d]), 2),
                      "n_steps": len(js)})
    return {"scale_k": round(k, 3), "members": int(ok_m.sum()), "slots": slots, "days": dlist}


# ---------- verification ----------
def load_archive(out_dir, now):
    recs = []
    cutoff = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    for p in sorted(glob.glob(os.path.join(out_dir, "archive", "*", "*.json.gz"))):
        if os.path.basename(os.path.dirname(p)) < cutoff:
            continue
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                recs.append(json.load(f))
        except Exception:  # noqa
            continue
    return recs


def update_truth(out_dir, recs, locs_meta, now, log):
    """Daily max Hs from the Copernicus analysis for each archived location and finished day."""
    path = os.path.join(out_dir, "truth.json")
    truth = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            truth = json.load(f)
    today = now.strftime("%Y-%m-%d")
    need = {}
    for r in recs:
        for lid, L in r["locations"].items():
            for d in L["days"]:
                if d["date"] < (now - timedelta(days=1)).strftime("%Y-%m-%d") and d["date"] not in truth.get(lid, {}):
                    need.setdefault(lid, set()).add(d["date"])
    if not need:
        return truth
    from chile_backtest import DS_NRT, fetch_ids
    say = lambda m: lc.note(log, m)        # noqa: E731
    for lid, dates in need.items():
        meta = locs_meta.get(lid)
        if not meta:
            continue
        d0, d1 = min(dates), max(dates)
        a = datetime.fromisoformat(d0).replace(tzinfo=timezone.utc).timestamp() - 14 * 3600
        b = datetime.fromisoformat(d1).replace(tzinfo=timezone.utc).timestamp() + 38 * 3600
        got = fetch_ids(tuple(meta["point"]), a, b, DS_NRT, say)
        if not got:
            continue
        mx = {}
        for t, h in zip(got["t"], got["VHM0"]):
            if np.isfinite(h):
                d = day_of(float(t), meta["tz"])
                mx[d] = max(mx.get(d, 0.0), float(h))
        for d in dates:
            if d in mx and d < today:
                truth.setdefault(lid, {})[d] = round(mx[d], 2)
    lc.write_json(path, truth)
    return truth


def rev(acts, events, alpha):
    acts, events = np.asarray(acts, bool), np.asarray(events, bool)
    n = len(acts)
    if n == 0:
        return None
    s = events.mean()
    a = (acts & events).sum() / n
    b = (acts & ~events).sum() / n
    c = (~acts & events).sum() / n
    e_f = (a + b) * alpha + c
    e_clim = min(alpha, s)
    e_perf = s * alpha
    if e_clim - e_perf <= 1e-12:
        return None
    return round(float((e_clim - e_f) / (e_clim - e_perf)), 3)


def verify(recs, truth):
    rows = []
    for r in recs:
        for lid, L in r["locations"].items():
            for d in L["days"]:
                o = truth.get(lid, {}).get(d["date"])
                if o is None or d.get("det") is None or d["lead"] < 1:
                    continue
                rows.append((d["lead"], d["p"], d["det"], o >= L["x_m"]))
    out = {"cases": len(rows), "events": int(sum(1 for r in rows if r[3])), "groups": {},
           "truth": "Copernicus analysis daily maximum Hs >= the location's threshold X"}
    groups = dict(LEAD_GROUPS, **{"all": (1, 99)})
    for g, (lo, hi) in groups.items():
        sel = [r for r in rows if lo <= r[0] <= hi]
        if not sel:
            continue
        p = np.array([r[1] for r in sel])
        det = np.array([r[2] for r in sel])
        ev = np.array([r[3] for r in sel])
        rel = []
        for lo_b in np.arange(0, 1.0, 0.2):
            m = (p >= lo_b) & (p < lo_b + 0.2 + (1e-9 if lo_b >= 0.8 else 0))
            if m.any():
                rel.append({"bin": [round(lo_b, 1), round(lo_b + 0.2, 1)], "n": int(m.sum()),
                            "forecast": round(float(p[m].mean()), 3), "observed": round(float(ev[m].mean()), 3)})
        out["groups"][g] = {
            "n": len(sel), "events": int(ev.sum()), "base_rate": round(float(ev.mean()), 3),
            "brier": round(float(np.mean((p - ev) ** 2)), 4),
            "brier_single": round(float(np.mean((det.astype(float) - ev) ** 2)), 4),
            "rev_ensemble": [rev(p >= cl, ev, cl) for cl in CL_GRID],
            "rev_single": [rev(det, ev, cl) for cl in CL_GRID],
            "reliability": rel}
    out["cl_grid"] = CL_GRID
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    log = []
    os.makedirs(a.out, exist_ok=True)
    locs = locations(log)
    if not locs:
        raise SystemExit("no locations")
    pts = [tuple(l["point"]) for l in locs]
    got = fetch_ensemble(pts, now, log)
    if not got:
        raise SystemExit("no complete ENS-WAM run")
    run, arr, steps, src, cache = got
    rep = {"issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ens_run": run.strftime("%Y-%m-%dT%H:%MZ"),
           "ens_source": src, "members_max": int(arr.shape[0]), "steps_h": steps, "attribution": ATTR,
           "method": {"probability": "share of the 50 scaled ENS-WAM members reaching X",
                      "scale": "each location's members x k, k = Copernicus / ensemble-mean Hs over the first 24 h "
                               f"(limited to {SCALE_LIMITS[0]}-{SCALE_LIMITS[1]})",
                      "decision": "act when the probability is at least your cost/loss ratio C/L",
                      "day": "UTC dates for Chile, New Zealand dates for Cook Strait"},
           "locations": {}}
    for j, loc in enumerate(locs):
        pr = location_probs(loc, run, arr[:, :, j], steps, now.timestamp())
        if not pr:
            lc.note(log, f"{loc['name']}: too few members at its grid cell")
            continue
        cell = cache.get("idx", [None] * len(locs))[j]
        rep["locations"][loc["id"]] = {k: loc[k] for k in ("name", "region", "kind", "event", "point", "x_m", "tz",
                                                          "sheltered")} | pr | {
            "copernicus_issued": loc["issued"],
            "ens_cell": None if cell is None else [round(float(cache["grid"][0][cell[0]]), 2),
                                                   round(float(cache["grid"][1][cell[1]]), 2)]}
    # archive (point in time)
    arch = {"issued_utc": rep["issued_utc"], "ens_run": rep["ens_run"],
            "locations": {lid: {"x_m": L["x_m"], "tz": L["tz"],
                                "days": [{k: d[k] for k in ("date", "lead", "p", "det")} for d in L["days"]]}
                          for lid, L in rep["locations"].items()}}
    adir = os.path.join(a.out, "archive", now.strftime("%Y-%m-%d"))
    os.makedirs(adir, exist_ok=True)
    with gzip.open(os.path.join(adir, now.strftime("%H%M") + ".json.gz"), "wt", encoding="utf-8") as f:
        json.dump(arch, f)
    # verification
    recs = load_archive(a.out, now)
    meta = {l["id"]: l for l in locs}
    try:
        truth = update_truth(a.out, recs, meta, now, log)
    except Exception as e:  # noqa
        lc.note(log, f"truth update failed: {type(e).__name__}: {str(e)[:120]}")
        truth = {}
    ver = verify(recs, truth)
    ver["issued_utc"] = rep["issued_utc"]
    ver["archive_runs"] = len(recs)
    lc.write_json(os.path.join(a.out, "verification.json"), ver)
    rep["verification"] = {k: ver[k] for k in ("cases", "events", "archive_runs")}
    rep["log"] = log
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    print(f"ENS-WAM {rep['ens_run']} ({src}): {len(rep['locations'])} locations")
    for lid, L in rep["locations"].items():
        nxt = [f"{d['date'][5:]} {d['p']:.0%}{'*' if d['det'] else ''}" for d in L["days"][:10]]
        print(f"  {L['name'][:16]:16s} X={L['x_m']:.2f} k={L['scale_k']:.2f}  " + "  ".join(nxt))
    print("  (* = the single Copernicus forecast reaches X that day)")
    print(f"verification: {ver['cases']} cases, {ver['events']} events, {len(recs)} archived runs")
    for g, v in ver["groups"].items():
        i = CL_GRID.index(0.3)
        print(f"  lead {g}: n={v['n']} events={v['events']} Brier {v['brier']} vs single {v['brier_single']}; "
              f"REV at C/L 0.3: ensemble {v['rev_ensemble'][i]} vs single {v['rev_single'][i]}")


if __name__ == "__main__":
    main()
