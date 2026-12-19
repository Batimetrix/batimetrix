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
ais-baltic branch, written by arrivals_baltic.py), without ship identities.

app2.py turns them on with:  import bulletin; bulletin.register(app, limiter, ROUTES)
"""
import json
import os
import threading
import time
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
CHILE_URL = os.environ.get(
    "CHILE_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/chile-data/latest.json")
CHILE_CACHE_S = 1800
BALTIC_CACHE_S = 900          # re-read the Baltic feed at most every 15 min
BALTIC_TIMEOUT_S = 6
BLACK_CACHE_S = 600           # Black Sea results are worked out again at most every 10 min
BS_DWT, BS_SPEED = 8000, 12.0  # the departure log's reference ship
WINDOW_H = 24
MEANINGFUL_PTS = 1.0          # a smaller difference is inside the model's error: "any time"
FAR_GAIN_PTS = 3.0            # worth mentioning a later OTD when it saves at least this much
ICE_LIMIT = 0.15              # sea-ice cover the model does not handle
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
          "arrivals": {"t": 0.0, "data": None, "err": None},
          "chile": {"t": 0.0, "data": None, "err": None}}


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


def baltic(now_ts, feed=None):
    if feed is None:
        feed, err = _baltic_feed(time.time())
    else:
        err = None
    if not feed:
        return {"sea": "baltic", "routes": [], "error": err or "no Baltic feed yet"}
    issued = _ts(feed.get("issued_utc"))
    age_h = None if issued is None else round((now_ts - issued) / 3600.0, 1)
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
        if (_f(r.get("ice_max")) or 0) > ICE_LIMIT:
            notes.append("ice")
        if r.get("cut_at_model_edge"):
            notes.append("cut")
        out.append(dict(_iso_fields(s), key=r.get("key"), direction="out",
                        from_name=r.get("from_name") or r.get("from"), to_name=r.get("to_name") or r.get("to"),
                        from_code=r.get("from"), to_code=r.get("to"), route_nm=_f(r.get("route_nm")),
                        ice_max=_f(r.get("ice_max")), warnings=[], notes=notes,
                        fuel_calm_t=round(REF_KG_NM * _f(r.get("route_nm")) / 1000.0, 2) if _f(r.get("route_nm")) else None,
                        ets_share=ets_share(r.get("from"), r.get("to")), co2_per_fuel=CO2_PER_FUEL))
    out.sort(key=lambda r: (-r["gain24"] if "ice" not in r["notes"] else 99, r["from_name"]))
    return {"sea": "baltic", "forecast_utc": feed.get("issued_utc"), "age_h": age_h,
            "stale": age_h is not None and age_h > STALE_H,
            "wind_run": next((r.get("wind_run") for r in feed.get("routes", []) if r.get("wind_run")), None),
            "step_h": feed.get("step_h", 1), "ref": {"len_m": feed.get("ref_len_m"), "speed_kn": feed.get("ref_speed_kn")},
            "source": feed.get("sources"), "routes": out, "error": err}


def bulletin(routes_meta=None, now_ts=None):
    now_ts = time.time() if now_ts is None else now_ts
    seas = []
    for fn in (lambda: black_sea(now_ts, routes_meta), lambda: baltic(now_ts)):
        try:
            seas.append(fn())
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
    out["ports"] = [{k: v for k, v in p.items() if k != "steps"} for p in data["ports"]]
    return {"outlook": out, "error": None}


def register(app, limiter, routes_meta):
    from flask import Response, jsonify

    def api_bulletin():
        resp = jsonify(bulletin(routes_meta))
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp

    def page_bulletin():
        return Response(PAGE, mimetype="text/html")

    def api_arrivals():
        resp = jsonify(arrivals_report())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_arrivals():
        return Response(ARRIVALS_PAGE, mimetype="text/html")

    def api_chile():
        resp = jsonify(chile_outlook())
        resp.headers["Cache-Control"] = "public, max-age=600"
        return resp

    def page_chile():
        return Response(CHILE_PAGE, mimetype="text/html")

    app.add_url_rule("/api/bulletin", "api_bulletin", limiter.limit("30 per minute")(api_bulletin))
    app.add_url_rule("/bulletin", "page_bulletin", limiter.limit("60 per minute")(page_bulletin))
    app.add_url_rule("/api/arrivals", "api_arrivals", limiter.limit("30 per minute")(api_arrivals))
    app.add_url_rule("/arrivals", "page_arrivals", limiter.limit("60 per minute")(page_arrivals))
    app.add_url_rule("/api/chile", "api_chile", limiter.limit("30 per minute")(api_chile))
    app.add_url_rule("/chile", "page_chile", limiter.limit("60 per minute")(page_chile))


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
 en:{title:"Departure bulletin",back:"Back to the platform",arr:"Early arrivals",loading:"Loading…",
  intro:"For each route: what leaving now costs, the best departure inside your slack, and what that is worth. The figures are extra voyage time against calm water at a constant engine setting, which is also extra fuel; a negative figure means currents or following weather help.",
  s_slack:"Slack: hours the ship can wait at no cost",s_day:"Ship time, EUR/day",s_fuel_bs:"Fuel, Black Sea, EUR/t",s_fuel_bal:"Fuel, Baltic (0.1 % S), EUR/t",
  key:"Waiting is only free inside the ship's slack: hours it would otherwise spend waiting at the destination (berth or cargo not ready, laycan later). Outside it, ship time usually costs far more than the fuel saved, so set the slack you really have. The prices are examples; enter your own.",
  f1:"Decision support only. The master remains responsible for the voyage. Differences under 1 point are within the model's error and are shown as \"any time\".",
  f2:"Black Sea: a reference ship of 8,000 DWT at 12 kn, departures every 3 hours, with Copernicus Marine waves and currents and ECMWF wind. Baltic: a 140 m ship at 12 kn, departures every hour, on the busiest routes from Finnish port calls; sea ice is not modelled, so routes in ice are marked and not ranked.",
  f3:"Money: the reference ship burns 58 kg of fuel per mile in calm water (EU MRV 2025 median for general cargo ships, scaled to 12 kn); EU ETS at EUR 86.22/t CO2 (3.151 t CO2 per t fuel), 100 % between EEA ports and 50 % with one end outside. Break-even: the ship's day cost below which waiting pays even without slack.",
  bs:"Black Sea",bal:"Baltic Sea",route:"Route",now:"Leave now",bsl:"Best within slack",gain:"Saves",adv:"Advice",
  otd:"Best in forecast",curve:"Next days",notes:"Notes",wait:"Wait until",nowa:"Leave now / any time",
  pts:"pts",fc:"forecast",wind:"wind run",gen:"Updated",age:"h old",stale:"This Baltic forecast is older than 30 hours; the next run will replace it.",
  ice:"sea ice",cut:"route partly outside model",warn:"NAVAREA",none:"No routes with forecast data right now.",
  src:"Sources",hs:"max wave",slot:"slot",nofeed:"Baltic forecast not available right now.",gw:"In force in the area:",
  noslack:(h,c,b)=>`Without slack: ${h} h of ship time ≈ ${c}; pays only below ${b}/day`,more:"More slack would help:"},
 tr:{title:"Kalkış bülteni",back:"Platforma dön",arr:"Erken varışlar",loading:"Yükleniyor…",
  intro:"Her rota için: şimdi kalkmanın maliyeti, zaman payınız içindeki en iyi kalkış saati ve bunun parasal değeri. Rakamlar sakin denize göre ekstra sefer süresidir; sabit makine ayarında bu aynı zamanda ekstra yakıttır. Eksi değer, akıntının ya da arkadan gelen havanın yardım ettiği anlamına gelir.",
  s_slack:"Zaman payı: geminin bedelsiz bekleyebileceği saat",s_day:"Gemi zamanı, €/gün",s_fuel_bs:"Yakıt, Karadeniz, €/t",s_fuel_bal:"Yakıt, Baltık (%0,1 S), €/t",
  key:"Beklemek yalnızca geminin zaman payı içinde bedavadır: gemi varış limanında zaten bekleyecekse (rıhtım ya da yük hazır değilse, laycan daha geçse). Payın dışında gemi zamanı çoğu zaman kazanılan yakıttan çok daha pahalıdır; bu yüzden gerçek payınızı seçin. Fiyatlar örnektir; kendi rakamlarınızı girin.",
  f1:"Yalnızca karar desteğidir; seferin sorumluluğu kaptandadır. 1 puandan küçük farklar modelin hata payı içindedir ve \"her saat uygun\" diye gösterilir.",
  f2:"Karadeniz: 12 knot hızda 8.000 DWT referans gemi, 3 saatte bir kalkış; Copernicus Marine dalga ve akıntı, ECMWF rüzgâr. Baltık: 12 knot hızda 140 m gemi, saatte bir kalkış; Finlandiya liman kayıtlarındaki en yoğun rotalar. Deniz buzu modellenmiyor; buzlu rotalar işaretlenir ve sıralamaya girmez.",
  f3:"Para: referans gemi sakin denizde mil başına 58 kg yakıt yakar (AB MRV 2025 genel kargo gemisi medyanı, 12 knota ölçeklenmiş); AB ETS 86,22 €/t CO2 (t yakıt başına 3,151 t CO2), iki AEA limanı arası %100, bir ucu dışarıdaysa %50. Başa baş: geminin bunun altında bir günlük maliyeti varsa, pay olmadan beklemek de kârlıdır.",
  bs:"Karadeniz",bal:"Baltık Denizi",route:"Rota",now:"Şimdi kalkış",bsl:"Pay içinde en iyi",gain:"Kazanç",adv:"Öneri",
  otd:"Tahmindeki en iyi",curve:"Önümüzdeki günler",notes:"Notlar",wait:"Bekle:",nowa:"Şimdi / her saat uygun",
  pts:"puan",fc:"tahmin",wind:"rüzgâr",gen:"Güncellendi",age:"saat önce",stale:"Bu Baltık tahmini 30 saatten eski; bir sonraki çalışma yenileyecek.",
  ice:"deniz buzu",cut:"rota kısmen model dışında",warn:"NAVAREA",none:"Şu an tahmin verisi olan rota yok.",
  src:"Kaynaklar",hs:"maks. dalga",slot:"saat",nofeed:"Baltık tahmini şu an alınamıyor.",gw:"Bölgede yürürlükte:",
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
  (r.notes||[]).forEach(n=>h+=`<span class="tag ${n==="ice"?"ice":""}">${t(n)}${n==="ice"&&r.ice_max!=null?" "+Math.round(r.ice_max*100)+"%":""}</span>`);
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
  return h+"</tbody></table></div></section>";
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
<p class="sub t" id="gen" style="margin-top:6px"></p>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot">
  <p data-t="m1"></p>
  <p data-t="m2"></p>
  <p>Sources: Fintraffic / digitraffic.fi, license CC 4.0 BY (AIS, port calls); EMSA THETIS-MRV (fuel per ship).</p>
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
  m2:"Limits: AIS snapshots are minutes to hours apart, so waits are estimates; passenger ships and ro-pax are not in the sample. A wait can have causes speed cannot change (ice, weather, orders, inspection), and charter terms often reward arriving first."},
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
  m2:"Sınırlar: AIS anlık görüntüleri dakikalar ile saatler arası aralıklı, bu yüzden beklemeler tahmindir; yolcu ve ro-pax gemileri örnekte yok. Beklemenin hızla değişmeyen nedenleri olabilir (buz, hava, talimat, denetim) ve sözleşmeler çoğu zaman önce varmayı ödüllendirir."}};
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
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  document.getElementById("l_en").classList.toggle("on",L==="en");
  document.getElementById("l_tr").classList.toggle("on",L==="tr");
  document.getElementById("nav_other").href="/bulletin?lang="+L;
  if(DATA)document.getElementById("out").innerHTML=body();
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
<div class="foot">
  <p data-t="m1"></p>
  <p data-t="m2"></p>
  <p><span data-t="official"></span> <a href="https://sitport.directemar.cl/#/general" target="_blank" rel="noopener">SITPORT (DIRECTEMAR)</a></p>
  <p>E.U. Copernicus Marine Service Information. Calibration: Camport report (via MundoMaritimo, Aug 2021); AFP 2021; SIOP 2024.</p>
</div>
</div>
<script>
const T={
 en:{title:"Chile: port-closure risk",exp:"experimental",back:"Back to the platform",bul:"Departure bulletin",loading:"Loading…",
  intro:"Chilean ports close when swell makes berthing unsafe. For each port: the significant wave height just offshore in the Copernicus Marine 10-day forecast, against the port's own threshold. One offshore threshold of about 2.3 m reproduced the ranking of yearly closure days of 10 exposed ports (rank correlation 0.93, without tuning on the port itself); Valparaiso, behind its breakwater, has its own.",
  open:"open",watch:"watch (within 0.3 m)",closed:"closure likely",port:"Port",now:"Now",next:"Next change",days:"Next 10 days (UTC)",x:"Threshold offshore",cy:"Closure days/yr",
  reopen:"reopens",close:"closes",none:"no change in the forecast",gen:"Forecast of",nyet:"The first outlook is made by the next run. Come back later.",nreach:"The outlook could not be read right now.",
  m1:"Method: closure likely when the wave height off the port reaches its threshold, calibrated on published yearly closure days (Camport 2021) with the Copernicus 2016-2021 reanalysis. Wave direction, period and wind are not used yet.",
  m2:"Not yet validated day by day. Decision support only: the port captain's decision is the official status.",official:"Official port status:"},
 tr:{title:"Şili: liman kapanma riski",exp:"deneysel",back:"Platforma dön",bul:"Kalkış bülteni",loading:"Yükleniyor…",
  intro:"Şili limanları dalga yanaşmayı tehlikeli hâle getirince kapanır. Her liman için: Copernicus Marine 10 günlük tahminindeki açık deniz dalga yüksekliği, limanın kendi eşiğine göre. Yaklaşık 2,3 metrelik tek bir açık deniz eşiği, açıktaki 10 limanın yıllık kapanma günü sıralamasını yeniden üretti (sıra korelasyonu 0,93; limanın kendi verisiyle ayar yapılmadan). Mendirek arkasındaki Valparaíso'nun kendi eşiği var.",
  open:"açık",watch:"izle (0,3 m yakın)",closed:"kapanma olası",port:"Liman",now:"Şimdi",next:"Sıradaki değişim",days:"Önümüzdeki 10 gün (UTC)",x:"Açık deniz eşiği",cy:"Yılda kapalı gün",
  reopen:"açılır",close:"kapanır",none:"tahminde değişim yok",gen:"Tahmin zamanı",nyet:"İlk tahmin bir sonraki çalışmada üretilecek. Sonra tekrar bakın.",nreach:"Tahmin şu an okunamadı.",
  m1:"Yöntem: liman açığındaki dalga yüksekliği limanın eşiğine ulaşınca kapanma olası sayılır; eşikler yayımlanmış yıllık kapanma günlerine (Camport 2021) Copernicus 2016-2021 yeniden analiziyle kalibre edildi. Dalga yönü, periyodu ve rüzgâr henüz kullanılmıyor.",
  m2:"Henüz gün gün doğrulanmadı. Yalnızca karar desteğidir: resmî durum liman başkanlığının kararıdır.",official:"Resmî liman durumu:"},
 es:{title:"Chile: riesgo de cierre de puertos",exp:"experimental",back:"Volver a la plataforma",bul:"Boletín de salidas",loading:"Cargando…",
  intro:"Los puertos de Chile se cierran cuando las marejadas hacen inseguro el atraque. Para cada puerto: la altura significativa de ola frente al puerto en el pronóstico de 10 días de Copernicus Marine, comparada con el umbral propio del puerto. Un único umbral mar afuera de unos 2,3 m reprodujo el orden de los días de cierre anuales de 10 puertos expuestos (correlación de rangos 0,93, sin ajustar con el propio puerto); Valparaíso, protegido por su molo, tiene uno propio.",
  open:"abierto",watch:"vigilar (a 0,3 m)",closed:"cierre probable",port:"Puerto",now:"Ahora",next:"Próximo cambio",days:"Próximos 10 días (UTC)",x:"Umbral mar afuera",cy:"Días de cierre/año",
  reopen:"reabre",close:"cierra",none:"sin cambio en el pronóstico",gen:"Pronóstico de",nyet:"El primer pronóstico se genera en la próxima ejecución. Vuelva más tarde.",nreach:"No se pudo leer el pronóstico ahora.",
  m1:"Método: cierre probable cuando la altura de ola frente al puerto alcanza su umbral, calibrado con los días de cierre anuales publicados (Camport 2021) y el reanálisis Copernicus 2016-2021. Aún no se usan la dirección, el período ni el viento.",
  m2:"Aún no validado día a día. Solo apoyo a la decisión: el estado oficial lo decide la Capitanía de Puerto.",official:"Estado oficial de los puertos:"}};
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
      <td class="num hide-s">${num(p.x_m,2)} m</td><td class="num hide-s">${num(p.camport_days_per_year)}</td></tr>`;
  });
  return h+`</tbody></table></div>`;
}
function render(){
  document.documentElement.lang=L;
  document.querySelectorAll("[data-t]").forEach(e=>e.textContent=t(e.dataset.t));
  ["en","tr","es"].forEach(x=>document.getElementById("l_"+x).classList.toggle("on",L===x));
  document.getElementById("nav_bul").href="/bulletin?lang="+(L==="tr"?"tr":"en");
  if(DATA)document.getElementById("out").innerHTML=body();
}
function setLang(l){L=l;render();}
async function load(){try{const r=await fetch("/api/chile");DATA=await r.json();}catch(e){DATA={outlook:null,error:"x"};}render();}
render();load();setInterval(load,30*60*1000);
</script>
</body>
</html>
""".replace("<!--STYLE-->", _STYLE)
