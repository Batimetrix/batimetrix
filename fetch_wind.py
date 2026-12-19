"""
Batimetrix - add ECMWF 10 m wind to waves_blacksea.json (run after fetch_waves.py).

Data: ECMWF IFS open data (real-time forecast, 0.25 deg), parameters 10u / 10v.
Licence: CC BY 4.0. Attribution: "Contains modified ECMWF IFS open data (CC BY 4.0)".
Uses the latest 00 or 12 UTC run that is complete (steps 0-144 h every 3 h, then every 6 h).

Fail-safe: if anything goes wrong (download, GRIB reading, ...) the forecast file is left
exactly as it was and the script exits 0, so the site keeps working with waves and currents.

Usage:
    python fetch_wind.py                         # download and add wind
    python fetch_wind.py --grib wind.grib2       # use an already downloaded GRIB file
Needs: numpy, eccodes, ecmwf-opendata (installed by the GitHub workflow, not requirements.txt).
"""
import argparse
import json
import math
import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np

IN = "waves_blacksea.json"
BOX = (26.5, 40.0, 42.5, 48.0)          # lon0, lat0, lon1, lat1 (Black Sea with margin)
ALL_STEPS = list(range(0, 145, 3)) + list(range(150, 241, 6))
TAIL_H = 48                              # wind kept this long after the last wave time
# Mirrors first: on 18-19 Dec 2026 ECMWF's own server kept GitHub runners waiting for
# 8-12+ minutes, so each source now gets at most SOURCE_MAX_S seconds.
SOURCES = ("azure", "aws", "ecmwf")
SOURCE_MAX_S = 150


class SourceTimeout(Exception):
    pass


def _limited(seconds, fn):
    """Run fn() for at most `seconds` (Linux; elsewhere without a limit). If an outer alarm
    (e.g. baltic_forecast_log.py's overall limit) would fire first, that one is kept."""
    if not hasattr(signal, "SIGALRM"):
        return fn()
    prev_handler = signal.getsignal(signal.SIGALRM)
    prev_left = signal.alarm(0)
    t0 = time.monotonic()
    use_outer = bool(prev_left) and prev_left <= seconds

    def _handler(sig, frame):
        if use_outer and callable(prev_handler):
            prev_handler(sig, frame)
        raise SourceTimeout(f"no complete answer in {seconds} s")

    signal.signal(signal.SIGALRM, _handler)
    signal.alarm(int(prev_left) if use_outer else int(seconds))
    try:
        return fn()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
        if prev_left and not use_outer:
            signal.alarm(max(1, int(round(prev_left - (time.monotonic() - t0)))))
ATTR = "Contains modified ECMWF IFS open data (CC BY 4.0)"


