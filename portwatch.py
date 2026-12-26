"""
IMF PortWatch chokepoint transits: a research reader for Tirion (no site use yet).

PortWatch (IMF and University of Oxford) counts a transit when a ship's AIS signal crosses a
chokepoint's boundary, counting the same ship again only after 48 hours, for five commercial ship
types. Bosporus Strait is chokepoint 3, Oresund 10.

Terms: the IMF's special terms for statistical data let anyone download, copy, publish and
distribute the data with the IMF named as the source and changes stated; bulk download by automated
technology needs the IMF's explicit permission, and commercial reuse a request to copyright@imf.org.
So this script reads a CSV downloaded BY HAND from the PortWatch dataset page
(https://portwatch.imf.org/datasets/3da2b9ca97684916b75c4013f95d18ab), and nothing fetches it on
a schedule until that permission is given. Its output holds aggregates only.

What it measures, for the Bosporus:
  1. daylight  how tanker transits per day move with the hours of daylight (Tirion's large
               tankers transit in daylight only): slope, correlation, winter against summer.
  2. coverage  PortWatch's yearly total against the official count (reference/turkish_straits.json):
               PortWatch counts five commercial types, so the share says what it leaves out.
  3. ledger    for every dated delay report in ledger/tr_bosphorus.json: tanker transits in the 14
               days before it against the median of the same calendar window in other years, and
               whether bigger deficits came with longer reported delays (Spearman).

  python portwatch.py --csv Daily_Chokepoints_Data.csv --out portwatch_research.json
"""
import argparse
import csv
import json
import math
import os
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

ATTRIBUTION = ("Source: IMF PortWatch (portwatch.imf.org), daily chokepoint transit calls; aggregated by "
               "Tirion (monthly means, regressions, windows). The IMF does not endorse this work.")
IDS = {3: "Bosporus Strait", 10: "Oresund Strait"}
WINDOW_D = 14
HERE = os.path.dirname(os.path.abspath(__file__))

# the two spellings of the columns: PortWatch's own export, and the datahub.io copy
COLS = {"date": ("date",), "id": ("portid", "chokepoint_id"), "name": ("portname", "chokepoint"),
        "tankers": ("n_tanker", "tanker_ships"), "total": ("n_total", "total_ships"),
        "tonnes": ("capacity_tanker", "tanker_tonnes")}


def _pick(row, key):
    for c in COLS[key]:
        if c in row and row[c] not in ("", None):
            return row[c]
    return None


def _day(v):
    """A day from the export's date: ISO (2019-01-01...), US (1/1/2019 12:00:00 AM) or epoch milliseconds."""
    s = str(v).strip()
    if s.isdigit() and len(s) >= 12:                      # ArcGIS can export milliseconds since 1970
        return datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc).date()
    s = s.replace("/", "-")
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    for fmt in ("%m-%d-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s.split()[0], fmt).date()
        except (ValueError, IndexError):
            continue
    return None


def load(path):
    """-> {chokepoint id: {date: (tankers, total, tanker tonnes or None)}} for the chokepoints in IDS."""
    out = defaultdict(dict)
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            row = {k.strip().lower(): v for k, v in row.items() if k}
            try:
                cid = int(float(_pick(row, "id")))
            except (TypeError, ValueError):
                name = (_pick(row, "name") or "").lower()
                cid = next((k for k, v in IDS.items() if v.split()[0].lower() in name), None)
            if cid not in IDS:
                continue
            d = _day(_pick(row, "date"))
            try:
                tk, tot = float(_pick(row, "tankers")), float(_pick(row, "total"))
            except (TypeError, ValueError):
                continue
            try:
                tn = float(_pick(row, "tonnes"))
            except (TypeError, ValueError):
                tn = None
            if d:
                out[cid][d] = (tk, tot, tn)
    return out


def _pearson(x, y):
    n = len(x)
    if n < 3:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx, syy = sum((a - mx) ** 2 for a in x), sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def _ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(x, y):
    return _pearson(_ranks(x), _ranks(y)) if len(x) >= 3 else None


def daylight(series):
    """Tanker transits per day against the hours of daylight at the strait."""
    import bosphorus as bp
    xs, ys = [], []
    for d, v in sorted(series.items()):
        tk = v[0]
        rise, set_ = bp.sun_times(d)
        xs.append((set_ - rise).total_seconds() / 3600.0)
        ys.append(tk)
    if len(xs) < 30:
        return {"days": len(xs), "note": "too few days"}
    n, mx, my = len(xs), sum(xs) / len(xs), sum(ys) / len(ys)
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)
    win = [v[0] for d, v in sorted(series.items()) if d.month in (12, 1)]
    summ = [v[0] for d, v in sorted(series.items()) if d.month in (6, 7)]
    return {"days": n, "tankers_per_day_mean": round(my, 2),
            "slope_tankers_per_daylight_hour": round(slope, 3), "pearson_r": round(_pearson(xs, ys), 3),
            "dec_jan_mean": round(statistics.mean(win), 2) if win else None,
            "jun_jul_mean": round(statistics.mean(summ), 2) if summ else None,
            "note": "seasonal demand moves with daylight too, so the slope is an upper bound on the daylight "
                    "effect, not a clean estimate of it"}


