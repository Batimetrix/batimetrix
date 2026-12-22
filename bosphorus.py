"""
Batimetrix - Bosphorus transit window: when a tanker should arrive at the Istanbul Strait,
and what the wait costs.

Three parts, each as good as its evidence:

  daylight  exact. The Turkish Straits rules define day as sunrise to sunset ("Gündüz:
            Güneşin doğuşundan batışına kadar geçen süre", Türk Boğazları Deniz Trafik Düzeni
            Yönetmeliği 2019, Art. 3). The implementing directive (Uygulama Yönergesi, 2023)
            strongly recommends a daylight Istanbul transit for ships of 200 m and more
            (other than Ro-Ro and container ships) and for all ships of 250 m and more
            (Art. 15(1)); ships of 300 m and more go in daylight only (Art. 6(1)). Aframax and
            Suezmax tankers (about 245-275 m) fall under these. Sunrise and sunset are computed
            for the strait (NOAA sunrise equation, about one minute).
  queue     reported, not measured. A ledger of figures published by shipping agencies and the
            press (Riverlake, Tribeca, Platts, Argus via news), with date and link; facts only
            (ledger/tr_bosphorus.json: candidates found by ledger_discovery.py, added when a
            maintainer approves). One passage takes half of the latest round-trip excess delay
            (an assumption, said so) until calibrate.py has enough reported actual transits to
            replace the half. Older than 14 days = weak. Configuration: gates.json.
  cost      the delay (wait plus any shift to daylight) times a day rate (Riverlake's demurrage
            for Aframax and Suezmax, Dec 2026, or the user's own). The delay costs ship-time
            whatever the ship does; what just-in-time arrival saves is fuel: sailing the
            approach slower so part of the wait is spent at sea (same physics as the Baltic and Latin
            American ledgers: V' = V*S/(S+W), not below 0.7 V, fuel per mile ~ V^2, waits
            exponential around the reported mean).

Not yet: weather. Currents above 4 knots, orkoz and visibility under 1-2 miles suspend or
restrict traffic (Yönerge Art. 14; Yönetmelik Art. 37), but no open record of suspensions
exists to calibrate a forecast against, so none is claimed.
"""
import json
import math
import os
from datetime import date, datetime, timedelta, timezone

from latam_common import REF_SHIPS, expected_saving, jit_absorbed_h

HERE = os.path.dirname(os.path.abspath(__file__))
LOC_ID = "tr_bosphorus"


def _gate(loc_id):
    """This strait's entry in the gate registry (gates.json): every number below is configured there."""
    with open(os.path.join(HERE, "gates.json"), encoding="utf-8") as f:
        return next(g for g in json.load(f)["gates"] if g["id"] == loc_id)


GATE = _gate(LOC_ID)
CFG = GATE["config"]
NAME = GATE["name"]
POINT = tuple(GATE["point"])          # mid-strait (Istanbul Bosphorus)
STALE_DAYS = CFG["stale_days"]
TRANSIT_H = CFG["transit_h"]          # a daylight transit must start at least this long before sunset
DAY_RATE_USD = CFG["day_rate_usd"]    # Riverlake via Dunya / Eastern Herald, 5 Dec 2026
RATE_SOURCE = CFG["rate_source"]
APPROACH_NM = CFG["approach_nm"]      # e.g. Novorossiysk -> Bosphorus northern entrance
RULES = CFG["rules"]
PASSAGE_SHARE = CFG["passage_share"]  # share of the round-trip delay on one passage, until calibrated
SHARE_BOUNDS = tuple(CFG["passage_share_bounds"])

# Reported delays: facts with date and link (ledger/tr_bosphorus.json; see its note for the metrics).
with open(os.path.join(HERE, CFG["ledger"]), encoding="utf-8") as _f:
    REPORTS = json.load(_f)["reports"]

# A calibrated passage share (calibrate.py, from reported actual transits) replaces the default
# only while it is active and inside the bounds; bulletin.py passes it in with set_calibration().
_CAL = {"share": None, "info": None}


def set_calibration(cal):
    c = ((cal or {}).get(LOC_ID) or {}).get("passage_share") or {}
    v = c.get("value")
    ok = bool(c.get("active")) and isinstance(v, (int, float)) and SHARE_BOUNDS[0] <= v <= SHARE_BOUNDS[1]
    _CAL["share"] = float(v) if ok else None
    _CAL["info"] = {k: c.get(k) for k in ("n", "since", "made_utc")} if ok else None


def share_now():
    """(share, 'calibrated' | 'default', info)"""
    if _CAL["share"] is not None:
        return _CAL["share"], "calibrated", _CAL["info"]
    return PASSAGE_SHARE, "default", None


