"""
Batimetrix - download the Copernicus Black Sea wave forecast for the site's
Black Sea routes and write waves_blacksea.json (read by the Route Check panel).

Data: Copernicus Marine Service, Black Sea Waves Analysis and Forecast
(BLKSEA_ANALYSISFORECAST_WAV_007_003), ~2.5 km, hourly, 10-day forecast.
Variables: VHM0 (significant wave height, m), VMDR (mean direction waves come from, deg).
Attribution: "Generated using E.U. Copernicus Marine Service Information".

Usage (inside venv, after `copernicusmarine login`):
    python fetch_waves.py
    python fetch_waves.py --days 5 --step-nm 10
Local tool only: do not add copernicusmarine to requirements.txt.
"""
import argparse
import ast
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone

import numpy as np

DATASET_IDS = ["cmems_mod_blk_wav_anfc_2.5km_PT1H-i"]
CUR_DATASET_IDS = ["cmems_mod_blk_phy-cur_anfc_2.5km_P1D-m"]   # daily surface currents (forecast)
DOMAIN = (27.25, 40.5, 42.0, 47.33)   # lon0, lat0, lon1, lat1 of the wave model
OUT = "waves_blacksea.json"
R_NM = 3440.065
SEARCH_CELLS = 8                       # look this far for a sea cell near a coastal point


# ---------- routes from app2.py ----------
def _balanced(src, i):
    depth, q = 0, None
    j = i
    while j < len(src):
        c = src[j]
        if q:
            if c == "\\":
                j += 2
                continue
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise ValueError("unbalanced ROUTES")


def routes_from_app2(path="app2.py"):
    src = open(path, encoding="utf-8").read()
    m = re.search(r"^ROUTES\s*=\s*\{", src, re.M)
    if not m:
        raise SystemExit("ROUTES not found in app2.py")
    try:
        return ast.literal_eval(_balanced(src, m.end() - 1))
    except (ValueError, SyntaxError):
        sys.path.insert(0, ".")
        import app2  # slow fallback: loads the whole site
        return app2.ROUTES


def waypoints(route):
    wps = route.get("waypoints", []) if isinstance(route, dict) else route
    return [(float(w["lat"]), float(w["lon"])) for w in wps]


def in_domain(lat, lon):
    x0, y0, x1, y1 = DOMAIN
    return x0 <= lon <= x1 and y0 <= lat <= y1


def haversine_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_NM * math.asin(min(1.0, math.sqrt(a)))


def sample_route(wps, step_nm):
    pts = [wps[0]]
    for (la1, lo1), (la2, lo2) in zip(wps[:-1], wps[1:]):
        d = haversine_nm(la1, lo1, la2, lo2)
        n = max(1, int(math.ceil(d / step_nm)))
        for i in range(1, n + 1):
            f = i / n
            pts.append((la1 + f * (la2 - la1), lo1 + f * (lo2 - lo1)))
    return pts


def black_sea_routes(routes):
    out = {}
    for key, r in routes.items():
        wps = waypoints(r)
        if len(wps) >= 2 and sum(in_domain(a, b) for a, b in wps) >= 0.9 * len(wps):
            out[key] = wps
    return out


# ---------- grid -> route points (pure numpy, testable) ----------
def nearest_sea_index(lats, lons, valid, lat, lon):
    """Index (i, j) of the nearest grid cell that has data (valid[i, j])."""
    i0 = int(np.argmin(np.abs(lats - lat)))
    j0 = int(np.argmin(np.abs(lons - lon)))
    if valid[i0, j0]:
        return i0, j0
    best, best_d = None, None
    for di in range(-SEARCH_CELLS, SEARCH_CELLS + 1):
        for dj in range(-SEARCH_CELLS, SEARCH_CELLS + 1):
            i, j = i0 + di, j0 + dj
            if 0 <= i < len(lats) and 0 <= j < len(lons) and valid[i, j]:
                d = di * di + dj * dj
                if best_d is None or d < best_d:
                    best, best_d = (i, j), d
    return best


def extract(pts, lats, lons, hs, wdir):
    """hs, wdir: arrays [time, lat, lon]. Returns per-time lists for each point."""
    valid = np.isfinite(hs).any(axis=0)
    idx = [nearest_sea_index(lats, lons, valid, la, lo) for la, lo in pts]
    hs_out, dir_out = [], []
    for k in range(hs.shape[0]):
        row_h, row_d = [], []
        for ij in idx:
            if ij is None:
                row_h.append(None)
                row_d.append(None)
                continue
            h = hs[k, ij[0], ij[1]]
            d = wdir[k, ij[0], ij[1]]
            row_h.append(int(round(float(h) * 10)) if np.isfinite(h) else None)
            row_d.append(int(round(float(d))) % 360 if np.isfinite(d) else None)
        hs_out.append(row_h)
        dir_out.append(row_d)
    missing = sum(1 for ij in idx if ij is None)
    return hs_out, dir_out, missing


# ---------- Copernicus ----------
def open_waves(bbox, start, end, dataset_id=None):
    import copernicusmarine
    last_err = None
    for ds_id in ([dataset_id] if dataset_id else DATASET_IDS):
        try:
            ds = copernicusmarine.open_dataset(
                dataset_id=ds_id, variables=["VHM0", "VMDR"],
                minimum_longitude=bbox[0], maximum_longitude=bbox[2],
                minimum_latitude=bbox[1], maximum_latitude=bbox[3],
                start_datetime=start.strftime("%Y-%m-%dT%H:%M:%S"),
                end_datetime=end.strftime("%Y-%m-%dT%H:%M:%S"),
            )
            return ds_id, ds
        except Exception as e:  # noqa
            last_err = e
            print(f"  {ds_id}: {str(e)[:160]}")
    raise SystemExit(f"Wave dataset could not be opened: {last_err}")


