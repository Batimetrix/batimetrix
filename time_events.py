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

Departures (Black Sea and Baltic routes, the departure bulletin): every candidate departure
hour is an EST "DEPARTURE_OPTION" with its weather cost (extra voyage time against calm water
= extra fuel); the REQ "DEPARTURE" is the cheapest hour inside the user's slack (hours the ship
would wait anyway), with its value in euros and the break-even day cost; an EST "ARRIVAL"
follows it. A gain under one point is inside the model's error, so the REQ is then "now".

Straits (the Bosphorus, bosphorus.py): EST "DAYLIGHT_WINDOW" for every day (sunrise to sunset,
the rule for large ships), EST "STRAIT_WAITING" from the latest reported delay (with its date
and source), and for a given ETA an EST "STRAIT_TRANSIT" (after the wait, moved into daylight)
and the REQ "ARRIVAL": as late as a slower approach allows, so part of the wait is spent at sea.

Ice (Baltic winter ports, ice_window.py): every assistance restriction is an EST
"ICE_RESTRICTION" (minimum ice class and deadweight, from its start date); for a ship (ice
class, deadweight) and ETA the REQ "ARRIVAL" is the ETA if the ship qualifies for icebreaker
assistance then (with the time its window closes, if a stricter restriction is announced), or
the first time it qualifies again.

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
MEANINGFUL_PTS = 1.0
CLASSIFIERS = ("EST", "REQ", "PLN", "ACT")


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


def from_departure(route, sea, speed_kn, fuel_eur, eua_eur, issued, attribution=None, slack_h=24.0, now=None):
    """EST departure options, a REQ departure inside the user's slack (with its value and the
    break-even day cost) and the EST arrival that follows it, for one bulletin route."""
    now = now or datetime.now(timezone.utc)
    lid = f"{sea}:{route['key']}:{route.get('direction', 'out')}"
    loc = {"id": lid, "name": f"{route.get('from_name')} \u2192 {route.get('to_name')}",
           "region": {"black_sea": "Black Sea", "baltic": "Baltic Sea"}.get(sea, sea), "lat": None, "lon": None}
    nm = route.get("route_nm")
    opts = [(_p(t), x) for t, x, partial in route.get("curve") or [] if not partial and x is not None]
    if not opts:
        return []
    t_now, x_now = _p(route["now"]["t"]), route["now"]["extra"]

    def hours(x):
        return None if not nm or not speed_kn else nm / speed_kn * (1 + x / 100.0)

    common = {"issued": issued, "attribution": attribution}
    ev = [dict(common, schema=SCHEMA, id=f"{lid}:EST:DEPARTURE_OPTION:{_iso(t)}", location=loc,
               eventType="DEPARTURE_OPTION", eventClassifierCode="EST", eventDateTime=_iso(t), probability=None,
               basis={"extra_voyage_time_pct": round(x, 2), "voyage_h": None if hours(x) is None else round(hours(x), 1),
                      "model": "site wave/wind/current model, reference ship"})
          for t, x in opts]
    inside = [(t, x) for t, x in opts if t_now <= t <= t_now + timedelta(hours=max(0.0, slack_h))] or [(t_now, x_now)]
    t_best, x_best = min(inside, key=lambda o: (o[1], o[0]))
    gain = x_now - x_best
    if gain < MEANINGFUL_PTS:
        t_req, x_req, note = t_now, x_now, "the best hour inside your slack gains less than one point: inside the model's error"
    else:
        t_req, x_req, note = t_best, x_best, None
    gain = x_now - x_req
    fuel = route.get("fuel_calm_t")
    saved_t = None if fuel is None else max(0.0, fuel * gain / 100.0)
    per_t = fuel_eur + (route.get("co2_per_fuel") or 3.151) * eua_eur * (route.get("ets_share") or 0.0)
    value = None if saved_t is None else saved_t * per_t
    delay_h = (t_req - t_now).total_seconds() / 3600.0
    be = None if value is None or delay_h <= 0 else value / (delay_h / 24.0)
    ev.append(dict(common, schema=SCHEMA, id=f"{lid}:REQ:DEPARTURE:{slack_h:g}", location=loc, eventType="DEPARTURE",
                   eventClassifierCode="REQ", eventDateTime=_iso(t_req), probability=None,
                   basis={"rule": "lowest extra voyage time within your slack (hours the ship would wait anyway); "
                                  "a gain under one point counts as none",
                          "slack_h": slack_h, "now": _iso(t_now), "extra_now_pct": round(x_now, 2),
                          "extra_req_pct": round(x_req, 2), "gain_pts": round(gain, 2), "delay_h": round(delay_h, 1),
                          "fuel_calm_t": fuel, "fuel_saved_t": None if saved_t is None else round(saved_t, 3),
                          "fuel_eur_per_t": fuel_eur, "eua_eur": eua_eur, "ets_share": route.get("ets_share"),
                          "value_eur": None if value is None else round(value, 0),
                          "break_even_day_cost_eur": None if be is None else round(be, 0),
                          "note": note, "ice": "ice" in (route.get("notes") or []),
                          "warnings": [w.get("id") for w in route.get("warnings") or []]}))
    h = hours(x_req)
    if h is not None:
        ev.append(dict(common, schema=SCHEMA, id=f"{lid}:EST:ARRIVAL:{slack_h:g}", location=loc, eventType="ARRIVAL",
                       eventClassifierCode="EST", probability=None,
                       eventDateTime=_iso((t_req + timedelta(hours=h) + timedelta(seconds=30)).replace(second=0, microsecond=0)),
                       basis={"after_departure": _iso(t_req), "voyage_h": round(h, 1), "speed_kn": speed_kn,
                              "route_nm": nm}))
    return ev


