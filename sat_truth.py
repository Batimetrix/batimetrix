"""
Tirion - Black Sea wave forecasts checked against what satellites measured.

Until now Tirion's wave forecasts were scored against the Copernicus analysis: the same model a few
days later (a "model world"). This script scores them against measurements: the significant wave
height that radar altimeters measure along their ground tracks (Copernicus Marine
WAVE_GLO_PHY_SWH_L3_NRT_014_001, filtered VAVH, delivered about 3 hours after the pass; missions
Sentinel-3A/3B, Sentinel-6A, Jason-3, SARAL/AltiKa, CryoSat-2, HY-2B/2C, CFOSAT, SWOT nadir).

Collocation: the measurements of one pass (one mission, gaps under PASS_GAP_S) within RADIUS_KM of a
route point of the Black Sea bulletin (waves_blacksea.json); at least MIN_N of them; their median is
the measured value at their median time and place. A pass counts once per place: the closest point on
each route, and of nearby points on different routes (closer than SAME_PLACE_KM) only one. Route points within END_KM of either end of their
route are left out: those are port approaches, where altimeters are least accurate near the coast and
a point forecast does not stand for the water around it.

Forecast: every version of waves_blacksea.json in main's history (each commit is what was issued; from
2 January 2027 each is also sealed, seal.py) whose generated_utc is before the pass and whose times
cover it. Hs (stored in decimetres) is interpolated linearly in time at that route point. Lead is the
pass time minus generated_utc.

Scores, by lead (0-24, 24-48, 48-72, 72-120 h): number of matchups, bias (forecast minus measured),
RMSE, scatter index (RMSE / mean measured), and for Hs >= 2 m and >= 3 m: hits, misses, false alarms
and correct rejections. A systematic bias is reported, never applied: no forecast changes because of
this check.

Outputs (sat-data branch):
  passes.jsonl    one line per collocation (the measured value), deduplicated
  matchups.jsonl  one line per collocation and forecast version
  latest.json     scores over the last 30 days and over the whole record (schema tirion.sat-check/1)

Usage:  python sat_truth.py --out satbranch [--hours 36] [--obs obs.json]
Needs copernicusmarine and the Copernicus secrets (the workflow), and main's history (fetch-depth 0).
--obs reads measurements from a JSON file instead (tests): [{"t": iso, "lat", "lon", "hs", "mission"}].

Attribution: Generated using E.U. Copernicus Marine Service Information.
"""
import argparse
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

SCHEMA = "tirion.sat-check/1"
PRODUCT = "WAVE_GLO_PHY_SWH_L3_NRT_014_001"
DATASET = "cmems_obs-wave_glo_phy-swh_nrt_{m}-l3_PT1S"
MISSIONS = {"s3a": "Sentinel-3A", "s3b": "Sentinel-3B", "s6a": "Sentinel-6A", "j3": "Jason-3", "al": "SARAL/AltiKa",
            "c2": "CryoSat-2", "h2b": "HY-2B", "h2c": "HY-2C", "cfo": "CFOSAT", "swon": "SWOT nadir"}
BOX = (27.0, 42.0, 40.6, 47.0)          # lon min, lon max, lat min, lat max: the Black Sea
FORECAST_FILE = "waves_blacksea.json"
RADIUS_KM = 15.0
MIN_N = 3
PASS_GAP_S = 60
END_KM = 30.0
SAME_PLACE_KM = 40.0          # points of different routes this close stand for the same water
MAX_LEAD_H = 120
LEADS = [("0-24", 0, 24), ("24-48", 24, 48), ("48-72", 48, 72), ("72-120", 72, 120)]
THRESHOLDS = (2.0, 3.0)
WINDOW_D = 30
MIN_FOR_VERDICT = 30                    # matchups in the 0-48 h leads before a verdict is written
ATTR = "Generated using E.U. Copernicus Marine Service Information"


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def p(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def km(lat1, lon1, lat2, lon2):
    r = 6371.0
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def median(xs):
    s = sorted(xs)
    n = len(s)
    return None if not n else (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2)


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip()[:200])
    return r.stdout


# ---------- measurements ----------

