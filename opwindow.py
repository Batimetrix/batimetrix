"""
Tirion - operation window: when can an operation at sea start, given its weather limits; how long
does the window stay open; and what does waiting for it cost?

A pilot transfer by launch, a ship-to-ship (STS) mooring alongside, a cargo or bunker transfer: each
can go ahead only while the sea state and the wind stay under its limits, for the whole time the
operation takes, and some only in daylight. That is one question with the limits as parameters, so it
is one object here. The operator's own limits come first; the presets are published limits, with
their source:

  pilot         pilot transfer by launch: Hs <= 1.5 m and sustained wind <= 33 kn (the Hong Kong pilots'
                criteria for suspending pilotage, Marine Department Port of Hong Kong guide, chapter 9;
                Canada's Pacific Pilotage Authority set 1.6 m for LNG carriers off Triple Island in 2025)
  sts_moor      a tanker mooring alongside another: below 3 m and below 30 kn (US 33 CFR 156.320(a), a legal
                ceiling for lightering; STS service providers set stricter limits in the Joint Plan of Operations)
  sts_transfer  a transfer continuing alongside: up to 5 m and 44 kn (33 CFR 156.320(b), when hoses must be drained)
  custom        the operator's own limits

Data: the Black Sea forecast Tirion already reads (waves_blacksea.json: Copernicus Marine Black Sea waves,
3-hourly, 5 days; ECMWF IFS 10 m wind), at forecast points near four port approaches; daylight from the
NOAA sunrise equation (bosphorus.sun_times). A step's values hold until the next step. A value that is
missing never counts as within a limit. The 10 m model wind at a 3-hour step stands for the sustained wind.

The window search:
  ok steps      every limit holds (Hs, wind; "strict" limits must be below the value, others at or below)
  windows       runs of ok steps, cut to daylight if asked; a window that reaches the forecast's end is open-ended
  REQ start     the earliest time at or after the ETA when a window holds the whole operation inside the forecast
  wait, cost    REQ start minus ETA, at the operator's day rate
Monotone by construction: a stricter limit or a longer operation never gives an earlier start (T10 checks it).

Decision support only: the pilot station, the master and the STS superintendent decide.
"""
import math
from datetime import datetime, timedelta, timezone

MS_TO_KN = 1.943844
WIND_MATCH_S = 90 * 60          # a wind step is used for a wave step at most 1.5 h away

PRESETS = {
    "pilot": {"hs_m": 1.5, "wind_kn": 33.0, "strict": False, "duration_h": 1.0, "daylight": False,
              "source": "Marine Department, Port of Hong Kong guide, ch. 9: pilotage suspended above sustained wind "
                        "33 kn and/or wave height 1.5 m",
              "source_url": "https://www.mardep.gov.hk/filemanager/en/share/pub-services/pdf/berthguide_c9.pdf"},
    "sts_moor": {"hs_m": 3.0, "wind_kn": 30.0, "strict": True, "duration_h": 3.0, "daylight": False,
                 "source": "US 33 CFR 156.320(a): no mooring alongside at wind 30 kn or more or waves 3 m or more "
                           "(a legal ceiling; STS providers set stricter limits)",
                 "source_url": "https://www.law.cornell.edu/cfr/text/33/156.320"},
    "sts_transfer": {"hs_m": 5.0, "wind_kn": 44.0, "strict": False, "duration_h": 24.0, "daylight": False,
                     "source": "US 33 CFR 156.320(b): transfer stops and hoses are drained above 44 kn or 5 m",
                     "source_url": "https://www.law.cornell.edu/cfr/text/33/156.320"},
    "custom": {"hs_m": None, "wind_kn": None, "strict": False, "duration_h": 2.0, "daylight": False,
               "source": "your own limits", "source_url": None},
}

# Forecast points near port approaches in the Black Sea forecast (route, index of the point).
LOCATIONS = {
    "bs_istanbul": {"name": "Istanbul, Bosphorus north approach", "name_tr": "İstanbul, Boğaz kuzey girişi",
                    "route": "istanbul_trabzon", "i": 0},
    "bs_trabzon": {"name": "Trabzon approach", "name_tr": "Trabzon yaklaşması", "route": "istanbul_trabzon", "i": -1},
    "bs_batumi": {"name": "Batumi approach", "name_tr": "Batum yaklaşması", "route": "batumi_constanta", "i": 0},
    "bs_constanta": {"name": "Constanța approach", "name_tr": "Köstence yaklaşması", "route": "batumi_constanta", "i": -1},
}