def from_strait(bp, issued, eta, ship="aframax", rate_usd=None, approach_nm=None, large=True, days=10, now=None):
    """Bosphorus transit window: daylight windows, the reported queue, the expected transit
    and the just-in-time arrival for an ETA, with the delay's cost."""
    now = now or datetime.now(timezone.utc)
    loc = {"id": bp.LOC_ID, "name": getattr(bp, "NAME", "Istanbul Strait (Bosphorus)"), "region": "Black Sea",
           "lat": bp.POINT[0], "lon": bp.POINT[1]}
    common = {"schema": SCHEMA, "issued": issued, "location": loc,
              "attribution": "Turkish Straits rules (UAB); delays as reported by shipping agencies and the press"}
    ev = []
    pl = None
    if eta is not None:
        kw = {} if approach_nm is None else {"approach_nm": approach_nm}
        pl = bp.plan(eta, ship=ship, rate_usd=rate_usd, large=large, now=now, **kw)
        # list the daylight windows at least up to the day after the expected transit, so a long
        # queue's transit is never outside the windows given with it
        days = max(days, (pl["transit_start"].date() - (now - timedelta(hours=12)).date()).days + 2)
    for rise, set_ in bp.daylight_windows(now - timedelta(hours=12), days=days):
        ev.append(dict(common, id=f"{bp.LOC_ID}:EST:DAYLIGHT_WINDOW:{rise.date().isoformat()}", eventType="DAYLIGHT_WINDOW",
                       eventClassifierCode="EST", start=_iso(rise), end=_iso(set_), probability=None,
                       basis={"hours": round((set_ - rise).total_seconds() / 3600.0, 2),
                              "rule": "large ships: daylight Istanbul transit (Directive Art. 15(1), Art. 6(1)); "
                                      "day = sunrise to sunset (Regulation Art. 3)",
                              "method": "NOAA sunrise equation at the strait, about one minute"}))
    q = bp.queue_now(now)
    rt = q["round_trip"]
    if rt:
        ev.append(dict(common, id=f"{bp.LOC_ID}:EST:STRAIT_WAITING:{rt['date']}", eventType="STRAIT_WAITING",
                       eventClassifierCode="EST", eventDateTime=_iso(datetime.fromisoformat(rt["date"]).replace(tzinfo=timezone.utc)),
                       probability=None,
                       basis={"reported_round_trip_days": rt["value"], "reported": rt["date"], "age_days": q["age_days"],
                              "stale": q["stale"], "per_passage_days": q["per_passage_days"], "assumption": q["assumption"],
                              "passage_share": q.get("passage_share"), "share_source": q.get("share_source"),
                              "source": rt["source"], "url": rt["url"], "scope": rt.get("scope")}))
    if pl is not None:
        ev.append(dict(common, id=f"{bp.LOC_ID}:REQ:ARRIVAL:{_iso(eta)}", eventType="ARRIVAL", eventClassifierCode="REQ",
                       eventDateTime=_iso(pl["req_arrival"].replace(microsecond=0)), probability=None,
                       basis={"rule": "arrive as late as a slower approach allows (not below 0.7 x speed), so part of the "
                                      "expected wait is spent at sea instead of at anchor",
                              "eta": _iso(eta), "expected_wait_h": round(pl["wait_h"], 1),
                              "absorbed_at_sea_h": round(pl["absorbed_h"], 1), "left_at_anchor_h": round(pl["wait_left_h"], 1),
                              "approach_nm": pl["approach_nm"], "ref_ship": pl["ref_ship"],
                              "jit_fuel_saved_t": round(pl["jit_fuel_t"], 2)}))
        ev.append(dict(common, id=f"{bp.LOC_ID}:EST:STRAIT_TRANSIT:{_iso(eta)}", eventType="STRAIT_TRANSIT",
                       eventClassifierCode="EST", eventDateTime=_iso(pl["transit_start"].replace(microsecond=0)), probability=None,
                       basis={"eta": _iso(eta), "expected_wait_h": round(pl["wait_h"], 1),
                              "daylight_shift_h": round(pl["daylight_shift_h"], 1), "large_ship_daylight": large,
                              "delay_h": round(pl["delay_h"], 1), "ship": ship, "day_rate_usd": pl["day_rate_usd"],
                              "rate_source": pl["rate_source"], "delay_cost_usd": round(pl["delay_cost_usd"], 0),
                              "stale_queue": q["stale"]}))
    return ev


