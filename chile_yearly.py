"""
Batimetrix - Chile: San Antonio's real closure hours, year by year, against offshore waves.

Why: the Chile thresholds were calibrated once, on a multi-year average (Camport 2021,
chile_backtest.py). San Antonio, Chile's largest port, publishes its closure hours every
year, and its operating rules changed in the meantime: in December 2021 the Maritime
Authority raised the significant-wave-height limit for ships of 300 m and more from 1.8 m
to 2.0 m, and between 2020 and 2024 the limit rose step by step from 1.5 m to 2.0 m. A
threshold fitted on 2016-2021 then over-predicts closures today.

What this does, for every year 2020-2024:
  labels   closure hours reported by Puerto San Antonio (EPSA), all causes (waves, wind,
           visibility): 2020 1,708 h; 2021 1,787 h; 2022 1,195 h; 2023 1,137 h. 2024 from the
           reported port availability of 91.4-91.8 %, i.e. 720-755 h of 8,784. The 2023
           figures check this conversion: 87 % availability = 1,137 h of 8,760. Press
           "days" are these hours / 24 (2021: 74 days = 1,787 h / 24).
  waves    Copernicus Marine global wave reanalysis, 3-hourly Hs just off the port. One
           product for all years, so a change of dataset cannot fake a trend.
  fit      X(year): the offshore Hs at which the days with a daily maximum >= X equal the
           reported hours / 24 (same rule as the live outlook), plus the hours-based X.
  split    with the 2020-21 threshold kept fixed, the closure days the waves alone would
           give each year. Reported minus that is the part of the change due to operations
           (rules, breakwater, procedures); the rest is calmer or rougher seas.
  use      the 2023-24 threshold, carried over to the forecast product by matching the number
           of days above it on 2023-2024 (quantile mapping), replaces San Antonio's fixed
           threshold in the 10-day outlook (chile_forecast.py) and so in the probabilistic
           decisions (ensemble_decisions.py).

Still a calibration on yearly totals, not a day-by-day validation (DIRECTEMAR's day-by-day
records are paid certificates).

Usage (Copernicus login needed):
    python chile_yearly.py --out chilebranch          # writes chilebranch/yearly/
Data: E.U. Copernicus Marine Service Information (GLOBAL_MULTIYEAR_WAV_001_032,
GLOBAL_ANALYSISFORECAST_WAV_001_027). Closure hours: Puerto San Antonio via MundoMaritimo.
"""
import argparse
import hashlib
import json
import os
import time
from datetime import datetime, timezone

import numpy as np

from chile_backtest import DS_MY, DS_NRT, PORTS, X_GRID, daily, fetch_ids

ATTRIBUTION = "E.U. Copernicus Marine Service Information"
MAX_AGE_D = 30
MIN_COVER = 0.9
BASE_YEARS = (2020, 2021)        # before the December 2021 rule change
RECENT_YEARS = (2023, 2024)      # the two latest years with published figures
X_OK = (1.5, 4.5)

S_2023 = ("Puerto San Antonio via MundoMaritimo, 6 Feb 2024: closure hours 2020 1,708; 2021 1,787; "
          "2022 1,195; 2023 1,137 (waves, wind and visibility); 87 % berth availability in 2023",
          "https://www.mundomaritimo.cl/noticias/puerto-san-antonio-incremento-14-las-recaladas-de-buques-y-un-87-la-disponibilidad-de-muelle-en-2023")
S_2024 = ("Puerto San Antonio via MundoMaritimo, Jan 2025: port availability 87 % (2023) -> 91.4-91.8 % (2024; "
          "headline and text differ)",
          "https://www.mundomaritimo.cl/noticias/terminales-de-puerto-san-antonio-incrementan-en-mas-del-10-carga-movilizada-en-2024")

# Reported closure hours: year -> (low, high, source). One value: low == high.
YEARLY = {
    "San Antonio": {
        2020: (1708, 1708, S_2023),
        2021: (1787, 1787, S_2023),
        2022: (1195, 1195, S_2023),
        2023: (1137, 1137, S_2023),
        2024: (round((1 - 0.918) * 8784), round((1 - 0.914) * 8784), S_2024),
    },
}

