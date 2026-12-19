"""
Batimetrix - the early-arrival ledger: "hurry up and wait" before Finnish ports.

For every arrival (ATA) at a Finnish port, the ship's own AIS track is read backwards: how
long it waited near the port before the ATA (at anchor, or drifting slower than WAIT_SOG
within WAIT_NM of the port), and how fast it sailed before that. Had it known when it
could go in, it could have sailed the last part of the voyage slower and arrived just in
time (IMO "Just In Time Arrival"; BIMCO Just in Time Arrival Clause 2021). The ledger
puts a number on that: fuel, CO2 and EU ETS euros per arrival.

This is the first piece of the arrival side of the ontology (Arrival -> Wait -> Voyage
plan). The departure side is missed_departures.py.

Per arrival (ship-first: the ATA is the anchor, the track is read back from it):
  wait  W  = from the first waiting observation to the end of the wait. The end is half-way
             between the last waiting observation and the next one that shows the ship
             moving; with no such observation, the ATA minus APPROACH_H (the run in from the
             anchorage, which a just-in-time ship also sails). The ship must stay within
             WAIT_NM from the first waiting observation to the ATA. AIS snapshots are minutes
             to hours apart: wait_h_min (between waiting observations) and wait_h_max (to the
             next moving observation, or ATA - APPROACH_H) bound it; a wait that began before
             the first snapshot showing it is cut short.
  speed V  = median speed under way (SOG 5-25 kn) outside WAIT_NM before the wait, in the
             LOOKBACK_H window; else the ship's median over all snapshots; else no fuel.
  slow  S  = sailing time that could have been slowed: min(JIT_H, previous-port distance / V)
             (JIT_H = 24 h, the IMO GIA's 24-hour scenario; the whole voyage could save more)
  V'       = V * S / (S + W), never below MIN_SPEED_FRAC * V (engine and handling limits);
             with the floor, the rest of W is still spent waiting
  fuel saved = PROP_SHARE * kg/nm * (V * S) * (V^2 - V'^2) / Vref^2
             propulsion fuel per mile ~ speed^2 (power ~ speed^3); auxiliary fuel is left
             out because the total time is the same either way. kg/nm (laden when the call
             says with cargo) and Vref (fuel / kg per nm / hours at sea) come from the
             ship's latest EU MRV record. Not in MRV: the wait is listed, fuel is not.
  CO2 = fuel x the ship's MRV CO2/fuel ratio; EUR = CO2 x ETS share x EUA price
        (share 100 % between EEA ports, 50 % if one end is outside, 0 if MRV shows no ETS)

Caveats, also written into the report: a wait can have causes a faster or slower ship
could not change (ice escort in the Bothnian Bay, weather, orders, inspection); arrivals at
ports north of 63.5 N are listed separately in the ice season. Charter-party terms often
reward arriving first ("sail fast, then wait"), which is why the waste exists.

Inputs (ais-baltic branch): ais/ snapshots (fetch_baltic_ais.py), portcalls/ (fetch_portcalls.py);
reference/mrv_ships.csv.gz (EMSA THETIS-MRV). Port positions: Digitraffic, then UN/LOCODE.

Usage:
    python arrivals_baltic.py --ais aisbranch/ais --portcalls aisbranch/portcalls \\
        --mrv reference/mrv_ships.csv.gz --out aisbranch/validation --days 14
Sources: Fintraffic / digitraffic.fi, license CC 4.0 BY (AIS, port calls, ports);
EMSA THETIS-MRV (EU MRV publication of information).
"""
import argparse
import glob
import json
import math
import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import missed_departures as md
import waiting_baltic as wb

