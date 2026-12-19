"""
Batimetrix - the "Recommendation" object for the Baltic: a point-in-time log of the best
departure hour on busy Baltic routes, made from the forecasts as they were when issued.

Why it must be logged now: Copernicus Marine erases the previous forecast cycle when a new
one comes in, and ECMWF open data keeps only about four days. A forecast not stored at the
time can never be rebuilt, so "what would Batimetrix have said then?" can only be answered
from this log.

Every run (twice a day, baltic_forecast.yml):
  1. Route set (<out>/routes.json): the busiest Finnish port pairs in the port-call log, ships
     on free (tramp) schedules first, drawn with searoute. Append-only: a route, once added,
     stays, so its log continues; if a route is redrawn it gets a new route_fp.
  2. Forecast fields: Copernicus Baltic waves, currents and sea ice (analysis-forecast
     datasets) and ECMWF IFS 10 m wind (open data, latest complete 00/12 UTC run).
  3. A reference ship (12 kn, 140 m) leaves every hour for 72 h from the next full hour; the
     extra voyage time of each departure hour is computed with the site's model, the same
     way as missed_departures.py (constant engine setting, extra time = extra fuel).
  4. One row per route is written to <out>/<YYYY-MM-DD>/<HHMM>.csv.gz and never changed.
     missed_departures.py reads these rows for "if they had followed us".

Data: E.U. Copernicus Marine Service Information; Contains modified ECMWF IFS open data
(CC BY 4.0); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; EMSA THETIS-MRV.

Usage:  python baltic_forecast_log.py --portcalls aisbranch/portcalls \\
            --mrv reference/mrv_ships.csv.gz --out aisbranch/forecasts
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import signal
import tempfile
from datetime import datetime, timedelta, timezone

import numpy as np

import missed_departures as md
from validate_baltic import Grid, dwt_for_length

HORIZON_H = 72
REF_SPEED = 12.0
REF_LEN = 140.0
MAX_NEW_ROUTES = 20          # routes added per run, at most
MAX_ROUTES = 40              # the route set never grows beyond this
MIN_DEPARTURES = 2           # a port pair must have been sailed at least this often
WIND_MAX_S = 480             # a slow ECMWF server must not hold up the log: then no wind
LATEST = "latest.json"        # the newest log as JSON, overwritten every run: read by the site's bulletin
MOVED_NM = 2.0               # a built-in port position this far from a route's end: redraw the route
# Names for the bulletin (UN/LOCODE). A code not listed here is shown as the code.
PORT_NAMES = {
    "FIHEL": "Helsinki", "FIHKO": "Hanko", "FITKU": "Turku", "FINLI": "Naantali", "FIRAU": "Rauma",
    "FIPOR": "Pori", "FIVAA": "Vaasa", "FIKOK": "Kokkola", "FIOUL": "Oulu", "FIRAA": "Raahe",
    "FIKEM": "Kemi", "FITOR": "Tornio", "FIKTK": "Kotka", "FIHMN": "Hamina", "FIINK": "Inkoo",
    "FIMHQ": "Mariehamn", "FIECK": "Eckero", "FILAN": "Langnas", "FIUKI": "Uusikaupunki",
    "FIPRS": "Pietarsaari", "FIKAS": "Kaskinen", "FISKV": "Skoldvik (Porvoo)",
    "SESTO": "Stockholm", "SEKPS": "Kapellskar", "SEGRH": "Grisslehamn", "SENYN": "Nynashamn",
    "SELLA": "Lulea", "SEUME": "Umea", "SEHLD": "Holmsund (Umea)", "SEHEL": "Helsingborg",
    "SEGOT": "Gothenburg", "SEMMA": "Malmo", "SETRG": "Trelleborg", "SEGVX": "Gavle",
    "SESDL": "Sundsvall", "SESKE": "Skelleftehamn", "SEOXE": "Oxelosund", "SENRK": "Norrkoping",
    "EETLL": "Tallinn", "EEMUG": "Muuga", "DETRV": "Travemunde", "DELBC": "Lubeck",
    "DEROK": "Rostock", "DEKEL": "Kiel", "DEHAM": "Hamburg", "DEBRV": "Bremerhaven",
    "PLGDY": "Gdynia", "PLGDN": "Gdansk", "PLSZZ": "Szczecin", "PLSWI": "Swinoujscie",
    "LVRIX": "Riga", "LVVNT": "Ventspils", "LVLPX": "Liepaja", "LTKLJ": "Klaipeda",
    "DKCPH": "Copenhagen", "DKAAR": "Aarhus", "NLRTM": "Rotterdam", "BEANR": "Antwerp",
}
FIELDS = ["issued_utc", "route", "route_fp", "from", "to", "route_nm", "ref_speed_kn", "ref_len_m",
          "first_dep_utc", "step_h", "extra_pct", "otd_utc", "otd_extra_pct", "now_extra_pct",
          "ice_max", "wind_run", "fields", "model"]


def route_fp(pts):
    p = [[round(float(a), 4), round(float(b), 4)] for a, b in pts]
    return "rt-" + hashlib.sha1(json.dumps(p, separators=(",", ":")).encode()).hexdigest()[:8]


def iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- route set ----------
def update_routes(path, pc_dir, mrv_path, now):
    """Add the busiest new port pairs (tramp first) to the append-only route set."""
    data = {"routes": {}}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    routes = data.setdefault("routes", {})
    for msg in redraw_moved_ports(routes, now):
        print(f"Route redrawn: {msg}")
    dep = md.load_departures(pc_dir, 14, now)
    added = []
    if len(dep) and len(routes) < MAX_ROUTES:
        mrv, _ = md.mrv_lookup(mrv_path)
        stype = dep["imo"].map(lambda x: (mrv.get(int(x)) or {}).get("ship_type", "") if str(x).isdigit() else "")
        dep = dep.assign(tramp=[1 if t and t not in md.LINER_TYPES else 0 for t in stype])
        g = dep.groupby(["port", "next_port"]).agg(n=("tramp", "size"), tramp=("tramp", "sum"))
        g = g[g["n"] >= MIN_DEPARTURES].sort_values(["tramp", "n"], ascending=False)
        cand = [k for k in g.index if f"{k[0]}-{k[1]}" not in routes]
        if cand:
            ports, _ = md.port_positions({p for k in cand for p in k})
            for a, b in cand:
                if len(added) >= MAX_NEW_ROUTES or len(routes) >= MAX_ROUTES:
                    break
                pa, pb = ports.get(a), ports.get(b)
                if pa is None or pb is None or not md.in_box(*pa):
                    continue
                pts, method = md.sea_route(pa, pb)
                mids, dist, hdg, nm, cut = md.prepare_route(pts)
                if nm < md.MIN_ROUTE_NM:
                    continue
                key = f"{a}-{b}"
                routes[key] = {"from": a, "to": b, "pts": [[round(p[0], 5), round(p[1], 5)] for p in pts],
                               "route_fp": route_fp(pts), "method": method, "cut_at_model_edge": cut,
                               "baltic_nm": round(nm, 1), "added_utc": iso(now.timestamp()),
                               "departures_seen": int(g.loc[(a, b), "n"]), "tramp_seen": int(g.loc[(a, b), "tramp"])}
                added.append(key)
    data["updated_utc"] = iso(now.timestamp())
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1)
    return routes, added


def redraw_moved_ports(routes, now):
    """Redraw routes that start or end at a built-in port position that has since been corrected
    (SEHLD was placed at Helsingborg until 19 Dec 2026; it is Holmsund). The redrawn route gets a
    new route_fp, so rows logged on the old drawing are never mixed with the new ones."""
    fixed = []
    for key, r in routes.items():
        a, b = tuple(r["pts"][0]), tuple(r["pts"][-1])
        pa, pb = md.PORT_EXTRA.get(r["from"], a), md.PORT_EXTRA.get(r["to"], b)
        if md.gc_nm(*a, *pa) <= MOVED_NM and md.gc_nm(*b, *pb) <= MOVED_NM:
            continue
        pts, method = md.sea_route(pa, pb)
        mids, dist, hdg, nm, cut = md.prepare_route(pts)
        old = r["route_fp"]
        r.update({"pts": [[round(p[0], 5), round(p[1], 5)] for p in pts], "route_fp": route_fp(pts),
                  "method": method, "cut_at_model_edge": cut, "baltic_nm": round(nm, 1)})
        r.setdefault("replaced", []).append({"route_fp": old, "until_utc": iso(now.timestamp()),
                                             "why": "port position corrected"})
        fixed.append(f"{key} ({old} -> {r['route_fp']}, {nm:.0f} nm)")
    return fixed


def write_latest(rows, routes, out_dir, now, log_path):
    """The newest log as one small JSON file (overwritten every run) for the site's departure
    bulletin. The dated .csv.gz files stay the permanent record."""
    out = {"issued_utc": iso(now.timestamp()), "log_file": os.path.relpath(log_path, out_dir).replace(os.sep, "/"),
           "ref_speed_kn": REF_SPEED, "ref_len_m": REF_LEN, "step_h": 1,
           "sources": "E.U. Copernicus Marine Service Information; Contains modified ECMWF IFS open data "
                      "(CC BY 4.0); route set from port calls: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY",
           "routes": []}
    for r in rows:
        meta = routes.get(r["route"], {})
        out["routes"].append({
            "key": r["route"], "from": r["from"], "to": r["to"],
            "from_name": PORT_NAMES.get(r["from"], r["from"]), "to_name": PORT_NAMES.get(r["to"], r["to"]),
            "route_nm": float(r["route_nm"]), "route_fp": r["route_fp"], "cut_at_model_edge": bool(meta.get("cut_at_model_edge")),
            "first_dep_utc": r["first_dep_utc"], "wind_run": r["wind_run"], "ice_max": float(r["ice_max"]),
            "extra_pct": [float(x) if x else None for x in r["extra_pct"].split(";")],
        })
    path = os.path.join(out_dir, LATEST)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"))
    return path


# ---------- wind forecast ----------
def load_wind_forecast(bbox, t_first, t_last, now):
    """ECMWF IFS 10 m wind for the box as a Grid with the same variable names as the L4 wind."""
    try:
        import fetch_wind as fw
    except Exception as e:  # noqa
        print(f"  wind: fetch_wind not importable ({str(e)[:100]})")
        return None, ""
    first = datetime.fromtimestamp(t_first, tz=timezone.utc)
    last = datetime.fromtimestamp(t_last, tz=timezone.utc)

    def _too_slow(sig, frame):
        raise TimeoutError(f"ECMWF download took over {WIND_MAX_S} s")

    has_alarm = hasattr(signal, "SIGALRM")
    if has_alarm:
        old = signal.signal(signal.SIGALRM, _too_slow)
        signal.alarm(WIND_MAX_S)
    try:
        return _wind_runs(fw, bbox, first, last, now)
    except TimeoutError as e:
        print(f"  wind: {e}; logging without wind")
        return None, ""
    finally:
        if has_alarm:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)


def _wind_runs(fw, bbox, first, last, now):
    for run in fw.candidate_runs(now):
        steps = fw.steps_for(run, first, last)
        if not steps:
            continue
        tmp = tempfile.NamedTemporaryFile(suffix=".grib2", delete=False).name
        try:
            src = fw.download(tmp, run, steps)
            run_t, times, lats, lons, u, v = fw.read_grib(tmp, box=bbox)
            tt = [t.timestamp() for t in times]
            print(f"    ECMWF IFS {run_t:%Y-%m-%d %H}z ({src}): {len(tt)} times, {len(lats)} x {len(lons)} cells")
            return Grid(tt, lats, lons, {"eastward_wind": u, "northward_wind": v}), f"{run_t:%Y-%m-%dT%H}Z"
        except TimeoutError:
            raise                           # the overall time limit: stop trying
        except Exception as e:  # noqa
            print(f"  wind {run:%Y-%m-%d %H}z: {str(e)[:140]}")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return None, ""


def load_forecast_fields(bbox, t0, t1, now, use_wind=True):
    F, used = {}, {}
    for key, ids, variables, depth in (("waves", md.WAV_IDS, ["VHM0", "VMDR"], False),
                                       ("currents", md.PHY_IDS, ["uo", "vo"], True),
                                       ("ice", md.ICE_IDS, ["siconc"], False)):
        ds_id, g = md.load_period(ids, variables, bbox, t0, t1, depth)
        if g is None:
            print(f"  {key}: not available")
        else:
            F[key], used[key] = g, ds_id
    run = ""
    if use_wind:
        g, run = load_wind_forecast(bbox, t0, t1, now)
        if g is not None:
            F["wind"], used["wind"] = g, "ECMWF IFS open data"
    return F, used, run


# ---------- log ----------
def write_log(rows, out_dir, now):
    day_dir = os.path.join(out_dir, now.strftime("%Y-%m-%d"))
    os.makedirs(day_dir, exist_ok=True)
    path = os.path.join(day_dir, now.strftime("%H%M") + ".csv.gz")
    k = 1
    while os.path.exists(path):
        path = os.path.join(day_dir, now.strftime("%H%M") + f"_{k}.csv.gz")
        k += 1
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    with open(path, "wb") as f:
        f.write(gzip.compress(buf.getvalue().encode("utf-8"), mtime=0))
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--portcalls", default="aisbranch/portcalls")
    ap.add_argument("--mrv", default="reference/mrv_ships.csv.gz")
    ap.add_argument("--out", default="aisbranch/forecasts")
    ap.add_argument("--no-wind", action="store_true")
    ap.add_argument("--now", default="", help="testing only: pretend it is this UTC time")
    a = ap.parse_args()
    now = (datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now else datetime.now(timezone.utc))
    routes, added = update_routes(os.path.join(a.out, "routes.json"), a.portcalls, a.mrv, now)
    print(f"Route set: {len(routes)} routes ({len(added)} new: {' '.join(added)})")
    if not routes:
        print("No routes yet (the port-call log needs a few days).")
        return 0
    prepared = {k: md.prepare_route([tuple(p) for p in r["pts"]]) for k, r in routes.items()}
    allp = np.vstack([p[0] for p in prepared.values() if len(p[0])])
    bbox = tuple(round(float(x), 2) for x in (max(md.BAL_BOX[0], allp[:, 1].min() - 0.3), max(md.BAL_BOX[1], allp[:, 0].min() - 0.3),
                                               min(md.BAL_BOX[2], allp[:, 1].max() + 0.3), min(md.BAL_BOX[3], allp[:, 0].max() + 0.3)))
    first = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp()
    t0, t1 = first - 3 * 3600, first + (HORIZON_H + 60) * 3600
    print(f"Forecast fields for box {bbox}:")
    F, used, wind_run = load_forecast_fields(bbox, t0, t1, now, not a.no_wind)
    if "waves" not in F:
        print("SKIP: wave forecast not available")
        return 0
    t0s = first + np.arange(HORIZON_H + 1) * 3600.0
    dwt = float(dwt_for_length(REF_LEN))
    rows, issued = [], iso(now.timestamp())
    for key, r in sorted(routes.items()):
        mids, dist, hdg, nm, cut = prepared[key]
        if nm < md.MIN_ROUTE_NM:
            continue
        hours, cover, wcover, ice = md.sail(mids, dist, hdg, t0s, REF_SPEED, dwt, F)
        calm = nm / REF_SPEED
        extra = np.where(cover >= md.MIN_COVER, 100.0 * (hours / calm - 1.0), np.nan)
        if not np.isfinite(extra).any():
            continue
        j = int(np.nanargmin(extra))
        rows.append({
            "issued_utc": issued, "route": key, "route_fp": r["route_fp"], "from": r["from"], "to": r["to"],
            "route_nm": round(nm, 1), "ref_speed_kn": REF_SPEED, "ref_len_m": REF_LEN,
            "first_dep_utc": iso(first), "step_h": 1,
            "extra_pct": ";".join("" if not np.isfinite(x) else f"{x:.2f}" for x in extra),
            "otd_utc": iso(t0s[j]), "otd_extra_pct": round(float(extra[j]), 2),
            "now_extra_pct": round(float(extra[0]), 2) if np.isfinite(extra[0]) else "",
            "ice_max": round(float(np.nanmax(ice)), 2), "wind_run": wind_run,
            "fields": " ".join(f"{k}={v}" for k, v in sorted(used.items())), "model": "wave_model.py",
        })
    if not rows:
        print("SKIP: no route had forecast data")
        return 0
    path = write_log(rows, a.out, now)
    print(f"Bulletin feed -> {write_latest(rows, routes, a.out, now, path)}")
    gains = [float(r["now_extra_pct"]) - r["otd_extra_pct"] for r in rows if r["now_extra_pct"] != ""]
    print(f"Logged {len(rows)} routes -> {path}")
    if gains:
        print(f"  leaving at the OTD instead of the next hour: median gain {np.median(gains):.2f} points, "
              f"largest {max(gains):.2f} points")
    for r in sorted(rows, key=lambda r: -(float(r["now_extra_pct"] or 0) - r["otd_extra_pct"]))[:5]:
        nxt = "n/a" if r["now_extra_pct"] == "" else f"{float(r['now_extra_pct']):+.2f}%"
        print(f"  {r['route']}: next hour {nxt}, OTD {r['otd_utc'][5:16]} {r['otd_extra_pct']:+.2f}%")
    print("Sources: E.U. Copernicus Marine Service Information; Contains modified ECMWF IFS open data (CC BY 4.0)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