# ---------- daylight ----------
def sun_times(day, lat=POINT[0], lon=POINT[1]):
    """Sunrise and sunset (UTC) on a calendar day: the NOAA sunrise equation, Sun's centre
    0.833 degrees below the horizon (refraction and the solar disc)."""
    jd = datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() / 86400.0 + 2440587.5
    n = math.ceil(jd - 2451545.0 + 0.0008)          # days since J2000.0 (the day's noon)
    j_star = n - lon / 360.0                         # mean solar noon; longitude east positive
    m = (357.5291 + 0.98560028 * j_star) % 360.0
    mr = math.radians(m)
    c = 1.9148 * math.sin(mr) + 0.02 * math.sin(2 * mr) + 0.0003 * math.sin(3 * mr)
    lam = math.radians((m + c + 180.0 + 102.9372) % 360.0)
    j_transit = 2451545.0 + j_star + 0.0053 * math.sin(mr) - 0.0069 * math.sin(2 * lam)
    sin_d = math.sin(lam) * math.sin(math.radians(23.4397))
    cos_d = math.cos(math.asin(sin_d))
    phi = math.radians(lat)
    cos_w = (math.sin(math.radians(-0.833)) - math.sin(phi) * sin_d) / (math.cos(phi) * cos_d)
    w = math.degrees(math.acos(max(-1.0, min(1.0, cos_w))))
    to_dt = lambda j: datetime.fromtimestamp((j - 2440587.5) * 86400.0, tz=timezone.utc).replace(microsecond=0)
    return to_dt(j_transit - w / 360.0), to_dt(j_transit + w / 360.0)


def daylight_windows(start, days=10):
    out = []
    d0 = start.date() if isinstance(start, datetime) else start
    for k in range(days):
        rise, set_ = sun_times(d0 + timedelta(days=k))
        out.append((rise, set_))
    return out


def next_transit_start(t, large=True):
    """Earliest time >= t a transit can start: any time for small ships; for large ships
    inside daylight, at least TRANSIT_H hours before sunset."""
    if not large:
        return t
    for rise, set_ in daylight_windows(t - timedelta(days=1), days=12):
        latest = set_ - timedelta(hours=TRANSIT_H)
        if t <= latest:
            return max(t, rise)
    return t


# ---------- queue ----------
def latest(metric, reports=None, as_of=None):
    """The newest report of a metric (averages excluded); with as_of, the newest one dated on or
    before that day, i.e. what Tirion knew then."""
    reports = REPORTS if reports is None else reports
    rows = [r for r in reports if r["metric"] == metric and not r.get("period")
            and (as_of is None or r["date"] <= as_of.isoformat())]
    return max(rows, key=lambda r: r["date"]) if rows else None


def queue_now(now=None, as_of=None):
    """The latest reported delay and the per-passage estimate drawn from it (as_of: as known on that day)."""
    now = now or datetime.now(timezone.utc)
    rt = latest("round_trip_days", as_of=as_of)
    sb = latest("southbound_days", as_of=as_of)
    nb = latest("northbound_days", as_of=as_of)
    share, src, info = share_now()
    age = (now.date() - date.fromisoformat(rt["date"])).days if rt else None
    per_passage = rt["value"] * share if rt else None
    assumption = ("one passage = half of the reported round-trip excess delay" if src == "default" else
                  f"one passage = {share:.2f} of the reported round-trip excess delay, calibrated from "
                  f"{(info or {}).get('n')} reported transits")
    return {"round_trip": rt, "southbound": sb, "northbound": nb, "per_passage_days": per_passage,
            "age_days": age, "stale": age is None or age > STALE_DAYS,
            "assumption": assumption, "passage_share": share, "share_source": src, "calibration": info,
            "ships": latest("waiting_ships", as_of=as_of), "cost_bbl": latest("cost_usd_bbl", as_of=as_of),
            "averages": [r for r in REPORTS if r.get("period")]}


# ---------- cost and timing ----------
def plan(eta, ship="aframax", rate_usd=None, approach_nm=APPROACH_NM, large=True, now=None, as_of=None):
    """Expected transit start, the just-in-time arrival (REQ), the fuel the slower approach
    saves and what the remaining wait costs (as_of: with the reports known on that day)."""
    q = queue_now(now, as_of=as_of)
    w_h = (q["per_passage_days"] or 0) * 24.0
    kg_nm, v, ref_label = REF_SHIPS["tanker"]
    s_h = approach_nm / v
    absorbed = jit_absorbed_h(w_h, s_h)
    rate = rate_usd if rate_usd is not None else DAY_RATE_USD.get(ship, DAY_RATE_USD["aframax"])
    t_free = eta + timedelta(hours=w_h)
    t_transit = next_transit_start(t_free, large)
    req = eta + timedelta(hours=absorbed)
    req = min(req, t_transit)
    wait_left_h = max(0.0, (t_transit - req).total_seconds() / 3600.0)
    delay_h = max(0.0, (t_transit - eta).total_seconds() / 3600.0)
    fuel_t = expected_saving(w_h, s_h, kg_nm, v) if w_h > 0 else 0.0
    return {"eta": eta, "queue": q, "wait_h": w_h, "daylight_shift_h": (t_transit - t_free).total_seconds() / 3600.0,
            "transit_start": t_transit, "req_arrival": req, "absorbed_h": absorbed, "wait_left_h": wait_left_h,
            "delay_h": delay_h, "day_rate_usd": rate, "rate_source": RATE_SOURCE if rate_usd is None else "user",
            "delay_cost_usd": delay_h / 24.0 * rate, "jit_fuel_t": fuel_t,
            "approach_nm": approach_nm, "ref_ship": f"{ref_label}: {kg_nm} kg/nm at {v} kn", "large": large, "ship": ship}