def _epoch(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- which run, which steps ----------
def candidate_runs(now):
    """00/12 UTC runs, newest first, old enough to be fully published (about 8 h)."""
    out = []
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for back in range(0, 3):
        for hh in (12, 0):
            run = day - timedelta(days=back) + timedelta(hours=hh)
            if run <= now - timedelta(hours=8):
                out.append(run)
    return out


def steps_for(run, t_first, t_last):
    """Forecast steps (h) of this run that cover [t_first - 6 h, t_last + TAIL_H]."""
    lo = (t_first - run).total_seconds() / 3600 - 6
    hi = (t_last - run).total_seconds() / 3600 + TAIL_H
    return [s for s in ALL_STEPS if lo <= s <= hi]


def download(target, run, steps):
    from ecmwf.opendata import Client
    last = None
    for src in SOURCES:
        try:
            _limited(SOURCE_MAX_S, lambda: Client(source=src).retrieve(
                date=run.strftime("%Y%m%d"), time=run.hour, stream="oper", type="fc", levtype="sfc",
                step=steps, param=["10u", "10v"], target=target))
            return src
        except TimeoutError:
            raise                       # a caller's overall time limit
        except Exception as e:  # noqa
            last = e
            print(f"  {src} {run:%Y-%m-%d %H}z: {str(e)[:140]}")
    raise RuntimeError(last)


# ---------- GRIB -> box arrays ----------
def grid_axes(ni, nj, lat0, lon0, di, dj, j_pos, i_neg):
    lats = lat0 + (dj if j_pos else -dj) * np.arange(nj)
    lons = lon0 + (-di if i_neg else di) * np.arange(ni)
    lons = (lons + 180.0) % 360.0 - 180.0
    return lats, lons


def read_grib(path, box=BOX):
    """Returns (run, times[list of datetime], lats, lons, u[t, y, x], v[t, y, x]) cropped to box."""
    import eccodes
    fields = {}
    lats = lons = ii = jj = run = None
    with open(path, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                name = eccodes.codes_get(gid, "shortName")
                if name not in ("10u", "10v"):
                    continue
                vd = int(eccodes.codes_get(gid, "validityDate"))
                vt = int(eccodes.codes_get(gid, "validityTime"))
                when = datetime(vd // 10000, vd // 100 % 100, vd % 100, vt // 100, vt % 100,
                                tzinfo=timezone.utc)
                if run is None:
                    dd, dt = int(eccodes.codes_get(gid, "dataDate")), int(eccodes.codes_get(gid, "dataTime"))
                    run = datetime(dd // 10000, dd // 100 % 100, dd % 100, dt // 100, dt % 100,
                                   tzinfo=timezone.utc)
                if lats is None:
                    ni, nj = int(eccodes.codes_get(gid, "Ni")), int(eccodes.codes_get(gid, "Nj"))
                    la, lo = grid_axes(
                        ni, nj,
                        float(eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")),
                        float(eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")),
                        float(eccodes.codes_get(gid, "iDirectionIncrementInDegrees")),
                        float(eccodes.codes_get(gid, "jDirectionIncrementInDegrees")),
                        int(eccodes.codes_get(gid, "jScansPositively")),
                        int(eccodes.codes_get(gid, "iScansNegatively")))
                    ii = np.where((la >= box[1]) & (la <= box[3]))[0]
                    jj = np.where((lo >= box[0]) & (lo <= box[2]))[0]
                    if not len(ii) or not len(jj):
                        raise ValueError("box outside the GRIB grid")
                    lats, lons, shape = la[ii], lo[jj], (nj, ni)
                vals = np.asarray(eccodes.codes_get_array(gid, "values"), dtype=float)
                if int(eccodes.codes_get(gid, "bitmapPresent")):
                    vals[vals == float(eccodes.codes_get(gid, "missingValue"))] = np.nan
                fields.setdefault(when, {})[name] = vals.reshape(shape)[np.ix_(ii, jj)]
            finally:
                eccodes.codes_release(gid)
    times = sorted(t for t, d in fields.items() if "10u" in d and "10v" in d)
    if not times:
        raise ValueError("no 10u/10v pairs in the GRIB file")
    u = np.stack([fields[t]["10u"] for t in times])
    v = np.stack([fields[t]["10v"] for t in times])
    return run, times, lats, lons, u, v


# ---------- box arrays -> route points ----------
def extract_wind(pts, lats, lons, u, v):
    """u, v: [time, lat, lon] m/s. Returns per-time lists of 0.1 m/s ints for each point."""
    idx = [(int(np.argmin(np.abs(lats - la))), int(np.argmin(np.abs(lons - lo)))) for la, lo in pts]
    u_out, v_out = [], []
    for k in range(u.shape[0]):
        ru, rv = [], []
        for i, j in idx:
            a, b = u[k, i, j], v[k, i, j]
            ok = bool(np.isfinite(a) and np.isfinite(b))
            ru.append(int(round(float(a) * 10)) if ok else None)
            rv.append(int(round(float(b) * 10)) if ok else None)
        u_out.append(ru)
        v_out.append(rv)
    return u_out, v_out


def add_wind(data, times, lats, lons, u, v, run):
    """Adds wind_times / wu / wv to every route of the forecast dict. Returns max wind (m/s)."""
    t_ep = np.array([t.timestamp() for t in times])
    top = 0.0
    for key, r in data["routes"].items():
        if not r.get("times"):
            continue
        t0, t1 = _epoch(r["times"][0]) - 6 * 3600, _epoch(r["times"][-1]) + TAIL_H * 3600
        keep = np.where((t_ep >= t0) & (t_ep <= t1))[0]
        if not len(keep):
            continue
        wu, wv = extract_wind(r["pts"], lats, lons, u[keep], v[keep])
        r["wind_times"] = [_iso(times[k]) for k in keep]
        r["wu"], r["wv"] = wu, wv
        spd = [math.hypot(a, b) / 10 for ra, rb in zip(wu, wv) for a, b in zip(ra, rb)
               if a is not None and b is not None]
        mx = max(spd) if spd else 0.0
        top = max(top, mx)
        print(f"  {key}: {len(keep)} zaman, en guclu ruzgar {mx:.1f} m/s ({mx * 1.943844:.0f} kn)")
    data["wind_run"] = _iso(run) if run else None
    data["wind_source"] = ATTR
    src = data.get("source") or ""
    if "ECMWF" not in src:
        data["source"] = (src + "; " if src else "") + ATTR
    return top


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="path", default=IN)
    ap.add_argument("--grib", default=None, help="use this GRIB file instead of downloading")
    a = ap.parse_args()
    try:
        data = json.load(open(a.path, encoding="utf-8"))
        all_t = [_epoch(t) for r in data["routes"].values() for t in (r.get("times") or [])]
        if not all_t:
            raise ValueError("no forecast times in " + a.path)
        t_first = datetime.fromtimestamp(min(all_t), tz=timezone.utc)
        t_last = datetime.fromtimestamp(max(all_t), tz=timezone.utc)
        run, grib = None, a.grib
        if grib is None:
            grib = "wind_ecmwf.grib2"
            for cand in candidate_runs(datetime.now(timezone.utc)):
                steps = steps_for(cand, t_first, t_last)
                if not steps or steps[-1] < (t_last - cand).total_seconds() / 3600:
                    continue     # this run does not reach the end of the wave forecast
                print(f"ECMWF {cand:%Y-%m-%d %H}z, {len(steps)} adim indiriliyor...")
                try:
                    src = download(grib, cand, steps)
                    print(f"  indirildi ({src}), {os.path.getsize(grib) / 1e6:.0f} MB")
                    break
                except Exception:  # noqa
                    continue
            else:
                raise RuntimeError("no ECMWF run could be downloaded")
        run, times, lats, lons, u, v = read_grib(grib)
        print(f"GRIB: {len(times)} zaman, {times[0]:%Y-%m-%d %H}z -> {times[-1]:%Y-%m-%d %H}z, "
              f"kutu {len(lats)}x{len(lons)}")
        top = add_wind(data, times, lats, lons, u, v, run)
        if top <= 0:
            raise ValueError("wind values look empty")
        tmp = a.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, a.path)
        if a.grib is None and os.path.exists(grib):
            os.remove(grib)
        print(f"Ruzgar eklendi: {a.path}  ({ATTR})")
    except Exception as e:  # noqa
        print(f"Ruzgar eklenemedi, tahmin dosyasi degismedi: {str(e)[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