def size_signal(series):
    """Tonnes per tanker transit against daylight. The daylight rule binds large tankers only, and the
    counts do not say a ship's size; the estimated tonnage does. If short winter days hold large
    tankers back, the tonnes carried per tanker transit fall in winter."""
    import bosphorus as bp
    xs, ys, by = [], [], defaultdict(lambda: {"win": [], "sum": []})
    for d, v in sorted(series.items()):
        tk, tn = v[0], v[2]
        if not tk or tn is None or tk <= 0:
            continue
        rise, set_ = bp.sun_times(d)
        xs.append((set_ - rise).total_seconds() / 3600.0)
        ys.append(tn / tk)
        if d.month in (12, 1):
            by[d.year if d.month == 12 else d.year - 1]["win"].append(tn / tk)
        elif d.month in (6, 7):
            by[d.year]["sum"].append(tn / tk)
    if len(xs) < 30:
        return {"days": len(xs), "note": "no tanker tonnage in the file"}
    n, mx, my = len(xs), sum(xs) / len(xs), sum(ys) / len(ys)
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)
    years = [{"year": y, "summer_t_per_tanker": round(statistics.mean(v["sum"])),
              "winter_t_per_tanker": round(statistics.mean(v["win"])),
              "winter_vs_summer_pct": round(100 * (statistics.mean(v["win"]) / statistics.mean(v["sum"]) - 1), 1)}
             for y, v in sorted(by.items()) if v["win"] and v["sum"]]
    return {"days": n, "t_per_tanker_mean": round(my), "slope_t_per_daylight_hour": round(slope),
            "pearson_r": round(_pearson(xs, ys), 3), "years": years,
            "note": "a positive slope means bigger tankers pass on longer days; winter_vs_summer below 0 means "
                    "the average tanker that got through in winter was smaller"}


def anomaly(series, months=12):
    """Tanker transits per day in the last months against the same month in earlier years."""
    by = defaultdict(list)
    for d, v in series.items():
        by[(d.year, d.month)].append(v[0])
    last = max(by)
    out = []
    y, m = last
    for _ in range(months):
        cur = by.get((y, m))
        base = [statistics.mean(v) for (yy, mm), v in by.items() if mm == m and yy < y and len(v) >= 20]
        if cur and len(cur) >= 10 and base:
            b = statistics.mean(base)
            out.append({"month": f"{y}-{m:02d}", "tankers_per_day": round(statistics.mean(cur), 1),
                        "earlier_years_mean": round(b, 1), "change_pct": round(100 * (statistics.mean(cur) / b - 1), 1),
                        "earlier_years": len(base)})
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return sorted(out, key=lambda r: r["month"])


def coverage(series):
    """PortWatch's yearly total (all five types) against the official count."""
    try:
        with open(os.path.join(HERE, "reference", "turkish_straits.json"), encoding="utf-8") as f:
            off = {r["period"]: r["transits"] for r in json.load(f)["official"] if r.get("strait") == "Istanbul"}
    except (OSError, ValueError, KeyError):
        return []
    rows = []
    for y in sorted(off):
        days = [v for d, v in series.items() if str(d.year) == y]
        if len(days) < 360:
            continue
        pw = sum(v[1] for v in days)
        rows.append({"year": int(y), "portwatch_total": round(pw), "official": off[y],
                     "share": round(pw / off[y], 3)})
    return rows