LOOKBACK_H = 48
WAIT_NM = 25.0            # waiting must happen this close to the port
WAIT_SOG = 2.0            # kn; at anchor (AIS status 1) counts at any speed
APPROACH_H = 1.0          # anchorage to berth, sailed by a just-in-time ship too
MIN_WAIT_H = 1.0          # shorter waits are not listed as waits
JIT_H = 24.0
MIN_SPEED_FRAC = 0.7
PROP_SHARE = 0.8          # share of a ship's fuel that is propulsion (assumption, stated in the report)
UNDERWAY = (5.0, 25.0)
ICE_LAT = 63.5            # Bothnian Bay: winter waits are often for icebreaker assistance
ICE_MONTHS = {12, 1, 2, 3, 4, 5}
EUA_DEFAULT = 86.22       # EUR/t, Platts 18 Dec 2026; override with --eua
FIELDS = ["port_call_id", "imo", "mmsi", "port", "prev_port", "vessel_type", "mrv_type", "segment",
          "ata", "first_eta", "track_obs", "wait_start", "wait_h", "wait_h_min", "wait_h_max", "wait_obs", "wait_dist_nm",
          "speed_kn", "speed_src", "leg_nm", "slow_h", "jit_speed_kn", "absorbed_h",
          "fuel_src", "fuel_saved_t", "co2_saved_t", "ets_share", "ets_eur", "ice_area"]


def _iso(t):
    return "" if t is None or not np.isfinite(t) else wb._iso(t)


# ---------- inputs ----------
def load_ais(ais_dir, days, now):
    frames = []
    for f in wb._day_files(ais_dir, (days + 2) if days else None, now):
        try:
            frames.append(pd.read_csv(f))
        except Exception:  # noqa
            continue
    if not frames:
        return pd.DataFrame()
    a = pd.concat(frames, ignore_index=True)
    for c in ["t", "mmsi", "imo", "lat", "lon", "sog", "nav", "type", "len"]:
        if c in a:
            a[c] = pd.to_numeric(a[c], errors="coerce")
    return a.drop_duplicates(["mmsi", "t"]).sort_values("t").reset_index(drop=True)


def load_arrivals(pc_dir, days, now):
    """One row per port call: the earliest ATA over its port areas, plus the first ETA seen."""
    pc = wb.load_portcalls(pc_dir, days, now)
    if pc.empty:
        return pc
    pc = pc.sort_values("ata_t")
    first = pc.groupby("port_call_id", as_index=False).first()
    t_now = now.timestamp()
    ok = first["port"].str.startswith("FI") & (first["ata_t"] <= t_now)
    if days:
        ok &= first["ata_t"] >= t_now - days * 86400
    first = first[ok & (first["prev_port"] != first["port"])]       # shifts inside a port are not arrivals
    return first.reset_index(drop=True)


def mrv_table(path):
    """{imo: dict(kg_nm, kg_nm_laden, vref, co2_per_fuel, ship_type, ets_ok, year)} from the latest year."""
    if not path or not os.path.exists(path):
        return {}
    m = pd.read_csv(path)
    m = m[(m["fuel_kg_nm"] > 0) & (m["sea_h"] > 0) & (m["fuel_t"] > 0)].sort_values(["imo", "year"])
    out = {}
    for imo, g in m.groupby("imo"):
        last = g.iloc[-1]
        dist = last["fuel_t"] * 1000.0 / last["fuel_kg_nm"]
        vref = dist / last["sea_h"]
        recent = g[g["year"] >= 2024]
        ratio = last["co2_t"] / last["fuel_t"]
        out[int(imo)] = {
            "kg_nm": float(last["fuel_kg_nm"]),
            "kg_nm_laden": float(last["fuel_kg_nm_laden"]) if last["fuel_kg_nm_laden"] > 0 else None,
            "vref": float(vref) if 4.0 <= vref <= 30.0 else None,
            "co2_per_fuel": float(ratio) if 2.5 < ratio < 3.8 else md.CO2_PER_FUEL,
            "ship_type": last["ship_type"], "year": int(last["year"]),
            "ets_ok": bool((recent["ets_co2_t"] > 0).any()) if len(recent) else True}
    return out


def overall_speeds(a):
    u = a[a["sog"].between(*UNDERWAY) & (a["nav"].isna() | a["nav"].isin([0, 15]))]
    out = {}
    for key in ("imo", "mmsi"):
        g = u[u[key] > 0].groupby(key)["sog"].median()
        out.update({(key, int(k)): float(v) for k, v in g.items()})
    return out