EVENTS = {
    "San Antonio": [
        {"date": "2021-12-09",
         "what": {"en": "Maritime Authority raises the operating limit for ships of 300 m and more from Hs 1.8 m to 2.0 m",
                  "tr": "Denizcilik otoritesi 300 m ve üzeri gemiler için işletme sınırını Hs 1,8 m'den 2,0 m'ye yükseltti",
                  "es": "La Autoridad Marítima sube el límite operacional para naves de 300 m o más de Hs 1,8 m a 2,0 m"},
         "source": "https://mundomaritimo.cl/noticias/friend/43525"},
        {"date": "2020-2024",
         "what": {"en": "operating limit raised step by step from 1.5 m to 2.0 m; port availability up 12 % over the period",
                  "tr": "işletme sınırı adım adım 1,5 m'den 2,0 m'ye çıktı; liman kullanılabilirliği bu dönemde %12 arttı",
                  "es": "límite operacional subido por etapas de 1,5 m a 2,0 m; disponibilidad del puerto +12 % en el período"},
         "source": "https://mundomaritimo.cl/noticias/puerto-san-antonio-destaca-avances-durante-2024-y-comienza-a-afrontar-los-desafios-de-2025"},
        {"date": "2024-12",
         "what": {"en": "simulator trials for operating at 2.5 m; approval would give about 95 % availability "
                        "(about 8 more days a year). No approval found yet.",
                  "tr": "2,5 m'de çalışmak için simülatör denemeleri; onaylanırsa kullanılabilirlik yaklaşık %95 olur "
                        "(yılda yaklaşık 8 gün daha). Henüz bir onay bulamadık.",
                  "es": "pruebas en simulador para operar con 2,5 m; su aprobación daría cerca de 95 % de disponibilidad "
                        "(unos 8 días más al año). Aún no encontramos aprobación."},
         "source": "https://mundomaritimo.cl/noticias/editor/52707"},
    ],
}


def _ts(y, m=1, d=1, h=0):
    return datetime(y, m, d, h, tzinfo=timezone.utc).timestamp()


def _steps(a, b):
    return int(round((b - a) / 10800)) + 1


def _join(pieces):
    pieces = [p for p in pieces if p]
    if not pieces:
        return None
    out = {"t": np.concatenate([p["t"] for p in pieces]), "VHM0": np.concatenate([p["VHM0"] for p in pieces]),
           "cells": sorted({tuple(c) for p in pieces for c in p["cells"]}),
           "datasets": sorted({d for p in pieces for d in p["datasets"]})}
    for k in ("VTPK", "VMDR"):
        out[k] = np.concatenate([p.get(k, np.full(len(p["t"]), np.nan, "float32")) for p in pieces])
    order = np.argsort(out["t"])
    _, first = np.unique(out["t"][order], return_index=True)
    keep = order[first]
    for k in ("t", "VHM0", "VTPK", "VMDR"):
        out[k] = out[k][keep]
    return out


def _cover(ser, a, b):
    if not ser:
        return 0.0
    t = ser["t"]
    n = int(np.sum((t >= a) & (t <= b) & np.isfinite(ser["VHM0"])))
    return n / _steps(a, b)


def fetch_period(pt, a, b, ids, log):
    """Best-covered dataset for [a, b]; if none covers 90 %, month by month."""
    best, best_c = None, 0.0
    for ds in ids:
        got = fetch_ids(pt, a, b, [ds], log)
        c = _cover(got, a, b)
        if c > best_c:
            best, best_c = got, c
        if c >= MIN_COVER:
            return got, c
    da, db = datetime.fromtimestamp(a, tz=timezone.utc), datetime.fromtimestamp(b, tz=timezone.utc)
    months, y, m = [], da.year, da.month
    while (y, m) <= (db.year, db.month):
        ma = max(a, _ts(y, m))
        mb = min(b, _ts(y + (m == 12), m % 12 + 1) - 10800)
        part = None
        for ds in ids:
            got = fetch_ids(pt, ma, mb, [ds], log)
            if _cover(got, ma, mb) >= MIN_COVER:
                part = got
                break
        months.append(part)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    joined = _join(months)
    c = _cover(joined, a, b)
    return (joined, c) if c > best_c else (best, best_c)


def days_above(days, x):
    return sum(1 for v in days.values() if v[0] >= x)


def hours_above(ser, x, a, b):
    t, h = ser["t"], ser["VHM0"]
    sel = (t >= a) & (t <= b) & np.isfinite(h)
    return 3 * int(np.sum(h[sel] >= x))


def fit_x(counts, target):
    """X in X_GRID whose count is closest to the target (the lower X on ties)."""
    k = int(np.argmin(np.abs(np.asarray(counts, float) - target)))
    return float(X_GRID[k])


def map_to_forecast(ra_days, fc_days, x):
    """X in the forecast product with the same number of days above it as x in the reanalysis."""
    common = sorted(set(ra_days) & set(fc_days))
    if len(common) < 300:
        return None
    ra = {k: ra_days[k] for k in common}
    fc = {k: fc_days[k] for k in common}
    n = days_above(ra, x)
    x_fc = fit_x([days_above(fc, g) for g in X_GRID], n)
    return {"x_m": x_fc, "days_compared": len(common), "days_above_reanalysis": n,
            "days_above_forecast": days_above(fc, x_fc)}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return float(np.mean(xs)) if xs else None