def from_ice(iw, port, rank, dwt, eta, issued, now=None):
    """Icebreaker-assistance window at one winter port for one ship."""
    now = now or datetime.now(timezone.utc)
    lid = f"ice:{port['locode']}"
    loc = {"id": lid, "name": port["name"], "region": "Baltic Sea", "country": port.get("country"), "lat": None, "lon": None}
    common = {"schema": SCHEMA, "issued": issued, "location": loc, "attribution": iw.ATTRIBUTION}
    ev = []
    for r in port["restrictions"]:
        ev.append(dict(common, id=f"{lid}:EST:ICE_RESTRICTION:{_iso(r['start']) if r['start'] else 'open'}",
                       eventType="ICE_RESTRICTION", eventClassifierCode="EST", probability=None,
                       start=_iso(r["start"]) if r["start"] else None, end=_iso(r["end"]) if r["end"] else None,
                       basis={"text": r["text"], "alternatives": [{"min_ice_class": a["class"], "min_dwt": a["dwt"]}
                                                                  for a in r["alts"]],
                              "announced": bool(r["start"] and r["start"] > now)}))
    w = iw.window(port, rank, dwt, eta)
    cur = w["restriction"]
    if w["eligible"]:
        t_req = eta
        rule = "you qualify for icebreaker assistance at your ETA" + (
            "; arrive before the stricter restriction starts" if w["eligible_until"] else "")
    else:
        t_req = w["eligible_from"]
        rule = "you do not qualify at your ETA; the request is the first time you qualify again" if t_req else \
            "you do not qualify at your ETA and no easing is announced"
    ev.append(dict(common, id=f"{lid}:REQ:ARRIVAL:{_iso(eta)}:{rank}:{dwt}", eventType="ARRIVAL", eventClassifierCode="REQ",
                   eventDateTime=_iso(t_req) if t_req else None, probability=None,
                   basis={"rule": rule, "eta": _iso(eta), "ice_class": iw.LABEL.get(rank, str(rank)), "dwt": dwt,
                          "eligible_at_eta": w["eligible"],
                          "eligible_until": _iso(w["eligible_until"]) if w["eligible_until"] else None,
                          "eligible_from": _iso(w["eligible_from"]) if w["eligible_from"] else None,
                          "restriction_at_eta": cur["text"] if cur else None}))
    return ev