def leg_nm(prev, port, ports):
    if prev not in ports or port not in ports:
        return None
    try:
        pts, _ = md.sea_route(ports[prev], ports[port])
        return float(sum(md.gc_nm(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1)))
    except Exception:  # noqa
        return md.gc_nm(*ports[prev], *ports[port]) * 1.2


# ---------- one arrival ----------
def find_wait(track, port_pos, ata_t):
    """(wait_start, wait_h, wait_h_min, wait_h_max, n_obs, mean distance) of the stay near the
    port just before the ATA, or None."""
    if track.empty:
        return None
    d = np.array([md.gc_nm(port_pos[0], port_pos[1], la, lo) for la, lo in zip(track["lat"], track["lon"])])
    waiting = ((track["nav"].values == 1) | (track["sog"].values < WAIT_SOG)) & (d < WAIT_NM)
    if not waiting.any():
        return None
    # walk back from the ATA while the ship stays near the port
    i = len(track) - 1
    first = None
    while i >= 0 and d[i] < WAIT_NM:
        if waiting[i]:
            first = i
        i -= 1
    if first is None:
        return None
    t = track["t"].values
    w_idx = [k for k in range(first, len(track)) if waiting[k]]
    last = w_idx[-1]
    lo = t[last] - t[first]
    moving = [k for k in range(last + 1, len(track)) if not waiting[k]]
    if moving:
        hi = t[moving[0]] - t[first]
        mid = (t[last] + t[moving[0]]) / 2.0 - t[first]
    else:
        hi = max(lo, ata_t - APPROACH_H * 3600.0 - t[first])
        mid = hi
    return t[first], mid / 3600.0, lo / 3600.0, hi / 3600.0, len(w_idx), float(np.mean(d[w_idx]))


def jit_counterfactual(v, s_h, w_h, kg_nm, vref):
    """(V', hours of wait absorbed, fuel saved in t) for sailing distance V*S in S+W hours."""
    v_jit = v * s_h / (s_h + w_h)
    v_jit = max(v_jit, MIN_SPEED_FRAC * v)
    absorbed = v * s_h / v_jit - s_h
    if kg_nm is None:
        return v_jit, absorbed, None
    vref = vref or v
    saved = PROP_SHARE * kg_nm * (v * s_h) * (v * v - v_jit * v_jit) / (vref * vref) / 1000.0
    return v_jit, absorbed, max(0.0, saved)


