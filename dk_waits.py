"""
Batimetrix - waiting at anchor in Danish waters, from three consecutive days of the Danish Maritime
Authority's historical AIS: how well a ship's own "At anchor" status and a speed-only rule find a wait,
and how long large ships waited, by type and length.

Why: Tirion has to know when a ship is waiting, not only that it is slow. In Finland (the
/arrivals page) waits come from snapshots minutes to hours apart, and waiting_baltic.py trusts
the ship's AIS status. The Danish files hold every position of every ship, one file per day, so here
both can be checked. Three days are read together, joined per ship, because most waits outlast a day.
  1. Labels    per ship-hour, from the ship's own status: "At anchor" (most reports in the hour)
               = waiting; "Moored", or "Under way using engine" at 3 kn or more = not waiting;
               anything else is left out (the status is what is in doubt).
  2. Quays     cells of 0.02 degree where ships said "Moored" more than twice as often as "At anchor",
               kept day by day in dk/quays.json and added up over the runs (2 ship-days make a quay):
               a stop there is at a quay, not a wait at anchor. The days being scored never draw their
               own map: it comes from earlier runs and from the ships the rule is fitted on.
  3. Detector  speed and position only: below SOG_MAX knots, within RADIUS_NM of where it
               stopped, for at least MIN_H hours, optionally outside the berth cells. Every
               setting on a small grid is fitted on half of the ships (even keys) and the chosen
               one is scored on the other half, so the score is not on the ships it was fitted on.
  4. Status    of the long stops outside berths, the share of ship-hours the ship itself
               reported as "At anchor": what a status-only detector would see.
  5. Waits     with the chosen setting, ships of 100 m and more: count, median and 90th
               percentile hours by type and length band, hour of day they began (UTC), and the
               0.1-degree cells where they waited, each with the nearest named place.
Only aggregates leave the machine: no MMSI, IMO, name or call sign, no track, no single wait.
A group or a cell is shown only when at least MIN_SHIPS different ships are in it.

Data: http://aisdata.ais.dk/ (daily aisdk-YYYY-MM-DD.zip, about 600 MB, published about 3 days after the
day; the page lists the files from its S3 bucket, which is asked directly). "Contains data from the Danish Maritime
Authority that is used in accordance with the conditions for the use of Danish public data."
(commercial and non-commercial use allowed; no suggestion that the Authority approves Tirion.)

  python dk_waits.py --out aisbranch                      (the 3 newest days, unless the newest is done)
  python dk_waits.py --day 2026-12-20 --out aisbranch     (the 3 days ending that day, even if done)
  python dk_waits.py --zip aisdk-2026-12-19.zip aisdk-2026-12-20.zip --out aisbranch
Writes <out>/dk/<last day>.json and <out>/dk/latest.json (schema tirion.dk-waits/1). Standard library only.
"""
import argparse
import csv
import html
import io
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
import urllib.robotparser
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

INDEX = os.environ.get("DK_AIS_INDEX", "http://aisdata.ais.dk/")
LISTING = os.environ.get("DK_AIS_LIST", "http://aisdata.ais.dk.s3.eu-central-1.amazonaws.com/")
ATTRIBUTION = ("Contains data from the Danish Maritime Authority that is used in accordance with the conditions "
               "for the use of Danish public data.")
