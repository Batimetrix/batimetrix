"""Tirion time events: one shape for every window, in the port-call industry's time language.

The DCSA Port Call Standard (2.0, December 2025) and the IMO Just In Time Arrival guidelines
(FAL.5/Circ.52) describe a port call as timestamps classified Estimated, Requested, Planned
and Actual (the "ERP" pattern plus Actuals; DCSA eventClassifierCode EST / REQ / PLN / ACT).
Tirion writes its windows the same way, so a planning system can take them as they are:

  EST  what our models estimate: a closure, cancellation or tide window, with its
       probability where there is one (ECMWF ensemble) and its basis
  REQ  the time we would request for your decision: the earliest time the probability of the
       event is below your cost/loss ratio C/L (or the next tide window for your draft)
  ACT  what the analysis later showed (model world: the Copernicus analysis reaching the
       threshold), for checking
  PLN  left to the user's own planning system

This is aligned with the pattern, not a certified DCSA message: field names follow the
standard's spirit (eventClassifierCode, eventDateTime) inside Tirion's own envelope.

Schema tirion.time-event/1:
  {schema, id, location {id, name, region, lat, lon}, eventType, eventClassifierCode,
   eventDateTime (a moment) or start/end (a window), probability (0-1 or null),
   basis {...}, issued, attribution}
"""
from datetime import datetime, timedelta, timezone

SCHEMA = "tirion.time-event/1"
EVENT_TYPE = {"port_closed": "PORT_CLOSURE", "sailings_cancelled": "SAILING_CANCELLATION"}
SLOT_H = 6


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _p(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _loc(lid, L):
    return {"id": lid, "name": L["name"], "region": L.get("region"), "lat": L["point"][0], "lon": L["point"][1]}


def from_decisions(dec, lid, cl, truth=None, now=None, eta=None):
    """EST slots, a REQ time for cost/loss ratio cl (at or after eta, if given), and ACT days."""
    L = dec["locations"][lid]
    now = now or datetime.now(timezone.utc)
    start = max(now, eta) if eta else now
    et = EVENT_TYPE.get(L["event"], L["event"].upper())
    base = {"model": "ECMWF ENS-WAM scaled to Copernicus Marine", "members": L.get("members"),
            "threshold_m": L["x_m"], "scale_k": L.get("scale_k"), "ens_run": dec.get("ens_run")}
    ev = []
    for s in L["slots"]:
        t0 = _p(s["t"])
        ev.append({"schema": SCHEMA, "id": f"{lid}:EST:{et}:{s['t']}", "location": _loc(lid, L), "eventType": et,
                   "eventClassifierCode": "EST", "start": _iso(t0), "end": _iso(t0 + timedelta(hours=SLOT_H)),
                   "probability": s["p"], "basis": dict(base, hs_p10=s["hs_p10"], hs_p50=s["hs_p50"], hs_p90=s["hs_p90"]),
                   "issued": dec["issued_utc"], "attribution": dec.get("attribution")})
    req = None
    for s in L["slots"]:
        t0 = _p(s["t"])
        if t0 + timedelta(hours=SLOT_H) <= start:
            continue
        if s["p"] < cl:
            req = max(t0, start.replace(second=0, microsecond=0))
            break
    action = "ARRIVAL" if L["kind"] == "port" else "SAILING"
    ev.append({"schema": SCHEMA, "id": f"{lid}:REQ:{action}:{cl}", "location": _loc(lid, L),
               "eventType": action, "eventClassifierCode": "REQ",
               "eventDateTime": None if req is None else _iso(req), "probability": None,
               "basis": {"rule": "earliest time, at or after the given ETA, that the event probability is below "
                                 "the user's cost/loss ratio",
                         "cost_loss_ratio": cl, "eta": None if not eta else _iso(eta), "found": req is not None,
                         "avoid_days": [d["date"] for d in L["days"] if d["p"] >= cl]},
               "issued": dec["issued_utc"], "attribution": dec.get("attribution")})
    for d, hs in sorted((truth or {}).get(lid, {}).items())[-14:]:
        if hs >= L["x_m"]:
            ev.append({"schema": SCHEMA, "id": f"{lid}:ACT:{et}:{d}", "location": _loc(lid, L), "eventType": et,
                       "eventClassifierCode": "ACT", "start": d + "T00:00:00Z", "end": d + "T23:59:59Z",
                       "probability": None, "basis": {"source": "Copernicus Marine analysis (model world)",
                                                      "hs_max_m": hs, "threshold_m": L["x_m"]},
                       "issued": dec["issued_utc"], "attribution": dec.get("attribution")})
    return ev


def from_tides(tides, rule_id, draft):
    """EST tide windows and a REQ time (next opening) for one Queensland rule and draft."""
    r = next((x for x in tides.get("rules", []) if x["id"] == rule_id), None)
    if not r:
        return []
    d = min(r["drafts"], key=lambda x: abs(x["draft_m"] - draft))
    lid = "au_" + rule_id
    loc = {"id": lid, "name": r["port"], "region": "Queensland", "lat": None, "lon": None}
    basis = {"rule": r["rule"], "draft_m": d["draft_m"], "tide_needed_m": d["tide_needed_m"],
             "hold_h": r["hold_h"], "source": r["source"], "conservative": r.get("conservative", False)}
    ev = [{"schema": SCHEMA, "id": f"{lid}:EST:TIDE_WINDOW:{a}", "location": loc, "eventType": "TIDE_WINDOW",
           "eventClassifierCode": "EST", "start": a.replace("Z", ":00Z"), "end": b.replace("Z", ":00Z"),
           "probability": None, "basis": basis, "issued": tides.get("issued_utc"), "attribution": tides.get("notice")}
          for a, b in d["windows"]]
    ev.append({"schema": SCHEMA, "id": f"{lid}:REQ:{'ARRIVAL' if 'arrival' in r['move'] else 'DEPARTURE'}:{d['draft_m']}",
               "location": loc, "eventType": "ARRIVAL" if "arrival" in r["move"] else "DEPARTURE",
               "eventClassifierCode": "REQ",
               "eventDateTime": None if not d["next_open"] else d["next_open"].replace("Z", ":00Z"),
               "probability": None, "basis": dict(basis, rule_req="next tide window for this draft"),
               "issued": tides.get("issued_utc"), "attribution": tides.get("notice")})
    return ev