def _rows_from_frame(df, mission):
    cols = {str(c).lower(): c for c in df.columns}
    need = ("time", "latitude", "longitude")
    if not all(k in cols for k in need) and hasattr(df, "reset_index"):
        df = df.reset_index()                              # time (and position) may come as the index
        cols = {str(c).lower(): c for c in df.columns}
    if not all(k in cols for k in need):
        raise ValueError(f"columns {list(df.columns)[:8]}")
    if "vavh" in cols:
        val = cols["vavh"]
    elif "value" in cols and "variable" in cols:       # long format (sparse datasets)
        df = df[df[cols["variable"]].astype(str).str.upper() == "VAVH"]
        val = cols["value"]
    else:
        raise ValueError(f"no VAVH in {list(df.columns)[:8]}")
    out = []
    for t, la, lo, v in zip(df[cols["time"]], df[cols["latitude"]], df[cols["longitude"]], df[val]):
        try:
            v, la, lo = float(v), float(la), float(lo)
        except (TypeError, ValueError):
            continue
        if not (v == v) or v < 0 or v > 20:                # NaN or impossible
            continue
        lo = lo - 360 if lo > 180 else lo
        if not (BOX[0] <= lo <= BOX[1] and BOX[2] <= la <= BOX[3]):
            continue
        ts = t.to_pydatetime() if hasattr(t, "to_pydatetime") else t
        if isinstance(ts, str):
            ts = p(ts)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        out.append({"t": iso(ts), "lat": round(la, 4), "lon": round(lo, 4), "hs": round(v, 3), "mission": mission})
    return out


def fetch_obs(start, end, log):
    """Along-track VAVH over the Black Sea between start and end, every mission. The access route the
    toolbox accepts is recorded, so a change on Copernicus's side shows in the log and in latest.json."""
    import copernicusmarine as cm
    rows, access = [], {}
    box = dict(minimum_longitude=BOX[0], maximum_longitude=BOX[1], minimum_latitude=BOX[2], maximum_latitude=BOX[3])
    when = dict(start_datetime=iso(start), end_datetime=iso(end))
    for m in MISSIONS:
        ds_id, got, tried = DATASET.format(m=m), None, []
        for how in ("read_dataframe", "open_dataset_box", "open_dataset_time"):
            try:
                if how == "read_dataframe":
                    df = cm.read_dataframe(dataset_id=ds_id, variables=["VAVH"], **box, **when)
                elif how == "open_dataset_box":
                    df = cm.open_dataset(dataset_id=ds_id, variables=["VAVH"], **box, **when).to_dataframe().reset_index()
                else:
                    df = cm.open_dataset(dataset_id=ds_id, variables=["VAVH"], **when).to_dataframe().reset_index()
                got = _rows_from_frame(df, m)
                access[m] = {"how": how, "rows": len(got)}
                break
            except Exception as e:  # noqa: try the next access route
                tried.append(f"{how}: {type(e).__name__}: {str(e)[:100]}")
        if got is None:
            access[m] = {"how": None, "errors": tried}
            log(f"  {m}: not read ({'; '.join(tried)[:300]})")
        else:
            log(f"  {m}: {len(got)} measurements over the Black Sea ({access[m]['how']})")
            rows += got
    return rows, access


# ---------- forecasts ----------

def forecast_versions(since, log):
    """(commit, generated_utc, data) for every version of the Black Sea forecast issued since `since`."""
    out = []
    try:
        lines = git("log", "--format=%H", f"--since={iso(since)}", "origin/main", "--", FORECAST_FILE).decode().split()
    except RuntimeError as e:
        log(f"history not read: {e}")
        return out
    for c in lines:
        try:
            d = json.loads(git("show", f"{c}:{FORECAST_FILE}"))
            out.append((c, p(d["generated_utc"]), d))
        except (RuntimeError, ValueError, KeyError):
            continue
    return out


def route_points(routes):
    """(route, index, lat, lon) of the route points away from the ends of their route."""
    pts = []
    for name, r in routes.items():
        pp = r.get("pts") or []
        cum = [0.0]
        for a, b in zip(pp, pp[1:]):
            cum.append(cum[-1] + km(a[0], a[1], b[0], b[1]))
        total = cum[-1] if cum else 0
        for i, (la, lo) in enumerate(pp):
            if cum[i] >= END_KM and total - cum[i] >= END_KM:
                pts.append((name, i, la, lo))
    return pts


def forecast_at(data, route, idx, t, at=None):
    """Hs in metres at route point idx of route, linearly interpolated at time t; None if not covered,
    or if that version's point idx is not the same place (within 1 km of `at`)."""
    r = (data.get("routes") or {}).get(route) or {}
    times, hs, pp = r.get("times") or [], r.get("hs") or [], r.get("pts") or []
    if not times or len(hs) != len(times) or idx >= len(pp):
        return None
    if at is not None and km(pp[idx][0], pp[idx][1], at[0], at[1]) > 1.0:
        return None
    ts = [p(x) for x in times]
    for k in range(len(ts) - 1):
        if ts[k] <= t <= ts[k + 1]:
            a, b = hs[k][idx] if idx < len(hs[k]) else None, hs[k + 1][idx] if idx < len(hs[k + 1]) else None
            if a is None or b is None:
                return None
            w = (t - ts[k]).total_seconds() / max(1.0, (ts[k + 1] - ts[k]).total_seconds())
            return round((a + w * (b - a)) / 10.0, 3)
    return None


