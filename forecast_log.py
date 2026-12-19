"""
Batimetrix - daily departure log: the first object of the Tirion ontology ("Departure
Recommendation", OTD = Optimal Time of Departure).

Every run appends one row per Black Sea route and direction to departure_log.csv.
The log is bi-temporal, so it can later prove (or disprove) the forecasts:
  issued_utc   when we wrote the row (what we knew, and when)
  otd_utc      the departure time we recommended (when it is valid)
Columns:
  issued_utc, forecast_utc (waves file generated), wind_run (ECMWF run, '' if none),
  route, direction (out = as stored, back = reversed), ref_dwt, ref_speed_kn,
  now_utc, now_extra_pct              leaving at the first forecast step
  otd_utc, otd_extra_pct              best departure in the forecast window
  otd_waves_pct (waves + wind), otd_wind_pct, otd_cur_pct, otd_max_hs, otd_max_wind_kn, otd_hours,
  gain_pts (= now_extra_pct - otd_extra_pct), n_departures, model (wave_model.py fingerprint),
  otd_warnings: NAVAREA III warnings near the route that are in force during the OTD voyage
  (ids separated by spaces; from fetch_navwarnings.py)
  route_fp: route version, a fingerprint of the route's points ("rt-" + 8 hex). It changes when
  a route is redrawn, so every row says which version of the route it was computed on.
  Rows written before this column existed have it empty.
  otd24_utc, otd24_extra_pct: the best departure within 24 h of the first step (what the site's
  departure bulletin shows; the OTD above is often 2-4 days away). Empty in rows before 19 Dec 2026.
Running twice on the same forecast adds nothing. Only counts and times are written.

Usage:
    python forecast_log.py --waves waves_blacksea.json --out databranch/departure_log.csv
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

import wave_model as wm

FIELDS = ["issued_utc", "forecast_utc", "wind_run", "route", "direction", "ref_dwt", "ref_speed_kn",
          "now_utc", "now_extra_pct", "otd_utc", "otd_extra_pct", "otd_waves_pct", "otd_wind_pct",
          "otd_cur_pct", "otd_max_hs", "otd_max_wind_kn", "otd_hours", "gain_pts", "n_departures",
          "model", "otd_warnings", "route_fp", "otd24_utc", "otd24_extra_pct"]


def _ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else None


def active_warnings(rw, depart_iso, hours):
    """Ids of the route's warnings in force at some time during [depart, depart + hours]."""
    t0 = _ts(depart_iso)
    t1 = t0 + hours * 3600
    out = []
    for w in rw.get("warnings") or []:
        f, t = _ts(w.get("from")), _ts(w.get("to"))
        if (f is None or f <= t1) and (t is None or t >= t0):
            out.append(w["id"])
    return " ".join(out)


def model_fingerprint():
    path = os.path.join(os.path.dirname(os.path.abspath(wm.__file__)), "wave_model.py")
    with open(path, "rb") as f:
        return "wm-" + hashlib.sha1(f.read()).hexdigest()[:8]


def route_fingerprint(rw):
    pts = [[round(float(a), 4), round(float(b), 4)] for a, b in rw.get("pts") or []]
    return "rt-" + hashlib.sha1(json.dumps(pts, separators=(",", ":")).encode()).hexdigest()[:8]


def _num(x):
    return "" if x is None else x


def recommend(deps):
    """(now, best) departures; best = lowest extra %, full-window departures preferred."""
    if not deps:
        return None, None
    full = [d for d in deps if not d.get("partial")] or deps
    return deps[0], min(full, key=lambda d: d["extra_pct"])


def best_within(deps, hours=24):
    """Lowest extra % among departures within `hours` of the first one (ties: the earliest)."""
    if not deps:
        return None
    t0 = _ts(deps[0]["depart"])
    near = [d for d in deps if _ts(d["depart"]) <= t0 + hours * 3600 and not d.get("partial")] or deps[:1]
    return min(near, key=lambda d: d["extra_pct"])


