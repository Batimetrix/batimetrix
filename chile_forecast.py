"""
Batimetrix - Chile: port-closure risk for the next 10 days, from the Copernicus Marine
global wave forecast (MFWAM, 3-hourly).

Each port has an offshore wave-height threshold X calibrated against its published yearly
closure days (chile_backtest.py, 2016-2021: one threshold of about 2.3 m reproduced the
ranking of 10 exposed ports with a rank correlation of 0.93; Valparaiso, behind its
breakwater, needs its own 4.05 m). The calibration used the 0.2-degree reanalysis; the
forecast product is 1/12 degree, so X is first carried over by matching the number of days
above it in both products over 2023-2025 (quantile mapping, cached in thresholds.json).

Per port and 3-hour step: "likely closed" when the significant wave height off the port is at
or above X, "watch" within WATCH_M below it. Also the closure windows, the expected reopening
time of a port that is likely closed now, and a daily summary.

Every run is kept unchanged (forecasts/<day>/<HHMM>.json.gz) next to latest.json, so each
forecast can later be scored against the real port status (day-by-day validation).

Ports that publish their closure hours every year (San Antonio) get a threshold refitted on
the latest years (chile_yearly.py, yearly/latest.json), since their operating rules changed
after 2021; the fixed threshold stays for the others.

EXPERIMENTAL: calibrated on yearly counts only; not yet checked day by day. Wave direction,
period and wind are not used yet.

Usage (Copernicus login needed):
    python chile_forecast.py --out chilebranch
Data: E.U. Copernicus Marine Service Information (GLOBAL_ANALYSISFORECAST_WAV_001_027,
GLOBAL_MULTIYEAR_WAV_001_032).
"""
import argparse
import gzip
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from chile_backtest import DS_MY, DS_NRT, PORTS, VARS, X_GRID, daily, fetch_forecast, fetch_ids

# Offshore thresholds in the reanalysis (chile_backtest run 50533816770, years 2016-2021).
X_MY = {"Arica": 2.3, "Iquique": 2.25, "Mejillones": 2.4, "Puerto Angamos": 2.5, "Antofagasta": 2.4,
        "Quintero": 2.1, "Ventanas": 2.15, "Valparaiso": 4.05, "San Antonio": 2.45, "Lirquen": 2.3,
        "Penco": 2.3, "Coronel": 2.15}
MAP_YEARS = (2023, 2025)       # overlap of the reanalysis (interim) and the forecast product
MAP_MAX_AGE_D = 90
WATCH_M = 0.3
REOPEN_H = 6                   # a port counts as reopened after this many hours below X
FORECAST_DAYS = 10
DS_MYINT = [d for d in DS_MY if "myint" in d] + [d for d in DS_MY if "myint" not in d]
ATTRIBUTION = "E.U. Copernicus Marine Service Information"


def _iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _fetch(pt, t0, t1, ids, log):
    return fetch_ids(pt, t0, t1, ids, log)


def count_days(days, x):
    return sum(1 for v in days.values() if v[0] >= x)