TERMS_URL = "https://dma.dk/safety-at-sea/navigational-information/download-data/conditions-for-the-use-of-data"
UA = "Batimetrix-Tirion/1.0 (+https://github.com/Batimetrix/batimetrix)"
TYPES = ("Tanker", "Cargo")
MIN_LEN_M = 100
STEP_S = 300                  # one position per ship per 5 minutes: waits last hours
GAP_S = 7200                  # a gap of more than 2 h in a ship's reports ends a stop
BERTH_DEG = 0.02
CELL_DEG = 0.1
MIN_SHIPS = 3
QUAYS_SCHEMA = "tirion.dk-quays/1"
QUAY_KEEP_D = 400             # quays move rarely; a day older than this leaves the map
EDGE_S = 1800                 # a stop within 30 min of the window's start or end may be cut by it
DAYS = 3                      # consecutive days read per run: most waits are longer than one day
GRID = [(s, h, r, b) for s in (0.3, 0.5, 1.0, 2.0) for h in (1.0, 2.0) for r in (0.5, 1.0) for b in (False, True)]
PAGE_RULE = (2.0, 1.0, 1.0, True)    # "slower than 2 kn" as /arrivals uses it (before the quay), held for an hour
BANDS = [(100, 150, "100-149 m"), (150, 200, "150-199 m"), (200, 250, "200-249 m"), (250, 10_000, "250 m+")]
PLACES = [("Skagen", 57.72, 10.59), ("Frederikshavn", 57.44, 10.54), ("Hirtshals", 57.59, 9.96),
          ("Aalborg", 57.05, 9.92), ("Grenaa", 56.41, 10.92), ("Aarhus", 56.15, 10.22),
          ("Fredericia", 55.56, 9.75), ("Nyborg", 55.31, 10.79), ("Korsør", 55.33, 11.14),
          ("Kalundborg", 55.68, 11.09), ("Copenhagen", 55.69, 12.60), ("Helsingør", 56.04, 12.61),
          ("Køge", 55.46, 12.20), ("Gedser", 54.57, 11.93), ("Rødby", 54.65, 11.35),
          ("Rønne", 55.10, 14.70), ("Esbjerg", 55.47, 8.44), ("Gothenburg", 57.70, 11.90),
          ("Malmö", 55.61, 13.00), ("Trelleborg", 55.37, 13.15), ("Rostock", 54.18, 12.10),
          ("Kiel", 54.36, 10.17), ("Lübeck-Travemünde", 53.96, 10.87), ("Swinoujscie", 53.91, 14.25)]


# ---------- the site ----------

def _get(url, timeout=60, opener=urllib.request.urlopen):
    with opener(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
        return r.read()


def allowed(url, opener=urllib.request.urlopen):
    """robots.txt of the host; a missing robots.txt allows everything."""
    p = urllib.parse.urlsplit(url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        rp.parse(_get(f"{p.scheme}://{p.netloc}/robots.txt", 30, opener).decode("utf-8", "replace").splitlines())
    except Exception:  # noqa: no robots.txt (404) or no answer
        return True
    return rp.can_fetch(UA, url)


def _s3_keys(prefix, listing, opener):
    """Keys under prefix in the bucket listing (S3 ListObjectsV2 XML, followed across pages)."""
    keys, token = [], None
    for _ in range(20):
        q = {"list-type": "2", "prefix": prefix}
        if token:
            q["continuation-token"] = token
        xml = _get(listing + "?" + urllib.parse.urlencode(q), 60, opener).decode("utf-8", "replace")
        keys += [html.unescape(k) for k in re.findall(r"<Key>([^<]+)</Key>", xml)]
        m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", xml)
        if "<IsTruncated>true</IsTruncated>" not in xml or not m:
            break
        token = html.unescape(m.group(1))
    return keys


def _days(names, base):
    return [(m.group(1), urllib.parse.urljoin(base, n)) for n in names
            if (m := re.search(r"aisdk[-_](\d{4}-\d{2}-\d{2})\.zip$", n, re.I))]


def daily_files(index=INDEX, listing=LISTING, opener=urllib.request.urlopen, today=None):
    """[(day, url)] of the daily files, oldest first. The archive page draws its list in the browser
    from the S3 bucket, so the bucket listing is asked for this month and the three before it (the
    files sit at the root, some older ones in year folders). If that gives nothing, the page's own
    links are tried, and last the daily file names of the past three weeks are asked for one by one."""
    today = today or datetime.now(timezone.utc).date()
    found, tried = [], []
    y, m = today.year, today.month
    for i in range(4):
        for pre in (f"aisdk-{y}-{m:02d}-", f"{y}/aisdk-{y}-{m:02d}-"):
            try:
                found += _days(_s3_keys(pre, listing, opener), index)
            except Exception as e:  # noqa: try the next way
                tried.append(f"{pre}: {type(e).__name__}")
        if found and i >= 1:              # two months, so the days before a month's first file are there too
            return sorted(set(found))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    try:
        page = _get(index, 60, opener).decode("utf-8", "replace")
        found = _days(re.findall(r'href\s*=\s*["\']([^"\']+)["\']', page, re.I), index)
    except Exception as e:  # noqa
        tried.append(f"page: {type(e).__name__}")
    if found:
        return sorted(set(found))
    for back in range(2, 22):
        day = (today - timedelta(days=back)).isoformat()
        url = urllib.parse.urljoin(index, f"aisdk-{day}.zip")
        try:
            with opener(urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA}), timeout=30) as r:
                if r.status == 200:
                    return [(day, url)]
        except Exception:  # noqa: not there (yet)
            pass
    raise RuntimeError(f"no daily aisdk-YYYY-MM-DD.zip found via {listing}, {index} or by name; tried {tried[:6]}")