def ledger_check(series):
    """Tanker transits before each dated delay report, against the same window in other years."""
    import bosphorus as bp
    rows = []
    for r in bp.REPORTS:
        if r.get("metric") not in ("round_trip_days", "northbound_days", "southbound_days"):
            continue
        end = date.fromisoformat(r["date"])
        win = [end - timedelta(days=k) for k in range(1, WINDOW_D + 1)]
        if not all(d in series for d in win):
            continue
        now = sum(series[d][0] for d in win)
        base = []
        for dy in range(-7, 8):
            if dy == 0:
                continue
            try:
                other = [d.replace(year=d.year + dy) for d in win]
            except ValueError:
                continue
            if all(d in series for d in other):
                base.append(sum(series[d][0] for d in other))
        if len(base) < 2:
            continue
        med = statistics.median(base)
        rows.append({"date": r["date"], "metric": r["metric"], "reported_days": r["value"],
                     "tankers_14d": round(now), "baseline_median_14d": round(med), "baseline_years": len(base),
                     "deficit_pct": round(100 * (med - now) / med, 1) if med else None})
    rt = [x for x in rows if x["deficit_pct"] is not None]
    rho = spearman([x["deficit_pct"] for x in rt], [x["reported_days"] for x in rt])
    return {"reports": rows, "n": len(rt), "spearman_deficit_vs_delay": None if rho is None else round(rho, 3),
            "note": "a positive rho means reports of longer delays came after bigger shortfalls in tanker transits; "
                    "with few reports it is a hint, not a finding"}


def analyse(data):
    out = {"schema": "tirion.research.portwatch/1", "made_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "attribution": ATTRIBUTION, "chokepoints": {}}
    for cid, series in sorted(data.items()):
        days = sorted(series)
        monthly = defaultdict(list)
        for d in days:
            monthly[d.strftime("%Y-%m")].append(series[d])
        cp = {"name": IDS[cid], "first_day": days[0].isoformat(), "last_day": days[-1].isoformat(), "days": len(days),
              "monthly": [{"month": m, "tankers_per_day": round(statistics.mean(v[0] for v in vs), 2),
                           "ships_per_day": round(statistics.mean(v[1] for v in vs), 2), "days": len(vs)}
                          for m, vs in sorted(monthly.items())]}
        if cid == 3:
            cp["daylight"] = daylight(series)
            cp["size"] = size_signal(series)
            cp["anomaly"] = anomaly(series)
            cp["coverage"] = coverage(series)
            cp["ledger"] = ledger_check(series)
        out["chokepoints"][str(cid)] = cp
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--csv", required=True, help="PortWatch Daily Chokepoints Data, downloaded by hand")
    ap.add_argument("--out", default="portwatch_research.json")
    a = ap.parse_args()
    data = load(a.csv)
    if 3 not in data:
        raise SystemExit("no Bosporus Strait rows (chokepoint 3) in the file")
    res = analyse(data)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    b = res["chokepoints"]["3"]
    dl, lg = b["daylight"], b["ledger"]
    print(f"Bosporus: {b['days']} days {b['first_day']}..{b['last_day']}; tankers/day {dl.get('tankers_per_day_mean')} "
          f"(Dec-Jan {dl.get('dec_jan_mean')}, Jun-Jul {dl.get('jun_jul_mean')}); "
          f"{dl.get('slope_tankers_per_daylight_hour')} per daylight hour, r={dl.get('pearson_r')}")
    sz = b["size"]
    if "years" in sz:
        print(f"  size: {sz['t_per_tanker_mean']:,} t per tanker transit; {sz['slope_t_per_daylight_hour']:+,} t per "
              f"daylight hour, r={sz['pearson_r']}")
        for y in sz["years"]:
            print(f"    {y['year']}/{y['year'] + 1}: summer {y['summer_t_per_tanker']:,} t, winter {y['winter_t_per_tanker']:,} t "
                  f"({y['winter_vs_summer_pct']:+} %)")
    else:
        print(f"  size: {sz.get('note')}")
    for a_ in b["anomaly"]:
        print(f"  {a_['month']}: {a_['tankers_per_day']} tankers/day vs {a_['earlier_years_mean']} in earlier years "
              f"({a_['change_pct']:+} %)")
    for c in b["coverage"]:
        print(f"  coverage {c['year']}: PortWatch {c['portwatch_total']:,} of official {c['official']:,} ({c['share']:.0%})")
    print(f"  ledger: {lg['n']} reports with a full window; Spearman deficit vs delay {lg['spearman_deficit_vs_delay']}")
    for r in lg["reports"]:
        print(f"    {r['date']} {r['metric']} {r['reported_days']} d: {r['tankers_14d']} tankers in 14 d "
              f"vs median {r['baseline_median_14d']} ({r['deficit_pct']:+} % short)")
    print(f"Written {a.out}. {ATTRIBUTION}")


if __name__ == "__main__":
    main()