# ---------- collocation and scores ----------

def passes_of(rows):
    """Split measurements into passes: one mission, consecutive measurements under PASS_GAP_S apart."""
    out = []
    for m in sorted({r["mission"] for r in rows}):
        rs = sorted((r for r in rows if r["mission"] == m), key=lambda r: r["t"])
        cur = []
        for r in rs:
            if cur and (p(r["t"]) - p(cur[-1]["t"])).total_seconds() > PASS_GAP_S:
                out.append(cur)
                cur = []
            cur.append(r)
        if cur:
            out.append(cur)
    return out


def collocate(rows, pts):
    """One collocation per pass and place: within a pass, the route point closest to the measurements
    on each route, and of points from different routes closer than SAME_PLACE_KM only the first, so
    one pass is never counted twice for the same water."""
    found = []
    for ps in passes_of(rows):
        cands = []
        for route, idx, la, lo in pts:
            near = [r for r in ps if km(la, lo, r["lat"], r["lon"]) <= RADIUS_KM]
            if len(near) < MIN_N:
                continue
            mlat, mlon = median([r["lat"] for r in near]), median([r["lon"] for r in near])
            cands.append((km(la, lo, mlat, mlon), route, idx, la, lo, near, mlat, mlon))
        best = {}
        for c in sorted(cands, key=lambda c: c[0]):
            best.setdefault(c[1], c)                       # the closest point on each route
        kept = []
        for c in sorted(best.values(), key=lambda c: (c[0], c[1])):
            if any(km(c[3], c[4], k[3], k[4]) < SAME_PLACE_KM for k in kept):
                continue
            kept.append(c)
        for _, route, idx, la, lo, near, mlat, mlon in kept:
            tmid = median([p(r["t"]).timestamp() for r in near])
            found.append({"route": route, "pt": idx, "pt_lat": la, "pt_lon": lo,
                          "t": iso(datetime.fromtimestamp(tmid, timezone.utc)), "lat": round(mlat, 4), "lon": round(mlon, 4),
                          "hs": round(median([r["hs"] for r in near]), 3), "n": len(near), "mission": near[0]["mission"]})
    return found


def pass_key(c):
    return f"{c['mission']}|{c['route']}|{c['pt']}|{c['t']}"


def score(matchups):
    """Scores by lead. Used here and, independently rewritten, by competency.py (K8)."""
    out = {}
    for name, lo, hi in LEADS:
        ms = [m for m in matchups if lo <= m["lead_h"] < hi]
        if not ms:
            out[name] = {"n": 0}
            continue
        d = [m["hs_fc"] - m["hs_sat"] for m in ms]
        mean_sat = sum(m["hs_sat"] for m in ms) / len(ms)
        rmse = math.sqrt(sum(x * x for x in d) / len(d))
        s = {"n": len(ms), "bias_m": round(sum(d) / len(d), 3), "rmse_m": round(rmse, 3),
             "scatter_index": round(rmse / mean_sat, 3) if mean_sat > 0 else None,
             "mean_measured_m": round(mean_sat, 3)}
        for th in THRESHOLDS:
            k = f"hs_ge_{th:g}m"
            s[k] = {"hits": sum(1 for m in ms if m["hs_fc"] >= th and m["hs_sat"] >= th),
                    "misses": sum(1 for m in ms if m["hs_fc"] < th and m["hs_sat"] >= th),
                    "false_alarms": sum(1 for m in ms if m["hs_fc"] >= th and m["hs_sat"] < th),
                    "correct_rejections": sum(1 for m in ms if m["hs_fc"] < th and m["hs_sat"] < th)}
        out[name] = s
    return out


