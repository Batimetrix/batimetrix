"""
Batimetrix - departure bulletin: for every Black Sea and Baltic route, leaving now against the
best departure hour in the next 24 hours, and the best hour in the whole forecast (the OTD).
    page: /bulletin          data: /api/bulletin

Black Sea: worked out here from waves_blacksea.json with wave_model.departures, the same model,
reference ship and numbers as the departure log (8,000 DWT at 12 kn), every 3 h.
Baltic: the newest rows of the Baltic recommendation log, forecasts/latest.json on the
ais-baltic branch (written twice a day by baltic_forecast_log.py; a 140 m ship at 12 kn,
every hour). Read over HTTPS and kept for BALTIC_CACHE_S.

"Extra %" is the extra voyage time against calm water at a constant engine setting, which is
also the extra fuel. Negative means currents or following weather help.

The value of time: a later departure saves fuel (and EU ETS allowances) but costs ship time.
It is free only inside the ship's slack, the hours it would otherwise wait at the destination
(berth or cargo not ready, laycan later). Each route therefore carries the reference ship's
calm-water fuel for the voyage and its ETS share; the page lets the user set the slack, the
fuel price and the ship's day cost, picks the best departure inside the slack, and shows the
break-even day cost above which waiting without slack loses money.

Also the early-arrival page (/arrivals, data: /api/arrivals): the weekly ledger of ships
that arrived early and waited before Finnish ports (validation/arrivals.json on the
ais-baltic branch, written by arrivals_baltic.py), without ship identities. Below it, the
weekly check in Danish waters (dk/latest.json, dk_waits.py): three consecutive days of the
Danish Maritime Authority's AIS, how well a speed-only rule and the ship's own status find a wait,
and waits by type and length (aggregates only).

app2.py turns them on with:  import bulletin; bulletin.register(app, limiter, ROUTES)
"""
import json
import os
import threading
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
WAVES_FILE = os.path.join(HERE, "waves_blacksea.json")
BALTIC_URL = os.environ.get(
    "BALTIC_BULLETIN_URL",
    "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/forecasts/latest.json")
ARRIVALS_URL = os.environ.get(
    "ARRIVALS_URL",
    "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/validation/arrivals.json")
ARRIVALS_CACHE_S = 1800
MODEL_CHECK_URL = os.environ.get(
    "MODEL_CHECK_URL",
    "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/validation/baltic_report.json")
MODEL_CHECK_MAX_D = 9         # the check runs every Monday
SAT_CHECK_URL = os.environ.get("SAT_CHECK_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/sat-data/latest.json")
SAT_CHECK_MAX_H = 30          # sat_truth.yml runs every 6 hours
CHILE_URL = os.environ.get(
    "CHILE_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/chile-data/latest.json")
CHILE_CACHE_S = 1800
SEAL_URL = os.environ.get("SEAL_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/seal-data/index.json")
SEAL_CACHE_S = 600
SEAL_BATCHES_SHOWN = 30
CHILE_CHECK_URL = os.environ.get(
    "CHILE_CHECK_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/chile-data/events/score.json")
LATAM_BASE = os.environ.get(
    "LATAM_BASE", "https://raw.githubusercontent.com/Batimetrix/batimetrix/latam-data")
LATAM_CACHE_S = 1800
DECISIONS_BASE = os.environ.get(
    "DECISIONS_BASE", "https://raw.githubusercontent.com/Batimetrix/batimetrix/decisions-data")
OCEANIA_BASE = os.environ.get(
    "OCEANIA_BASE", "https://raw.githubusercontent.com/Batimetrix/batimetrix/oceania-data")
ICE_SNAPSHOT_URL = os.environ.get(
    "ICE_SNAPSHOT_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/winter/latest.json")
ICE_CACHE_S = 30 * 60
_ICE = {"t": 0.0, "data": None}
ICE_CHARTS_URL = os.environ.get(
    "ICE_CHARTS_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/winter/charts.json")
DK_WAITS_URL = os.environ.get(
    "DK_WAITS_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/dk/latest.json")
ONTOLOGY_BASE = os.environ.get(
    "ONTOLOGY_BASE", "https://raw.githubusercontent.com/Batimetrix/batimetrix/ontology-data")
# Reported actual times (act_intake.py) and the calibration learned from them (calibrate.py)
ACT_BASE = os.environ.get("ACT_BASE", "https://raw.githubusercontent.com/Batimetrix/batimetrix/act-data")
ACT_CACHE_S = 600
ACT_FORM_URL = "https://github.com/Batimetrix/batimetrix/issues/new?template=act_report.yml"
BALTIC_CACHE_S = 900          # re-read the Baltic feed at most every 15 min
BALTIC_TIMEOUT_S = 6
BLACK_CACHE_S = 600           # Black Sea results are worked out again at most every 10 min
BS_DWT, BS_SPEED = 8000, 12.0  # the departure log's reference ship
WINDOW_H = 24
MEANINGFUL_PTS = 1.0          # a smaller difference is inside the model's error: "any time"
FAR_GAIN_PTS = 3.0            # worth mentioning a later OTD when it saves at least this much
ICE_LIMIT = 0.15              # sea-ice cover the model does not handle
RULES_PATH = os.environ.get("RULES_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules.json"))
CHART_RULE_MAX_D = 3          # an ice chart older than this is not used by a rule (the model stays)
PROPOSALS_URL = "https://github.com/Batimetrix/batimetrix/issues?q=label%3Atirion-proposal"
STALE_H = 30                  # a Baltic feed older than this is shown with a warning
SKIP_ROUTES = {"karadeniz_sakin"}   # demo route, not a port pair
# Reference ship fuel: EU MRV 2025 median for general cargo ships, 34.9 kg/nm at their median
# 9.3 kn, scaled with speed squared to 12 kn (reference/mrv_ships.csv.gz).
REF_KG_NM = 58.0
CO2_PER_FUEL = 3.151          # t CO2 per t fuel, the site's factor
EUA_EUR = 86.22               # EUR/t, Platts 18 Dec 2026
EEA = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE IS LI NO".split())
BS_COUNTRIES = {"istanbul_trabzon": ("TR", "TR"), "istanbul_novorossiysk": ("TR", "RU"),
                "odessa_istanbul": ("UA", "TR"), "batumi_constanta": ("GE", "RO")}
# Example values the page starts with; every user sets their own.
FUEL_EUR_DEFAULT = {"black_sea": 545, "baltic": 800}   # VLSFO / 0.1 % S gasoil (Baltic is a SECA)
DAY_COST_EUR_DEFAULT = 15000


def ets_share(a, b):
    ina, inb = (a or "")[:2] in EEA, (b or "")[:2] in EEA
    return 1.0 if ina and inb else 0.5 if ina or inb else 0.0

_lock = threading.Lock()
_cache = {"black": (None, None), "baltic": {"t": 0.0, "data": None, "err": None},
          "ice_charts": {"t": 0.0, "data": None, "err": None},
          "arrivals": {"t": 0.0, "data": None, "err": None},
          "dk_waits": {"t": 0.0, "data": None, "err": None},
          "chile": {"t": 0.0, "data": None, "err": None},
          "chile_check": {"t": 0.0, "data": None, "err": None},
          "seals": {"t": 0.0, "data": None, "err": None},
          "model_check": {"t": 0.0, "data": None, "err": None},
          "sat_check": {"t": 0.0, "data": None, "err": None},
          "latam_brazil": {"t": 0.0, "data": None, "err": None},
          "latam_panama": {"t": 0.0, "data": None, "err": None},
          "latam_parana": {"t": 0.0, "data": None, "err": None},
          "oce_tides": {"t": 0.0, "data": None, "err": None},
          "oce_cook": {"t": 0.0, "data": None, "err": None},
          "oce_coal": {"t": 0.0, "data": None, "err": None},
          "act": {"t": 0.0, "data": None, "err": None},
          "calibration": {"t": 0.0, "data": None, "err": None},
          "dec_latest": {"t": 0.0, "data": None, "err": None},
          "dec_verif": {"t": 0.0, "data": None, "err": None},
          "dec_truth": {"t": 0.0, "data": None, "err": None},
          "ontology": {"t": 0.0, "data": None, "err": None},
          "ice_snapshot": {"t": 0.0, "data": None, "err": None}}


def _ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else None


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def summarise(deps, now_ts, step_h):
    """deps: [{"t", "extra", "partial", ...}] in time order. Leaving now (the slot nearest to
    now), the best slot within WINDOW_H of it, the best slot in the whole forecast and advice."""
    deps = [d for d in deps if d["extra"] is not None and d["t"] >= now_ts - step_h * 1800]
    if not deps:
        return None
    now = deps[0]
    full = [d for d in deps if not d.get("partial")] or deps[:1]
    near = [d for d in full if d["t"] <= now["t"] + WINDOW_H * 3600] or [now]
    best24 = min(near, key=lambda d: (d["extra"], d["t"]))
    otd = min(full, key=lambda d: (d["extra"], d["t"]))
    gain24 = round(now["extra"] - best24["extra"], 1)
    gain_otd = round(now["extra"] - otd["extra"], 1)
    if gain24 >= MEANINGFUL_PTS:
        advice = "wait"
    elif gain_otd >= FAR_GAIN_PTS and otd["t"] > now["t"] + WINDOW_H * 3600:
        advice = "later"
    else:
        advice = "now"
    return {
        "now": {k: now.get(k) for k in ("t", "extra", "max_hs", "max_wind_kn", "hours")},
        "best24": {k: best24.get(k) for k in ("t", "extra", "max_hs", "max_wind_kn", "hours")},
        "otd": {k: otd.get(k) for k in ("t", "extra")},
        "gain24": gain24, "gain_otd": gain_otd, "advice": advice,
        "curve": [[d["t"], d["extra"], bool(d.get("partial"))] for d in deps],
        "_best24": best24,
    }


def _iso_fields(s):
    for k in ("now", "best24", "otd"):
        s[k]["t"] = _iso(s[k]["t"])
    s["curve"] = [[_iso(t), round(x, 2), p] for t, x, p in s["curve"]]
    s.pop("_best24", None)
    return s


# ---------- Black Sea ----------
def _names(key, routes_meta, reverse):
    name = str((routes_meta or {}).get(key, {}).get("name") or key)
    parts = [p.strip() for p in name.replace("->", "→").split("→")]
    a, b = (parts[0], parts[-1]) if len(parts) >= 2 else (name, name)
    return (b, a) if reverse else (a, b)


def _active_warnings(rw, depart_ts, hours):
    t1 = depart_ts + (hours or 0) * 3600
    out = []
    for w in rw.get("warnings") or []:
        f, t = _ts(w.get("from")), _ts(w.get("to"))
        if (f is None or f <= t1) and (t is None or t >= depart_ts):
            out.append({"id": w.get("id"), "cat": w.get("cat"), "subject": w.get("subject")})
    return out