def map_thresholds(path, log):
    """X in the forecast product with the same number of days above it as X_MY in the reanalysis."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        age = (time.time() - datetime.fromisoformat(old["made_utc"].replace("Z", "+00:00")).timestamp()) / 86400
        if age < MAP_MAX_AGE_D and set(old.get("ports", {})) >= set(X_MY):
            log(f"Thresholds from {path} ({age:.0f} days old)")
            return old
    t0 = datetime(MAP_YEARS[0], 1, 1, tzinfo=timezone.utc).timestamp()
    t1 = datetime(MAP_YEARS[1], 12, 31, 21, tzinfo=timezone.utc).timestamp()
    out = {"made_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "years": list(MAP_YEARS),
           "method": "days with daily max Hs >= X matched between the reanalysis and the forecast product",
           "ports": {}}
    cache = {}
    for name, x_my in X_MY.items():
        pt = PORTS[name]["pt"]
        if pt not in cache:
            log(f"Mapping {name}:")
            ra = _fetch(pt, t0, t1, DS_MYINT, log)
            fc = _fetch(pt, t0, t1, DS_NRT, log)
            cache[pt] = (daily(ra) if ra else None, daily(fc) if fc else None,
                         (ra or {}).get("datasets"), (fc or {}).get("datasets"))
        d_ra, d_fc, ds_ra, ds_fc = cache[pt]
        if not d_ra or not d_fc:
            out["ports"][name] = {"x_m": x_my, "x_my_m": x_my, "mapped": False}
            continue
        common = sorted(set(d_ra) & set(d_fc))
        d_ra = {k: d_ra[k] for k in common}
        d_fc = {k: d_fc[k] for k in common}
        n = count_days(d_ra, x_my)
        diffs = [abs(count_days(d_fc, x) - n) for x in X_GRID]
        x_fc = float(X_GRID[int(np.argmin(diffs))])
        out["ports"][name] = {"x_m": x_fc, "x_my_m": x_my, "mapped": True, "days_compared": len(common),
                              "days_above_reanalysis": n, "days_above_forecast": count_days(d_fc, x_fc),
                              "datasets": [ds_ra, ds_fc]}
        log(f"    {name}: X {x_my} m (reanalysis) -> {x_fc} m (forecast product), {n} days above in {len(common)}")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    return out


def yearly_overrides(out_dir, log):
    """Thresholds refitted on the latest published yearly closure hours (chile_yearly.py):
    ({port: row}, summary for the page) or ({}, None)."""
    path = os.path.join(out_dir, "yearly", "latest.json")
    if not os.path.exists(path):
        return {}, None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:  # noqa
        log(f"yearly/latest.json unreadable: {e}")
        return {}, None
    ov, summary = {}, {"made_utc": d.get("made_utc"), "ports": []}
    for name, r in d.get("ports", {}).items():
        if r.get("use_in_forecast") and r.get("x_forecast_m"):
            ov[name] = r
        summary["ports"].append({
            "port": name, "used": bool(r.get("use_in_forecast")), "why_not": r.get("why_not"),
            "x_base_m": r.get("x_base_m"), "x_recent_m": r.get("x_recent_m"), "dx_m": r.get("dx_m"),
            "x_forecast_m": r.get("x_forecast_m"), "x_previous_forecast_m": r.get("x_previous_forecast_m"),
            "base_years": r.get("base_years"), "recent_years": r.get("recent_years"),
            "decomposition": r.get("decomposition_days_per_year"), "events": r.get("events", []),
            "years": [{k: y.get(k) for k in ("year", "reported_hours", "reported_hours_range", "reported_days",
                                              "x_day_m", "days_at_base_x", "ops_effect_days", "source_url", "error")}
                      for y in r.get("years", [])]})
    return ov, summary


def windows(times, hs, x):
    """[(start, end)] of consecutive steps with hs >= x (end = last such step + 3 h)."""
    out, cur = [], None
    for t, h in zip(times, hs):
        if np.isfinite(h) and h >= x:
            cur = [t, t + 3 * 3600] if cur is None else [cur[0], t + 3 * 3600]
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return out


def _fin(v, nd):
    """A rounded number, or None where the model has no value (NaN)."""
    v = float(v)
    return round(v, nd) if np.isfinite(v) else None


def port_outlook(name, ser, x, now_ts):
    t, hs, tp, dr = ser["t"], ser["VHM0"], ser["VTPK"], ser["VMDR"]
    keep = t >= now_ts - 6 * 3600
    t, hs, tp, dr = t[keep], hs[keep], tp[keep], dr[keep]
    if t.size == 0:
        return None
    i_now = int(np.argmin(np.abs(t - now_ts)))
    closed_now = bool(np.isfinite(hs[i_now]) and hs[i_now] >= x)
    nxt = None
    if closed_now:
        run = 0
        for k in range(i_now, len(t)):
            run = run + 1 if (np.isfinite(hs[k]) and hs[k] < x) else 0
            if run * 3 >= REOPEN_H:
                nxt = {"kind": "reopen", "t": _iso(t[k - run + 1])}
                break
    else:
        for k in range(i_now, len(t)):
            if np.isfinite(hs[k]) and hs[k] >= x:
                nxt = {"kind": "close", "t": _iso(t[k])}
                break
    days = {}
    for tt, h in zip(t, hs):
        if not np.isfinite(h):
            continue
        k = datetime.fromtimestamp(tt, tz=timezone.utc).strftime("%Y-%m-%d")
        d = days.setdefault(k, {"date": k, "max_hs": 0.0, "hours_above": 0})
        d["max_hs"] = max(d["max_hs"], float(h))
        d["hours_above"] += 3 if h >= x else 0
    for d in days.values():
        d["max_hs"] = round(d["max_hs"], 2)
        d["status"] = "closed" if d["hours_above"] else ("watch" if d["max_hs"] >= x - WATCH_M else "open")
    return {
        "status_now": "closed" if closed_now else ("watch" if hs[i_now] >= x - WATCH_M else "open"),
        "hs_now": _fin(hs[i_now], 2), "next_change": nxt,
        "windows": [[_iso(a), _iso(b)] for a, b in windows(t, hs, x)],
        "days": sorted(days.values(), key=lambda d: d["date"]),
        # period and direction can be missing at the far end of a run (NaN): written as null, since
        # JSON has no NaN and only the wave height (s[1]) is read downstream (ensemble_decisions.py)
        "steps": [[_iso(a), round(float(b), 2), _fin(c, 1), _fin(d, 0)]
                  for a, b, c, d in zip(t, hs, tp, dr) if np.isfinite(b)],
    }


def approved_raises(path, log):
    """{port: rule} for the chile_threshold rules in rules.json that carry their approval."""
    try:
        with open(path, encoding="utf-8") as f:
            rules = json.load(f).get("rules") or []
    except (OSError, ValueError):
        return {}
    out = {}
    for r in rules:
        if (r.get("rule") == "chile_threshold" and r.get("port") in X_MY and r.get("issue") and r.get("approved_by")
                and r.get("approved_utc") and isinstance(r.get("dx_m"), (int, float)) and 0.1 <= r["dx_m"] <= 0.5):
            out[r["port"]] = r
            log(f"Rule {r['id']}: X +{r['dx_m']:.2f} m (issue #{r['issue']}, approved by {r['approved_by']})")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="chilebranch")
    ap.add_argument("--now", help="ISO time to run as (tests)")
    ap.add_argument("--rules", default="rules.json", help="approved rule changes (chile_rules.py)")
    a = ap.parse_args()
    now = datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now else datetime.now(timezone.utc)
    os.makedirs(a.out, exist_ok=True)
    log = lambda s: print(s, flush=True)
    th = map_thresholds(os.path.join(a.out, "thresholds.json"), log)
    ov, yearly = yearly_overrides(a.out, log)
    raises = approved_raises(a.rules, log)
    t0 = (now - timedelta(hours=6)).timestamp()
    t1 = (now + timedelta(days=FORECAST_DAYS)).timestamp()
    ports, cache, used, why = [], {}, set(), {}
    for name in X_MY:
        p = PORTS[name]
        if p["pt"] not in cache:
            log(f"Forecast {name}:")
            cache[p["pt"]], why[p["pt"]] = fetch_forecast(p["pt"], t0, t1, DS_NRT, log)
        ser = cache[p["pt"]]
        x = th["ports"].get(name, {}).get("x_m", X_MY[name])
        row = {"port": name, "point": p["pt"], "x_m": x, "x_reanalysis_m": X_MY[name],
               "camport_days_per_year": p["camport_days"], "sheltered": bool(p.get("sheltered"))}
        if name in ov:
            r = ov[name]
            row.update({"x_previous_m": x, "x_m": r["x_forecast_m"], "x_reanalysis_m": r["x_recent_m"],
                        "x_basis": f"refitted on reported closure hours {r['recent_years'][0]}-{r['recent_years'][1]}"})
            x = r["x_forecast_m"]
        if name in raises:                     # a raise a person approved on a Tirion proposal (chile_rules.py)
            ru = raises[name]
            row.update({"x_before_rule_m": x, "x_m": round(x + ru["dx_m"], 2),
                        "x_rule": {"id": ru["id"], "issue": ru["issue"], "dx_m": ru["dx_m"],
                                   "approved_utc": ru["approved_utc"]}})
            x = row["x_m"]
        if ser is None:
            row["error"] = "no forecast data"
            row["error_detail"] = " | ".join(why.get(p["pt"]) or [])[:300]
        else:
            used.update(ser["datasets"])
            row["cell"] = ser["cells"][0]
            row.update(port_outlook(name, ser, x, now.timestamp()) or {"error": "no steps"})
        ports.append(row)
        if "status_now" in row:
            nc = row["next_change"]
            log(f"    {name}: {row['status_now']} (Hs {row['hs_now']} m, X {x} m)"
                + (f", {nc['kind']} {nc['t']}" if nc else ""))
    import chile_backtest as _cb
    rep = {"issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "model": sorted(used), "forecast_days": FORECAST_DAYS,
           "producer_notices": list(_cb.NOTICES)[:3],
           "watch_m": WATCH_M, "reopen_h": REOPEN_H, "experimental": True,
           "method": "Closure likely when the significant wave height off the port reaches the port's threshold X, "
                     "calibrated on published yearly closure days (Camport 2021) with the 2016-2021 reanalysis "
                     "and carried over to the forecast product. Checked day by day against the Camport port reports since "
                     "30 December 2026 (chile_events.py).",
           "attribution": ATTRIBUTION, "ports": ports}
    if yearly:
        rep["yearly"] = yearly
    if ov:
        rep["method"] += (" " + ", ".join(sorted(ov)) + ": threshold refitted on the latest published yearly "
                          "closure hours (operating rules changed after 2021).")
    if raises:
        rep["method"] += (" " + ", ".join(sorted(raises)) + ": threshold raised by an approved rule, proposed by "
                          "Tirion from the Camport reports (chile_rules.py).")
    day_dir = os.path.join(a.out, "forecasts", now.strftime("%Y-%m-%d"))
    os.makedirs(day_dir, exist_ok=True)
    with gzip.open(os.path.join(day_dir, now.strftime("%H%M") + ".json.gz"), "wt", encoding="utf-8") as f:
        json.dump(rep, f, separators=(",", ":"))
    slim = dict(rep, ports=[{k: v for k, v in r.items()} for r in ports])
    with open(os.path.join(a.out, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(slim, f, separators=(",", ":"))
    readme = os.path.join(a.out, "README.md")
    if not os.path.exists(readme):
        with open(readme, "w", encoding="utf-8") as f:
            f.write("# Batimetrix - Chile port-closure risk (data branch)\n\n"
                    "- `latest.json`: newest 10-day outlook per port (read by the site's /chile page)\n"
                    "- `forecasts/<day>/<HHMM>.json.gz`: every outlook as issued, never changed (for scoring)\n"
                    "- `thresholds.json`: offshore wave-height thresholds per port\n"
                    "- `yearly/`: thresholds refitted on published yearly closure hours (San Antonio)\n\n"
                    "Experimental: thresholds calibrated on yearly closure counts; checked day by day against the Camport "
                    "port reports since 30 December 2026 (events/).\n\n"
                    f"{ATTRIBUTION}\n")
    log(f"Outlook -> {a.out}/latest.json ({len(ports)} ports)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
