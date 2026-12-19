"""Queensland coal ports: tide windows (when may a ship of a given draft move?).

At tidally constrained ports a deep ship may only arrive or sail when the tide is high enough
for the under-keel clearance the port requires. Unlike swell or river level, the tide is
known a year ahead, so a missed tide is a planning loss. For each rule below this script
lists, for the next 14 days, the hours when a ship of each draft may move, the deepest draft
each high water allows, and over the whole predicted year the average wait a ship of that
draft has from being ready until its next window.

Rules (Maritime Safety Queensland, Port Procedures and Information for Shipping, CC BY 4.0):
  Abbot Point arrival: max arrival draft = (approach depth 17.2 m + tide - 1.00) / 1.06,
    UKC kept for 1.5 h from the start of the movement (PPM Abbot Point, Nov 2023, s7.1).
  Hay Point / Dalrymple Bay arrival: UKC 1.5 m kept for 2 h from the start of the manoeuvre;
    design inward depths 13.1 m (Hay Point SST) and 12.9 m (DBCT 1-2) (PPM Hay Point, 2024, s7).
  Hay Point / Dalrymple Bay departure without DUKC: tide needed = 1.05 x draft + 1 - 14.7 m
    (departure channel design depth); "to be used only when the DUKC is unavailable", so it
    is a conservative floor: the port's DUKC usually allows more. Held 1.5 h (our assumption).
  Required tide for draft D: h = a*D + b - depth; a window is a time t with the predicted tide
  >= h throughout [t, t + hold].
Depths are design depths: the current Notices to Mariners rule. Calm-water values; the port
adds allowances in swell.

Tides: Queensland Government open data (Maritime Safety Queensland tide gauges, CC BY 4.0):
predicted water levels (produced by the Bureau of Meteorology) at 10-minute intervals, and
recorded levels for checking how far the real sea departs from the prediction (storm surge,
set-down). Heights above LAT, times in AEST (UTC+10; Queensland has no daylight saving).
Required wording for products made from Bureau tide predictions: see BOM_NOTICE.

Usage: python oceania_tides.py --out oceaniabranch/tides
"""
import argparse
import csv
import io
import json
import os
import re
from datetime import datetime, timedelta, timezone

import numpy as np

import latam_common as lc

CKAN = "https://www.data.qld.gov.au/api/3/action/package_show?id={id}"
AEST = timezone(timedelta(hours=10))
STEP_MIN = 10
DAYS = 14
STATIONS = {
    "hay_point": {"name": "Hay Point", "pred": "hay-point-tide-gauge-predicted-interval-data",
                  "obs": "hay-point-tide-gauge-archived-interval-recordings"},
    "abbot_point": {"name": "Abbot Point", "pred": "abbot-point-tide-gauge-predicted-interval-data",
                    "obs": "abbot-point-tide-gauge-archived-interval-recordings"},
}
PPM_HP = "https://publications.qld.gov.au/dataset/c9e7f224-162a-44bb-9bbe-8f356b6c0963"
PPM_AP = ("https://www.publications.qld.gov.au/dataset/a2f6b886-6e74-4890-afb2-8e3e02edfb51/resource/"
          "feb7a603-e3b4-4ab6-9c78-6d90b6641e9d/download/abbot-point_ppm_master_november_2023-sec-7.pdf")