def evaluate(arr, a, ports, mrv, eua):
    speeds_all = overall_speeds(a) if len(a) else {}
    by_imo = {int(k): g for k, g in a[a["imo"] > 0].groupby("imo")} if len(a) else {}
    by_mmsi = {int(k): g for k, g in a[a["mmsi"] > 0].groupby("mmsi")} if len(a) else {}
    t0, t1 = (a["t"].min(), a["t"].max()) if len(a) else (np.inf, -np.inf)
    rows = []
    stats = {"arrivals": len(arr), "in_ais_period": 0, "no_port_position": 0, "not_sampled": 0,
             "tracked": 0, "seen_near_port": 0}
    for r in arr.itertuples(index=False):
        if not (t0 + 6 * 3600.0 <= r.ata_t <= t1 + 1800.0):
            continue                     # the AIS record does not cover the hours before this ATA
        stats["in_ais_period"] += 1
        if r.port not in ports:
            stats["no_port_position"] += 1
            continue
        imo = int(r.imo_n) if np.isfinite(r.imo_n) else 0
        mmsi = int(r.mmsi_n) if np.isfinite(r.mmsi_n) else 0
        g = by_imo.get(imo) if imo else None
        if g is None and mmsi:
            g = by_mmsi.get(mmsi)
        lo = r.ata_t - LOOKBACK_H * 3600.0
        tr = g[(g["t"] > lo) & (g["t"] < r.ata_t)] if g is not None else pd.DataFrame()
        if tr.empty:
            stats["not_sampled"] += 1     # passenger ships and ro-pax are not in the AIS sample (types 70-89 only)
            continue
        stats["tracked"] += 1
        pp = ports[r.port]
        if min(md.gc_nm(pp[0], pp[1], la, lo_) for la, lo_ in zip(tr["lat"], tr["lon"])) < WAIT_NM:
            stats["seen_near_port"] += 1
        w = find_wait(tr, pp, r.ata_t)
        if w is None or w[1] < MIN_WAIT_H:
            continue
        w_start, w_h, w_lo, w_hi, w_n, w_d = w
        before = tr[(tr["t"] < w_start) & tr["sog"].between(*UNDERWAY) & (tr["nav"].isna() | tr["nav"].isin([0, 15]))]
        if len(before):
            v, v_src = float(before["sog"].median()), "AIS before the wait"
        else:
            v = speeds_all.get(("imo", imo)) or speeds_all.get(("mmsi", mmsi))
            v_src = "AIS median (all snapshots)" if v else ""
        info = mrv.get(imo)
        leg = leg_nm(r.prev_port, r.port, ports) if r.prev_port else None
        row = {"port_call_id": r.port_call_id, "imo": imo or "", "mmsi": mmsi or "", "port": r.port,
               "prev_port": r.prev_port, "vessel_type": r.vessel_type,
               "mrv_type": info["ship_type"] if info else "",
               "segment": ("liner" if info["ship_type"] in md.LINER_TYPES else "tramp") if info else "unknown",
               "ata": r.ata, "first_eta": r.first_eta or "", "track_obs": len(tr),
               "wait_start": _iso(w_start), "wait_h": round(w_h, 1), "wait_h_min": round(w_lo, 1),
               "wait_h_max": round(w_hi, 1), "wait_obs": w_n, "wait_dist_nm": round(w_d, 1),
               "speed_kn": round(v, 1) if v else "", "speed_src": v_src, "leg_nm": round(leg, 0) if leg else "",
               "slow_h": "", "jit_speed_kn": "", "absorbed_h": "", "fuel_src": "", "fuel_saved_t": "",
               "co2_saved_t": "", "ets_share": "", "ets_eur": "",
               "ice_area": bool(pp[0] >= ICE_LAT and datetime.fromtimestamp(r.ata_t, timezone.utc).month in ICE_MONTHS)}
        if v:
            s_h = min(JIT_H, leg / v) if leg else JIT_H
            kg = None
            if info:
                kg = info["kg_nm_laden"] if str(r.with_cargo) == "1" and info["kg_nm_laden"] else info["kg_nm"]
            v_jit, absorbed, saved = jit_counterfactual(v, s_h, w_h, kg, info["vref"] if info else None)
            row.update({"slow_h": round(s_h, 1), "jit_speed_kn": round(v_jit, 1), "absorbed_h": round(absorbed, 1)})
            if saved is not None:
                share = md.ets_share(r.prev_port, r.port) if (info["ets_ok"] and r.prev_port) else 0.0
                co2 = saved * info["co2_per_fuel"]
                row.update({"fuel_src": f"MRV {info['year']}", "fuel_saved_t": round(saved, 3),
                            "co2_saved_t": round(co2, 3), "ets_share": share, "ets_eur": round(co2 * share * eua, 1)})
        rows.append(row)
    return pd.DataFrame(rows, columns=FIELDS), stats