def extract_cur(pts, lats, lons, u, v):
    """u, v: arrays [time, lat, lon] in m/s. Returns per-time lists of cm/s ints for each point."""
    valid = np.isfinite(u).any(axis=0)
    idx = [nearest_sea_index(lats, lons, valid, la, lo) for la, lo in pts]
    u_out, v_out = [], []
    for k in range(u.shape[0]):
        ru, rv = [], []
        for ij in idx:
            a = u[k, ij[0], ij[1]] if ij else np.nan
            b = v[k, ij[0], ij[1]] if ij else np.nan
            ok = bool(np.isfinite(a) and np.isfinite(b))
            ru.append(int(round(float(a) * 100)) if ok else None)
            rv.append(int(round(float(b) * 100)) if ok else None)
        u_out.append(ru)
        v_out.append(rv)
    missing = sum(1 for ij in idx if ij is None)
    return u_out, v_out, missing


def open_currents(bbox, start, end):
    """Daily surface currents for the forecast window, or (None, None) if unavailable."""
    import copernicusmarine
    for ds_id in CUR_DATASET_IDS:
        try:
            ds = copernicusmarine.open_dataset(
                dataset_id=ds_id, variables=["uo", "vo"],
                minimum_longitude=bbox[0], maximum_longitude=bbox[2],
                minimum_latitude=bbox[1], maximum_latitude=bbox[3],
                minimum_depth=0, maximum_depth=3,
                start_datetime=(start - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"),
                end_datetime=(end + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            )
            return ds_id, ds
        except Exception as e:  # noqa
            print(f"  akinti {ds_id}: {str(e)[:160]}")
    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--step-nm", type=float, default=10.0)
    ap.add_argument("--hours", type=int, default=3, help="time step kept (hours)")
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    routes = black_sea_routes(routes_from_app2())
    if not routes:
        raise SystemExit("No Black Sea routes found in app2.py")
    print("Karadeniz rotalari:", ", ".join(routes))

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=now.hour % a.hours)
    end = start + timedelta(days=a.days)
    out = {"generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "source": "E.U. Copernicus Marine Service Information - BLKSEA_ANALYSISFORECAST_WAV_007_003, BLKSEA_ANALYSISFORECAST_PHY_007_001",
           "cur_dataset_id": None,
           "dataset_id": None, "step_hours": a.hours, "routes": {}}

    for key, wps in routes.items():
        pts = sample_route(wps, a.step_nm)
        la = [p[0] for p in pts]
        lo = [p[1] for p in pts]
        bbox = (max(DOMAIN[0], min(lo) - 0.3), max(DOMAIN[1], min(la) - 0.3),
                min(DOMAIN[2], max(lo) + 0.3), min(DOMAIN[3], max(la) + 0.3))
        print(f"\n{key}: {len(pts)} nokta, indiriliyor...")
        ds_id, ds = open_waves(bbox, start, end, a.dataset)
        out["dataset_id"] = ds_id
        ds = ds.load()
        tvals = ds["time"].values
        keep = [i for i, t in enumerate(tvals) if (int(str(t)[11:13]) % a.hours) == 0]
        ds = ds.isel(time=keep)
        lats = ds["latitude"].values
        lons = ds["longitude"].values
        hs = ds["VHM0"].transpose("time", "latitude", "longitude").values
        wd = ds["VMDR"].transpose("time", "latitude", "longitude").values
        hs_l, dir_l, missing = extract(pts, lats, lons, hs, wd)
        times = [str(t)[:19] + "Z" for t in ds["time"].values]
        out["routes"][key] = {"pts": [[round(p[0], 4), round(p[1], 4)] for p in pts],
                              "times": times, "hs": hs_l, "dir": dir_l}
        flat = [h for row in hs_l for h in row if h is not None]
        mx = max(flat) / 10 if flat else None
        print(f"  {len(times)} zaman adimi ({times[0]} -> {times[-1]}), en yuksek dalga {mx} m, "
              f"veri olmayan nokta: {missing}")
        cid, cds = open_currents(bbox, start, end)
        if cds is not None:
            cds = cds.load()
            if "depth" in cds.dims:
                cds = cds.isel(depth=0)
            uu = cds["uo"].transpose("time", "latitude", "longitude").values
            vv = cds["vo"].transpose("time", "latitude", "longitude").values
            u_l, v_l, miss_c = extract_cur(pts, cds["latitude"].values, cds["longitude"].values, uu, vv)
            out["cur_dataset_id"] = cid
            r = out["routes"][key]
            r["cur_times"] = [str(t)[:19] + "Z" for t in cds["time"].values]
            r["u"], r["v"] = u_l, v_l
            spd = [((a * a + b * b) ** 0.5) / 100 * 1.943844 for ru, rv in zip(u_l, v_l)
                   for a, b in zip(ru, rv) if a is not None and b is not None]
            print(f"  akinti: {len(r['cur_times'])} gun, en hizli {max(spd) if spd else 0:.2f} kn, "
                  f"veri olmayan nokta: {miss_c}")
        else:
            print("  akinti tahmini alinamadi; bu rota sadece dalgayla hesaplanir.")

    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"\nKaydedildi: {a.out}")
    print("Kaynak: E.U. Copernicus Marine Service Information")


if __name__ == "__main__":
    main()
