"""
Batimetrix - wave effect on a voyage, from a 5-day wave forecast.

Method: Aertssen (1975) speed-loss formula, as used in weather routing:
  speed loss % = m / Lpp + n          (Lpp in metres)
  m, n from the Beaufort number (BN) and the wave direction relative to the bow:
            head 0-30 deg | bow 30-60 | beam 60-150 | following 150-180
    BN 5:   900, 2        | 700, 2    | 350, 1      | 100, 0
    BN 6:  1300, 6        | 1000, 5   | 500, 3      | 200, 1
    BN 7:  2100, 11       | 1400, 8   | 700, 5      | 400, 2
    BN 8:  3600, 18       | 2300, 12  | 1000, 7     | 700, 3
  BN 3 or less -> no loss; between BN 3 and 5 linear; above BN 8 extrapolated.
  BN is taken from the significant wave height Hs with the usual open-sea table
  (WMO): 0.6 m ~ BN 3, 1 m ~ BN 4, 2 m ~ BN 5, 3 m ~ BN 6, 4 m ~ BN 7, 5.5 m ~ BN 8.
  Lpp is estimated from DWT: 5.8 * DWT^0.33 (container ships 7.2 * DWT^0.33).
Assumptions: engine setting held constant, so waves make the ship slower,
the voyage longer, and fuel per voyage grows by the same % as time.
Speed loss is capped at 35 % (masters slow down or change course before that).
=> Good for comparing departure times on the same route; absolute % is an estimate.

Forecast JSON (from fetch_waves.py):
  {"routes": {key: {"pts": [[lat, lon], ...], "times": [iso, ...],
                    "hs": [[dm per point] per time], "dir": [[deg] per time]}}}
  hs in decimetres (int) or null on land, dir = direction waves come FROM (deg).
  Optional currents: "cur_times": [iso, ...] (daily), "u"/"v": [[cm/s east/north per point] per day].
"""
import math
from datetime import datetime, timezone

HS_BF = [(0.0, 0), (0.1, 1), (0.2, 2), (0.6, 3), (1.0, 4), (2.0, 5), (3.0, 6),
         (4.0, 7), (5.5, 8), (7.0, 9), (9.0, 10), (11.5, 11), (14.0, 12)]
MAX_LOSS = 0.35
R_NM = 3440.065


def beaufort_from_hs(hs):
    if hs <= 0:
        return 0.0
    for (h0, b0), (h1, b1) in zip(HS_BF[:-1], HS_BF[1:]):
        if hs <= h1:
            return b0 + (b1 - b0) * (hs - h0) / (h1 - h0)
    return 12.0


def relative_angle(heading, wave_from):
    """0 = waves straight ahead (head seas), 180 = from astern."""
    return abs(((wave_from - heading) + 180.0) % 360.0 - 180.0)


AERTSSEN = {  # BN: (head, bow, beam, following) as (m, n)
    5: ((900, 2), (700, 2), (350, 1), (100, 0)),
    6: ((1300, 6), (1000, 5), (500, 3), (200, 1)),
    7: ((2100, 11), (1400, 8), (700, 5), (400, 2)),
    8: ((3600, 18), (2300, 12), (1000, 7), (700, 3)),
}


def lpp_from_dwt(dwt, container=False):
    k = 7.2 if container else 5.8
    return min(400.0, max(40.0, k * max(float(dwt), 100.0) ** 0.33))


def _sector(rel_deg):
    a = 0.0 if rel_deg is None else rel_deg
    if a <= 30:
        return 0
    if a <= 60:
        return 1
    if a <= 150:
        return 2
    return 3


def _loss_pct_at(bn_int, sector, lpp):
    m, n = AERTSSEN[bn_int][sector]
    return m / lpp + n


def speed_loss(hs, rel_deg, dwt, container=False):
    """Fraction of speed lost (0..MAX_LOSS) at constant engine setting."""
    if hs is None or hs <= 0:
        return 0.0
    bn = beaufort_from_hs(hs)
    if bn <= 3:
        return 0.0
    lpp = lpp_from_dwt(dwt, container)
    s = _sector(rel_deg)
    if bn < 5:
        pct = _loss_pct_at(5, s, lpp) * (bn - 3) / 2.0
    elif bn >= 8:
        p7, p8 = _loss_pct_at(7, s, lpp), _loss_pct_at(8, s, lpp)
        pct = p8 + (p8 - p7) * (bn - 8)
    else:
        lo = int(math.floor(bn))
        f = bn - lo
        pct = _loss_pct_at(lo, s, lpp) * (1 - f) + _loss_pct_at(lo + 1, s, lpp) * f
    return min(max(pct / 100.0, 0.0), MAX_LOSS)