# ---------- report ----------
def coverage(ais_dir, days, now):
    """Snapshot times from the file names (ais/<day>/<HHMM>.csv.gz)."""
    ts = []
    for f in wb._day_files(ais_dir, (days + 2) if days else None, now):
        try:
            ts.append(datetime.strptime(os.path.basename(os.path.dirname(f)) + os.path.basename(f)[:4],
                                        "%Y-%m-%d%H%M").replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    if not ts:
        return {}
    ts = np.sort(np.array(ts))
    gaps = np.diff(ts) / 3600.0 if len(ts) > 1 else np.array([0.0])
    return {"snapshots": int(len(ts)), "from": _iso(ts[0]), "to": _iso(ts[-1]),
            "median_gap_h": round(float(np.median(gaps)), 2), "max_gap_h": round(float(gaps.max()), 1)}


def summarize(ev, stats, cov, eua):
    rep = {"coverage": cov, **stats, "waits": int(len(ev))}
    if ev.empty:
        return rep
    num = lambda c: pd.to_numeric(ev[c], errors="coerce")
    rep["wait_h"] = {"median": round(float(num("wait_h").median()), 1), "total": round(float(num("wait_h").sum()), 0),
                     "per_tracked_arrival": round(float(num("wait_h").sum()) / max(1, stats.get("tracked", 0)), 2)}
    priced = ev[num("fuel_saved_t").notna()]
    rep["priced"] = int(len(priced))

    def block(d):
        f = pd.to_numeric(d["fuel_saved_t"], errors="coerce")
        return {"waits": int(len(d)), "wait_h_total": round(float(pd.to_numeric(d["wait_h"]).sum()), 0),
                "fuel_saved_t": round(float(f.sum()), 1),
                "co2_saved_t": round(float(pd.to_numeric(d["co2_saved_t"], errors="coerce").sum()), 1),
                "ets_eur": round(float(pd.to_numeric(d["ets_eur"], errors="coerce").sum()), 0)}
    ice = ev["ice_area"].astype(bool)
    rep["outside_ice_area"] = block(ev[~ice])
    rep["ice_area"] = block(ev[ice])
    rep["by_segment"] = {s: block(d) for s, d in ev[~ice].groupby("segment")}
    ports = []
    for p, d in ev.groupby("port"):
        b = block(d)
        b.update({"port": p, "median_wait_h": round(float(pd.to_numeric(d["wait_h"]).median()), 1)})
        ports.append(b)
    rep["ports"] = sorted(ports, key=lambda b: -b["wait_h_total"])
    top = ev[num("fuel_saved_t").notna()].copy()
    top["_f"] = pd.to_numeric(top["fuel_saved_t"])
    rep["largest"] = top.sort_values("_f", ascending=False).head(5)[
        ["port", "prev_port", "ata", "wait_h", "speed_kn", "jit_speed_kn", "fuel_saved_t", "ets_eur", "mrv_type"]
    ].to_dict("records")
    rep["assumptions"] = {"lookback_h": LOOKBACK_H, "wait_nm": WAIT_NM, "wait_sog_kn": WAIT_SOG,
                          "approach_h": APPROACH_H, "jit_h": JIT_H, "min_speed_frac": MIN_SPEED_FRAC,
                          "propulsion_share": PROP_SHARE, "eua_eur_t": eua}
    return rep


def write(rep, ev, out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "arrivals.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, default=str)
    ev.to_csv(os.path.join(out, "arrival_events.csv.gz"), index=False)
    c = rep.get("coverage", {})
    L = ["# Early arrivals: hurry up and wait before Finnish ports", "",
         f"Generated: {rep['generated_utc']}", "",
         f"AIS: {c.get('snapshots', 0)} snapshots, {c.get('from', '')} to {c.get('to', '')}, "
         f"median gap {c.get('median_gap_h', '')} h, longest {c.get('max_gap_h', '')} h. "
         "A wait is only seen from the first snapshot that shows it, so it may have begun earlier; "
         "its end is taken half-way to the next snapshot showing the ship moving.", "",
         f"- Arrivals (ATA at a Finnish port) inside the AIS period: {rep.get('in_ais_period', 0)}; "
         f"ships in the AIS sample (cargo ships and tankers): {rep.get('tracked', 0)}; not sampled "
         f"(passenger, ro-pax and others): {rep.get('not_sampled', 0)}; seen within {WAIT_NM:.0f} nm of the port: "
         f"{rep.get('seen_near_port', 0)}",
         f"- Waited {MIN_WAIT_H:.0f} h or more before the ATA: {rep.get('waits', 0)} "
         f"(priced with EU MRV fuel: {rep.get('priced', 0)})"]
    if rep.get("wait_h"):
        L.append(f"- Waiting: median {rep['wait_h']['median']} h, total {rep['wait_h']['total']:.0f} ship-hours "
                 f"({rep['wait_h']['per_tracked_arrival']} h per tracked arrival)")
    for k, title in (("outside_ice_area", "Outside the ice area"), ("ice_area", f"Bothnian Bay (north of {ICE_LAT} N, ice season)")):
        b = rep.get(k)
        if b and b["waits"]:
            L.append(f"- {title}: {b['waits']} wait{'s' if b['waits'] != 1 else ''}, {b['wait_h_total']:.0f} h; arriving just in time would have "
                     f"saved {b['fuel_saved_t']} t fuel, {b['co2_saved_t']} t CO2, EUR {b['ets_eur']:.0f} of EU ETS")
    if rep.get("ports"):
        L += ["", "| port | waits | median wait (h) | ship-hours | fuel saved (t) | ETS EUR |", "|---|---|---|---|---|---|"]
        L += [f"| {p['port']} | {p['waits']} | {p['median_wait_h']} | {p['wait_h_total']:.0f} | "
              f"{p['fuel_saved_t']} | {p['ets_eur']:.0f} |" for p in rep["ports"]]
    if rep.get("largest"):
        L += ["", "Largest:", ""]
        L += [f"- {x['prev_port']} -> {x['port']} ATA {x['ata'][:16]}: waited {x['wait_h']} h after "
              f"{x['speed_kn']} kn; just in time {x['jit_speed_kn']} kn, {x['fuel_saved_t']} t fuel, EUR {x['ets_eur']}"
              for x in rep["largest"]]
    L += ["", f"Method: the last up to {JIT_H:.0f} h of sailing slowed to arrive just in time (not below "
          f"{int(MIN_SPEED_FRAC * 100)} % of the speed sailed); propulsion fuel per mile ~ speed squared, "
          f"{int(PROP_SHARE * 100)} % of the ship's MRV fuel taken as propulsion. A wait can have causes speed "
          "cannot change (ice escort, weather, orders, inspection), and charter terms often reward arriving first.",
          "", "Sources: Fintraffic / digitraffic.fi, license CC 4.0 BY; EMSA THETIS-MRV."]
    with open(os.path.join(out, "arrivals.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ais", default="aisbranch/ais")
    ap.add_argument("--portcalls", default="aisbranch/portcalls")
    ap.add_argument("--mrv", default="reference/mrv_ships.csv.gz")
    ap.add_argument("--out", default="aisbranch/validation")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--eua", type=float, default=EUA_DEFAULT)
    ap.add_argument("--ports-file", help="JSON {locode: [lat, lon]} used instead of fetching positions (tests)")
    ap.add_argument("--now", help="ISO time to run as (tests)")
    x = ap.parse_args()
    now = datetime.fromisoformat(x.now.replace("Z", "+00:00")) if x.now else datetime.now(timezone.utc)
    a = load_ais(x.ais, x.days, now)
    arr = load_arrivals(x.portcalls, x.days, now)
    print(f"AIS rows {len(a)}, arrivals {len(arr)}")
    needed = set(arr["port"]) | set(p for p in arr.get("prev_port", []) if p) if len(arr) else set()
    if x.ports_file:
        with open(x.ports_file, encoding="utf-8") as f:
            ports = {k: tuple(v) for k, v in json.load(f).items()}
    else:
        ports, src = md.port_positions(needed)
        print(f"Port positions: {src}")
    mrv = mrv_table(x.mrv)
    ev, stats = evaluate(arr, a, ports, mrv, x.eua) if len(arr) else (pd.DataFrame(columns=FIELDS), {"arrivals": 0})
    rep = {"generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    rep.update(summarize(ev, stats, coverage(x.ais, x.days, now), x.eua))
    write(rep, ev, x.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
