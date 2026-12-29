"""New Zealand, Cook Strait: 10-day risk of ferry cancellations from the swell forecast.

Interislander and Bluebridge ferries between Wellington and Picton carry passengers, trucks
and rail wagons; when southerly swell builds in the strait, sailings are cancelled and
inter-island freight waits. Method (as for the Chile ports): the significant wave height in
the Copernicus Marine global wave model at the strait, against a threshold calibrated on
days with reported weather cancellations.

Calibration is presence-only: there is no public log of every cancelled sailing, only news
reports of the larger events (listed in EVENTS with their sources). The threshold X is set so
that 80 % of the reported cancellation days reach it (daily maximum, New Zealand date); we
report how many of the reported days each left-out threshold catches (leave-one-out) and how
many days a year reach X (some of those are unreported cancellations, some false alarms).
Non-weather cancellations (for example a broken ramp in January 2026) are not events.

Data: E.U. Copernicus Marine Service Information, cmems_mod_glo_wav_anfc_0.083deg_PT3H-i
(analysis since June 2022 and the 10-day forecast). Needs COPERNICUSMARINE_SERVICE_USERNAME
and COPERNICUSMARINE_SERVICE_PASSWORD (GitHub secrets, as for Chile).

Usage: python cook_strait.py --out oceaniabranch/cook
"""
import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone

import numpy as np

import latam_common as lc
from chile_backtest import DS_NRT, fetch_forecast, fetch_ids
from chile_forecast import port_outlook

POINT = (-41.42, 174.55)       # southern Cook Strait, on the ferry route's exposed leg
CAL_FROM, CAL_TO = "2024-12-15", "2026-07-01"
CAL_SHARE = 0.8
CACHE_DAYS = 30
EVENTS = [
    ("2025-01-04", "https://www.rnz.co.nz/news/national/538147/interislander-and-bluebridge-cancel-cook-strait-ferry-crossings"),
    ("2025-01-05", "https://www.rnz.co.nz/news/top/538221/cook-strait-ferry-passengers-face-more-disruption-as-stormy-weather-continues"),
    ("2025-01-06", "https://www.rnz.co.nz/news/top/538221/cook-strait-ferry-passengers-face-more-disruption-as-stormy-weather-continues"),
    ("2025-03-12", "https://www.rnz.co.nz/news/national/544585/cook-strait-ferry-sailings-cancelled-due-to-large-swells"),
    ("2025-06-07", "https://www.rnz.co.nz/news/national/563305/cook-strait-cancelled-as-six-metre-swells-forecast"),
    ("2025-08-10", "https://www.rnz.co.nz/news/national/569535/strong-winds-force-cook-strait-ferry-cancellations"),
    ("2025-08-19", "https://www.rnz.co.nz/news/national/570372/cook-strait-ferry-sailings-cancelled-road-snowfall-warnings-as-winter-weather-plays-havoc"),
    ("2025-08-20", "https://www.rnz.co.nz/news/national/570504/bluebridge-cancels-two-sailings-due-to-conditions-in-cook-strait"),
    ("2026-03-02", "https://www.rnz.co.nz/news/national/588358/strong-winds-disrupt-cook-strait-passenger-services"),
    ("2026-06-09", "https://info.oceania.kln.com/customer-advisory/nz-cook-strait-ferry-cancellation-weather-advisory-june-8-10-2026"),
]


def nz_offset_h(dt):
    """New Zealand civil time offset (daylight saving roughly late September to early April)."""
    return 13 if dt.month >= 10 or dt.month <= 3 else 12