def verdict(sc):
    near = [sc[k] for k in ("0-24", "24-48") if sc.get(k, {}).get("n")]
    n = sum(s["n"] for s in near)
    if n < MIN_FOR_VERDICT:
        return {"status": "too_few", "n_0_48": n,
                "en": f"{n} matchups within 48 h of issue so far; a verdict waits for {MIN_FOR_VERDICT}.",
                "tr": f"Şu ana kadar yayımdan sonraki 48 saat içinde {n} eşleşme var; karar için {MIN_FOR_VERDICT} bekleniyor."}
    b = sum(s["bias_m"] * s["n"] for s in near) / n
    side_en = "higher" if b > 0 else "lower"
    side_tr = "yüksek" if b > 0 else "düşük"
    b_tr = f"{abs(b):.2f}".replace(".", ",")
    return {"status": "measured", "n_0_48": n, "bias_m": round(b, 3),
            "en": f"Within 48 h of issue, forecasts were on average {abs(b):.2f} m {side_en} than the satellites measured ({n} matchups). "
                  f"Reported, not applied: no forecast is changed by this check.",
            "tr": f"Yayımdan sonraki 48 saat içinde tahminler uyduların ölçtüğünden ortalama {b_tr} m daha {side_tr} çıktı ({n} eşleşme). "
                  f"Yalnızca raporlanır: bu kontrol hiçbir tahmini değiştirmez."}


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def run(out, obs_rows, access, now, log):
    os.makedirs(out, exist_ok=True)
    ppath, mpath = os.path.join(out, "passes.jsonl"), os.path.join(out, "matchups.jsonl")
    old_passes = read_jsonl(ppath)
    # a pass read again on a later run (the window overlaps, and late measurements can shift its median
    # time a little) is the same pass: same mission and route point within 30 minutes
    seen = {}
    for c in old_passes:
        seen.setdefault((c["mission"], c["route"], c["pt"]), []).append(p(c["t"]))

    def known(c):
        return any(abs((p(c["t"]) - x).total_seconds()) <= 1800 for x in seen.get((c["mission"], c["route"], c["pt"]), []))
    first = min((p(r["t"]) for r in obs_rows), default=now)
    versions = forecast_versions(first - timedelta(hours=MAX_LEAD_H + 12), log)
    if not versions:
        log("no forecast versions found")
    geom = versions[0][2]["routes"] if versions else {}
    pts = route_points(geom)
    new_passes = [c for c in collocate(obs_rows, pts) if not known(c)]
    new_match = []
    for c in new_passes:
        t = p(c["t"])
        for commit, gen, data in versions:
            lead = (t - gen).total_seconds() / 3600
            if lead < 0 or lead > MAX_LEAD_H:
                continue
            fc = forecast_at(data, c["route"], c["pt"], t, (c["pt_lat"], c["pt_lon"]))
            if fc is None:
                continue
            new_match.append({"pass": pass_key(c), "route": c["route"], "pt": c["pt"], "t": c["t"], "mission": c["mission"],
                              "hs_sat": c["hs"], "n_sat": c["n"], "commit": commit, "generated_utc": iso(gen),
                              "lead_h": round(lead, 2), "hs_fc": fc})
    with open(ppath, "a", encoding="utf-8") as f:
        for c in new_passes:
            f.write(json.dumps(c, sort_keys=True) + "\n")
    with open(mpath, "a", encoding="utf-8") as f:
        for m in new_match:
            f.write(json.dumps(m, sort_keys=True) + "\n")
    passes = old_passes + new_passes
    matchups = read_jsonl(mpath)
    recent = [m for m in matchups if now - p(m["t"]) <= timedelta(days=WINDOW_D)]
    sc30, sc_all = score(recent), score(matchups)
    rep = {"schema": SCHEMA, "made_utc": iso(now), "product": PRODUCT, "forecast_file": FORECAST_FILE,
           "method": {"radius_km": RADIUS_KM, "min_n": MIN_N, "pass_gap_s": PASS_GAP_S, "end_km": END_KM,
                      "same_place_km": SAME_PLACE_KM,
                      "max_lead_h": MAX_LEAD_H, "leads": [x[0] for x in LEADS], "thresholds_m": list(THRESHOLDS),
                      "window_d": WINDOW_D, "value": "median of the filtered VAVH of one pass near the route point",
                      "forecast": "Hs interpolated in time at the route point, every version issued before the pass"},
           "access": access, "missions": MISSIONS,
           "counts": {"passes": len(passes), "matchups": len(matchups), "new_passes": len(new_passes),
                      "new_matchups": len(new_match), "route_points_used": len(pts), "forecast_versions": len(versions),
                      "measurements_read": len(obs_rows)},
           "scores_30d": sc30, "scores_all": sc_all, "verdict": verdict(sc30),
           "recent_passes": sorted(passes, key=lambda c: c["t"])[-20:][::-1],
           "attribution": ATTR}
    with open(os.path.join(out, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    log(f"{len(obs_rows)} measurements, {len(new_passes)} new passes near {len(pts)} route points, "
        f"{len(new_match)} new matchups against {len(versions)} forecast versions")
    return rep


def main():
    ap = argparse.ArgumentParser(description="Black Sea wave forecasts checked against satellite altimeters")
    ap.add_argument("--out", required=True)
    ap.add_argument("--hours", type=float, default=36, help="how far back to read measurements")
    ap.add_argument("--obs", help="read measurements from this JSON file instead of Copernicus (tests)")
    a = ap.parse_args()
    now = now_utc()
    if a.obs:
        with open(a.obs, encoding="utf-8") as f:
            rows, access = json.load(f), {"file": a.obs}
    else:
        rows, access = fetch_obs(now - timedelta(hours=a.hours), now, print)
    rep = run(a.out, rows, access, now, print)
    print(rep["verdict"]["en"])


if __name__ == "__main__":
    sys.exit(main())