RULES = [
    {"id": "ap_arr", "station": "abbot_point", "port": "Abbot Point", "move": "arrival",
     "depth_m": 17.2, "a": 1.06, "b": 1.00, "hold_h": 1.5, "drafts": [15.5, 16.0, 16.5, 17.0, 17.5, 18.0],
     "rule": "max arrival draft = (17.2 m + tide - 1.00) / 1.06, held 1.5 h", "source": PPM_AP},
    {"id": "hp_arr", "station": "hay_point", "port": "Hay Point (SST berths)", "move": "arrival",
     "depth_m": 13.1, "a": 1.0, "b": 1.5, "hold_h": 2.0, "drafts": [12.0, 13.0, 14.0, 15.0, 16.0],
     "rule": "UKC 1.5 m over the 13.1 m design inward depth, held 2 h", "source": PPM_HP},
    {"id": "dbct_arr", "station": "hay_point", "port": "Dalrymple Bay (DBCT 1-2)", "move": "arrival",
     "depth_m": 12.9, "a": 1.0, "b": 1.5, "hold_h": 2.0, "drafts": [12.0, 13.0, 14.0, 15.0, 16.0],
     "rule": "UKC 1.5 m over the 12.9 m design inward depth, held 2 h", "source": PPM_HP},
    {"id": "hp_dep", "station": "hay_point", "port": "Hay Point / DBCT", "move": "departure (static, no DUKC)",
     "depth_m": 14.7, "a": 1.05, "b": 1.0, "hold_h": 1.5, "drafts": [15.0, 16.0, 17.0, 18.0, 18.5],
     "rule": "tide >= 1.05 x draft + 1 - 14.7 m (Stage II static, used when DUKC is unavailable), held 1.5 h",
     "source": PPM_HP, "conservative": True},
]
BOM_NOTICE = ("Tide predictions: Copyright Commonwealth of Australia, Bureau of Meteorology, published by Maritime "
              "Safety Queensland (Queensland Government open data, CC BY 4.0). This product is based on Bureau of "
              "Meteorology information that has subsequently been modified. The Bureau does not necessarily support "
              "or endorse, or have any connection with, the product. The Bureau gives no warranty of any kind and "
              "its liability for any loss, damage, cost or expense resulting from use of, or reliance on, the "
              "information is entirely excluded to the maximum extent permitted by law.")


# ---------- data ----------
def resources(pkg, log):
    try:
        d = json.loads(lc.http_get(CKAN.format(id=pkg), timeout=60).decode("utf-8"))
        res = d["result"]["resources"]
    except Exception as e:  # noqa
        lc.note(log, f"CKAN {pkg}: {type(e).__name__}: {str(e)[:120]}")
        return {}, None
    by_year, desc = {}, None
    for r in res:
        name, url = r.get("name") or "", r.get("url") or ""
        m = re.match(r"\s*(\d{4})\D", name)
        if m and url.lower().endswith(".csv"):
            by_year[int(m.group(1))] = url
        elif "description" in name.lower():
            desc = url
    return by_year, desc


