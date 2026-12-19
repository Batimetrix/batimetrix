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

_lock = threading.Lock()
_cache = {"black": (None, None), "baltic": {"t": 0.0, "data": None, "err": None},
          "arrivals": {"t": 0.0, "data": None, "err": None}}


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
        "curve": [[d["t"], d["extra"]] for d in deps],
        "_best24": best24,
    }


def _iso_fields(s):
    for k in ("now", "best24", "otd"):
        s[k]["t"] = _iso(s[k]["t"])
    s["curve"] = [[_iso(t), round(x, 2)] for t, x in s["curve"]]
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
            out.append(dict(_iso_fields(s), key=rkey, direction=direction, from_name=a, to_name=b,
                            warnings=warn, notes=notes))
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
                        ice_max=_f(r.get("ice_max")), warnings=[], notes=notes))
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
            "seas": seas}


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

    app.add_url_rule("/api/bulletin", "api_bulletin", limiter.limit("30 per minute")(api_bulletin))
    app.add_url_rule("/bulletin", "page_bulletin", limiter.limit("60 per minute")(page_bulletin))
    app.add_url_rule("/api/arrivals", "api_arrivals", limiter.limit("30 per minute")(api_arrivals))
    app.add_url_rule("/arrivals", "page_arrivals", limiter.limit("60 per minute")(page_arrivals))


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
<p class="sub" data-t="intro">For each route: what leaving now costs, the best departure hour in the next 24 hours, and the best hour in the whole forecast. The figures are extra voyage time against calm water at a constant engine setting, which is also extra fuel; a negative figure means currents or following weather help.</p>
<p class="sub t" id="gen" style="margin-top:6px"></p>
<div id="out"><p class="sub" style="margin-top:20px" data-t="loading">Loading…</p></div>
<div class="foot">
  <p data-t="f1">Decision support only. The master remains responsible for the voyage. Differences under 1 point are within the model's error and are shown as "any time".</p>
  <p data-t="f2">Black Sea: a reference ship of 8,000 DWT at 12 kn, departures every 3 hours, with Copernicus Marine waves and currents and ECMWF wind. Baltic: a 140 m ship at 12 kn, departures every hour, on the busiest routes from Finnish port calls; sea ice is not modelled, so routes in ice are marked and not ranked.</p>
  <p id="src"></p>
</div>
</div>
<script>
const T={
 en:{title:"Departure bulletin",back:"Back to the platform",arr:"Early arrivals",loading:"Loading…",
  intro:"For each route: what leaving now costs, the best departure hour in the next 24 hours, and the best hour in the whole forecast. The figures are extra voyage time against calm water at a constant engine setting, which is also extra fuel; a negative figure means currents or following weather help.",
  f1:"Decision support only. The master remains responsible for the voyage. Differences under 1 point are within the model's error and are shown as \"any time\".",
  f2:"Black Sea: a reference ship of 8,000 DWT at 12 kn, departures every 3 hours, with Copernicus Marine waves and currents and ECMWF wind. Baltic: a 140 m ship at 12 kn, departures every hour, on the busiest routes from Finnish port calls; sea ice is not modelled, so routes in ice are marked and not ranked.",
  bs:"Black Sea",bal:"Baltic Sea",route:"Route",now:"Leave now",b24:"Best in 24 h",gain:"Saves",adv:"Advice",
  otd:"Best in forecast",curve:"Next days",notes:"Notes",wait:"Wait until",nowa:"Any time",later:"Flexible? Wait",
  pts:"pts",fc:"forecast",wind:"wind run",gen:"Updated",age:"h old",stale:"This Baltic forecast is older than 30 hours; the next run will replace it.",
  ice:"sea ice",cut:"route partly outside model",warn:"NAVAREA",none:"No routes with forecast data right now.",
  src:"Sources",hs:"max wave",slot:"slot",nofeed:"Baltic forecast not available right now.",gw:"In force in the area:"},
 tr:{title:"Kalkış bülteni",back:"Platforma dön",arr:"Erken varışlar",loading:"Yükleniyor…",
  intro:"Her rota için: şimdi kalkmanın maliyeti, önümüzdeki 24 saatteki en iyi kalkış saati ve tüm tahmindeki en iyi saat. Rakamlar sakin denize göre ekstra sefer süresidir; sabit makine ayarında bu aynı zamanda ekstra yakıttır. Eksi değer, akıntının ya da arkadan gelen havanın yardım ettiği anlamına gelir.",
  f1:"Yalnızca karar desteğidir; seferin sorumluluğu kaptandadır. 1 puandan küçük farklar modelin hata payı içindedir ve \"her saat uygun\" diye gösterilir.",
  f2:"Karadeniz: 12 knot hızda 8.000 DWT referans gemi, 3 saatte bir kalkış; Copernicus Marine dalga ve akıntı, ECMWF rüzgâr. Baltık: 12 knot hızda 140 m gemi, saatte bir kalkış; Finlandiya liman kayıtlarındaki en yoğun rotalar. Deniz buzu modellenmiyor; buzlu rotalar işaretlenir ve sıralamaya girmez.",
  bs:"Karadeniz",bal:"Baltık Denizi",route:"Rota",now:"Şimdi kalkış",b24:"24 saatte en iyi",gain:"Kazanç",adv:"Öneri",
  otd:"Tahmindeki en iyi",curve:"Önümüzdeki günler",notes:"Notlar",wait:"Bekle:",nowa:"Her saat uygun",later:"Esnekseniz bekleyin:",
  pts:"puan",fc:"tahmin",wind:"rüzgâr",gen:"Güncellendi",age:"saat önce",stale:"Bu Baltık tahmini 30 saatten eski; bir sonraki çalışma yenileyecek.",
  ice:"deniz buzu",cut:"rota kısmen model dışında",warn:"NAVAREA",none:"Şu an tahmin verisi olan rota yok.",
  src:"Kaynaklar",hs:"maks. dalga",slot:"saat",nofeed:"Baltık tahmini şu an alınamıyor.",gw:"Bölgede yürürlükte:"}};