def table_hash():
    raw = json.dumps({p: {str(y): v[:2] for y, v in t.items()} for p, t in YEARLY.items()}, sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def analyse_port(name, out_dir, log):
    p = PORTS[name]
    table = YEARLY[name]
    years = sorted(table)
    ra_ids = [d for d in DS_MY if "myint" not in d] + [d for d in DS_MY if "myint" in d]
    rows, per_year, cells, datasets = [], {}, set(), set()
    for y in years:
        a, b = _ts(y), _ts(y, 12, 31, 21)
        s = time.time()
        ser, cov = fetch_period(p["pt"], a, b, ra_ids, log)
        log(f"  {y}: reanalysis coverage {cov:.0%} ({time.time() - s:.0f} s)")
        if ser is None or cov < MIN_COVER:
            rows.append({"year": y, "error": f"wave coverage {cov:.0%}"})
            continue
        cells.update(tuple(c) for c in ser["cells"])
        datasets.update(ser["datasets"])
        d = {k: v for k, v in daily(ser).items() if k.startswith(str(y))}
        per_year[y] = (ser, d, a, b)
        lo, hi, src = table[y]
        mid = (lo + hi) / 2
        dcurve = [days_above(d, x) for x in X_GRID]
        hcurve = [hours_above(ser, x, a, b) for x in X_GRID]
        rows.append({
            "year": y, "reported_hours": round(mid), "reported_hours_range": [lo, hi],
            "reported_days": round(mid / 24, 1), "source": src[0], "source_url": src[1],
            "coverage": round(cov, 3), "n_days": len(d),
            "x_day_m": fit_x(dcurve, mid / 24),
            "x_day_range_m": sorted({fit_x(dcurve, hi / 24), fit_x(dcurve, lo / 24)}),
            "x_hours_m": fit_x(hcurve, mid),
            "hs_daily_max_p90_m": round(float(np.percentile([v[0] for v in d.values()], 90)), 2),
        })
    ok = {r["year"]: r for r in rows if "error" not in r}
    res = {"port": name, "point": list(p["pt"]), "cells": sorted(list(c) for c in cells),
           "datasets": sorted(datasets), "years": rows, "events": EVENTS.get(name, []),
           "base_years": list(BASE_YEARS), "recent_years": list(RECENT_YEARS), "use_in_forecast": False}
    if not all(y in ok for y in BASE_YEARS + RECENT_YEARS):
        res["why_not"] = "missing years: " + ", ".join(str(y) for y in BASE_YEARS + RECENT_YEARS if y not in ok)
        return res
    x_old = _mean(ok[y]["x_day_m"] for y in BASE_YEARS)
    x_new = _mean(ok[y]["x_day_m"] for y in RECENT_YEARS)
    x_old_g = float(X_GRID[int(np.argmin(np.abs(X_GRID - x_old)))])
    for y, r in ok.items():
        _, d, _, _ = per_year[y]
        r["days_at_base_x"] = days_above(d, x_old_g)
        r["ops_effect_days"] = round(r["reported_days"] - r["days_at_base_x"], 1)
    rep_b = _mean(ok[y]["reported_days"] for y in BASE_YEARS)
    rep_r = _mean(ok[y]["reported_days"] for y in RECENT_YEARS)
    wav_b = _mean(ok[y]["days_at_base_x"] for y in BASE_YEARS)
    wav_r = _mean(ok[y]["days_at_base_x"] for y in RECENT_YEARS)
    change = rep_r - rep_b
    wave_part = wav_r - wav_b
    res.update({
        "x_base_m": round(x_old, 3), "x_recent_m": round(x_new, 3), "dx_m": round(x_new - x_old, 3),
        "decomposition_days_per_year": {
            "reported_base": round(rep_b, 1), "reported_recent": round(rep_r, 1), "change": round(change, 1),
            "waves_part": round(wave_part, 1), "operations_part": round(change - wave_part, 1),
            "how": f"days/yr with the {BASE_YEARS[0]}-{BASE_YEARS[1]} threshold kept fixed ({x_old_g} m): "
                   "their change is the waves' part; the rest of the reported change is operations"},
    })
    log(f"  X {BASE_YEARS[0]}-{BASE_YEARS[1]} = {x_old:.2f} m -> {RECENT_YEARS[0]}-{RECENT_YEARS[1]} = {x_new:.2f} m "
        f"({x_new - x_old:+.2f} m)")
    log(f"  closure days/yr {rep_b:.1f} -> {rep_r:.1f} ({change:+.1f}): waves {wave_part:+.1f}, "
        f"operations {change - wave_part:+.1f}")
    # carry the recent X over to the forecast product
    a, b = _ts(RECENT_YEARS[0]), _ts(RECENT_YEARS[1], 12, 31, 21)
    ra_days = {}
    for y in RECENT_YEARS:
        ra_days.update(per_year[y][1])
    x_new_g = float(X_GRID[int(np.argmin(np.abs(X_GRID - x_new)))])
    fc, cov = fetch_period(p["pt"], a, b, DS_NRT, log)
    mp = map_to_forecast(ra_days, daily(fc), x_new_g) if fc is not None and cov >= MIN_COVER else None
    prev = None
    th_path = os.path.join(out_dir, "thresholds.json")
    if os.path.exists(th_path):
        try:
            with open(th_path, encoding="utf-8") as f:
                prev = json.load(f)["ports"][name]
        except Exception:  # noqa
            prev = None
    if mp is None and prev and prev.get("mapped"):
        mp = {"x_m": round(x_new_g + prev["x_m"] - prev["x_my_m"], 2), "fallback": "offset of the existing mapping"}
    if mp is None:
        res["why_not"] = "could not carry the threshold over to the forecast product"
        return res
    res["mapping"] = mp
    res["x_forecast_m"] = mp["x_m"]
    if prev:
        res["x_previous_forecast_m"] = prev.get("x_m")
        res["x_previous_reanalysis_m"] = prev.get("x_my_m")
    if not (X_OK[0] <= x_new <= X_OK[1]):
        res["why_not"] = f"recent threshold {x_new:.2f} m outside {X_OK}"
        return res
    res["use_in_forecast"] = True
    log(f"  forecast threshold {res.get('x_previous_forecast_m')} m -> {res['x_forecast_m']} m")
    return res


def write_readme(path, rep):
    md = ["# Chile: real yearly closure hours vs offshore waves", "",
          "Ports that publish their closure hours every year; the offshore threshold is fitted year by year.", ""]
    for name, r in rep["ports"].items():
        md += [f"## {name}", "", "| year | reported closure hours | = days | X that fits (m) | days at the "
               f"{r['base_years'][0]}-{r['base_years'][1]} X | operations effect (days) |", "|---|---|---|---|---|---|"]
        for y in r["years"]:
            if "error" in y:
                md.append(f"| {y['year']} | | | {y['error']} | | |")
                continue
            hr = y["reported_hours_range"]
            hrs = f"{hr[0]}-{hr[1]}" if hr[0] != hr[1] else f"{hr[0]}"
            md.append(f"| {y['year']} | {hrs} | {y['reported_days']} | {y['x_day_m']} | "
                      f"{y.get('days_at_base_x', '')} | {y.get('ops_effect_days', '')} |")
        if "x_recent_m" in r:
            dd = r["decomposition_days_per_year"]
            md += ["", f"Threshold {r['x_base_m']} m -> {r['x_recent_m']} m ({r['dx_m']:+} m). Closure days/yr "
                   f"{dd['reported_base']} -> {dd['reported_recent']} ({dd['change']:+}): waves {dd['waves_part']:+}, "
                   f"operations {dd['operations_part']:+}."]
        if r.get("use_in_forecast"):
            md += ["", f"Used in the 10-day outlook: {r.get('x_previous_forecast_m')} m -> {r['x_forecast_m']} m "
                   "(forecast product scale)."]
        elif r.get("why_not"):
            md += ["", f"Not used in the outlook: {r['why_not']}."]
        md += ["", "Events:"] + [f"- {e['date']}: {e['what']['en']} ({e['source']})" for e in r["events"]]
        md += ["", "Sources:"] + sorted({f"- {y['source']} ({y['source_url']})" for y in r["years"] if "source" in y})
        md.append("")
    md += ["Closure hours count all causes (waves, wind, visibility). A calibration on yearly totals, "
           "not a day-by-day validation.", "", ATTRIBUTION]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="chilebranch")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    ydir = os.path.join(a.out, "yearly")
    os.makedirs(ydir, exist_ok=True)
    path = os.path.join(ydir, "latest.json")
    log = lambda s: print(s, flush=True)
    if os.path.exists(path) and not a.force:
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            age = (time.time() - datetime.fromisoformat(old["made_utc"].replace("Z", "+00:00")).timestamp()) / 86400
            if age < MAX_AGE_D and old.get("table_hash") == table_hash():
                log(f"Yearly calibration from {path} ({age:.0f} days old)")
                return 0
        except Exception:  # noqa
            pass
    rep = {"made_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "table_hash": table_hash(),
           "method": "X(year): offshore Hs at which the days with daily max >= X equal reported closure hours / 24; "
                     "reanalysis for all years; recent X carried over to the forecast product by quantile mapping",
           "attribution": ATTRIBUTION, "ports": {}}
    for name in YEARLY:
        log(f"{name}:")
        rep["ports"][name] = analyse_port(name, a.out, log)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    write_readme(os.path.join(ydir, "README.md"), rep)
    log(f"Yearly calibration -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