def rows_for(data, dwt, speed, issued, model, now_ts=None):
    out = []
    for key, rw in data.get("routes", {}).items():
        for direction, rev in (("out", False), ("back", True)):
            deps = wm.departures(rw, speed, dwt, False, rev, now_ts)
            now, best = recommend(deps)
            if best is None:
                continue
            b24 = best_within(deps)
            out.append({
                "issued_utc": issued, "forecast_utc": data.get("generated_utc", ""),
                "wind_run": data.get("wind_run") or "", "route": key, "direction": direction,
                "ref_dwt": dwt, "ref_speed_kn": speed,
                "now_utc": now["depart"], "now_extra_pct": now["extra_pct"],
                "otd_utc": best["depart"], "otd_extra_pct": best["extra_pct"],
                "otd_waves_pct": _num(best.get("waves_pct")), "otd_wind_pct": _num(best.get("wind_pct")),
                "otd_cur_pct": _num(best.get("cur_pct")), "otd_max_hs": _num(best.get("max_hs")),
                "otd_max_wind_kn": _num(best.get("max_wind_kn")), "otd_hours": best["hours"],
                "gain_pts": round(now["extra_pct"] - best["extra_pct"], 1),
                "n_departures": len(deps), "model": model,
                "otd_warnings": active_warnings(rw, best["depart"], best["hours"]),
                "route_fp": route_fingerprint(rw),
                "otd24_utc": b24["depart"], "otd24_extra_pct": b24["extra_pct"],
            })
    return out


def append(path, rows):
    seen = set()
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    if exists:
        with open(path, newline="", encoding="utf-8") as f:
            rd = csv.DictReader(f)
            old_fields, old_rows = rd.fieldnames or [], list(rd)
        if old_fields != FIELDS:
            if old_fields != FIELDS[:len(old_fields)]:
                raise SystemExit(f"{path}: unexpected columns, not touched")
            with open(path, "w", newline="", encoding="utf-8") as f:   # new columns added: upgrade
                w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
                w.writeheader()
                w.writerows({k: r.get(k, "") for k in FIELDS} for r in old_rows)
            print(f"{path}: {len(FIELDS) - len(old_fields)} yeni sutun eklendi, {len(old_rows)} eski satir korundu")
        for r in old_rows:
            seen.add((r["forecast_utc"], r["route"], r["direction"], r["ref_dwt"], r["ref_speed_kn"]))
    new = [r for r in rows if (r["forecast_utc"], r["route"], r["direction"],
                               str(r["ref_dwt"]), str(r["ref_speed_kn"])) not in seen]
    if new:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
            if not exists:
                w.writeheader()
            w.writerows(new)
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--waves", default="waves_blacksea.json")
    ap.add_argument("--out", default="departure_log.csv")
    ap.add_argument("--dwt", type=int, default=8000, help="reference ship (same as the history)")
    ap.add_argument("--speed", type=float, default=12.0)
    ap.add_argument("--now", default=None, help="ISO time, for tests only")
    a = ap.parse_args()
    data = json.load(open(a.waves, encoding="utf-8"))
    now_ts = wm._epoch(a.now) if a.now else None
    issued = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = rows_for(data, a.dwt, a.speed, issued, model_fingerprint(), now_ts)
    if not rows:
        print("Kayit yok: tahminde kalkis bulunamadi.")
        return 1
    new = append(a.out, rows)
    for r in rows:
        print(f"{r['route']:>24} {r['direction']:>4}: simdi {r['now_extra_pct']:+.1f}%, "
              f"en iyi {r['otd_utc'][5:16].replace('T', ' ')} UTC {r['otd_extra_pct']:+.1f}% "
              f"(kazanc {r['gain_pts']:.1f} puan; 24 saatte en iyi {r['otd24_utc'][5:16].replace('T', ' ')} "
              f"{r['otd24_extra_pct']:+.1f}%, rota {r['route_fp']})" + (f", uyari: {r['otd_warnings']}" if r["otd_warnings"] else ""))
    print(f"{len(new)} yeni satir -> {a.out}" + ("" if new else " (bu tahmin zaten kayitli)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