def _t(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def location(waves, loc_id):
    """{id, name, name_tr, lat, lon} or None."""
    L = LOCATIONS.get(loc_id)
    r = (waves or {}).get("routes", {}).get(L["route"]) if L else None
    if not r or not r.get("pts"):
        return None
    j = L["i"] if L["i"] >= 0 else len(r["pts"]) + L["i"]
    return {"id": loc_id, "name": L["name"], "name_tr": L["name_tr"], "region": "Black Sea",
            "lat": r["pts"][j][0], "lon": r["pts"][j][1], "_route": L["route"], "_j": j}


def series(waves, loc_id):
    """[(time, Hs m or None, wind kn or None)] at the wave steps of one location."""
    loc = location(waves, loc_id)
    if not loc:
        return [], None
    r, j = waves["routes"][loc["_route"]], loc["_j"]
    wt = [_t(x) for x in r.get("wind_times") or []]
    out = []
    for k, ts in enumerate(r.get("times") or []):
        t = _t(ts)
        row = r["hs"][k] if k < len(r.get("hs") or []) else None
        hs_dm = row[j] if row and j < len(row) else None
        hs = None if hs_dm is None else hs_dm / 10.0
        wind = None
        if wt:
            kw = min(range(len(wt)), key=lambda i: abs((wt[i] - t).total_seconds()))
            if abs((wt[kw] - t).total_seconds()) <= WIND_MATCH_S:
                u, v = r["wu"][kw][j], r["wv"][kw][j]
                if u is not None and v is not None:
                    wind = math.hypot(u / 10.0, v / 10.0) * MS_TO_KN
        out.append((t, hs, None if wind is None else round(wind, 1)))
    return out, loc


def within(value, limit, strict):
    if limit is None:
        return True
    if value is None:
        return False
    return value < limit if strict else value <= limit


def step_ok(hs, wind, limits):
    return within(hs, limits.get("hs_m"), limits.get("strict")) and within(wind, limits.get("wind_kn"), limits.get("strict"))


def _daylight(t0, t1, lat, lon):
    """Daylight intervals between t0 and t1."""
    import bosphorus as bp
    out, d = [], t0.date() - timedelta(days=1)
    while datetime(d.year, d.month, d.day, tzinfo=timezone.utc) <= t1:
        rise, sset = bp.sun_times(d, lat, lon)
        if rise and sset:
            out.append((max(rise, t0), min(sset, t1)))
        d += timedelta(days=1)
    return [(a, b) for a, b in out if b > a]


def windows(steps, limits, step_h, daylight=False, lat=None, lon=None):
    """[(start, end, open_end)]: runs of ok steps (each step holds until the next), cut to daylight if asked."""
    if not steps:
        return []
    horizon = steps[-1][0] + timedelta(hours=step_h)
    runs, a = [], None
    for k, (t, hs, wind) in enumerate(steps):
        end = steps[k + 1][0] if k + 1 < len(steps) else horizon
        if step_ok(hs, wind, limits):
            a = t if a is None else a
            if k + 1 == len(steps) or not step_ok(steps[k + 1][1], steps[k + 1][2], limits):
                runs.append((a, end))
                a = None
    if daylight:
        days = _daylight(steps[0][0], horizon, lat, lon)
        runs = [(max(a, d0), min(b, d1)) for a, b in runs for d0, d1 in days if min(b, d1) > max(a, d0)]
    return [(a, b, b >= horizon) for a, b in runs]


def plan(steps, limits, duration_h, eta, step_h, daylight=False, lat=None, lon=None):
    """The REQ start for an operation of duration_h at or after eta, and what blocks it at the ETA."""
    ws = windows(steps, limits, step_h, daylight, lat, lon)
    horizon = steps[-1][0] + timedelta(hours=step_h) if steps else None
    dur = timedelta(hours=duration_h)
    req = None
    for a, b, open_end in ws:
        s = max(a, eta)
        if s + dur <= b:
            req = {"start": s, "end": s + dur, "window_end": b, "open_end": open_end}
            break
    at = next((x for x in reversed(steps) if x[0] <= eta), steps[0] if steps else None)
    why = []
    if at:
        if not within(at[1], limits.get("hs_m"), limits.get("strict")):
            why.append("waves")
        if not within(at[2], limits.get("wind_kn"), limits.get("strict")):
            why.append("wind")
    if daylight and steps and not any(a <= eta < b for a, b in
                                      [(d0, d1) for d0, d1 in _daylight(eta - timedelta(hours=1), eta + timedelta(hours=1), lat, lon)]):
        why.append("night")
    return {"req": req, "windows": ws, "horizon": horizon, "blocked_at_eta_by": why,
            "beyond_forecast": bool(horizon and eta >= horizon)}


def limits_from(op, hs=None, wind=None, duration=None, daylight=None):
    p = dict(PRESETS.get(op) or PRESETS["custom"])
    if hs is not None:
        p["hs_m"] = hs
    if wind is not None:
        p["wind_kn"] = wind
    if duration is not None:
        p["duration_h"] = duration
    if daylight is not None:
        p["daylight"] = daylight
    p["op"] = op if op in PRESETS else "custom"
    base = PRESETS.get(p["op"])
    if p["op"] != "custom" and ((hs is not None and abs(hs - base["hs_m"]) > 1e-9) or
                                (wind is not None and abs(wind - base["wind_kn"]) > 1e-9)):
        p["edited"] = True
    return p


def answer(waves, loc_id, limits, eta, rate_per_day=None, now=None):
    """Everything the page and the API show, with DCSA-style time events."""
    import time_events as te
    now = now or datetime.now(timezone.utc)
    steps, loc = series(waves, loc_id)
    if not loc or not steps:
        return {"error": "no forecast for this location"}
    step_h = float(waves.get("step_hours") or 3)
    dur = float(limits.get("duration_h") or 1.0)
    res = plan(steps, limits, dur, eta, step_h, limits.get("daylight"), loc["lat"], loc["lon"])
    req = res["req"]
    wait_h = (req["start"] - eta).total_seconds() / 3600.0 if req else None
    cost = round(wait_h / 24.0 * rate_per_day) if (req and rate_per_day) else None
    issued = waves.get("generated_utc")
    attribution = waves.get("source")
    lid = f"window:{loc_id}"
    L = {"id": lid, "name": loc["name"], "region": loc["region"], "lat": loc["lat"], "lon": loc["lon"]}
    common = {"schema": te.SCHEMA, "issued": issued, "location": L, "attribution": attribution}
    op = limits.get("op", "custom")
    basis = {"operation": op, "hs_max_m": limits.get("hs_m"), "wind_max_kn": limits.get("wind_kn"),
             "strict": bool(limits.get("strict")), "duration_h": dur, "daylight": bool(limits.get("daylight")),
             "limits_source": limits.get("source")}
    ev = [dict(common, id=f"{lid}:EST:OPERATION_WINDOW:{_iso(a)}", eventType="OPERATION_WINDOW", eventClassifierCode="EST",
               start=_iso(a), end=_iso(b), probability=None, basis=dict(basis, open_end=oe))
          for a, b, oe in res["windows"][:12]]
    ev.append(dict(common, id=f"{lid}:REQ:OPERATION_START:{_iso(eta)}:{op}:{dur:g}", eventType="OPERATION_START",
                   eventClassifierCode="REQ", eventDateTime=_iso(req["start"]) if req else None, probability=None,
                   basis=dict(basis, eta=_iso(eta),
                              rule="the earliest time at or after the ETA when the limits hold for the whole operation"
                                   if req else "no window in the forecast holds the whole operation",
                              wait_h=None if wait_h is None else round(wait_h, 1),
                              window_end=_iso(req["window_end"]) if req else None,
                              open_end=req["open_end"] if req else None)))
    return {"location": {k: v for k, v in loc.items() if not k.startswith("_")}, "limits": basis,
            "limits_source_url": limits.get("source_url"), "edited": bool(limits.get("edited")),
            "eta": _iso(eta), "issued": issued, "horizon": _iso(res["horizon"]),
            "beyond_forecast": res["beyond_forecast"], "blocked_at_eta_by": res["blocked_at_eta_by"],
            "req": None if not req else {"start": _iso(req["start"]), "end": _iso(req["end"]),
                                          "window_end": _iso(req["window_end"]), "open_end": req["open_end"],
                                          "wait_h": round(wait_h, 1), "cost": cost, "rate_per_day": rate_per_day},
            "steps": [[_iso(t), hs, w, step_ok(hs, w, limits)] for t, hs, w in steps],
            "step_h": step_h, "events": ev, "attribution": attribution,
            "note": "Decision support only: the pilot station, the master and the STS superintendent decide. "
                    "Forecast points lie near the approaches, not at the pilot station itself."}