def _ts(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


def daily_max_nz(t, hs):
    out = {}
    for tt, h in zip(t, hs):
        if not np.isfinite(h):
            continue
        u = datetime.fromtimestamp(tt, tz=timezone.utc)
        d = (u + timedelta(hours=nz_offset_h(u))).strftime("%Y-%m-%d")
        out[d] = max(out.get(d, 0.0), float(h))
    return out


def calibrate(dmax, log):
    ev = [(d, dmax.get(d)) for d, _ in EVENTS]
    vals = [v for _, v in ev if v is not None]
    if len(vals) < 5:
        raise SystemExit(f"only {len(vals)} event days covered by the wave data")
    x = float(np.quantile(vals, 1 - CAL_SHARE))
    loo = []
    for i, (d, v) in enumerate(ev):
        if v is None:
            continue
        others = [w for j, (_, w) in enumerate(ev) if j != i and w is not None]
        xi = float(np.quantile(others, 1 - CAL_SHARE))
        loo.append({"date": d, "max_hs_m": round(v, 2), "x_without_it_m": round(xi, 2), "caught": bool(v >= xi)})
    days = [d for d in dmax if CAL_FROM <= d < CAL_TO]
    years = max(1e-9, len(days) / 365.25)
    flagged = sum(1 for d in days if dmax[d] >= x)
    allv = np.array([dmax[d] for d in days])
    lc.note(log, f"events {len(vals)}, X = {x:.2f} m, LOO caught {sum(r['caught'] for r in loo)}/{len(loo)}, "
                 f"{flagged / years:.1f} flagged days a year")
    return {"x_m": round(x, 2), "share": CAL_SHARE, "events": [
        {"date": d, "max_hs_m": None if v is None else round(v, 2), "source": s} for (d, v), (_, s) in zip(ev, EVENTS)],
        "leave_one_out": loo, "loo_caught": sum(r["caught"] for r in loo), "loo_n": len(loo),
        "flagged_days_per_year": round(flagged / years, 1),
        "median_day_hs_m": round(float(np.median(allv)), 2),
        "event_median_hs_m": round(float(np.median(vals)), 2),
        "period": [CAL_FROM, CAL_TO], "computed_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    log = []
    say = lambda m: lc.note(log, m)       # noqa: E731
    cal_path = os.path.join(a.out, "calibration.json")
    cal = None
    if os.path.exists(cal_path):
        with open(cal_path, encoding="utf-8") as f:
            cal = json.load(f)
        age = (time.time() - _ts(cal["computed_utc"][:19])) / 86400
        if age > CACHE_DAYS or len(cal.get("events", [])) != len(EVENTS):
            cal = None
    if cal is None:
        say("calibrating on the Copernicus analysis")
        got = fetch_ids(POINT, _ts(CAL_FROM), _ts(CAL_TO), DS_NRT, say)
        if not got:
            raise SystemExit("no wave data for calibration")
        cal = calibrate(daily_max_nz(got["t"], got["VHM0"]), log)
        cal["cell"] = got["cells"][0]
        lc.write_json(cal_path, cal)
    now = time.time()
    fc, why = fetch_forecast(POINT, now - 12 * 3600, now + 10.5 * 86400, DS_NRT, say)
    if not fc:
        raise SystemExit("no forecast: " + " | ".join(why)[:300])
    o = port_outlook("Cook Strait", fc, cal["x_m"], now)
    # steps (3-hourly wave heights) stay: ensemble_decisions.py scales the ECMWF ensemble to them
    # days in New Zealand dates for the page
    nzdays = {}
    for tt, h in zip(fc["t"], fc["VHM0"]):
        if tt < now - 6 * 3600 or not np.isfinite(h):
            continue
        u = datetime.fromtimestamp(tt, tz=timezone.utc)
        d = (u + timedelta(hours=nz_offset_h(u))).strftime("%Y-%m-%d")
        r = nzdays.setdefault(d, {"date": d, "max_hs": 0.0, "hours_above": 0})
        r["max_hs"] = round(max(r["max_hs"], float(h)), 2)
        r["hours_above"] += 3 if h >= cal["x_m"] else 0
    for r in nzdays.values():
        r["status"] = "closed" if r["hours_above"] else ("watch" if r["max_hs"] >= cal["x_m"] - 0.3 else "open")
    o["days"] = sorted(nzdays.values(), key=lambda r: r["date"])
    import chile_backtest as _cb
    rep = {"issued_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "producer_notices": list(_cb.NOTICES)[:3],
           "point": POINT, "cell": fc["cells"][0], "model": fc["datasets"], "calibration": cal, "outlook": o,
           "attribution": "E.U. Copernicus Marine Service Information", "log": log}
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    print(f"Cook Strait: X = {cal['x_m']} m (leave-one-out caught {cal['loo_caught']}/{cal['loo_n']}, "
          f"{cal['flagged_days_per_year']} flagged days a year); now {o['status_now']} at {o['hs_now']} m")
    for d in o["days"]:
        print(f"  {d['date']}: max {d['max_hs']} m, {d['hours_above']} h >= X, {d['status']}")


if __name__ == "__main__":
    main()