def haversine_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def _epoch(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


MS_TO_KN = 1.943844


def _cur_epochs(rw):
    ct = rw.get("_ct_epochs")
    if ct is None:
        ct = [_epoch(t) for t in rw.get("cur_times") or []]
        rw["_ct_epochs"] = ct
    return ct


def has_currents(rw):
    return bool(rw.get("u")) and bool(_cur_epochs(rw))


def voyage(rw, t0, speed_kn, dwt, container=False, reverse=False, use_waves=True, use_cur=True):
    """Simulate one departure at epoch t0 with constant engine setting.
    Speed over ground = speed * (1 - wave loss) + current along the track.
    Returns hours, calm hours, max Hs, mean along-track current (kn), coverage."""
    pts = rw["pts"][::-1] if reverse else rw["pts"]
    n_p = len(pts)
    times = [_epoch(t) for t in rw["times"]]
    dt = (times[1] - times[0]) if len(times) > 1 else 3600.0
    ct = _cur_epochs(rw) if (use_cur and rw.get("u")) else []
    dtc = (ct[1] - ct[0]) if len(ct) > 1 else 86400.0
    t = t0
    hours = calm = 0.0
    max_hs = 0.0
    along_sum = dist_sum = 0.0
    beyond = False
    for i in range(n_p - 1):
        la1, lo1 = pts[i]
        la2, lo2 = pts[i + 1]
        d = haversine_nm(la1, lo1, la2, lo2)
        if d <= 0:
            continue
        hdg = bearing_deg(la1, lo1, la2, lo2)
        j = (n_p - 1 - i) if reverse else i          # index in the stored order
        k = int(round((t - times[0]) / dt))
        if k >= len(times):
            beyond = True
        k = min(max(k, 0), len(times) - 1)
        x = 0.0
        if use_waves:
            hs_dm = rw["hs"][k][j]
            wdir = rw["dir"][k][j]
            hs = None if hs_dm is None else hs_dm / 10.0
            rel = None if wdir is None else relative_angle(hdg, wdir)
            x = speed_loss(hs, rel, dwt, container)
            if hs is not None:
                max_hs = max(max_hs, hs)
        along = 0.0
        if ct:
            kc = int(round((t - ct[0]) / dtc))
            kc = min(max(kc, 0), len(ct) - 1)
            u, v = rw["u"][kc][j], rw["v"][kc][j]
            if u is not None and v is not None:
                h = math.radians(hdg)
                along = (u * math.sin(h) + v * math.cos(h)) / 100.0 * MS_TO_KN   # cm/s -> kn
        sog = max(1.0, speed_kn * (1.0 - x) + along)
        seg_h = d / sog
        hours += seg_h
        calm += d / speed_kn
        along_sum += along * d
        dist_sum += d
        t += seg_h * 3600.0
    return {"hours": hours, "calm_hours": calm, "max_hs": max_hs, "beyond_forecast": beyond,
            "along_kn": (along_sum / dist_sum) if dist_sum else 0.0}


def departures(rw, speed_kn, dwt, container=False, reverse=False, now_ts=None):
    """Every forecast step from now on as a departure. Fuel/time extra % for each:
    total (waves + currents), waves only and currents only (None without a current forecast)."""
    times = [_epoch(t) for t in rw["times"]]
    if not times:
        return []
    now_ts = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    cur_ok = has_currents(rw)
    out = []
    for t0 in times:
        if t0 < now_ts - 3 * 3600:
            continue
        v = voyage(rw, t0, speed_kn, dwt, container, reverse, True, cur_ok)
        if v["calm_hours"] <= 0:
            continue
        if v["beyond_forecast"] and out:
            break    # later departures would run past the forecast: not comparable
        calm = v["calm_hours"]
        w_only = voyage(rw, t0, speed_kn, dwt, container, reverse, True, False) if cur_ok else v
        c_only = voyage(rw, t0, speed_kn, dwt, container, reverse, False, True) if cur_ok else None
        out.append({
            "depart": _iso(t0),
            "extra_pct": round((v["hours"] / calm - 1.0) * 100.0, 1),
            "waves_pct": round((w_only["hours"] / calm - 1.0) * 100.0, 1),
            "cur_pct": None if c_only is None else round((c_only["hours"] / calm - 1.0) * 100.0, 1),
            "cur_kn": round(v["along_kn"], 2) if cur_ok else None,
            "hours": round(v["hours"], 1),
            "max_hs": round(v["max_hs"], 1),
            "partial": v["beyond_forecast"],
        })
    return out