def download(url, path, opener=urllib.request.urlopen):
    t0, n = time.time(), 0
    with opener(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=900) as r, open(path, "wb") as f:
        while b := r.read(1 << 20):
            f.write(b)
            n += len(b)
    print(f"  downloaded {n / 1e6:.0f} MB in {time.time() - t0:.0f} s", flush=True)


# ---------- reading ----------

def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        try:
            x = float(str(v).replace(",", "."))      # decimal commas in ;-separated files
        except ValueError:
            return None
    return x if math.isfinite(x) else None


STATUS = {"At anchor": "A", "Moored": "M", "Under way using engine": "U"}


def read_tracks(zip_path, state=None, min_len=MIN_LEN_M, step_s=STEP_S):
    """Adds one day's file to state["tracks"]: {key: {"type", "len", "pts": [(t, lat, lon, sog, status)]}}
    for Class A tankers and cargo ships of min_len m and more, at most one position per step_s.
    status: A at anchor, M moored, U under way using engine, O other. Several consecutive days go into
    the same state, so a wait across midnight stays one wait. The key is a counter: the MMSI is held
    only in memory while reading, to join the days, and is never written."""
    st = state if state is not None else {"ids": {}, "tracks": {}, "last": {}, "day0": {}, "rows": 0}
    ids, tracks, last, day0 = st["ids"], st["tracks"], st["last"], st["day0"]
    rows = kept = 0
    with zipfile.ZipFile(zip_path) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(name) as raw:
            txt = io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline="")
            first = txt.readline()
            delim = ";" if first.count(";") > first.count(",") else ","
            head = [h.strip().lstrip("#").strip().lower() for h in next(csv.reader([first], delimiter=delim))]
            rd = csv.reader(txt, delimiter=delim)
            ix = {k: head.index(k) for k in ("timestamp", "type of mobile", "mmsi", "latitude", "longitude",
                                               "navigational status", "sog", "ship type", "length")}
            need = max(ix.values())
            i_mob, i_typ, i_len, i_ts, i_mm = ix["type of mobile"], ix["ship type"], ix["length"], ix["timestamp"], ix["mmsi"]
            for r in rd:
                rows += 1
                if len(r) <= need or r[i_mob] != "Class A" or r[i_typ] not in TYPES:
                    continue
                ln = _f(r[i_len])
                if ln is None or ln < min_len:
                    continue
                ts = r[i_ts]                               # dd/mm/yyyy HH:MM:SS
                d = day0.get(ts[:10])
                if d is None:
                    try:
                        d = day0[ts[:10]] = datetime.strptime(ts[:10], "%d/%m/%Y").replace(tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        continue
                try:
                    t = d + int(ts[11:13]) * 3600 + int(ts[14:16]) * 60 + int(ts[17:19])
                except ValueError:
                    continue
                k = ids.setdefault(r[i_mm], len(ids))
                if t - last.get(k, -1e18) < step_s:
                    continue
                lat, lon, sog = _f(r[ix["latitude"]]), _f(r[ix["longitude"]]), _f(r[ix["sog"]])
                if lat is None or lon is None or sog is None or not (50 < lat < 62 and 0 < lon < 20) or not 0 <= sog <= 40:
                    continue
                last[k] = t
                tr = tracks.setdefault(k, {"type": r[i_typ], "len": ln, "pts": []})
                tr["pts"].append((t, lat, lon, sog, STATUS.get(r[ix["navigational status"]], "O")))
                kept += 1
    for tr in tracks.values():
        tr["pts"].sort()
    st["rows"] += rows
    print(f"  {os.path.basename(zip_path)}: {rows:,} rows read; {kept:,} positions kept; "
          f"{len(tracks):,} ships of {min_len} m+ so far", flush=True)
    return st


# ---------- detecting ----------

def _nm(a, b, c, d):
    return 60.0 * math.hypot(c - a, (d - b) * math.cos(math.radians((a + c) / 2)))


def _cell(lat, lon, deg):
    return (math.floor(lat / deg), math.floor(lon / deg))


def day_quays(tracks, keys=None):
    """{day: {cell: ships}} of the 0.02-degree cells where, on that day, ships said Moored more than twice
    as often as At anchor (ships: how many different ships said Moored there that day)."""
    m, a, ships = defaultdict(Counter), defaultdict(Counter), defaultdict(lambda: defaultdict(set))
    for k, tr in tracks.items():
        if keys is not None and k not in keys:
            continue
        for t, lat, lon, _, st in tr["pts"]:
            if st not in ("A", "M"):
                continue
            d, c = int(t // 86400), _cell(lat, lon, BERTH_DEG)
            if st == "M":
                m[d][c] += 1
                ships[d][c].add(k)
            else:
                a[d][c] += 1
    iso = lambda d: datetime.fromtimestamp(d * 86400, timezone.utc).strftime("%Y-%m-%d")
    return {iso(d): {c: len(ships[d][c]) for c in m[d] if m[d][c] > 2 * a[d][c]} for d in m}


def quay_cells(days_map):
    """A quay: a cell with at least 2 ship-days of Moored over all the days in the map."""
    tot = Counter()
    for cells in days_map.values():
        for c, n in cells.items():
            tot[c] += n
    return {c for c, n in tot.items() if n >= 2}


def load_quays(path):
    """The quay map of earlier runs ({day: {cell: ships}}); empty if there is none."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("schema") != QUAYS_SCHEMA:
            return {}
        return {day: {(int(i), int(j)): int(n) for i, j, n in cells} for day, cells in d.get("days", {}).items()}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def save_quays(path, days_map):
    """Writes the map, keeping the QUAY_KEEP_D days before the newest."""
    if not days_map:
        return
    newest = max(days_map)
    lim = (datetime.strptime(newest, "%Y-%m-%d") - timedelta(days=QUAY_KEEP_D)).strftime("%Y-%m-%d")
    keep = {d: v for d, v in sorted(days_map.items()) if d >= lim}
    out = {"schema": QUAYS_SCHEMA, "deg": BERTH_DEG,
           "rule": "cell i,j covers lat i*deg..(i+1)*deg, lon j*deg..(j+1)*deg; listed for a day when ships said "
                   "Moored there more than twice as often as At anchor; a quay when its ship-days add up to 2 or more",
           "attribution": ATTRIBUTION, "quays": len(quay_cells(keep)),
           "days": {d: sorted([i, j, n] for (i, j), n in v.items()) for d, v in keep.items()}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def stops(pts, sog_max, min_h, radius_nm, berths=None):
    """Stretches below sog_max knots within radius_nm of where the ship stopped, at least min_h hours,
    with no gap over GAP_S, and (with berths) not starting in a berth cell: [(i0, i1)] into pts."""
    out, i, n = [], 0, len(pts)
    while i < n:
        if pts[i][3] > sog_max:
            i += 1
            continue
        j = i
        while (j + 1 < n and pts[j + 1][3] <= sog_max and pts[j + 1][0] - pts[j][0] <= GAP_S
               and _nm(pts[i][1], pts[i][2], pts[j + 1][1], pts[j + 1][2]) <= radius_nm):
            j += 1
        if pts[j][0] - pts[i][0] >= min_h * 3600 and not (berths and _cell(pts[i][1], pts[i][2], BERTH_DEG) in berths):
            out.append((i, j))
        i = j + 1
    return out


def hour_labels(pts):
    """{hour: "A" (at anchor) / "M" (moored) / "U" (under way at 3 kn+)} for the hours the status settles."""
    by = defaultdict(list)
    for t, _, _, sog, st in pts:
        by[int(t // 3600)].append((st, sog))
    lab = {}
    for h, v in by.items():
        c = Counter(s for s, _ in v)
        if c["A"] * 2 > len(v):
            lab[h] = "A"
        elif c["M"] * 2 > len(v):
            lab[h] = "M"
        elif c["U"] * 2 > len(v) and sum(x for _, x in v) / len(v) >= 3.0:
            lab[h] = "U"
    return lab


def hit_hours(pts, spans):
    """The hours in which most of the ship's positions lie inside one of the stops."""
    tot, ins = Counter(), Counter()
    for q in pts:
        tot[int(q[0] // 3600)] += 1
    for i0, i1 in spans:
        for q in pts[i0:i1 + 1]:
            ins[int(q[0] // 3600)] += 1
    return {h for h, c in ins.items() if c * 2 > tot[h]}


def score(tracks, keys, setting, berths):
    """Precision, recall and F1 of one setting against the ships' own status, per labelled ship-hour;
    the false waits split into ships that said Moored (a quay not on the map) and ships under way."""
    tp = fp_m = fp_u = fn = tn = 0
    for k in keys:
        pts = tracks[k]["pts"]
        lab = hour_labels(pts)
        if not lab:
            continue
        hit = hit_hours(pts, stops(pts, *setting[:3], berths if setting[3] else None))
        for h, lb in lab.items():
            p = h in hit
            if lb == "A":
                tp += p
                fn += not p
            else:
                fp_m += p and lb == "M"
                fp_u += p and lb == "U"
                tn += not p
    fp = fp_m + fp_u
    pr = tp / (tp + fp) if tp + fp else 0.0
    rc = tp / (tp + fn) if tp + fn else 0.0
    return {"sog_max_kn": setting[0], "min_hours": setting[1], "radius_nm": setting[2], "outside_berths": setting[3],
            "precision": round(pr, 3), "recall": round(rc, 3),
            "f1": round(2 * pr * rc / (pr + rc), 3) if pr + rc else 0.0,
            "ship_hours_waiting": tp + fn, "ship_hours_not": fp + tn,
            "false_waits_at_quays_share": round(fp_m / fp, 3) if fp else None}


def band(ln):
    return next(b for lo, hi, b in BANDS if lo <= ln < hi)


def place(lat, lon):
    nm_, nme = min((_nm(lat, lon, a, b), n) for n, a, b in PLACES)
    return nme, round(nm_)


def _q(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def _share(c, keys):
    n = sum(c.values())
    return {k: round(c[k] / n, 3) for k in keys} if n else {k: None for k in keys}


def analyse(tracks, days, history=None):
    """days: the consecutive days read (YYYY-MM-DD), or one day. history: the quay map of earlier runs
    ({day: {cell: ships}}); its entries for the days read now are left out, so the ships scored here
    never helped draw the map they are scored with. Returns the result; res["_quays"] is the new map."""
    days = sorted([days] if isinstance(days, str) else days)
    keys = sorted(tracks)
    fit, test = [k for k in keys if k % 2 == 0], [k for k in keys if k % 2 == 1]
    hist = {d: v for d, v in (history or {}).items() if d not in days}
    q_fit, q_all = day_quays(tracks, set(fit)), day_quays(tracks)
    b_hist, b_run = quay_cells(hist), quay_cells(q_fit)
    b_fit, b_all = quay_cells({**hist, **q_fit}), quay_cells({**hist, **q_all})
    grid = [score(tracks, fit, s, b_fit) for s in GRID]
    best = max(grid, key=lambda g: (g["f1"], g["precision"]))
    chosen = (best["sog_max_kn"], best["min_hours"], best["radius_nm"], best["outside_berths"])
    held = score(tracks, test, chosen, b_fit)
    rule = score(tracks, test, PAGE_RULE, b_fit)
    held_run = score(tracks, test, chosen, b_run) if hist else None

    # the waits, with the chosen setting and the berth cells of all ships
    w0 = datetime.strptime(days[0], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    w1 = datetime.strptime(days[-1], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() + 86400
    groups, cells, starts = defaultdict(lambda: {"h": [], "ships": set()}), defaultdict(lambda: {"h": 0.0, "ships": set()}), [0] * 24
    st_h, st_band, st_ships = Counter(), defaultdict(Counter), defaultdict(set)
    cut = n_waits = 0
    for k in keys:
        tr = tracks[k]
        pts = tr["pts"]
        spans = stops(pts, *chosen[:3], b_all if chosen[3] else None)
        for i0, i1 in spans:
            h = (pts[i1][0] - pts[i0][0]) / 3600
            n_waits += 1
            cut += pts[i0][0] - w0 < EDGE_S or w1 - pts[i1][0] < EDGE_S
            g = groups[(tr["type"], band(tr["len"]))]
            g["h"].append(h)
            g["ships"].add(k)
            c = _cell(pts[i0][1], pts[i0][2], CELL_DEG)
            cells[c]["h"] += h
            cells[c]["ships"].add(k)
            if pts[i0][0] - w0 >= EDGE_S:
                starts[int((pts[i0][0] - w0) // 3600) % 24] += 1
        # what the ships themselves said in the hours of their stops away from known quays
        off = [sp for sp in spans if not (b_all and _cell(pts[sp[0]][1], pts[sp[0]][2], BERTH_DEG) in b_all)]
        lab = hour_labels(pts)
        for hh in hit_hours(pts, off):
            s = {"A": "anchor", "M": "moored"}.get(lab.get(hh), "other")
            st_h[s] += 1
            st_band[band(tr["len"])][s] += 1
            st_ships[band(tr["len"])].add(k)
    rows_out, hidden = [], 0
    cap = 24.0 * len(days)
    for (typ, b), g in sorted(groups.items(), key=lambda kv: (kv[0][0], [x[2] for x in BANDS].index(kv[0][1]))):
        if len(g["ships"]) < MIN_SHIPS:
            hidden += 1
            continue
        rows_out.append({"type": typ, "length": b, "ships": len(g["ships"]), "waits": len(g["h"]),
                         "median_h": round(statistics.median(g["h"]), 1), "p90_h": round(_q(g["h"], 0.9), 1),
                         "ship_hours": round(sum(g["h"]), 1)})
    top = []
    for c, v in sorted(cells.items(), key=lambda cv: -cv[1]["h"]):
        if len(v["ships"]) < MIN_SHIPS:
            continue
        lat, lon = round((c[0] + 0.5) * CELL_DEG, 2), round((c[1] + 0.5) * CELL_DEG, 2)
        nme, d = place(lat, lon)
        top.append({"lat": lat, "lon": lon, "near": nme, "near_nm": d, "ships": len(v["ships"]),
                    "ship_hours": round(v["h"], 1)})
        if len(top) == 15:
            break

    def status_block(c):
        sh = _share(c, ("anchor", "moored", "other"))
        wait = c["anchor"] + c["other"]
        return {"said_at_anchor_share": sh["anchor"], "said_moored_share": sh["moored"], "said_other_share": sh["other"],
                "waits_without_anchor_status_share": round(c["other"] / wait, 3) if wait else None}
    return {"schema": "tirion.dk-waits/1", "day": days[-1], "days": days,
            "made_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "Danish Maritime Authority, historical AIS", "attribution": ATTRIBUTION, "terms": TERMS_URL,
            "sample": {"ships": len(keys), "min_length_m": MIN_LEN_M, "types": list(TYPES), "step_min": STEP_S // 60,
                       "berth_cells": len(b_all), "berth_cells_fit": len(b_fit), "berth_cells_history": len(b_hist),
                       "quay_map_days": len(set(hist) | set(q_all)), "hours": round((w1 - w0) / 3600)},
            "detector": {
                "label": "the ship's own AIS status per hour: At anchor = waiting; Moored, or under way at 3 kn+ = not",
                "fitted_on": "even ship keys", "scored_on": "odd ship keys",
                "chosen": {k: best[k] for k in ("sog_max_kn", "min_hours", "radius_nm", "outside_berths")},
                "fit": {k: best[k] for k in ("precision", "recall", "f1")},
                "held_out": held, "page_rule": rule,
                "held_out_this_run_map_only": {k: held_run[k] for k in ("precision", "recall", "f1")} if held_run else None,
                "grid": grid},
            "status": {"stop_hours_outside_berths": sum(st_h.values()), **status_block(st_h),
                       "by_length": [{"length": b, "hours": sum(st_band[b].values()), **status_block(st_band[b])}
                                     for _, _, b in BANDS if sum(st_band[b].values()) >= 20 and len(st_ships[b]) >= MIN_SHIPS]},
            "waits": {"total": n_waits, "cut_by_window_edge": cut, "longest_possible_h": cap, "by_type_length": rows_out,
                      "groups_hidden_fewer_than_3_ships": hidden, "starts_by_hour_utc": starts, "cells": top},
            "note": "Aggregates only. A group or cell is shown when at least 3 different ships are in it. "
                    "Waits are cut at the edges of the days read, so the longest are counted short.",
            "_quays": {**hist, **q_all}}


def write(res, out):
    d = os.path.join(out, "dk")
    os.makedirs(d, exist_ok=True)
    save_quays(os.path.join(d, "quays.json"), res.pop("_quays", None) or {})
    for p in (os.path.join(d, f"{res['day']}.json"), os.path.join(d, "latest.json")):
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1, allow_nan=False)
        os.replace(tmp, p)


def summary(res):
    d, s, w = res["detector"], res["status"], res["waits"]
    c, h, r = d["chosen"], d["held_out"], d["page_rule"]
    out = [f"DK waits {res['days'][0]} .. {res['days'][-1]} ({res['sample']['hours']} h): {res['sample']['ships']} ships of "
           f"{res['sample']['min_length_m']} m+; quay cells {res['sample']['berth_cells']} ({res['sample']['berth_cells_fit']} for scoring, "
           f"{res['sample']['berth_cells_history']} from earlier runs; map {res['sample']['quay_map_days']} days)",
           f"  detector: SOG <= {c['sog_max_kn']} kn, >= {c['min_hours']} h, within {c['radius_nm']} nm, "
           f"outside berths {c['outside_berths']}; held out: precision {h['precision']}, recall {h['recall']}, F1 {h['f1']} "
           f"({h['ship_hours_waiting']} waiting / {h['ship_hours_not']} not; false waits at quays {h['false_waits_at_quays_share']})",
           (f"  with this run's quays only: precision {d['held_out_this_run_map_only']['precision']}, "
            f"recall {d['held_out_this_run_map_only']['recall']}" if d.get("held_out_this_run_map_only") else "  (no earlier quay map yet)"),
           f"  page rule (slower than 2 kn for 1 h, outside quays): precision {r['precision']}, recall {r['recall']}, F1 {r['f1']}",
           f"  stops outside known quays: {s['stop_hours_outside_berths']} ship-hours; said At anchor {s['said_at_anchor_share']}, "
           f"Moored {s['said_moored_share']}, other {s['said_other_share']}; waits without the status {s['waits_without_anchor_status_share']}"]
    out += [f"    {x['length']:>9}: {x['hours']} h, At anchor {x['said_at_anchor_share']}, without status {x['waits_without_anchor_status_share']}"
            for x in s["by_length"]]
    out += [f"  waits: {w['total']} ({w['cut_by_window_edge']} touch the edges of the {w['longest_possible_h']:.0f} h read)"]
    out += [f"    {x['type']:6} {x['length']:>9}: {x['ships']:3} ships, {x['waits']:3} waits, median {x['median_h']} h, "
            f"p90 {x['p90_h']} h" for x in w["by_type_length"]]
    out += [f"    near {x['near']} ({x['near_nm']} nm): {x['ships']} ships, {x['ship_hours']} ship-hours" for x in w["cells"][:6]]
    return "\n".join(out)


def _day(name):
    m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(name))
    if not m:
        sys.exit(f"{name}: the zip name must hold its day (aisdk-YYYY-MM-DD.zip)")
    return m.group(1)


def main():
    ap = argparse.ArgumentParser(description="Waiting at anchor in Danish waters, aggregates only.")
    ap.add_argument("--zip", nargs="+", help="downloaded consecutive aisdk-YYYY-MM-DD.zip (else the newest days on the site)")
    ap.add_argument("--out", required=True, help="folder that gets dk/<last day>.json and dk/latest.json")
    ap.add_argument("--day", help="YYYY-MM-DD: the last day to read, instead of the newest listed")
    ap.add_argument("--days", type=int, default=DAYS, help=f"consecutive days to read (default {DAYS})")
    ap.add_argument("--keep", action="store_true", help="keep the downloaded zips")
    a = ap.parse_args()
    t0 = time.time()
    state = None
    if a.zip:
        days = sorted(_day(z) for z in a.zip)
        for z in sorted(a.zip, key=_day):
            state = read_tracks(z, state)
    else:
        for host in (INDEX, LISTING):
            if not allowed(host):
                sys.exit(f"robots.txt of {host} does not allow this reader; stopping")
        files = daily_files()
        print(f"Danish AIS: {len(files)} daily files listed, {files[0][0]} .. {files[-1][0]}", flush=True)
        last = a.day or files[-1][0]
        if last not in {f[0] for f in files}:
            sys.exit(f"{last} is not listed; newest is {files[-1][0]}")
        if not a.day and os.path.exists(os.path.join(a.out, "dk", f"{last}.json")):
            print(f"{last} is already done; nothing to do")
            return 0
        want = {(datetime.strptime(last, "%Y-%m-%d") - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(a.days)}
        pick = [f for f in files if f[0] in want]
        if len(pick) < a.days and len(files) < 32:   # the listing covers only part of a month: ask by name
            pick = sorted(set(pick) | {(d, urllib.parse.urljoin(INDEX, f"aisdk-{d}.zip")) for d in want})
        days = []
        for day, url in sorted(pick):
            tmpdir = os.environ.get("RUNNER_TEMP") or "/tmp"
            os.makedirs(tmpdir, exist_ok=True)
            path = os.path.join(tmpdir, f"aisdk-{day}.zip")
            print(f"  {url}", flush=True)
            try:
                download(url, path)
            except Exception as e:  # noqa: the same object straight from the bucket
                alt = LISTING + url[len(INDEX):] if url.startswith(INDEX) else None
                try:
                    if not alt:
                        raise
                    print(f"  {type(e).__name__}: {e}; trying {alt}", flush=True)
                    download(alt, path)
                except Exception as e2:  # noqa: a missing day shortens the window, it does not stop the run
                    print(f"  {day} not read ({type(e2).__name__}: {e2})", flush=True)
                    continue
            state = read_tracks(path, state)
            days.append(day)
            if not a.keep:
                os.remove(path)
        if last not in days:
            sys.exit(f"the last day {last} could not be read")
    state.pop("ids", None)                  # the MMSI join is not needed past this point
    res = analyse(state["tracks"], days, load_quays(os.path.join(a.out, "dk", "quays.json")))
    write(res, a.out)
    print(summary(res))
    print(f"  ({time.time() - t0:.0f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
