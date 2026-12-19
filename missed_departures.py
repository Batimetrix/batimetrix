"""
Batimetrix - the "Missed Opportunity" object: what each real departure cost in weather,
compared with the best departure time within +/- 12 hours.

For every port call with an actual departure (ATD) from a Finnish port and a known next
port (fetch_portcalls.py), the ship is sailed along the sea route to that port (within the
Baltic model area) with the site's model (wave_model.py), using the same method as the
Black Sea history: at a constant engine setting waves and wind slow the ship, the current
along the track adds or takes speed; extra voyage time = extra fuel.
It is sailed once for every departure hour from ATD - 12 h to ATD + 12 h:
    actual   departing at ATD
    best     the departure hour with the least extra time (the OTD in hindsight)
    planned  the first ETD the agent gave, if it is inside the window
    missed   actual - best
Fuel and money:
    calm fuel  = the ship's own verified fuel per distance (EU MRV, laden if loaded) x route
    missed t   = calm fuel x missed hours / calm hours
    CO2        = missed fuel x the ship's own CO2/fuel ratio (MRV), else 3.151
    ETS share  = 100 % between two EEA ports, 50 % if one is outside, 0 % otherwise,
                 only for ships the MRV shows with ETS emissions (or before 2024: any)
    EUR        = CO2 x ETS share x EUA price (--eua)
This is a weather-only upper bound: a ship may have had to leave when it did (cargo,
berth, crew, contracts). Ice on the route: the departure is listed but not counted.

"If they had followed us" (with --forecasts): for routes in the recommendation log
(baltic_forecast_log.py) the latest recommendation issued at least LEAD_H hours before the
ATD is taken, i.e. made only from the forecast known then. Its best hour inside the same
+/- 12 h window is sailed with the analysis data like the others:
    followed gain = actual - followed   (can be negative: the forecast can be wrong)
    captured      = sum of followed gains / sum of hindsight missed, over the same departures

Data: E.U. Copernicus Marine Service Information (Baltic waves, currents, sea ice; global
L4 wind); EMSA THETIS-MRV (EU MRV publication of information);
Source: Fintraffic / digitraffic.fi, license CC 4.0 BY (port calls, ports, AIS).

Usage (Copernicus login needed):
    python missed_departures.py --portcalls aisbranch/portcalls --ais aisbranch/ais \\
        --mrv reference/mrv_ships.csv.gz --out aisbranch/validation --days 7
"""
import argparse
import csv
import glob
import io
import json
import math
import os
import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import wave_model as wm
from validate_baltic import (ICE_IDS, PHY_IDS, WAV_IDS, WIND_IDS, Grid, _epoch,
                             dwt_for_length)

PORTS_URL = "https://meri.digitraffic.fi/api/port-call/v1/ports"
# fallback for ports Digitraffic gives without a position: UN/LOCODE code list (UNECE),
# packaged by datahub.io / GitHub "datasets" under ODC-PDDL
UNLOCODE_URLS = ["https://raw.githubusercontent.com/datasets/un-locode/main/data/code-list.csv",
                 "https://raw.githubusercontent.com/datasets/un-locode/master/data/code-list.csv"]
BAL_BOX = (9.0, 53.6, 31.0, 66.0)        # Baltic model area (lon0, lat0, lon1, lat1)
SEG_NM = 8.0
WINDOW_H = 12
FIELD_STEP_H = 3                          # model fields read every 3 hours
MIN_ROUTE_NM = 15.0
LEAD_H = 6                                # a recommendation must be this old at the ATD
MIN_COVER = 0.8                           # share of route points with wave data
ICE_STOP = 0.15
DEFAULT_SPEED = 12.0
DEFAULT_LEN = 140.0
CO2_PER_FUEL = 3.151                      # same factor as the site
# last fallback: approximate harbour positions for busy ports that have no position in
# Digitraffic or UN/LOCODE (only the start/end of a sea route; searoute snaps to sea)
# SEHLD is Holmsund, Umea's port (Swedish Customs port list; Helsingborg is SEHEL). Until
# 19 Dec 2026 it was wrongly placed at Helsingborg; baltic_forecast_log.py redraws such routes.
PORT_EXTRA = {"FIHKO": (59.82, 22.97), "LVRIX": (56.96, 24.08), "LTKLJ": (55.71, 21.12),
              "SEHLD": (63.69, 20.34)}
