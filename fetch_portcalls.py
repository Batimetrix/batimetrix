"""
Batimetrix - port calls at Finnish ports (ontology objects: Port Call, Departure).

Every port call has estimated and actual times (DCSA style E / A):
    eta, ata   estimated / actual time of arrival
    etd, atd   estimated / actual time of departure
each with its source (Agent or Port) and the time it was recorded. Together with the
time WE saw it (seen_utc) the log is bi-temporal: what was planned, what happened,
and when each was known. Next to our own recommended departure (OTD in the departure
log) this gives the three times of a Departure: planned (ETD), actual (ATD), ours (OTD).

Only new or changed records are written, as <out>/<YYYY-MM-DD>/<HHMM>.csv.gz (UTC).
Runs at most about once an hour (--min-interval), even if called every 20 minutes.
Not kept: names of ships, agents or masters, crew and passenger counts, free text.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY (Portnet port call data).
Usage:  python fetch_portcalls.py --out aisbranch/portcalls
Standard library only; on a network error it prints SKIP and exits 0.
"""
import argparse
import csv
import glob
import gzip
import io
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError

from fetch_baltic_ais import ATTRIBUTION, get_json, write_readme

URL = "https://meri.digitraffic.fi/api/port-call/v1/port-calls"
LOOKBACK_H = 6            # ask for port calls updated in the last 6 hours
KEEP_DAYS = 14            # earlier files are read to know what is already stored
TIMES = ["eta", "ata", "etd", "atd"]
FIELDS = (["seen_utc", "port_call_id", "updated_utc", "imo", "mmsi", "vessel_type", "port",
           "prev_port", "next_port", "area", "berth", "with_cargo"] +
          [f"{k}{s}" for k in TIMES for s in ("", "_src", "_rec")])
KEY = ["port_call_id", "area", "berth", "eta", "ata", "etd", "atd"]


def iso(x):
    """Any ISO time -> 'YYYY-MM-DDTHH:MM:SSZ' (UTC); '' if empty, unchanged if unreadable."""
    if not x:
        return ""
    try:
        d = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return str(x)


def _id(x):
    try:
        v = int(x)
        return v if v > 0 else ""
    except (TypeError, ValueError):
        return ""


def rows_from(data, seen):
    calls = data.get("portCalls", data) if isinstance(data, dict) else data
    out = []
    for pc in calls or []:
        if not isinstance(pc, dict) or pc.get("portCallId") is None:
            continue
        base = {
            "seen_utc": seen, "port_call_id": pc.get("portCallId"),
            "updated_utc": iso(pc.get("portCallTimestamp")),
            "imo": _id(pc.get("imoLloyds")), "mmsi": _id(pc.get("mmsi")),
            "vessel_type": pc.get("vesselTypeCode") if pc.get("vesselTypeCode") is not None else "",
            "port": pc.get("portToVisit") or "", "prev_port": pc.get("prevPort") or "",
            "next_port": pc.get("nextPort") or "",
            "with_cargo": "" if pc.get("arrivalWithCargo") is None else int(bool(pc.get("arrivalWithCargo"))),
        }
        for a in pc.get("portAreaDetails") or [{}]:
            r = dict(base)
            r["area"] = a.get("portAreaCode") or a.get("portAreaName") or ""
            r["berth"] = a.get("berthCode") or ""
            for k in TIMES:
                r[k] = iso(a.get(k))
                r[k + "_src"] = a.get(k + "Source") or ""
                r[k + "_rec"] = iso(a.get(k + "Timestamp"))
            if any(r[k] for k in TIMES):
                out.append(r)
    return out


def _key(r):
    return tuple(str(r.get(k, "")) for k in KEY)


def stored(out_dir, now):
    """Keys already written in the last KEEP_DAYS days, and the time of the newest file."""
    first = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    keys, newest = set(), None
    for f in sorted(glob.glob(os.path.join(out_dir, "*", "*.csv.gz"))):
        day = os.path.basename(os.path.dirname(f))
        try:
            t = datetime.strptime(day + os.path.basename(f)[:4], "%Y-%m-%d%H%M").replace(tzinfo=timezone.utc)
            newest = t if newest is None or t > newest else newest
        except ValueError:
            pass
        if day < first:
            continue
        with gzip.open(f, "rt", encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                keys.add(_key(r))
    return keys, newest


def write(rows, out_dir, now):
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
    write_readme(out_dir)
    return path


def fetch(now):
    since = (now - timedelta(hours=LOOKBACK_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return get_json(URL, {"from": since}), "from " + since
    except HTTPError as e:
        if e.code != 400:
            raise
        return get_json(URL), "all recent"      # in case the time filter is refused


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="portcalls")
    ap.add_argument("--min-interval", type=int, default=55, help="minutes between fetches")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    keys, newest = stored(a.out, now)
    if newest is not None and now - newest < timedelta(minutes=a.min_interval):
        print(f"portcalls: skipped, last fetch {int((now - newest).total_seconds() // 60)} min ago")
        return 0
    try:
        data, mode = fetch(now)
    except Exception as e:  # noqa
        print(f"SKIP: port calls not reachable ({str(e)[:150]})")
        return 0
    rows = rows_from(data, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    new = [r for r in rows if _key(r) not in keys]
    n_calls = len({r["port_call_id"] for r in rows})
    n_atd = sum(1 for r in new if r["atd"])
    if not new:
        print(f"portcalls ({mode}): {n_calls} port calls, nothing new")
        return 0
    path = write(new, a.out, now)
    print(f"portcalls ({mode}): {n_calls} port calls, {len(new)} new or changed records "
          f"({n_atd} with actual departure) -> {path}")
    print(ATTRIBUTION)
    return 0


if __name__ == "__main__":
    sys.exit(main())