def black_sea(now_ts, routes_meta):
    try:
        mtime = os.path.getmtime(WAVES_FILE)
    except OSError:
        return {"sea": "black_sea", "routes": [], "error": "forecast file missing"}
    key = (mtime, int(now_ts // BLACK_CACHE_S))
    with _lock:
        ck, cv = _cache["black"]
    if ck == key:
        return cv
    import wave_model as wm
    with open(WAVES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    step_h = float(data.get("step_hours") or 3)
    out = []
    for rkey, rw in (data.get("routes") or {}).items():
        if rkey in SKIP_ROUTES:
            continue
        for direction, rev in (("out", False), ("back", True)):
            deps = []
            for d in wm.departures(rw, BS_SPEED, BS_DWT, False, rev, now_ts):
                deps.append({"t": _ts(d["depart"]), "extra": d["extra_pct"], "partial": d.get("partial"),
                             "max_hs": d.get("max_hs"), "max_wind_kn": d.get("max_wind_kn"), "hours": d.get("hours")})
            s = summarise(deps, now_ts, step_h)
            if s is None:
                continue
            a, b = _names(rkey, routes_meta, rev)
            notes = []
            warn = _active_warnings(rw, s["_best24"]["t"], s["_best24"].get("hours"))
            first = deps[0]
            nm = first["hours"] / (1.0 + first["extra"] / 100.0) * BS_SPEED if first.get("hours") else None
            cc = BS_COUNTRIES.get(rkey, ("", ""))
            cc = cc[::-1] if rev else cc
            out.append(dict(_iso_fields(s), key=rkey, direction=direction, from_name=a, to_name=b,
                            warnings=warn, notes=notes, route_nm=round(nm, 1) if nm else None,
                            fuel_calm_t=round(REF_KG_NM * nm / 1000.0, 2) if nm else None,
                            ets_share=ets_share(*cc), co2_per_fuel=CO2_PER_FUEL))
    out.sort(key=lambda r: (-r["gain24"], r["from_name"]))
    res = {"sea": "black_sea", "forecast_utc": data.get("generated_utc"), "wind_run": data.get("wind_run"),
           "step_h": step_h, "ref": {"dwt": BS_DWT, "speed_kn": BS_SPEED},
           "warnings_url": data.get("warnings_url"),
           "warnings_general": [{"id": w.get("id"), "cat": w.get("cat"), "subject": w.get("subject")}
                                for w in data.get("warnings_general") or []],
           "source": data.get("source"), "routes": out, "error": None}
    with _lock:
        _cache["black"] = (key, res)
    return res


# ---------- Baltic ----------
def _fetch_json(name, url, cache_s, now_wall, check):
    """JSON from url, kept for cache_s; on failure the last good copy, retried after 2 minutes."""
    c = _cache[name]
    if c["data"] is not None and now_wall - c["t"] < cache_s:
        return c["data"], c["err"]
    if c["data"] is None and c["err"] and now_wall - c["t"] < 120:
        return None, c["err"]        # failed a moment ago: do not hammer the server
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "batimetrix-bulletin"})
        with urllib.request.urlopen(req, timeout=BALTIC_TIMEOUT_S) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not check(data):
            raise ValueError("unexpected feed")
        with _lock:
            _cache[name] = {"t": now_wall, "data": data, "err": None}
        return data, None
    except Exception as e:  # noqa
        code = getattr(e, "code", None)
        err = "not_published_yet" if code == 404 else f"not reachable ({type(e).__name__})"
        with _lock:
            _cache[name] = {"t": now_wall - cache_s + 120 if c["data"] is not None else now_wall,
                            "data": c["data"], "err": err}
        return c["data"], err


def _baltic_feed(now_wall):
    data, err = _fetch_json("baltic", BALTIC_URL, BALTIC_CACHE_S, now_wall,
                            lambda d: isinstance(d.get("routes"), list))
    return data, (f"Baltic feed {err}" if err else None)


SAFE_ARRIVAL_KEYS = ("port", "prev_port", "ata", "wait_h", "speed_kn", "jit_speed_kn", "fuel_saved_t",
                     "ets_eur", "mrv_type")


def arrivals_report(now_wall=None):
    """The latest early-arrival report, without ship identities."""
    data, err = _fetch_json("arrivals", ARRIVALS_URL, ARRIVALS_CACHE_S, time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and "generated_utc" in d)
    if not data:
        return {"report": None, "error": err or "not_published_yet"}
    rep = dict(data)
    rep["largest"] = [{k: x.get(k) for k in SAFE_ARRIVAL_KEYS} for x in data.get("largest") or []]
    return {"report": rep, "error": None}


DK_KEYS = ("day", "days", "made_utc", "source", "attribution", "terms", "sample", "status", "waits", "note")


def dk_waits(now_wall=None):
    """Three consecutive days of Danish AIS a week (dk_waits.py, ais-baltic branch): how well the ship's own
    'At anchor' status and a speed-only rule find a wait, and waits by type and length. Aggregates only;
    the detector's full grid stays on the branch."""
    data, err = _fetch_json("dk_waits", DK_WAITS_URL, ARRIVALS_CACHE_S, time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.dk-waits/1")
    if not data:
        return {"report": None, "error": err or "not_published_yet"}
    det = data.get("detector") or {}
    rep = {k: data.get(k) for k in DK_KEYS}
    rep["detector"] = {k: det.get(k) for k in ("label", "fitted_on", "scored_on", "chosen", "fit", "held_out", "page_rule")}
    return {"report": rep, "error": None}


_rules_cache = {"mtime": None, "data": {"rules": []}}


def rules_in_force():
    """rules.json: the rule changes a maintainer approved on a Tirion proposal (ice_rules.py)."""
    try:
        mt = os.path.getmtime(RULES_PATH)
        if mt != _rules_cache["mtime"]:
            with open(RULES_PATH, encoding="utf-8") as f:
                d = json.load(f)
            ok = [r for r in d.get("rules") or [] if isinstance(r, dict) and r.get("rule")
                  and (r.get("locode") or r.get("port"))
                  and r.get("issue") and r.get("approved_by") and r.get("approved_utc")]
            _rules_cache.update(mtime=mt, data={"rules": ok, "note": d.get("note")})
    except (OSError, ValueError):
        _rules_cache.update(mtime=None, data={"rules": []})
    return _rules_cache["data"]


def chart_floors(now_ts=None):
    """{locode: {...}} for the ports where an approved ice_chart_floor rule applies now: the ice chart
    is in season, at most CHART_RULE_MAX_D days old and has a value for the port."""
    now_ts = time.time() if now_ts is None else now_ts
    rs = [r for r in rules_in_force()["rules"] if r["rule"] == "ice_chart_floor"]
    if not rs:
        return {}
    ch, _ = ice_charts()
    ct = _ts((ch or {}).get("chart_time"))
    fresh = bool(ch and ch.get("in_season") and ct is not None and now_ts - ct <= CHART_RULE_MAX_D * 86400)
    by = {p.get("locode"): p for p in (ch or {}).get("ports") or []}
    out = {}
    for r in rs:
        p = by.get(r["locode"])
        if fresh and p and p.get("conc_mean") is not None:
            out[r["locode"]] = {"pct": float(p["conc_mean"]), "chart_time": ch.get("chart_time"),
                                "issue": r["issue"], "rule": r["id"] if r.get("id") else f"ice_chart_floor:{r['locode']}"}
    return out


def seals_data(now_wall=None):
    """The sealed record (seal.py, seal-data branch): SHA-256 of every new version of the forecasts and
    records, batched, chained and stamped with OpenTimestamps."""
    data, err = _fetch_json("seals", SEAL_URL, SEAL_CACHE_S, time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.seals/1")
    if not data:
        return {"index": None, "error": err or "not_published_yet"}
    d = dict(data)
    d["batches"] = (data.get("batches") or [])[-SEAL_BATCHES_SHOWN:]
    return {"index": d, "error": None, "repo": "https://github.com/Batimetrix/batimetrix",
            "raw": "https://raw.githubusercontent.com/Batimetrix/batimetrix"}


def chile_check(now_wall=None):
    """The record of Camport's port reports and how the outlook scored against them (chile_events.py)."""
    data, err = _fetch_json("chile_check", CHILE_CHECK_URL, CHILE_CACHE_S, time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.chile-score/1")
    if not data:
        return {"report": None, "error": err or "not_published_yet"}
    keep = ("made_utc", "source", "url", "reports", "from", "to", "tally", "watch", "pod", "far", "swell_observations",
            "by_port", "last", "note")
    return {"report": {k: data.get(k) for k in keep}, "error": None}


def baltic(now_ts, feed=None):
    if feed is None:
        feed, err = _baltic_feed(time.time())
    else:
        err = None
    if not feed:
        return {"sea": "baltic", "routes": [], "error": err or "no Baltic feed yet"}
    issued = _ts(feed.get("issued_utc"))
    age_h = None if issued is None else round((now_ts - issued) / 3600.0, 1)
    floors = chart_floors(time.time())
    out = []
    for r in feed.get("routes", []):
        first = _ts(r.get("first_dep_utc"))
        step = float(r.get("step_h") or feed.get("step_h") or 1)
        if first is None:
            continue
        deps = [{"t": first + i * step * 3600, "extra": _f(x), "partial": False}
                for i, x in enumerate(r.get("extra_pct") or [])]
        s = summarise(deps, now_ts, step)
        if s is None:
            continue
        notes = []
        ice_model = _f(r.get("ice_max"))
        ice_eff, ice_rule = ice_model, None
        for code in (r.get("from"), r.get("to")):          # an approved rule: the chart is the floor at this port
            fl = floors.get(code)
            if fl and fl["pct"] / 100.0 > (ice_eff or 0):
                ice_eff = round(fl["pct"] / 100.0, 3)
                ice_rule = {"rule": fl["rule"], "locode": code, "issue": fl["issue"], "chart_time": fl["chart_time"],
                            "chart_pct": fl["pct"]}
        if (ice_eff or 0) > ICE_LIMIT:
            notes.append("ice")
        if r.get("cut_at_model_edge"):
            notes.append("cut")
        out.append(dict(_iso_fields(s), key=r.get("key"), direction="out",
                        from_name=r.get("from_name") or r.get("from"), to_name=r.get("to_name") or r.get("to"),
                        from_code=r.get("from"), to_code=r.get("to"), route_nm=_f(r.get("route_nm")),
                        ice_max=ice_model, ice_eff=ice_eff, ice_rule=ice_rule, warnings=[], notes=notes,
                        fuel_calm_t=round(REF_KG_NM * _f(r.get("route_nm")) / 1000.0, 2) if _f(r.get("route_nm")) else None,
                        ets_share=ets_share(r.get("from"), r.get("to")), co2_per_fuel=CO2_PER_FUEL))
    out.sort(key=lambda r: (-r["gain24"] if "ice" not in r["notes"] else 99, r["from_name"]))
    return {"sea": "baltic", "forecast_utc": feed.get("issued_utc"), "age_h": age_h,
            "stale": age_h is not None and age_h > STALE_H,
            "wind_run": next((r.get("wind_run") for r in feed.get("routes", []) if r.get("wind_run")), None),
            "step_h": feed.get("step_h", 1), "ref": {"len_m": feed.get("ref_len_m"), "speed_kn": feed.get("ref_speed_kn")},
            "source": feed.get("sources"), "routes": out, "model_check": model_check(), "error": err}


def model_check(now_wall=None):
    """How much whole legs slowed in rough seas against what the model gives (validate_baltic.py, weekly)."""
    now_wall = time.time() if now_wall is None else now_wall
    data, err = _fetch_json("model_check", MODEL_CHECK_URL, ARRIVALS_CACHE_S, now_wall,
                            lambda d: isinstance(d, dict) and "generated_utc" in d)
    if not data:
        return {"status": None, "error": err or "not_published_yet"}
    made = _ts(data.get("generated_utc"))
    age_d = None if made is None else round((now_wall - made) / 86400.0, 1)
    bl = data.get("between_legs")
    if not bl:
        return {"status": None, "generated_utc": data.get("generated_utc"), "age_d": age_d,
                "error": "between_legs_not_run_yet"}
    pick = ("ships", "observed_pct", "model_pct", "ratio", "ratio_ci95", "slower_than_model_share")
    head, other = bl.get("head_or_bow_seas") or {}, bl.get("beam_or_following_seas") or {}
    return {"status": bl.get("status"), "generated_utc": data.get("generated_utc"), "age_d": age_d,
            "stale": age_d is not None and age_d > MODEL_CHECK_MAX_D,
            "head_or_bow_seas": {k: head.get(k) for k in pick if k in head},
            "beam_or_following_seas": {k: other.get(k) for k in pick if k in other},
            "storms": bl.get("storms"), "storms_with_enough_ships": bl.get("storms_with_enough_ships"),
            "legs_kept": bl.get("legs_kept"), "rough_legs_matched_on_draught": bl.get("rough_legs_matched_on_draught"),
            "rules": bl.get("rules"), "verdict": bl.get("verdict"), "error": None}


def sat_check(now_wall=None, full=False):
    """The Black Sea wave forecasts against what satellite altimeters measured (sat_truth.py, every 6 h)."""
    now_wall = time.time() if now_wall is None else now_wall
    data, err = _fetch_json("sat_check", SAT_CHECK_URL, 900, now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.sat-check/1")
    if not data:
        return {"report": None, "error": err or "not_published_yet"}
    made = _ts(data.get("made_utc"))
    age_h = None if made is None else round((now_wall - made) / 3600.0, 1)
    read = sum(1 for a in (data.get("access") or {}).values() if isinstance(a, dict) and a.get("how"))
    rep = data if full else {k: data.get(k) for k in ("made_utc", "product", "counts", "scores_30d", "verdict", "method")}
    return {"report": rep, "age_h": age_h, "stale": age_h is not None and age_h > SAT_CHECK_MAX_H,
            "missions_read": read, "error": None}


def bulletin(routes_meta=None, now_ts=None):
    now_ts = time.time() if now_ts is None else now_ts
    seas = []
    for fn in (lambda: black_sea(now_ts, routes_meta), lambda: baltic(now_ts)):
        try:
            seas.append(fn())
            if seas[-1].get("sea") == "black_sea":
                seas[-1] = dict(seas[-1], sat_check=sat_check())
        except Exception as e:  # noqa: one sea failing must not take the page down
            seas.append({"sea": "?", "routes": [], "error": f"{type(e).__name__}"})
    return {"generated_utc": _iso(now_ts), "window_h": WINDOW_H, "meaningful_pts": MEANINGFUL_PTS,
            "economics": {"ref_kg_nm": REF_KG_NM, "eua_eur": EUA_EUR, "fuel_eur_default": FUEL_EUR_DEFAULT,
                          "day_cost_eur_default": DAY_COST_EUR_DEFAULT},
            "seas": seas}


def chile_outlook(now_wall=None):
    """The latest Chile port-closure outlook (chile-data branch)."""
    data, err = _fetch_json("chile", CHILE_URL, CHILE_CACHE_S, time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and isinstance(d.get("ports"), list))
    if not data:
        return {"outlook": None, "error": err or "not_published_yet"}
    out = dict(data)
    out["ports"] = [dict({k: v for k, v in p.items() if k != "steps"}, n_steps=len(p.get("steps") or []),
                         last_step=(p.get("steps") or [[None]])[-1][0]) for p in data["ports"]]
    return {"outlook": out, "error": None}


def latam_data(now_wall=None):
    """Brazil, Panama and Parana outputs from the latam-data branch (each may be missing)."""
    now_wall = time.time() if now_wall is None else now_wall
    out = {"brazil": None, "panama": None, "parana": None, "errors": {}}
    for k in ("brazil", "panama", "parana"):
        data, err = _fetch_json("latam_" + k, f"{LATAM_BASE}/{k}/latest.json", LATAM_CACHE_S, now_wall,
                                lambda d: isinstance(d, dict) and "issued_utc" in d)
        if data:
            out[k] = {kk: vv for kk, vv in data.items() if kk != "log"}
        if err:
            out["errors"][k] = err
    return out


def oceania_data(now_wall=None):
    """Tide windows, Cook Strait risk and coal queues from the oceania-data branch."""
    now_wall = time.time() if now_wall is None else now_wall
    out = {"tides": None, "cook": None, "coal": None, "errors": {}}
    for k in ("tides", "cook", "coal"):
        data, err = _fetch_json("oce_" + k, f"{OCEANIA_BASE}/{k}/latest.json", LATAM_CACHE_S, now_wall,
                                lambda d: isinstance(d, dict) and "issued_utc" in d)
        if data:
            out[k] = {kk: vv for kk, vv in data.items() if kk != "log"}
        if err:
            out["errors"][k] = err
    return out


def decisions_data(now_wall=None, with_truth=False):
    """Ensemble probabilities and their verification from the decisions-data branch."""
    now_wall = time.time() if now_wall is None else now_wall
    out = {"latest": None, "verification": None, "errors": {}}
    names = [("latest", "dec_latest", "latest.json"), ("verification", "dec_verif", "verification.json")]
    if with_truth:
        names.append(("truth", "dec_truth", "truth.json"))
    for k, ck, fn in names:
        data, err = _fetch_json(ck, f"{DECISIONS_BASE}/{fn}", LATAM_CACHE_S, now_wall,
                                lambda d: isinstance(d, dict))
        if data:
            out[k] = {kk: vv for kk, vv in data.items() if kk != "log"} if k == "latest" else data
        if err:
            out["errors"][k] = err
    return out


def _iso_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def calibration_data(now_wall=None):
    """What calibrate.py learned from reported actual times (act-data branch); until it exists the
    defaults in gates.json apply."""
    data, err = _fetch_json("calibration", f"{ACT_BASE}/calibration.json", ACT_CACHE_S,
                            time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.calibration/1")
    return {"calibration": data, "error": err}


def act_data(now_wall=None):
    """Reported actual times (ACT), as act_intake.py keeps them on the act-data branch, with the
    calibration and the link to the report form."""
    data, err = _fetch_json("act", f"{ACT_BASE}/act/latest.json", ACT_CACHE_S,
                            time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.act/1")
    cal = calibration_data(now_wall)
    return {"act": data, "error": err, "calibration": cal["calibration"], "calibration_error": cal["error"],
            "form": ACT_FORM_URL, "site_form": ACT_SITE_PATH, "site_form_state": act_site_state(now_wall)}


# ---------- the site's report form (/act): a reporter needs no GitHub account ----------
# The answers are checked here with act_intake.validate(), the same rules as the GitHub issue form,
# so a report that is incomplete or holds something like an IMO or MMSI number never reaches a public
# page. A complete report is opened as an issue with nothing but the canonical answers, by a token
# that may only write issues on this repository (ACT_ISSUE_TOKEN, set on the server, never in the
# repository); act_intake.yml then checks and records it as usual. The reporter's IP address and
# identity are not kept by Tirion (the host keeps its own standard access logs).
ACT_SITE_PATH = "/act"
GITHUB_API = os.environ.get("ACT_GITHUB_API", "https://api.github.com")
ACT_REPO = os.environ.get("ACT_REPO", "Batimetrix/batimetrix")
ACT_TOKEN_CHECK_S = 6 * 3600
ACT_MAX_BODY = 4096
ACT_SITE_NOTE = "_Sent through the site form (/act), with no GitHub account; act_intake.py checks it again._"
_ACT_TOKEN = {"t": 0.0, "state": None}


def _act_token():
    return (os.environ.get("ACT_ISSUE_TOKEN") or "").strip()


def _gh_api(method, path, body=None, token=None, timeout=20):
    req = urllib.request.Request(
        f"{GITHUB_API}{path}", method=method, data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "tirion-act-site", "Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8") or "null")


def act_site_state(now_wall=None):
    """off: no token on the server (the GitHub form is the way in); on: GitHub accepts the token for
    the repository; rejected: it does not (expired or revoked); unknown: GitHub did not answer."""
    tok = _act_token()
    if not tok:
        return "off"
    now_wall = time.time() if now_wall is None else now_wall
    if _ACT_TOKEN["state"] in ("on", "rejected") and now_wall - _ACT_TOKEN["t"] < ACT_TOKEN_CHECK_S:
        return _ACT_TOKEN["state"]
    try:
        st, _ = _gh_api("GET", f"/repos/{ACT_REPO}", token=tok, timeout=8)
        state = "on" if st == 200 else "unknown"
    except urllib.error.HTTPError as e:
        state = "rejected" if e.code in (401, 403, 404) else "unknown"
    except Exception:  # noqa
        state = "unknown"
    _ACT_TOKEN.update(t=now_wall, state=state)
    return state


def _act_validate(payload, now=None):
    import act_intake as ai
    form = ai.form_from_fields(payload if isinstance(payload, dict) else {})
    rep, problems, kept = ai.validate(form, now or datetime.now(timezone.utc))
    return ai, form, rep, problems, kept


def act_check(payload, now=None):
    """The site form's answers checked, nothing opened: {ok, problems (en), problems_tr, gate}."""
    ai, form, rep, problems, kept = _act_validate(payload, now)
    return {"ok": not problems, "problems": problems, "problems_tr": [ai.problem_tr(x) for x in problems],
            "gate": rep["gate"] if rep else None}


def act_submit(payload, now=None):
    """-> (HTTP status, answer). Opens an issue only for a report that validate() accepts."""
    ai, form, rep, problems, kept = _act_validate(payload, now)
    if problems:
        return 400, {"ok": False, "problems": problems, "problems_tr": [ai.problem_tr(x) for x in problems]}
    tok = _act_token()
    if not tok:
        return 503, {"ok": False, "error": "site_form_off", "form": ACT_FORM_URL}
    body = ai.canonical_body(form, kept, note=ACT_SITE_NOTE)
    try:
        _, d = _gh_api("POST", f"/repos/{ACT_REPO}/issues",
                       {"title": ai.title_for(rep, kept), "body": body, "labels": ["act-report"]}, token=tok)
        n = d["number"]
        # GitHub drops labels silently when the token may not set them: the intake runs only on the label
        if "act-report" not in [x.get("name") for x in d.get("labels") or []]:
            _gh_api("POST", f"/repos/{ACT_REPO}/issues/{n}/labels", {"labels": ["act-report"]}, token=tok)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            _ACT_TOKEN.update(t=time.time(), state="rejected")
        return 502, {"ok": False, "error": f"github_{e.code}", "form": ACT_FORM_URL}
    except Exception:  # noqa
        return 502, {"ok": False, "error": "github_unreachable", "form": ACT_FORM_URL}
    return 201, {"ok": True, "issue": n, "url": d.get("html_url"), "gate": rep["gate"]}


def gates_data():
    """The gate registry (gates.json): every kind of gate Tirion serves and the questions that test it."""
    with open(os.path.join(HERE, "gates.json"), encoding="utf-8") as f:
        return json.load(f)


STARTED_UTC = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def version_data():
    """Which commit the live site is running (Render sets RENDER_GIT_COMMIT on every deploy)."""
    return {"commit": os.environ.get("RENDER_GIT_COMMIT") or None, "branch": os.environ.get("RENDER_GIT_BRANCH") or None,
            "started_utc": STARTED_UTC}


def crosswalk_data():
    """Tirion's time language set beside Airport CDM (crosswalk.json), with how close each pair is."""
    with open(os.path.join(HERE, "crosswalk.json"), encoding="utf-8") as f:
        return json.load(f)


def _bosphorus():
    """The Bosphorus module with the current calibration applied (default share until there is one)."""
    import bosphorus as bp
    bp.set_calibration(calibration_data()["calibration"])
    return bp


STRAITS_REF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reference", "turkish_straits.json")


def straits_context():
    """Official counts and published research for the Istanbul Strait (reference/turkish_straits.json),
    as lines for the page: what an average ship meets, next to Tirion's large-tanker winter estimate."""
    try:
        with open(STRAITS_REF, encoding="utf-8") as f:
            ref = json.load(f)
    except (OSError, ValueError):
        return {"items": [], "error": "reference file missing"}
    off = sorted([r for r in ref.get("official") or [] if r.get("strait") == "Istanbul" and str(r.get("period")).isdigit()],
                 key=lambda r: r["period"], reverse=True)
    res = {r["id"]: r for r in ref.get("research") or []}
    items = []

    def tr_n(n):
        return f"{n:,}".replace(",", ".")
    if off:
        a = off[0]
        prev = ", ".join(f"{r['period']}: {r['transits']:,}" for r in off[1:3])
        prev_tr = ", ".join(f"{r['period']}: {tr_n(r['transits'])}" for r in off[1:3])
        per_day = round(a["transits"] / 365)
        items.append({"text": {"en": f"Official count: {a['transits']:,} ships passed the Istanbul Strait in {a['period']} "
                                     f"({prev}), about {per_day} a day ({a['publisher']}).",
                               "tr": f"Resmi sayı: {a['period']} yılında İstanbul Boğazı'ndan {tr_n(a['transits'])} gemi geçti "
                                     f"({prev_tr}), günde ortalama yaklaşık {per_day} (Ulaştırma ve Altyapı Bakanlığı verisi, "
                                     f"Anadolu Ajansı aracılığıyla)."},
                      "url": a["url"]})
        cap = res.get("capacity")
        if cap:
            share = round(100 * a["transits"] / cap["value"])
            items.append({"text": {"en": f"A simulation study puts the capacity at the current service level at about "
                                         f"{cap['value']:,} ships a year ({cap['cite']}): {a['period']}'s traffic was {share} % "
                                         f"of it. That is all traffic: the long queues of large tankers come mostly from "
                                         f"the rules, weather and checks (the causes in the reported delays below), not "
                                         f"from volume alone.",
                                   "tr": f"Bir benzetim çalışmasına göre mevcut hizmet düzeyinde kapasite yılda yaklaşık "
                                         f"{tr_n(cap['value'])} gemi ({cap['cite']}): {a['period']} trafiği bunun %{share}'ü. "
                                         f"Bu tüm trafik içindir; büyük tankerlerin uzun kuyrukları daha çok kurallardan, "
                                         f"havadan ve denetimlerden kaynaklanır (yukarıdaki gecikme raporlarındaki "
                                         f"sebepler), yalnızca hacimden değil."},
                          "url": cap["url"]})
    w = res.get("mean_wait_2010_2019")
    if w:
        items.append({"text": {"en": f"Average wait for a passage in 2010-2019: {w['value']} h for all ships (Dardanelles "
                                     f"{w['dardanelles']} h) ({w['cite']}). Tirion's estimate above is for large tankers in "
                                     f"winter queues, which wait far longer than the average ship.",
                               "tr": f"2010-2019 arasında bir geçiş için ortalama bekleme: tüm gemiler için "
                                     f"{str(w['value']).replace('.', ',')} saat (Çanakkale {str(w['dardanelles']).replace('.', ',')} saat) "
                                     f"({w['cite']}). Yukarıdaki Tirion tahmini kış kuyruğundaki büyük tankerler içindir; "
                                     f"onlar ortalama bir gemiden çok daha uzun bekler."},
                      "url": w["url"]})
    o = res.get("waits_2023_2024")
    if o:
        items.append({"text": {"en": f"{o['value']:,} transit records of 2023-2024 show longer waits in winter and spring, "
                                     f"and for piloted ships ({o['cite']}).",
                               "tr": f"2023-2024 yıllarına ait {tr_n(o['value'])} geçiş kaydı, kış ve ilkbaharda ve kılavuz "
                                     f"kaptan alan gemilerde beklemenin daha uzun olduğunu gösteriyor ({o['cite']})."},
                      "url": o["url"]})
    return {"items": items, "error": None}


def bosphorus_data(now=None):
    """The Bosphorus page: the reported queue (ledger), the rules and ten daylight windows."""
    bp = _bosphorus()
    now = now or datetime.now(timezone.utc)
    q = bp.queue_now(now)
    days = [{"rise": r.strftime("%Y-%m-%dT%H:%M:%SZ"), "set": s_.strftime("%Y-%m-%dT%H:%M:%SZ"),
             "hours": round((s_ - r).total_seconds() / 3600.0, 2)} for r, s_ in bp.daylight_windows(now, days=10)]
    jr, js = bp.sun_times(datetime(now.year, 6, 21).date())
    return {"made_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "loc": bp.LOC_ID, "point": list(bp.POINT),
            "queue": q, "reports": sorted(bp.REPORTS, key=lambda r: r["date"], reverse=True), "rules": bp.RULES,
            "daylight": days, "summer_hours": round((js - jr).total_seconds() / 3600.0, 2),
            "day_rates": bp.DAY_RATE_USD, "rate_source": bp.RATE_SOURCE, "approach_nm": bp.APPROACH_NM,
            "stale_days": bp.STALE_DAYS, "transit_h": bp.TRANSIT_H, "act_form": ACT_SITE_PATH,
            "context": straits_context()}


def ice_data(now_wall=None):
    """Winter-port assistance restrictions: read live from Digitraffic (30 min cache), else the
    last snapshot kept on the ais-baltic branch."""
    import ice_window as iw
    now_wall = time.time() if now_wall is None else now_wall
    if _ICE["data"] is not None and now_wall - _ICE["t"] < ICE_CACHE_S:
        return _ICE["data"]
    out = {"ports": [], "source": None, "fetched_utc": None, "error": None}
    try:
        out["ports"] = iw.parse(iw.get_json(timeout=12, tries=1))
        out["source"] = "live"
        out["fetched_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception as e:  # noqa
        out["error"] = f"live: {type(e).__name__}"
        snap, err = _fetch_json("ice_snapshot", ICE_SNAPSHOT_URL, ICE_CACHE_S, now_wall,
                                lambda d: isinstance(d, dict) and isinstance(d.get("ports"), list))
        if snap:
            out["ports"] = iw.from_json(snap["ports"])
            out["source"] = "snapshot"
            out["fetched_utc"] = snap.get("fetched_utc")
        elif err:
            out["error"] += f"; snapshot: {err}"
    _ICE.update(t=now_wall, data=out)
    return out


def ice_status(restrictions, now):
    """'in_force' (a restriction has started and not ended), 'announced' (none in force, one starts
    later) or 'last_season' (every restriction listed has ended: the feed keeps last winter's)."""
    import ice_window as iw
    if iw.active(restrictions, now):
        return "in_force"
    if any(r["start"] and r["start"] > now for r in restrictions):
        return "announced"
    return "last_season"


def ice_counts(ports, now):
    """How many winter ports have a restriction in force, only announced, or only last season's."""
    c = {"in_force": 0, "announced": 0, "last_season": 0}
    for p in ports:
        if p.get("restrictions"):
            c[ice_status(p["restrictions"], now)] += 1
    c["with_any"] = sum(c.values())
    return c


def ice_charts(now_wall=None):
    """Observed ice at the winter-port approaches (baltic_ice.py: FMI/SMHI ice charts via Copernicus,
    with the Baltic model's concentration beside them), from the ais-baltic branch."""
    data, err = _fetch_json("ice_charts", ICE_CHARTS_URL, ICE_CACHE_S, time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and d.get("schema") == "tirion.ice-charts/1")
    return data, err


def ice_summary(now=None):
    import ice_window as iw
    now = now or datetime.now(timezone.utc)
    d = ice_data()
    ports = []
    for p in d["ports"]:
        if not p["restrictions"]:
            continue
        cur = iw.active(p["restrictions"], now)
        nxt = [r for r in p["restrictions"] if r["start"] and r["start"] > now]
        ports.append({"locode": p["locode"], "name": p["name"], "country": p.get("country"),
                      "status": ice_status(p["restrictions"], now),
                      "now": cur["text"] if cur else None, "now_alts": cur["alts"] if cur else [],
                      "since": cur["start"].strftime("%Y-%m-%dT%H:%M:%SZ") if cur and cur["start"] else None,
                      "next": [{"start": r["start"].strftime("%Y-%m-%dT%H:%M:%SZ"), "text": r["text"], "alts": r["alts"]}
                               for r in nxt]})
    ch, ch_err = ice_charts()
    by = {r["locode"]: {k: r[k] for k in ("conc_mean", "conc_max", "share_ice", "thick_mean_cm", "thick_max_cm",
                                          "model_conc_mean", "cells") if k in r}
          for r in (ch or {}).get("ports") or []}
    floors = chart_floors()
    in_force = {r["locode"]: r for r in rules_in_force()["rules"] if r["rule"] == "ice_chart_floor"}
    for x in ports:
        if x["locode"] in by:
            x["chart"] = by[x["locode"]]
        if x["locode"] in in_force:
            r = in_force[x["locode"]]
            x["rule"] = {"rule": r.get("id"), "issue": r["issue"], "approved_utc": r["approved_utc"],
                         "applies_now": x["locode"] in floors}
    charts = {"error": ch_err, "chart_time": (ch or {}).get("chart_time"), "in_season": (ch or {}).get("in_season"),
              "made_utc": (ch or {}).get("made_utc"), "agreement": (ch or {}).get("agreement"),
              "model": (ch or {}).get("model"), "radius_km": (ch or {}).get("radius_km"),
              "attribution": (ch or {}).get("attribution"), "ports": len(by)}
    ports.sort(key=lambda x: (x["country"] or "", x["name"] or ""))
    return {"made_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": d["source"], "fetched_utc": d["fetched_utc"],
            "charts": charts,
            "error": d["error"], "locations": len(d["ports"]), "counts": ice_counts(d["ports"], now),
            "ports": ports, "attribution": iw.ATTRIBUTION, "act_form": ACT_SITE_PATH,
            "classes": ["IA Super", "IA", "IB", "IC", "II", "III", "none"]}


SSH_FILE = os.path.join(HERE, "ssh_live.json")


def sources_data(now=None):
    """Every data source the public pages name, with the evidence that it is read: for a live
    source the time each part was last read and the interval it must be read within, for a fixed
    dataset or a method the file that uses it. Checked daily by the competency question T6."""
    now = now or datetime.now(timezone.utc)

    def part(what, read, max_h, data_to=None, max_data_d=None, **extra):
        """max_h: how long ago it may have been read; max_data_d: how old the newest data in it may be
        (a product can be read on time and still hold old data when its producer pauses)."""
        def hours(t):
            try:
                return round((now.timestamp() - _ts(t if "+" in str(t) or str(t).endswith("Z") else str(t) + "Z")) / 3600.0, 1)
            except (TypeError, ValueError):
                return None
        age = hours(read) if read else None
        dage = round(hours(data_to) / 24.0, 1) if data_to and max_data_d and hours(data_to) is not None else None
        fresh = age is not None and age <= max_h and (max_data_d is None or (dage is not None and dage <= max_data_d))
        return {"what": what, "read_utc": read, "data_to": data_to, "max_age_h": max_h, "age_h": age,
                "max_data_age_d": max_data_d, "data_age_d": dage, "fresh": fresh, **extra}

    def present(rel):
        return {"file": rel, "present": os.path.exists(os.path.join(HERE, rel))}

    try:
        with open(SSH_FILE, encoding="utf-8") as f:
            ssh = json.load(f).get("meta") or {}
    except (OSError, ValueError):
        ssh = {}
    try:
        with open(WAVES_FILE, encoding="utf-8") as f:
            bs = {k: v for k, v in json.load(f).items() if not isinstance(v, (dict, list))}
    except (OSError, ValueError):
        bs = {}
    wall = time.time()
    bal = _baltic_feed(wall)[0] or {}
    dec = decisions_data(wall).get("latest") or {}
    chi = chile_outlook(wall).get("outlook") or {}
    cook = oceania_data(wall).get("cook") or {}
    # a forecast file can be on time and still empty (the producer's dataset failed): judge it by its steps
    chi_ports = [p for p in chi.get("ports") or [] if p.get("n_steps") and p.get("last_step")]
    chi_to = max((p["last_step"] for p in chi_ports), default=None)
    cook_steps = (cook.get("outlook") or {}).get("steps") or []
    cook_to = cook_steps[-1][0] if cook_steps and isinstance(cook_steps[-1], list) else None
    chs = ice_charts(wall)[0] or {}
    arr = arrivals_report(wall).get("report") or {}
    dk = dk_waits(wall).get("report") or {}
    cck = chile_check(wall).get("report") or {}
    satc = sat_check(wall)
    sat = satc.get("report") or {}
    # read means at least one mission's measurements came through, not merely that the job ran
    sat_read = sat.get("made_utc") if satc.get("missions_read") else None
    ice = ice_data(wall)
    week = 9 * 24
    src = [
        {"id": "nasa_ssh", "short": "NASA-SSH", "name": "NASA-SSH simple grid v1.1 (NASA PO.DAAC)", "aliases": ["NASA", "NASA-SSH", "PO.DAAC"],
         "satellite": True, "kind": "live", "provides": "sea surface height anomaly, gridded from satellite altimetry",
         "read_by": "update_ssh.yml (weekly) -> ssh_live.json", "used_by": ["/analyze", "/api/route_check", "SSH tab"],
         "parts": [part("sea surface height", ssh.get("generated_utc"), week, ssh.get("data_end"), 21)]},
        {"id": "nasa_oscar", "short": "OSCAR", "name": "OSCAR v2.0 surface currents (NASA PO.DAAC / ESR)", "aliases": ["OSCAR"],
         "satellite": True, "kind": "live", "provides": "total surface current, 0.25 degree, daily",
         "read_by": "update_ssh.yml (weekly) -> ssh_live.json", "used_by": ["/analyze", "/api/route_check"],
         "parts": [part("surface currents", ssh.get("generated_utc") if ssh.get("currents_date") else None, week,
                        ssh.get("currents_date"), 35, product=(ssh.get("currents_source") or "").split(" ")[0],
                        carried_over=bool(ssh.get("currents_carried_over")))]},
        {"id": "copernicus", "short": "Copernicus", "name": "Copernicus Marine Service", "aliases": ["Copernicus", "CMEMS", "FMI", "SMHI"],
         "satellite": False, "kind": "live",
         "provides": "wave, current and sea-ice analyses and forecasts; the FMI/SMHI Baltic ice charts; "
                     "satellite altimeter wave heights that check the Black Sea forecast",
         "read_by": "refresh_forecast.yml, baltic_forecast.yml, chile_forecast.yml, oceania_data.yml, sat_truth.yml",
         "used_by": ["/bulletin", "/decisions", "/chile", "/oceania", "/ice", "/window"],
         "parts": [part("Black Sea waves and currents", bs.get("generated_utc"), 36),
                   part("Baltic waves, currents and sea ice", bal.get("issued_utc"), 36),
                   part("Chile coast waves", chi.get("issued_utc"), 36, chi_to, 0.5,
                        ports_with_data=f"{len(chi_ports)}/{len(chi.get('ports') or [])}"),
                   part("Cook Strait waves", cook.get("issued_utc"), 36, cook_to, 0.5),
                   # the measurements come in passes, a few a day: the reading is judged, not each pass
                   part("Satellite wave heights (altimeters, WAVE_GLO_PHY_SWH_L3_NRT_014_001)", sat_read, 30,
                        passes=(sat.get("counts") or {}).get("passes"), missions_read=satc.get("missions_read")),
                   # the charts are drawn in the ice season only: out of it, only the reading is checked
                   part("Baltic ice charts (FMI/SMHI)", chs.get("made_utc"), 36,
                        chs.get("chart_time") if chs.get("in_season") else None, 3 if chs.get("in_season") else None,
                        in_season=chs.get("in_season"))]},
        {"id": "ecmwf", "short": "ECMWF", "name": "ECMWF open data (IFS winds, ENS wave ensemble)", "aliases": ["ECMWF"],
         "satellite": False, "kind": "live", "provides": "winds for the Black Sea log; the 50-member wave ensemble",
         "read_by": "refresh_forecast.yml, ensemble_decisions.yml", "used_by": ["/bulletin", "/decisions", "/window"],
         "parts": [part("IFS winds", bs.get("wind_run"), 36),
                   part("ENS wave ensemble", dec.get("issued_utc"), 36, dec.get("ens_run"))]},
        {"id": "fintraffic", "short": "Fintraffic", "name": "Fintraffic Digitraffic", "aliases": ["Fintraffic", "Digitraffic"],
         "satellite": False, "kind": "live", "provides": "winter navigation restrictions; AIS port calls (aggregated)",
         "read_by": "bulletin.py (live, 30 min cache) and baltic_forecast.yml; baltic_validate.yml (weekly)",
         "used_by": ["/ice", "/arrivals", "/bulletin"],
         "parts": [part("winter navigation restrictions", ice.get("fetched_utc"), 36),
                   part("AIS port arrivals", arr.get("generated_utc"), week)]},
        {"id": "dma", "short": "Danish Maritime Authority", "name": "Danish Maritime Authority, historical AIS",
         "aliases": ["Danish Maritime Authority"], "satellite": False, "kind": "live",
         "provides": "three consecutive days of AIS a week in Danish waters: how waits are detected, and waits by ship size (aggregated)",
         "read_by": "dk_waits.yml (weekly) -> ais-baltic dk/latest.json", "used_by": ["/arrivals"],
         "parts": [part("Danish AIS, three days a week", dk.get("made_utc"), week,
                        (dk["day"] + "T00:00:00Z") if dk.get("day") else None, 45)]},
        {"id": "camport", "short": "Camport", "name": "Camport, Situación Operativa de Puertos (Chile)",
         "aliases": ["Camport"], "satellite": False, "kind": "live",
         "provides": "each port's reported state and the kind of reason (facts only), to score the Chile closure outlook",
         "read_by": "chile_events.yml (twice a day) -> chile-data events/score.json", "used_by": ["/chile"],
         "parts": [part("port reports", cck.get("made_utc"), 36,
                        ((cck.get("last") or {}).get("report_utc")), 4, reports=cck.get("reports"))]},
        {"id": "emsa_mrv", "short": "EMSA MRV", "name": "EMSA THETIS-MRV 2025 (reference ships)", "aliases": ["EMSA", "MRV", "THETIS"],
         "satellite": False, "kind": "fixed", "provides": "fuel per nautical mile of reference ship types",
         "evidence": present("reference/mrv_ships.csv.gz")},
        {"id": "tr_straits_ref", "short": "Turkish Straits statistics", "name": "Turkish Straits transit statistics "
         "(Ministry of Transport and Infrastructure, via Anadolu Agency) and published research on waiting times",
         "aliases": ["Ministry of Transport", "Ulaştırma ve Altyapı Bakanlığı"], "satellite": False, "kind": "fixed",
         "provides": "context on /bosphorus: yearly transits, capacity, average waits (numbers with links only)",
         "evidence": present("reference/turkish_straits.json")},
        {"id": "gebco", "short": "GEBCO", "name": "GEBCO 2026 grid", "aliases": ["GEBCO"], "satellite": False, "kind": "fixed",
         "provides": "depth at the route waypoints", "evidence": present("gebco_test.py")},
        {"id": "noaa", "short": "NOAA", "name": "NOAA (AIS for the validation study; solar position equations)", "aliases": ["NOAA"],
         "satellite": False, "kind": "fixed", "provides": "AIS tracks behind the current validation; sunrise and sunset",
         "evidence": present("validation/validate_currents.py")},
    ]
    for s in src:
        s["fresh"] = all(x["fresh"] for x in s["parts"]) if s["kind"] == "live" else bool(s["evidence"]["present"])
    return {"made_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "sources": src,
            "satellite_sources": sum(1 for s in src if s["satellite"]),
            "note": "A live source is fresh when each part was read within its interval; a fixed dataset or "
                    "method when the file that uses it is in the deployed code."}


def ontology_data(now_wall=None):
    """The latest competency-question run (competency.py, ontology-data branch)."""
    data, err = _fetch_json("ontology", f"{ONTOLOGY_BASE}/competency/latest.json", LATAM_CACHE_S,
                            time.time() if now_wall is None else now_wall,
                            lambda d: isinstance(d, dict) and isinstance(d.get("questions"), list))
    return {"report": data, "error": err}


def register(app, limiter, routes_meta):
    from flask import Response, jsonify, request

    def api_sat():
        resp = jsonify(sat_check(full=True))
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def api_bulletin():
        resp = jsonify(bulletin(routes_meta))
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp

    def page_bulletin():
        return Response(PAGE, mimetype="text/html")

    def api_arrivals():
        body = arrivals_report()
        body["dk"] = dk_waits()
        resp = jsonify(body)
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_arrivals():
        return Response(ARRIVALS_PAGE, mimetype="text/html")

    def api_chile():
        body = chile_outlook()
        body["check"] = chile_check()
        resp = jsonify(body)
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_chile():
        return Response(CHILE_PAGE, mimetype="text/html")

    def api_latam():
        resp = jsonify(latam_data())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_latam():
        return Response(LATAM_PAGE, mimetype="text/html")

    def api_oceania():
        resp = jsonify(oceania_data())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_oceania():
        return Response(OCEANIA_PAGE, mimetype="text/html")

    def api_decisions():
        resp = jsonify(decisions_data())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_decisions():
        return Response(DECISIONS_PAGE, mimetype="text/html")

    def api_time_events():
        import time_events as te
        bp = _bosphorus()  # noqa: calibration applied
        loc = (request.args.get("loc") or "").strip()
        try:
            cl = min(0.99, max(0.01, float(request.args.get("cl", "0.3"))))
        except ValueError:
            cl = 0.3
        rule = (request.args.get("rule") or "").strip()
        eta = None
        if request.args.get("eta"):
            try:
                from datetime import datetime as _dt, timezone as _tz
                eta = _dt.fromisoformat(request.args["eta"].strip().replace("Z", "+00:00"))
                eta = eta if eta.tzinfo else eta.replace(tzinfo=_tz.utc)
            except ValueError:
                eta = None
        try:
            draft = float(request.args.get("draft", "16"))
        except ValueError:
            draft = 16.0
        route_id = (request.args.get("route") or "").strip()
        try:
            slack = min(240.0, max(0.0, float(request.args.get("slack", "24"))))
        except ValueError:
            slack = 24.0
        dd = decisions_data(with_truth=True)
        dec = dd.get("latest") or {}
        locs = sorted((dec.get("locations") or {}).keys())
        tides = oceania_data().get("tides") or {}
        rules = [r["id"] for r in tides.get("rules", [])]
        bul = bulletin(routes_meta)
        routes = {}
        for sea in bul.get("seas", []):
            for r in sea.get("routes", []):
                routes[f"{sea.get('sea')}:{r.get('key')}:{r.get('direction', 'out')}"] = (sea, r)
        body = {"schema": te.SCHEMA, "doc": "https://github.com/Batimetrix/batimetrix/blob/main/time_events.py",
                "classifiers": {"EST": "estimated by our models",
                                "REQ": "requested for your decision (cost/loss ratio, draft or slack)",
                                "ACT": "shown by the later analysis", "PLN": "your own plan (not set here)"},
                "locations": locs, "tide_rules": rules, "routes": sorted(routes), "straits": [bp.LOC_ID], "events": []}
        ice = ice_data()
        ice_ports = {p["locode"]: p for p in ice["ports"] if p.get("locode") and p["restrictions"]}
        body["ice_ports"] = sorted(f"ice:{k}" for k in ice_ports)
        cnt = ice_counts(ice["ports"], datetime.now(timezone.utc))
        body["ice_source"] = {"source": ice["source"], "fetched_utc": ice["fetched_utc"], "error": ice["error"],
                              "locations": len(ice["ports"]), "with_restrictions": len(ice_ports),
                              "in_force": cnt["in_force"], "announced": cnt["announced"],
                              "last_season": cnt["last_season"]}
        ice_q = (request.args.get("ice") or "").strip().upper().replace("ICE:", "")
        if ice_q:
            import ice_window as iw
            port = ice_ports.get(ice_q) or next((p for p in ice["ports"] if p.get("locode") == ice_q), None)
            rank = iw.norm_class((request.args.get("ice_class") or "IA").replace("_", " "))
            rank = iw.RANK["IA"] if rank is None else rank
            try:
                dwt = int(min(1e6, max(0, float(request.args.get("dwt", "3000")))))
            except ValueError:
                dwt = 3000
            if port:
                from datetime import datetime as _dt3, timezone as _tz3
                body["events"] = te.from_ice(iw, port, rank, dwt, eta or _dt3.now(_tz3.utc).replace(second=0, microsecond=0),
                                             ice["fetched_utc"])
            body["query"] = {"ice": ice_q, "ice_class": iw.LABEL.get(rank), "dwt": dwt, "eta": request.args.get("eta"),
                             "found": bool(port)}
        elif loc == bp.LOC_ID:
            ship = (request.args.get("ship") or "aframax").strip().lower()
            ship = ship if ship in ("aframax", "suezmax", "other") else "aframax"
            try:
                rate = float(request.args["rate"]) if request.args.get("rate") else None
                rate = None if rate is None else min(2e6, max(0.0, rate))
            except ValueError:
                rate = None
            if ship == "other" and rate is None:
                rate = 50000.0
            try:
                appr = min(2000.0, max(0.0, float(request.args.get("approach", bp.APPROACH_NM))))
            except ValueError:
                appr = float(bp.APPROACH_NM)
            large = (request.args.get("large", "1") or "1").strip() not in ("0", "false", "no")
            from datetime import datetime as _dt2, timezone as _tz2
            body["events"] = te.from_strait(bp, _iso_now(), eta or _dt2.now(_tz2.utc).replace(second=0, microsecond=0),
                                            ship=ship, rate_usd=rate, approach_nm=appr, large=large)
            body["query"] = {"loc": loc, "eta": request.args.get("eta"), "ship": ship, "rate": rate,
                             "approach": appr, "large": large}
        elif route_id and route_id in routes:
            sea, r = routes[route_id]
            sname = sea.get("sea")
            speed = BS_SPEED if sname == "black_sea" else _f((sea.get("ref") or {}).get("speed_kn")) or 12.0
            try:
                fuel = min(5000.0, max(0.0, float(request.args.get("fuel", FUEL_EUR_DEFAULT.get(sname, 600)))))
            except ValueError:
                fuel = float(FUEL_EUR_DEFAULT.get(sname, 600))
            body["events"] = te.from_departure(r, sname, speed, fuel, EUA_EUR, sea.get("forecast_utc"),
                                               attribution=sea.get("source"), slack_h=slack)
            body["query"] = {"route": route_id, "slack": slack, "fuel": fuel}
        elif loc and loc in locs:
            body["events"] = te.from_decisions(dec, loc, cl, dd.get("truth"), eta=eta)
            body["query"] = {"loc": loc, "cl": cl, "eta": request.args.get("eta")}
        elif rule and rule in rules:
            body["events"] = te.from_tides(tides, rule, draft)
            body["query"] = {"rule": rule, "draft": draft}
        resp = jsonify(body)
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    app.add_url_rule("/api/bulletin", "api_bulletin", limiter.limit("30 per minute")(api_bulletin))
    app.add_url_rule("/bulletin", "page_bulletin", limiter.limit("60 per minute")(page_bulletin))
    app.add_url_rule("/api/arrivals", "api_arrivals", limiter.limit("30 per minute")(api_arrivals))
    app.add_url_rule("/arrivals", "page_arrivals", limiter.limit("60 per minute")(page_arrivals))
    app.add_url_rule("/api/chile", "api_chile", limiter.limit("30 per minute")(api_chile))
    app.add_url_rule("/chile", "page_chile", limiter.limit("60 per minute")(page_chile))
    app.add_url_rule("/api/latam", "api_latam", limiter.limit("30 per minute")(api_latam))
    app.add_url_rule("/latam", "page_latam", limiter.limit("60 per minute")(page_latam))
    app.add_url_rule("/api/oceania", "api_oceania", limiter.limit("30 per minute")(api_oceania))
    app.add_url_rule("/oceania", "page_oceania", limiter.limit("60 per minute")(page_oceania))
    app.add_url_rule("/api/decisions", "api_decisions", limiter.limit("30 per minute")(api_decisions))
    app.add_url_rule("/decisions", "page_decisions", limiter.limit("60 per minute")(page_decisions))
    app.add_url_rule("/api/time-events", "api_time_events", limiter.limit("30 per minute")(api_time_events))

    def api_competency():
        resp = jsonify(ontology_data())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_ontology():
        return Response(ONTOLOGY_PAGE, mimetype="text/html")

    app.add_url_rule("/api/competency", "api_competency", limiter.limit("30 per minute")(api_competency))

    def api_bosphorus():
        resp = jsonify(bosphorus_data())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_bosphorus():
        return Response(BOSPHORUS_PAGE, mimetype="text/html")

    app.add_url_rule("/api/bosphorus", "api_bosphorus", limiter.limit("30 per minute")(api_bosphorus))

    def api_rules():
        rs = rules_in_force()
        fl = chart_floors()
        b = baltic(time.time())
        applied = [{"key": r["key"], "rule": r["ice_rule"]["rule"], "locode": r["ice_rule"]["locode"],
                    "issue": r["ice_rule"]["issue"], "ice_model": r.get("ice_max"), "ice_eff": r.get("ice_eff")}
                   for r in b.get("routes") or [] if r.get("ice_rule")]
        chi = (chile_outlook().get("outlook") or {}).get("ports") or []
        applied_chile = [{"port": p["port"], "rule": (p["x_rule"] or {}).get("id"), "issue": (p["x_rule"] or {}).get("issue"),
                          "dx_m": (p["x_rule"] or {}).get("dx_m"), "x_m": p.get("x_m"), "x_before_rule_m": p.get("x_before_rule_m")}
                         for p in chi if p.get("x_rule")]
        resp = jsonify({"rules": rs["rules"], "note": rs.get("note"), "applies_now": fl, "applied_routes": applied,
                        "applied_chile": applied_chile,
                        "chart_max_days": CHART_RULE_MAX_D, "proposals": PROPOSALS_URL})
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def api_window():
        import opwindow as ow
        a = request.args

        def num(k, lo, hi):
            try:
                v = float(a.get(k, ""))
            except ValueError:
                return None
            return v if lo <= v <= hi else None
        loc = (a.get("loc") or "bs_istanbul").strip()
        op = (a.get("op") or "pilot").strip()
        if loc not in ow.LOCATIONS or op not in ow.PRESETS:
            return jsonify({"error": "unknown loc or op", "locations": sorted(ow.LOCATIONS), "operations": sorted(ow.PRESETS)}), 400
        eta = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        if a.get("eta"):
            try:
                eta = datetime.fromisoformat(a["eta"].strip().replace("Z", "+00:00"))
                eta = eta if eta.tzinfo else eta.replace(tzinfo=timezone.utc)
            except ValueError:
                return jsonify({"error": "eta must be ISO 8601"}), 400
        day = a.get("daylight")
        lim = ow.limits_from(op, hs=num("hs", 0.1, 10), wind=num("wind", 1, 80), duration=num("dur", 0.25, 240),
                             daylight=None if day is None else day in ("1", "true", "yes"))
        try:
            with open(WAVES_FILE, encoding="utf-8") as f:
                waves = json.load(f)
        except (OSError, ValueError):
            return jsonify({"error": "no Black Sea forecast"}), 503
        body = ow.answer(waves, loc, lim, eta, rate_per_day=num("rate", 0, 1e7))
        body.update(locations=[dict(id=k, name=v["name"], name_tr=v["name_tr"]) for k, v in ow.LOCATIONS.items()],
                    presets={k: {x: v[x] for x in ("hs_m", "wind_kn", "strict", "duration_h", "daylight", "source", "source_url")}
                             for k, v in ow.PRESETS.items()})
        resp = jsonify(body)
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp

    def page_window():
        return Response(WINDOW_PAGE, mimetype="text/html")

    def api_ice():
        resp = jsonify(ice_summary())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_ice():
        return Response(ICE_PAGE, mimetype="text/html")

    def api_act():
        resp = jsonify(act_data())
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp

    def api_gates():
        resp = jsonify(gates_data())
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    def api_seals():
        resp = jsonify(seals_data())
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp

    def api_version():
        resp = jsonify(version_data())
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def api_crosswalk():
        resp = jsonify(crosswalk_data())
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    def api_sources():
        resp = jsonify(sources_data())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    app.add_url_rule("/api/ice", "api_ice", limiter.limit("30 per minute")(api_ice))

    app.add_url_rule("/api/rules", "api_rules", limiter.limit("30 per minute")(api_rules))

    app.add_url_rule("/api/window", "api_window", limiter.limit("60 per minute")(api_window))

    app.add_url_rule("/window", "page_window", limiter.limit("60 per minute")(page_window))
    app.add_url_rule("/api/sources", "api_sources", limiter.limit("30 per minute")(api_sources))
    app.add_url_rule("/api/act", "api_act", limiter.limit("30 per minute")(api_act))

    def page_act():
        return Response(ACT_PAGE, mimetype="text/html")

    def api_act_check():
        if (request.content_length or 0) > ACT_MAX_BODY:
            return jsonify({"ok": False, "error": "too_large"}), 413
        ans = act_check(request.get_json(silent=True))
        return jsonify(ans), (200 if ans["ok"] else 400)

    def api_act_report():
        if (request.content_length or 0) > ACT_MAX_BODY:
            return jsonify({"ok": False, "error": "too_large"}), 413
        st, ans = act_submit(request.get_json(silent=True))
        return jsonify(ans), st

    try:   # one budget for everyone: a burst of reports cannot flood the repository's issues
        report_limit = limiter.limit("10 per hour;30 per day", key_func=lambda: "act-report")
    except TypeError:
        report_limit = limiter.limit("10 per hour;30 per day")
    app.add_url_rule("/act", "page_act", limiter.limit("60 per minute")(page_act))
    app.add_url_rule("/api/act/check", "api_act_check", limiter.limit("30 per minute")(api_act_check),
                     methods=["POST"])
    app.add_url_rule("/api/act/report", "api_act_report", report_limit(api_act_report), methods=["POST"])
    app.add_url_rule("/api/gates", "api_gates", limiter.limit("30 per minute")(api_gates))
    app.add_url_rule("/api/crosswalk", "api_crosswalk", limiter.limit("30 per minute")(api_crosswalk))
    app.add_url_rule("/api/sat", "api_sat", limiter.limit("30 per minute")(api_sat))
    app.add_url_rule("/api/version", "api_version", limiter.limit("60 per minute")(api_version))
    app.add_url_rule("/api/seals", "api_seals", limiter.limit("30 per minute")(api_seals))
    app.add_url_rule("/ice", "page_ice", limiter.limit("60 per minute")(page_ice))
    app.add_url_rule("/bosphorus", "page_bosphorus", limiter.limit("60 per minute")(page_bosphorus))
    app.add_url_rule("/ontology", "page_ontology", limiter.limit("60 per minute")(page_ontology))
    try:   # the home page and the shell around these pages (site_home.py); the pages work without it
        import site_home
        site_home.register(app, limiter, sys.modules[__name__])
    except Exception as e:  # noqa
        print("Site shell not loaded:", e)


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Departure bulletin | BATIMETRIX</title>
<style>
:root{--bg:#FFFFFF;--panel:#F5F5F7;--line:#E5E5EA;--line2:#F2F2F7;--ink:#1D1D1F;--mute:#6E6E73;
--green:#1E7F3C;--green-bg:#E8F8EE;--amber:#9A5B00;--amber-bg:#FFF4E0;--blue:#1F5FA8;--blue-bg:#E8F1FB;--red-bg:#FDECEC}
*{margin:0;padding:0;box-sizing:border-box}
body{background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Inter","Segoe UI",Roboto,sans-serif;
font-size:14px;line-height:1.45;-webkit-font-smoothing:antialiased}
a{color:var(--blue)}
.wrap{max-width:1180px;margin:0 auto;padding:22px 18px 40px}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding-bottom:12px}
.logo{font-size:28px;font-weight:700;letter-spacing:-0.02em;color:#3A3A3C;text-decoration:none}
.hdr-r{display:flex;gap:8px;align-items:center}
.btn{background:#FFFFFF;border:1px solid #D2D2D7;color:var(--ink);padding:7px 12px;border-radius:10px;font-size:12px;cursor:pointer;text-decoration:none;font-family:inherit}
.btn.on{background:var(--ink);border-color:var(--ink);color:#FFFFFF}
h1{font-size:30px;font-weight:700;letter-spacing:-0.02em;margin:14px 0 6px}
.sub{color:var(--mute);max-width:820px}
.sea{margin-top:30px}
.sea h2{font-size:20px;font-weight:600;letter-spacing:-0.01em;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.sea h2 small{font-size:12px;color:var(--mute);font-weight:400}
.warnbar{margin:10px 0 0;padding:10px 14px;background:var(--amber-bg);color:#5C3A00;border-radius:12px;font-size:13px}
.warnbar a{color:#7A4A00}
.err{margin:10px 0 0;padding:10px 14px;background:var(--red-bg);color:#8E1B1B;border-radius:12px;font-size:13px}
.tw{overflow-x:auto;margin-top:12px;border:1px solid var(--line);border-radius:18px}
table{width:100%;border-collapse:collapse;background:#FFFFFF}
th{font-size:12px;color:var(--mute);text-align:left;padding:11px 12px;background:var(--panel);font-weight:600}
td{padding:11px 12px;border-top:1px solid var(--line2);vertical-align:middle}
tr:hover td{background:#FAFAFA}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap;font-weight:500}
.t{font-size:11.5px;color:var(--mute);white-space:nowrap;font-weight:400;font-variant-numeric:tabular-nums}
.route{font-weight:600}
.route small{display:block;font-weight:400;color:var(--mute);font-size:11.5px}
.adv{display:inline-block;padding:4px 10px;border-radius:12px;font-size:12px;font-weight:600;max-width:210px}
.adv.wait{background:var(--green-bg);color:var(--green)}
.adv.now{background:var(--panel);color:var(--mute)}
.adv.later{background:var(--amber-bg);color:var(--amber)}
.gain{font-weight:600;color:var(--green)}
.gain.small{color:var(--mute);font-weight:400}
.tag{white-space:nowrap;display:inline-block;font-size:11px;padding:2px 8px;border-radius:980px;margin:1px 3px 1px 0;background:var(--panel);color:var(--mute);text-decoration:none}
.tag.ice{background:var(--blue-bg);color:var(--blue)}
.tag.w{background:var(--amber-bg);color:var(--amber)}
svg.sp{display:block}
.econ{display:flex;flex-wrap:wrap;gap:10px 18px;margin-top:18px;padding:14px 16px;background:var(--panel);border-radius:14px;font-size:12px;color:var(--mute)}
.econ label{display:flex;align-items:center;gap:8px}
.econ select,.econ input{font:inherit;color:var(--ink);background:#FFFFFF;border:1px solid #D2D2D7;border-radius:8px;padding:5px 8px;width:96px}
.keybar{margin-top:10px;padding:12px 16px;background:var(--amber-bg);color:#5C3A00;border-radius:12px;font-size:13px;max-width:1000px}
.t.ns{white-space:normal;max-width:250px;margin-top:5px;line-height:1.35}
td.advcell{min-width:240px}
td.advcell .adv{white-space:nowrap}
.t.money{color:var(--green);font-weight:600}
.foot{margin-top:34px;color:var(--mute);font-size:12px;border-top:1px solid var(--line);padding-top:16px}
.foot p{margin-bottom:6px}
@media(max-width:820px){.hide-s{display:none}td,th{padding:9px 8px}h1{font-size:24px}}
</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_other" href="/arrivals" data-t="arr">Early arrivals</a>
    <a class="btn" id="nav_bos" href="/bosphorus" data-t="bos">Bosphorus window</a>
    <a class="btn" id="nav_ice" href="/ice" data-t="ice">Ice window</a>
    <a class="btn" id="nav_win" href="/window" data-t="win">Operation window</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1 data-t="title">Departure bulletin</h1>
<p class="sub" data-t="intro"></p>
<p class="sub t" id="gen" style="margin-top:6px"></p>
<div class="econ">
  <label><span data-t="s_slack"></span>
    <select id="slack"><option value="0">0 h</option><option value="6">6 h</option><option value="12">12 h</option><option value="24">24 h</option><option value="48">48 h</option><option value="72">72 h</option></select></label>
  <label><span data-t="s_day"></span> <input id="daycost" type="number" min="0" step="500"></label>
  <label><span data-t="s_fuel_bs"></span> <input id="fuel_black_sea" type="number" min="0" step="10"></label>
  <label><span data-t="s_fuel_bal"></span> <input id="fuel_baltic" type="number" min="0" step="10"></label>
</div>
<div class="keybar" data-t="key"></div>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot">
  <p data-t="f1"></p>
  <p data-t="f2"></p>
  <p data-t="f3"></p>
  <p id="src"></p>
</div>
</div>
<script>
const T={
 en:{title:"Departure bulletin",back:"Back to the platform",arr:"Early arrivals",bos:"Bosphorus window",ice:"Ice window",win:"Operation window",loading:"Loading…",
  intro:"For each route: what leaving now costs, the best departure inside your slack, and what that is worth. The figures are extra voyage time against calm water at a constant engine setting, which is also extra fuel; a negative figure means currents or following weather help.",
  s_slack:"Slack: hours the ship can wait at no cost",s_day:"Ship time, EUR/day",s_fuel_bs:"Fuel, Black Sea, EUR/t",s_fuel_bal:"Fuel, Baltic (0.1 % S), EUR/t",
  key:"Waiting is only free inside the ship's slack: hours it would otherwise spend waiting at the destination (berth or cargo not ready, laycan later). Outside it, ship time usually costs far more than the fuel saved, so set the slack you really have. The prices are examples; enter your own.",
  f1:"Decision support only. The master remains responsible for the voyage. Differences under 1 point are within the model's error and are shown as \"any time\".",
  f2:"Black Sea: a reference ship of 8,000 DWT at 12 kn, departures every 3 hours, with Copernicus Marine waves and currents and ECMWF wind. Baltic: a 140 m ship at 12 kn, departures every hour, on the busiest routes from Finnish port calls; sea ice is not modelled, so routes in ice are marked and not ranked.",
  f3:"Money: the reference ship burns 58 kg of fuel per mile in calm water (EU MRV 2025 median for general cargo ships, scaled to 12 kn); EU ETS at EUR 86.22/t CO2 (3.151 t CO2 per t fuel), 100 % between EEA ports and 50 % with one end outside. Break-even: the ship's day cost below which waiting pays even without slack.",
  bs:"Black Sea",bal:"Baltic Sea",route:"Route",now:"Leave now",bsl:"Best within slack",gain:"Saves",adv:"Advice",
  otd:"Best in forecast",curve:"Next days",notes:"Notes",wait:"Wait until",nowa:"Leave now / any time",
  pts:"pts",fc:"forecast",wind:"wind run",gen:"Updated",age:"h old",stale:"This Baltic forecast is older than 30 hours; the next run will replace it.",
  ice:"sea ice",ice_chart:"(ice chart)",ice_rule_t:(p,n)=>`At ${p} the observed ice chart is used as the floor for ice (rule approved on issue #${n}).`,cut:"route partly outside model",warn:"NAVAREA",none:"No routes with forecast data right now.",
  src:"Sources",hs:"max wave",slot:"slot",nofeed:"Baltic forecast not available right now.",
  mc:"Checked against real ships (AIS): in head or bow seas, whole legs slowed {o}% where this model gives {m}% (about {r}×; {n} ships, {k}). The extra times above may be too small for departures into head seas. The model is not changed before a second storm agrees.",
  mc1:"one storm so far",mcn:"{k} storms",mcok:"Checked against real ships (AIS): in head or bow seas the model's slowdown is confirmed ({n} ships, {k}).",gw:"In force in the area:",
   sch:"Checked against satellite altimeters (Copernicus Marine):",sc:"For 24-48 h ahead: {n} matchups, bias {b} m, RMSE {r} m.",
  noslack:(h,c,b)=>`Without slack: ${h} h of ship time ≈ ${c}; pays only below ${b}/day`,more:"More slack would help:"},
 tr:{title:"Kalkış bülteni",back:"Platforma dön",arr:"Erken varışlar",bos:"Boğaz penceresi",ice:"Buz penceresi",win:"Operasyon penceresi",loading:"Yükleniyor…",
  intro:"Her rota için: şimdi kalkmanın maliyeti, zaman payınız içindeki en iyi kalkış saati ve bunun parasal değeri. Rakamlar sakin denize göre ekstra sefer süresidir; sabit makine ayarında bu aynı zamanda ekstra yakıttır. Eksi değer, akıntının ya da arkadan gelen havanın yardım ettiği anlamına gelir.",
  s_slack:"Zaman payı: geminin bedelsiz bekleyebileceği saat",s_day:"Gemi zamanı, €/gün",s_fuel_bs:"Yakıt, Karadeniz, €/t",s_fuel_bal:"Yakıt, Baltık (%0,1 S), €/t",
  key:"Beklemek yalnızca geminin zaman payı içinde bedavadır: gemi varış limanında zaten bekleyecekse (rıhtım ya da yük hazır değilse, laycan daha geçse). Payın dışında gemi zamanı çoğu zaman kazanılan yakıttan çok daha pahalıdır; bu yüzden gerçek payınızı seçin. Fiyatlar örnektir; kendi rakamlarınızı girin.",
  f1:"Yalnızca karar desteğidir; seferin sorumluluğu kaptandadır. 1 puandan küçük farklar modelin hata payı içindedir ve \"her saat uygun\" diye gösterilir.",
  f2:"Karadeniz: 12 knot hızda 8.000 DWT referans gemi, 3 saatte bir kalkış; Copernicus Marine dalga ve akıntı, ECMWF rüzgâr. Baltık: 12 knot hızda 140 m gemi, saatte bir kalkış; Finlandiya liman kayıtlarındaki en yoğun rotalar. Deniz buzu modellenmiyor; buzlu rotalar işaretlenir ve sıralamaya girmez.",
  f3:"Para: referans gemi sakin denizde mil başına 58 kg yakıt yakar (AB MRV 2025 genel kargo gemisi medyanı, 12 knota ölçeklenmiş); AB ETS 86,22 €/t CO2 (t yakıt başına 3,151 t CO2), iki AEA limanı arası %100, bir ucu dışarıdaysa %50. Başa baş: geminin bunun altında bir günlük maliyeti varsa, pay olmadan beklemek de kârlıdır.",
  bs:"Karadeniz",bal:"Baltık Denizi",route:"Rota",now:"Şimdi kalkış",bsl:"Pay içinde en iyi",gain:"Kazanç",adv:"Öneri",
  otd:"Tahmindeki en iyi",curve:"Önümüzdeki günler",notes:"Notlar",wait:"Bekle:",nowa:"Şimdi / her saat uygun",
  pts:"puan",fc:"tahmin",wind:"rüzgâr",gen:"Güncellendi",age:"saat önce",stale:"Bu Baltık tahmini 30 saatten eski; bir sonraki çalışma yenileyecek.",
  ice:"deniz buzu",ice_chart:"(buz haritası)",ice_rule_t:(p,n)=>`${p} limanında gözlenen buz haritası, buz için alt sınır olarak kullanılıyor (kural #${n} numaralı issue'da onaylandı).`,cut:"rota kısmen model dışında",warn:"NAVAREA",none:"Şu an tahmin verisi olan rota yok.",
  src:"Kaynaklar",hs:"maks. dalga",slot:"saat",nofeed:"Baltık tahmini şu an alınamıyor.",
  mc:"Gerçek gemilerle sınandı (AIS): pruvadan ve pruva omzundan dalgada seferler bütünüyle %{o} yavaşladı; bu model %{m} veriyor (yaklaşık {r}×; {n} gemi, {k}). Yukarıdaki ek süreler pruvadan dalgaya çıkışlarda küçük kalabilir. İkinci bir fırtına aynı sonucu vermeden model değiştirilmiyor.",
  mc1:"şimdilik tek fırtına",mcn:"{k} fırtına",mcok:"Gerçek gemilerle sınandı (AIS): pruvadan dalgada modelin yavaşlaması doğrulandı ({n} gemi, {k}).",gw:"Bölgede yürürlükte:",
   sch:"Uydu altimetreleriyle sınandı (Copernicus Marine):",sc:"24-48 saat öncesi için: {n} eşleşme, sapma {b} m, RMSE {r} m.",
  noslack:(h,c,b)=>`Pay yoksa: ${h} saatlik gemi zamanı ≈ ${c}; ancak günlük ${b} altındaysa kârlı`,more:"Daha fazla pay olsa:"}};
let L=(new URLSearchParams(location.search).get("lang"))||((navigator.language||"").toLowerCase().startsWith("tr")?"tr":"en");
if(!T[L])L="en";
let DATA=null;
const SET={slack:24,day:null,fuel:{}};
try{const s=JSON.parse(localStorage.getItem("bulletin_settings")||"{}");Object.assign(SET,s);SET.fuel=Object.assign({},s.fuel||{});}catch(e){}
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const pct=x=>x==null?"–":(x>0?"+":"")+x.toFixed(1)+"%";
const eur=x=>x==null?"–":"€"+Math.round(x).toLocaleString(L==="tr"?"tr-TR":"en-GB");
function when(iso){const d=new Date(iso);const dd=String(d.getUTCDate()).padStart(2,"0"),mm=String(d.getUTCMonth()+1).padStart(2,"0"),hh=String(d.getUTCHours()).padStart(2,"0");return dd+"."+mm+" "+hh+":00";}
function econ(r,sea){
  const t0=Date.parse(r.now.t),lim=t0+SET.slack*3600e3;
  let best={t:r.now.t,extra:r.now.extra};
  (r.curve||[]).forEach(p=>{const tp=Date.parse(p[0]);if(!p[2]&&tp>=t0&&tp<=lim&&p[1]<best.extra-1e-9)best={t:p[0],extra:p[1]};});
  const gain=Math.max(0,r.now.extra-best.extra),delay=(Date.parse(best.t)-t0)/3600e3;
  const ec=DATA.economics||{},perT=(SET.fuel[sea.sea]||0)+(r.co2_per_fuel||3.151)*(r.ets_share||0)*(ec.eua_eur||0);
  const fuel=r.fuel_calm_t!=null?gain/100*r.fuel_calm_t:null,money=fuel!=null?fuel*perT:null;
  return {best,gain,delay,fuel,money,timeCost:delay*(SET.day||0)/24,breakeven:delay>0&&money!=null?money/delay*24:null};
}
function spark(r,e){
  const c=r.curve;if(!c||c.length<2)return"";
  const W=150,H=40,P=3,t0=Date.parse(c[0][0]),t1=Date.parse(c[c.length-1][0]);
  const xs=c.map(p=>p[1]);let lo=Math.min(...xs,0),hi=Math.max(...xs,0);if(hi-lo<2){hi+=1;lo-=1;}
  const X=t=>P+(W-2*P)*(t-t0)/Math.max(1,t1-t0),Y=v=>P+(H-2*P)*(hi-v)/(hi-lo);
  const d=c.map((p,i)=>(i?"L":"M")+X(Date.parse(p[0])).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(" ");
  const xs2=X(Date.parse(r.now.t)+SET.slack*3600e3),o=r.otd,b=e.best;
  return `<svg class="sp" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-hidden="true">
   <rect x="${P}" y="0" width="${Math.max(0,Math.min(W-P,xs2)-P)}" height="${H}" rx="4" fill="#E8F8EE"/>
   <line x1="${P}" x2="${W-P}" y1="${Y(0)}" y2="${Y(0)}" stroke="#E5E5EA"/>
   <path d="${d}" fill="none" stroke="#8E8E93" stroke-width="1.4"/>
   <circle cx="${X(Date.parse(o.t))}" cy="${Y(o.extra)}" r="3" fill="#C77700"/>
   <circle cx="${X(Date.parse(b.t))}" cy="${Y(b.extra)}" r="3.4" fill="#1E7F3C"/></svg>`;
}
function advice(r,e){
  if(e.gain<DATA.meaningful_pts)return `<span class="adv now">${t("nowa")}</span>`;
  return `<span class="adv wait">${t("wait")} ${when(e.best.t)}</span>`+
    (e.delay>0&&SET.day?`<div class="t ns">${esc(t("noslack")(Math.round(e.delay),eur(e.timeCost),eur(e.breakeven)))}</div>`:"");
}
function notes(r,sea){
  let h="";
  (r.notes||[]).forEach(n=>{const iv=r.ice_eff!=null?r.ice_eff:r.ice_max;h+=`<span class="tag ${n==="ice"?"ice":""}"${n==="ice"&&r.ice_rule?` title="${esc(t("ice_rule_t")(r.ice_rule.locode,r.ice_rule.issue))}"`:""}>${t(n)}${n==="ice"&&iv!=null?" "+Math.round(iv*100)+"%":""}${n==="ice"&&r.ice_rule?" "+esc(t("ice_chart")):""}</span>`;});
  (r.warnings||[]).forEach(w=>h+=`<a class="tag w" href="${esc(sea.warnings_url||"#")}" target="_blank" rel="noopener" title="${esc(w.subject)}">${t("warn")} ${esc(w.id)}</a>`);
  if(r.best24&&r.best24.max_hs!=null)h+=`<span class="tag">${t("hs")} ${r.best24.max_hs} m</span>`;
  return h;
}
function seaBlock(sea){
  const title=sea.sea==="baltic"?t("bal"):t("bs");
  let meta=[];
  if(sea.forecast_utc)meta.push(t("fc")+" "+esc(sea.forecast_utc.slice(0,16).replace("T"," "))+" UTC"+(sea.age_h!=null?" ("+sea.age_h+" "+t("age")+")":""));
  if(sea.wind_run)meta.push(t("wind")+" "+esc(String(sea.wind_run).slice(0,13).replace("T"," ")));
  let h=`<section class="sea"><h2>${title}<small>${meta.join(" · ")}</small></h2>`;
  if(sea.error&&!sea.routes.length)h+=`<div class="err">${sea.sea==="baltic"?t("nofeed"):esc(sea.error)}</div>`;
  if(sea.stale)h+=`<div class="warnbar">${t("stale")}</div>`;
  if(sea.warnings_general&&sea.warnings_general.length)h+=`<div class="warnbar">${t("gw")} `+sea.warnings_general.map(w=>`<a href="${esc(sea.warnings_url||"#")}" target="_blank" rel="noopener">${esc(w.id)}</a> ${esc(w.subject||"")}`).join("; ")+`</div>`;
  if(!sea.routes.length){if(!sea.error)h+=`<p class="sub" style="margin-top:8px">${t("none")}</p>`;return h+"</section>";}
  const rows=sea.routes.map(r=>({r,e:econ(r,sea),ice:(r.notes||[]).includes("ice")}));
  rows.sort((a,b)=>(a.ice-b.ice)||((b.e.money||0)-(a.e.money||0))||(b.e.gain-a.e.gain));
  h+=`<div class="tw"><table><thead><tr><th>${t("route")}</th><th>${t("now")}</th><th>${t("bsl")}</th><th>${t("gain")}</th><th>${t("adv")}</th><th class="hide-s">${t("otd")}</th><th class="hide-s">${t("curve")}</th><th>${t("notes")}</th></tr></thead><tbody>`;
  rows.forEach(({r,e,ice})=>{
    const sub=(r.from_code?esc(r.from_code+" → "+r.to_code)+" · ":"")+(r.route_nm?Math.round(r.route_nm)+" nm":"");
    const small=e.gain<DATA.meaningful_pts;
    const more=!ice&&r.otd&&Date.parse(r.otd.t)>Date.parse(r.now.t)+SET.slack*3600e3&&(r.now.extra-r.otd.extra)>=3?`<div class="t">${t("more")} ${when(r.otd.t)}</div>`:"";
    h+=`<tr><td class="route">${esc(r.from_name)} → ${esc(r.to_name)}${sub?`<small>${sub}</small>`:""}</td>
     <td class="num">${pct(r.now.extra)}<div class="t">${t("slot")} ${when(r.now.t)}</div></td>
     <td class="num">${pct(e.best.extra)}<div class="t">${when(e.best.t)}</div></td>
     <td class="num gain${small?" small":""}">${!ice&&e.gain>0?e.gain.toFixed(1)+" "+t("pts")+(e.money!=null?`<div class="t money">${eur(e.money)} · ${e.fuel.toFixed(2)} t</div>`:""):"–"}</td>
     <td class="advcell">${ice?"–":advice(r,e)}</td>
     <td class="num hide-s">${pct(r.otd.extra)}<div class="t">${when(r.otd.t)}</div>${more}</td>
     <td class="hide-s">${spark(r,e)}</td><td>${notes(r,sea)}</td></tr>`;
  });
  return h+"</tbody></table></div>"+modelCheck(sea)+satCheck(sea)+"</section>";
}
function satCheck(sea){
  const c=sea.sat_check, r=c&&c.report, v=r&&r.verdict;
  if(!r||!v||c.stale)return "";
  const s=(r.scores_30d||{})["24-48"]||{};
  const extra=v.status==="measured"&&s.n?" "+t("sc").replace("{n}",s.n).replace("{b}",s.bias_m.toFixed(2).replace(".",L==="tr"?",":".")).replace("{r}",s.rmse_m.toFixed(2).replace(".",L==="tr"?",":".")):"";
  return `<p class="sub" style="margin-top:6px;white-space:normal;max-width:980px">${t("sch")} ${esc(v[L]||v.en)}${esc(extra)} <a href="/api/sat">/api/sat</a></p>`;
}
function modelCheck(sea){
  const c=sea.model_check, hh=c&&c.head_or_bow_seas;
  if(!c||!hh||hh.ratio==null||(hh.ships||0)<10||c.stale||c.status==="no_clear_effect"||c.status==="too_few")return "";
  const k=(c.storms_with_enough_ships||0)<=1?t("mc1"):t("mcn").replace("{k}",c.storms_with_enough_ships);
  const n=(s)=>String(Math.abs(s)).replace(".",L==="tr"?",":".");
  const msg=c.status==="confirmed"?t("mcok").replace("{n}",hh.ships).replace("{k}",k)
    :t("mc").replace("{o}",n(hh.observed_pct)).replace("{m}",n(hh.model_pct)).replace("{r}",n(hh.ratio)).replace("{n}",hh.ships).replace("{k}",k);
  return `<p class="sub" style="margin-top:8px;white-space:normal;max-width:980px">${esc(msg)}</p>`;
}
function readSettings(){
  SET.slack=+document.getElementById("slack").value;
  SET.day=+document.getElementById("daycost").value||0;
  SET.fuel.black_sea=+document.getElementById("fuel_black_sea").value||0;
  SET.fuel.baltic=+document.getElementById("fuel_baltic").value||0;
  try{localStorage.setItem("bulletin_settings",JSON.stringify(SET));}catch(e){}
  render();
}
function fillSettings(){
  const ec=(DATA&&DATA.economics)||{};
  if(SET.day==null)SET.day=ec.day_cost_eur_default||15000;
  ["black_sea","baltic"].forEach(k=>{if(SET.fuel[k]==null)SET.fuel[k]=(ec.fuel_eur_default||{})[k]||600;});
  document.getElementById("slack").value=String(SET.slack);
  document.getElementById("daycost").value=SET.day;
  document.getElementById("fuel_black_sea").value=SET.fuel.black_sea;
  document.getElementById("fuel_baltic").value=SET.fuel.baltic;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  document.getElementById("l_en").classList.toggle("on",L==="en");
  document.getElementById("l_tr").classList.toggle("on",L==="tr");
  document.getElementById("nav_other").href="/arrivals?lang="+L;
  if(!DATA)return;
  document.getElementById("gen").textContent=t("gen")+" "+DATA.generated_utc.slice(0,16).replace("T"," ")+" UTC";
  document.getElementById("out").innerHTML=DATA.seas.map(seaBlock).join("");
  const s=DATA.seas.map(x=>x.source).filter(Boolean);
  document.getElementById("src").textContent=s.length?t("src")+": "+s.join(" | "):"";
}
function setLang(l){L=l;render();}
["slack","daycost","fuel_black_sea","fuel_baltic"].forEach(id=>document.getElementById(id).addEventListener("change",readSettings));
async function load(){
  try{const r=await fetch("/api/bulletin");DATA=await r.json();}
  catch(e){document.getElementById("out").innerHTML='<div class="err">'+esc(e)+'</div>';return;}
  fillSettings();render();
}
render();load();setInterval(load,15*60*1000);
</script>
</body>
</html>
"""


_STYLE = PAGE[PAGE.index("<style>"):PAGE.index("</style>") + len("</style>")]

ARRIVALS_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Early arrivals | BATIMETRIX</title>
<!--STYLE-->
<style>
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-top:22px}
.kpi{background:var(--panel);border-radius:18px;padding:16px 18px}
.kpi .v{font-size:26px;font-weight:700;letter-spacing:-0.02em;font-variant-numeric:tabular-nums}
.kpi .l{font-size:12px;color:var(--mute);margin-top:2px}
.kpi.good .v{color:var(--green)}
.kpi.warn .v{color:var(--amber)}
.bench{margin-top:14px;padding:12px 16px;background:var(--blue-bg);color:#16447A;border-radius:12px;font-size:13px;max-width:900px}
.bench a{color:#16447A}
ul.big{margin:10px 0 0 18px}
ul.big li{margin-bottom:6px}
</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_other" href="/bulletin" data-t="bul">Departure bulletin</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1 data-t="title">Early arrivals</h1>
<p class="sub" data-t="intro"></p>
<p class="sub t" id="gen" style="margin-top:6px;white-space:normal"></p>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot">
  <p data-t="m1"></p>
  <p data-t="m2"></p>
  <p id="dkcheck"></p>
  <p>Sources: Fintraffic / digitraffic.fi, license CC 4.0 BY (AIS, port calls); EMSA THETIS-MRV (fuel per ship).</p>
  <p>Danish waters: Contains data from the Danish Maritime Authority that is used in accordance with the <a href="https://dma.dk/safety-at-sea/navigational-information/download-data/conditions-for-the-use-of-data" target="_blank" rel="noopener">conditions for the use of Danish public data</a>. The Authority does not approve or recommend this site.</p>
</div>
</div>
<script>
const T={
 en:{title:"Early arrivals",back:"Back to the platform",bul:"Departure bulletin",loading:"Loading…",
  intro:"A ship that arrives early and waits at anchor has burned fuel for nothing: had it known when it could go in, it could have sailed slower and arrived just in time. This page measures it at Finnish ports every week, from open AIS and port-call data, with each ship's fuel from the EU MRV records. Ships are not named.",
  gen:"Report of",period:"AIS period",snaps:"snapshots",
  k1:"arrivals tracked",k2:"waited 1 h or more",k3:"hours waited per arrival",k4:"t fuel a just-in-time arrival would have saved",k5:"t CO2",k6:"EUR of EU ETS",
  bench:"For comparison, a UCL/UMAS study of 2018-2022 found ships spend 4-6 % of their operating time, about 15-22 days a year, waiting at anchor before a berth.",
  ports:"By port",port:"Port",waits:"Waits",mw:"Median wait (h)",sh:"Ship-hours",fs:"Fuel saved (t)",eur:"ETS EUR",
  largest:"Largest cases",line:(x,f)=>`waited ${f(x.wait_h)} h after sailing at ${f(x.speed_kn)} kn; just in time: ${f(x.jit_speed_kn)} kn`,fuel:"t fuel",
  ice:"Bothnian Bay in the ice season (often waiting for icebreaker assistance, listed apart)",
  none:"No ship waited 1 hour or more before a Finnish port in this period.",
  nyet:"The first report is made by the weekly run (Mondays 06:17 UTC). Come back after it.",
  nreach:"The report could not be read right now.",
  m1:"Method: the ship's own AIS track is read back from each arrival (ATA). Waiting = at anchor or slower than 2 kn within 25 nm of the port. The last up to 24 h of sailing are slowed to arrive just in time, never below 70 % of the speed sailed; propulsion fuel per mile grows with the square of speed, and 80 % of the ship's MRV fuel is taken as propulsion. ETS: 100 % between EEA ports, 50 % with one port outside.",
  m2:"Limits: AIS snapshots are minutes to hours apart, so waits are estimates; passenger ships and ro-pax are not in the sample. A wait can have causes speed cannot change (ice, weather, orders, inspection), and charter terms often reward arriving first.",
  dk_h:"Check in Danish waters: full AIS tracks of three days",
  dk_i:"The Danish Maritime Authority publishes every AIS position, one file a day. Once a week Tirion reads three consecutive days for tankers and cargo ships of 100 m and more, to test how a wait is found: by the ship's own status \"At anchor\", or by speed alone. The rule is fitted on half of the ships and scored on the other half.",
  dk_day:"Day",dk_days:"Days",dk_ships:"ships",
  dk_rule:(c,f)=>`Speed rule: below ${f(c.sog_max_kn)} kn for ${f(c.min_hours)} h or more, within ${f(c.radius_nm)} nm`+(c.outside_berths?", away from quays":""),
  dk_k1:"of the ship-hours it calls waiting were waits (precision)",dk_k2:"of the real waits it found (recall)",
  dk_k3:"of the waits away from known quays had no \"At anchor\" status",
  dk_page:(r,f)=>`The rule on this page (slower than 2 kn, before the quay) scores ${f(r.precision*100,0)} % precision and ${f(r.recall*100,0)} % recall on the same ships.`,
  dk_stat:"A count that trusts the status alone would miss those; the rule on this page also uses speed, so it does not depend on the status.",
  dk_stat_ok:x=>`Ships set the status well: a count that trusts it alone would miss only ${x} of the waits.`,
  dk_quay:(x,c,dd)=>`Ships said \"Moored\" for ${x} of the stopped hours away from known quays: quays not yet on Tirion's map (${c} cells, learned over ${dd} days from the ships that said \"Moored\"; the map grows every week). They are most of the speed rule's false waits.`,
  dk_check:(r,wo,ds)=>`Checked on full AIS tracks in Danish waters (${ds}, below): the 2 kn rule found ${r} of the waits ships reported as \"At anchor\"`+(wo!=null?`, and ${wo} of the waits away from quays had no such status.`:"."),
  dk_len:"By length, waits without the status:",
  dk_tab:"Waits by type and length",typ:"Type",len:"Length",shp:"Ships",wts:"Waits",med:"Median (h)",p90:"90 % (h)",
  dk_where:"Where they waited",near:(x,f)=>`near ${x.near} (${f(x.near_nm,0)} nm)`,shh:"ship-hours",
  dk_note:"Ships are not named; a group or place is shown only with at least 3 ships. Waits are cut at the edges of the days read, so the longest are counted short.",
  dk_none:"The first Danish days are read by the weekly run. Come back after it.",
  Tanker:"Tanker",Cargo:"Cargo"},
 tr:{title:"Erken varışlar",back:"Platforma dön",bul:"Kalkış bülteni",loading:"Yükleniyor…",
  intro:"Erken gelip demirde bekleyen bir gemi boşuna yakıt yakmıştır: limana ne zaman girebileceğini bilseydi daha yavaş gidip tam zamanında varabilirdi. Bu sayfa bunu Finlandiya limanlarında her hafta, açık AIS ve liman verisiyle ölçüyor; her geminin yakıtı AB MRV kayıtlarından. Gemi adı verilmez.",
  gen:"Rapor tarihi",period:"AIS dönemi",snaps:"anlık görüntü",
  k1:"izlenen varış",k2:"1 saat ya da daha uzun bekleyen",k3:"varış başına beklenen saat",k4:"t yakıt (tam zamanında varışla tasarruf)",k5:"t CO2",k6:"€ AB ETS",
  bench:"Karşılaştırma için: UCL/UMAS'ın 2018-2022 çalışmasına göre gemiler çalışma sürelerinin %4-6'sını, yılda yaklaşık 15-22 günü, rıhtım beklerken demirde geçiriyor.",
  ports:"Limanlara göre",port:"Liman",waits:"Bekleme",mw:"Medyan bekleme (sa)",sh:"Gemi-saat",fs:"Tasarruf (t yakıt)",eur:"ETS €",
  largest:"En büyük örnekler",line:(x,f)=>`${f(x.speed_kn)} kn ile gelip ${f(x.wait_h)} saat bekledi; tam zamanında hız: ${f(x.jit_speed_kn)} kn`,fuel:"t yakıt",
  ice:"Bothnia Körfezi, buz mevsimi (çoğu zaman buzkıran beklemesi; ayrı listelenir)",
  none:"Bu dönemde hiçbir gemi bir Finlandiya limanı önünde 1 saat ya da daha uzun beklemedi.",
  nyet:"İlk rapor haftalık çalışmada üretilecek (pazartesi 06:17 UTC). Ondan sonra tekrar bakın.",
  nreach:"Rapor şu an okunamadı.",
  m1:"Yöntem: her varıştan (ATA) geriye geminin kendi AIS izi okunur. Bekleme = limana 25 mil içinde demirde ya da 2 knottan yavaş. Seferin son en fazla 24 saati tam zamanında varacak şekilde yavaşlatılır, gidilen hızın %70'inin altına inilmez; mil başına sevk yakıtı hızın karesiyle artar ve geminin MRV yakıtının %80'i sevk kabul edilir. ETS: iki AEA limanı arası %100, bir ucu dışarıdaysa %50.",
  m2:"Sınırlar: AIS anlık görüntüleri dakikalar ile saatler arası aralıklı, bu yüzden beklemeler tahmindir; yolcu ve ro-pax gemileri örnekte yok. Beklemenin hızla değişmeyen nedenleri olabilir (buz, hava, talimat, denetim) ve sözleşmeler çoğu zaman önce varmayı ödüllendirir.",
  dk_h:"Danimarka sularında sınama: üç günün tam AIS izleri",
  dk_i:"Danimarka Denizcilik İdaresi bütün AIS konumlarını, günde bir dosya olarak yayımlıyor. Tirion haftada bir art arda üç günü, 100 m ve üzeri tanker ve kuru yük gemileri için okuyup beklemenin nasıl bulunacağını sınıyor: geminin kendi \"Demirde\" durumuyla mı, yalnızca hızla mı. Kural gemilerin yarısında öğrenilip öbür yarısında puanlanıyor.",
  dk_day:"Gün",dk_days:"Günler",dk_ships:"gemi",
  dk_rule:(c,f)=>`Hız kuralı: ${f(c.min_hours)} saat ya da daha uzun, ${f(c.sog_max_kn)} knotun altında, ${f(c.radius_nm)} mil içinde`+(c.outside_berths?", rıhtımlardan uzakta":""),
  dk_k1:"beklemede dediği gemi-saatlerin gerçekten bekleme olan payı (kesinlik)",dk_k2:"gerçek beklemelerin bulduğu payı (duyarlılık)",
  dk_k3:"bilinen rıhtımlardan uzaktaki beklemelerin \"Demirde\" durumu olmayan payı",
  dk_page:(r,f)=>`Bu sayfadaki kural (rıhtımdan önce 2 knottan yavaş) aynı gemilerde %${f(r.precision*100,0)} kesinlik ve %${f(r.recall*100,0)} duyarlılık alıyor.`,
  dk_stat:"Yalnızca duruma güvenen bir sayım bunları kaçırırdı; bu sayfadaki kural hızı da kullandığı için duruma bağlı değil.",
  dk_stat_ok:x=>`Gemiler durumu iyi giriyor: yalnızca duruma güvenen bir sayım beklemelerin sadece ${x} kadarını kaçırır.`,
  dk_quay:(x,c,dd)=>`Gemiler bilinen rıhtımlardan uzakta durdukları saatlerin ${x} kadarında \"Bağlı\" (Moored) dedi: bunlar Tirion'un haritasında henüz olmayan rıhtımlar (\"Bağlı\" diyen gemilerden ${dd} günde öğrenilen ${c} hücre; harita her hafta büyüyor). Hız kuralının yanlış beklemelerinin çoğu bunlar.`,
  dk_check:(r,wo,ds)=>`Danimarka sularındaki tam AIS izleriyle sınandı (${ds}, aşağıda): 2 knot kuralı gemilerin \"Demirde\" bildirdiği beklemelerin ${r} kadarını buldu`+(wo!=null?`; rıhtımlardan uzaktaki beklemelerin ${wo} kadarında bu durum yoktu.`:"."),
  dk_len:"Boya göre, durumu olmayan beklemeler:",
  dk_tab:"Gemi tipine ve boyuna göre beklemeler",typ:"Tip",len:"Boy",shp:"Gemi",wts:"Bekleme",med:"Medyan (sa)",p90:"%90 (sa)",
  dk_where:"Nerede beklediler",near:(x,f)=>`${x.near} yakını (${f(x.near_nm,0)} mil)`,shh:"gemi-saat",
  dk_note:"Gemi adı verilmez; bir grup ya da yer en az 3 gemi varsa gösterilir. Beklemeler okunan günlerin başında ve sonunda kesilir, bu yüzden en uzunları kısa sayılır.",
  dk_none:"İlk Danimarka günleri haftalık çalışmada okunacak. Ondan sonra tekrar bakın.",
  Tanker:"Tanker",Cargo:"Kuru yük"}};
let L=(new URLSearchParams(location.search).get("lang"))||((navigator.language||"").toLowerCase().startsWith("tr")?"tr":"en");
if(!T[L])L="en";
let DATA=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const n=(x,d)=>x==null||x===""?"–":Number(x).toLocaleString(L==="tr"?"tr-TR":"en-GB",{maximumFractionDigits:d==null?1:d,minimumFractionDigits:0});
function when(iso){if(!iso)return"";const d=new Date(iso);return String(d.getUTCDate()).padStart(2,"0")+"."+String(d.getUTCMonth()+1).padStart(2,"0")+" "+String(d.getUTCHours()).padStart(2,"0")+":"+String(d.getUTCMinutes()).padStart(2,"0");}
function kpi(v,l,cls){return `<div class="kpi ${cls||""}"><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`;}
function body(){
  if(!DATA||!DATA.report){
    const msg=DATA&&DATA.error&&DATA.error!=="not_published_yet"?t("nreach"):t("nyet");
    return `<div class="warnbar" style="margin-top:20px">${msg}</div>`;
  }
  const r=DATA.report,o=r.outside_ice_area||{},ice=r.ice_area||{},c=r.coverage||{},w=r.wait_h||{};
  document.getElementById("gen").textContent=t("gen")+" "+(r.generated_utc||"").slice(0,16).replace("T"," ")+" UTC · "+t("period")+" "+(c.from||"").slice(0,16).replace("T"," ")+" – "+(c.to||"").slice(0,16).replace("T"," ")+" · "+(c.snapshots||0)+" "+t("snaps");
  let h=`<div class="kpis">`+kpi(n(r.tracked,0),t("k1"))+kpi(n(r.waits,0),t("k2"))+kpi(n(w.per_tracked_arrival,2),t("k3"))
    +kpi(n(o.fuel_saved_t),t("k4"),"good")+kpi(n(o.co2_saved_t),t("k5"),"good")+kpi(n(o.ets_eur,0),t("k6"),"good")+`</div>`;
  h+=`<div class="bench">${t("bench")} <a href="https://www.shippingandoceans.com/post/waiting-time-in-port-represents-major-inefficiency-and-ghg-savings-opportunity-for-international-shi" target="_blank" rel="noopener">UCL/UMAS</a></div>`;
  if(!r.waits){return h+`<p class="sub" style="margin-top:18px">${t("none")}</p>`;}
  if(r.ports&&r.ports.length){
    h+=`<section class="sea"><h2>${t("ports")}</h2><div class="tw"><table><thead><tr><th>${t("port")}</th><th>${t("waits")}</th><th>${t("mw")}</th><th>${t("sh")}</th><th>${t("fs")}</th><th>${t("eur")}</th></tr></thead><tbody>`;
    r.ports.forEach(p=>{h+=`<tr><td class="route">${esc(p.port)}</td><td class="num">${n(p.waits,0)}</td><td class="num">${n(p.median_wait_h)}</td><td class="num">${n(p.wait_h_total,0)}</td><td class="num">${n(p.fuel_saved_t)}</td><td class="num">${n(p.ets_eur,0)}</td></tr>`;});
    h+=`</tbody></table></div></section>`;
  }
  if(r.largest&&r.largest.length){
    h+=`<section class="sea"><h2>${t("largest")}</h2><ul class="big">`;
    r.largest.forEach(x=>{h+=`<li><b>${esc(x.prev_port||"?")} → ${esc(x.port)}</b> <span class="t">${when(x.ata)} UTC</span> · ${esc(x.mrv_type||"")} · ${esc(t("line")(x,n))} → <b>${n(x.fuel_saved_t,2)} ${t("fuel")}</b>, ${n(x.ets_eur,0)} €</li>`;});
    h+=`</ul></section>`;
  }
  if(ice.waits)h+=`<p class="sub" style="margin-top:14px">${t("ice")}: ${n(ice.waits,0)} · ${n(ice.wait_h_total,0)} h · ${n(ice.fuel_saved_t)} t</p>`;
  return h;
}
function dkBody(){
  const d=DATA&&DATA.dk&&DATA.dk.report;
  let h=`<section class="sea"><h2>${t("dk_h")}</h2><p class="sub" style="max-width:900px">${t("dk_i")}</p>`;
  if(!d||!d.detector||!d.detector.held_out){return h+`<p class="sub" style="margin-top:10px">${t("dk_none")}</p></section>`;}
  const s=d.sample||{},det=d.detector,ho=det.held_out,st=d.status||{},w=d.waits||{};
  const ds=d.days&&d.days.length>1?`${esc(d.days[0])} – ${esc(d.days[d.days.length-1])}`:esc(d.day);
  h+=`<p class="sub t" style="margin-top:6px;white-space:normal">${t(d.days&&d.days.length>1?"dk_days":"dk_day")} ${ds} · ${n(s.ships,0)} ${t("dk_ships")} · ${esc(t("dk_rule")(det.chosen||{},n))}</p>`;
  const pc=x=>L==="tr"?"%"+n(x*100,0):n(x*100,0)+" %";
  const wo=st.waits_without_anchor_status_share;
  h+=`<div class="kpis">`+kpi(pc(ho.precision),t("dk_k1"))+kpi(pc(ho.recall),t("dk_k2"))
    +(wo!=null?kpi(pc(wo),t("dk_k3"),wo<0.1?"good":wo>=0.25?"warn":""):"")+`</div>`;
  let ex=det.page_rule?t("dk_page")(det.page_rule,n):"";
  if(wo!=null)ex+=" "+(wo>0.05?t("dk_stat"):t("dk_stat_ok")(pc(wo)));
  if(st.said_moored_share!=null&&ho.false_waits_at_quays_share!=null&&ho.false_waits_at_quays_share>=0.5)ex+=" "+t("dk_quay")(pc(st.said_moored_share),n(s.berth_cells,0),n(s.quay_map_days||(d.days||[]).length||1,0));
  if(ex)h+=`<p class="sub" style="margin-top:12px;max-width:900px">${esc(ex)}</p>`;
  const bl=(st.by_length||[]).filter(x=>x.waits_without_anchor_status_share!=null);
  if(bl.length)h+=`<p class="sub" style="margin-top:6px;max-width:900px">${t("dk_len")} ${bl.map(x=>esc(x.length)+" "+pc(x.waits_without_anchor_status_share)).join(" · ")}</p>`;
  const rows=w.by_type_length||[];
  if(rows.length){
    h+=`<h3 style="margin-top:16px;font-size:15px">${t("dk_tab")}</h3><div class="tw"><table><thead><tr><th>${t("typ")}</th><th>${t("len")}</th><th>${t("shp")}</th><th>${t("wts")}</th><th>${t("med")}</th><th>${t("p90")}</th></tr></thead><tbody>`;
    rows.forEach(x=>{h+=`<tr><td>${esc(t(x.type))}</td><td>${esc(x.length)}</td><td class="num">${n(x.ships,0)}</td><td class="num">${n(x.waits,0)}</td><td class="num">${n(x.median_h)}</td><td class="num">${n(x.p90_h)}</td></tr>`;});
    h+=`</tbody></table></div>`;
  }
  const cells=(w.cells||[]).slice(0,8);
  if(cells.length){
    h+=`<h3 style="margin-top:16px;font-size:15px">${t("dk_where")}</h3><ul class="big">`;
    cells.forEach(x=>{h+=`<li>${esc(t("near")(x,n))}: ${n(x.ships,0)} ${t("dk_ships")}, ${n(x.ship_hours,0)} ${t("shh")}</li>`;});
    h+=`</ul>`;
  }
  return h+`<p class="sub" style="margin-top:12px;font-size:12px">${t("dk_note")}</p></section>`;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  document.getElementById("l_en").classList.toggle("on",L==="en");
  document.getElementById("l_tr").classList.toggle("on",L==="tr");
  document.getElementById("nav_other").href="/bulletin?lang="+L;
  if(DATA)document.getElementById("out").innerHTML=body()+dkBody();
  const dr=DATA&&DATA.dk&&DATA.dk.report,pr=dr&&dr.detector&&dr.detector.page_rule;
  const pcx=x=>L==="tr"?"%"+n(x*100,0):n(x*100,0)+" %";
  document.getElementById("dkcheck").textContent=pr&&pr.recall!=null?t("dk_check")(pcx(pr.recall),
    dr.status&&dr.status.waits_without_anchor_status_share!=null?pcx(dr.status.waits_without_anchor_status_share):null,
    dr.days&&dr.days.length>1?dr.days[0]+" – "+dr.days[dr.days.length-1]:dr.day):"";
}
function setLang(l){L=l;render();}
async function load(){
  try{const r=await fetch("/api/arrivals");DATA=await r.json();}catch(e){DATA={report:null,error:"x"};}
  render();
}
render();load();
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE)


CHILE_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Chile port-closure risk | BATIMETRIX</title>
<!--STYLE-->
<style>
.strip{display:flex;gap:2px}
.strip span{width:22px;height:22px;border-radius:5px;display:inline-flex;align-items:center;justify-content:center;font-size:10px;color:#1D1D1F;font-variant-numeric:tabular-nums}
.st-open{background:#E8F8EE}.st-watch{background:#FFF4E0}.st-closed{background:#FDE2E1;color:#8E1B1B!important;font-weight:600}
.badge{display:inline-block;padding:4px 10px;border-radius:980px;font-size:12px;font-weight:600;white-space:nowrap}
.b-open{background:#E8F8EE;color:#1E7F3C}.b-watch{background:#FFF4E0;color:#9A5B00}.b-closed{background:#FDE2E1;color:#8E1B1B}
.exp{display:inline-block;margin-left:8px;padding:2px 8px;border-radius:980px;background:#FFF4E0;color:#9A5B00;font-size:12px;font-weight:600;vertical-align:middle}
.legend{display:flex;gap:14px;flex-wrap:wrap;margin-top:10px;font-size:12px;color:var(--mute)}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-1px}
h2{font-size:18px;margin-top:28px;letter-spacing:-0.01em}
.ysum{margin-top:12px;padding:14px 16px;border-radius:14px;background:var(--panel);font-size:14px;line-height:1.5}
.ysum b{font-variant-numeric:tabular-nums}
.ev{margin:8px 0 0 18px;font-size:13px;color:var(--mute)}
.ev li{margin-top:4px}
.neg{color:var(--green)}.pos{color:#8E1B1B}
td.num small{display:block;font-size:11px;color:var(--mute);font-weight:400}
.yn{font-size:12px;color:var(--mute);margin-top:8px}
</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <button class="btn" id="l_es" onclick="setLang('es')">ES</button>
    <a class="btn" id="nav_bul" href="/bulletin" data-t="bul">Departure bulletin</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Chile: port-closure risk</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro"></p>
<p class="sub t" id="gen" style="margin-top:6px"></p>
<div class="legend"><span><i class="st-open"></i><span data-t="open"></span></span><span><i class="st-watch"></i><span data-t="watch"></span></span><span><i class="st-closed"></i><span data-t="closed"></span></span></div>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div id="yr"></div>
<div id="chk"></div>
<div class="foot">
  <p data-t="m1"></p>
  <p data-t="m2"></p>
  <p><span data-t="official"></span> <a href="https://sitport.directemar.cl/#/general" target="_blank" rel="noopener">SITPORT (DIRECTEMAR)</a></p>
  <p>E.U. Copernicus Marine Service Information. Calibration: Camport report (via MundoMaritimo, Aug 2021); AFP 2021; SIOP 2024; Puerto San Antonio closure hours and availability (via MundoMaritimo, 2021-2025).</p>
</div>
</div>
<script>
const T={
 en:{title:"Chile: port-closure risk",exp:"experimental",back:"Back to the platform",bul:"Departure bulletin",loading:"Loading…",
  intro:"Chilean ports close when swell makes berthing unsafe. For each port: the significant wave height just offshore in the Copernicus Marine 10-day forecast, against the port's own threshold. One offshore threshold of about 2.3 m reproduced the ranking of yearly closure days of 10 exposed ports (rank correlation 0.93, without tuning on the port itself); Valparaiso, behind its breakwater, has its own.",
  open:"open",watch:"watch (within 0.3 m)",closed:"closure likely",port:"Port",now:"Now",next:"Next change",days:"Next 10 days (UTC)",x:"Threshold offshore",cy:"Closure days/yr",
  reopen:"reopens",close:"closes",none:"no change in the forecast",gen:"Forecast of",nyet:"The first outlook is made by the next run. Come back later.",nreach:"The outlook could not be read right now.",
  m1:"Method: closure likely when the wave height off the port reaches its threshold, calibrated on published yearly closure days (Camport 2021) with the Copernicus 2016-2021 reanalysis. Wave direction, period and wind are not used yet.",
  m2:"Checked day by day against the ports' own reports since 30 December 2026 (below): too short a record to judge yet. Decision support only: the port captain's decision is the official status.",official:"Official port status:",
  was:"was",xrule:"approved rule",yh:"San Antonio: real closure hours, year by year",
  yi:"Puerto San Antonio publishes its closure hours every year, and its operating limit rose after 2021 (December 2021: 1.8 to 2.0 m for ships of 300 m and more). So the threshold is refitted year by year on one and the same wave reanalysis.",
  yy:"Year",yrep:"Reported closure hours",yd:"= days",yx:"Threshold that fits (m)",yw:"Days the {b} threshold would give",yo:"Operations effect (days)",
  ysum:"Threshold {xb} m ({b}) → {xr} m ({r}). Closure days per year {rb} → {rr} ({ch}): {wp} from calmer or rougher seas, {op} from operations (rules, breakwater, procedures).",
  yuse:"The 10-day outlook and the probabilistic decisions now use {xf} m for San Antonio (was {xp} m).",ynot:"Not used in the outlook yet:",
  yev:"What changed",ynote:"Closure hours count all causes (waves, wind, visibility). A calibration on yearly totals, not a day-by-day validation.",ysrc:"Source",ck_h:"Checked against the ports' own reports",
  ck_i:"Camport, the Chilean port association, publishes the state of every port each day. Tirion records only the facts (open, limited, partly closed or closed, and whether by swell, wind or another reason) and sets each report against the forecast it had issued before it, at that hour. A port wholly closed for another reason is left out; a port only limited or partly closed for another reason was working, so swell did not close it.",
  ck_last:"Latest report",ck_port:"Port",ck_state:"Reported",ck_fc:"Tirion's forecast at that hour",ck_out:"Result",
  ck_sum:"{n} reports since {f}: {h} hits, {m} misses, {fa} false alarms, {c} correct opens ({lo} left out).",
  ck_few:"Too few reports to judge yet: a score means something after a few weeks of swell.",
  ck_none:"The first report is recorded by the next run.",
  st_open:"open",st_limited:"limited",st_partial:"partly closed",st_closed:"closed",
  rs_swell:"by swell",rs_wind:"by wind",rs_other:"another reason",
  fc_open:"open",fc_watch:"watch",fc_closed:"closure likely",
  oc_hit:"hit",oc_miss:"miss","oc_false alarm":"false alarm","oc_correct open":"correct open",oc_left:"left out",oc_nofc:"no forecast",
  ck_src:"Source of the facts: Camport, Situación Operativa de Puertos"},
 tr:{title:"Şili: liman kapanma riski",exp:"deneysel",back:"Platforma dön",bul:"Kalkış bülteni",loading:"Yükleniyor…",
  intro:"Şili limanları dalga yanaşmayı tehlikeli hâle getirince kapanır. Her liman için: Copernicus Marine 10 günlük tahminindeki açık deniz dalga yüksekliği, limanın kendi eşiğine göre. Yaklaşık 2,3 metrelik tek bir açık deniz eşiği, açıktaki 10 limanın yıllık kapanma günü sıralamasını yeniden üretti (sıra korelasyonu 0,93; limanın kendi verisiyle ayar yapılmadan). Mendirek arkasındaki Valparaíso'nun kendi eşiği var.",
  open:"açık",watch:"izle (0,3 m yakın)",closed:"kapanma olası",port:"Liman",now:"Şimdi",next:"Sıradaki değişim",days:"Önümüzdeki 10 gün (UTC)",x:"Açık deniz eşiği",cy:"Yılda kapalı gün",
  reopen:"açılır",close:"kapanır",none:"tahminde değişim yok",gen:"Tahmin zamanı",nyet:"İlk tahmin bir sonraki çalışmada üretilecek. Sonra tekrar bakın.",nreach:"Tahmin şu an okunamadı.",
  m1:"Yöntem: liman açığındaki dalga yüksekliği limanın eşiğine ulaşınca kapanma olası sayılır; eşikler yayımlanmış yıllık kapanma günlerine (Camport 2021) Copernicus 2016-2021 yeniden analiziyle kalibre edildi. Dalga yönü, periyodu ve rüzgâr henüz kullanılmıyor.",
  m2:"30 Aralık 2026'dan bu yana limanların kendi raporlarıyla gün gün sınanıyor (aşağıda): kayıt henüz yargılamak için çok kısa. Yalnızca karar desteğidir: resmî durum liman başkanlığının kararıdır.",official:"Resmî liman durumu:",
  was:"önce",xrule:"onaylı kural",yh:"San Antonio: yıl yıl gerçek kapanma saatleri",
  yi:"Puerto San Antonio kapanma saatlerini her yıl yayımlıyor ve 2021'den sonra işletme sınırı yükseldi (Aralık 2021: 300 m ve üzeri gemiler için 1,8 m'den 2,0 m'ye). Bu yüzden eşik, hep aynı dalga yeniden analiziyle, yıl yıl yeniden kalibre ediliyor.",
  yy:"Yıl",yrep:"Bildirilen kapanma saati",yd:"= gün",yx:"Uyan eşik (m)",yw:"{b} eşiğinin vereceği gün",yo:"İşletme etkisi (gün)",
  ysum:"Eşik {xb} m ({b}) → {xr} m ({r}). Yılda kapalı gün {rb} → {rr} ({ch}): {wp} daha sakin ya da daha sert denizden, {op} işletmeden (kurallar, mendirek, prosedürler).",
  yuse:"10 günlük tahmin ve olasılıklı kararlar San Antonio için artık {xf} m kullanıyor (önce {xp} m).",ynot:"Henüz tahminde kullanılmıyor:",
  yev:"Ne değişti",ynote:"Kapanma saatleri tüm nedenleri içerir (dalga, rüzgâr, görüş). Yıllık toplamlara kalibrasyon; gün gün doğrulama değil.",ysrc:"Kaynak",ck_h:"Limanların kendi raporlarıyla sınama",
  ck_i:"Şili liman birliği Camport her gün bütün limanların durumunu yayımlıyor. Tirion yalnızca olguları kaydediyor (açık, kısıtlı, kısmen kapalı ya da kapalı; ve dalga mı, rüzgâr mı, başka bir sebep mi) ve her raporu, o saatten önce yayımladığı tahminle, o saat için karşılaştırıyor. Başka sebeple tamamen kapalı liman puanlanmıyor; başka sebeple yalnızca kısıtlı ya da kısmen kapalı liman çalışıyordu, yani dalga onu kapatmadı.",
  ck_last:"Son rapor",ck_port:"Liman",ck_state:"Bildirilen",ck_fc:"Tirion'un o saat için tahmini",ck_out:"Sonuç",
  ck_sum:"{f} tarihinden bu yana {n} rapor: {h} isabet, {m} kaçırma, {fa} yanlış alarm, {c} doğru açık ({lo} puanlanmadı).",
  ck_few:"Karar vermek için henüz çok az rapor var: puan, birkaç haftalık dalga döneminden sonra anlam kazanır.",
  ck_none:"İlk rapor bir sonraki çalışmada kaydedilecek.",
  st_open:"açık",st_limited:"kısıtlı",st_partial:"kısmen kapalı",st_closed:"kapalı",
  rs_swell:"dalga yüzünden",rs_wind:"rüzgâr yüzünden",rs_other:"başka sebeple",
  fc_open:"açık",fc_watch:"izle",fc_closed:"kapanma olası",
  oc_hit:"isabet",oc_miss:"kaçırma","oc_false alarm":"yanlış alarm","oc_correct open":"doğru açık",oc_left:"puanlanmadı",oc_nofc:"tahmin yok",
  ck_src:"Olguların kaynağı: Camport, Situación Operativa de Puertos"},
 es:{title:"Chile: riesgo de cierre de puertos",exp:"experimental",back:"Volver a la plataforma",bul:"Boletín de salidas",loading:"Cargando…",
  intro:"Los puertos de Chile se cierran cuando las marejadas hacen inseguro el atraque. Para cada puerto: la altura significativa de ola frente al puerto en el pronóstico de 10 días de Copernicus Marine, comparada con el umbral propio del puerto. Un único umbral mar afuera de unos 2,3 m reprodujo el orden de los días de cierre anuales de 10 puertos expuestos (correlación de rangos 0,93, sin ajustar con el propio puerto); Valparaíso, protegido por su molo, tiene uno propio.",
  open:"abierto",watch:"vigilar (a 0,3 m)",closed:"cierre probable",port:"Puerto",now:"Ahora",next:"Próximo cambio",days:"Próximos 10 días (UTC)",x:"Umbral mar afuera",cy:"Días de cierre/año",
  reopen:"reabre",close:"cierra",none:"sin cambio en el pronóstico",gen:"Pronóstico de",nyet:"El primer pronóstico se genera en la próxima ejecución. Vuelva más tarde.",nreach:"No se pudo leer el pronóstico ahora.",
  m1:"Método: cierre probable cuando la altura de ola frente al puerto alcanza su umbral, calibrado con los días de cierre anuales publicados (Camport 2021) y el reanálisis Copernicus 2016-2021. Aún no se usan la dirección, el período ni el viento.",
  m2:"Contrastado día a día con los reportes de los propios puertos desde el 30 de diciembre de 2026 (abajo): registro aún muy corto para juzgar. Solo apoyo a la decisión: el estado oficial lo decide la Capitanía de Puerto.",official:"Estado oficial de los puertos:",
  was:"antes",xrule:"regla aprobada",yh:"San Antonio: horas reales de cierre, año por año",
  yi:"Puerto San Antonio publica cada año sus horas de cierre, y su límite operacional subió después de 2021 (diciembre de 2021: de 1,8 a 2,0 m para naves de 300 m o más). Por eso el umbral se recalibra año por año con un mismo reanálisis de oleaje.",
  yy:"Año",yrep:"Horas de cierre informadas",yd:"= días",yx:"Umbral que ajusta (m)",yw:"Días con el umbral {b}",yo:"Efecto operacional (días)",
  ysum:"Umbral {xb} m ({b}) → {xr} m ({r}). Días de cierre por año {rb} → {rr} ({ch}): {wp} por mar más calmo o más bravo, {op} por la operación (reglas, molo, procedimientos).",
  yuse:"El pronóstico de 10 días y las decisiones probabilísticas usan ahora {xf} m para San Antonio (antes {xp} m).",ynot:"Aún no se usa en el pronóstico:",
  yev:"Qué cambió",ynote:"Las horas de cierre incluyen todas las causas (oleaje, viento, visibilidad). Calibración con totales anuales, no validación día a día.",ysrc:"Fuente",ck_h:"Contrastado con los reportes de los propios puertos",
  ck_i:"Camport publica cada día la situación operativa de todos los puertos. Tirion registra solo los hechos (abierto, limitado, parcialmente cerrado o cerrado, y si por marejadas, viento u otra causa) y compara cada reporte con el pronóstico que había emitido antes, a esa hora. Un puerto cerrado por completo por otra causa queda fuera; un puerto solo limitado o parcialmente cerrado por otra causa estaba operando, así que las marejadas no lo cerraron.",
  ck_last:"Último reporte",ck_port:"Puerto",ck_state:"Reportado",ck_fc:"Pronóstico de Tirion a esa hora",ck_out:"Resultado",
  ck_sum:"{n} reportes desde {f}: {h} aciertos, {m} fallos, {fa} falsas alarmas, {c} abiertos correctos ({lo} fuera).",
  ck_few:"Aún hay muy pocos reportes para juzgar: el puntaje tendrá sentido tras algunas semanas de marejadas.",
  ck_none:"El primer reporte se registra en la próxima ejecución.",
  st_open:"abierto",st_limited:"limitado",st_partial:"parcialmente cerrado",st_closed:"cerrado",
  rs_swell:"por marejadas",rs_wind:"por viento",rs_other:"otra causa",
  fc_open:"abierto",fc_watch:"vigilar",fc_closed:"cierre probable",
  oc_hit:"acierto",oc_miss:"fallo","oc_false alarm":"falsa alarma","oc_correct open":"abierto correcto",oc_left:"fuera",oc_nofc:"sin pronóstico",
  ck_src:"Fuente de los hechos: Camport, Situación Operativa de Puertos"}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2)) in {tr:1,es:1}?(navigator.language||"").toLowerCase().slice(0,2):"en");
if(!T[L])L="en";
let DATA=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const num=(x,d)=>x==null?"–":Number(x).toLocaleString(L==="en"?"en-GB":L==="tr"?"tr-TR":"es-CL",{maximumFractionDigits:d==null?1:d});
function when(iso){if(!iso)return"";const d=new Date(iso);const p=n=>String(n).padStart(2,"0");return p(d.getUTCDate())+"."+p(d.getUTCMonth()+1)+" "+p(d.getUTCHours())+":"+p(d.getUTCMinutes());}
const label=s=>s==="closed"?t("closed"):s==="watch"?t("watch"):t("open");
function body(){
  if(!DATA||!DATA.outlook){const m=DATA&&DATA.error&&DATA.error!=="not_published_yet"?t("nreach"):t("nyet");return `<div class="warnbar" style="margin-top:20px">${m}</div>`;}
  const o=DATA.outlook;
  document.getElementById("gen").textContent=t("gen")+" "+(o.issued_utc||"").slice(0,16).replace("T"," ")+" UTC · "+(o.model||[]).join(", ");
  let h=`<div class="tw"><table><thead><tr><th>${t("port")}</th><th>${t("now")}</th><th>${t("next")}</th><th>${t("days")}</th><th class="hide-s">${t("x")}</th><th class="hide-s">${t("cy")}</th></tr></thead><tbody>`;
  o.ports.forEach(p=>{
    if(p.error){h+=`<tr><td class="route">${esc(p.port)}</td><td colspan="5" class="t">${esc(p.error)}</td></tr>`;return;}
    const nc=p.next_change?`${p.next_change.kind==="reopen"?t("reopen"):t("close")} ${when(p.next_change.t)}`:`<span class="t">${t("none")}</span>`;
    const strip=(p.days||[]).slice(0,11).map(d=>`<span class="st-${d.status}" title="${esc(d.date)}: max Hs ${d.max_hs} m, ${d.hours_above} h ≥ X">${d.date.slice(8,10)}</span>`).join("");
    h+=`<tr><td class="route">${esc(p.port)}${p.sheltered?`<small>${L==="tr"?"korunaklı":L==="es"?"protegido":"sheltered"}</small>`:""}</td>
      <td><span class="badge b-${p.status_now}">${label(p.status_now)}</span><div class="t">Hs ${num(p.hs_now,2)} m</div></td>
      <td>${nc}</td><td><div class="strip">${strip}</div></td>
      <td class="num hide-s">${num(p.x_m,2)} m${p.x_previous_m!=null?`<small>${t("was")} ${num(p.x_previous_m,2)} m</small>`:""}${p.x_rule?`<small>${t("xrule")} #${esc(p.x_rule.issue)}: +${num(p.x_rule.dx_m,2)} m</small>`:""}</td><td class="num hide-s">${num(p.camport_days_per_year)}</td></tr>`;
  });
  return h+`</tbody></table></div>`;
}
const sg=(x,d)=>x==null?"–":(x>0?"+":x<0?"−":"")+num(Math.abs(x),d);
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
function yearly(){
  const y=DATA&&DATA.outlook&&DATA.outlook.yearly;if(!y||!y.ports||!y.ports.length)return"";
  let h="";
  y.ports.forEach(p=>{
    const b=(p.base_years||[]).join("–"),r=(p.recent_years||[]).join("–");
    h+=`<h2>${t("yh")}</h2><p class="sub">${t("yi")}</p>`;
    h+=`<div class="tw"><table><thead><tr><th>${t("yy")}</th><th class="num">${t("yrep")}</th><th class="num">${t("yd")}</th><th class="num">${t("yx")}</th><th class="num hide-s">${fill(t("yw"),{b})}</th><th class="num hide-s">${t("yo")}</th></tr></thead><tbody>`;
    (p.years||[]).forEach(q=>{
      if(q.error){h+=`<tr><td>${q.year}</td><td colspan="5" class="t">${esc(q.error)}</td></tr>`;return;}
      const hr=q.reported_hours_range||[];const hs=hr.length===2&&hr[0]!==hr[1]?`${num(hr[0],0)}–${num(hr[1],0)}`:num(q.reported_hours,0);
      const oe=q.ops_effect_days;
      h+=`<tr><td style="white-space:nowrap">${q.year}${q.source_url?` <a class="t" href="${esc(q.source_url)}" target="_blank" rel="noopener">↗</a>`:""}</td><td class="num">${hs}</td><td class="num">${num(q.reported_days,1)}</td><td class="num">${num(q.x_day_m,2)}</td><td class="num hide-s">${q.days_at_base_x==null?"–":num(q.days_at_base_x,0)}</td><td class="num hide-s ${oe<0?"neg":oe>0?"pos":""}">${sg(oe,1)}</td></tr>`;
    });
    h+=`</tbody></table></div>`;
    const d=p.decomposition;
    if(d&&p.x_recent_m!=null){
      h+=`<div class="ysum">${fill(t("ysum"),{xb:`<b>${num(p.x_base_m,2)}</b>`,xr:`<b>${num(p.x_recent_m,2)}</b>`,b,r,rb:`<b>${num(d.reported_base,1)}</b>`,rr:`<b>${num(d.reported_recent,1)}</b>`,ch:sg(d.change,1),wp:`<b>${sg(d.waves_part,1)}</b>`,op:`<b>${sg(d.operations_part,1)}</b>`})}`;
      h+=p.used?`<br>${fill(t("yuse"),{xf:`<b>${num(p.x_forecast_m,2)}</b>`,xp:num(p.x_previous_forecast_m,2)})}`:(p.why_not?`<br>${t("ynot")} ${esc(p.why_not)}`:"");
      h+=`</div>`;
    }
    if((p.events||[]).length)h+=`<p class="sub" style="margin-top:14px"><b>${t("yev")}</b></p><ul class="ev">${p.events.map(e=>`<li>${esc(e.date)}: ${esc(typeof e.what==="object"?(e.what[L]||e.what.en):e.what)} <a href="${esc(e.source)}" target="_blank" rel="noopener">${t("ysrc")}</a></li>`).join("")}</ul>`;
    h+=`<p class="yn">${t("ynote")}</p>`;
  });
  return h;
}
function checkBody(){
  const c=DATA&&DATA.check&&DATA.check.report;
  let h=`<h2 style="margin-top:30px;font-size:18px">${t("ck_h")}</h2><p class="sub" style="max-width:900px;white-space:normal">${t("ck_i")}</p>`;
  if(!c||!c.last)return h+`<p class="sub" style="margin-top:10px">${t("ck_none")}</p>`;
  const k=c.tally||{},oc=o=>{const b=(o||"").split(" (")[0];return t(b==="left out"?"oc_left":b==="no forecast"?"oc_nofc":"oc_"+b)+((o||"").includes("(watch)")?" · "+t("fc_watch"):"");};
  h+=`<p class="sub t" style="margin-top:8px;white-space:normal">${esc(fill(t("ck_sum"),{n:c.reports,f:(c.from||"").replace("T"," "),h:k.hit||0,m:k.miss||0,fa:k["false alarm"]||0,c:k["correct open"]||0,lo:k["left out"]||0}))}${(c.swell_observations||0)<10?" "+esc(t("ck_few")):""}</p>`;
  h+=`<p class="sub" style="margin-top:6px">${t("ck_last")}: ${esc((c.last.report_local||"").replace("T"," "))} (Chile)</p>`;
  h+=`<div class="tw"><table><thead><tr><th>${t("ck_port")}</th><th>${t("ck_state")}</th><th>${t("ck_fc")}</th><th>${t("ck_out")}</th></tr></thead><tbody>`;
  (c.last.ports||[]).forEach(r=>{h+=`<tr><td class="route">${esc(r.port)}</td><td>${esc(t("st_"+r.state))}${r.reason?" · "+esc(t("rs_"+r.reason)):""}</td><td>${r.forecast?esc(t("fc_"+r.forecast))+` <small>Hs ${esc(r.hs_m)} / X ${esc(r.x_m)} m</small>`:"–"}</td><td>${esc(oc(r.outcome))}</td></tr>`;});
  h+=`</tbody></table></div><p class="sub" style="margin-top:8px;font-size:12px">${t("ck_src")} · <a href="${esc(c.url)}" target="_blank" rel="noopener">camport.cl</a></p>`;
  return h;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr","es"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_bul").href="/bulletin?lang="+(L==="tr"?"tr":"en");
  if(DATA){document.getElementById("out").innerHTML=body();document.getElementById("yr").innerHTML=yearly();document.getElementById("chk").innerHTML=checkBody();}
}
function setLang(l){L=l;render();}
async function load(){try{const r=await fetch("/api/chile");DATA=await r.json();}catch(e){DATA={outlook:null,error:"x"};}render();}
render();load();setInterval(load,30*60*1000);
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE)

LATAM_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Latin America: time at the port | BATIMETRIX</title>
<!--STYLE-->
<style>
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}
.tabs .btn.on{background:#1D1D1F;color:#FFFFFF;border-color:#1D1D1F}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-top:16px}
.card{background:var(--panel);border-radius:16px;padding:14px 16px}
.card .v{font-size:24px;font-weight:700;letter-spacing:-0.01em;font-variant-numeric:tabular-nums}
.card .k{font-size:12px;color:var(--mute);margin-top:2px}
.card.g .v{color:var(--green)}.card.a .v{color:var(--amber)}
h2{font-size:18px;margin-top:26px;letter-spacing:-0.01em}
.kind{display:inline-block;font-size:11px;padding:2px 8px;border-radius:980px;background:var(--panel);color:var(--mute);margin-left:6px}
.strip{display:flex;gap:2px;flex-wrap:wrap}
.strip span{width:24px;height:30px;border-radius:5px;display:inline-flex;flex-direction:column;align-items:center;justify-content:center;font-size:9.5px;line-height:1.1;font-variant-numeric:tabular-nums}
.p0{background:#E8F8EE}.p1{background:#FFF4E0}.p2{background:#FDE2E1;color:#8E1B1B}
.dec{margin-top:14px;padding:14px 16px;border-radius:14px;background:var(--green-bg);color:#14532D;font-size:14px}
.dec.w{background:var(--amber-bg);color:#5C3A00}
.exp{display:inline-block;margin-left:8px;padding:2px 8px;border-radius:980px;background:#FFF4E0;color:#9A5B00;font-size:12px;font-weight:600;vertical-align:middle}
.note{font-size:12px;color:var(--amber)}
.bars{display:flex;align-items:flex-end;gap:3px;padding:12px 10px 6px}
.bc{flex:1 1 0;min-width:0;display:flex;flex-direction:column;align-items:center}
.bb{position:relative;width:100%;display:flex;align-items:flex-end;justify-content:center}
.bb i{position:absolute;bottom:0;border-radius:3px 3px 0 0}
.b2{left:0;right:0;background:#D6E4F5}
.b1{left:0;right:0;background:#1F5FA8}.b1.in{left:22%;right:22%}.b1.pt{background:#C7C7CC}
.bc span{font-size:10px;color:var(--mute);margin-top:4px;white-space:nowrap;font-variant-numeric:tabular-nums}
.kind.sk{background:var(--blue-bg);color:var(--blue)}
</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <button class="btn" id="l_es" onclick="setLang('es')">ES</button>
    <a class="btn" id="nav_chl" href="/chile" data-t="chile">Chile port risk</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Latin America: the value of time at the port</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro"></p>
<div class="tabs">
  <button class="btn" id="tab_br" onclick="setTab('br')" data-t="t_br">Brazil: waiting to berth</button>
  <button class="btn" id="tab_pa" onclick="setTab('pa')" data-t="t_pa">Panama Canal: slot or queue</button>
  <button class="btn" id="tab_ar" onclick="setTab('ar')" data-t="t_ar">Paraná: draft window</button>
</div>
<div class="econ">
  <label><span data-t="daycost">Day cost (US$/day)</span> <input id="in_day" type="number" min="0" step="500"></label>
  <label><span data-t="fuel">Fuel (US$/t)</span> <input id="in_fuel" type="number" min="0" step="10"></label>
  <label id="lb_ship"><span data-t="ship">Ship</span> <select id="in_ship"><option value="bulk"></option><option value="container"></option><option value="tanker"></option></select></label>
  <label id="lb_hor"><span data-t="hor">Known ahead</span> <select id="in_hor"><option value="24">24 h</option><option value="96">96 h</option></select></label>
  <label id="lb_short"><span data-t="ushort">US$ per tonne left behind</span> <input id="in_short" type="number" min="0" step="1"></label>
</div>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot" id="foot"></div>
</div>
<script>
const T={
 en:{title:"Latin America: the value of time at the port",exp:"experimental",back:"Back to the platform",chile:"Chile port risk",loading:"Loading…",
  intro:"Three places where time decides the money: ships waiting at anchor in Brazil, the queue at the Panama Canal, and the river level that sets how much a ship may load at Rosario. Set your own day cost and fuel price; every figure below follows them.",
  t_br:"Brazil: waiting to berth",t_pa:"Panama Canal: slot or queue",t_ar:"Paraná: draft window",
  daycost:"Day cost (US$/day)",fuel:"Fuel (US$/t)",ship:"Ship",hor:"Wait known ahead",ushort:"US$ per tonne left behind",
  bulk:"Bulk carrier",container:"Container ship",tanker:"Oil tanker",
  nyet:"Not published yet: the first run of the Latin America workflow makes it.",nreach:"Could not be read right now.",
  br_sd:"ship-days at anchor, sea ports",br_sy:"ship-years",br_mw:"mean wait per call",br_tv:"time value at your day cost",br_jf:"fuel a just-in-time arrival saves",br_jd:"that fuel at your price",
  br_trend:"Ship-days waiting at sea ports, by year",br_top:"Where ships wait",port:"Port",kind:"Type",n:"Berthings",w:"Mean wait",sd:"Ship-days",tv:"Time value",jf:"JIT fuel",
  sea:"sea",mixed:"river + sea",inland:"inland",partial:"partial year",
  br_m:"Wait = mean hours from arrival at the anchorage to berthing (ANTAQ). Just-in-time: a ship told its wait sails the last 24 h (or 96 h, a line-up known four days ahead) slower, never below 0.7 of its speed; fuel per mile follows speed squared; waits are spread around the published mean. Mixed river terminals and inland ports are listed but not counted in the fuel figure: barges share their berths.",
  pa_cw:"Canal Waters Time, daily average",pa_w:"waiting (CWT minus transit)",pa_wh:"waiting on the busiest day",pa_sv:"a booked slot saves an average ship",pa_svh:"…on the busiest day",pa_jf:"fuel if it arrives later instead (per transit)",
  pa_chart:"Waiting before the transit, hours (monthly average and busiest day)",slotv:"Slot value",month:"Month",cwt:"CWT",it:"In transit",wavg:"Waiting",wbusy:"Busiest day",est:"est.",events:"ACP advisories that changed the queue",
  pa_m:"Waiting = Canal Waters Time minus In-Transit Time, from the ACP's Monthly Canal Operations Summary. The monthly average mixes booked and unbooked ships, so an unbooked ship usually waits longer: read the slot value as a lower bound for what a booking is worth to you.",
  ar_lv:"Rosario river level",ar_dr:"allowed draft",ar_sh:"cargo left behind per Panamax/Supramax",ar_usd:"cost per ship",ar_out:"Next 4 weeks (analog years)",ar_dec:"Load now or wait for the river?",
  ar_open:"No draft restriction: the river is above 2.47 m and ships can load to the trunk route's 34 ft.",
  ar_now:"Load now: waiting for the river does not pay at your day cost.",ar_wait:"Waiting pays: best in {k} days, expected gain {g} (more cargo minus {k} days of ship time).",
  ar_bt:"Checked on {p}: the median level misses by {m} m at 2 weeks, against {pm} m if the river simply stayed where it is.",
  ar_led:"Days per year with the river below 2.47 m at Rosario (draft under 34 ft)",ar_alert:"Alert level {a} m, evacuation {e} m (INA).",
  ar_stale:"Latest reading is {d} days old.",k:"Day",lvl:"Level (10 / 50 / 90 %)",pr:"Chance of a restriction",es:"Expected cargo short",
  ar_m:"Allowed draft rises from 29 ft at 0.08 m to 34 ft at 2.47 m (Bolsa de Comercio de Rosario figures), capped at the trunk route's 34 ft; each foot is about 2,000 t for a Panamax or Supramax. Outlook: past years with a similar date, level and 10-day trend, and how the river moved next. Not an INA forecast."},
 tr:{title:"Latin Amerika: limanda zamanın değeri",exp:"deneysel",back:"Platforma dön",chile:"Şili liman riski",loading:"Yükleniyor…",
  intro:"Zamanın parayı belirlediği üç yer: Brezilya'da demirde bekleyen gemiler, Panama Kanalı kuyruğu ve Rosario'da bir geminin ne kadar yük alabileceğini belirleyen nehir seviyesi. Günlük maliyetinizi ve yakıt fiyatınızı girin; aşağıdaki her rakam bunlara göre hesaplanır.",
  t_br:"Brezilya: yanaşma beklemesi",t_pa:"Panama Kanalı: slot mu kuyruk mu",t_ar:"Paraná: draft penceresi",
  daycost:"Günlük maliyet (US$/gün)",fuel:"Yakıt (US$/t)",ship:"Gemi",hor:"Bekleme ne kadar önce biliniyor",ushort:"Geride kalan ton başına US$",
  bulk:"Dökme yük gemisi",container:"Konteyner gemisi",tanker:"Petrol tankeri",
  nyet:"Henüz yayımlanmadı: Latin Amerika iş akışının ilk çalışması üretecek.",nreach:"Şu an okunamadı.",
  br_sd:"gemi-gün demirde, deniz limanları",br_sy:"gemi-yıl",br_mw:"sefer başına ortalama bekleme",br_tv:"günlük maliyetinizle zamanın değeri",br_jf:"tam zamanında varışın tasarruf ettiği yakıt",br_jd:"o yakıt sizin fiyatınızla",
  br_trend:"Deniz limanlarında bekleyen gemi-gün, yıllara göre",br_top:"Gemiler nerede bekliyor",port:"Liman",kind:"Tür",n:"Yanaşma",w:"Ort. bekleme",sd:"Gemi-gün",tv:"Zaman değeri",jf:"JIT yakıt",
  sea:"deniz",mixed:"nehir + deniz",inland:"iç su",partial:"eksik yıl",
  br_m:"Bekleme = demir yerine varıştan yanaşmaya ortalama saat (ANTAQ). Tam zamanında varış: beklemesini bilen gemi son 24 saati (ya da sıra dört gün önceden biliniyorsa 96 saati) daha yavaş gider, hızının 0,7'sinin altına inmez; mil başına yakıt hızın karesiyle değişir; beklemeler yayımlanan ortalama etrafında dağıtılır. Karma nehir terminalleri ve iç su limanları listelenir ama yakıt rakamına katılmaz: rıhtımlarını mavnalarla paylaşırlar.",
  pa_cw:"Kanal suları süresi, günlük ortalama",pa_w:"bekleme (CWT eksi geçiş)",pa_wh:"en yoğun günde bekleme",pa_sv:"rezerve slot ortalama bir gemiye kazandırır",pa_svh:"…en yoğun günde",pa_jf:"bunun yerine geç gelirse yakıt (geçiş başına)",
  pa_chart:"Geçiş öncesi bekleme, saat (aylık ortalama ve en yoğun gün)",slotv:"Slot değeri",month:"Ay",cwt:"CWT",it:"Geçişte",wavg:"Bekleme",wbusy:"En yoğun gün",est:"tahmini",events:"Kuyruğu değiştiren ACP duyuruları",
  pa_m:"Bekleme = Kanal Suları Süresi eksi Geçiş Süresi, ACP'nin aylık operasyon özetinden. Aylık ortalama rezerveli ve rezervesiz gemileri karıştırır; rezervesiz bir gemi genelde daha uzun bekler: slot değerini, rezervasyonun size değerinin alt sınırı olarak okuyun.",
  ar_lv:"Rosario nehir seviyesi",ar_dr:"izin verilen draft",ar_sh:"Panamax/Supramax başına geride kalan yük",ar_usd:"gemi başına maliyet",ar_out:"Önümüzdeki 4 hafta (benzer yıllar)",ar_dec:"Şimdi mi yükle, nehri mi bekle?",
  ar_open:"Draft kısıtı yok: nehir 2,47 m'nin üstünde, gemiler ana kanalın 34 ft'ine kadar yükleyebilir.",
  ar_now:"Şimdi yükle: günlük maliyetinizle nehri beklemek kazandırmaz.",ar_wait:"Beklemek kazandırır: en iyisi {k} gün, beklenen kazanç {g} (fazla yük eksi {k} günlük gemi zamanı).",
  ar_bt:"{p} döneminde sınandı: medyan seviye 2 haftada {m} m sapıyor; nehir olduğu yerde kalsaydı {pm} m.",
  ar_led:"Rosario'da nehrin 2,47 m'nin altında olduğu gün sayısı (draft 34 ft'in altında)",ar_alert:"Alarm seviyesi {a} m, tahliye {e} m (INA).",
  ar_stale:"Son ölçüm {d} günlük.",k:"Gün",lvl:"Seviye (%10 / 50 / 90)",pr:"Kısıt olasılığı",es:"Beklenen eksik yük",
  ar_m:"İzin verilen draft 0,08 m'de 29 ft'ten 2,47 m'de 34 ft'e çıkar (Rosario Ticaret Borsası rakamları), ana kanalın 34 ft'i ile sınırlıdır; her ft bir Panamax ya da Supramax için yaklaşık 2.000 t. Görünüm: benzer tarih, seviye ve 10 günlük eğilime sahip geçmiş yıllar ve nehrin sonra nasıl hareket ettiği. INA tahmini değildir."},
 es:{title:"América Latina: el valor del tiempo en puerto",exp:"experimental",back:"Volver a la plataforma",chile:"Riesgo puertos Chile",loading:"Cargando…",
  intro:"Tres lugares donde el tiempo decide el dinero: buques fondeados esperando en Brasil, la cola del Canal de Panamá y la altura del río que fija cuánto puede cargar un buque en Rosario. Ingrese su costo diario y su precio de combustible; cada cifra los sigue.",
  t_br:"Brasil: espera para atracar",t_pa:"Canal de Panamá: cupo o cola",t_ar:"Paraná: ventana de calado",
  daycost:"Costo diario (US$/día)",fuel:"Combustible (US$/t)",ship:"Buque",hor:"Espera conocida con",ushort:"US$ por tonelada que no se carga",
  bulk:"Granelero",container:"Portacontenedores",tanker:"Petrolero",
  nyet:"Aún no publicado: lo genera la primera ejecución del flujo de América Latina.",nreach:"No se pudo leer ahora.",
  br_sd:"buque-días fondeados, puertos marítimos",br_sy:"buque-años",br_mw:"espera media por escala",br_tv:"valor del tiempo a su costo diario",br_jf:"combustible que ahorra llegar justo a tiempo",br_jd:"ese combustible a su precio",
  br_trend:"Buque-días de espera en puertos marítimos, por año",br_top:"Dónde esperan los buques",port:"Puerto",kind:"Tipo",n:"Atraques",w:"Espera media",sd:"Buque-días",tv:"Valor del tiempo",jf:"Comb. JIT",
  sea:"marítimo",mixed:"fluvial + marítimo",inland:"fluvial",partial:"año parcial",
  br_m:"Espera = horas medias desde la llegada al fondeadero hasta el atraque (ANTAQ). Justo a tiempo: un buque que conoce su espera navega más lento las últimas 24 h (o 96 h, con la fila conocida cuatro días antes), nunca por debajo de 0,7 de su velocidad; el combustible por milla sigue el cuadrado de la velocidad; las esperas se reparten alrededor de la media publicada. Las terminales fluviales mixtas y los puertos interiores se listan pero no entran en la cifra de combustible: comparten muelles con barcazas.",
  pa_cw:"Tiempo en aguas del Canal, promedio diario",pa_w:"espera (CWT menos tránsito)",pa_wh:"espera en el día más cargado",pa_sv:"un cupo reservado ahorra a un buque medio",pa_svh:"…en el día más cargado",pa_jf:"combustible si en vez de esperar llega más tarde (por tránsito)",
  pa_chart:"Espera antes del tránsito, horas (promedio mensual y día más cargado)",slotv:"Valor del cupo",month:"Mes",cwt:"CWT",it:"En tránsito",wavg:"Espera",wbusy:"Día más cargado",est:"est.",events:"Avisos de la ACP que cambiaron la cola",
  pa_m:"Espera = Tiempo en Aguas del Canal menos Tiempo en Tránsito, del resumen mensual de operaciones de la ACP. El promedio mezcla buques con y sin reserva; un buque sin reserva suele esperar más: lea el valor del cupo como un mínimo de lo que vale reservar.",
  ar_lv:"Altura del río en Rosario",ar_dr:"calado permitido",ar_sh:"carga que queda en tierra por Panamax/Supramax",ar_usd:"costo por buque",ar_out:"Próximas 4 semanas (años análogos)",ar_dec:"¿Cargar ahora o esperar al río?",
  ar_open:"Sin restricción de calado: el río está sobre 2,47 m y los buques pueden cargar a los 34 pies de la vía troncal.",
  ar_now:"Cargar ahora: a su costo diario, esperar al río no compensa.",ar_wait:"Esperar compensa: lo mejor en {k} días, ganancia esperada {g} (más carga menos {k} días de buque).",
  ar_bt:"Verificado en {p}: la altura mediana erra {m} m a 2 semanas, contra {pm} m si el río se quedara donde está.",
  ar_led:"Días por año con el río bajo 2,47 m en Rosario (calado menor a 34 pies)",ar_alert:"Nivel de alerta {a} m, evacuación {e} m (INA).",
  ar_stale:"La última lectura tiene {d} días.",k:"Día",lvl:"Altura (10 / 50 / 90 %)",pr:"Probabilidad de restricción",es:"Carga faltante esperada",
  ar_m:"El calado permitido sube de 29 pies con 0,08 m a 34 pies con 2,47 m (cifras de la Bolsa de Comercio de Rosario), con tope en los 34 pies de la vía troncal; cada pie son unas 2.000 t para un Panamax o Supramax. Perspectiva: años pasados con fecha, altura y tendencia de 10 días parecidas, y cómo siguió el río. No es un pronóstico del INA."}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2)) in {tr:1,es:1}?(navigator.language||"").toLowerCase().slice(0,2):"en");
if(!T[L])L="en";
let TAB=(new URLSearchParams(location.search).get("tab"))||"br"; if(!["br","pa","ar"].includes(TAB))TAB="br";
let DATA=null;
const ST={day:15000,fuel:636,ship_br:"bulk",ship_pa:"container",hor:"24",short:25};
try{Object.assign(ST,JSON.parse(localStorage.getItem("latam_settings")||"{}"));}catch(e){}
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const loc=()=>L==="en"?"en-US":L==="tr"?"tr-TR":"es-AR";
const num=(x,d)=>x==null||isNaN(x)?"–":Number(x).toLocaleString(loc(),{maximumFractionDigits:d==null?0:d});
const usd=x=>x==null||isNaN(x)?"–":(Math.abs(x)>=1e9?"$"+num(x/1e9,2)+" bn":Math.abs(x)>=1e6?"$"+num(x/1e6,1)+" M":Math.abs(x)>=1e4?"$"+num(x/1e3,0)+"k":"$"+num(x,0));
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
function bars(vals,labels,opt){
  opt=opt||{};const B=opt.base||0,H=opt.h||110,mx=Math.max(B+0.01,...vals.map(v=>Math.max(v[0]||0,v[1]||0)))-B;
  const every=vals.length>20?2:1;
  const cols=vals.map((v,i)=>{
    const h1=Math.round(Math.max(0,(v[0]||0)-B)/mx*H),h2=v[1]!=null?Math.round(Math.max(0,v[1]-B)/mx*H):0;
    const tip=esc(labels[i])+": "+num(v[0],1)+(v[1]!=null?" / "+num(v[1],1):"");
    return `<div class="bc" title="${tip}"><div class="bb" style="height:${H}px">`+
      (v[1]!=null?`<i class="b2" style="height:${h2}px"></i>`:"")+
      `<i class="b1${v[2]?" pt":""}${v[1]!=null?" in":""}" style="height:${h1}px"></i></div>`+
      `<span>${i%every===0?esc(labels[i]):"&nbsp;"}</span></div>`;}).join("");
  return `<div class="tw bars">${cols}</div>`;
}
function card(v,k,c){return `<div class="card ${c||""}"><div class="v">${v}</div><div class="k">${k}</div></div>`;}
function shipFactor(ref,ships,type){const r=ships[type]||ships[ref.type];return (r.kg_per_nm*r.vref_kn)/(ref.kg_per_nm*ref.vref_kn);}
function missing(k){const e=DATA&&DATA.errors&&DATA.errors[k];return `<div class="warnbar" style="margin-top:20px">${e&&e!=="not_published_yet"?t("nreach"):t("nyet")}</div>`;}
function brazil(){
  const B=DATA&&DATA.brazil;if(!B)return missing("brazil");
  const f=shipFactor(B.method.ref_ship,B.ref_ships,ST.ship_br),hor=ST.hor;
  const nat=B.national,y=nat.find(r=>r.year===B.latest_full_year);
  const jf=y.jit_fuel_t_sea[hor]*f;
  let h=`<p class="sub t" style="margin-top:14px">${B.latest_full_year} · ANTAQ</p><div class="cards">`+
    card(num(y.ship_days_sea),t("br_sd"))+card(num(y.ship_days_sea/365),t("br_sy"))+card(num(y.mean_wait_h_sea,1)+" h",t("br_mw"))+
    card(usd(y.ship_days_sea*ST.day),t("br_tv"),"a")+card(num(jf)+" t",t("br_jf"))+card(usd(jf*ST.fuel),t("br_jd"),"g")+`</div>`;
  h+=`<h2>${t("br_trend")}</h2>`+bars(nat.map(r=>[r.ship_days_sea,null,r.partial]),nat.map(r=>String(r.year).slice(2)+(r.partial?"*":"")));
  h+=`<h2>${t("br_top")}</h2><div class="tw"><table><thead><tr><th>${t("port")}</th><th class="hide-s">${t("kind")}</th><th>${t("n")}</th><th>${t("w")}</th><th>${t("sd")}</th><th>${t("tv")}</th><th class="hide-s">${t("jf")}</th></tr></thead><tbody>`;
  B.ports.slice(0,30).forEach(p=>{
    const jt=p.jit_fuel_t_per_call?p.jit_fuel_t_per_call[hor]*p.berthings*f:null;
    const hist=(p.history||[]).filter(x=>x[0]>=2019&&x[0]<=B.latest_full_year);
    const tr=hist.length>1?`<div class="t">${hist[0][0]}: ${num(hist[0][1])} h → ${num(hist[hist.length-1][1])} h</div>`:"";
    h+=`<tr><td class="route">${esc(p.name||p.complex)}<small>${esc(p.code)} · ${esc(p.complex)}</small></td>
      <td class="hide-s"><span class="kind ${p.kind==="sea"?"sk":""}">${t(p.kind)}</span></td>
      <td class="num">${num(p.berthings)}</td><td class="num">${num(p.wait_h,1)} h${tr}</td><td class="num">${num(p.ship_days)}</td>
      <td class="num">${usd(p.ship_days*ST.day)}</td><td class="num hide-s">${jt==null?"–":num(jt)+" t<div class='t'>"+usd(jt*ST.fuel)+"</div>"}</td></tr>`;});
  h+=`</tbody></table></div><div class="foot" style="margin-top:14px"><p>${t("br_m")}</p>${B.method.caveats.map(c=>`<p>${esc(c)}</p>`).join("")}
    <p>Source: <a href="${esc(B.source.doi)}" target="_blank" rel="noopener">${esc(B.source.name)}</a>, from ${esc(B.source.origin)}. Licence ODbL 1.0: this table is ODbL too; ANTAQ is not responsible for the aggregation. Ship fuel: EU MRV 2025 medians (EMSA THETIS-MRV).</p></div>`;
  return h;
}
function panama(){
  const P=DATA&&DATA.panama;if(!P)return missing("panama");
  const f=shipFactor(P.method.ref_ship,P.ref_ships,ST.ship_pa),m=P.latest;
  let h=`<p class="sub t" style="margin-top:14px">${esc(m.month)} · ACP</p><div class="cards">`+
    card(num(m.cwt_avg_h,1)+" h",t("pa_cw"))+card(num(m.wait_avg_h,1)+" h",t("pa_w"))+card(num(m.wait_busiest_day_h,1)+" h",t("pa_wh"))+
    card(usd(m.wait_avg_h/24*ST.day),t("pa_sv"),"a")+card(usd(m.wait_busiest_day_h/24*ST.day),t("pa_svh"),"a")+
    card(num(m.jit_fuel_t*f,1)+" t · "+usd(m.jit_fuel_t*f*ST.fuel),t("pa_jf"),"g")+`</div>`;
  if(m.note)h+=`<p class="note" style="margin-top:8px">${esc(m.note)}</p>`;
  h+=`<h2>${t("pa_chart")}</h2>`+bars(P.months.slice(-18).map(r=>[r.wait_avg_h,r.wait_busiest_day_h]),P.months.slice(-18).map(r=>r.month.slice(5)+"/"+r.month.slice(2,4)));
  h+=`<div class="tw"><table><thead><tr><th>${t("month")}</th><th>${t("cwt")}</th><th class="hide-s">${t("it")}</th><th>${t("wavg")}</th><th>${t("wbusy")}</th><th>${t("slotv")}</th></tr></thead><tbody>`;
  P.months.slice().reverse().forEach(r=>{h+=`<tr><td class="route"><a href="${esc(r.source)}" target="_blank" rel="noopener">${esc(r.month)}</a>${r.note?"<small>⚠︎</small>":""}</td>
    <td class="num">${num(r.cwt_avg_h,1)} h<div class="t">${num(r.cwt_low_h,1)}–${num(r.cwt_high_h,1)}</div></td>
    <td class="num hide-s">${num(r.in_transit_h,1)} h${r.in_transit_estimated?` <span class="t">${t("est")}</span>`:""}</td>
    <td class="num">${num(r.wait_avg_h,1)} h</td><td class="num">${num(r.wait_busiest_day_h,1)} h</td><td class="num">${usd(r.wait_avg_h/24*ST.day)}</td></tr>`;});
  h+=`</tbody></table></div><h2>${t("events")}</h2><div class="foot" style="margin-top:8px;border:0;padding-top:0">`+
    P.events.map(e=>`<p>${esc(e.date)} · <a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.text)}</a></p>`).join("")+`</div>`;
  h+=`<div class="foot" style="margin-top:14px"><p>${t("pa_m")}</p><p>Source: Panama Canal Authority (ACP), Advisories to Shipping, Monthly Canal Operations Summary (linked per month). Ship fuel: EU MRV 2025 medians.</p></div>`;
  return h;
}
function parana(){
  const R=DATA&&DATA.parana;if(!R)return missing("parana");
  const c=R.current,o=R.outlook,u=ST.short;
  let h=`<p class="sub t" style="margin-top:14px">${esc(c.date)} · ${esc(c.source)}${c.stale?" · "+fill(t("ar_stale"),{d:c.age_days}):""}</p><div class="cards">`+
    card(num(c.level_m,2)+" m"+`<span class="t"> ${c.trend10_m>=0?"+":""}${num(c.trend10_m,2)} m / 10 d</span>`,t("ar_lv"))+
    card(num(c.draft_ft,1)+" ft",t("ar_dr"),c.draft_ft<34?"a":"g")+card(num(c.shortfall_t)+" t",t("ar_sh"))+card(usd(c.shortfall_t*u),t("ar_usd"))+`</div>`;
  h+=`<p class="sub t" style="margin-top:8px">${fill(t("ar_alert"),{a:num(R.station.alert_m,2),e:num(R.station.evacuation_m,2)})}</p>`;
  if(o){
    h+=`<h2>${t("ar_out")}</h2><div class="strip" style="margin-top:10px">`+o.days.map(d=>`<span class="${d.p_restricted>=0.5?"p2":d.p_restricted>=0.1?"p1":"p0"}" title="${esc(d.date)}: ${d.q10}–${d.q90} m, ${Math.round(d.p_restricted*100)}%">${d.date.slice(8,10)}<b>${num(d.q50,1)}</b></span>`).join("")+`</div>`;
    h+=`<div class="tw"><table><thead><tr><th>${t("k")}</th><th>${t("lvl")}</th><th>${t("pr")}</th><th>${t("es")}</th></tr></thead><tbody>`;
    o.days.filter(d=>[7,14,21,28].includes(d.k)).forEach(d=>{h+=`<tr><td class="route">+${d.k}<small>${esc(d.date)}</small></td><td class="num">${num(d.q10,2)} / <b>${num(d.q50,2)}</b> / ${num(d.q90,2)} m</td><td class="num">${num(d.p_restricted*100)}%</td><td class="num">${num(d.e_shortfall_t)} t<div class="t">${usd(d.e_shortfall_t*u)}</div></td></tr>`;});
    h+=`</tbody></table></div>`;
    let best=null;o.days.forEach(d=>{const g=(c.shortfall_t-d.e_shortfall_t)*u-d.k*ST.day;if(best==null||g>best.g)best={k:d.k,g:g};});
    h+=`<h2>${t("ar_dec")}</h2>`;
    if(c.shortfall_t<=0&&o.days.every(d=>d.e_shortfall_t<=0))h+=`<div class="dec">${t("ar_open")}</div>`;
    else if(!best||best.g<=0)h+=`<div class="dec">${t("ar_now")}</div>`;
    else h+=`<div class="dec w">${fill(t("ar_wait"),{k:best.k,g:usd(best.g)})}</div>`;
  }
  const b=R.backtest&&R.backtest.by_k&&R.backtest.by_k["14"];
  if(b)h+=`<p class="sub t" style="margin-top:10px;white-space:normal">${fill(t("ar_bt"),{p:esc(R.backtest.period),m:num(b.mae_m,2),pm:num(b.mae_persistence_m,2)})} 10–90 %: ${num(b.coverage_10_90*100)}%.</p>`;
  const led=R.ledger||[];
  h+=`<h2>${t("ar_led")}</h2>`+bars(led.map(r=>[r.restricted_days,null,r.partial]),led.map(r=>String(r.year).slice(2)+(r.partial?"*":"")));
  h+=`<div class="foot" style="margin-top:14px"><p>${t("ar_m")}</p>`+(R.sources||[]).map(s=>`<p>${esc(s.what)}: <a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.cite)}</a>${s.license?" ("+esc(s.license)+")":""}</p>`).join("")+`</div>`;
  return h;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr","es"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  ["br","pa","ar"].forEach(x=>document.getElementById("tab_"+x).classList.toggle("on",TAB===x));
  document.getElementById("nav_chl").href="/chile?lang="+L;
  const sel=document.getElementById("in_ship");[...sel.options].forEach(o=>o.textContent=t(o.value));
  sel.value=TAB==="pa"?ST.ship_pa:ST.ship_br;
  document.getElementById("lb_ship").style.display=TAB==="ar"?"none":"";
  document.getElementById("lb_hor").style.display=TAB==="br"?"":"none";
  document.getElementById("lb_short").style.display=TAB==="ar"?"":"none";
  document.getElementById("in_fuel").parentElement.style.display=TAB==="ar"?"none":"";
  document.getElementById("in_day").value=ST.day;document.getElementById("in_fuel").value=ST.fuel;
  document.getElementById("in_hor").value=ST.hor;document.getElementById("in_short").value=ST.short;
  if(DATA)document.getElementById("out").innerHTML=TAB==="br"?brazil():TAB==="pa"?panama():parana();
}
function save(){try{localStorage.setItem("latam_settings",JSON.stringify(ST));}catch(e){}}
function setLang(l){L=l;render();}
function setTab(x){TAB=x;try{history.replaceState(null,"","?tab="+x+"&lang="+L);}catch(e){}render();}
document.getElementById("in_day").addEventListener("change",e=>{const v=parseFloat(e.target.value);if(v>=0){ST.day=v;save();render();}});
document.getElementById("in_fuel").addEventListener("change",e=>{const v=parseFloat(e.target.value);if(v>=0){ST.fuel=v;save();render();}});
document.getElementById("in_short").addEventListener("change",e=>{const v=parseFloat(e.target.value);if(v>=0){ST.short=v;save();render();}});
document.getElementById("in_hor").addEventListener("change",e=>{ST.hor=e.target.value;save();render();});
document.getElementById("in_ship").addEventListener("change",e=>{if(TAB==="pa")ST.ship_pa=e.target.value;else ST.ship_br=e.target.value;save();render();});
async function load(){try{const r=await fetch("/api/latam");DATA=await r.json();}catch(e){DATA={errors:{brazil:"x",panama:"x",parana:"x"}};}render();}
render();load();setInterval(load,30*60*1000);
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE)

_LCSS = '<style>\n.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}\n.tabs .btn.on{background:#1D1D1F;color:#FFFFFF;border-color:#1D1D1F}\n.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-top:16px}\n.card{background:var(--panel);border-radius:16px;padding:14px 16px}\n.card .v{font-size:24px;font-weight:700;letter-spacing:-0.01em;font-variant-numeric:tabular-nums}\n.card .k{font-size:12px;color:var(--mute);margin-top:2px}\n.card.g .v{color:var(--green)}.card.a .v{color:var(--amber)}\nh2{font-size:18px;margin-top:26px;letter-spacing:-0.01em}\n.kind{display:inline-block;font-size:11px;padding:2px 8px;border-radius:980px;background:var(--panel);color:var(--mute);margin-left:6px}\n.strip{display:flex;gap:2px;flex-wrap:wrap}\n.strip span{width:24px;height:30px;border-radius:5px;display:inline-flex;flex-direction:column;align-items:center;justify-content:center;font-size:9.5px;line-height:1.1;font-variant-numeric:tabular-nums}\n.p0{background:#E8F8EE}.p1{background:#FFF4E0}.p2{background:#FDE2E1;color:#8E1B1B}\n.dec{margin-top:14px;padding:14px 16px;border-radius:14px;background:var(--green-bg);color:#14532D;font-size:14px}\n.dec.w{background:var(--amber-bg);color:#5C3A00}\n.exp{display:inline-block;margin-left:8px;padding:2px 8px;border-radius:980px;background:#FFF4E0;color:#9A5B00;font-size:12px;font-weight:600;vertical-align:middle}\n.note{font-size:12px;color:var(--amber)}\n.bars{display:flex;align-items:flex-end;gap:3px;padding:12px 10px 6px}\n.bc{flex:1 1 0;min-width:0;display:flex;flex-direction:column;align-items:center}\n.bb{position:relative;width:100%;display:flex;align-items:flex-end;justify-content:center}\n.bb i{position:absolute;bottom:0;border-radius:3px 3px 0 0}\n.b2{left:0;right:0;background:#D6E4F5}\n.b1{left:0;right:0;background:#1F5FA8}.b1.in{left:22%;right:22%}.b1.pt{background:#C7C7CC}\n.bc span{font-size:10px;color:var(--mute);margin-top:4px;white-space:nowrap;font-variant-numeric:tabular-nums}\n.kind.sk{background:var(--blue-bg);color:var(--blue)}\n</style>'
_HELPERS = 'function bars(vals,labels,opt){\n  opt=opt||{};const B=opt.base||0,H=opt.h||110,mx=Math.max(B+0.01,...vals.map(v=>Math.max(v[0]||0,v[1]||0)))-B;\n  const every=vals.length>20?2:1;\n  const cols=vals.map((v,i)=>{\n    const h1=Math.round(Math.max(0,(v[0]||0)-B)/mx*H),h2=v[1]!=null?Math.round(Math.max(0,v[1]-B)/mx*H):0;\n    const tip=esc(labels[i])+": "+num(v[0],1)+(v[1]!=null?" / "+num(v[1],1):"");\n    return `<div class="bc" title="${tip}"><div class="bb" style="height:${H}px">`+\n      (v[1]!=null?`<i class="b2" style="height:${h2}px"></i>`:"")+\n      `<i class="b1${v[2]?" pt":""}${v[1]!=null?" in":""}" style="height:${h1}px"></i></div>`+\n      `<span>${i%every===0?esc(labels[i]):"&nbsp;"}</span></div>`;}).join("");\n  return `<div class="tw bars">${cols}</div>`;\n}\nfunction card(v,k,c){return `<div class="card ${c||""}"><div class="v">${v}</div><div class="k">${k}</div></div>`;}\n'

OCEANIA_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Oceania: tide windows and queues | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>.badge{display:inline-block;padding:4px 10px;border-radius:980px;font-size:12px;font-weight:600;white-space:nowrap}.b-open{background:#E8F8EE;color:#1E7F3C}.b-watch{background:#FFF4E0;color:#9A5B00}.b-closed{background:#FDE2E1;color:#8E1B1B}.mono{font-variant-numeric:tabular-nums}.sel{font:inherit;color:var(--ink);background:#FFFFFF;border:1px solid #D2D2D7;border-radius:8px;padding:5px 8px}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_lat" href="/latam" data-t="latam">Latin America</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Oceania: tide windows and queues</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro"></p>
<div class="tabs">
  <button class="btn" id="tab_td" onclick="setTab('td')" data-t="t_td">Queensland: tide windows</button>
  <button class="btn" id="tab_ck" onclick="setTab('ck')" data-t="t_ck">Cook Strait: ferry risk</button>
  <button class="btn" id="tab_cq" onclick="setTab('cq')" data-t="t_cq">Coal ship queues</button>
</div>
<div class="econ">
  <label><span data-t="daycost">Day cost (US$/day)</span> <input id="in_day" type="number" min="0" step="500"></label>
  <label id="lb_rule"><span data-t="move">Port and move</span> <select id="in_rule" class="sel" style="width:auto"></select></label>
  <label id="lb_draft"><span data-t="draft">Draft (m)</span> <select id="in_draft" class="sel" style="width:auto"></select></label>
</div>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
</div>
<script>
const T={
 en:{title:"Oceania: tide windows and queues",exp:"experimental",back:"Back to the platform",latam:"Latin America",loading:"Loading…",
  intro:"Where a ship's clock is set by water: the tide at Queensland's coal ports (known a year ahead, so a missed tide is a planning loss), the swell in Cook Strait, and the queues off the coal terminals. Set your own day cost.",
  t_td:"Queensland: tide windows",t_ck:"Cook Strait: ferry risk",t_cq:"Coal ship queues",daycost:"Day cost (US$/day)",move:"Port and move",draft:"Draft (m)",
  nyet:"Not published yet: the first run of the Oceania workflow makes it.",nreach:"Could not be read right now.",
  next:"next window opens",waitnow:"wait from now",okshare:"of the year this draft may move",meanw:"average wait for the tide, per call",meancost:"its cost at your day cost",
  bytide:"Deepest draft each high water allows (next 14 days)",drafts:"Every draft",dr:"Draft",need:"Tide needed",ok:"Time open",mw:"Average wait",cost:"Cost per call",nx:"Next opening (AEST)",
  wins:"Windows for this draft (AEST)",resid:"Recorded minus predicted sea level at {s}, {f} to {t}: 5 % of the time the sea was {p} m or more below the prediction. Add that margin when it matters.",
  cons:"Static rule, used only when the port's DUKC system is unavailable: the DUKC usually allows a deeper draft. Read this as a floor.",
  td_m:"Required tide = a × draft + b − design depth, held for the stated time (Maritime Safety Queensland port procedures). Design depths: the current Notices to Mariners rule; calm-water values, more in swell. Predicted tides at 10-minute steps from Maritime Safety Queensland open data.",
  ck_now:"Cook Strait now",ck_x:"threshold (calibrated)",ck_loo:"reported cancellation days caught, each left out",ck_fl:"days a year reach it",
  ck_days:"Next 10 days (NZ dates)",ck_ev:"Reported weather cancellations used for the threshold",date:"Date",maxhs:"Max wave height",src:"Source",
  open:"sailings likely",watch:"watch (within 0.3 m)",closed:"cancellations likely",
  ck_m:"Daily maximum significant wave height at the southern strait in the Copernicus Marine global wave model, against a threshold that 80 % of the reported cancellation days reached. Presence-only: there is no public log of every cancellation, so some flagged days are unreported cancellations and some are false alarms. Wind and the funnelling of local seas are not in the model.",
  cq_m:"Little's law: a queue of L ships kept for a month is L × days ship-days at anchor; value = ship-days × your day cost. Figures as published by the operators and reported with their source; not yet read automatically.",
  port:"Port",when:"When",q:"Queue (ships)",sd:"Ship-days",val:"Value at your day cost",ta:"Turnaround",note:"Note",
  amsa:"AMSA vessel tracking could check these counts, but its licence is non-commercial (CC BY-NC 3.0 AU): it is used only offline, for research, and never shown here."},
 tr:{title:"Okyanusya: gelgit pencereleri ve kuyruklar",exp:"deneysel",back:"Platforma dön",latam:"Latin Amerika",loading:"Yükleniyor…",
  intro:"Geminin saatini suyun belirlediği yerler: Queensland kömür limanlarında gelgit (bir yıl önceden bilinir, kaçırılan gelgit planlama kaybıdır), Cook Boğazı'nda dalga ve kömür terminalleri açığındaki kuyruklar. Günlük maliyetinizi girin.",
  t_td:"Queensland: gelgit pencereleri",t_ck:"Cook Boğazı: feribot riski",t_cq:"Kömür gemisi kuyrukları",daycost:"Günlük maliyet (US$/gün)",move:"Liman ve hareket",draft:"Draft (m)",
  nyet:"Henüz yayımlanmadı: Okyanusya iş akışının ilk çalışması üretecek.",nreach:"Şu an okunamadı.",
  next:"sonraki pencere açılıyor",waitnow:"şimdiden bekleme",okshare:"yılın bu draftla hareket edilebilen kısmı",meanw:"sefer başına ortalama gelgit beklemesi",meancost:"günlük maliyetinizle bedeli",
  bytide:"Her yüksek suyun izin verdiği en derin draft (önümüzdeki 14 gün)",drafts:"Tüm draftlar",dr:"Draft",need:"Gereken gelgit",ok:"Açık zaman",mw:"Ort. bekleme",cost:"Sefer başına bedel",nx:"Sonraki açılış (AEST)",
  wins:"Bu draft için pencereler (AEST)",resid:"{s} ölçülen eksi tahmin edilen deniz seviyesi, {f} – {t}: zamanın %5'inde deniz tahminden {p} m veya daha fazla aşağıdaydı. Önemli olduğunda bu payı ekleyin.",
  cons:"Statik kural; yalnızca limanın DUKC sistemi devre dışıyken kullanılır: DUKC genelde daha derin drafta izin verir. Bunu alt sınır olarak okuyun.",
  td_m:"Gereken gelgit = a × draft + b − tasarım derinliği, belirtilen süre boyunca (Maritime Safety Queensland liman prosedürleri). Tasarım derinlikleri: geçerli olan güncel Denizcilere Duyuru'dur; sakin su değerleri, dalgada daha fazlası istenir. Tahmini gelgit Maritime Safety Queensland açık verisinden, 10 dakikalık adımlarla.",
  ck_now:"Cook Boğazı şimdi",ck_x:"eşik (kalibre)",ck_loo:"bildirilen iptal günlerinden, her biri dışarıda bırakılarak yakalanan",ck_fl:"yılda eşiğe ulaşan gün",
  ck_days:"Önümüzdeki 10 gün (YZ tarihleri)",ck_ev:"Eşik için kullanılan, haberlere yansımış hava kaynaklı iptaller",date:"Tarih",maxhs:"En yüksek dalga",src:"Kaynak",
  open:"seferler olası",watch:"izle (0,3 m yakın)",closed:"iptal olası",
  ck_m:"Copernicus Marine küresel dalga modelinde boğazın güneyindeki günlük en yüksek belirgin dalga yüksekliği; eşik, bildirilen iptal günlerinin %80'inin ulaştığı değer. Yalnızca olumlu örnekler var: her iptalin kamuya açık kaydı yok, bu yüzden işaretlenen günlerin bir kısmı bildirilmemiş iptal, bir kısmı yanlış alarm. Rüzgâr ve yerel huni etkisi modelde yok.",
  cq_m:"Little yasası: bir ay boyunca L gemilik kuyruk, L × gün kadar demirde gemi-gün demektir; değer = gemi-gün × günlük maliyetiniz. Rakamlar işletmecilerin yayımladığı ve kaynağıyla haberleştirilen değerler; henüz otomatik okunmuyor.",
  port:"Liman",when:"Zaman",q:"Kuyruk (gemi)",sd:"Gemi-gün",val:"Günlük maliyetinizle değer",ta:"Dönüş süresi",note:"Not",
  amsa:"AMSA gemi takip verisi bu sayıları doğrulayabilir, ama lisansı ticari olmayan kullanım içindir (CC BY-NC 3.0 AU): yalnızca çevrimdışı, araştırma için kullanılır, burada asla gösterilmez."}};
let L=(new URLSearchParams(location.search).get("lang"))||((navigator.language||"").toLowerCase().startsWith("tr")?"tr":"en");
if(!T[L])L="en";
let TAB=(new URLSearchParams(location.search).get("tab"))||"td"; if(!["td","ck","cq"].includes(TAB))TAB="td";
let DATA=null;
const ST={day:15000,rule:null,draft:null};
try{Object.assign(ST,JSON.parse(localStorage.getItem("oceania_settings")||"{}"));}catch(e){}
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const loc=()=>L==="tr"?"tr-TR":"en-AU";
const num=(x,d)=>x==null||isNaN(x)?"–":Number(x).toLocaleString(loc(),{maximumFractionDigits:d==null?0:d});
const usd=x=>x==null||isNaN(x)?"–":(Math.abs(x)>=1e9?"$"+num(x/1e9,2)+" bn":Math.abs(x)>=1e6?"$"+num(x/1e6,1)+" M":Math.abs(x)>=1e4?"$"+num(x/1e3,0)+"k":"$"+num(x,0));
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
function aest(iso){if(!iso)return"–";const d=new Date(new Date(iso).getTime()+10*3600e3);const p=n=>String(n).padStart(2,"0");return p(d.getUTCDate())+"."+p(d.getUTCMonth()+1)+" "+p(d.getUTCHours())+":"+p(d.getUTCMinutes());}
<!--HELPERS-->
function missing(k){const e=DATA&&DATA.errors&&DATA.errors[k];return `<div class="warnbar" style="margin-top:20px">${e&&e!=="not_published_yet"?t("nreach"):t("nyet")}</div>`;}
function tides(){
  const D=DATA&&DATA.tides;if(!D||!D.rules||!D.rules.length)return missing("tides");
  const rs=D.rules;let r=rs.find(x=>x.id===ST.rule)||rs[0];ST.rule=r.id;
  const sel=document.getElementById("in_rule");sel.innerHTML=rs.map(x=>`<option value="${esc(x.id)}">${esc(x.port)} · ${esc(x.move)}</option>`).join("");sel.value=r.id;
  let d=r.drafts.find(x=>x.draft_m===ST.draft)||r.drafts[Math.min(2,r.drafts.length-1)];ST.draft=d.draft_m;
  const ds=document.getElementById("in_draft");ds.innerHTML=r.drafts.map(x=>`<option value="${x.draft_m}">${num(x.draft_m,1)}</option>`).join("");ds.value=d.draft_m;
  let h=`<p class="sub t" style="margin-top:14px">${esc(r.port)} · ${esc(r.move)} · ${esc(r.rule)}</p>`;
  if(r.conservative)h+=`<div class="warnbar">${t("cons")}</div>`;
  h+=`<div class="cards">`+card(aest(d.next_open),t("next"))+card(num(d.wait_now_h,1)+" h · "+usd((d.wait_now_h||0)/24*ST.day),t("waitnow"),d.wait_now_h>0?"a":"g")+
    card(num(d.share_of_time_ok*100)+"%",t("okshare"))+card(num(d.mean_wait_h,1)+" h",t("meanw"))+card(usd((d.mean_wait_h||0)/24*ST.day),t("meancost"),"a")+`</div>`;
  const tides=r.tides||[];
  h+=`<h2>${t("bytide")}</h2>`+bars(tides.map(x=>[x.max_draft_m,null,x.max_draft_m!=null&&x.max_draft_m<d.draft_m]),tides.map(x=>aest(x.t).slice(0,5)),{base:Math.floor(Math.min(d.draft_m,...tides.map(x=>x.max_draft_m||99))-1)});
  h+=`<p class="sub t" style="white-space:normal">${num(d.draft_m,1)} m: ${tides.filter(x=>x.max_draft_m>=d.draft_m).length} / ${tides.length} · grey = closed for this draft</p>`;
  h+=`<h2>${t("wins")}</h2><div class="foot" style="margin-top:8px;border:0;padding-top:0">`+((d.windows||[]).slice(0,14).map(w=>`<p class="mono">${aest(w[0])} → ${aest(w[1])}</p>`).join("")||"–")+`</div>`;
  h+=`<h2>${t("drafts")}</h2><div class="tw"><table><thead><tr><th>${t("dr")}</th><th>${t("need")}</th><th>${t("ok")}</th><th>${t("mw")}</th><th>${t("cost")}</th><th class="hide-s">${t("nx")}</th></tr></thead><tbody>`;
  r.drafts.forEach(x=>{h+=`<tr><td class="route">${num(x.draft_m,1)} m</td><td class="num">${num(x.tide_needed_m,2)} m</td><td class="num">${num(x.share_of_time_ok*100)}%</td><td class="num">${num(x.mean_wait_h,1)} h</td><td class="num">${usd((x.mean_wait_h||0)/24*ST.day)}</td><td class="num hide-s">${aest(x.next_open)}</td></tr>`;});
  h+=`</tbody></table></div>`;
  const stn=Object.values(D.stations||{}).find(s=>r.port.toLowerCase().includes(s.name.toLowerCase().split(" ")[0]))||null;
  if(stn&&stn.residuals){const q=stn.residuals;h+=`<p class="sub t" style="margin-top:10px;white-space:normal">${fill(t("resid"),{s:esc(stn.name),f:q.from.slice(0,10),t:q.to.slice(0,10),p:num(-q.p05_m,2)})}</p>`;}
  h+=`<div class="foot" style="margin-top:14px"><p>${t("td_m")}</p><p><a href="${esc(r.source)}" target="_blank" rel="noopener">${esc(r.port)}: Port Procedures and Information for Shipping (MSQ, CC BY 4.0)</a></p><p>${esc(D.notice)}</p>`+
    (D.sources||[]).map(s=>`<p>${esc(s.what)}: <a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.cite)}</a> (${esc(s.license||"")})</p>`).join("")+`</div>`;
  return h;
}
function cook(){
  const C=DATA&&DATA.cook;if(!C)return missing("cook");
  const o=C.outlook,c=C.calibration,lab=s=>s==="closed"?t("closed"):s==="watch"?t("watch"):t("open");
  let h=`<p class="sub t" style="margin-top:14px">${(C.issued_utc||"").slice(0,16).replace("T"," ")} UTC · ${(C.model||[]).join(", ")}</p><div class="cards">`+
    card(`<span class="badge b-${o.status_now}">${lab(o.status_now)}</span> <span class="t">${num(o.hs_now,1)} m</span>`,t("ck_now"))+
    card(num(c.x_m,2)+" m",t("ck_x"))+card(c.loo_caught+" / "+c.loo_n,t("ck_loo"))+card(num(c.flagged_days_per_year,1),t("ck_fl"))+`</div>`;
  h+=`<h2>${t("ck_days")}</h2><div class="strip" style="margin-top:10px">`+(o.days||[]).map(d=>`<span class="${d.status==="closed"?"p2":d.status==="watch"?"p1":"p0"}" title="${esc(d.date)}: max ${d.max_hs} m">${d.date.slice(8,10)}<b>${num(d.max_hs,1)}</b></span>`).join("")+`</div>`;
  h+=`<h2>${t("ck_ev")}</h2><div class="tw"><table><thead><tr><th>${t("date")}</th><th>${t("maxhs")}</th><th>${t("src")}</th></tr></thead><tbody>`;
  (c.events||[]).forEach(e=>{h+=`<tr><td class="route">${esc(e.date)}</td><td class="num">${num(e.max_hs_m,2)} m</td><td><a href="${esc(e.source)}" target="_blank" rel="noopener">${esc((e.source.split("/")[2]||"").replace("www.",""))}</a></td></tr>`;});
  h+=`</tbody></table></div><div class="foot" style="margin-top:14px"><p>${t("ck_m")}</p><p>${esc(C.attribution)}</p></div>`;
  return h;
}
function coal(){
  const Q=DATA&&DATA.coal;if(!Q)return missing("coal");
  let h=`<h2>${t("t_cq")}</h2><div class="tw"><table><thead><tr><th>${t("port")}</th><th>${t("when")}</th><th>${t("q")}</th><th>${t("sd")}</th><th>${t("val")}</th><th class="hide-s">${t("ta")}</th><th class="hide-s">${t("note")}</th></tr></thead><tbody>`;
  Q.rows.forEach(r=>{h+=`<tr><td class="route"><a href="${esc(r.source)}" target="_blank" rel="noopener">${esc(r.port)}</a></td><td class="num">${esc(r.when)}</td><td class="num">${num(r.queue_ships)}</td><td class="num">${num(r.ship_days)}</td><td class="num">${usd(r.ship_days*ST.day)}</td><td class="num hide-s">${r.turnaround_days==null?"–":num(r.turnaround_days,2)+" d"}</td><td class="t hide-s" style="white-space:normal">${esc(r.note)}</td></tr>`;});
  h+=`</tbody></table></div><div class="foot" style="margin-top:14px"><p>${t("cq_m")}</p><p>${t("amsa")}</p></div>`;
  return h;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  ["td","ck","cq"].forEach(x=>document.getElementById("tab_"+x).classList.toggle("on",TAB===x));
  document.getElementById("nav_lat").href="/latam?lang="+L;
  document.getElementById("lb_rule").style.display=TAB==="td"?"":"none";
  document.getElementById("lb_draft").style.display=TAB==="td"?"":"none";
  document.getElementById("in_day").value=ST.day;
  if(DATA)document.getElementById("out").innerHTML=TAB==="td"?tides():TAB==="ck"?cook():coal();
}
function save(){try{localStorage.setItem("oceania_settings",JSON.stringify(ST));}catch(e){}}
function setLang(l){L=l;render();}
function setTab(x){TAB=x;try{history.replaceState(null,"","?tab="+x+"&lang="+L);}catch(e){}render();}
document.getElementById("in_day").addEventListener("change",e=>{const v=parseFloat(e.target.value);if(v>=0){ST.day=v;save();render();}});
document.getElementById("in_rule").addEventListener("change",e=>{ST.rule=e.target.value;ST.draft=null;save();render();});
document.getElementById("in_draft").addEventListener("change",e=>{ST.draft=parseFloat(e.target.value);save();render();});
async function load(){try{const r=await fetch("/api/oceania");DATA=await r.json();}catch(e){DATA={errors:{tides:"x",cook:"x",coal:"x"}};}render();}
render();load();setInterval(load,30*60*1000);
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS).replace("<!--HELPERS-->", _HELPERS)

DECISIONS_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Decisions under uncertainty | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>.sel{font:inherit;color:var(--ink);background:#FFFFFF;border:1px solid #D2D2D7;border-radius:8px;padding:5px 8px;width:auto;min-width:230px}
.dstrip{display:grid;grid-template-columns:repeat(auto-fill,minmax(84px,1fr));gap:6px;margin-top:12px}
.dbox{border-radius:12px;padding:8px;text-align:center;font-variant-numeric:tabular-nums}
.dbox .p{font-size:20px;font-weight:700}.dbox .d{font-size:11px;color:var(--mute)}.dbox .a{font-size:11px;font-weight:600;margin-top:2px}
.go{background:#E8F8EE;color:#14532D}.act{background:#FDE2E1;color:#8E1B1B}
.code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;background:var(--panel);border-radius:12px;padding:12px;white-space:pre-wrap;word-break:break-all;margin-top:8px;max-height:320px;overflow:auto}
.sl{width:100%;border-collapse:collapse;font-size:13px;min-width:620px}.sl th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:0.03em;color:var(--mute);font-weight:600;padding:9px 10px;border-bottom:1px solid var(--line)}
.sl td{padding:9px 10px;border-bottom:1px solid var(--line2);vertical-align:top}.sl tr:last-child td{border-bottom:none}.sl .h{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}.sl .nw{white-space:nowrap}
.leg{display:flex;gap:16px;font-size:12px;color:var(--mute);margin-top:6px;flex-wrap:wrap}.leg i{display:inline-block;width:14px;height:3px;vertical-align:middle;margin-right:6px}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <button class="btn" id="l_es" onclick="setLang('es')">ES</button>
    <a class="btn" id="nav_chl" href="/chile" data-t="chile">Chile port risk</a>
    <a class="btn" id="nav_oce" href="/oceania" data-t="oce">Oceania</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Decisions under uncertainty</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro"></p>
<div class="econ">
  <label><span data-t="loc">Place</span> <select id="in_loc" class="sel"></select></label>
  <label><span data-t="c">Cost of acting C (US$)</span> <input id="in_c" type="number" min="0" step="1000"></label>
  <label><span data-t="l">Loss if caught L (US$)</span> <input id="in_l" type="number" min="1" step="1000"></label>
  <span class="t" id="clr" style="align-self:center"></span>
</div>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div id="seal"></div>
<div class="foot" id="foot"></div>
</div>
<script>
const T={
 en:{title:"Decisions under uncertainty",exp:"experimental",back:"Back to the platform",chile:"Chile port risk",oce:"Oceania",loading:"Loading…",
  intro:"A single forecast says open or closed. ECMWF runs its wave forecast 50 times; the share of runs that reach a place's threshold is a probability. Act (wait, delay, avoid) when that probability is at least your cost/loss ratio C/L: that is the best rule for anyone who knows C and L.",
  loc:"Place",c:"Cost of acting C (US$)",l:"Loss if caught L (US$)",clr:"your threshold C/L = {r}",
  nyet:"Not published yet: the first run of the ensemble workflow makes it.",nreach:"Could not be read right now.",
  req:"earliest time we would request (REQ)",none:"none in the next 10 days",avoid:"days to avoid at your C/L",run:"ensemble run",k:"scale to Copernicus",
  days:"Next 10 days: chance of {e}",port_closed:"a port closure",sailings_cancelled:"cancelled sailings",
  go:"go",act:"act",single:"single forecast: yes",
  tbl_d:"Day",tbl_p:"Chance",tbl_hs:"Max wave height, median / 90 %",tbl_s:"Single forecast",tbl_a:"Your decision",yes:"reaches X",no:"below X",
  ver:"Does it pay? Relative economic value",ver_n:"{n} forecast days checked, {e} with the event, from {r} archived runs.",
  ver_wait:"Still warming up: each day's forecast is checked once the day is over, against the Copernicus analysis. Values appear after the first days and become meaningful after a few weeks.",
  ver_note:"0 = no better than always or never acting on climatology, 1 = a perfect forecast. Truth here is the analysis reaching X (a model world), not a reported closure.",
  ens:"Acting on the 50-run probability",sgl:"Acting on the single forecast",you:"your C/L",
  erp:"The same decision in the port-call time language (DCSA ERP)",erp_t:"EST: our estimate with its probability. REQ: the time we would request for your C/L. ACT: what the analysis later showed.",
  sheltered:"Sheltered port: its threshold is less certain."},
 tr:{title:"Belirsizlik altında karar",exp:"deneysel",back:"Platforma dön",chile:"Şili liman riski",oce:"Okyanusya",loading:"Yükleniyor…",
  intro:"Tek bir tahmin açık ya da kapalı der. ECMWF dalga tahminini 50 kez çalıştırır; bir yerin eşiğine ulaşan çalıştırmaların payı bir olasılıktır. Bu olasılık maliyet/kayıp oranınıza (C/L) eşit ya da büyükse harekete geçin (bekleyin, erteleyin, kaçının): C'yi ve L'yi bilen herkes için en iyi kural budur.",
  loc:"Yer",c:"Harekete geçme maliyeti C (US$)",l:"Yakalanırsa kayıp L (US$)",clr:"eşiğiniz C/L = {r}",
  nyet:"Henüz yayımlanmadı: topluluk iş akışının ilk çalışması üretecek.",nreach:"Şu an okunamadı.",
  req:"talep edeceğimiz en erken zaman (REQ)",none:"önümüzdeki 10 günde yok",avoid:"C/L'nize göre kaçınılacak gün",run:"topluluk çalışması",k:"Copernicus ölçeğine çarpan",
  days:"Önümüzdeki 10 gün: {e} olasılığı",port_closed:"liman kapanması",sailings_cancelled:"sefer iptali",
  go:"git",act:"bekle",single:"tek tahmin: evet",
  tbl_d:"Gün",tbl_p:"Olasılık",tbl_hs:"En yüksek dalga, medyan / %90",tbl_s:"Tek tahmin",tbl_a:"Kararınız",yes:"X'e ulaşıyor",no:"X'in altında",
  ver:"Kazandırıyor mu? Göreli ekonomik değer",ver_n:"{r} arşivlenmiş çalışmadan {n} tahmin günü kontrol edildi, {e} günde olay var.",
  ver_wait:"Henüz ısınıyor: her günün tahmini, gün bitince Copernicus analiziyle kontrol edilir. Değerler ilk günlerden sonra görünür, birkaç hafta sonra anlam kazanır.",
  ver_note:"0 = iklim ortalamasına göre hep ya da hiç harekete geçmekten iyi değil, 1 = kusursuz tahmin. Buradaki gerçek, analizin X'e ulaşmasıdır (model dünyası), bildirilmiş bir kapanma değil.",
  ens:"50 çalıştırmalık olasılığa göre davranmak",sgl:"Tek tahmine göre davranmak",you:"sizin C/L",
  erp:"Aynı karar liman çağrısı zaman dilinde (DCSA ERP)",erp_t:"EST: olasılığıyla birlikte bizim tahminimiz. REQ: C/L'niz için talep edeceğimiz zaman. ACT: analizin sonradan gösterdiği.",
  sheltered:"Korunaklı liman: eşiği daha belirsiz."},
 es:{title:"Decisiones bajo incertidumbre",exp:"experimental",back:"Volver a la plataforma",chile:"Riesgo puertos Chile",oce:"Oceanía",loading:"Cargando…",
  intro:"Un solo pronóstico dice abierto o cerrado. ECMWF corre su pronóstico de oleaje 50 veces; la fracción de corridas que alcanza el umbral de un lugar es una probabilidad. Actúe (espere, posponga, evite) cuando esa probabilidad sea al menos su razón costo/pérdida C/L: es la mejor regla para quien conoce C y L.",
  loc:"Lugar",c:"Costo de actuar C (US$)",l:"Pérdida si le toca L (US$)",clr:"su umbral C/L = {r}",
  nyet:"Aún no publicado: lo genera la primera corrida del flujo de ensamble.",nreach:"No se pudo leer ahora.",
  req:"hora más temprana que pediríamos (REQ)",none:"ninguna en los próximos 10 días",avoid:"días a evitar con su C/L",run:"corrida del ensamble",k:"escala a Copernicus",
  days:"Próximos 10 días: probabilidad de {e}",port_closed:"cierre de puerto",sailings_cancelled:"zarpes cancelados",
  go:"ir",act:"esperar",single:"pronóstico único: sí",
  tbl_d:"Día",tbl_p:"Probabilidad",tbl_hs:"Ola máxima, mediana / 90 %",tbl_s:"Pronóstico único",tbl_a:"Su decisión",yes:"alcanza X",no:"bajo X",
  ver:"¿Rinde? Valor económico relativo",ver_n:"{n} días de pronóstico verificados, {e} con el evento, de {r} corridas archivadas.",
  ver_wait:"Aún calentando: el pronóstico de cada día se verifica al terminar el día, contra el análisis de Copernicus. Los valores aparecen tras los primeros días y cobran sentido en unas semanas.",
  ver_note:"0 = no mejor que actuar siempre o nunca según la climatología, 1 = pronóstico perfecto. La verdad aquí es el análisis alcanzando X (un mundo modelo), no un cierre informado.",
  ens:"Actuar según la probabilidad de 50 corridas",sgl:"Actuar según el pronóstico único",you:"su C/L",
  erp:"La misma decisión en el lenguaje de tiempos de escala (DCSA ERP)",erp_t:"EST: nuestra estimación con su probabilidad. REQ: la hora que pediríamos para su C/L. ACT: lo que mostró después el análisis.",
  sheltered:"Puerto abrigado: su umbral es menos seguro."}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2)) in {tr:1,es:1}?(navigator.language||"").toLowerCase().slice(0,2):"en");
if(!T[L])L="en";
let DATA=null;
const ST={loc:(new URLSearchParams(location.search).get("loc"))||null,c:15000,l:45000};
try{const s=JSON.parse(localStorage.getItem("decisions_settings")||"{}");if(s.c!=null)ST.c=s.c;if(s.l!=null)ST.l=s.l;if(!ST.loc&&s.loc)ST.loc=s.loc;}catch(e){}
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const loc=()=>L==="en"?"en-US":L==="tr"?"tr-TR":"es-CL";
const num=(x,d)=>x==null||isNaN(x)?"–":Number(x).toLocaleString(loc(),{maximumFractionDigits:d==null?0:d});
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
function card(v,k,c){return `<div class="card ${c||""}"><div class="v">${v}</div><div class="k">${k}</div></div>`;}
function cl(){return Math.min(0.99,Math.max(0.01,ST.c/Math.max(1,ST.l)));}
function fmtT(iso){if(!iso)return"–";return iso.slice(5,10).replace("-",".")+" "+iso.slice(11,16)+" UTC";}
function reqTime(Lc,p){const now=Date.now();for(const s of Lc.slots){const t0=new Date(s.t).getTime();if(t0+6*3600e3<=now)continue;if(s.p<p)return new Date(Math.max(t0,now)).toISOString().slice(0,16)+"Z";}return null;}
function revChart(g,grid,p){
  const W=640,H=220,pad=34,y0=-0.5,y1=1;const X=i=>pad+(W-2*pad)*(grid[i]-0.05)/0.9,Y=v=>H-pad-(H-2*pad)*(Math.max(y0,Math.min(y1,v))-y0)/(y1-y0);
  const line=(arr,col)=>{let d="";arr.forEach((v,i)=>{if(v==null)return;d+=(d?"L":"M")+X(i).toFixed(1)+" "+Y(v).toFixed(1);});return `<path d="${d}" fill="none" stroke="${col}" stroke-width="2"/>`;};
  let ax=`<line x1="${pad}" y1="${Y(0)}" x2="${W-pad}" y2="${Y(0)}" stroke="#D2D2D7"/><line x1="${pad}" y1="${Y(1)}" x2="${W-pad}" y2="${Y(1)}" stroke="#EFEFEF"/>`;
  ax+=`<text x="4" y="${Y(1)+4}" font-size="11" fill="#6E6E73">1</text><text x="4" y="${Y(0)+4}" font-size="11" fill="#6E6E73">0</text>`;
  [0.1,0.3,0.5,0.7,0.9].forEach(v=>{const x=pad+(W-2*pad)*(v-0.05)/0.9;ax+=`<text x="${x}" y="${H-10}" font-size="11" fill="#6E6E73" text-anchor="middle">${v}</text>`;});
  const xp=pad+(W-2*pad)*(Math.min(0.95,Math.max(0.05,p))-0.05)/0.9;
  ax+=`<line x1="${xp}" y1="${pad-10}" x2="${xp}" y2="${H-pad}" stroke="#9A5B00" stroke-dasharray="4 4"/><text x="${xp+4}" y="${pad-2}" font-size="11" fill="#9A5B00">${t("you")}</text>`;
  return `<div class="tw" style="padding:8px"><svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}">${ax}${line(g.rev_single,"#C7C7CC")}${line(g.rev_ensemble,"#1F5FA8")}</svg></div>
   <div class="leg"><span><i style="background:#1F5FA8"></i>${t("ens")}</span><span><i style="background:#C7C7CC"></i>${t("sgl")}</span><span>x: C/L · y: REV</span></div>`;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr","es"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_chl").href="/chile?lang="+L;document.getElementById("nav_oce").href="/oceania?lang="+(L==="tr"?"tr":"en");
  document.getElementById("in_c").value=ST.c;document.getElementById("in_l").value=ST.l;
  const p=cl();document.getElementById("clr").textContent=fill(t("clr"),{r:num(p,2)});
  const D=DATA&&DATA.latest;const out=document.getElementById("out");
  if(!D||!D.locations){if(DATA)out.innerHTML=`<div class="warnbar" style="margin-top:20px">${DATA.errors&&DATA.errors.latest&&DATA.errors.latest!=="not_published_yet"?t("nreach"):t("nyet")}</div>`;return;}
  const ids=Object.keys(D.locations);if(!ST.loc||!D.locations[ST.loc])ST.loc=ids[0];
  const sel=document.getElementById("in_loc");sel.innerHTML=ids.map(i=>`<option value="${esc(i)}">${esc(D.locations[i].region)} · ${esc(D.locations[i].name)}</option>`).join("");sel.value=ST.loc;
  const Lc=D.locations[ST.loc];const rq=reqTime(Lc,p);const avoid=Lc.days.filter(d=>d.lead>=0&&d.p>=p);
  let h=`<div class="cards">`+card(rq?fmtT(rq):t("none"),t("req"),rq?"g":"a")+card(String(avoid.length),t("avoid"),avoid.length?"a":"g")+
    card(esc((D.ens_run||"").replace("T"," ").replace(":00Z","z")),t("run"))+card(num(Lc.scale_k,2)+" · X "+num(Lc.x_m,2)+" m",t("k"))+`</div>`;
  if(Lc.sheltered)h+=`<p class="note" style="margin-top:8px">${t("sheltered")}</p>`;
  h+=`<h2>${fill(t("days"),{e:t(Lc.event)})}</h2><div class="dstrip">`+Lc.days.filter(d=>d.lead>=0).slice(0,11).map(d=>{const a=d.p>=p;return `<div class="dbox ${a?"act":"go"}"><div class="d">${esc(d.date.slice(5).replace("-","."))}</div><div class="p">${num(d.p*100)}%</div><div class="a">${a?t("act"):t("go")}${d.det?" ★":""}</div></div>`;}).join("")+`</div>`;
  h+=`<p class="sub t" style="margin-top:6px">★ ${t("single")}</p>`;
  h+=`<div class="tw"><table><thead><tr><th>${t("tbl_d")}</th><th>${t("tbl_p")}</th><th class="hide-s">${t("tbl_hs")}</th><th>${t("tbl_s")}</th><th>${t("tbl_a")}</th></tr></thead><tbody>`;
  Lc.days.filter(d=>d.lead>=0).forEach(d=>{h+=`<tr><td class="route">${esc(d.date)}</td><td class="num">${num(d.p*100)}%</td><td class="num hide-s">${num(d.hs_max_p50,1)} / ${num(d.hs_max_p90,1)} m</td><td class="num">${d.det==null?"–":d.det?t("yes"):t("no")}</td><td class="num">${d.p>=p?t("act"):t("go")}</td></tr>`;});
  h+=`</tbody></table></div>`;
  const V=DATA.verification;h+=`<h2>${t("ver")}</h2>`;
  if(!V||!V.cases){h+=`<p class="sub" style="white-space:normal">${t("ver_wait")}</p>`;}
  else{h+=`<p class="sub t" style="white-space:normal">${fill(t("ver_n"),{n:V.cases,e:V.events,r:V.archive_runs})}</p>`;const g=V.groups&&(V.groups.all||Object.values(V.groups)[0]);if(g)h+=revChart(g,V.cl_grid,p);h+=`<p class="sub t" style="white-space:normal">${t("ver_note")}</p>`;}
  const q=`/api/time-events?loc=${encodeURIComponent(ST.loc)}&cl=${p.toFixed(2)}`;
  h+=`<h2>${t("erp")}</h2><p class="sub t" style="white-space:normal">${t("erp_t")}</p><p class="t"><a href="${q}" target="_blank" rel="noopener">${esc(q)}</a></p><div class="code" id="erp_s">…</div>`;
  out.innerHTML=h;
  fetch(q).then(r=>r.json()).then(j=>{const ev=(j.events||[]);const req=ev.find(e=>e.eventClassifierCode==="REQ");const est=ev.find(e=>e.eventClassifierCode==="EST");
    document.getElementById("erp_s").textContent=JSON.stringify([req,est].filter(Boolean),null,1);}).catch(()=>{document.getElementById("erp_s").textContent="–";});
  document.getElementById("foot").innerHTML=`<p>${esc(D.attribution||"")}. Method: ${esc(D.method&&D.method.probability)}; ${esc(D.method&&D.method.scale)}. Cost-loss model: Thompson (1952), Murphy (1977); relative economic value: Richardson (2000). Time language: DCSA Port Call Standard 2.0 and IMO FAL.5/Circ.52 (ERP pattern).</p>`;
}
function save(){try{localStorage.setItem("decisions_settings",JSON.stringify(ST));}catch(e){}}
const TS={
 en:{h:"Sealed record",intro:"Every forecast and record on this site is fingerprinted with SHA-256 as soon as a new version appears. The fingerprints of one run are batched, each batch names the fingerprint of the one before, and each is stamped with OpenTimestamps, which anchors it in the Bitcoin blockchain within hours. So anyone can check that a forecast was not changed after the fact. Only the fingerprints are sent to the timestamp calendars. The record starts on {d}; versions before that are not sealed after the fact.",
  v:"versions sealed",b:"batches",btc:"anchored in Bitcoin",pend:"waiting for Bitcoin",lag:"median time from publication to seal",
  src:"What",kind:"Kind",n:"Versions",last:"Newest version",when:"made → sealed",fp:"SHA-256",links:"Check it",
  forecast:"forecast",record:"record",check:"check",file:"file",batch:"batch",proof:"proof",
  how:"To check a version yourself: the first command gives the version's SHA-256, the second a batch's (which the next batch names as prev), the third checks the Bitcoin proof",nyet:"The first seal has not been published yet.",nreach:"The sealed record could not be read right now.",h_:"h"},
 tr:{h:"Mühürlü kayıt",intro:"Bu sitedeki her tahmin ve kayıt, yeni bir sürümü çıkar çıkmaz SHA-256 ile parmak izi alınarak mühürleniyor. Bir çalışmanın parmak izleri bir pakette toplanıyor, her paket bir öncekinin parmak izini taşıyor ve her biri OpenTimestamps ile damgalanıyor; damga birkaç saat içinde Bitcoin blok zincirine bağlanıyor. Böylece herkes bir tahminin sonradan değiştirilmediğini kontrol edebiliyor. Zaman damgası sunucularına yalnızca parmak izleri gidiyor. Kayıt {d} tarihinde başlıyor; ondan önceki sürümler sonradan mühürlenmiyor.",
  v:"mühürlenen sürüm",b:"paket",btc:"Bitcoin'e bağlandı",pend:"Bitcoin bekleniyor",lag:"yayımlanmadan mühre ortanca süre",
  src:"Ne",kind:"Tür",n:"Sürüm",last:"En yeni sürüm",when:"üretildi → mühürlendi",fp:"SHA-256",links:"Kontrol et",
  forecast:"tahmin",record:"kayıt",check:"denetim",file:"dosya",batch:"paket",proof:"kanıt",
  how:"Bir sürümü kendiniz kontrol etmek için: ilk komut sürümün SHA-256'sını, ikincisi paketinkini (bir sonraki paket bunu prev olarak taşır) verir, üçüncüsü Bitcoin kanıtını doğrular",nyet:"İlk mühür henüz yayımlanmadı.",nreach:"Mühürlü kayıt şu an okunamadı.",h_:"sa"},
 es:{h:"Registro sellado",intro:"Cada pronóstico y registro de este sitio recibe una huella SHA-256 en cuanto aparece una nueva versión. Las huellas de cada ejecución forman un lote, cada lote nombra la huella del anterior y cada uno se sella con OpenTimestamps, que lo ancla en la cadena de bloques de Bitcoin en pocas horas. Así cualquiera puede comprobar que un pronóstico no se cambió después. Solo las huellas se envían a los calendarios de sellado. El registro empieza el {d}; las versiones anteriores no se sellan a posteriori.",
  v:"versiones selladas",b:"lotes",btc:"anclados en Bitcoin",pend:"esperando a Bitcoin",lag:"tiempo mediano de publicación a sello",
  src:"Qué",kind:"Tipo",n:"Versiones",last:"Versión más reciente",when:"hecha → sellada",fp:"SHA-256",links:"Compruébelo",
  forecast:"pronóstico",record:"registro",check:"control",file:"archivo",batch:"lote",proof:"prueba",
  how:"Para comprobar una versión usted mismo: el primer comando da el SHA-256 de la versión, el segundo el del lote (que el lote siguiente nombra como prev), el tercero comprueba la prueba de Bitcoin",nyet:"El primer sello aún no se ha publicado.",nreach:"El registro sellado no se pudo leer ahora.",h_:"h"}};
let SEAL=null;
const ts=k=>(TS[L]&&TS[L][k])||TS.en[k]||k;
const sesc=x=>String(x==null?"":x).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function renderSeal(){
  const el=document.getElementById("seal");if(!el)return;
  if(!SEAL){el.innerHTML="";return;}
  const I=SEAL.index;
  if(!I){el.innerHTML=`<h2>${ts("h")}</h2><p class="sub">${SEAL.error&&SEAL.error!=="not_published_yet"?ts("nreach"):ts("nyet")}</p>`;return;}
  const c=I.counts||{},lag=(I.lag_h||{}).median;const repo=SEAL.repo,raw=SEAL.raw;
  let h=`<h2>${ts("h")}</h2><p class="sub" style="white-space:normal">${sesc(ts("intro").replace("{d}",(I.started_utc||"").slice(0,10)))}</p>`;
  h+=`<div class="cards">`+[[c.versions,ts("v")],[c.batches,ts("b")],[c.bitcoin,ts("btc")],[c.pending,ts("pend")],[lag==null?"—":lag+" "+ts("h_"),ts("lag")]].map(x=>`<div class="card"><div class="v">${sesc(x[0]==null?"—":x[0])}</div><div class="k">${x[1]}</div></div>`).join("")+`</div>`;
  const S=I.sources||{};const B={};(I.batches||[]).forEach(b=>B[b.path]=b);
  h+=`<div style="overflow-x:auto;margin-top:12px;border-radius:16px;background:var(--panel)"><table class="sl"><tr><th>${ts("src")}</th><th>${ts("kind")}</th><th>${ts("n")}</th><th>${ts("when")}</th><th>${ts("fp")}</th><th>${ts("links")}</th></tr>`;
  (I.order||Object.keys(S)).filter(id=>S[id]).forEach(id=>{const s=S[id],l=s.last||{};const b=B[l.batch]||{};
    h+=`<tr><td>${sesc((L==="tr"&&s.label_tr)||s.label||id)}</td><td>${ts(s.kind)}</td><td>${sesc(s.versions||0)}</td><td class="h nw">${sesc((l.commit_utc||"").replace("T"," ").replace("Z",""))}<br>${sesc((l.sealed_utc||"").replace("T"," ").replace("Z",""))}</td><td class="h" title="${sesc(l.sha256)}">${sesc((l.sha256||"").slice(0,16))}…</td><td>`+
      (l.commit?`<a href="${repo}/blob/${sesc(l.commit)}/${sesc(s.path)}" target="_blank" rel="noopener">${ts("file")}</a> · <a href="${raw}/seal-data/${sesc(l.batch)}" target="_blank" rel="noopener">${ts("batch")}</a> · <a href="${raw}/seal-data/${sesc(l.batch)}.ots">${ts("proof")}</a>${b.ots==="complete"?" ✓":""}`:"—")+`</td></tr>`;});
  h+=`</table></div><p class="sub" style="margin-top:12px">${ts("how")}:</p><div class="code">${(I.verify||[]).map(sesc).join("\n")}</div>`;
  el.innerHTML=h;
}
async function loadSeal(){try{const r=await fetch("/api/seals");SEAL=await r.json();}catch(e){SEAL={index:null,error:"x"};}renderSeal();}
function setLang(l){L=l;render();renderSeal();}
document.getElementById("in_loc").addEventListener("change",e=>{ST.loc=e.target.value;save();render();});
document.getElementById("in_c").addEventListener("change",e=>{const v=parseFloat(e.target.value);if(v>=0){ST.c=v;save();render();}});
document.getElementById("in_l").addEventListener("change",e=>{const v=parseFloat(e.target.value);if(v>0){ST.l=v;save();render();}});
async function load(){try{const r=await fetch("/api/decisions");DATA=await r.json();}catch(e){DATA={errors:{latest:"x"}};}render();}
render();load();loadSeal();setInterval(load,30*60*1000);
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS)


ONTOLOGY_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Ontology tests | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>.cq{border-radius:16px;background:var(--panel);padding:14px 16px;margin-top:10px}
.cq .top{display:flex;gap:10px;align-items:flex-start}
.cq .id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;font-weight:700;background:#FFFFFF;border-radius:8px;padding:3px 7px;flex:0 0 auto}
.cq .qq{flex:1 1 auto;font-size:14px;font-weight:600;line-height:1.4}
.pill{flex:0 0 auto;font-size:11px;font-weight:700;padding:3px 10px;border-radius:980px;text-transform:uppercase;letter-spacing:0.03em}
.s-pass{background:#E8F8EE;color:#14532D}.s-weak{background:#FFF4E0;color:#9A5B00}.s-fail{background:#FDE2E1;color:#8E1B1B}
.s-gap{background:#E8EEF7;color:#1F4F8A}.s-error{background:#EFEFEF;color:#6E6E73}
.cq .ans{font-size:13px;margin-top:8px;line-height:1.5}
.cq details{margin-top:6px;font-size:12px;color:var(--mute)}
.cq details ul{list-style:none;padding:0}.cq details li{margin:3px 0 0 4px}.cq .ok{color:var(--green)}.cq .no{color:#8E1B1B}
.cq .ax{font-size:11px;color:var(--mute);margin-left:4px}
.xwrap{overflow-x:auto;margin-top:10px;border-radius:16px;background:var(--panel)}
table.xw{width:100%;border-collapse:collapse;font-size:13px;min-width:640px}
table.xw th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:0.03em;color:var(--mute);font-weight:600;padding:10px 12px;border-bottom:1px solid var(--line)}
table.xw td{padding:10px 12px;border-bottom:1px solid var(--line2);vertical-align:top;line-height:1.45}
table.xw tr:last-child td{border-bottom:none}
table.xw .mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;font-weight:700;white-space:nowrap}
table.xw .pill{white-space:nowrap}
.m-exactMatch{background:#E8F8EE;color:#14532D}.m-closeMatch{background:#E8EEF7;color:#1F4F8A}
.m-relatedMatch{background:#FFF4E0;color:#9A5B00}.m-none{background:#EFEFEF;color:#6E6E73}
.xsrc{font-size:12px;color:var(--mute);margin-top:10px;line-height:1.6}.xsrc a{color:inherit}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_bul" href="/bulletin" data-t="bul">Departure bulletin</a>
    <a class="btn" id="nav_dec" href="/decisions" data-t="dec">Decisions</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Ontology tests</span><span class="exp" data-t="exp">daily, live</span></h1>
<p class="sub" data-t="intro" style="white-space:normal"></p>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div id="xw"></div>
<div class="foot" id="foot"></div>
</div>
<script>
const T={
 en:{title:"Ontology tests",exp:"daily, live",back:"Back to the platform",bul:"Departure bulletin",dec:"Decisions",loading:"Loading…",
  intro:"Tirion exists to answer one question: when, and at what cost? Ontology engineering (Gruninger and Fox, 1995) scopes an ontology by the questions it must answer and validates it by answering them. Every day the site asks itself the questions below on its own live API and checks every answer, for the two seas in focus, plus axioms any correct answer must obey.",
  pass:"pass",weak:"weak",fail:"fail",gap:"gap",error:"error",
  k_pass:"answered, every check holds",k_weak:"answered, thin evidence",k_fail:"wrong or inconsistent",k_gap:"no object yet (planned)",
  answered:"{a} of the {b} questions the ontology can already ask are answered",
  black_sea:"Black Sea",baltic:"Baltic Sea",core:"Axioms for every answer",axiom:"axiom",checks:"Checks",
  nyet:"Not published yet: the first run of the ontology workflow makes it.",nreach:"Could not be read right now.",
  run:"Run {t} against the live site, {s} s.",
  stale:"The last check ran {h} hours ago: the daily run is late, so these answers may be out of date.",late:"daily check late",
  x_kinds:"Kinds of time",x_events:"Events",x_tirion:"Tirion / DCSA",x_acdm:"Airport CDM",x_match:"How close",x_note:"Note",x_src:"Sources",x_rev:"Reviewed {d}. Checked every day by axiom T11.",x_none:"—"},
 tr:{title:"Ontoloji testleri",exp:"her gün, canlı",back:"Platforma dön",bul:"Kalkış bülteni",dec:"Kararlar",loading:"Yükleniyor…",
  intro:"Tirion tek bir soruyu cevaplamak için var: ne zaman, ve bedeli ne? Ontoloji mühendisliği (Gruninger ve Fox, 1995) bir ontolojinin kapsamını cevaplaması gereken sorularla belirler ve onu bu soruları cevaplayarak doğrular. Site her gün aşağıdaki soruları kendi canlı API'sine sorar ve her cevabı kontrol eder: odaktaki iki deniz için, artı her doğru cevabın uyması gereken aksiyomlar.",
  pass:"geçti",weak:"zayıf",fail:"kaldı",gap:"boşluk",error:"hata",
  k_pass:"cevaplandı, tüm kontroller tutuyor",k_weak:"cevaplandı, kanıt ince",k_fail:"yanlış ya da tutarsız",k_gap:"henüz nesne yok (planlandı)",
  answered:"Ontolojinin şu an sorabildiği {b} sorudan {a} tanesi cevaplanıyor",
  black_sea:"Karadeniz",baltic:"Baltık Denizi",core:"Her cevap için aksiyomlar",axiom:"aksiyom",checks:"Kontroller",
  nyet:"Henüz yayımlanmadı: ontoloji iş akışının ilk çalışması üretecek.",nreach:"Şu an okunamadı.",
  run:"{t} tarihinde canlı siteye karşı çalıştı, {s} sn.",
  stale:"Son kontrol {h} saat önce çalıştı: günlük koşu gecikti, bu cevaplar güncel olmayabilir.",late:"günlük kontrol gecikti",
  x_kinds:"Zaman türleri",x_events:"Olaylar",x_tirion:"Tirion / DCSA",x_acdm:"Havalimanı CDM",x_match:"Ne kadar yakın",x_note:"Not",x_src:"Kaynaklar",x_rev:"Gözden geçirildi: {d}. Her gün T11 aksiyomuyla denetleniyor.",x_none:"—"}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2))==="tr"?"tr":"en");
if(!T[L])L="en";
let DATA=null,XW=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
function card(v,k,c){return `<div class="card ${c||""}"><div class="v">${v}</div><div class="k">${k}</div></div>`;}
function renderXW(){
  const el=document.getElementById("xw");if(!XW||!XW.classifiers){el.innerHTML="";return;}
  const lv=XW.match_levels||{};const lvl=m=>`<span class="pill m-${esc(m)}">${esc((lv[m]&&(lv[m][L]||lv[m].en))||m)}</span>`;
  const nt=r=>esc((r.note&&(r.note[L]||r.note.en))||"");
  const tir=r=>r.tirion?`<span class="mono">${esc(r.tirion)}</span>${r.dcsa_word?` <span style="color:var(--mute)">${esc(r.dcsa_word)}</span>`:""}`:t("x_none");
  const head=`<tr><th>${t("x_tirion")}</th><th>${t("x_acdm")}</th><th>${t("x_match")}</th><th>${t("x_note")}</th></tr>`;
  let h=`<h2>${esc((XW.title&&(XW.title[L]||XW.title.en))||"")}</h2><p class="sub" style="white-space:normal">${esc((XW.intro&&(XW.intro[L]||XW.intro.en))||"")}</p>`;
  h+=`<h3 style="margin-top:18px;font-size:15px">${t("x_kinds")}</h3><div class="xwrap"><table class="xw">${head}`+XW.classifiers.map(r=>`<tr><td>${tir(r)}</td><td>${r.acdm?`<span class="mono">${esc(r.acdm)}</span>`:t("x_none")}</td><td>${lvl(r.match)}</td><td>${nt(r)}</td></tr>`).join("")+`</table></div>`;
  h+=`<h3 style="margin-top:18px;font-size:15px">${t("x_events")}</h3><div class="xwrap"><table class="xw">${head}`+(XW.events||[]).map(r=>`<tr><td><span class="mono">${esc(r.tirion)}</span></td><td>${r.acdm?esc(r.acdm):t("x_none")}</td><td>${lvl(r.match)}</td><td>${nt(r)}</td></tr>`).join("")+`</table></div>`;
  h+=`<div class="xsrc">${t("x_src")}: `+(XW.sources||[]).map(s=>`<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a>`).join(" · ")+`<br>${esc(fill(t("x_rev"),{d:(XW.reviewed_utc||"").slice(0,10)}))} <a href="/api/crosswalk">/api/crosswalk</a></div>`;
  el.innerHTML=h;
}
function render(){
  document.documentElement.lang=L;renderXW();
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_bul").href="/bulletin?lang="+L;document.getElementById("nav_dec").href="/decisions?lang="+L;
  const out=document.getElementById("out");
  const R=DATA&&DATA.report;
  if(!R){if(DATA)out.innerHTML=`<div class="warnbar" style="margin-top:20px">${DATA.error&&DATA.error!=="not_published_yet"?t("nreach"):t("nyet")}</div>`;return;}
  const c=R.counts||{};const built=R.questions.length-(c.gap||0);
  let h=`<div class="cards">`+card(String(c.pass||0),t("k_pass"),"g")+card(String(c.weak||0),t("k_weak"),"a")+
    card(String((c.fail||0)+(c.error||0)),t("k_fail"),(c.fail||c.error)?"a":"")+card(String(c.gap||0),t("k_gap"))+`</div>`;
  const ageH=R.made_utc?(Date.now()-Date.parse(R.made_utc))/3600000:999;
  if(ageH>30)h=`<div class="warnbar" style="margin-top:16px">${fill(t("stale"),{h:Math.round(ageH)})}</div>`+h;
  document.querySelector("h1 .exp").textContent=ageH>30?t("late"):t("exp");
  h+=`<p class="sub" style="margin-top:10px">${fill(t("answered"),{a:(c.pass||0)+(c.weak||0),b:built})}</p>`;
  ["black_sea","baltic","core"].forEach(sea=>{
    const qs=R.questions.filter(q=>q.sea===sea);if(!qs.length)return;
    h+=`<h2>${t(sea)}</h2>`;
    qs.forEach(q=>{
      const a=q.answer?(q.answer[L]||q.answer.en):"";
      h+=`<div class="cq"><div class="top"><span class="id">${esc(q.id)}</span><span class="qq">${esc(q.q[L]||q.q.en)}${q.kind==="axiom"?`<span class="ax">· ${t("axiom")}</span>`:""}</span><span class="pill s-${esc(q.status)}">${t(q.status)}</span></div>`;
      if(a)h+=`<div class="ans">${esc(a)}</div>`;
      if(q.checks&&q.checks.length)h+=`<details><summary>${t("checks")} (${q.checks.filter(x=>x.ok).length}/${q.checks.length})</summary><ul>${q.checks.map(x=>`<li class="${x.ok?"ok":"no"}">${x.ok?"✓":"✗"} ${esc(x.name)}${x.detail?` <span style="color:var(--mute)">· ${esc(x.detail)}</span>`:""}</li>`).join("")}</ul>${q.evidence&&q.evidence.call?`<p style="margin-top:4px">${esc(q.evidence.call)}</p>`:""}</details>`;
      h+=`</div>`;});
  });
  out.innerHTML=h;
  document.getElementById("foot").innerHTML=`<p>${esc(fill(t("run"),{t:(R.made_utc||"").replace("T"," ").replace("Z"," UTC"),s:R.seconds}))} ${esc(R.method||"")} <a href="/api/competency">/api/competency</a> · <a href="https://github.com/Batimetrix/batimetrix/blob/main/competency.py" target="_blank" rel="noopener">competency.py</a></p>`;
}
function setLang(l){L=l;render();}
async function load(){try{const r=await fetch("/api/competency");DATA=await r.json();}catch(e){DATA={error:"x"};}render();}
async function loadXW(){try{const r=await fetch("/api/crosswalk");XW=await r.json();}catch(e){XW=null;}renderXW();}
render();load();loadXW();
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS)


BOSPHORUS_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Bosphorus transit window | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>h2{font-size:18px;margin-top:28px;letter-spacing:-0.01em}
.plan{margin-top:14px;border-radius:16px;background:var(--panel);padding:16px}
.plan .row{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
.plan label{display:flex;flex-direction:column;font-size:12px;color:var(--mute);gap:4px}
.plan input,.plan select{font:inherit;font-size:14px;padding:8px 10px;border-radius:10px;border:1px solid #D2D2D7;background:#FFFFFF;color:var(--ink)}
.plan .chk{flex-direction:row;align-items:center;gap:6px;padding-bottom:8px}
.res{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-top:14px}
.res div{background:#FFFFFF;border-radius:12px;padding:12px}
.res b{display:block;font-size:18px;font-variant-numeric:tabular-nums}
.res span{font-size:12px;color:var(--mute)}
.days{margin-top:10px}
.day{display:flex;align-items:center;gap:10px;font-size:12px;margin-top:6px}
.day .lbl{width:92px;flex:0 0 auto;color:var(--mute)}
.day .bar{position:relative;flex:1 1 auto;height:14px;border-radius:7px;background:#E8E8ED}
.day .bar i{position:absolute;top:0;bottom:0;border-radius:7px;background:#F5C842}
.day .hrs{width:170px;flex:0 0 auto;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
@media(max-width:600px){.day .lbl{width:40px}.day .hrs{width:auto;font-size:11px}}
ul.rules{margin:8px 0 0 18px;font-size:13px}ul.rules li{margin-top:6px;line-height:1.45}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_bul" href="/bulletin" data-t="bul">Departure bulletin</a>
    <a class="btn" id="nav_cq" href="/ontology" data-t="cq">Ontology tests</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Bosphorus transit window</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro" style="white-space:normal"></p>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot" id="foot"></div>
</div>
<script>
const T={
 en:{title:"Bosphorus transit window",exp:"experimental",back:"Back to the platform",bul:"Departure bulletin",cq:"Ontology tests",loading:"Loading…",
  intro:"When should a tanker arrive at the Istanbul Strait, and what does the wait cost? Large ships transit Istanbul in daylight, so winter's short days shrink the strait's capacity; on top of that come the reported queues. Daylight is computed exactly; the queue is what shipping agencies and the press report, with date and source; the cost is the delay times a day rate. Weather (currents, fog) is not forecast here yet.",
  rt:"Reported round-trip delay",rtk:"{d}, {src}",pp:"One passage (estimate)",ppk:"half of the round trip: an assumption",
  dl:"Daylight today",dlk:"{s} in June: the strait's daytime capacity",cost:"Delay cost, one passage",costk:"{ship} at ${r}/day ({src})",
  stale:"The latest reported delay is {d} days old ({date}). The ledger is kept by hand from published reports; the figures may be out of date.",
  plan:"Plan an arrival",eta:"ETA at the northern entrance (Istanbul time)",ship:"Ship",rate:"Day rate (USD)",appr:"Approach (nm)",large:"Daylight-only ship (200 m+)",go:"Calculate",
  req:"Requested arrival (REQ)",reqk:"as late as a slower approach allows",tr_:"Expected transit start (EST)",trk:"after the wait, moved into daylight",
  delay:"Delay",delayk:"{w} h queue + {s} h to daylight",dcost:"Cost of the delay",dcostk:"{d} days × ${r}",
  sea:"Spent at sea instead of at anchor",seak:"{f} t fuel saved (reference tanker)",left:"Left at anchor",
  days:"Daylight windows, next 10 days (Istanbul time)",ledger:"Reported delays (ledger)",ctx:"Context: official counts and research",rules:"The rules behind the window",
  col_d:"Date",col_w:"What",col_v:"Value",col_s:"Source",m_round_trip_days:"round-trip excess delay (days)",m_southbound_days:"southbound delay (days)",
  m_northbound_days:"northbound delay (days)",m_waiting_ships:"ships waiting",m_cost_usd_bbl:"waiting cost (USD per barrel)",m_transits_year:"transits in the year",
  aframax:"Aframax",suezmax:"Suezmax",other:"Other (own rate)",
  act:"Did a ship pass recently? Report the actual times (anonymous): each report checks Tirion's estimate and, once there are enough, calibrates it.",
  note:"Decision support only. The Turkish Straits Vessel Traffic Service decides every transit. Day rates: Riverlake (Dec 2026) or your own. Reference tanker: EU MRV 2025 median. Sunrise and sunset: NOAA equation at the strait, checked against published Istanbul times to the minute."},
 tr:{title:"Boğaz geçiş penceresi",exp:"deneysel",back:"Platforma dön",bul:"Kalkış bülteni",cq:"Ontoloji testleri",loading:"Yükleniyor…",
  intro:"Bir tanker İstanbul Boğazı'na ne zaman varmalı ve bekleme kaça mal olur? Büyük gemiler İstanbul'u gündüz geçer; kışın kısa günleri Boğaz'ın kapasitesini daraltır, üstüne bildirilen kuyruklar gelir. Gün ışığı kesin hesaplanıyor; kuyruk, acentelerin ve basının bildirdiği rakamlar (tarih ve kaynakla); maliyet, gecikme çarpı günlük ücret. Hava (akıntı, sis) burada henüz tahmin edilmiyor.",
  rt:"Bildirilen gidiş-dönüş gecikmesi",rtk:"{d}, {src}",pp:"Tek geçiş (tahmin)",ppk:"gidiş-dönüşün yarısı: bir varsayım",
  dl:"Bugün gün ışığı",dlk:"Haziran'da {s}: Boğaz'ın gündüz kapasitesi",cost:"Gecikme maliyeti, tek geçiş",costk:"{ship}, günlük ${r} ({src})",
  stale:"Bildirilen son gecikme {d} gün önceye ait ({date}). Defter yayımlanan raporlardan elle tutuluyor; rakamlar eski olabilir.",
  plan:"Varış planla",eta:"Kuzey girişine ETA (TSİ)",ship:"Gemi",rate:"Günlük ücret (USD)",appr:"Yaklaşma (nm)",large:"Yalnızca gündüz geçen gemi (200 m+)",go:"Hesapla",
  req:"Talep edilen varış (REQ)",reqk:"yavaş yaklaşmanın izin verdiği en geç an",tr_:"Beklenen geçiş başlangıcı (EST)",trk:"beklemeden sonra, gün ışığına kaydırılmış",
  delay:"Gecikme",delayk:"{w} sa kuyruk + {s} sa gün ışığı",dcost:"Gecikmenin maliyeti",dcostk:"{d} gün × ${r}",
  sea:"Demir yerine denizde geçen",seak:"{f} t yakıt tasarrufu (referans tanker)",left:"Demirde kalan",
  days:"Gün ışığı pencereleri, önümüzdeki 10 gün (TSİ)",ledger:"Bildirilen gecikmeler (defter)",ctx:"Bağlam: resmi sayılar ve araştırmalar",rules:"Pencerenin dayandığı kurallar",
  col_d:"Tarih",col_w:"Ne",col_v:"Değer",col_s:"Kaynak",m_round_trip_days:"gidiş-dönüş fazla gecikme (gün)",m_southbound_days:"güneye gecikme (gün)",
  m_northbound_days:"kuzeye gecikme (gün)",m_waiting_ships:"bekleyen gemi",m_cost_usd_bbl:"bekleme maliyeti (USD/varil)",m_transits_year:"yıllık geçiş",
  aframax:"Aframax",suezmax:"Suezmax",other:"Diğer (kendi ücretin)",
  act:"Yakın zamanda bir gemi geçti mi? Gerçekleşen saatleri bildirin (anonim): her bildirim Tirion'un tahminini sınar, yeterince birikince de onu kalibre eder.",
  note:"Yalnızca karar desteğidir. Her geçişe Türk Boğazları Gemi Trafik Hizmetleri karar verir. Günlük ücretler: Riverlake (Aralık 2026) ya da kendi rakamın. Referans tanker: AB MRV 2025 medyanı. Gün doğumu ve batımı: Boğaz için NOAA denklemi, yayımlanan İstanbul saatleriyle dakikasına kadar karşılaştırıldı."}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2))==="tr"?"tr":"en");
if(!T[L])L="en";
let DATA=null,PLAN=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
const nf=(x,d)=>x==null?"–":Number(x).toLocaleString(L==="tr"?"tr-TR":"en-GB",{minimumFractionDigits:d||0,maximumFractionDigits:d||0});
const ist=iso=>{const d=new Date(Date.parse(iso)+3*3600000);return d.toISOString().slice(0,16).replace("T"," ");};
const hm=h=>{const m=Math.round(h*60);return `${Math.floor(m/60)} ${L==="tr"?"sa":"h"} ${String(m%60).padStart(2,"0")} ${L==="tr"?"dk":"min"}`;};
function card(v,k,c){return `<div class="card ${c||""}"><div class="v">${v}</div><div class="k">${k}</div></div>`;}
function money(x){return x>=1e6?`$${nf(x/1e6,2)} M`:`$${nf(x,0)}`;}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_bul").href="/bulletin?lang="+L;document.getElementById("nav_cq").href="/ontology?lang="+L;
  if(!DATA)return;
  const q=DATA.queue,rt=q.round_trip,d0=DATA.daylight[0];
  const rate=DATA.day_rates.aframax;
  let h="";
  if(q.stale&&rt)h+=`<div class="warnbar" style="margin-top:16px">${fill(t("stale"),{d:q.age_days,date:rt.date})}</div>`;
  h+=`<div class="cards">`+
    card(rt?`${nf(rt.value)} ${L==="tr"?"gün":"days"}`:"–",rt?fill(t("rtk"),{d:rt.date,src:`<a href="${esc(rt.url)}" target="_blank" rel="noopener">${esc(rt.source)}</a>`}):"")+
    card(`${nf(q.per_passage_days,1)} ${L==="tr"?"gün":"days"}`,t("ppk"))+
    card(hm(d0.hours),fill(t("dlk"),{s:hm(DATA.summer_hours)}))+
    card(money((q.per_passage_days||0)*rate),fill(t("costk"),{ship:"Aframax",r:nf(rate),src:"Riverlake"}),"a")+`</div>`;
  h+=`<h2>${t("plan")}</h2><div class="plan"><div class="row">
    <label>${t("eta")}<input type="datetime-local" id="i_eta"></label>
    <label>${t("ship")}<select id="i_ship"><option value="aframax">${t("aframax")} ($${nf(DATA.day_rates.aframax)})</option><option value="suezmax">${t("suezmax")} ($${nf(DATA.day_rates.suezmax)})</option><option value="other">${t("other")}</option></select></label>
    <label>${t("rate")}<input type="number" id="i_rate" min="0" step="1000" style="width:120px"></label>
    <label>${t("appr")}<input type="number" id="i_appr" min="0" step="10" value="${DATA.approach_nm}" style="width:90px"></label>
    <label class="chk"><input type="checkbox" id="i_large" checked>${t("large")}</label>
    <button class="btn" onclick="runPlan()">${t("go")}</button></div><div id="planout"></div></div>`;
  h+=`<h2>${t("days")}</h2><div class="days">`;
  DATA.daylight.forEach(d=>{
    const r=(Date.parse(d.rise)+3*3600000)%86400000/3600000,s=(Date.parse(d.set)+3*3600000)%86400000/3600000;
    h+=`<div class="day"><span class="lbl">${ist(d.rise).slice(5,10)}</span><span class="bar"><i style="left:${r/24*100}%;width:${(s-r)/24*100}%"></i></span><span class="hrs">${ist(d.rise).slice(11)}–${ist(d.set).slice(11)} · ${hm(d.hours)}</span></div>`;});
  h+=`</div>`;
  h+=`<h2>${t("ledger")}</h2><div class="tw"><table><thead><tr><th>${t("col_d")}</th><th>${t("col_w")}</th><th class="num">${t("col_v")}</th><th class="hide-s">${t("col_s")}</th></tr></thead><tbody>`;
  DATA.reports.forEach(r=>{h+=`<tr><td style="white-space:nowrap">${esc(r.period||r.date)}</td><td>${esc(t("m_"+r.metric))}<small style="display:block;color:var(--mute)">${esc(r.scope||"")}</small></td><td class="num">${nf(r.value,r.value%1?2:0)}${r.metric==="waiting_ships"&&r.north!=null?` <small>(${r.north} N / ${r.south} S)</small>`:""}</td><td class="hide-s"><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.source)}</a></td></tr>`;});
  h+=`</tbody></table></div>`;
  const cx=(DATA.context&&DATA.context.items)||[];
  if(cx.length)h+=`<h2>${t("ctx")}</h2><ul class="rules">${cx.map(c=>`<li>${esc(c.text[L]||c.text.en)} <a href="${esc(c.url)}" target="_blank" rel="noopener">↗</a></li>`).join("")}</ul>`;
  h+=`<h2>${t("rules")}</h2><ul class="rules">${DATA.rules.map(r=>`<li>${esc(r.text[L]||r.text.en)} <a href="${esc(r.url)}" target="_blank" rel="noopener">↗</a></li>`).join("")}</ul>`;
  document.getElementById("out").innerHTML=h;
  document.getElementById("foot").innerHTML=`<p>${esc(t("note"))}</p><p><a href="/api/bosphorus">/api/bosphorus</a> · <a href="/api/time-events?loc=tr_bosphorus">/api/time-events?loc=tr_bosphorus</a> · <a href="https://github.com/Batimetrix/batimetrix/blob/main/bosphorus.py" target="_blank" rel="noopener">bosphorus.py</a></p><p><a class="btn" href="${esc((DATA.act_form||"/act")+"?lang="+L)}">${esc(t("act"))}</a></p>`;
  const e=document.getElementById("i_eta");
  if(!PLAN){const now=new Date(Date.now()+3*3600000+48*3600000);e.value=now.toISOString().slice(0,13)+":00";}
  else e.value=PLAN.etaLocal;
  if(PLAN){document.getElementById("i_ship").value=PLAN.ship;document.getElementById("i_rate").value=PLAN.rate||"";document.getElementById("i_appr").value=PLAN.appr;document.getElementById("i_large").checked=PLAN.large;showPlan();}
  else runPlan();
}
async function runPlan(){
  const etaLocal=document.getElementById("i_eta").value,ship=document.getElementById("i_ship").value,rate=document.getElementById("i_rate").value,
        appr=document.getElementById("i_appr").value,large=document.getElementById("i_large").checked;
  const eta=new Date(Date.parse(etaLocal+":00Z")-3*3600000).toISOString().slice(0,16)+":00Z";
  const qs=new URLSearchParams({loc:"tr_bosphorus",eta,ship,approach:appr,large:large?"1":"0"});if(rate)qs.set("rate",rate);
  try{const r=await fetch("/api/time-events?"+qs.toString());const b=await r.json();PLAN={etaLocal,ship,rate,appr,large,ev:b.events||[]};}catch(err){PLAN={etaLocal,ship,rate,appr,large,ev:[]};}
  showPlan();
}
function showPlan(){
  const ev=PLAN.ev,req=ev.find(e=>e.eventClassifierCode==="REQ"),tr=ev.find(e=>e.eventType==="STRAIT_TRANSIT");
  const o=document.getElementById("planout");if(!o)return;
  if(!req||!tr){o.innerHTML="";return;}
  const b=tr.basis,a=req.basis;
  o.innerHTML=`<div class="res">
    <div><span>${t("req")}</span><b>${ist(req.eventDateTime)}</b><span>${t("reqk")}</span></div>
    <div><span>${t("tr_")}</span><b>${ist(tr.eventDateTime)}</b><span>${t("trk")}</span></div>
    <div><span>${t("delay")}</span><b>${nf(b.delay_h/24,1)} ${L==="tr"?"gün":"days"}</b><span>${fill(t("delayk"),{w:nf(b.expected_wait_h),s:nf(b.daylight_shift_h,1)})}</span></div>
    <div><span>${t("dcost")}</span><b>${money(b.delay_cost_usd)}</b><span>${fill(t("dcostk"),{d:nf(b.delay_h/24,1),r:nf(b.day_rate_usd)})}</span></div>
    <div><span>${t("sea")}</span><b>${nf(a.absorbed_at_sea_h)} ${L==="tr"?"sa":"h"}</b><span>${fill(t("seak"),{f:nf(a.jit_fuel_saved_t,1)})}</span></div>
    <div><span>${t("left")}</span><b>${nf(a.left_at_anchor_h)} ${L==="tr"?"sa":"h"}</b><span>${esc(a.approach_nm)} nm</span></div></div>`;
}
function setLang(l){L=l;render();}
async function load(){try{const r=await fetch("/api/bosphorus");DATA=await r.json();}catch(e){}render();}
render();load();
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS)


ICE_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Ice window | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>h2{font-size:18px;margin-top:28px;letter-spacing:-0.01em}
.plan{margin-top:14px;border-radius:16px;background:var(--panel);padding:16px}
.plan .row{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
.plan label{display:flex;flex-direction:column;font-size:12px;color:var(--mute);gap:4px}
.plan input,.plan select{font:inherit;font-size:14px;padding:8px 10px;border-radius:10px;border:1px solid #D2D2D7;background:#FFFFFF;color:var(--ink)}
.verdict{margin-top:14px;background:#FFFFFF;border-radius:12px;padding:14px;font-size:14px;line-height:1.5}
.verdict b.ok{color:var(--green)}.verdict b.no{color:#8E1B1B}
td small{display:block;color:var(--mute);font-size:11px}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_bul" href="/bulletin" data-t="bul">Departure bulletin</a>
    <a class="btn" id="nav_cq" href="/ontology" data-t="cq">Ontology tests</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Ice window</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro" style="white-space:normal"></p>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot" id="foot"></div>
</div>
<script>
const T={
 en:{title:"Ice window",exp:"experimental",back:"Back to the platform",bul:"Departure bulletin",cq:"Ontology tests",loading:"Loading…",
  intro:"In winter, Finland and Sweden give icebreaker assistance only to ships that meet each port's restriction: a minimum ice class and deadweight. Restrictions are announced ahead with a start date, so they make a window: a ship that qualifies today may have to arrive before a stricter rule starts, and one that does not must wait for the spring easing.",
  check:"Check a ship",port:"Port",cls:"Ice class",dwt:"Deadweight (t)",eta:"ETA (UTC)",go:"Check",
  yes:"Qualifies for icebreaker assistance at its ETA.",until:"The window closes {t}: a stricter restriction ({r}) starts then; arrive before it.",open:"No stricter restriction is announced.",
  no:"Does not qualify at its ETA (in force: {r}).",from:"It qualifies again from {t}.",never:"No easing is announced.",
  ports:"Ports with a restriction in force or announced",col_p:"Port",col_n:"In force now",col_x:"Announced",col_c:"Observed ice at the approach",rule_on:"Used for Tirion's decisions here (rule approved on issue #{n})",rule_wait:"Rule approved on issue #{n}; not used now: no fresh ice chart",open_w:"open water",chart_h:"Observed ice: FMI and SMHI ice chart of {t} (Copernicus Marine), within {r} km of each port. The Baltic model Tirion uses for its routes showed {m} on average, {b} points {dir} the chart (mean difference {a} points, {n} ports with ice).",chart_off:"The FMI and SMHI ice charts are drawn in the ice season only; none in the last days.",above:"above",below:"below",model_k:"model",none:"none",since:"since {t}",
  cnt:"{a} ports have a restriction in force now and {b} only an announced one; {c} list only last winter's restrictions, all ended (not shown).",
  nodata:"No restrictions are in force or announced right now.",src_live:"read live from Digitraffic {t}",src_snap:"from the last snapshot ({t}): the live source did not answer",
  err:"The restrictions could not be read right now.",
  act:"Did a ship arrive at a winter port? Report the actual time and whether it got icebreaker assistance (anonymous): each report checks Tirion's window.",
  note:"Decision support only: icebreaker assistance is decided by the Finnish and Swedish winter navigation services. Ice classes, highest first: IA Super, IA, IB, IC, II, III; \"I\" in a restriction means IC or higher."},
 tr:{title:"Buz penceresi",exp:"deneysel",back:"Platforma dön",bul:"Kalkış bülteni",cq:"Ontoloji testleri",loading:"Yükleniyor…",
  intro:"Kışın Finlandiya ve İsveç buzkıran yardımını yalnızca her limanın kısıtlamasını karşılayan gemilere verir: en düşük buz sınıfı ve tonaj (DWT). Kısıtlamalar başlangıç tarihiyle önceden duyurulur, yani bir pencere oluşturur: bugün yardım alabilen bir gemi daha sıkı kural başlamadan varmak zorunda kalabilir; alamayan gemi baharda gevşemeyi bekler.",
  check:"Bir gemiyi kontrol et",port:"Liman",cls:"Buz sınıfı",dwt:"Tonaj (t)",eta:"ETA (UTC)",go:"Kontrol et",
  yes:"ETA'sında buzkıran yardımı alabilir.",until:"Pencere {t} tarihinde kapanıyor: o gün daha sıkı bir kısıtlama ({r}) başlıyor; ondan önce var.",open:"Daha sıkı bir kısıtlama duyurulmadı.",
  no:"ETA'sında yardım alamaz (yürürlükte: {r}).",from:"{t} tarihinden itibaren yeniden alabilir.",never:"Duyurulmuş bir gevşeme yok.",
  ports:"Kısıtlaması yürürlükte ya da duyurulmuş limanlar",col_p:"Liman",col_n:"Şu an yürürlükte",col_x:"Duyurulan",col_c:"Yaklaşmada gözlenen buz",rule_on:"Burada Tirion'un kararlarında kullanılıyor (kural #{n} numaralı issue'da onaylandı)",rule_wait:"Kural #{n} numaralı issue'da onaylandı; şu an kullanılmıyor: taze buz haritası yok",open_w:"açık su",chart_h:"Gözlenen buz: FMI ve SMHI'nin {t} tarihli buz haritası (Copernicus Marine), her limanın {r} km çevresi. Tirion'un rotalarda kullandığı Baltık modeli ortalama {m} gösterdi; haritanın {b} puan {dir} (ortalama fark {a} puan, buzlu {n} liman).",chart_off:"FMI ve SMHI buz haritaları yalnızca buz sezonunda çizilir; son günlerde harita yok.",above:"üstünde",below:"altında",model_k:"model",none:"yok",since:"{t} tarihinden beri",
  cnt:"{a} limanda şu an yürürlükte kısıtlama var, {b} limanda yalnızca duyurulmuş bir kısıtlama var; {c} liman yalnızca geçen kışın bitmiş kısıtlamalarını listeliyor (gösterilmiyor).",
  nodata:"Şu an yürürlükte ya da duyurulmuş bir kısıtlama yok.",src_live:"Digitraffic'ten canlı okundu {t}",src_snap:"son kayıttan ({t}): canlı kaynak cevap vermedi",
  err:"Kısıtlamalar şu an okunamadı.",
  act:"Bir gemi kış limanına vardı mı? Gerçekleşen saati ve buzkıran yardımı alıp almadığını bildirin (anonim): her bildirim Tirion'un penceresini sınar.",
  note:"Yalnızca karar desteğidir: buzkıran yardımına Fin ve İsveç kış seyri servisleri karar verir. Buz sınıfları, en yüksekten: IA Super, IA, IB, IC, II, III; kısıtlamada \"I\", IC ya da üstü demektir."}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2))==="tr"?"tr":"en");
if(!T[L])L="en";
let DATA=null,CHK=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
const d16=s=>s?s.slice(0,16).replace("T"," "):"";
function chartCell(c){
  if(!c||!c.cells)return "–";
  if(!c.share_ice)return esc(t("open_w"))+(c.model_conc_mean>=5?`<small>${esc(t("model_k"))} ${pct(c.model_conc_mean)}</small>`:"");
  return `${pct(c.conc_mean)}${c.thick_mean_cm?` · ${c.thick_mean_cm} cm`:""}<small>${esc(t("model_k"))} ${c.model_conc_mean!=null?pct(c.model_conc_mean):"–"}</small>`;}
function ruleCell(r){if(!r)return "";return `<small class="${r.applies_now?"":"mut"}">${esc(fill(t(r.applies_now?"rule_on":"rule_wait"),{n:r.issue}))}</small>`;}
function chartLine(){
  const C=DATA.charts||{};
  if(!C.in_season)return C.made_utc?`<p class="sub" style="white-space:normal;margin-top:10px">${esc(t("chart_off"))}</p>`:"";
  const A=C.agreement||{};if(!A.n)return "";
  const iced=(DATA.ports||[]).filter(p=>p.chart&&p.chart.share_ice);
  const m=iced.length?iced.reduce((s,p)=>s+(p.chart.model_conc_mean||0),0)/iced.length:0;
  return `<p class="sub" style="white-space:normal;margin-top:10px">${esc(fill(t("chart_h"),{t:d16(C.chart_time),r:C.radius_km,m:pct(m),b:dn(Math.abs(A.bias_pct)),dir:t(A.bias_pct>=0?"above":"below"),a:dn(A.mae_pct),n:A.n}))}</p>`;}
function dn(x){return Number(x).toLocaleString(L==="tr"?"tr-TR":"en-GB",{maximumFractionDigits:1});}
function pct(x){return L==="tr"?"%"+Math.round(x):Math.round(x)+" %";}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_bul").href="/bulletin?lang="+L;document.getElementById("nav_cq").href="/ontology?lang="+L;
  if(!DATA)return;
  let h="";
  if(DATA.error&&!DATA.source)h+=`<div class="warnbar" style="margin-top:16px">${t("err")}</div>`;
  else if(DATA.source==="snapshot")h+=`<div class="warnbar" style="margin-top:16px">${fill(t("src_snap"),{t:d16(DATA.fetched_utc)})}</div>`;
  const all=DATA.ports||[],ports=all.filter(p=>p.status!=="last_season"),C=DATA.counts||{};
  h+=`<h2>${t("check")}</h2><div class="plan"><div class="row">
    <label>${t("port")}<select id="i_port">${ports.map(p=>`<option value="${esc(p.locode)}">${esc(p.name)} (${esc(p.locode)})</option>`).join("")}</select></label>
    <label>${t("cls")}<select id="i_cls">${DATA.classes.map(c=>`<option${c==="IA"?" selected":""}>${esc(c)}</option>`).join("")}</select></label>
    <label>${t("dwt")}<input type="number" id="i_dwt" value="3000" min="0" step="100" style="width:110px"></label>
    <label>${t("eta")}<input type="datetime-local" id="i_eta"></label>
    <button class="btn" onclick="runCheck()">${t("go")}</button></div><div id="chk"></div></div>`;
  h+=`<h2>${t("ports")}</h2>`;
  if(C.with_any)h+=`<p class="sub" style="white-space:normal">${fill(t("cnt"),{a:C.in_force,b:C.announced,c:C.last_season})}</p>`;
  if(!ports.length)h+=`<p class="sub">${t("nodata")}</p>`;
  else{h+=`<div class="tw"><table><thead><tr><th>${t("col_p")}</th><th>${t("col_n")}</th><th>${t("col_x")}</th><th>${t("col_c")}</th></tr></thead><tbody>`;
    ports.forEach(p=>{h+=`<tr><td>${esc(p.name)}<small>${esc(p.locode)}</small></td><td>${p.now?esc(p.now):t("none")}${p.since?`<small>${fill(t("since"),{t:d16(p.since)})}</small>`:""}</td><td>${p.next.length?p.next.map(n=>`${esc(n.start.slice(0,10))}: ${esc(n.text)}`).join("<br>"):"–"}</td><td>${chartCell(p.chart)}${ruleCell(p.rule)}</td></tr>`;});
    h+=`</tbody></table></div>`;h+=chartLine();}
  document.getElementById("out").innerHTML=h;
  document.getElementById("foot").innerHTML=`<p>${esc(t("note"))}</p><p>${DATA.source==="live"?esc(fill(t("src_live"),{t:d16(DATA.fetched_utc)})):""} · ${esc(DATA.attribution)} · <a href="/api/ice">/api/ice</a> · <a href="https://github.com/Batimetrix/batimetrix/blob/main/ice_window.py" target="_blank" rel="noopener">ice_window.py</a></p><p><a class="btn" href="${esc((DATA.act_form||"/act")+"?lang="+L)}">${esc(t("act"))}</a></p>`;
  const e=document.getElementById("i_eta");
  if(CHK){document.getElementById("i_port").value=CHK.port;document.getElementById("i_cls").value=CHK.cls;document.getElementById("i_dwt").value=CHK.dwt;e.value=CHK.etaLocal;showCheck();}
  else{e.value=new Date(Date.now()+48*3600000).toISOString().slice(0,13)+":00";if(ports.length)runCheck();}
}
async function runCheck(){
  const port=document.getElementById("i_port").value,cls=document.getElementById("i_cls").value,dwt=document.getElementById("i_dwt").value,etaLocal=document.getElementById("i_eta").value;
  if(!port)return;
  const qs=new URLSearchParams({ice:port,ice_class:cls,dwt,eta:etaLocal+":00Z"});
  try{const r=await fetch("/api/time-events?"+qs.toString());const b=await r.json();CHK={port,cls,dwt,etaLocal,ev:b.events||[]};}catch(err){CHK={port,cls,dwt,etaLocal,ev:[]};}
  showCheck();
}
function showCheck(){
  const o=document.getElementById("chk");if(!o||!CHK)return;
  const r=CHK.ev.find(e=>e.eventClassifierCode==="REQ");if(!r){o.innerHTML="";return;}
  const b=r.basis;let h;
  if(b.eligible_at_eta)h=`<b class="ok">${t("yes")}</b> `+(b.eligible_until?fill(t("until"),{t:d16(b.eligible_until),r:esc((CHK.ev.find(e=>e.start===b.eligible_until)||{basis:{text:"?"}}).basis.text)}):t("open"));
  else h=`<b class="no">${fill(t("no"),{r:esc(b.restriction_at_eta||"?")})}</b> `+(b.eligible_from?fill(t("from"),{t:d16(b.eligible_from)}):t("never"));
  o.innerHTML=`<div class="verdict">${h}</div>`;
}
function setLang(l){L=l;render();}
async function load(){try{const r=await fetch("/api/ice");DATA=await r.json();}catch(e){}render();}
render();load();
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS)


WINDOW_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Operation window | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>h2{font-size:18px;margin-top:28px;letter-spacing:-0.01em}
.plan{margin-top:14px;border-radius:16px;background:var(--panel);padding:16px}
.plan .row{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
.plan label{display:flex;flex-direction:column;font-size:12px;color:var(--mute);gap:4px}
.plan label.ck{flex-direction:row;align-items:center;gap:6px;font-size:13px;color:var(--ink)}
.plan input,.plan select{font:inherit;font-size:14px;padding:8px 10px;border-radius:10px;border:1px solid #D2D2D7;background:#FFFFFF;color:var(--ink)}
.plan input[type=number]{width:96px}
.verdict{margin-top:14px;background:#FFFFFF;border-radius:12px;padding:14px;font-size:14px;line-height:1.55}
.verdict b.ok{color:var(--green)}.verdict b.no{color:#8E1B1B}
.wx{display:flex;gap:2px;flex-wrap:wrap;margin-top:10px}
.wx span{width:44px;border-radius:6px;padding:4px 0;display:inline-flex;flex-direction:column;align-items:center;font-size:10px;line-height:1.25;font-variant-numeric:tabular-nums}
.wx .ok{background:#E8F8EE;color:#14532D}.wx .no{background:#FDE2E1;color:#8E1B1B}.wx .req{outline:2px solid var(--green)}
.wx b{font-size:10.5px}.src{font-size:12px;color:var(--mute);margin-top:8px}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_bul" href="/bulletin" data-t="bul">Departure bulletin</a>
    <a class="btn" id="nav_cq" href="/ontology" data-t="cq">Ontology tests</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Operation window</span><span class="exp" data-t="exp">experimental</span></h1>
<p class="sub" data-t="intro" style="white-space:normal"></p>
<div class="plan"><div class="row">
  <label><span data-t="f_loc">Where</span><select id="i_loc"></select></label>
  <label><span data-t="f_op">Operation</span><select id="i_op" onchange="preset()"></select></label>
  <label><span data-t="f_hs">Wave height up to (m)</span><input type="number" id="i_hs" min="0.1" max="10" step="0.1"></label>
  <label><span data-t="f_wind">Wind up to (kn)</span><input type="number" id="i_wind" min="1" max="80" step="1"></label>
  <label><span data-t="f_dur">Takes (hours)</span><input type="number" id="i_dur" min="0.25" max="240" step="0.5"></label>
  <label class="ck"><input type="checkbox" id="i_day"><span data-t="f_day">daylight only</span></label>
</div><div class="row" style="margin-top:10px">
  <label><span data-t="f_eta">Ship arrives</span><input type="datetime-local" id="i_eta"></label>
  <label><span data-t="f_tz">Time zone</span><select id="i_tz"><option value="3">TSİ (UTC+3)</option><option value="0">UTC</option></select></label>
  <label><span data-t="f_rate">Cost of waiting (USD a day)</span><input type="number" id="i_rate" min="0" step="1000" value="25000" style="width:120px"></label>
  <button class="btn" onclick="run()" data-t="go">Find the window</button>
</div><div class="src" id="lsrc"></div></div>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot" id="foot"></div>
</div>
<script>
const T={
 en:{title:"Operation window",exp:"experimental",back:"Back to the platform",bul:"Departure bulletin",cq:"Ontology tests",loading:"Loading…",
  intro:"A pilot transfer, a ship-to-ship mooring or a cargo transfer can go ahead only while the waves and the wind stay within its limits for the whole operation. Start from a published limit or enter your own, and the ship's arrival: Tirion gives the earliest start in the 5-day forecast, how long the window stays open, and what waiting for it costs.",
  f_loc:"Where",f_op:"Operation",f_hs:"Wave height up to (m)",f_wind:"Wind up to (kn)",f_dur:"Takes (hours)",f_day:"daylight only",f_eta:"Ship arrives",f_tz:"Time zone",f_rate:"Cost of waiting (USD a day)",go:"Find the window",
  op_pilot:"Pilot transfer by launch",op_sts_moor:"Ship-to-ship: mooring alongside",op_sts_transfer:"Ship-to-ship: transfer alongside",op_custom:"My own limits",
  strict:"(limits must not be reached)",lsrc:"Limits: {s}",edited:"You changed the published limits.",
  now:"The limits hold at arrival: the operation can start at {t}.",
  wait:"Start at {t}: {h} hours after arrival{c}.",cost:", which costs about {c} in waiting",
  until:"The window stays open until {t}.",open:"The window is still open at the end of the forecast ({t}).",
  none:"No window in the forecast holds a {d}-hour operation (forecast until {t}).",beyond:"The arrival is after the end of the forecast ({t}).",
  by:"At arrival the limit is exceeded by: {w}.",waves:"waves",wind:"wind",night:"darkness",
  strip:"Forecast at {n}: wave height (m) and wind (kn) every {s} hours; green is within your limits",
  note:"Decision support only: the pilot station, the master and the STS superintendent decide, and local rules and stricter limits come first. Forecast points lie near the approaches, not at the pilot station itself; the model wind every 3 hours stands for the sustained wind.",
  srcs:"Sources: E.U. Copernicus Marine Service Information (Black Sea waves); Contains modified ECMWF IFS open data (CC BY 4.0) (wind); sunrise and sunset from the NOAA equation. Forecast issued {t}."},
 tr:{title:"Operasyon penceresi",exp:"deneysel",back:"Platforma dön",bul:"Kalkış bülteni",cq:"Ontoloji testleri",loading:"Yükleniyor…",
  intro:"Kılavuz kaptan transferi, gemiden gemiye yanaşma ya da yük aktarımı ancak dalga ve rüzgâr işlem boyunca sınırların içinde kalırsa yapılabilir. Yayımlanmış bir sınırla başlayın ya da kendi sınırınızı ve geminin varışını girin: Tirion 5 günlük tahminde en erken başlangıcı, pencerenin ne kadar açık kalacağını ve beklemenin bedelini verir.",
  f_loc:"Nerede",f_op:"İşlem",f_hs:"Dalga yüksekliği en fazla (m)",f_wind:"Rüzgâr en fazla (knot)",f_dur:"Süre (saat)",f_day:"yalnızca gündüz",f_eta:"Gemi varışı",f_tz:"Saat dilimi",f_rate:"Beklemenin bedeli (günde USD)",go:"Pencereyi bul",
  op_pilot:"Botla kılavuz kaptan transferi",op_sts_moor:"Gemiden gemiye: yanaşma",op_sts_transfer:"Gemiden gemiye: aktarım",op_custom:"Kendi sınırlarım",
  strict:"(sınıra ulaşılmamalı)",lsrc:"Sınırlar: {s}",edited:"Yayımlanmış sınırları değiştirdiniz.",
  now:"Varışta sınırlar sağlanıyor: işlem {t} itibarıyla başlayabilir.",
  wait:"Başlangıç {t}: varıştan {h} saat sonra{c}.",cost:"; bekleme bedeli yaklaşık {c}",
  until:"Pencere {t} saatine kadar açık.",open:"Pencere tahminin sonunda ({t}) hâlâ açık.",
  none:"Tahmin içinde {d} saatlik bir işlemi taşıyan pencere yok (tahmin {t} saatine kadar).",beyond:"Varış tahminin bitişinden sonra ({t}).",
  by:"Varışta sınırı aşan: {w}.",waves:"dalga",wind:"rüzgâr",night:"karanlık",
  strip:"{n} için tahmin: her {s} saatte dalga yüksekliği (m) ve rüzgâr (knot); yeşil, sınırlarınızın içinde",
  note:"Yalnızca karar desteğidir: kılavuz kaptan istasyonu, kaptan ve gemiden gemiye aktarım sorumlusu karar verir; yerel kurallar ve daha sıkı sınırlar önce gelir. Tahmin noktaları yaklaşmaların yakınındadır, kılavuz kaptan istasyonunun tam yerinde değildir; 3 saatlik model rüzgârı sürekli rüzgâr yerine kullanılır.",
  srcs:"Kaynaklar: E.U. Copernicus Marine Service Information (Karadeniz dalgaları); Contains modified ECMWF IFS open data (CC BY 4.0) (rüzgâr); gün doğumu ve batımı NOAA denkleminden. Tahmin üretimi {t}."}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2))==="tr"?"tr":"en");
if(!T[L])L="en";
let DATA=null,INIT=false;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
const tz=()=>parseInt(document.getElementById("i_tz").value||"3",10);
const loc=s=>{if(!s)return "";const d=new Date(Date.parse(s)+tz()*3600e3);return d.toISOString().slice(0,16).replace("T"," ")+(tz()?" TSİ":" UTC");};
const nf=(x,d)=>x==null?"–":Number(x).toLocaleString(L==="tr"?"tr-TR":"en-GB",{maximumFractionDigits:d==null?1:d});
const usd=x=>"$"+Number(x).toLocaleString(L==="tr"?"tr-TR":"en-US",{maximumFractionDigits:0});
function preset(){
  if(!DATA)return;const p=DATA.presets[document.getElementById("i_op").value]||{};
  if(p.hs_m!=null)document.getElementById("i_hs").value=p.hs_m;
  if(p.wind_kn!=null)document.getElementById("i_wind").value=p.wind_kn;
  document.getElementById("i_dur").value=p.duration_h;document.getElementById("i_day").checked=!!p.daylight;
}
function initForm(){
  const ls=document.getElementById("i_loc"),os=document.getElementById("i_op");
  ls.innerHTML=DATA.locations.map(x=>`<option value="${esc(x.id)}">${esc(L==="tr"?x.name_tr:x.name)}</option>`).join("");
  os.innerHTML=Object.keys(DATA.presets).map(k=>`<option value="${esc(k)}">${esc(t("op_"+k))}</option>`).join("");
  if(!INIT){ls.value=DATA.location.id;os.value=DATA.limits.operation;preset();
    const d=new Date(Date.now()+tz()*3600e3);document.getElementById("i_eta").value=d.toISOString().slice(0,16);INIT=true;}
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  document.getElementById("l_en").classList.toggle("on",L==="en");document.getElementById("l_tr").classList.toggle("on",L==="tr");
  document.getElementById("nav_bul").href="/bulletin?lang="+L;document.getElementById("nav_cq").href="/ontology?lang="+L;
  if(!DATA)return;
  const lv=document.getElementById("i_loc").value,ov=document.getElementById("i_op").value;initForm();
  if(lv)document.getElementById("i_loc").value=lv;if(ov)document.getElementById("i_op").value=ov;
  if(DATA.error){document.getElementById("out").innerHTML=`<div class="verdict"><b class="no">${esc(DATA.error)}</b></div>`;return;}
  const b=DATA.limits,r=DATA.req;
  document.getElementById("lsrc").innerHTML=esc(fill(t("lsrc"),{s:b.limits_source}))+(b.strict?" "+esc(t("strict")):"")+
    (DATA.limits_source_url?` <a href="${esc(DATA.limits_source_url)}" target="_blank" rel="noopener">↗</a>`:"")+(DATA.edited?" · "+esc(t("edited")):"");
  let h="";
  if(DATA.beyond_forecast)h=`<b class="no">${esc(fill(t("beyond"),{t:loc(DATA.horizon)}))}</b>`;
  else if(!r)h=`<b class="no">${esc(fill(t("none"),{d:nf(b.duration_h),t:loc(DATA.horizon)}))}</b>`;
  else if(r.wait_h<0.05)h=`<b class="ok">${esc(fill(t("now"),{t:loc(r.start)}))}</b>`;
  else h=`<b class="ok">${esc(fill(t("wait"),{t:loc(r.start),h:nf(r.wait_h),c:r.cost!=null?fill(t("cost"),{c:usd(r.cost)}):""}))}</b>`;
  if(r)h+=" "+esc(r.open_end?fill(t("open"),{t:loc(DATA.horizon)}):fill(t("until"),{t:loc(r.window_end)}));
  if((DATA.blocked_at_eta_by||[]).length)h+=`<br>${esc(fill(t("by"),{w:DATA.blocked_at_eta_by.map(x=>t(x)).join(", ")}))}`;
  const rs=r?Date.parse(r.start):null,re=r?Date.parse(r.end):null,sh=DATA.step_h*3600e3;
  const cells=DATA.steps.map(s=>{const a=Date.parse(s[0]);const inreq=rs!=null&&a+sh>rs&&a<re;
    return `<span class="${s[3]?"ok":"no"}${inreq?" req":""}" title="${esc(loc(s[0]))}"><b>${esc(loc(s[0]).slice(5,13).replace("-","/"))}</b>${nf(s[1])} m<br>${nf(s[2],0)} kn</span>`;}).join("");
  const nm=L==="tr"?DATA.location.name_tr:DATA.location.name;
  document.getElementById("out").innerHTML=`<div class="verdict">${h}</div><h2>${esc(fill(t("strip"),{n:nm,s:nf(DATA.step_h,0)}))}</h2><div class="wx">${cells}</div>`;
  document.getElementById("foot").innerHTML=`<p>${esc(t("note"))}</p><p>${esc(fill(t("srcs"),{t:loc(DATA.issued)}))}</p><p><a href="/api/window">/api/window</a> · <a href="https://github.com/Batimetrix/batimetrix/blob/main/opwindow.py" target="_blank" rel="noopener">opwindow.py</a></p>`;
}
async function run(){
  const g=id=>document.getElementById(id).value;
  const q=new URLSearchParams({loc:g("i_loc"),op:g("i_op"),dur:g("i_dur"),daylight:document.getElementById("i_day").checked?"1":"0",rate:g("i_rate")||"0"});
  if(g("i_hs"))q.set("hs",g("i_hs"));if(g("i_wind"))q.set("wind",g("i_wind"));
  const e=g("i_eta");if(e){const ms=Date.parse(e+":00Z")-tz()*3600e3;q.set("eta",new Date(ms).toISOString().slice(0,19)+"Z");}
  try{const r=await fetch("/api/window?"+q.toString());DATA=await r.json();}catch(err){}
  render();
}
function setLang(l){L=l;render();}
async function load(){try{const r=await fetch("/api/window?rate=25000");DATA=await r.json();}catch(e){}render();}
render();load();
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS)


ACT_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Report an actual time | BATIMETRIX</title>
<!--STYLE-->
<!--LCSS-->
<style>h2{font-size:18px;margin-top:28px;letter-spacing:-0.01em}
.plan{margin-top:14px;border-radius:16px;background:var(--panel);padding:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
.plan label{display:flex;flex-direction:column;font-size:12px;color:var(--mute);gap:4px}
.plan input,.plan select{font:inherit;font-size:14px;padding:8px 10px;border-radius:10px;border:1px solid #D2D2D7;background:#FFFFFF;color:var(--ink)}
.plan small{font-size:11px;color:var(--mute);min-height:14px}
.plan .chk{flex-direction:row;align-items:flex-start;gap:8px;font-size:13px;color:var(--ink);margin-top:14px}
.go{margin-top:14px;font-size:15px;padding:10px 18px;background:#1D1D1F;color:#FFFFFF;border-color:#1D1D1F}.go:disabled{opacity:.6}
.msg{margin-top:14px;padding:14px 16px;border-radius:14px;font-size:14px;line-height:1.5}
.msg.ok{background:var(--green-bg);color:#14532D}.msg.bad{background:var(--amber-bg);color:#5C3A00}
.msg ul{margin:6px 0 0 18px}
ul.pts{margin:8px 0 0 18px;font-size:13px}ul.pts li{margin-top:6px;line-height:1.45}
.est{margin-top:16px;padding:14px 16px;border-radius:14px;background:var(--panel);font-size:14px}</style>
</head>
<body>
<div class="wrap">
<header>
  <a class="logo" href="/">BATIMETRIX</a>
  <div class="hdr-r">
    <button class="btn" id="l_en" onclick="setLang('en')">EN</button>
    <button class="btn" id="l_tr" onclick="setLang('tr')">TR</button>
    <a class="btn" id="nav_bos" href="/bosphorus" data-t="bos">Bosphorus window</a>
    <a class="btn" id="nav_ice" href="/ice" data-t="ice">Ice window</a>
    <a class="btn" href="/" data-t="back">Back to the platform</a>
  </div>
</header>
<h1><span data-t="title">Report an actual time</span></h1>
<p class="sub" data-t="intro" style="white-space:normal"></p>
<div class="est" id="est"></div>
<form class="plan" id="actform" onsubmit="send(event)">
  <div class="grid">
    <label><span data-t="f_gate"></span><select id="gate" onchange="show()"></select></label>
    <label class="bos"><span data-t="f_dir"></span><select id="direction"></select></label>
    <label class="win"><span data-t="f_port"></span><input id="port" maxlength="5" placeholder="FIOUL" autocapitalize="characters"><small data-t="h_port"></small></label>
    <label><span data-t="f_zone"></span><select id="zone" onchange="preview()"></select></label>
    <label><span data-t="f_arr"></span><input type="datetime-local" id="arrived" oninput="preview()"><small id="arr_utc"></small></label>
    <label><span data-t="f_pass"></span><input type="datetime-local" id="passed" oninput="preview()"><small id="pass_utc"></small></label>
    <label><span data-t="f_type"></span><select id="ship_type"></select></label>
    <label><span data-t="f_len"></span><select id="length"></select></label>
    <label class="win"><span data-t="f_dwt"></span><select id="dwt"></select></label>
    <label class="win"><span data-t="f_ice"></span><select id="ice_class"></select></label>
    <label class="win"><span data-t="f_ib"></span><select id="icebreaker"></select></label>
    <label><span data-t="f_from"></span><select id="times_from"></select></label>
  </div>
  <p class="sub" id="defs" style="white-space:normal;margin-top:12px"></p>
  <label class="chk"><input type="checkbox" id="confirm"><span data-t="f_ok"></span></label>
  <button class="btn go" type="submit" id="go" data-t="send">Send the report</button>
  <div id="msg"></div>
</form>
<h2 data-t="why_h">What happens to a report</h2>
<ul class="pts" id="why"></ul>
<h2 data-t="priv_h">Privacy</h2>
<ul class="pts" id="priv"></ul>
<div class="foot" id="foot"></div>
</div>
<script>
const OPTS=/*OPTS*/;
const T={
 en:{title:"Report an actual time",back:"Back to the platform",bos:"Bosphorus window",ice:"Ice window",
  intro:"Did a ship you know of pass the Istanbul Strait, or arrive at a Finnish or Swedish winter port? Two times and a few choices take about two minutes. No account, no ship name: every report checks Tirion's estimate, and once there are enough, corrects it.",
  est:"Tirion's estimate today: about {d} days of waiting for one Bosphorus passage (latest published report: {date}). Your report tests this figure.",
  est_stale:" The latest report is {a} days old, so a fresh actual time is especially useful.",
  f_gate:"Gate",f_dir:"Direction",f_port:"Winter port (UN/LOCODE)",h_port:"5 letters, e.g. FIOUL (Oulu), SELLA (Luleå)",
  f_zone:"Times entered in",f_arr:"Arrived at the gate",f_pass:"Passed the gate",f_type:"Ship type",f_len:"Length overall",
  f_dwt:"Deadweight",f_ice:"Ice class",f_ib:"Icebreaker assistance",f_from:"Where the times come from",
  f_ok:"I entered no ship name, IMO or MMSI number, call sign or personal name (the form has no field for them).",
  z_utc:"UTC",z_ist:"Istanbul time (UTC+3)",z_fi:"Finland time (UTC+2)",utc:"In UTC: {t}",
  d_bos:"Arrived = reached the anchorage or reporting point and started waiting. Passed = started the transit.",
  d_win:"Arrived = reached the port's approach or the ice edge. Passed = berthed.",
  send:"Send the report",sending:"Checking…",
  ok:"Received as report #{n}. Within a few minutes Tirion compares it with what it estimated for that day and writes the result on the report's public page:",
  bad:"Not sent yet. Please fix:",off:"The site form is not switched on yet. You can send the same report through GitHub (needs a free account):",
  fail:"The report could not be passed on just now ({e}). Please try again later, or use the GitHub form:",
  why_h:"What happens to a report",priv_h:"Privacy",
  why:["The report becomes an ACT event (DCSA's word for an actual time) and is compared with the delay Tirion would have estimated that day.","Each report is public on GitHub as \"reported, not verified\", with Tirion's comparison.","From 5 Bosphorus reports in 120 days, Tirion learns the share of the reported round-trip delay that one passage takes, inside fixed bounds; if that makes any of its daily self-tests fail, the change is rolled back by itself."],
  priv:["No ship name, IMO or MMSI number, call sign or person, and no free-text field: only the choices and times above.","A report that is incomplete, or holds something like an IMO or MMSI number, is refused here and never reaches a public page.","No account is needed and Tirion keeps neither your identity nor your IP address (the host keeps its own standard access logs)."],
  gh:"Prefer GitHub? The same form as a GitHub issue",
  o:{}},
 tr:{title:"Gerçekleşen saati bildirin",back:"Platforma dön",bos:"Boğaz penceresi",ice:"Buz penceresi",
  intro:"Bildiğiniz bir gemi İstanbul Boğazı'nı geçti mi, ya da bir Fin veya İsveç kış limanına vardı mı? İki saat ve birkaç seçim, yaklaşık iki dakika. Hesap yok, gemi adı yok: her bildirim Tirion'un tahminini sınar, yeterince birikince de onu düzeltir.",
  est:"Tirion'un bugünkü tahmini: tek Boğaz geçişi için yaklaşık {d} gün bekleme (yayımlanan son rapor: {date}). Bildiriminiz bu rakamı sınar.",
  est_stale:" Son rapor {a} gün önceye ait; bu yüzden taze bir gerçekleşen saat özellikle değerli.",
  f_gate:"Kapı",f_dir:"Yön",f_port:"Kış limanı (UN/LOCODE)",h_port:"5 harf, ör. FIOUL (Oulu), SELLA (Luleå)",
  f_zone:"Saatleri hangi saatle giriyorsunuz",f_arr:"Kapıya varış",f_pass:"Kapıdan geçiş",f_type:"Gemi tipi",f_len:"Tam boy",
  f_dwt:"Dedveyt",f_ice:"Buz sınıfı",f_ib:"Buzkıran yardımı",f_from:"Saatlerin kaynağı",
  f_ok:"Gemi adı, IMO veya MMSI numarası, çağrı işareti ya da kişi adı girmedim (formda bunlar için alan yok).",
  z_utc:"UTC",z_ist:"Türkiye saati (TSİ, UTC+3)",z_fi:"Finlandiya saati (UTC+2)",utc:"UTC olarak: {t}",
  d_bos:"Varış = demir yerine ya da rapor noktasına ulaşıp beklemeye başladığı an. Geçiş = geçişe başladığı an.",
  d_win:"Varış = limanın yaklaşma alanına ya da buz kenarına ulaştığı an. Geçiş = rıhtıma yanaştığı an.",
  send:"Bildirimi gönder",sending:"Kontrol ediliyor…",
  ok:"#{n} numaralı bildirim olarak alındı. Birkaç dakika içinde Tirion bunu o gün için tahmin ettiği gecikmeyle karşılaştırıp sonucu bildirimin herkese açık sayfasına yazacak:",
  bad:"Henüz gönderilmedi. Lütfen düzeltin:",off:"Site formu henüz açılmadı. Aynı bildirimi GitHub üzerinden gönderebilirsiniz (ücretsiz hesap gerekir):",
  fail:"Bildirim şu an iletilemedi ({e}). Lütfen biraz sonra tekrar deneyin ya da GitHub formunu kullanın:",
  why_h:"Bildirime ne oluyor",priv_h:"Gizlilik",
  why:["Bildirim bir ACT olayına (DCSA dilinde gerçekleşen saat) dönüşür ve Tirion'un o gün tahmin edeceği gecikmeyle karşılaştırılır.","Her bildirim GitHub'da \"bildirildi, doğrulanmadı\" etiketiyle, Tirion'un karşılaştırmasıyla birlikte herkese açıktır.","120 gün içinde 5 Boğaz bildirimi birikince Tirion, bildirilen gidiş-dönüş gecikmesinin tek geçişe düşen payını sabit sınırlar içinde öğrenir; bu değişiklik günlük öz-testlerinden birini bozarsa kendiliğinden geri alınır."],
  priv:["Gemi adı, IMO veya MMSI numarası, çağrı işareti ya da kişi yok; serbest metin alanı da yok: yalnızca yukarıdaki seçimler ve saatler.","Eksik ya da IMO veya MMSI numarasına benzeyen bir şey içeren bildirim burada reddedilir, hiçbir herkese açık sayfaya ulaşmaz.","Hesap gerekmez; Tirion kimliğinizi de IP adresinizi de saklamaz (barındırma hizmeti kendi standart erişim kayıtlarını tutar)."],
  gh:"GitHub'ı mı tercih edersiniz? Aynı form GitHub issue'su olarak",
  o:{"Istanbul Strait (Bosphorus): transit":"İstanbul Boğazı: geçiş","Finnish or Swedish winter port: arrival":"Fin veya İsveç kış limanı: varış",
   "Southbound (Black Sea to Marmara)":"Güneye (Karadeniz'den Marmara'ya)","Northbound (Marmara to Black Sea)":"Kuzeye (Marmara'dan Karadeniz'e)",
   "Crude oil tanker":"Ham petrol tankeri","Product or chemical tanker":"Ürün veya kimyasal tankeri","LNG or LPG carrier":"LNG veya LPG gemisi",
   "Bulk carrier":"Dökme yük gemisi","General cargo":"Genel kargo","Container ship":"Konteyner gemisi","Other":"Diğer",
   "Under 150 m":"150 m altı","300 m or more":"300 m ve üzeri","Under 2,000 t":"2.000 t altı","2,000-3,999 t":"2.000–3.999 t",
   "4,000-9,999 t":"4.000–9.999 t","10,000 t or more":"10.000 t ve üzeri","III or none":"III veya yok",
   "Yes, the ship was assisted":"Evet, gemiye yardım edildi","No, it was not needed":"Hayır, gerekmedi","No, the ship was not eligible":"Hayır, gemi uygun değildi",
   "On board or own fleet record":"Gemideki ya da kendi filo kaydımız","Agent or operator record":"Acente ya da operatör kaydı",
   "Public information (AIS site, press)":"Açık bilgi (AIS sitesi, basın)"}}};
let L=(new URLSearchParams(location.search).get("lang"))||(((navigator.language||"").toLowerCase().slice(0,2))==="tr"?"tr":"en");
if(!T[L])L="en";
let BOS=null,SENT=null,ZONE=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const fill=(s,o)=>s.replace(/\{(\w+)\}/g,(m,k)=>o[k]!=null?o[k]:m);
const on=k=>(T[L].o&&T[L].o[k])||k;
const ZONES={utc:0,ist:3,fi:2};
function fillSel(id,list){const e=document.getElementById(id),v=e.value;
  e.innerHTML=(id==="gate"?"":`<option value="">–</option>`)+list.map(x=>`<option value="${esc(x)}">${esc(on(x))}</option>`).join("");
  if(v)e.value=v;}
function toUtc(v){if(!v)return "";const ms=Date.parse(v+":00Z");if(isNaN(ms))return "";
  return new Date(ms-ZONES[document.getElementById("zone").value]*3600000).toISOString().slice(0,16).replace("T"," ");}
function preview(){[["arrived","arr_utc"],["passed","pass_utc"]].forEach(([a,b])=>{const u=toUtc(document.getElementById(a).value);
  document.getElementById(b).textContent=u?fill(t("utc"),{t:u}):"";});}
function isBos(){return OPTS.gate.indexOf(document.getElementById("gate").value)===0;}
function show(){const b=isBos();document.querySelectorAll(".bos").forEach(e=>e.style.display=b?"":"none");
  document.querySelectorAll(".win").forEach(e=>e.style.display=b?"none":"");
  document.getElementById("defs").textContent=t(b?"d_bos":"d_win");
  if(!ZONE)document.getElementById("zone").value=b&&L==="tr"?"ist":"utc";preview();}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_bos").href="/bosphorus?lang="+L;document.getElementById("nav_ice").href="/ice?lang="+L;
  ["gate","direction","ship_type","length","dwt","ice_class","icebreaker","times_from"].forEach(k=>fillSel(k,OPTS[k]));
  const z=document.getElementById("zone"),zv=z.value;
  z.innerHTML=["utc","ist","fi"].map(k=>`<option value="${k}">${esc(t("z_"+k))}</option>`).join("");if(zv)z.value=zv;
  document.getElementById("why").innerHTML=t("why").map(x=>`<li>${esc(x)}</li>`).join("");
  document.getElementById("priv").innerHTML=t("priv").map(x=>`<li>${esc(x)}</li>`).join("");
  document.getElementById("foot").innerHTML=`<p><a href="${esc(OPTS.form)}" target="_blank" rel="noopener">${esc(t("gh"))}</a> · <a href="/api/act">/api/act</a> · <a href="https://github.com/Batimetrix/batimetrix/blob/main/act_intake.py" target="_blank" rel="noopener">act_intake.py</a></p>`;
  const q=BOS&&BOS.queue,rt=q&&q.round_trip;
  document.getElementById("est").style.display=rt?"":"none";
  if(rt)document.getElementById("est").textContent=fill(t("est"),{d:Number(q.per_passage_days).toLocaleString(L==="tr"?"tr-TR":"en-GB",{maximumFractionDigits:1}),date:rt.date})+(q.stale?fill(t("est_stale"),{a:q.age_days}):"");
  show();showMsg();
}
function payload(){const g=id=>document.getElementById(id).value,b=isBos();
  return {gate:g("gate"),direction:b?g("direction"):"Not applicable",port:b?"":g("port").trim().toUpperCase(),
    arrived:toUtc(g("arrived")),passed:toUtc(g("passed")),ship_type:g("ship_type"),length:g("length"),
    dwt:b?"Not applicable":g("dwt"),ice_class:b?"Not applicable":g("ice_class"),icebreaker:b?"Not applicable":g("icebreaker"),
    times_from:g("times_from"),confirm:document.getElementById("confirm").checked};}
async function post(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  let d={};try{d=await r.json();}catch(e){}return [r.status,d];}
async function send(ev){ev.preventDefault();const go=document.getElementById("go");go.disabled=true;go.textContent=t("sending");
  try{const p=payload();let [s,d]=await post("/api/act/check",p);
    if(s===200)[s,d]=await post("/api/act/report",p);SENT={s,d};}
  catch(e){SENT={s:0,d:{error:"network"}};}
  go.disabled=false;go.textContent=t("send");showMsg();}
function showMsg(){const m=document.getElementById("msg");if(!SENT){m.innerHTML="";return;}const {s,d}=SENT;
  const gh=`<a href="${esc(OPTS.form)}" target="_blank" rel="noopener">GitHub</a>`;
  if(d.ok)m.innerHTML=`<div class="msg ok">${esc(fill(t("ok"),{n:d.issue}))} <a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.url)}</a></div>`;
  else if(d.problems)m.innerHTML=`<div class="msg bad">${esc(t("bad"))}<ul>${(L==="tr"?d.problems_tr:d.problems).map(x=>`<li>${esc(x)}</li>`).join("")}</ul></div>`;
  else if(d.error==="site_form_off")m.innerHTML=`<div class="msg bad">${esc(t("off"))} ${gh}</div>`;
  else m.innerHTML=`<div class="msg bad">${esc(fill(t("fail"),{e:d.error||s}))} ${gh}</div>`;}
function setLang(l){L=l;render();}
document.getElementById("zone").addEventListener("change",()=>{ZONE=1;});
async function load(){try{const r=await fetch("/api/bosphorus");BOS=await r.json();}catch(e){}render();}
render();load();
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE).replace("<!--LCSS-->", _LCSS)


def _act_opts():
    import act_intake as ai
    return {"gate": list(ai.GATES), "direction": [x for x in ai.DIRS if x != "Not applicable"],
            "ship_type": list(ai.TYPES), "length": list(ai.LENGTHS),
            "dwt": [x for x in ai.DWTS if x != "Not applicable"], "ice_class": [x for x in ai.ICE if x != "Not applicable"],
            "icebreaker": [x for x in ai.IB if x != "Not applicable"], "times_from": list(ai.FROM), "form": ai.FORM_URL}


ACT_PAGE = ACT_PAGE.replace("/*OPTS*/", json.dumps(_act_opts(), ensure_ascii=False).replace("</", "<\\/"))
