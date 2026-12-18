"""
Batimetrix - the "Waiting" object: time ships spend at anchor before a Finnish port.

Why: a ship that waits at anchor could have left later (or sailed slower) and burned
less fuel. The IMO Just-In-Time Arrival guide estimates ships spend up to 9 % of their
time at anchor. For short Baltic / Black Sea voyages the lever is the departure time.

Inputs (on the ais-baltic branch):
  ais/        snapshots with ships at anchor (AIS status 1), fetch_baltic_ais.py
  portcalls/  Finnish port calls with actual arrival times (ATA), fetch_portcalls.py
Method:
  1. Anchor episode = one ship's consecutive at-anchor positions (gaps under 3 h, same spot
     within 5 nm). Start = first snapshot seen at anchor (so +/- ~20 min).
  2. Linked to the ship's next Finnish port call (same IMO, else MMSI) whose ATA falls
     between the episode start and 12 h after its end, within 40 nm of that port.
  3. Waiting = ATA - episode start. Episodes with no Finnish port call (a non-Finnish port,
     shelter from weather, waiting for orders) are counted but not given a port.
Port positions: Digitraffic port metadata (UN/LOCODE points), fetched at run time.

Usage:
    python waiting_baltic.py --ais aisbranch/ais --portcalls aisbranch/portcalls --out aisbranch/validation
Sources: Fintraffic / digitraffic.fi, license CC 4.0 BY.
"""
import argparse
import glob
import json
import math
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

PORTS_URL = "https://meri.digitraffic.fi/api/port-call/v1/ports"
GAP_S = 3 * 3600
MOVE_NM = 5.0
LINK_AFTER_S = 12 * 3600
LINK_NM = 40.0
MIN_EPISODE_N = 2
R_NM = 3440.065


def nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2 +
         math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * R_NM * math.asin(min(1.0, math.sqrt(a)))


def _epoch(x):
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("nan")


def _iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _day_files(folder, days, now):
    files = sorted(glob.glob(os.path.join(folder, "*", "*.csv.gz")))
    if days:
        first = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        files = [f for f in files if os.path.basename(os.path.dirname(f)) >= first]
    return files