# liner traffic sails to a timetable, so its departure hour is rarely free to choose
LINER_TYPES = {"Ro-pax ship", "Passenger ship", "Ro-ro ship", "Container ship",
               "Container/ro-ro cargo ship", "Vehicle carrier"}
EEA = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE "
          "NO IS LI".split())
R_NM = 3440.065


# ---------- geometry ----------
def gc_nm(la1, lo1, la2, lo2):
    p1, p2 = math.radians(la1), math.radians(la2)
    a = (math.sin((p2 - p1) / 2) ** 2 +
         math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2)
    return 2 * R_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing(la1, lo1, la2, lo2):
    p1, p2 = math.radians(la1), math.radians(la2)
    dl = math.radians(lo2 - lo1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def in_box(lat, lon, box=BAL_BOX):
    return box[0] <= lon <= box[2] and box[1] <= lat <= box[3]


def sea_route(a, b):
    """[(lat, lon), ...] from port a to port b and the method used."""
    try:
        import searoute as sr
        r = sr.searoute([a[1], a[0]], [b[1], b[0]], units="naut")
        geom = r["geometry"] if isinstance(r, dict) else r.geometry
        coords = geom["coordinates"] if isinstance(geom, dict) else geom.coordinates
        pts = [(float(c[1]), float(c[0])) for c in coords]
        if len(pts) >= 2:
            return [a] + pts + [b], "searoute"
    except Exception:  # noqa: no searoute, or no path -> great circle
        pass
    n = max(2, int(gc_nm(*a, *b) // SEG_NM) + 1)
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)], "straight"


def prepare_route(pts):
    """Keep the part inside the Baltic model area (from the origin), split into short legs.
    Returns mid-points, leg lengths, headings, total nm and whether it was cut."""
    keep, cut = [], False
    for p in pts:
        if not in_box(*p):
            cut = True
            break
        keep.append(p)
    mids, dist, hdg = [], [], []
    for (la1, lo1), (la2, lo2) in zip(keep, keep[1:]):
        d = gc_nm(la1, lo1, la2, lo2)
        if d <= 0:
            continue
        n = max(1, int(math.ceil(d / SEG_NM)))
        h = bearing(la1, lo1, la2, lo2)
        for i in range(n):
            f = (i + 0.5) / n
            mids.append((la1 + (la2 - la1) * f, lo1 + (lo2 - lo1) * f))
            dist.append(d / n)
            hdg.append(h)
    return np.array(mids).reshape(-1, 2), np.array(dist), np.array(hdg), float(np.sum(dist)), cut


# ---------- inputs ----------
def load_departures(pc_dir, days, now):
    files = sorted(glob.glob(os.path.join(pc_dir, "*", "*.csv.gz")))
    frames = []
    for f in files:
        try:
            frames.append(pd.read_csv(f, dtype=str))
        except Exception:  # noqa
            continue
    if not frames:
        return pd.DataFrame()
    pc = pd.concat(frames, ignore_index=True).fillna("").sort_values("seen_utc")
    out = []
    for pid, g in pc.groupby("port_call_id", sort=False):
        with_atd = g[g["atd"] != ""]
        if with_atd.empty:
            continue
        last = with_atd.iloc[-1]
        etd = g[g["etd"] != ""]["etd"]
        out.append({"port_call_id": pid, "imo": last["imo"], "mmsi": last["mmsi"],
                    "port": last["port"], "next_port": last["next_port"],
                    "with_cargo": last.get("with_cargo", ""), "atd": last["atd"],
                    "etd_first": etd.iloc[0] if len(etd) else ""})
    d = pd.DataFrame(out)
    if d.empty:
        return d
    d["atd_t"] = d["atd"].map(_epoch)
    d["etd_t"] = d["etd_first"].map(lambda x: _epoch(x) if x else float("nan"))
    t_now = now.timestamp()
    ok = (d["atd_t"] >= t_now - days * 86400) & (d["atd_t"] <= t_now)
    ok &= d["port"].str.startswith("FI") & (d["next_port"] != "") & (d["next_port"] != d["port"])
    return d[ok].reset_index(drop=True)


def load_ports():
    from fetch_baltic_ais import get_json
    data = get_json(PORTS_URL)
    out = {}
    for f in (data.get("ssnLocations") or {}).get("features", []):
        loc = f.get("locode") or (f.get("properties") or {}).get("locode")
        g = f.get("geometry") or {}
        if loc and g.get("coordinates"):
            lon, lat = g["coordinates"][:2]
            out[loc] = (float(lat), float(lon))
    return out


def parse_unlocode(text):
    """{locode: (lat, lon)} from the UN/LOCODE code list CSV (Coordinates like '6010N 02457E')."""
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        m = re.match(r"^(\d{2})(\d{2})([NS])\s+(\d{3})(\d{2})([EW])$", (r.get("Coordinates") or "").strip())
        if not m or not r.get("Country") or not r.get("Location"):
            continue
        lat = (int(m.group(1)) + int(m.group(2)) / 60.0) * (1 if m.group(3) == "N" else -1)
        lon = (int(m.group(4)) + int(m.group(5)) / 60.0) * (1 if m.group(6) == "E" else -1)
        out[r["Country"].strip() + r["Location"].strip()] = (lat, lon)
    return out


def fetch_unlocode():
    from urllib.request import Request, urlopen
    for url in UNLOCODE_URLS:
        try:
            with urlopen(Request(url, headers={"User-Agent": "Batimetrix"}), timeout=90) as r:
                return parse_unlocode(r.read().decode("utf-8", "replace"))
        except Exception as e:  # noqa
            print(f"  UN/LOCODE {url[-40:]}: {str(e)[:100]}")
    return {}


def port_positions(needed):
    """Digitraffic first, UN/LOCODE for the rest. Returns positions and where they came from."""
    try:
        ports = load_ports()
    except Exception as e:  # noqa
        print(f"  Digitraffic ports not available ({str(e)[:100]})")
        ports = {}
    src = {"digitraffic": len([p for p in needed if p in ports])}
    missing = [p for p in needed if p not in ports]
    if missing:
        un = fetch_unlocode()
        found = {p: un[p] for p in missing if p in un}
        ports.update(found)
        src["unlocode"] = len(found)
    extra = {p: PORT_EXTRA[p] for p in needed if p not in ports and p in PORT_EXTRA}
    ports.update(extra)
    src["builtin"] = len(extra)
    src["missing"] = sorted(p for p in needed if p not in ports)
    return ports, src


def ship_speeds(ais_dir):
    """{('imo'|'mmsi', id): (median speed under way, length)} from the AIS snapshots."""
    frames = []
    for f in sorted(glob.glob(os.path.join(ais_dir, "*", "*.csv.gz"))):
        try:
            frames.append(pd.read_csv(f))
        except Exception:  # noqa
            continue
    if not frames:
        return {}
    a = pd.concat(frames, ignore_index=True)
    for c in ["sog", "nav", "imo", "mmsi", "len"]:
        a[c] = pd.to_numeric(a[c], errors="coerce")
    a = a[a["sog"].between(5, 25) & (a["nav"].isna() | a["nav"].isin([0, 15]))]
    out = {}
    for key in ("imo", "mmsi"):
        g = a[a[key] > 0].groupby(key)
        for k, v, ln in zip(g.size().index, g["sog"].median(), g["len"].median()):
            out[(key, int(k))] = (float(v), float(ln) if np.isfinite(ln) else None)
    return out


def mrv_lookup(path):
    """{imo: dict(kg_nm, kg_nm_laden, co2_per_fuel, ship_type, ets_ok, year)} + type medians."""
    m = pd.read_csv(path)
    m = m[m["fuel_kg_nm"] > 0].sort_values(["imo", "year"])
    info = {}
    for imo, g in m.groupby("imo"):
        last = g.iloc[-1]
        recent = g[g["year"] >= 2024]
        ets_ok = bool((recent["ets_co2_t"] > 0).any()) if len(recent) else True
        ratio = last["co2_t"] / last["fuel_t"] if last["fuel_t"] > 0 else CO2_PER_FUEL
        info[int(imo)] = {"kg_nm": float(last["fuel_kg_nm"]),
                          "kg_nm_laden": float(last["fuel_kg_nm_laden"]) if last["fuel_kg_nm_laden"] > 0 else None,
                          "co2_per_fuel": float(ratio) if 2.5 < ratio < 3.8 else CO2_PER_FUEL,
                          "ship_type": last["ship_type"], "ets_ok": ets_ok, "year": int(last["year"])}
    latest = m[m["year"] == m["year"].max()]
    med = latest.groupby("ship_type")["fuel_kg_nm"].median().to_dict()
    return info, med


# ---------- model fields ----------
def load_period(ds_ids, variables, bbox, t0, t1, depth=False, step_h=FIELD_STEP_H):
    """One dataset for the whole period, every step_h hours, as a Grid (or None)."""
    import copernicusmarine
    iso = lambda t: datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    for ds_id in ds_ids:
        try:
            kw = dict(dataset_id=ds_id, variables=variables,
                      minimum_longitude=bbox[0], maximum_longitude=bbox[2],
                      minimum_latitude=bbox[1], maximum_latitude=bbox[3],
                      start_datetime=iso(t0), end_datetime=iso(t1))
            if depth:
                kw.update(minimum_depth=0, maximum_depth=3)
            ds = copernicusmarine.open_dataset(**kw)
            if "depth" in ds.dims:
                ds = ds.isel(depth=0)
            tt = np.array([_epoch(str(x)[:19] + "Z") for x in ds["time"].values])
            if tt.size > 1:
                stride = max(1, int(round(step_h * 3600 / float(np.median(np.diff(tt))))))
                ds = ds.isel(time=slice(None, None, stride))
                tt = tt[::stride]
            ds = ds.load()
            arrs = {v: ds[v].transpose("time", "latitude", "longitude").values.astype("float32") for v in variables}
            print(f"    {ds_id}: {tt.size} times, {ds['latitude'].size} x {ds['longitude'].size} cells")
            return ds_id, Grid(tt, ds["latitude"].values, ds["longitude"].values, arrs)
        except Exception as e:  # noqa
            print(f"    {ds_id}: {str(e)[:160]}")
    return None, None


def load_fields(bbox, t0, t1):
    fields, used = {}, {}
    for key, ids, variables, depth in (("waves", WAV_IDS, ["VHM0", "VMDR"], False),
                                       ("currents", PHY_IDS, ["uo", "vo"], True),
                                       ("ice", ICE_IDS, ["siconc"], False),
                                       ("wind", WIND_IDS, ["eastward_wind", "northward_wind"], False)):
        ds_id, g = load_period(ids, variables, bbox, t0, t1, depth)
        if g is None:
            print(f"  {key}: not available")
        else:
            fields[key], used[key] = g, ds_id
    return fields, used


# ---------- model ----------
def sail(mids, dist, hdg, t0s, speed, dwt, F):
    """Sail the route for every departure time in t0s at once. Returns hours, wave cover,
    wind cover and the highest sea-ice concentration met, per departure time."""
    k = len(t0s)
    t = np.array(t0s, dtype=float)
    hours = np.zeros(k)
    cover = np.zeros(k)
    wcover = np.zeros(k)
    ice = np.zeros(k)
    area, res = wm.ship_wind_params(dwt, speed)
    W, C, A, I = F.get("waves"), F.get("currents"), F.get("wind"), F.get("ice")
    n = len(dist)
    for i in range(n):
        la = np.full(k, mids[i, 0])
        lo = np.full(k, mids[i, 1])
        x = np.zeros(k)
        if W is not None:
            hs = W.sample("VHM0", t, la, lo)
            wd = W.sample("VMDR", t, la, lo)
            for j in range(k):
                if np.isfinite(hs[j]):
                    rel = abs(((float(wd[j]) - hdg[i]) + 180.0) % 360.0 - 180.0) if np.isfinite(wd[j]) else None
                    x[j] += wm.speed_loss(float(hs[j]), rel, dwt)
            cover += np.isfinite(hs)
        if A is not None:
            wu = A.sample("eastward_wind", t, la, lo)
            wv = A.sample("northward_wind", t, la, lo)
            for j in range(k):
                if np.isfinite(wu[j]) and np.isfinite(wv[j]):
                    x[j] += wm.wind_loss(float(wu[j]), float(wv[j]), hdg[i], speed, area, res)
            wcover += np.isfinite(wu)
        x = np.minimum(x, wm.MAX_LOSS)
        along = np.zeros(k)
        if C is not None:
            u = C.sample("uo", t, la, lo)
            v = C.sample("vo", t, la, lo)
            h = math.radians(hdg[i])
            along = np.where(np.isfinite(u) & np.isfinite(v),
                             (np.nan_to_num(u) * math.sin(h) + np.nan_to_num(v) * math.cos(h)) * wm.MS_TO_KN, 0.0)
        if I is not None:
            ice = np.fmax(ice, np.nan_to_num(I.sample("siconc", t, la, lo)))
        sog = np.maximum(1.0, speed * (1.0 - x) + along)
        dt = dist[i] / sog
        hours += dt
        t += dt * 3600.0
    return hours, cover / max(n, 1), wcover / max(n, 1), ice


def ets_share(a, b):
    ina, inb = a[:2] in EEA, b[:2] in EEA
    return 1.0 if ina and inb else 0.5 if ina or inb else 0.0


def load_logs(fc_dir, route_set=None):
    """{(from, to): [(issued_t, first_dep_t, step_s, curve np.array), ...]} sorted by issue time.
    With route_set, rows made on an older drawing of a route (another route_fp) are left out."""
    fp_now = {(r["from"], r["to"]): r.get("route_fp") for r in (route_set or {}).values()}
    logs = {}
    for f in sorted(glob.glob(os.path.join(fc_dir, "*", "*.csv.gz"))):
        try:
            d = pd.read_csv(f, dtype=str).fillna("")
        except Exception:  # noqa
            continue
        for r in d.to_dict("records"):
            fp = fp_now.get((r["from"], r["to"]))
            if fp and r.get("route_fp") and r["route_fp"] != fp:
                continue
            curve = np.array([float(x) if x else np.nan for x in r["extra_pct"].split(";")])
            logs.setdefault((r["from"], r["to"]), []).append(
                (_epoch(r["issued_utc"]), _epoch(r["first_dep_utc"]), 3600.0 * float(r["step_h"] or 1), curve))
    for v in logs.values():
        v.sort(key=lambda x: x[0])
    return logs


def recommendation(logs, key, atd_t, window_h):
    """Offset (h, from ATD) of the best hour in the latest log issued >= LEAD_H before ATD,
    inside +/- window_h, plus its issue time and the forecast's own predicted gain."""
    best = None
    for issued, first, step, curve in logs.get(key, []):
        if issued <= atd_t - LEAD_H * 3600:
            best = (issued, first, step, curve)
    if best is None:
        return None
    issued, first, step, curve = best
    times = first + np.arange(curve.size) * step
    inwin = np.isfinite(curve) & (np.abs(times - atd_t) <= window_h * 3600 + 1)
    if not inwin.any():
        return None
    j = int(np.argmin(np.where(inwin, curve, np.inf)))
    k = int(round((times[j] - atd_t) / 3600.0))
    at = np.where(np.abs(times - atd_t) < 1800)[0]
    fc_gain = float(curve[at[0]] - curve[j]) if len(at) and np.isfinite(curve[at[0]]) else None
    return k, issued, fc_gain


def build_routes(dep, ports, route_set=None):
    """{(port, next_port): (mids, dist, hdg, nm, cut, method)} for every pair with positions.
    Pairs in the recommendation route set use its stored geometry (the same as logged)."""
    routes = {}
    for k, r in (route_set or {}).items():
        routes[(r["from"], r["to"])] = md_prepare(r)
    for key in set(zip(dep["port"], dep["next_port"])):
        if key in routes:
            continue
        a, b = ports.get(key[0]), ports.get(key[1])
        if a is not None and b is not None and in_box(*a):
            pts, method = sea_route(a, b)
            routes[key] = prepare_route(pts) + (method,)
    return routes


def md_prepare(r):
    return prepare_route([tuple(p) for p in r["pts"]]) + (r.get("method", "route set"),)


def evaluate(dep, routes, speeds, mrv, med, F, eua, window_h=WINDOW_H, logs=None):
    rows, skipped = [], {"no_port_position": 0, "route_too_short": 0, "no_wave_data": 0}
    offsets = np.arange(-window_h, window_h + 1)
    for d in dep.itertuples(index=False):
        key = (d.port, d.next_port)
        if key not in routes:
            skipped["no_port_position"] += 1
            continue
        mids, dist, hdg, nm, cut, method = routes[key]
        if nm < MIN_ROUTE_NM:
            skipped["route_too_short"] += 1
            continue
        imo = int(d.imo) if str(d.imo).isdigit() else 0
        mmsi = int(d.mmsi) if str(d.mmsi).isdigit() else 0
        sp = speeds.get(("imo", imo)) or speeds.get(("mmsi", mmsi))
        speed, length = (sp[0], sp[1]) if sp else (DEFAULT_SPEED, None)
        dwt = float(dwt_for_length(length or DEFAULT_LEN))
        hours, cover, wcover, ice = sail(mids, dist, hdg, d.atd_t + offsets * 3600.0, speed, dwt, F)
        ok = cover >= MIN_COVER
        i0 = window_h
        if not ok[i0]:
            skipped["no_wave_data"] += 1
            continue
        calm = nm / speed
        extra = 100.0 * (hours / calm - 1.0)
        hmin = float(np.min(np.where(ok, hours, np.inf)))
        near = np.where(ok & (hours <= hmin + 0.001 * calm))[0]          # ties: the hour nearest to ATD
        best = int(near[np.argmin(np.abs(offsets[near]))])
        k_etd = int(round((d.etd_t - d.atd_t) / 3600.0)) if np.isfinite(d.etd_t) else None
        etd_extra = round(float(extra[i0 + k_etd]), 2) if k_etd is not None and abs(k_etd) <= window_h and ok[i0 + k_etd] else ""
        info = mrv.get(imo)
        if info:
            kg = info["kg_nm_laden"] if str(d.with_cargo) == "1" and info["kg_nm_laden"] else info["kg_nm"]
            fuel_src, ratio, share = f"MRV {info['year']}", info["co2_per_fuel"], ets_share(d.port, d.next_port) if info["ets_ok"] else 0.0
            stype = info["ship_type"]
        else:
            kg = med.get("General cargo ship", 35.0)
            fuel_src, ratio, share, stype = "median general cargo (not in MRV)", CO2_PER_FUEL, 0.0, ""
        calm_fuel = kg * nm / 1000.0
        missed_h = float(hours[i0] - hours[best])
        missed_fuel = calm_fuel * missed_h / calm
        missed_co2 = missed_fuel * ratio
        fol = {"rec_issued_utc": "", "rec_offset_h": "", "followed_extra_pct": "", "followed_gain_pct": "",
               "forecast_gain_pct": "", "followed_fuel_t": "", "followed_ets_eur": ""}
        rec = recommendation(logs, key, d.atd_t, window_h) if logs else None
        if rec is not None and ok[i0 + rec[0]]:
            k, issued, fc_gain = rec
            fh = float(hours[i0] - hours[i0 + k])
            ff = calm_fuel * fh / calm
            fol = {"rec_issued_utc": datetime.fromtimestamp(issued, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                   "rec_offset_h": k, "followed_extra_pct": round(float(extra[i0 + k]), 2),
                   "followed_gain_pct": round(float(extra[i0] - extra[i0 + k]), 2),
                   "forecast_gain_pct": round(fc_gain, 2) if fc_gain is not None else "",
                   "followed_fuel_t": round(ff, 3), "followed_ets_eur": round(ff * ratio * share * eua, 1)}
        rows.append({
            "port_call_id": d.port_call_id, "imo": imo or "", "mmsi": mmsi or "", "port": d.port,
            "next_port": d.next_port, "atd": d.atd, "etd_first": d.etd_first, "route_nm": round(nm, 1),
            "route": method + (" (cut at model edge)" if cut else ""), "speed_kn": round(speed, 1),
            "speed_src": "AIS" if sp else "default", "ship_type": stype, "fuel_src": fuel_src,
            "segment": "liner" if stype in LINER_TYPES else ("tramp" if stype else "unknown"),
            "extra_actual_pct": round(float(extra[i0]), 2), "extra_best_pct": round(float(extra[best]), 2),
            "best_offset_h": int(offsets[best]), "missed_pct": round(float(extra[i0] - extra[best]), 2),
            "missed_h": round(missed_h, 2), "etd_extra_pct": etd_extra,
            "calm_fuel_t": round(calm_fuel, 2), "missed_fuel_t": round(missed_fuel, 3),
            "missed_co2_t": round(missed_co2, 3), "ets_share": share,
            "missed_ets_eur": round(missed_co2 * share * eua, 1),
            "wind_cover": round(float(wcover[i0]), 2), "ice": bool(ice[i0] > ICE_STOP), **fol,
        })
    return pd.DataFrame(rows), skipped


def summarize(ev, skipped, eua, eua_note):
    rep = {"departures_evaluated": int(len(ev)), "skipped": skipped,
           "eua_eur_per_t": eua, "eua_note": eua_note}
    if ev.empty:
        return rep
    ice = ev[ev["ice"]]
    c = ev[~ev["ice"]]
    rep["ice_on_route_not_counted"] = int(len(ice))
    if c.empty:
        return rep
    rep["with_mrv_fuel"] = int(c["fuel_src"].str.startswith("MRV").sum())
    rep["wind_used_share"] = round(float((c["wind_cover"] >= 0.8).mean()), 2)
    rep["missed_pct"] = {"median": round(float(c["missed_pct"].median()), 2),
                         "mean": round(float(c["missed_pct"].mean()), 2),
                         "share_over_1pct": round(float((c["missed_pct"] >= 1).mean()), 2),
                         "share_over_3pct": round(float((c["missed_pct"] >= 3).mean()), 2)}
    rep["extra_actual_pct_median"] = round(float(c["extra_actual_pct"].median()), 2)
    rep["best_offset"] = {"earlier": int((c["best_offset_h"] < 0).sum()),
                          "same_hour": int((c["best_offset_h"] == 0).sum()),
                          "later": int((c["best_offset_h"] > 0).sum())}
    e = pd.to_numeric(c["etd_extra_pct"], errors="coerce")
    both = e.notna()
    if both.any():
        rep["planned_vs_actual"] = {
            "n": int(both.sum()),
            "median_pct_points": round(float((e[both] - c.loc[both, "extra_actual_pct"]).median()), 2),
            "note": "planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more"}
    rep["by_segment"] = {
        seg: {"departures": int(len(g)), "median_missed_pct": round(float(g["missed_pct"].median()), 2),
              "share_over_1pct": round(float((g["missed_pct"] >= 1).mean()), 2),
              "missed_fuel_t": round(float(g["missed_fuel_t"].sum()), 2),
              "missed_ets_eur": round(float(g["missed_ets_eur"].sum()), 0)}
        for seg, g in c.groupby("segment")}
    rep["totals"] = {"missed_fuel_t": round(float(c["missed_fuel_t"].sum()), 1),
                     "missed_co2_t": round(float(c["missed_co2_t"].sum()), 1),
                     "missed_ets_eur": round(float(c["missed_ets_eur"].sum()), 0)}
    g = c.groupby(["port", "next_port"]).agg(n=("missed_fuel_t", "size"), fuel=("missed_fuel_t", "sum"),
                                             med=("missed_pct", "median")).sort_values("fuel", ascending=False)
    rep["routes"] = [{"route": f"{a} -> {b}", "departures": int(r["n"]), "missed_fuel_t": round(float(r["fuel"]), 2),
                      "median_missed_pct": round(float(r["med"]), 2)} for (a, b), r in g.head(10).iterrows()]
    if "followed_gain_pct" in c:
        fg = pd.to_numeric(c["followed_gain_pct"], errors="coerce")
        sub = c[fg.notna()]
        if len(sub):
            fgs = fg[fg.notna()]
            ms = sub["missed_pct"].sum()
            rep["followed"] = {
                "departures": int(len(sub)), "median_gain_pct": round(float(fgs.median()), 2),
                "mean_gain_pct": round(float(fgs.mean()), 2),
                "share_better_than_actual": round(float((fgs > 0.05).mean()), 2),
                "share_worse_than_actual": round(float((fgs < -0.05).mean()), 2),
                "captured_share_of_hindsight": round(float(fgs.sum() / ms), 2) if ms > 0 else None,
                "fuel_t": round(float(pd.to_numeric(sub["followed_fuel_t"]).sum()), 2),
                "ets_eur": round(float(pd.to_numeric(sub["followed_ets_eur"]).sum()), 0),
                "note": f"recommendations issued at least {LEAD_H} h before ATD, forecast data only"}
    top = c.sort_values("missed_fuel_t", ascending=False).head(5)
    rep["top_departures"] = top[["port", "next_port", "atd", "best_offset_h", "missed_pct", "missed_fuel_t",
                                 "missed_ets_eur"]].to_dict("records")
    return rep


def write(rep, ev, out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "missed_departures.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, default=str)
    if not ev.empty:
        ev.to_csv(os.path.join(out, "missed_departures.csv.gz"), index=False)
    lines = ["# Missed departures (Finnish ports, weather-only upper bound)", "",
             f"Generated: {rep['generated_utc']}", ""]
    for k in ["period", "departures_found", "departures_evaluated", "skipped", "port_positions",
              "ice_on_route_not_counted",
              "with_mrv_fuel", "wind_used_share", "missed_pct", "by_segment", "extra_actual_pct_median", "best_offset",
              "planned_vs_actual", "followed", "totals", "eua_eur_per_t", "eua_note", "fields"]:
        if k in rep:
            lines.append(f"- {k}: {rep[k]}")
    if rep.get("routes"):
        lines += ["", "| route | departures | missed fuel (t) | median missed % |", "|---|---|---|---|"]
        lines += [f"| {r['route']} | {r['departures']} | {r['missed_fuel_t']} | {r['median_missed_pct']} |"
                  for r in rep["routes"]]
    lines += ["", "Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication "
              "of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY"]
    with open(os.path.join(out, "missed_departures.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--portcalls", default="aisbranch/portcalls")
    ap.add_argument("--ais", default="aisbranch/ais")
    ap.add_argument("--mrv", default="reference/mrv_ships.csv.gz")
    ap.add_argument("--out", default="aisbranch/validation")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--window-h", type=int, default=WINDOW_H)
    ap.add_argument("--eua", type=float, default=86.22, help="EUA price, EUR per t CO2")
    ap.add_argument("--eua-note", default="Platts nearest-December EUA, assessed 18 Dec 2026")
    ap.add_argument("--max-departures", type=int, default=500)
    ap.add_argument("--forecasts", default="", help="recommendation log folder (baltic_forecast_log.py)")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    rep = {"generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "window_h": a.window_h}
    dep = load_departures(a.portcalls, a.days, now)
    rep["departures_found"] = int(len(dep))
    print(f"Departures with ATD from Finnish ports in the last {a.days} days: {len(dep)}")
    if dep.empty:
        rep["note"] = "No departures yet."
        return write(rep, pd.DataFrame(), a.out)
    dep = dep.sort_values("atd_t").tail(a.max_departures).reset_index(drop=True)
    ports, src = port_positions(set(dep["port"]) | set(dep["next_port"]))
    rep["port_positions"] = {"digitraffic": src["digitraffic"], "unlocode": src.get("unlocode", 0),
                             "builtin": src.get("builtin", 0), "missing": src["missing"][:25]}
    print(f"Port positions: {src['digitraffic']} from Digitraffic, {src.get('unlocode', 0)} from UN/LOCODE, "
          f"{src.get('builtin', 0)} built in, missing {len(src['missing'])}: {' '.join(src['missing'][:15])}")
    mrv, med = mrv_lookup(a.mrv)
    speeds = ship_speeds(a.ais)
    print(f"Ports with positions: {len(ports)}, ships in MRV: {len(mrv)}, ships with AIS speed: {len(speeds)}")
    route_set, logs = {}, {}
    if a.forecasts and os.path.exists(os.path.join(a.forecasts, "routes.json")):
        with open(os.path.join(a.forecasts, "routes.json"), encoding="utf-8") as f:
            route_set = json.load(f).get("routes", {})
        logs = load_logs(a.forecasts, route_set)
        print(f"Recommendation log: {len(route_set)} routes, {sum(len(v) for v in logs.values())} logged forecasts")
    routes = build_routes(dep, ports, route_set)
    methods = pd.Series([r[5] for r in routes.values()]).value_counts().to_dict()
    print(f"Routes: {len(routes)} port pairs ({methods})")
    rep["routes_method"] = methods
    # one box (around every route) and one period for all departures
    allp = np.vstack([r[0] for r in routes.values() if len(r[0])]) if routes else np.empty((0, 2))
    if not len(allp):
        rep["note"] = "No routes inside the Baltic model area."
        return write(rep, pd.DataFrame(), a.out)
    bbox = (max(BAL_BOX[0], allp[:, 1].min() - 0.3), max(BAL_BOX[1], allp[:, 0].min() - 0.3),
            min(BAL_BOX[2], allp[:, 1].max() + 0.3), min(BAL_BOX[3], allp[:, 0].max() + 0.3))
    t0 = dep["atd_t"].min() - (a.window_h + 3) * 3600
    t1 = dep["atd_t"].max() + (a.window_h + 72) * 3600
    bbox = tuple(round(float(x), 2) for x in bbox)
    print(f"Model fields for box {bbox}:")
    F, used = load_fields(bbox, t0, t1)
    rep["fields"] = used
    if "waves" not in F:
        rep["note"] = "Wave data not available."
        return write(rep, pd.DataFrame(), a.out)
    ev, skipped = evaluate(dep, routes, speeds, mrv, med, F, a.eua, a.window_h, logs)
    rep["period"] = [datetime.fromtimestamp(dep["atd_t"].min(), tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                     datetime.fromtimestamp(dep["atd_t"].max(), tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")]
    rep.update(summarize(ev, skipped, a.eua, a.eua_note))
    return write(rep, ev, a.out)


if __name__ == "__main__":
    raise SystemExit(main())
