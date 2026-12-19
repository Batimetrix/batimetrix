"""
Batimetrix - Baltic AIS sampler (data for validating the wave/wind/current model).

Takes ONE snapshot of cargo ships and tankers under way in Finnish waters, plus those
at anchor (AIS status 1, any speed: the raw data of the "Waiting" object, see
waiting_baltic.py), from Fintraffic's open AIS API (Digitraffic) as a small CSV.gz:
    <out>/<YYYY-MM-DD>/<HHMM>.csv.gz      (UTC)
validate_baltic.py later compares the ships' speeds with the model.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
        https://creativecommons.org/licenses/by/4.0/
Changes made: only cargo ships and tankers under way or at anchor are kept, joined
with their static data (type, size, draught); positions rounded to 5 decimals.

Usage:  python fetch_baltic_ais.py --out aisbranch/ais
Standard library only. On a network error it prints SKIP and writes nothing (exit 0),
so a short outage at Digitraffic does not fail the workflow.
"""
import argparse
import csv
import gzip
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://meri.digitraffic.fi/api/ais/v1"
USER = "Batimetrix/baltic-validation"        # Digitraffic asks every app to name itself
BOX = (17.0, 58.0, 31.0, 66.0)               # lon0, lat0, lon1, lat1 (Finnish AIS coverage)
FRESH_S = 15 * 60                            # keep positions received in the last 15 min
MIN_SOG = 3.0
MAX_SOG = 40.0                               # 102.3 = not available
SHIP_TYPES = range(70, 90)                   # 70-79 cargo, 80-89 tanker
NAV_SKIP = {5, 6}                            # moored, aground
AT_ANCHOR = 1                                # kept at any speed (waiting ships)
FIELDS = ["t", "mmsi", "imo", "lat", "lon", "sog", "cog", "hdg", "nav",
          "type", "len", "beam", "draught_dm"]
ATTRIBUTION = "Source: Fintraffic / digitraffic.fi, license CC 4.0 BY"

README = f"""# Baltic validation data (Batimetrix)

- `ais/`: snapshots of cargo ships and tankers under way (and at anchor, nav = 1) in
  Finnish waters, taken about every 20 minutes by `fetch_baltic_ais.py`, used to check the
  Batimetrix wave/wind/current model against real ship speeds (`validate_baltic.py`) and to
  measure waiting at anchor before port (`waiting_baltic.py`) and what arriving just in time
  would have saved (`arrivals_baltic.py`); reports in `validation/`.
- `portcalls/`: port calls at Finnish ports (estimated and actual arrival/departure times),
  fetched about hourly by `fetch_portcalls.py`; only new or changed records are written.
- `forecasts/`: the recommendation log (`baltic_forecast_log.py`, twice a day): for each route
  in `forecasts/routes.json`, the forecast extra voyage time of every departure hour for 72 h,
  as known when issued. Rows are never changed afterwards. `forecasts/latest.json` is a copy of
  the newest rows for the site's departure bulletin and is replaced every run. Contains
  modified ECMWF IFS open data (CC BY 4.0) and E.U. Copernicus Marine Service Information.

{ATTRIBUTION} - https://www.digitraffic.fi/en/marine-traffic/
License: https://creativecommons.org/licenses/by/4.0/
Changes: filtered to cargo ships and tankers under way, joined with static data,
positions rounded to 5 decimals. Provided as is, without warranty.

ais/ columns: t (UTC epoch s, time received), mmsi, imo, lat, lon, sog (kn), cog (deg),
hdg (deg, empty = not available), nav (AIS navigational status), type (AIS ship type),
len and beam (m, from AIS reference points), draught_dm (AIS draught, decimetres).

portcalls/ columns: seen_utc (when we fetched it), port_call_id, updated_utc, imo, mmsi,
vessel_type, port, prev_port, next_port (UN/LOCODE), area, berth, with_cargo, and for each of
eta / ata / etd / atd: the time, its source (_src) and when it was recorded (_rec).
Not kept: names of ships, agents or masters, crew and passenger counts, free text.
"""


def get_json(path, params=None, timeout=60, tries=3):
    url = (path if path.startswith("http") else BASE + path) + ("?" + urlencode(params) if params else "")
    req = Request(url, headers={"Digitraffic-User": USER, "Accept-Encoding": "gzip",
                                "Accept": "application/json"})
    last = None
    for i in range(tries):
        try:
            with urlopen(req, timeout=timeout) as r:
                raw = r.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
        except HTTPError as e:
            if 400 <= e.code < 500 and e.code != 429:
                raise                      # a wrong request does not get better by retrying
            last = e
        except (URLError, TimeoutError, ValueError, OSError) as e:
            last = e
        time.sleep(5 * (i + 1))
    raise last