def _parse_time(d, t):
    d, t = d.strip(), t.strip().replace(":", "")
    for f in ("%d/%m/%Y", "%Y%m%d", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            day = datetime.strptime(d, f)
            break
        except ValueError:
            continue
    else:
        return None
    t = t.zfill(4)[:4]
    return day.replace(hour=int(t[:2]) % 24, minute=int(t[2:]), tzinfo=AEST) + timedelta(days=int(t[:2]) // 24)


def parse_csv(raw):
    """[(utc timestamp, height m)] from an MSQ tide CSV (Date, Time, Ind, Reading)."""
    text = raw.decode("utf-8-sig", "replace")
    rows = list(csv.reader(io.StringIO(text)))
    out = []
    for r in rows:
        if len(r) < 3:
            r = re.split(r"\s+", r[0].strip()) if r else []
        if len(r) < 3:
            continue
        ts = _parse_time(r[0], r[1])
        if ts is None:
            continue
        try:
            v = float(r[-1])
        except ValueError:
            continue
        if -1.0 < v < 12.0:
            out.append((ts.timestamp(), v))
    return out


def load_station(key, years, kind, log):
    st = STATIONS[key]
    by_year, desc = resources(st[kind], log)
    if desc and kind == "pred":
        try:
            lines = lc.http_get(desc, timeout=30).decode("utf-8", "replace").splitlines()
            keep = [l.strip() for l in lines if re.search(r"time|zone|datum|format|column|AEST|LAT", l, re.I)]
            lc.note(log, f"{st['name']} format notes: " + " | ".join(keep[:6])[:400])
        except Exception as e:  # noqa
            lc.note(log, f"{st['name']} description: {type(e).__name__}")
    pts = []
    for y in years:
        if y not in by_year:
            continue
        try:
            got = parse_csv(lc.http_get(by_year[y], timeout=120))
            lc.note(log, f"{st['name']} {kind} {y}: {len(got)} values")
            pts += got
        except Exception as e:  # noqa
            lc.note(log, f"{st['name']} {kind} {y}: {type(e).__name__}: {str(e)[:100]}")
    lc.note(log, f"{st['name']} {kind}: years on the portal {sorted(by_year)}")
    if not pts:
        return None
    pts.sort()
    t = np.array([p[0] for p in pts])
    h = np.array([p[1] for p in pts])
    keep = np.concatenate([[True], np.diff(t) > 0])
    return t[keep], h[keep]


def regular(t, h, t0, t1):
    """Heights on a 10-minute grid from t0 to t1 (NaN where the source has gaps > 30 min)."""
    grid = np.arange(t0, t1 + 1, STEP_MIN * 60, dtype=float)
    v = np.interp(grid, t, h, left=np.nan, right=np.nan)
    gap = np.interp(grid, t[1:], np.diff(t), left=np.inf, right=np.inf)
    v[gap > 1800] = np.nan
    return grid, v


# ---------- windows ----------
def held_min(v, hold_h):
    """Lowest height over the next hold_h hours from each step."""
    k = int(round(hold_h * 60 / STEP_MIN)) + 1
    n = len(v)
    out = np.full(n, np.nan)
    if n >= k:
        from numpy.lib.stride_tricks import sliding_window_view
        out[: n - k + 1] = sliding_window_view(v, k).min(axis=1)
    return out


def need(rule, draft):
    return rule["a"] * draft + rule["b"] - rule["depth_m"]


def max_draft(rule, h):
    return (h + rule["depth_m"] - rule["b"]) / rule["a"]


def spans(grid, ok):
    out, start = [], None
    for t, o in zip(grid, ok):
        if o and start is None:
            start = t
        elif not o and start is not None:
            out.append([start, t])
            start = None
    if start is not None:
        out.append([start, grid[-1]])
    return out


def high_waters(grid, v):
    i = np.flatnonzero((v[1:-1] > v[:-2]) & (v[1:-1] >= v[2:])) + 1
    keep = []
    for j in i:
        if keep and grid[j] - grid[keep[-1]] < 4 * 3600:      # one high water per ~12.4 h
            if v[j] > v[keep[-1]]:
                keep[-1] = j
            continue
        keep.append(j)
    return [j for j in keep if v[j] > np.nanmedian(v)]


def mean_wait_h(grid, okmask):
    """Average hours from a random ready time to the next window opening (0 if open)."""
    n = len(okmask)
    nxt = np.full(n, np.nan)
    last = np.nan
    for i in range(n - 1, -1, -1):
        if okmask[i]:
            last = grid[i]
        nxt[i] = last
    w = (nxt - grid) / 3600.0
    w = w[np.isfinite(w)]
    return float(w.mean()) if w.size else None


def iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def rule_report(rule, grid, v, now_ts, year_grid, year_v):
    hm = held_min(v, rule["hold_h"])
    hw = high_waters(grid, v)
    tides = []
    for j in hw:
        if grid[j] < now_ts - 3600:
            continue
        lo, hi = max(0, j - 18), min(len(hm), j + 18)
        best = np.nanmax(hm[lo:hi]) if np.isfinite(hm[lo:hi]).any() else np.nan
        tides.append({"t": iso(grid[j]), "hw_m": round(float(v[j]), 2),
                      "max_draft_m": round(float(max_draft(rule, best)), 2) if np.isfinite(best) else None})
    yhm = held_min(year_v, rule["hold_h"])
    drafts = []
    for d in rule["drafts"]:
        req = need(rule, d)
        ok = np.isfinite(hm) & (hm >= req)
        sp = [[iso(a), iso(b)] for a, b in spans(grid, ok) if b >= now_ts]
        nxt = next((a for a, b in spans(grid, ok) if b >= now_ts), None)
        yok = np.isfinite(yhm) & (yhm >= req)
        drafts.append({"draft_m": d, "tide_needed_m": round(float(req), 2), "windows": sp[:40],
                       "next_open": None if nxt is None else iso(max(nxt, now_ts)),
                       "wait_now_h": None if nxt is None else round(max(0.0, (nxt - now_ts) / 3600), 1),
                       "always_ok": bool(req <= np.nanmin(year_v)),
                       "share_of_time_ok": round(float(yok.mean()), 3),
                       "mean_wait_h": None if not yok.any() else round(mean_wait_h(year_grid, yok), 2)})
    return {k: rule[k] for k in ("id", "port", "move", "depth_m", "hold_h", "rule", "source")} | {
        "conservative": bool(rule.get("conservative")), "tides": tides, "drafts": drafts}


def residuals(obs, pred):
    """How far the recorded sea departed from the prediction (recorded - predicted), last 365 days."""
    if not obs or not pred:
        return None
    t1 = min(obs[0][-1], pred[0][-1])
    t0 = max(obs[0][0], pred[0][0], t1 - 365 * 86400)
    if t1 - t0 < 30 * 86400:
        return None
    g, o = regular(*obs, t0, t1)
    _, p = regular(*pred, t0, t1)
    r = o - p
    r = r[np.isfinite(r)]
    if r.size < 1000:
        return None
    return {"from": iso(t0), "to": iso(t1), "n": int(r.size), "mean_m": round(float(r.mean()), 3),
            "p05_m": round(float(np.percentile(r, 5)), 3), "p95_m": round(float(np.percentile(r, 95)), 3),
            "below_10cm_share": round(float((r < -0.10).mean()), 4)}


def build(now=None, log=None):
    now = now or datetime.now(timezone.utc)
    log = [] if log is None else log
    y = now.astimezone(AEST).year
    now_ts = now.timestamp()
    out = {"issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "days": DAYS, "stations": {}, "rules": [],
           "notice": BOM_NOTICE,
           "sources": [{"what": "tide predictions and records", "cite": "Maritime Safety Queensland tide gauges, "
                        "Queensland Government open data (predictions by the Bureau of Meteorology)",
                        "url": "https://www.msq.qld.gov.au/Tides/Open-data", "license": "CC BY 4.0"},
                       {"what": "port rules", "cite": "Maritime Safety Queensland, Port Procedures and Information "
                        "for Shipping (Abbot Point, Hay Point)", "url": PPM_HP, "license": "CC BY 4.0"}]}
    for key, st in STATIONS.items():
        pred = load_station(key, [y - 1, y, y + 1], "pred", log)
        obs = load_station(key, [y - 1, y], "obs", log)
        if not pred:
            out["stations"][key] = {"name": st["name"], "error": "no predictions"}
            continue
        t, h = pred
        if t[-1] < now_ts + DAYS * 86400:
            lc.note(log, f"{st['name']}: predictions end {iso(t[-1])}, before the {DAYS}-day horizon")
        g0 = (now_ts // 600) * 600 - 3 * 3600
        grid, v = regular(t, h, g0, min(t[-1], g0 + (DAYS + 1) * 86400))
        ys = max(t[0], now_ts - 182 * 86400)
        ygrid, yv = regular(t, h, ys, min(t[-1], ys + 365 * 86400))
        res = residuals(obs, pred)
        out["stations"][key] = {"name": st["name"], "pred_from": iso(t[0]), "pred_to": iso(t[-1]),
                                "residuals": res,
                                "curve": [[iso(a), round(float(b), 2)] for a, b in zip(grid[::3], v[::3])
                                          if np.isfinite(b)]}
        for rule in RULES:
            if rule["station"] == key:
                out["rules"].append(rule_report(rule, grid, v, now_ts, ygrid, yv))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    log = []
    rep = build(log=log)
    rep["log"] = log
    os.makedirs(a.out, exist_ok=True)
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    for k, s in rep["stations"].items():
        r = s.get("residuals")
        print(f"{s['name']}: predictions {s.get('pred_from')}..{s.get('pred_to')}"
              + (f"; recorded - predicted over {r['from'][:10]}..{r['to'][:10]}: mean {r['mean_m']:+.2f} m, "
                 f"5 % {r['p05_m']:+.2f} m, 95 % {r['p95_m']:+.2f} m" if r else "; no recorded check"))
    for r in rep["rules"]:
        print(f"{r['port']} {r['move']}:")
        for d in r["drafts"]:
            print(f"  {d['draft_m']:5.1f} m needs {d['tide_needed_m']:+.2f} m: ok {d['share_of_time_ok']:.0%} of the "
                  f"year, mean wait {d['mean_wait_h']} h, next {d['next_open']} ({d['wait_now_h']} h)")


if __name__ == "__main__":
    main()