def load_anchored(ais_dir, days, now):
    frames = []
    for f in _day_files(ais_dir, days, now):
        try:
            d = pd.read_csv(f)
        except Exception:  # noqa
            continue
        frames.append(d[pd.to_numeric(d["nav"], errors="coerce") == 1])
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    for c in ["t", "mmsi", "imo", "lat", "lon", "sog", "type"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[df["type"].between(70, 89) & (df["sog"].isna() | (df["sog"] < 3))]
    return df.drop_duplicates(["mmsi", "t"]).sort_values(["mmsi", "t"]).reset_index(drop=True)


def episodes(df):
    out = []
    for mmsi, g in df.groupby("mmsi", sort=False):
        cur = None
        for r in g.itertuples(index=False):
            new = (cur is None or r.t - cur["end"] > GAP_S or
                   nm(cur["lat"], cur["lon"], r.lat, r.lon) > MOVE_NM)
            if new:
                if cur is not None:
                    out.append(cur)
                cur = {"mmsi": int(mmsi), "imo": r.imo, "start": r.t, "end": r.t, "n": 1,
                       "lat": r.lat, "lon": r.lon, "len": r.len if "len" in g else None, "type": r.type}
            else:
                cur["end"] = r.t
                cur["n"] += 1
        if cur is not None:
            out.append(cur)
    ep = pd.DataFrame(out)
    if ep.empty:
        return ep
    return ep[ep["n"] >= MIN_EPISODE_N].reset_index(drop=True)


def load_portcalls(pc_dir, days, now):
    """Latest known state of every port call area, plus the first ETA we saw (the plan)."""
    frames = []
    for f in _day_files(pc_dir, (days + 3) if days else None, now):
        try:
            frames.append(pd.read_csv(f, dtype=str))
        except Exception:  # noqa
            continue
    if not frames:
        return pd.DataFrame()
    pc = pd.concat(frames, ignore_index=True).fillna("")
    pc = pc.sort_values("seen_utc")
    first_eta = pc[pc["eta"] != ""].groupby(["port_call_id", "area"])["eta"].first()
    last = pc.groupby(["port_call_id", "area"]).last()
    last["first_eta"] = first_eta
    last = last.reset_index()
    last["ata_t"] = last["ata"].map(_epoch)
    last["first_eta_t"] = last["first_eta"].fillna("").map(_epoch)
    last["imo_n"] = pd.to_numeric(last["imo"], errors="coerce")
    last["mmsi_n"] = pd.to_numeric(last["mmsi"], errors="coerce")
    return last[np.isfinite(last["ata_t"])]


def load_ports():
    """{locode: (lat, lon)} for Finnish ports from Digitraffic; {} if unavailable."""
    try:
        from fetch_baltic_ais import get_json
        data = get_json(PORTS_URL)
    except Exception as e:  # noqa
        print(f"  port positions not available ({str(e)[:100]}): no distance check")
        return {}
    feats = (data.get("ssnLocations") or {}).get("features", [])
    out = {}
    for f in feats:
        loc = f.get("locode") or (f.get("properties") or {}).get("locode")
        g = f.get("geometry") or {}
        if loc and str(loc).startswith("FI") and g.get("coordinates"):
            lon, lat = g["coordinates"][:2]
            out[loc] = (float(lat), float(lon))
    return out


def link(ep, pc, ports):
    rows = []
    for e in ep.itertuples(index=False):
        cand = pc[(pc["ata_t"] >= e.start) & (pc["ata_t"] <= e.end + LINK_AFTER_S)]
        if np.isfinite(e.imo) and e.imo > 0:
            m = cand[cand["imo_n"] == e.imo]
            if m.empty:
                m = cand[cand["mmsi_n"] == e.mmsi]
        else:
            m = cand[cand["mmsi_n"] == e.mmsi]
        best = None
        for c in m.sort_values("ata_t").itertuples(index=False):
            pos = ports.get(c.port)
            dist = nm(e.lat, e.lon, pos[0], pos[1]) if pos else None
            if dist is not None and dist > LINK_NM:
                continue
            best = (c, dist)
            break
        r = {"mmsi": e.mmsi, "imo": int(e.imo) if np.isfinite(e.imo) and e.imo > 0 else "",
             "anchor_start": _iso(e.start), "anchor_last": _iso(e.end), "n": e.n,
             "lat": round(e.lat, 3), "lon": round(e.lon, 3), "port": "", "dist_nm": "",
             "ata": "", "first_eta": "", "wait_h": "", "late_vs_first_eta_h": "", "with_cargo": ""}
        if best:
            c, dist = best
            r.update({"port": c.port, "dist_nm": round(dist, 1) if dist is not None else "",
                      "ata": c.ata, "first_eta": c.first_eta or "", "with_cargo": c.with_cargo,
                      "wait_h": round((c.ata_t - e.start) / 3600.0, 1)})
            if np.isfinite(c.first_eta_t):
                r["late_vs_first_eta_h"] = round((c.ata_t - c.first_eta_t) / 3600.0, 1)
        rows.append(r)
    return pd.DataFrame(rows)


def summarize(ev, span_days):
    rep = {"episodes": int(len(ev))}
    if ev.empty:
        return rep
    linked = ev[ev["port"] != ""].copy()
    rep["linked_to_finnish_port"] = int(len(linked))
    rep["not_linked"] = int(len(ev) - len(linked))
    if linked.empty:
        return rep
    w = pd.to_numeric(linked["wait_h"])
    rep["wait_h"] = {"median": round(float(w.median()), 1), "p90": round(float(w.quantile(0.9)), 1),
                     "total_ship_hours": round(float(w.sum()), 1)}
    rep["ship_days_waiting_per_week"] = round(float(w.sum()) / 24 / max(span_days, 1e-9) * 7, 1)
    late = pd.to_numeric(linked["late_vs_first_eta_h"], errors="coerce").dropna()
    if len(late):
        rep["ata_minus_first_eta_h"] = {"median": round(float(late.median()), 1), "n": int(len(late))}
    linked["w"] = w
    by = linked.groupby("port")["w"].agg(["size", "median", "sum"]).sort_values("sum", ascending=False)
    rep["ports"] = [{"port": p, "events": int(r["size"]), "median_wait_h": round(float(r["median"]), 1),
                     "total_ship_hours": round(float(r["sum"]), 1)} for p, r in by.head(12).iterrows()]
    return rep


def write(rep, ev, out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "waiting.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    if not ev.empty:
        ev.to_csv(os.path.join(out, "waiting_events.csv.gz"), index=False)
    lines = ["# Waiting at anchor before Finnish ports", "", f"Generated: {rep['generated_utc']}", ""]
    for k in ["period", "episodes", "linked_to_finnish_port", "not_linked", "wait_h",
              "ship_days_waiting_per_week", "ata_minus_first_eta_h"]:
        if k in rep:
            lines.append(f"- {k}: {rep[k]}")
    if rep.get("ports"):
        lines += ["", "| port | events | median wait (h) | ship-hours |", "|---|---|---|---|"]
        lines += [f"| {p['port']} | {p['events']} | {p['median_wait_h']} | {p['total_ship_hours']} |"
                  for p in rep["ports"]]
    lines += ["", "Source: Fintraffic / digitraffic.fi, license CC 4.0 BY"]
    with open(os.path.join(out, "waiting.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ais", default="aisbranch/ais")
    ap.add_argument("--portcalls", default="aisbranch/portcalls")
    ap.add_argument("--out", default="aisbranch/validation")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--no-ports", action="store_true", help="skip the port position check")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    rep = {"generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    anch = load_anchored(a.ais, a.days, now)
    print(f"At-anchor positions: {len(anch)} of {anch['mmsi'].nunique() if len(anch) else 0} ships")
    ep = episodes(anch) if len(anch) else pd.DataFrame()
    pc = load_portcalls(a.portcalls, a.days, now)
    print(f"Anchor episodes: {len(ep)}, port calls with ATA: {len(pc)}")
    if ep.empty:
        rep["note"] = "No anchor episodes yet."
        return write(rep, pd.DataFrame(), a.out) or 0
    ports = {} if a.no_ports else load_ports()
    ev = link(ep, pc, ports) if len(pc) else link(ep, pd.DataFrame(columns=["ata_t", "imo_n", "mmsi_n"]), ports)
    span = (ep["end"].max() - ep["start"].min()) / 86400.0
    rep["period"] = [_iso(ep["start"].min()), _iso(ep["end"].max())]
    rep["port_positions"] = len(ports)
    rep.update(summarize(ev, span))
    write(rep, ev, a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