let L=(new URLSearchParams(location.search).get("lang"))||((navigator.language||"").toLowerCase().startsWith("tr")?"tr":"en");
if(!T[L])L="en";
let DATA=null;
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const t=k=>(T[L]&&T[L][k])||T.en[k]||k;
const pct=x=>x==null?"–":(x>0?"+":"")+x.toFixed(1)+"%";
function when(iso){const d=new Date(iso);const dd=String(d.getUTCDate()).padStart(2,"0"),mm=String(d.getUTCMonth()+1).padStart(2,"0"),hh=String(d.getUTCHours()).padStart(2,"0");return dd+"."+mm+" "+hh+":00";}
function spark(r){
  const c=r.curve;if(!c||c.length<2)return"";
  const W=190,H=40,P=3,t0=Date.parse(c[0][0]),t1=Date.parse(c[c.length-1][0]);
  const xs=c.map(p=>p[1]);let lo=Math.min(...xs,0),hi=Math.max(...xs,0);if(hi-lo<2){hi+=1;lo-=1;}
  const X=t=>P+(W-2*P)*(t-t0)/Math.max(1,t1-t0),Y=v=>P+(H-2*P)*(hi-v)/(hi-lo);
  const d=c.map((p,i)=>(i?"L":"M")+X(Date.parse(p[0])).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(" ");
  const x24=X(Date.parse(r.now.t)+24*3600e3);
  const b=r.best24,o=r.otd;
  return `<svg class="sp" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-hidden="true">
   <rect x="${P}" y="0" width="${Math.max(0,Math.min(W,x24)-P)}" height="${H}" rx="4" fill="#E8F8EE"/>
   <line x1="${P}" x2="${W-P}" y1="${Y(0)}" y2="${Y(0)}" stroke="#E5E5EA"/>
   <path d="${d}" fill="none" stroke="#8E8E93" stroke-width="1.4"/>
   <circle cx="${X(Date.parse(o.t))}" cy="${Y(o.extra)}" r="3" fill="#C77700"/>
   <circle cx="${X(Date.parse(b.t))}" cy="${Y(b.extra)}" r="3.4" fill="#1E7F3C"/></svg>`;
}
function advice(r){
  if(r.advice==="wait")return `<span class="adv wait">${t("wait")} ${when(r.best24.t)}</span>`;
  if(r.advice==="later")return `<span class="adv later">${t("later")} ${when(r.otd.t)} (${r.gain_otd.toFixed(1)} ${t("pts")})</span>`;
  return `<span class="adv now">${t("nowa")}</span>`;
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
  h+=`<div class="tw"><table><thead><tr><th>${t("route")}</th><th>${t("now")}</th><th>${t("b24")}</th><th>${t("gain")}</th><th>${t("adv")}</th><th class="hide-s">${t("otd")}</th><th class="hide-s">${t("curve")}</th><th>${t("notes")}</th></tr></thead><tbody>`;
  sea.routes.forEach(r=>{
    const ice=(r.notes||[]).includes("ice");
    const sub=r.from_code?esc(r.from_code+" → "+r.to_code)+(r.route_nm?" · "+Math.round(r.route_nm)+" nm":""):"";
    h+=`<tr><td class="route">${esc(r.from_name)} → ${esc(r.to_name)}${sub?`<small>${sub}</small>`:""}</td>
     <td class="num">${pct(r.now.extra)}<div class="t">${t("slot")} ${when(r.now.t)}</div></td>
     <td class="num">${pct(r.best24.extra)}<div class="t">${when(r.best24.t)}</div></td>
     <td class="num gain${r.gain24<DATA.meaningful_pts?" small":""}">${r.gain24>0&&!ice?r.gain24.toFixed(1)+" "+t("pts"):"–"}</td>
     <td>${ice?"–":advice(r)}</td>
     <td class="num hide-s">${pct(r.otd.extra)}<div class="t">${when(r.otd.t)}</div></td>
     <td class="hide-s">${spark(r)}</td><td>${notes(r,sea)}</td></tr>`;
  });
  return h+"</tbody></table></div></section>";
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
async function load(){
  try{const r=await fetch("/api/bulletin");DATA=await r.json();}
  catch(e){document.getElementById("out").innerHTML='<div class="err">'+esc(e)+'</div>';return;}
  render();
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