def fetch(now_s):
    try:
        locs = get_json("/locations", {"from": int((now_s - FRESH_S) * 1000)})
    except HTTPError as e:
        if e.code != 400:
            raise
        locs = get_json("/locations")      # in case the time filter is refused
    vessels = get_json("/vessels")
    return locs, vessels


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _dims(v):
    a, b = _num(v.get("referencePointA")), _num(v.get("referencePointB"))
    c, d = _num(v.get("referencePointC")), _num(v.get("referencePointD"))
    length = a + b if a is not None and b is not None and 0 < a + b <= 460 else None
    beam = c + d if c is not None and d is not None and 0 < c + d <= 70 else None
    return length, beam


def select(locs, vessels, now_s):
    """Rows for cargo ships / tankers under way (or at anchor) inside BOX, fresh position."""
    meta = {}
    for v in vessels or []:
        m = v.get("mmsi")
        if m is not None:
            meta[int(m)] = v
    rows, stats = [], {"positions": 0, "fresh_in_box": 0, "at_anchor": 0}
    lon0, lat0, lon1, lat1 = BOX
    for f in (locs or {}).get("features", []):
        stats["positions"] += 1
        p = f.get("properties") or {}
        try:
            lon, lat = f["geometry"]["coordinates"][:2]
            mmsi = int(p.get("mmsi", f.get("mmsi")))
            t = float(p["timestampExternal"]) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        if not (lon0 <= lon <= lon1 and lat0 <= lat <= lat1) or now_s - t > FRESH_S:
            continue
        stats["fresh_in_box"] += 1
        v = meta.get(mmsi)
        if v is None:
            continue
        try:
            stype = int(v.get("shipType"))
        except (TypeError, ValueError):
            continue
        sog = _num(p.get("sog"))
        if sog is not None and not (0 <= sog < MAX_SOG):
            sog = None
        nav = p.get("navStat")
        if stype not in SHIP_TYPES:
            continue
        if nav == AT_ANCHOR:
            stats["at_anchor"] += 1
        elif sog is None or sog < MIN_SOG or nav in NAV_SKIP:
            continue
        cog = _num(p.get("cog"))
        hdg = _num(p.get("heading"))
        length, beam = _dims(v)
        dr = _num(v.get("draught"))
        rows.append({
            "t": int(t), "mmsi": mmsi, "imo": v.get("imo") or "",
            "lat": round(lat, 5), "lon": round(lon, 5), "sog": round(sog, 1) if sog is not None else "",
            "cog": round(cog, 1) if cog is not None and 0 <= cog < 360 else "",
            "hdg": int(hdg) if hdg is not None and 0 <= hdg < 360 else "",
            "nav": nav if nav is not None else "", "type": stype,
            "len": int(length) if length else "", "beam": int(beam) if beam else "",
            "draught_dm": int(dr) if dr and 0 < dr < 256 else "",
        })
    rows.sort(key=lambda r: (r["mmsi"], r["t"]))
    return rows, stats


def write_rows(rows, out_dir, now_s):
    stamp = datetime.fromtimestamp(now_s, tz=timezone.utc)
    day_dir = os.path.join(out_dir, stamp.strftime("%Y-%m-%d"))
    os.makedirs(day_dir, exist_ok=True)
    path = os.path.join(day_dir, stamp.strftime("%H%M") + ".csv.gz")
    k = 1
    while os.path.exists(path):                       # a re-run in the same minute
        path = os.path.join(day_dir, stamp.strftime("%H%M") + f"_{k}.csv.gz")
        k += 1
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    with open(path, "wb") as f:
        f.write(gzip.compress(buf.getvalue().encode("utf-8"), mtime=0))
    write_readme(out_dir)
    return path


def write_readme(out_dir):
    """README next to the data folder; rewritten every time so it stays current."""
    readme = os.path.join(os.path.dirname(os.path.abspath(out_dir)), "README.md")
    with open(readme, "w", encoding="utf-8", newline="\n") as f:
        f.write(README)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="ais")
    a = ap.parse_args()
    now_s = time.time()
    try:
        locs, vessels = fetch(now_s)
    except Exception as e:  # noqa: network or API trouble -> skip this snapshot
        print(f"SKIP: Digitraffic not reachable ({str(e)[:150]})")
        return 0
    rows, st = select(locs, vessels, now_s)
    if not rows:
        print(f"SKIP: no cargo/tanker under way ({st['positions']} positions, "
              f"{st['fresh_in_box']} fresh in box)")
        return 0
    path = write_rows(rows, a.out, now_s)
    ships = len({r["mmsi"] for r in rows}) - st["at_anchor"]
    print(f"{datetime.fromtimestamp(now_s, tz=timezone.utc):%Y-%m-%d %H:%MZ}: "
          f"{st['positions']} positions, {st['fresh_in_box']} fresh in box, "
          f"{ships} cargo/tanker under way, {st['at_anchor']} at anchor -> {path}")
    print(ATTRIBUTION)
    return 0


if __name__ == "__main__":
    sys.exit(main())
