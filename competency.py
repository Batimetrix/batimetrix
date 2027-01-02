"""
Tirion competency questions: the ontology checked, every day, against the questions it exists
to answer, on the live site.

Ontology engineering (Gruninger and Fox 1995, "Methodology for the design and evaluation of
ontologies") defines an ontology's scope as the set of questions it must be able to answer,
and validates it by answering them. Tirion's top question is "when, and at what cost?". This
file writes it down as concrete questions for the two seas in focus (Black Sea, Baltic Sea)
plus axioms every answer must obey, asks each one of the public API, and checks the answer.

Status of a question:
  pass   answered, and every check holds
  weak   answered, but the evidence behind it is thin (stated in the answer)
  fail   answered wrongly, inconsistently, or with fields missing
  gap    the ontology has no object for it yet (planned); turns into a real test once built
  error  the site could not be reached

Axioms are rules any correct answer must obey, whatever the weather:
  a bigger slack never gives a costlier departure; a request never comes before the ETA;
  a higher cost/loss ratio never gives a later request; public outputs carry no ship identity;
  every event is written in the DCSA time language (EST / REQ / PLN / ACT); every data source
  the public pages name is shown to be read, and recently (no claim without evidence); reported
  actual times (ACT) are well-formed, anonymous and checked, and a calibration learned from them
  stays inside its guards (T7); every gate in the registry is covered by a question (T8).

Usage:
    python competency.py --base https://batimetrix.onrender.com --out ontologybranch
Writes <out>/competency/latest.json, history.jsonl and README.md.
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SCHEMA = "tirion.time-event/1"
CLASSIFIERS = {"EST", "REQ", "PLN", "ACT"}
IDENTITY_KEYS = {"imo", "mmsi", "ship_name", "vessel_name", "callsign", "call_sign", "shipname"}
WINDOW_H = 24
MEANINGFUL = 1.0
FAR_GAIN = 3.0
ICE_LIMIT = 0.15
KNOWN_RULES = {"ice_chart_floor", "chile_threshold"}
CHILE_STEP = (0.10, 0.50)        # the size a Chile threshold raise may have (chile_rules.py MIN_STEP, MAX_STEP)
CHART_RULE_MAX_D = 3
FRESH_H, STALE_H = 30, 48
ETS_CO2 = 3.151
BS_ROUTE = "istanbul_trabzon"


def now_utc():
    return datetime.now(timezone.utc)


def p(s):
    if not s:
        return None
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)   # data dates without a zone are UTC


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class Site:
    """GET JSON from the live site, cached per URL, patient with a sleeping free-tier server."""

    def __init__(self, base, log):
        self.base, self.log, self.cache, self.first = base.rstrip("/"), log, {}, True
        self.last_te = 0.0

    def get(self, path, **params):
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{self.base}{path}" + (f"?{q}" if q else "")
        if url in self.cache:
            return self.cache[url]
        last = None
        if path == "/api/time-events":           # the site allows 30 a minute
            wait = 2.1 - (time.time() - self.last_te)
            if wait > 0:
                time.sleep(wait)
            self.last_te = time.time()
        for attempt in range(4):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "tirion-competency"})
                with urllib.request.urlopen(req, timeout=100 if self.first else 45) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.first = False
                self.cache[url] = data
                time.sleep(0.5)
                return data
            except Exception as e:  # noqa
                last = e
                self.log(f"  {path}: {type(e).__name__} {e} (try {attempt + 1})")
                time.sleep(30 if getattr(e, "code", None) == 429 else 8)
        raise RuntimeError(f"{path}: {type(last).__name__}")

    def post(self, path, body):
        """POST JSON and read the answer, whatever its status: -> (status, data). Not cached."""
        url = f"{self.base}{path}"
        last = None
        for attempt in range(3):
            req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"User-Agent": "tirion-competency", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status, json.loads(r.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    last = e
                    time.sleep(30)
                    continue
                try:
                    return e.code, json.loads(e.read().decode("utf-8") or "{}")
                except ValueError:
                    return e.code, {}
            except Exception as e:  # noqa
                last = e
                self.log(f"  POST {path}: {type(e).__name__} {e} (try {attempt + 1})")
                time.sleep(8)
        raise RuntimeError(f"POST {path}: {type(last).__name__}")

    def get_text(self, path):
        """GET a public page as text (for the claims it makes), cached like get()."""
        url = f"{self.base}{path}"
        key = "text:" + url
        if key in self.cache:
            return self.cache[key]
        last = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "tirion-competency"})
                with urllib.request.urlopen(req, timeout=100 if self.first else 45) as r:
                    txt = r.read().decode("utf-8", "replace")
                self.first = False
                self.cache[key] = txt
                time.sleep(0.5)
                return txt
            except Exception as e:  # noqa
                last = e
                self.log(f"  {path}: {type(e).__name__} {e} (try {attempt + 1})")
                time.sleep(30 if getattr(e, "code", None) == 429 else 8)
        raise RuntimeError(f"{path}: {type(last).__name__}")

    def url(self, path, **params):
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return path + (f"?{q}" if q else "")


def check(name, ok, detail=""):
    return {"name": name, "ok": bool(ok), "detail": detail}


def status_of(checks, weak=False):
    if not checks:
        return "fail"
    if not all(c["ok"] for c in checks):
        return "fail"
    return "weak" if weak else "pass"


# ---------- shared pieces ----------
def sea(bul, name):
    return next((s for s in bul.get("seas", []) if s.get("sea") == name), None)


def route_checks(r):
    out = []
    try:
        tn, tb, to = p(r["now"]["t"]), p(r["best24"]["t"]), p(r["otd"]["t"])
        xn, xb, xo = r["now"]["extra"], r["best24"]["extra"], r["otd"]["extra"]
    except Exception as e:  # noqa
        return [check("now / best24 / otd present", False, f"{type(e).__name__}")]
    out.append(check("best24 within 24 h of now", timedelta(0) <= tb - tn <= timedelta(hours=WINDOW_H + 1),
                     f"{iso(tn)} -> {iso(tb)}"))
    out.append(check("otd <= best24 <= now (extra %)", xo <= xb + 0.01 and xb <= xn + 0.01, f"{xo} / {xb} / {xn}"))
    out.append(check("gain24 = now - best24", abs(r["gain24"] - round(xn - xb, 1)) <= 0.051,
                     f"{r['gain24']} vs {round(xn - xb, 2)}"))
    adv = r.get("advice")
    if r["gain24"] >= MEANINGFUL:
        ok = adv == "wait"
    else:
        ok = adv == "now" or (adv == "later" and r.get("gain_otd", 0) >= FAR_GAIN)
    out.append(check("advice follows the 1-point / 3-point rules", ok, f"advice={adv}, gain24={r['gain24']}"))
    return out


def event_checks(events):
    bad = []
    for e in events:
        times = [e.get("eventDateTime")] if "eventDateTime" in e else [e.get("start"), e.get("end")]
        try:                                  # an interval may be open-ended (no end yet)
            ok_t = all(t is None or p(t) for t in times) and (e.get("eventDateTime") is not None or
                                                             e.get("eventClassifierCode") == "REQ" or
                                                             bool(e.get("start")))
        except ValueError:
            ok_t = False
        if e.get("schema") != SCHEMA or e.get("eventClassifierCode") not in CLASSIFIERS or not ok_t \
                or not e.get("id") or "location" not in e:
            bad.append(e.get("id") or "?")
    return bad


def find_identity(obj, path=""):
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in IDENTITY_KEYS:
                hits.append(f"{path}.{k}")
            hits += find_identity(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:500]):
            hits += find_identity(v, f"{path}[{i}]")
    return hits


ADVICE_TR = {"now": "şimdi çık", "wait": "bekle", "later": "daha sonraki bir gün"}


def pct(x, lang):
    """Signed percentage: +2.2 % / −2.8 % (en), +%2,2 / −%2,8 (tr)."""
    sg = "+" if x >= 0 else "\u2212"
    return f"{sg}{abs(x):.1f} %" if lang == "en" else f"{sg}%{abs(x):.1f}".replace(".", ",")


def dec(x, d, lang):
    return f"{x:.{d}f}" if lang == "en" else f"{x:.{d}f}".replace(".", ",")


def departure_answer(r):
    a, b = r.get("from_name"), r.get("to_name")
    n, b24, g = r["now"]["extra"], r["best24"]["extra"], r["gain24"]
    tb = r["best24"]["t"][5:16].replace("T", " ")
    en = (f"{a} → {b}: leaving now changes the voyage time by {pct(n, 'en')} against calm water; best hour within "
          f"24 h {tb} UTC ({pct(b24, 'en')}), {dec(g, 1, 'en')} points better → advice: {r['advice']}.")
    tr = (f"{a} → {b}: şimdi çıkmak sefer süresini sakin denize göre {pct(n, 'tr')} değiştiriyor; 24 saat içindeki en "
          f"iyi saat {tb} UTC ({pct(b24, 'tr')}), {dec(g, 1, 'tr')} puan daha iyi → tavsiye: "
          f"{ADVICE_TR.get(r['advice'], r['advice'])}.")
    return {"en": en, "tr": tr}


def te_route(site, rid, slack=None):
    return site.get("/api/time-events", route=rid, slack=slack)


def req_of(events, etype=None):
    return [e for e in events if e.get("eventClassifierCode") == "REQ" and (etype is None or e.get("eventType") == etype)]


# ---------- the questions ----------
def cq_departure(site, ctx, sea_name, rid_pref):
    bul = ctx["bulletin"]
    s = sea(bul, sea_name)
    if not s or not s.get("routes"):
        return "fail", None, [check("routes in the bulletin", False, (s or {}).get("error") or "no sea")], None
    rs = [r for r in s["routes"] if r.get("key") == rid_pref and r.get("direction") == "out"] or s["routes"]
    checks = []
    for r in (rs if sea_name == "baltic" else rs[:1]):
        for c in route_checks(r):
            checks.append(dict(c, name=f"{r.get('key')}: {c['name']}"))
    if sea_name == "baltic":
        checks.insert(0, check("at least one Baltic route", len(rs) >= 1, f"{len(rs)} routes"))
    return status_of(checks), departure_answer(rs[0]), checks, {"routes": len(rs)}


def cq_req(site, ctx, sea_name, rid_pref):
    bul = ctx["bulletin"]
    s = sea(bul, sea_name)
    rs = [r for r in (s or {}).get("routes", []) if r.get("key") == rid_pref and r.get("direction") == "out"] \
        or (s or {}).get("routes", [])
    if not rs:
        return "fail", None, [check("a route to ask about", False)], None
    r = rs[0]
    rid = f"{sea_name}:{r['key']}:{r.get('direction', 'out')}"
    body = te_route(site, rid)
    ctx["te_bodies"].append(body)
    ev = body.get("events") or []
    reqs = req_of(ev, "DEPARTURE")
    arr = [e for e in ev if e.get("eventClassifierCode") == "EST" and e.get("eventType") == "ARRIVAL"]
    checks = [check("route listed by /api/time-events", rid in (body.get("routes") or []), rid),
              check("events returned", len(ev) >= 3, f"{len(ev)} events"),
              check("every event in the time language", not event_checks(ev), ", ".join(event_checks(ev)[:3])),
              check("exactly one REQ DEPARTURE with a time", len(reqs) == 1 and bool(reqs[0].get("eventDateTime")),
                    f"{len(reqs)} REQ")]
    if len(reqs) == 1 and reqs[0].get("eventDateTime"):
        t_req, t_now = p(reqs[0]["eventDateTime"]), p(r["now"]["t"])
        checks.append(check("REQ inside [now, now + slack]",
                            t_now <= t_req <= t_now + timedelta(hours=float(reqs[0]["basis"]["slack_h"])),
                            f"{iso(t_now)} .. {iso(t_req)}"))
        checks.append(check("an EST ARRIVAL after the REQ departure",
                            len(arr) == 1 and p(arr[0]["eventDateTime"]) > t_req,
                            arr[0]["eventDateTime"] if arr else "none"))
    ans = None
    if reqs and reqs[0].get("eventDateTime"):
        b = reqs[0]["basis"]
        a_t = arr[0]["eventDateTime"][5:16].replace("T", " ") if arr else "?"
        d_t = reqs[0]["eventDateTime"][5:16].replace("T", " ")
        ans = {"en": f"REQ departure {d_t} UTC (slack {b['slack_h']:g} h, voyage time {pct(b['extra_req_pct'], 'en')}), "
                     f"EST arrival {a_t} UTC.",
               "tr": f"REQ kalkış {d_t} UTC (bekleme payı {b['slack_h']:g} sa, sefer süresi {pct(b['extra_req_pct'], 'tr')}), "
                     f"EST varış {a_t} UTC."}
    ctx.setdefault("req_basis", {})[sea_name] = (reqs[0]["basis"] if reqs else None, rid)
    return status_of(checks), ans, checks, {"call": site.url("/api/time-events", route=rid)}


def cq_value(site, ctx, sea_name):
    b, rid = ctx.get("req_basis", {}).get(sea_name, (None, None))
    if not b:
        return "fail", None, [check("a REQ departure to price", False, "see the previous question")], None
    checks = [check("fuel saved >= 0 t", (b.get("fuel_saved_t") or 0) >= 0, str(b.get("fuel_saved_t"))),
              check("value >= 0 EUR", (b.get("value_eur") or 0) >= 0, str(b.get("value_eur")))]
    per_t = b["fuel_eur_per_t"] + ETS_CO2 * b["eua_eur"] * (b.get("ets_share") or 0)
    if b.get("fuel_saved_t") is not None and b.get("value_eur") is not None:
        exp = b["fuel_saved_t"] * per_t
        checks.append(check("value = fuel saved x (fuel price + CO2 x EUA x ETS share)",
                            abs(b["value_eur"] - exp) <= 1 + 0.01 * exp, f"{b['value_eur']} vs {exp:.0f}"))
    if b["delay_h"] > 0 and (b.get("value_eur") or 0) > 0:
        exp = b["value_eur"] / (b["delay_h"] / 24)
        checks.append(check("break-even day cost = value / delay days",
                            b.get("break_even_day_cost_eur") is not None and
                            abs(b["break_even_day_cost_eur"] - exp) <= 1 + 0.01 * exp,
                            f"{b.get('break_even_day_cost_eur')} vs {exp:.0f}"))
    else:
        checks.append(check("no break-even when there is nothing to wait for",
                            b.get("break_even_day_cost_eur") is None, str(b.get("break_even_day_cost_eur"))))
    if b["delay_h"] > 0:
        ans = {"en": f"Waiting {b['delay_h']:.0f} h saves {b['fuel_saved_t']:.2f} t fuel ≈ €{b['value_eur']:,.0f}; "
                     f"it pays while the ship's day costs less than €{b['break_even_day_cost_eur']:,.0f} "
                     f"(or for free inside its slack).",
               "tr": f"{b['delay_h']:.0f} saat beklemek {dec(b['fuel_saved_t'], 2, 'tr')} t yakıt ≈ "
                     f"{b['value_eur']:,.0f}".replace(",", ".") + " € kazandırır; geminin günlük maliyeti "
                     f"{b['break_even_day_cost_eur']:,.0f}".replace(",", ".") + " €'dan azsa (ya da bekleme payı içindeyse) kârlı."}
    else:
        ans = {"en": "Leave now: the best hour inside the slack gains less than the model's error, so waiting is worth nothing.",
               "tr": "Şimdi çık: bekleme payı içindeki en iyi saatin kazancı model hatasından küçük, beklemenin değeri yok."}
    return status_of(checks), ans, checks, {"call": site.url("/api/time-events", route=rid)}


def cq_slack_axiom(site, ctx):
    checks, parts = [], {"en": [], "tr": []}
    for sea_name in ("black_sea", "baltic"):
        _, rid = ctx.get("req_basis", {}).get(sea_name, (None, None))
        if not rid:
            checks.append(check(f"{sea_name}: a route", False))
            continue
        xs = []
        for sl in (0, 6, 12, 24, 48):
            body = te_route(site, rid, slack=sl)
            ctx["te_bodies"].append(body)
            r = req_of(body.get("events") or [], "DEPARTURE")
            xs.append((sl, r[0]["basis"]["extra_req_pct"] if r else None))
        vals = [x for _, x in xs]
        ok = all(v is not None for v in vals) and all(vals[i + 1] <= vals[i] + 1e-9 for i in range(len(vals) - 1))
        checks.append(check(f"{rid}: extra % of the requested departure never rises with a bigger slack", ok,
                            ", ".join(f"{s} h: {x}" for s, x in xs)))
        for lg in ("en", "tr"):
            parts[lg].append(rid.split(":")[1] + " " + " / ".join(pct(x, lg) if x is not None else "?" for x in vals))
    ans = {"en": "Slack 0/6/12/24/48 h → voyage time " + "; ".join(parts["en"]) + ".",
           "tr": "Bekleme payı 0/6/12/24/48 sa → sefer süresi " + "; ".join(parts["tr"]) + "."}
    return status_of(checks), ans, checks, {"call": "/api/time-events?route=…&slack=0|6|12|24|48"}


def cq_warnings(site, ctx):
    s = sea(ctx["bulletin"], "black_sea") or {}
    rs = s.get("routes") or []
    items = [w for r in rs for w in (r.get("warnings") or [])] + list(s.get("warnings_general") or [])
    checks = [check("routes carry a warnings list", all(isinstance(r.get("warnings"), list) for r in rs) and bool(rs),
                    f"{len(rs)} routes"),
              check("each warning has an id and a category", all(w.get("id") and w.get("cat") for w in items),
                    f"{len(items)} warnings"),
              check("no warning text is republished (facts and a link only)",
                    not any(k in w for w in items for k in ("text", "body", "message")), ""),
              check("a link to the official warnings", bool(s.get("warnings_url")), str(s.get("warnings_url")))]
    n_r = sum(1 for r in rs if r.get("warnings"))
    ans = {"en": f"{n_r} of {len(rs)} route-directions have an active navigational warning in their best departure "
                 f"window; {len(s.get('warnings_general') or [])} general warnings for the sea.",
           "tr": f"{len(rs)} rota yönünden {n_r} tanesinde en iyi kalkış penceresinde aktif seyir uyarısı var; "
                 f"deniz geneli için {len(s.get('warnings_general') or [])} uyarı."}
    return status_of(checks), ans, checks, {"call": "/api/bulletin"}


def cq_fresh(site, ctx, sea_name):
    s = sea(ctx["bulletin"], sea_name) or {}
    t = p(s.get("forecast_utc"))
    if not t:
        return "fail", None, [check("forecast time present", False, s.get("error") or "")], None
    age = (now_utc() - t).total_seconds() / 3600
    checks = [check(f"forecast younger than {STALE_H} h", age <= STALE_H, f"{age:.1f} h")]
    st = status_of(checks, weak=age > FRESH_H)
    ans = {"en": f"Forecast issued {iso(t)}, {age:.0f} h ago; every issue stays in the git history as issued.",
           "tr": f"Tahmin {iso(t)} tarihinde üretildi, {age:.0f} saat önce; her sürüm git geçmişinde üretildiği hâliyle duruyor."}
    return st, ans, checks, {"call": "/api/bulletin"}


def _rules(site, ctx):
    if "rules" not in ctx:
        try:
            ctx["rules"] = site.get("/api/rules")
        except Exception:  # noqa: an older site without the rules object
            ctx["rules"] = {}
    return ctx["rules"] or {}


def cq_ice(site, ctx):
    s = sea(ctx["bulletin"], "baltic") or {}
    rs = [r for r in s.get("routes") or [] if r.get("ice_max") is not None]
    in_force = {r.get("id") for r in _rules(site, ctx).get("rules") or []}
    used = lambda r: r["ice_eff"] if r.get("ice_eff") is not None else r["ice_max"]
    bad = [r["key"] for r in rs if ("ice" in (r.get("notes") or [])) != (used(r) > ICE_LIMIT)]
    changed = [r for r in rs if abs(used(r) - r["ice_max"]) > 1e-6]
    unexplained = [r["key"] for r in changed if not (r.get("ice_rule") or {}).get("rule") in in_force]
    lowered = [r["key"] for r in changed if used(r) < r["ice_max"]]
    checks = [check("routes with an ice value", bool(rs), f"{len(rs)}"),
              check(f"'ice' flag exactly where the ice used is > {ICE_LIMIT}", not bad, ", ".join(bad)),
              check("the ice used differs from the model only through a rule in force", not unexplained, ", ".join(unexplained)),
              check("a rule only raises the ice, never lowers it", not lowered, ", ".join(lowered))]
    n = sum(1 for r in rs if used(r) > ICE_LIMIT)
    mx = max((used(r) for r in rs), default=0)
    by_rule = f" {len(changed)} of them through an approved rule (observed ice chart as the floor)." if changed else ""
    by_rule_tr = f" Bunların {len(changed)} tanesi onaylı bir kuralla (gözlenen buz haritası alt sınır)." if changed else ""
    ans = {"en": f"{n} of {len(rs)} Baltic routes cross ice the model cannot handle (max cover {mx:.0%}).{by_rule}",
           "tr": f"{len(rs)} Baltık rotasından {n} tanesi modelin taşıyamayacağı buzdan geçiyor (en yüksek örtü %{mx * 100:.0f}).{by_rule_tr}"}
    return status_of(checks), ans, checks, {"call": "/api/bulletin, /api/rules"}


def cq_chile(site, ctx):
    """C1: the Chile port-closure outlook. Every port has a forecast; a day is "closed" exactly when a
    3-hour step reaches the port's threshold, "watch" within 0.3 m below it (checked again here from
    the steps); the forecast is fresh and reaches days ahead."""
    body = site.get("/api/chile")
    o = body.get("outlook") or {}
    ports = o.get("ports") or []
    if not ports:
        return "fail", None, [check("/api/chile has ports", False, str(body.get("error")))], {"call": "/api/chile"}
    empty = [pt.get("port") for pt in ports if not pt.get("n_steps")]
    watch_m = o.get("watch_m") or 0.3
    bad = []
    for pt in ports:
        x = pt.get("x_m")
        for d in pt.get("days") or []:
            mx, above = d.get("max_hs"), d.get("hours_above") or 0
            want = "closed" if above > 0 else ("watch" if mx is not None and mx >= x - watch_m else "open")
            if d.get("status") != want or (above > 0 and (mx is None or mx < x)) or (above == 0 and mx is not None and mx >= x):
                bad.append(f"{pt['port']} {d['date']}: {d.get('status')}, max {mx} m, {above} h above {x} m")
    issued = p(o.get("issued_utc"))
    age = (now_utc() - issued).total_seconds() / 3600 if issued else 99
    ahead = max((p(x["last_step"]) for x in ports if x.get("last_step")), default=None)
    ahead_d = (ahead - now_utc()).total_seconds() / 86400 if ahead else -99
    why = next((pt.get("error_detail") for pt in ports if pt.get("error_detail")), "")
    checks = [check("every port has a forecast", not empty, f"{len(ports) - len(empty)}/{len(ports)} ports" + (f"; none for {', '.join(empty[:4])}" if empty else "") + (f"; producer: {why[:160]}" if why else "")),
              check("forecast younger than 36 h", age <= 36, f"{age:.1f} h"),
              check("the forecast reaches at least 3 days ahead", ahead_d >= 3, f"{ahead_d:.1f} d"),
              check("day status matches its hours above the threshold and its highest wave (watch 0.3 m below)", not bad, "; ".join(bad[:3]))]
    if len(empty) == len(ports):
        st_ = "fail"
    elif not all(c["ok"] for c in checks[3:]):
        st_ = "fail"
    else:
        st_ = status_of(checks, weak=bool(empty) or age > 30 or ahead_d < 3)
    closed = [(x["port"], [d["date"] for d in x.get("days") or [] if d.get("status") == "closed"]) for x in ports]
    closed = [(n, ds) for n, ds in closed if ds]
    en = ("Likely closed by swell in the next days: " + "; ".join(f"{n} ({', '.join(d[5:] for d in ds[:4])})" for n, ds in closed)
          if closed else "No Chilean port likely closed by swell in the forecast.")
    tr = ("Önümüzdeki günlerde dalga yüzünden büyük olasılıkla kapalı: " + "; ".join(f"{n} ({', '.join(d[5:] for d in ds[:4])})" for n, ds in closed)
          if closed else "Tahminde dalga yüzünden büyük olasılıkla kapanacak Şili limanı yok.")
    if empty:
        en = f"No forecast for {len(empty)} of {len(ports)} ports. " + en
        tr = f"{len(ports)} limanın {len(empty)} tanesi için tahmin yok. " + tr
    if o.get("producer_notices"):
        en += " Copernicus: " + o["producer_notices"][0][:160]
        tr += " Copernicus notu: " + o["producer_notices"][0][:160]
    note_en = " Wave height only: long-period swell (Tp 16 s and more) is not yet weighed."
    note_tr = " Yalnızca dalga yüksekliği: uzun periyotlu ölü dalga (16 sn ve üstü) henüz hesaba katılmıyor."
    return st_, {"en": en + note_en, "tr": tr + note_tr}, checks, {"call": "/api/chile"}


CHECK_MIN_REPORTS, CHECK_MIN_SWELL, CHECK_MAX_D = 14, 3, 4
LEGS_HISTORY_URL = os.environ.get(
    "LEGS_HISTORY_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/validation/legs_history.csv.gz")
# the between-leg rules, written again here (validate_baltic.py has its own copy) so the report cannot grade itself
MC_RULES = {"calm_hs_m": 1.0, "rough_hs_m": 2.0, "head_if_model_cost_kn": 0.4, "draught_tolerance": 0.10,
            "storm_gap_d": 2, "need_storms": 2, "need_ships": 30}
MC_MAX_D, MC_MIN_BASE = 9, 6.0


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return None if not n else (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)


def recompute_between_legs(rows):
    """Head-sea slowdown from the kept legs, standard library only: same rules, separate code."""
    R = MC_RULES
    f = lambda x: float(x) if x not in (None, "", "nan", "NaN") else None
    by = {}
    for r in rows:
        v, hs, pw, dr = f(r.get("sog_med_kn")), f(r.get("hs_max_m")), f(r.get("pred_wave_kn")), f(r.get("draught_dm"))
        if v is None or hs is None or pw is None:
            continue
        by.setdefault(str(r.get("mmsi")), []).append((v, hs, pw, dr if dr and dr > 0 else None, str(r.get("start_utc"))[:10]))
    head, days = {}, []
    for ship, ls in by.items():
        calm = [x for x in ls if x[1] < R["calm_hs_m"]]
        for v, hs, pw, dr, day in ls:
            if hs < R["rough_hs_m"]:
                continue
            ref = calm
            if dr is not None and any(c[3] is not None for c in calm):
                ref = [c for c in calm if c[3] is not None and abs(c[3] - dr) <= R["draught_tolerance"] * dr]
            if not ref:
                continue
            base = _median([c[0] for c in ref])
            if base < MC_MIN_BASE:
                continue
            days.append(day)
            if pw <= -R["head_if_model_cost_kn"]:
                head.setdefault(ship, []).append(((v - base) / base, pw / base, day))
    storms = []
    for d in sorted(set(days)):
        t = datetime.fromisoformat(d)
        if storms and (t - datetime.fromisoformat(storms[-1][1])).days <= R["storm_gap_d"]:
            storms[-1][1] = d
        else:
            storms.append([d, d])

    def per_ship(a=None, b=None):
        out = []
        for v in head.values():
            v = [x for x in v if a is None or a <= x[2] <= b]
            if v:
                out.append((_median([x[0] for x in v]), _median([x[1] for x in v])))
        return out

    allv = per_ship()
    res = {"ships": len(allv), "storms": storms}
    if allv:
        res["observed_pct"] = round(100 * _median([x[0] for x in allv]), 1)
        res["model_pct"] = round(100 * _median([x[1] for x in allv]), 1)
        m = _median([x[1] for x in allv])
        res["ratio"] = round(_median([x[0] for x in allv]) / m, 2) if m and m < 0 else None
    res["storms_with_enough_ships"] = sum(
        1 for a, b in storms if len(per_ship(a, b)) >= 10 and (_median([x[1] for x in per_ship(a, b)]) or 0) < 0)
    return res


def _read_csv_gz(url):
    req = urllib.request.Request(url, headers={"User-Agent": "tirion-competency"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return list(csv.DictReader(io.StringIO(gzip.decompress(raw).decode("utf-8"))))


def cq_model_check(site, ctx):
    """B9: in head seas, do whole legs lose the time the Baltic model gives? The weekly report's numbers are
    recomputed here from the kept legs; the status must follow from them and the rules."""
    bal = sea(site.get("/api/bulletin"), "baltic") or {}
    mc = bal.get("model_check") or {}
    if not mc.get("status"):
        err = mc.get("error") or "no model check on /api/bulletin"
        chk = [check("the bulletin carries the weekly check against real ships", False, str(err))]
        early = err in ("not_published_yet", "between_legs_not_run_yet")
        return ("weak" if early else "fail"), None, chk, {"call": "/api/bulletin (baltic.model_check)"}
    h = mc.get("head_or_bow_seas") or {}
    try:
        rows = _read_csv_gz(LEGS_HISTORY_URL)
        mine, read_err = recompute_between_legs(rows), None
    except Exception as e:  # noqa
        mine, read_err = {}, f"{type(e).__name__}"
    same_num = (not read_err and mine.get("ships") == h.get("ships")
                and abs((mine.get("observed_pct") or 0) - (h.get("observed_pct") or 0)) <= 0.15
                and abs((mine.get("model_pct") or 0) - (h.get("model_pct") or 0)) <= 0.15
                and (mine.get("ratio") is None) == (h.get("ratio") is None)
                and (mine.get("ratio") is None or abs(mine["ratio"] - h["ratio"]) <= 0.02))
    n_st = mine.get("storms_with_enough_ships")
    rules_same = all((mc.get("rules") or {}).get(k) == v for k, v in MC_RULES.items())
    st = mc.get("status")
    ci = h.get("ratio_ci95") or [None, None]
    want = None
    if h.get("ratio") is None or (h.get("ships") or 0) < 10:
        want = {"too_few"}
    elif ci[0] is not None and ci[0] <= 0:
        want = {"no_clear_effect"}
    elif (n_st or 0) < MC_RULES["need_storms"] or h["ships"] < MC_RULES["need_ships"]:
        want = {"one_storm"}
    elif ci[0] <= 1 <= ci[1]:
        want = {"confirmed"}
    else:
        want = {"model_too_weak", "model_too_strong", "storms_disagree"}
    checks = [check("the check is at most 9 days old (it runs every Monday)", not mc.get("stale") and mc.get("age_d") is not None and mc["age_d"] <= MC_MAX_D,
                    f"{mc.get('age_d')} d"),
              check("the report uses the same rules as this check", rules_same, json.dumps(mc.get("rules"))[:120]),
              check("the head-sea numbers are what the kept legs give (recomputed here)", same_num,
                    read_err or f"site {h.get('ships')} ships {h.get('observed_pct')}% / {h.get('model_pct')}% x{h.get('ratio')}; "
                                f"here {mine.get('ships')} ships {mine.get('observed_pct')}% / {mine.get('model_pct')}% x{mine.get('ratio')}"),
              check("the status follows from the numbers and the rules", st in want and mc.get("storms_with_enough_ships") == n_st,
                    f"{st}, storms with enough ships {mc.get('storms_with_enough_ships')} (here {n_st})"),
              check("the model's head-sea slowdown is confirmed by at least two storms", st == "confirmed",
                    f"{st}: {(mc.get('verdict') or [''])[0][:160]}")]
    st_ = "fail" if not all(c["ok"] for c in checks[:4]) else ("pass" if checks[4]["ok"] else "weak")
    k = n_st or 0
    en = (f"In head or bow seas, whole legs slowed {h.get('observed_pct')}% where the model gives {h.get('model_pct')}% "
          f"(about {h.get('ratio')}x; {h.get('ships')} ships, {k} storm{'s' if k != 1 else ''} with enough ships). "
          + ("The model's size is confirmed." if st == "confirmed" else
             "The model is not changed before a second storm agrees." if st == "one_storm" else
             f"Status: {st}."))
    tr = (f"Pruvadan ve pruva omzundan dalgada seferler bütünüyle %{h.get('observed_pct')} yavaşladı; model %{h.get('model_pct')} veriyor "
          f"(yaklaşık {h.get('ratio')} kat; {h.get('ships')} gemi, yeterli gemili {k} fırtına). "
          + ("Modelin büyüklüğü doğrulandı." if st == "confirmed" else
             "İkinci bir fırtına aynı sonucu vermeden model değiştirilmiyor." if st == "one_storm" else
             f"Durum: {st}."))
    return st_, {"en": en, "tr": tr}, checks, {"call": "/api/bulletin (baltic.model_check) + validation/legs_history.csv.gz"}


def _outcome(state, reason, hs, x, watch_m=0.3):
    """The same rule as chile_events.outcome, written again here so the site cannot grade itself."""
    if hs is None or x is None:
        return "no forecast"
    fc = "closed" if hs >= x else "watch" if hs >= x - watch_m else "open"
    if state == "closed" and reason != "swell":
        return "left out"
    if state in ("closed", "partial", "limited") and reason == "swell":
        return "hit" if fc == "closed" else "miss"
    return "false alarm" if fc == "closed" else "correct open"


def cq_chile_check(site, ctx):
    """C2: the Chile outlook against what the ports reported (Camport). The record is fresh, every row
    of the latest report has the result the rule gives (checked again here), and the tallies add up."""
    c = (site.get("/api/chile").get("check") or {})
    r = c.get("report")
    if not r:
        err = c.get("error") or "no report"
        chk = [check("/api/chile carries the Camport check", False, str(err))]
        return ("weak" if err == "not_published_yet" else "fail"), None, chk, {"call": "/api/chile"}
    last, tally, byp = r.get("last") or {}, r.get("tally") or {}, r.get("by_port") or {}
    rows = last.get("ports") or []
    bad = []
    for x in rows:
        want = _outcome(x.get("state"), x.get("reason"), x.get("hs_m"), x.get("x_m"))
        if (x.get("outcome") or "").split(" (")[0] != want:
            bad.append(f"{x.get('port')}: {x.get('state')}/{x.get('reason')}, Hs {x.get('hs_m')} X {x.get('x_m')} -> {x.get('outcome')} (rule: {want})")
    keys = ("hit", "miss", "false alarm", "correct open", "left out")
    sums_ok = all(sum((v or {}).get(k, 0) for v in byp.values()) == tally.get(k, 0) for k in keys)
    h, m, fa = tally.get("hit", 0), tally.get("miss", 0), tally.get("false alarm", 0)
    pod_ok = r.get("pod") == (round(h / (h + m), 3) if h + m else None)
    far_ok = r.get("far") == (round(fa / (h + fa), 3) if h + fa else None)
    rep_t = p(last.get("report_utc"))
    age_d = (now_utc() - rep_t).total_seconds() / 86400 if rep_t else 99
    made = p(r.get("made_utc"))
    made_h = (now_utc() - made).total_seconds() / 3600 if made else 99
    n, sw = r.get("reports") or 0, r.get("swell_observations") or 0
    checks = [check("the latest port report is at most 10 days old (Camport may be silent on holidays)", age_d <= 10,
                    f"{age_d:.1f} d ({last.get('report_local')} Chile time)"),
              check("the score was made within 36 h", made_h <= 36, f"{made_h:.1f} h"),
              check("every port of the latest report has the result the rule gives", not bad and bool(rows), "; ".join(bad[:3]) or f"{len(rows)} ports"),
              check("the tallies add up by port, and POD/FAR follow from them", sums_ok and pod_ok and far_ok,
                    f"POD {r.get('pod')}, FAR {r.get('far')}"),
              check(f"enough record to judge (at least {CHECK_MIN_REPORTS} reports and {CHECK_MIN_SWELL} swell closures)",
                    n >= CHECK_MIN_REPORTS and sw >= CHECK_MIN_SWELL, f"{n} reports, {sw} swell closures")]
    checks.append(check(f"the latest port report is at most {CHECK_MAX_D} days old", age_d <= CHECK_MAX_D,
                        f"{age_d:.1f} d: Camport has published nothing newer" if age_d > CHECK_MAX_D else f"{age_d:.1f} d"))
    if not all(c_["ok"] for c_ in checks[:4]):
        st_ = "fail"
    else:
        st_ = "pass" if checks[4]["ok"] and checks[5]["ok"] else "weak"
    fa_ports = [x["port"] for x in rows if (x.get("outcome") or "").startswith("false alarm")]
    mi_ports = [x["port"] for x in rows if (x.get("outcome") or "").startswith("miss")]
    en = (f"{n} Camport reports since {str(r.get('from') or '')[:10]}: {h} hits, {m} misses, {fa} false alarms, "
          f"{tally.get('correct open', 0)} correct opens. Latest ({last.get('report_local')} Chile time): "
          + (f"false alarm at {', '.join(fa_ports)}; " if fa_ports else "") + (f"missed at {', '.join(mi_ports)}; " if mi_ports else "")
          + ("all scored ports agree." if not fa_ports and not mi_ports else "the rest agree."))
    tr = (f"{str(r.get('from') or '')[:10]} tarihinden bu yana {n} Camport raporu: {h} isabet, {m} kaçırma, {fa} yanlış alarm, "
          f"{tally.get('correct open', 0)} doğru açık. Son rapor ({last.get('report_local')} Şili saati): "
          + (f"yanlış alarm: {', '.join(fa_ports)}; " if fa_ports else "") + (f"kaçırılan: {', '.join(mi_ports)}; " if mi_ports else "")
          + ("puanlanan bütün limanlar tutuyor." if not fa_ports and not mi_ports else "geri kalanı tutuyor."))
    if not checks[4]["ok"]:
        en += " Too short a record to judge the method yet."
        tr += " Yöntemi yargılamak için kayıt henüz çok kısa."
    return st_, {"en": en, "tr": tr}, checks, {"call": "/api/chile (check)"}


WINDOW_LOCS = ("bs_istanbul", "bs_trabzon", "bs_batumi", "bs_constanta")


def _win(site, **q):
    from urllib.parse import urlencode
    return site.get("/api/window?" + urlencode(q))


def cq_window(site, ctx):
    """K7: the operation window. Every step inside the REQ start..end is within the limits (checked again
    here from the steps), the start is not before the ETA, the operation fits before the window closes,
    and the events speak the DCSA classifiers."""
    eta = iso((now_utc() + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0))
    b = _win(site, loc="bs_istanbul", op="pilot", dur=2, eta=eta, rate=25000)
    ctx["window"] = b
    if b.get("error"):
        return "fail", None, [check("/api/window answers", False, b["error"])], {"call": "/api/window"}
    lim, r, steps = b.get("limits") or {}, b.get("req"), b.get("steps") or []
    hs_max, wind_max, strict = lim.get("hs_max_m"), lim.get("wind_max_kn"), lim.get("strict")
    ok = lambda v, m: m is None or (v is not None and (v < m if strict else v <= m))
    inside, bad = [], []
    if r:
        rs, re_ = p(r["start"]), p(r["end"])
        sh = timedelta(hours=b.get("step_h") or 3)
        inside = [x for x in steps if p(x[0]) + sh > rs and p(x[0]) < re_]
        bad = [x[0] for x in inside if not (ok(x[1], hs_max) and ok(x[2], wind_max))]
    # our own earliest start from the steps (no daylight in this query): each step holds until the next
    sh = timedelta(hours=b.get("step_h") or 3)
    dur = timedelta(hours=lim.get("duration_h") or 2)
    eta_t = p(b.get("eta"))
    mine, run_a = None, None
    for k, x in enumerate(steps):
        t0 = p(x[0])
        t1 = p(steps[k + 1][0]) if k + 1 < len(steps) else t0 + sh
        if ok(x[1], hs_max) and ok(x[2], wind_max):
            run_a = t0 if run_a is None else run_a
            st0 = max(run_a, eta_t)
            if mine is None and st0 + dur <= t1:
                mine = st0
        else:
            run_a = None
    site_start = p(r["start"]) if r else None
    same = (mine is None and site_start is None) or (mine is not None and site_start is not None
                                                     and abs((mine - site_start).total_seconds()) <= 1)
    issued = p(b.get("issued"))
    age = (now_utc() - issued).total_seconds() / 3600 if issued else 99
    cls = {e.get("eventClassifierCode") for e in b.get("events") or []}
    checks = [check("a forecast with steps", len(steps) >= 8, f"{len(steps)} steps"),
              check(f"forecast younger than {STALE_H} h", age <= STALE_H, f"{age:.1f} h"),
              check("every step of the operation is within the limits (checked from the steps)", not bad, ", ".join(bad[:3])),
              check("the start is not before the ETA", not r or p(r["start"]) >= p(b["eta"]) - timedelta(seconds=1), r and r["start"]),
              check("the start is the earliest the steps allow (worked out again here)", same,
                    f"site {r['start'] if r else 'none'}, here {iso(mine) if mine else 'none'}"),
              check("the operation ends before the window closes", not r or p(r["end"]) <= p(r["window_end"]), r and r["window_end"]),
              check("events use the DCSA classifiers", cls <= {"EST", "REQ", "PLN", "ACT"} and "REQ" in cls, ",".join(sorted(cls)))]
    st = status_of(checks, weak=age > FRESH_H)
    if r:
        wait = r["wait_h"]
        en = (f"At the Bosphorus north approach a 2-hour pilot transfer (Hs <= {hs_max} m, wind <= {wind_max} kn) can start "
              f"{iso(p(r['start']))}, {wait:.1f} h after an arrival at {iso(p(b['eta']))}" +
              (f" (about ${r['cost']:,} of waiting at $25,000 a day)" if r.get("cost") else "") +
              (f"; the window stays open until {iso(p(r['window_end']))}." if not r["open_end"] else "; the window is open to the end of the forecast."))
        tr = (f"Boğaz kuzey girişinde 2 saatlik bir kılavuz kaptan transferi (Hs <= {hs_max} m, rüzgâr <= {wind_max} knot) "
              f"{iso(p(b['eta']))} varışından {wait:.1f} saat sonra, {iso(p(r['start']))} saatinde başlayabilir" +
              (f" (günde 25.000 $ ile yaklaşık {r['cost']:,} $ bekleme)".replace(",", ".") if r.get("cost") else "") +
              (f"; pencere {iso(p(r['window_end']))} saatine kadar açık." if not r["open_end"] else "; pencere tahminin sonuna kadar açık."))
    else:
        en = f"No window in the forecast holds a 2-hour pilot transfer at the Bosphorus north approach (forecast to {b.get('horizon')})."
        tr = f"Tahmin içinde Boğaz kuzey girişinde 2 saatlik bir kılavuz kaptan transferini taşıyan pencere yok (tahmin {b.get('horizon')} saatine kadar)."
    return st, {"en": en, "tr": tr}, checks, {"call": "/api/window"}


def cq_window_axiom(site, ctx):
    """T10: a stricter limit or a longer operation never gives an earlier operation window (four approaches)."""
    eta = iso((now_utc() + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0))
    inf = "9999-12-31T00:00:00Z"
    start = lambda b: (b.get("req") or {}).get("start") or inf
    bad, n = [], 0
    for loc in WINDOW_LOCS:
        base = _win(site, loc=loc, op="custom", hs=1.5, wind=25, dur=3, eta=eta)
        if base.get("error"):
            bad.append(f"{loc}: {base['error']}")
            continue
        for name, q in (("lower waves", dict(hs=0.8, wind=25, dur=3)), ("lower wind", dict(hs=1.5, wind=12, dur=3)),
                        ("longer", dict(hs=1.5, wind=25, dur=12)), ("daylight", dict(hs=1.5, wind=25, dur=3, daylight=1))):
            other = _win(site, loc=loc, op="custom", eta=eta, **q)
            n += 1
            if start(other) < start(base):
                bad.append(f"{loc} {name}: {start(other)} before {start(base)}")
    checks = [check("compared windows", n >= 12, str(n)),
              check("no stricter limit or longer operation starts earlier", not bad, "; ".join(bad[:3]))]
    ans = ({"en": f"{n} pairs over {len(WINDOW_LOCS)} approaches: a stricter limit, a longer operation or daylight only "
                  "never gave an earlier start.",
            "tr": f"{len(WINDOW_LOCS)} yaklaşmada {n} çift: daha sıkı bir sınır, daha uzun bir işlem ya da yalnızca gündüz "
                  "hiçbir zaman daha erken bir başlangıç vermedi."} if not bad else
           {"en": f"A stricter or longer operation started earlier: {'; '.join(bad[:2])}.",
            "tr": f"Daha sıkı ya da daha uzun bir işlem daha erken başladı: {'; '.join(bad[:2])}."})
    return status_of(checks), ans, checks, {"call": "/api/window"}


def cq_rules(site, ctx):
    """T9: a rule that changes a decision is in force only with a person's approval on record, and is
    applied only as approved (ice_chart_floor: only while the ice chart is fresh)."""
    body = _rules(site, ctx)
    if "rules" not in body:
        return "gap", {"en": "No rules object yet.", "tr": "Henüz kural nesnesi yok."}, \
            [check("/api/rules answers", False, "")], {"call": "/api/rules"}
    rs = body.get("rules") or []
    ids = {r.get("id") for r in rs}
    no_appr = [r.get("id") or "?" for r in rs if not (r.get("issue") and r.get("approved_by") and r.get("approved_utc"))]
    unknown = [r.get("id") or "?" for r in rs if r.get("rule") not in KNOWN_RULES]
    order = [r.get("id") for r in rs if r.get("proposed_utc") and p(r.get("approved_utc")) and p(r["proposed_utc"])
             and p(r["approved_utc"]) < p(r["proposed_utc"])]
    max_d = CHART_RULE_MAX_D            # our own limit, not the one the site reports
    stale = [lc for lc, f in (body.get("applies_now") or {}).items()
             if not p(f.get("chart_time")) or (now_utc() - p(f["chart_time"])).total_seconds() > max_d * 86400]
    s = sea(ctx.get("bulletin") or {}, "baltic") or {}
    cited = [r for r in s.get("routes") or [] if r.get("ice_rule")] + list(body.get("applied_routes") or [])
    orphan = sorted({x.get("key") for x in cited if (x.get("ice_rule") or x).get("rule") not in ids})
    # Chile: a raised threshold only where a raise is in force, by exactly its size; every raise applied
    # once the outlook has run after the approval
    chi = site.get("/api/chile").get("outlook") or {}
    cports = {p_.get("port"): p_ for p_ in chi.get("ports") or []}
    craises = {r.get("port"): r for r in rs if r.get("rule") == "chile_threshold"}
    c_bad = []
    for name, p_ in cports.items():
        xr = p_.get("x_rule")
        if not xr:
            continue
        ru = craises.get(name)
        if not ru or xr.get("id") != ru.get("id") or abs(float(xr.get("dx_m") or 0) - float(ru.get("dx_m") or 0)) > 1e-6:
            c_bad.append(f"{name}: raise without a matching rule in force")
        elif p_.get("x_before_rule_m") is None or abs(p_["x_m"] - p_["x_before_rule_m"] - ru["dx_m"]) > 0.011:
            c_bad.append(f"{name}: X {p_.get('x_m')} is not {p_.get('x_before_rule_m')} + {ru['dx_m']}")
    issued = p(chi.get("issued_utc"))
    for name, ru in craises.items():
        if not (CHILE_STEP[0] <= float(ru.get("dx_m") or 0) <= CHILE_STEP[1]):
            c_bad.append(f"{name}: raise of {ru.get('dx_m')} m is outside {CHILE_STEP[0]}-{CHILE_STEP[1]} m")
        ran_after = issued and p(ru.get("approved_utc")) and issued > p(ru["approved_utc"])
        if ran_after and not (cports.get(name) or {}).get("x_rule"):
            c_bad.append(f"{name}: approved raise not applied by the outlook of {chi.get('issued_utc')}")
    checks = [check("every rule in force carries its approval (issue, who, when)", not no_appr, ", ".join(no_appr)),
              check("every rule is a known kind", not unknown, ", ".join(unknown)),
              check("approved after it was proposed", not order, ", ".join(order)),
              check(f"applied only with an ice chart at most {max_d} days old", not stale, ", ".join(stale)),
              check("every changed value cites a rule in force", not orphan, ", ".join(orphan)),
              check("Chile: a raised swell threshold only where a raise is in force, by its size, and every raise "
                    "applied once the outlook has run", not c_bad, "; ".join(c_bad[:4]))]
    names = ", ".join(f"{r.get('port') or r.get('locode')} (#{r.get('issue')}, {str(r.get('approved_utc'))[:10]})" for r in rs)
    napp = len(body.get("applied_routes") or []) + len(body.get("applied_chile") or [])
    ans = {"en": (f"{len(rs)} rule change(s) in force, each proposed by Tirion and approved by a person: {names}; "
                  f"{napp} route or port value(s) changed by them now." if rs else
                  "No rule change in force: Tirion proposes one on a GitHub issue when the evidence holds, and nothing "
                  "changes before a person approves it."),
           "tr": (f"Yürürlükte {len(rs)} kural değişikliği var; her biri Tirion'un önerisi ve bir insanın onayı: {names}; "
                  f"şu an {napp} rota ya da liman değeri bunlarla değişti." if rs else
                  "Yürürlükte kural değişikliği yok: kanıt yeterli olunca Tirion GitHub'da öneri açar; bir insan onaylamadan "
                  "hiçbir şey değişmez.")}
    return status_of(checks), ans, checks, {"call": "/api/rules"}


def cq_arrivals(site, ctx):
    body = site.get("/api/arrivals")
    ctx["arrivals"] = body
    rep = body.get("report")
    if not rep:
        return "fail", None, [check("an early-arrival report", False, body.get("error") or "")], None
    t = p(rep.get("generated_utc"))
    age_d = (now_utc() - t).total_seconds() / 86400 if t else 99
    wh = rep.get("wait_h") or {}
    ports = rep.get("ports") or []
    fuel = sum(x.get("fuel_saved_t") or 0 for x in ports)
    checks = [check("report younger than 8 days", age_d <= 8, f"{age_d:.1f} d"),
              check("waiting hours (total, median)", "total" in wh and "median" in wh, json.dumps(wh)),
              check("per-port fuel and ETS", all("fuel_saved_t" in x and "ets_eur" in x for x in ports), f"{len(ports)} ports")]
    arr, tr_, waits = rep.get("arrivals") or 0, rep.get("tracked") or 0, rep.get("waits") or 0
    thin = waits < 10 or (arr and tr_ / arr < 0.3)
    ans = {"en": f"Last report: {arr} arrivals at Finnish ports, {tr_} tracked by AIS, {waits} waited: "
                 f"{wh.get('total', 0):.0f} ship-hours; just-in-time arrival would have saved {fuel:.1f} t fuel."
                 + (" Thin sample: AIS snapshots cover few arrivals." if thin else ""),
           "tr": f"Son rapor: Fin limanlarına {arr} varış, {tr_} tanesi AIS ile izlendi, {waits} tanesi bekledi: "
                 f"{wh.get('total', 0):.0f} gemi-saat; tam zamanında varışla {fuel:.1f} t yakıt kurtulurdu."
                 + (" Örneklem ince: AIS anlık görüntüleri az varışı kapsıyor." if thin else "")}
    return status_of(checks, weak=thin), ans, checks, {"call": "/api/arrivals"}


def cq_dk_waits(site, ctx):
    """B8: the weekly day of Danish AIS. Weak while there is none or it is old or thin; fail if a
    number cannot be right (a share outside 0-1, a median above its 90th percentile, a group under
    the 3-ship floor)."""
    body = (ctx.get("arrivals") or site.get("/api/arrivals")).get("dk") or {}
    rep = body.get("report")
    if not rep:
        return "weak", {"en": "No day of Danish AIS has been read yet (" + str(body.get("error") or "missing") + ").",
                        "tr": "Henüz hiçbir Danimarka AIS günü okunmadı (" + str(body.get("error") or "yok") + ")."}, \
            [check("a Danish AIS day", False, body.get("error") or "")], {"call": "/api/arrivals (dk)"}
    det, st, w = rep.get("detector") or {}, rep.get("status") or {}, rep.get("waits") or {}
    ho, pr, ch = det.get("held_out") or {}, det.get("page_rule") or {}, det.get("chosen") or {}
    rows = w.get("by_type_length") or []
    t = p(rep.get("made_utc"))
    age_d = (now_utc() - t).total_seconds() / 86400 if t else 99
    keys_ = ("said_at_anchor_share", "said_moored_share", "said_other_share", "waits_without_anchor_status_share")
    shares = [ho.get("precision"), ho.get("recall"), ho.get("f1"), ho.get("false_waits_at_quays_share"),
              pr.get("precision"), pr.get("recall")] + [st.get(k) for k in keys_] + \
        [x.get(k) for x in st.get("by_length") or [] for k in keys_]
    cap = 24.0 * len(rep.get("days") or [rep.get("day")]) + 0.5
    bad_share = [x for x in shares if x is not None and not (0 <= x <= 1)]
    bad_rows = [f"{x.get('type')} {x.get('length')}" for x in rows
                if not (0 <= (x.get("median_h") or 0) <= (x.get("p90_h") or 0) <= cap) or (x.get("ships") or 0) < 3
                or (x.get("waits") or 0) < (x.get("ships") or 0)]
    bad_cells = [c for c in w.get("cells") or [] if (c.get("ships") or 0) < 3 or not (50 < (c.get("lat") or 0) < 62)]
    labelled = (ho.get("ship_hours_waiting") or 0) + (ho.get("ship_hours_not") or 0)
    checks = [check("read within 9 days", age_d <= 9, f"{age_d:.1f} d"),
              check("the detector was scored on ships it was not fitted on", det.get("scored_on") and det.get("fitted_on")
                    and det.get("scored_on") != det.get("fitted_on"), f"{det.get('fitted_on')} / {det.get('scored_on')}"),
              check("shares are between 0 and 1", not bad_share, str(bad_share[:3])),
              check(f"by type and length: 3 ships or more, median <= 90 % <= the {cap - 0.5:.0f} h read", not bad_rows,
                    ", ".join(bad_rows[:3])),
              check("places: 3 ships or more, in Danish waters", not bad_cells, f"{len(w.get('cells') or [])} places")]
    thin = labelled < 200 or (ho.get("ship_hours_waiting") or 0) < 20
    st_ = "fail" if not all(c["ok"] for c in checks[1:]) else ("weak" if thin or not checks[0]["ok"] else "pass")
    sh = st.get("waits_without_anchor_status_share")
    span = " .. ".join(dict.fromkeys([(rep.get("days") or [rep.get("day")])[0], rep.get("day")]))
    f = lambda x: "?" if x is None else f"{x * 100:.0f} %"
    ftr = lambda x: "?" if x is None else f"%{x * 100:.0f}"
    # the largest ships, the group with the most ships among them (tankers before cargo on a tie)
    top_band = [x for x in rows if x.get("length") == "250 m+"]
    big = max(top_band or rows, key=lambda x: (x.get("ships") or 0, x.get("type") == "Tanker")) if rows else None
    ans = {"en": f"Danish AIS, {span}: a speed rule (below {ch.get('sog_max_kn')} kn for {ch.get('min_hours')} h"
                 f"{', away from quays' if ch.get('outside_berths') else ''}) scored {f(ho.get('precision'))} precision and "
                 f"{f(ho.get('recall'))} recall against the ships' own status on ships it was not fitted on; "
                 f"{f(sh)} of the waits away from known quays carried no 'At anchor' status, so a status-only count misses them."
                 + (f" {big['type']} {big['length']}: median wait {big['median_h']} h, 90 % {big['p90_h']} h ({big['ships']} ships)." if big else "")
                 + (" Thin sample." if thin else ""),
           "tr": f"Danimarka AIS, {span}: hız kuralı ({ch.get('min_hours')} saat {ch.get('sog_max_kn')} knotun altı"
                 f"{', rıhtımdan uzakta' if ch.get('outside_berths') else ''}) öğrenmediği gemilerde, gemilerin kendi durumuna göre "
                 f"{ftr(ho.get('precision'))} kesinlik ve {ftr(ho.get('recall'))} duyarlılık aldı; bilinen rıhtımlardan uzaktaki "
                 f"beklemelerin {ftr(sh)} kadarında 'Demirde' durumu yoktu, yalnızca duruma güvenen bir sayım bunları kaçırır."
                 + (f" {big['type']} {big['length']}: medyan bekleme {big['median_h']} sa, %90 {big['p90_h']} sa ({big['ships']} gemi)." if big else "")
                 + (" Örneklem ince." if thin else "")}
    return st_, ans, checks, {"call": "/api/arrivals (dk)"}


def cq_privacy(site, ctx):
    arr = ctx.get("arrivals") or site.get("/api/arrivals")
    hits = find_identity(arr, "arrivals")
    # the Danish day is built from raw AIS: no MMSI- or IMO-like number may reach any of its texts
    hits += [f"arrivals.dk: {m}" for txt in _strings((arr.get("dk") or {}).get("report") or {})
             for m in DIGITS_ID.findall(txt)]
    for i, b in enumerate(ctx["te_bodies"]):
        hits += find_identity(b, f"time-events[{i}]")
    checks = [check("no IMO, MMSI, ship name or call sign in public outputs", not hits, ", ".join(hits[:5]))]
    ans = {"en": "No ship identities in the public outputs checked." if not hits else f"Identities found: {hits[:3]}",
           "tr": "Kontrol edilen kamuya açık çıktılarda gemi kimliği yok." if not hits else f"Kimlik bulundu: {hits[:3]}"}
    return status_of(checks), ans, checks, {"call": "/api/arrivals, /api/time-events"}


def cq_schema(site, ctx):
    evs = [e for b in ctx["te_bodies"] for e in (b.get("events") or [])]
    bad = event_checks(evs)
    checks = [check("events checked", len(evs) > 0, f"{len(evs)}"),
              check("schema, classifier EST/REQ/PLN/ACT, ISO times, id and location on every event", not bad,
                    ", ".join(bad[:3]))]
    kinds = sorted({f"{e['eventClassifierCode']} {e['eventType']}" for e in evs})
    ans = {"en": f"{len(evs)} events checked: " + ", ".join(kinds) + ".",
           "tr": f"{len(evs)} olay kontrol edildi: " + ", ".join(kinds) + "."}
    return status_of(checks), ans, checks, {"call": "/api/time-events"}


def _decision_case(site, ctx):
    """The location and 6-hour slot with the highest event probability ahead (where the axioms
    can bite); the ETA is the start of that slot."""
    dec_ = (site.get("/api/decisions").get("latest") or {}).get("locations") or {}
    soon = now_utc() + timedelta(hours=6)
    best = None
    for lid, L in dec_.items():
        for sl in L.get("slots") or []:
            t = p(sl["t"])
            if t >= soon and (best is None or sl["p"] > best[2]):
                best = (lid, sl["t"], sl["p"])
    if not best:
        locs = site.get("/api/time-events").get("locations") or []
        return (locs[0] if locs else None), iso((now_utc() + timedelta(hours=24)).replace(minute=0, second=0, microsecond=0)), None
    return best[0], iso(p(best[1])), best


def cq_eta_axiom(site, ctx):
    loc, eta, _ = _decision_case(site, ctx)
    if not loc:
        return "fail", None, [check("a decision location", False)], None
    body = site.get("/api/time-events", loc=loc, cl=0.3, eta=eta)
    ctx["te_bodies"].append(body)
    r = req_of(body.get("events") or [])
    t = r[0].get("eventDateTime") if r else None
    checks = [check("one REQ", len(r) == 1, f"{len(r)}"),
              check("REQ not before the ETA", t is None or p(t) >= p(eta), f"ETA {eta}, REQ {t}")]
    ans = {"en": f"{loc}: ETA {eta[5:16].replace('T', ' ')} → REQ {t[5:16].replace('T', ' ') if t else 'none in range'}.",
           "tr": f"{loc}: ETA {eta[5:16].replace('T', ' ')} → REQ {t[5:16].replace('T', ' ') if t else 'aralıkta yok'}."}
    return status_of(checks), ans, checks, {"call": site.url("/api/time-events", loc=loc, cl=0.3, eta=eta)}


def cq_cl_axiom(site, ctx):
    loc, eta, best = _decision_case(site, ctx)
    if not loc:
        return "fail", None, [check("a decision location", False)], None
    out = []
    for cl in (0.1, 0.3, 0.6, 0.9):
        body = site.get("/api/time-events", loc=loc, cl=cl, eta=eta)
        ctx["te_bodies"].append(body)
        r = req_of(body.get("events") or [])
        out.append((cl, r[0].get("eventDateTime") if r else None))
    big = datetime.max.replace(tzinfo=timezone.utc)
    ts = [p(t) if t else big for _, t in out]
    ok = all(ts[i + 1] <= ts[i] for i in range(len(ts) - 1))
    checks = [check("a higher C/L never gives a later request", ok, ", ".join(f"{c}: {t}" for c, t in out))]
    pe = "" if not best else f" (event chance {best[2]:.0%} in that 6-hour slot)"
    pt = "" if not best else f" (o 6 saatlik dilimde olay olasılığı %{best[2] * 100:.0f})"
    ans = {"en": f"{loc}, ETA {eta[5:16].replace('T', ' ')}{pe}: C/L 0.1 / 0.3 / 0.6 / 0.9 → REQ "
                 + " / ".join((t or "none")[5:16].replace("T", " ") for _, t in out) + ".",
           "tr": f"{loc}, ETA {eta[5:16].replace('T', ' ')}{pt}: C/L 0,1 / 0,3 / 0,6 / 0,9 → REQ "
                 + " / ".join((t or "yok")[5:16].replace("T", " ") for _, t in out) + "."}
    return status_of(checks), ans, checks, {"call": site.url("/api/time-events", loc=loc, cl="0.1|0.3|0.6", eta=eta)}


def cq_bosphorus(site, ctx):
    eta = iso((now_utc() + timedelta(hours=48)).replace(minute=0, second=0, microsecond=0))
    body = site.get("/api/time-events", loc="tr_bosphorus", eta=eta, ship="aframax")
    ctx["te_bodies"].append(body)
    ev = body.get("events") or []
    listed = "tr_bosphorus" in (body.get("straits") or []) + (body.get("locations") or [])
    if not listed:
        return "gap", {"en": "No object yet. Planned object: Bosphorus transit window.",
                       "tr": "Henüz nesne yok. Planlanan nesne: Boğaz geçiş penceresi."}, \
            [check("object listed by /api/time-events", False, "planned")], {"call": "/api/time-events"}
    dl = [e for e in ev if e.get("eventType") == "DAYLIGHT_WINDOW"]
    wt = [e for e in ev if e.get("eventType") == "STRAIT_WAITING"]
    rq = [e for e in ev if e.get("eventClassifierCode") == "REQ" and e.get("eventType") == "ARRIVAL"]
    tr = [e for e in ev if e.get("eventType") == "STRAIT_TRANSIT"]
    wins = [(p(e["start"]), p(e["end"])) for e in dl]
    hrs = [(b - a).total_seconds() / 3600 for a, b in wins]
    checks = [check("object listed by /api/time-events", True, "tr_bosphorus"),
              check("at least 7 daylight windows, sunrise before sunset, 8.8-15.5 h (Istanbul's year)",
                    len(wins) >= 7 and all(8.8 <= h <= 15.5 for h in hrs),
                    f"{len(wins)} windows, {min(hrs, default=0):.2f}-{max(hrs, default=0):.2f} h"),
              check("one reported queue with value, date and source",
                    len(wt) == 1 and (wt[0]["basis"].get("reported_round_trip_days") or 0) > 0 and bool(wt[0]["basis"].get("url")),
                    wt[0]["basis"].get("reported") if wt else "none"),
              check("one REQ ARRIVAL and one EST STRAIT_TRANSIT", len(rq) == 1 and len(tr) == 1, f"{len(rq)} / {len(tr)}")]
    if len(rq) == 1 and len(tr) == 1:
        t_req, t_tr, a, b = p(rq[0]["eventDateTime"]), p(tr[0]["eventDateTime"]), rq[0]["basis"], tr[0]["basis"]
        checks.append(check("ETA <= REQ arrival <= transit start", p(eta) <= t_req <= t_tr,
                            f"{eta} / {rq[0]['eventDateTime']} / {tr[0]['eventDateTime']}"))
        if b.get("large_ship_daylight"):
            ok = any(w0 <= t_tr <= w1 - timedelta(hours=2) for w0, w1 in wins)
            checks.append(check("a large ship's transit starts in daylight, 2 h before sunset", ok, tr[0]["eventDateTime"]))
        exp = b["delay_h"] / 24 * b["day_rate_usd"]
        checks.append(check("delay cost = delay days x day rate", abs(b["delay_cost_usd"] - exp) <= 1 + 0.01 * exp,
                            f"{b['delay_cost_usd']} vs {exp:.0f}"))
        checks.append(check("hours at sea + hours at anchor = delay",
                            abs(a["absorbed_at_sea_h"] + a["left_at_anchor_h"] - b["delay_h"]) <= 0.2,
                            f"{a['absorbed_at_sea_h']} + {a['left_at_anchor_h']} vs {b['delay_h']}"))
    st = status_of(checks, weak=bool(wt and wt[0]["basis"].get("stale")))
    ans = None
    if wt and rq and tr:
        w, a, b = wt[0]["basis"], rq[0]["basis"], tr[0]["basis"]
        old_en = f" The report is {w['age_days']} days old: the figure may be out of date." if w.get("stale") else ""
        old_tr = f" Rapor {w['age_days']} gün önceye ait: rakam eski olabilir." if w.get("stale") else ""
        ans = {"en": f"Last report ({w['reported']}, {w['source']}): {w['reported_round_trip_days']} days round trip → about "
                     f"{w['per_passage_days']:g} days per passage. An Aframax with ETA {eta[5:16].replace('T', ' ')} UTC: REQ arrival "
                     f"{rq[0]['eventDateTime'][5:16].replace('T', ' ')}, transit {tr[0]['eventDateTime'][5:16].replace('T', ' ')} (daylight), "
                     f"delay {b['delay_h'] / 24:.1f} days ≈ ${b['delay_cost_usd']:,.0f}; a slower approach spends "
                     f"{a['absorbed_at_sea_h']:.0f} h at sea and saves {a['jit_fuel_saved_t']:.1f} t fuel. Daylight today "
                     f"{hrs[0]:.2f} h." + old_en,
               "tr": f"Son rapor ({w['reported']}, {w['source']}): gidiş-dönüş {w['reported_round_trip_days']} gün → geçiş başına "
                     f"yaklaşık {dec(w['per_passage_days'], 1, 'tr')} gün. {eta[5:16].replace('T', ' ')} UTC ETA'lı bir Aframax: REQ varış "
                     f"{rq[0]['eventDateTime'][5:16].replace('T', ' ')}, geçiş {tr[0]['eventDateTime'][5:16].replace('T', ' ')} (gündüz), "
                     f"gecikme {dec(b['delay_h'] / 24, 1, 'tr')} gün ≈ " + f"{b['delay_cost_usd']:,.0f}".replace(",", ".") +
                     f" $; yavaş yaklaşma {a['absorbed_at_sea_h']:.0f} saati denizde geçirir, {dec(a['jit_fuel_saved_t'], 1, 'tr')} t "
                     f"yakıt kurtarır. Bugün gün ışığı {dec(hrs[0], 2, 'tr')} sa." + old_tr}
    return st, ans, checks, {"call": site.url("/api/time-events", loc="tr_bosphorus", eta=eta, ship="aframax")}


ICE_LADDER = ("IA Super", "IA", "IC", "II")
ICE_RANK = {"IA Super": 5, "IA": 4, "IB": 3, "IC": 2, "II": 1, "III": 0, "none": -1}


def ice_recompute(rs_events, cls, dwt, eta):
    """Eligibility at the ETA and the next change, worked out again from the published
    restriction events alone (independent of the site's own window logic)."""
    rs = [(p(e["start"]) if e.get("start") else None, p(e["end"]) if e.get("end") else None,
           e["basis"]["alternatives"]) for e in rs_events]
    floor = datetime.min.replace(tzinfo=timezone.utc)

    def ok(t):
        act = [r for r in rs if (r[0] is None or r[0] <= t) and (r[1] is None or t < r[1])]
        if not act:
            return True
        cur = max(act, key=lambda r: r[0] or floor)
        return any(ICE_RANK[cls] >= ICE_RANK[a["min_ice_class"]] and dwt >= a["min_dwt"] for a in cur[2])

    t0 = p(eta)
    e0 = ok(t0)
    for t in sorted({r[0] for r in rs if r[0] and r[0] > t0} | {r[1] for r in rs if r[1] and r[1] > t0}):
        if ok(t) != e0:
            return e0, (iso(t) if e0 else None), (None if e0 else iso(t))
    return e0, None, None


def cq_ice_window(site, ctx):
    body = site.get("/api/time-events")
    if "ice_ports" not in body:
        return "gap", {"en": "No object yet. Planned object: ice window.", "tr": "Henüz nesne yok. Planlanan nesne: buz penceresi."}, \
            [check("object listed by /api/time-events", False, "planned")], {"call": "/api/time-events"}
    src, ports = body.get("ice_source") or {}, body.get("ice_ports") or []
    if not src.get("source"):
        return "fail", None, [check("restrictions read (live or snapshot)", False, str(src.get("error")))], {"call": "/api/time-events"}
    if not ports:
        return "weak", {"en": f"No assistance restriction is in force or announced at the {src.get('locations')} winter locations read.",
                        "tr": f"Okunan {src.get('locations')} kış lokasyonunun hiçbirinde yürürlükte ya da duyurulmuş kısıtlama yok."}, \
            [check("restrictions read", True, src.get("source"))], {"call": "/api/ice"}
    pick = "ice:FIOUL" if "ice:FIOUL" in ports else ports[0]
    code = pick.split(":", 1)[1]
    eta = iso((now_utc() + timedelta(hours=48)).replace(minute=0, second=0, microsecond=0))

    asked = {}

    def ask(cls, dwt):
        b = site.get("/api/time-events", ice=code, ice_class=cls, dwt=dwt, eta=eta)
        ctx["te_bodies"].append(b)
        asked[(cls, dwt)] = b.get("events") or []
        return asked[(cls, dwt)]

    ev = ask("IA", 3000)
    rs = [e for e in ev if e.get("eventType") == "ICE_RESTRICTION"]
    rq = [e for e in ev if e.get("eventClassifierCode") == "REQ"]
    ok_parse = bool(rs) and all(a["min_ice_class"] in ("IA Super", "IA", "IB", "IC", "II", "III") and a["min_dwt"] > 0
                                for e in rs for a in e["basis"]["alternatives"])
    checks = [check("restrictions parsed: known ice class and a deadweight", ok_parse, f"{len(rs)} restrictions"),
              check("one REQ ARRIVAL", len(rq) == 1, f"{len(rq)}")]
    if len(rq) == 1:
        b = rq[0]["basis"]
        t = rq[0].get("eventDateTime")
        if b["eligible_at_eta"]:
            checks.append(check("qualifies at ETA → REQ = ETA, window closes after it",
                                t == eta and (b["eligible_until"] is None or p(b["eligible_until"]) > p(eta)),
                                f"REQ {t}, until {b['eligible_until']}"))
        else:
            checks.append(check("does not qualify at ETA → REQ is the first time it qualifies, after the ETA",
                                t is None or p(t) > p(eta), f"REQ {t}"))
        edges = {e.get("start") for e in rs} | {e.get("end") for e in rs}
        for k in ("eligible_until", "eligible_from"):
            if b.get(k):
                checks.append(check(f"{k} falls on a restriction's start or end", b[k] in edges, b[k]))
    elig = []
    for cls in ICE_LADDER:
        r = req_of(ask(cls, 3000))
        elig.append(bool(r and r[0]["basis"]["eligible_at_eta"]))
    checks.append(check("axiom: a higher ice class never qualifies less (IA Super ≥ IA ≥ IC ≥ II)",
                        all(elig[i] >= elig[i + 1] for i in range(len(elig) - 1)),
                        ", ".join(f"{c}: {e}" for c, e in zip(ICE_LADDER, elig))))
    small, big = (lambda r: bool(r and r[0]["basis"]["eligible_at_eta"]))(req_of(ask("IC", 1000))), \
        (lambda r: bool(r and r[0]["basis"]["eligible_at_eta"]))(req_of(ask("IC", 10000)))
    checks.append(check("axiom: a bigger ship never qualifies less (IC 10,000 t ≥ IC 1,000 t)", big >= small,
                        f"1000 t: {small}, 10000 t: {big}"))
    bad = []
    for (cls, dwt), evs in asked.items():
        r = req_of(evs)
        if not r:
            bad.append(f"{cls} {dwt}: no REQ")
            continue
        b = r[0]["basis"]
        exp = ice_recompute([e for e in evs if e.get("eventType") == "ICE_RESTRICTION"], cls, dwt, eta)
        got = (b["eligible_at_eta"], b.get("eligible_until"), b.get("eligible_from"))
        if got != exp:
            bad.append(f"{cls} {dwt}: site {got}, recomputed {exp}")
    checks.append(check("every answer agrees with the published restrictions, worked out again independently",
                        not bad, "; ".join(bad[:3]) or f"{len(asked)} ships"))
    # How many ports have a restriction in force, only announced, or only last winter's: the counts
    # /api/time-events states, worked out again from the per-port table of /api/ice.
    ice = site.get("/api/ice")
    made, pl = p(ice.get("made_utc")), ice.get("ports") or []
    n_now = sum(1 for x in pl if x.get("now") and x.get("since") and p(x["since"]) <= made)
    n_ann = sum(1 for x in pl if not x.get("now") and any(p(n["start"]) > made for n in x.get("next") or []))
    n_old = len(pl) - n_now - n_ann
    got_c = (src.get("in_force"), src.get("announced"), src.get("last_season"))
    checks.append(check("counts: in force = ports whose restriction has started and not ended; "
                        "in force + announced + last winter's only = ports listed (/api/ice)",
                        got_c == (n_now, n_ann, n_old) and sum(x or 0 for x in got_c) == len(pl),
                        f"stated {got_c}, worked out {(n_now, n_ann, n_old)} of {len(pl)}"))
    # Observed ice at the approaches (FMI/SMHI charts): in the ice season the chart must be at most
    # 3 days old and its numbers physical; out of season there is nothing to check.
    charts = ice.get("charts") or {}
    gate_chart = next((x.get("chart") for x in pl if x.get("locode") == code), None)
    chart_weak = False
    if charts.get("in_season"):
        ct = p(charts.get("chart_time"))
        chart_weak = ct is None or (made - ct).total_seconds() > 3 * 86400
        odd = [x["locode"] for x in pl if x.get("chart") and not (
            0 <= x["chart"].get("conc_mean", 0) <= 100 and 0 <= x["chart"].get("conc_max", 0) <= 100
            and x["chart"].get("thick_mean_cm", 0) >= 0 and 0 <= (x["chart"].get("model_conc_mean") or 0) <= 100)]
        checks.append(check("observed ice at the port approaches is physical (0-100 %, thickness ≥ 0 cm)", not odd,
                            ", ".join(odd[:5]) or f"{charts.get('ports')} ports, chart {charts.get('chart_time')}"))
    elif charts.get("error") or not charts.get("made_utc"):
        chart_weak = True
    st = status_of(checks, weak=src.get("source") != "live" or chart_weak)
    ans = None
    if len(rq) == 1:
        b = rq[0]["basis"]
        name = (rq[0].get("location") or {}).get("name") or code
        cur = b.get("restriction_at_eta")
        if b["eligible_at_eta"]:
            en = f"{name}: an IA ship of 3,000 t qualifies for icebreaker assistance at ETA {eta[5:16].replace('T', ' ')} (in force: {cur or 'none'})"
            tr = f"{name}: IA sınıfı 3.000 t'luk bir gemi {eta[5:16].replace('T', ' ')} ETA'sında buzkıran yardımı alabilir (yürürlükte: {cur or 'yok'})"
            if b["eligible_until"]:
                en += f"; the window closes {b['eligible_until'][:16].replace('T', ' ')}, arrive before it."
                tr += f"; pencere {b['eligible_until'][:16].replace('T', ' ')} tarihinde kapanıyor, ondan önce var."
            else:
                en += "; no stricter restriction announced."
                tr += "; daha sıkı bir kısıtlama duyurulmadı."
        else:
            en = f"{name}: an IA ship of 3,000 t does not qualify at its ETA (in force: {cur})" + (
                f"; it qualifies again from {b['eligible_from'][:16].replace('T', ' ')}." if b["eligible_from"] else "; no easing announced.")
            tr = f"{name}: IA sınıfı 3.000 t'luk bir gemi ETA'sında yardım alamaz (yürürlükte: {cur})" + (
                f"; {b['eligible_from'][:16].replace('T', ' ')} tarihinden itibaren alabilir." if b["eligible_from"] else "; duyurulmuş gevşeme yok.")
        live = src.get("source") == "live"
        ans = {"en": en + f" Now {n_now} winter ports have a restriction in force, {n_ann} only an announced one, and "
                          f"{n_old} list only last winter's, all ended ({'live' if live else 'last snapshot'}).",
               "tr": tr + f" Şu an {n_now} kış limanında yürürlükte kısıtlama var, {n_ann} limanda yalnızca duyurulmuş bir "
                          f"kısıtlama var, {n_old} liman ise yalnızca geçen kışın bitmiş kısıtlamalarını listeliyor "
                          f"({'canlı' if live else 'son kayıt'})."}
        if gate_chart and gate_chart.get("cells") and charts.get("in_season"):
            d_ = (charts.get("chart_time") or "")[:10]
            if gate_chart.get("share_ice"):
                th = gate_chart.get("thick_mean_cm")
                ans["en"] += (f" Ice chart of {d_} (FMI/SMHI): {gate_chart['conc_mean']:.0f} % ice within {charts.get('radius_km'):.0f} km"
                              + (f", {th} cm thick" if th else "") + f"; the model shows {gate_chart.get('model_conc_mean')} %.")
                ans["tr"] += (f" {d_} tarihli buz haritası (FMI/SMHI): {charts.get('radius_km'):.0f} km çevrede %{gate_chart['conc_mean']:.0f} buz"
                              + (f", {th} cm kalınlık" if th else "") + f"; model %{gate_chart.get('model_conc_mean')} gösteriyor.")
            else:
                ans["en"] += f" Ice chart of {d_} (FMI/SMHI): open water within {charts.get('radius_km'):.0f} km."
                ans["tr"] += f" {d_} tarihli buz haritası (FMI/SMHI): {charts.get('radius_km'):.0f} km çevrede açık su."
    return st, ans, checks, {"call": site.url("/api/time-events", ice=code, ice_class="IA", dwt=3000, eta=eta)}


# Names of data providers, satellite missions and products a page could claim to use. The test
# looks for each on the public pages; every one it finds must be in the site's own list of the
# sources it reads (/api/sources), with evidence. Case-sensitive, whole words.
SOURCE_VOCAB = ["NASA", "NOAA", "PO.DAAC", "SWOT", "GPM", "MODIS", "VIIRS", "Sentinel", "Jason", "CYGNSS", "PACE",
                "SMAP", "ICESat", "NISAR", "Landsat", "GRACE", "GHRSST", "ESA", "EUMETSAT", "Copernicus", "CMEMS",
                "ECMWF", "ERA5", "GFS", "HYCOM", "Fintraffic", "Digitraffic", "EMSA", "MRV", "THETIS", "GEBCO", "OSCAR",
                "Open-Meteo", "AISHub", "aisstream", "MarineTraffic", "Spire", "FMI", "SMHI", "Danish Maritime Authority",
                "Camport"]
PUBLIC_PAGES = ["/", "/bulletin", "/decisions", "/arrivals", "/chile", "/latam", "/oceania", "/bosphorus", "/ice", "/act", "/window", "/lab"]
SAT_CLAIMS = [re.compile(r"(\d+)\s+(?:NASA\s+)?(?:satellites?|satellite sources|NASA sources|uydu\w*)\b", re.I),
              re.compile(r"\+(\d+)\s*SATS?\b")]


def page_names(txt):
    """Source names and satellite-count claims on a page; comments (/* */, <!-- -->) are not claims."""
    txt = re.sub(r"<!--.*?-->", " ", txt, flags=re.S)
    txt = re.sub(r"/\*.*?\*/", " ", txt, flags=re.S)
    names = {v for v in SOURCE_VOCAB if re.search(r"(?<![A-Za-z0-9_])" + re.escape(v) + r"(?![A-Za-z0-9_])", txt)}
    claims = [int(m.group(1)) for pat in SAT_CLAIMS for m in pat.finditer(txt)]
    return names, claims


def cq_sources(site, ctx):
    reg = site.get("/api/sources")
    srcs = reg.get("sources") or []
    alias = {a: s["id"] for s in srcs for a in s.get("aliases") or []}
    n_sat = sum(1 for s in srcs if s.get("satellite"))
    ok_list = bool(srcs) and all(
        (s.get("kind") == "live" and s.get("parts") and s.get("read_by")) or
        (s.get("kind") == "fixed" and isinstance(s.get("evidence"), dict)) for s in srcs)
    named, unread, over = {}, [], []
    for path in PUBLIC_PAGES:
        names, claims = page_names(site.get_text(path))
        for n in names:
            named.setdefault(n, []).append(path)
        over += [f"{c} on {path}" for c in claims if c > n_sat]
    unread = [f"{n} ({', '.join(pp)})" for n, pp in sorted(named.items()) if n not in alias]
    fixed_bad = [s["id"] for s in srcs if s.get("kind") == "fixed" and not (s.get("evidence") or {}).get("present")]
    stale = [f"{s['id']}: {x['what']} read {x.get('age_h')} h ago (max {x['max_age_h']} h)"
             + (f", data {x.get('data_age_d')} d old (max {x['max_data_age_d']} d)" if x.get("max_data_age_d") else "")
             for s in srcs if s.get("kind") == "live" for x in s.get("parts") or [] if not x.get("fresh")]
    # the times the list states, against the APIs that serve the same data
    disagree = []
    by = {s["id"]: s for s in srcs}

    def part_t(sid, what):
        return next((x.get("read_utc") for x in (by.get(sid) or {}).get("parts") or [] if x["what"] == what), None)
    ds = site.get("/data_status")
    if part_t("nasa_ssh", "sea surface height") != ds.get("generated_utc"):
        disagree.append(f"NASA-SSH {part_t('nasa_ssh', 'sea surface height')} vs /data_status {ds.get('generated_utc')}")
    for sea_name, what in (("black_sea", "Black Sea waves and currents"), ("baltic", "Baltic waves, currents and sea ice")):
        b = p((sea(ctx["bulletin"], sea_name) or {}).get("forecast_utc"))
        a = p(part_t("copernicus", what))
        if b and (not a or abs((a - b).total_seconds()) > 60):
            disagree.append(f"{what} {a} vs /api/bulletin {b}")
    ice_t, ice_api = p(part_t("fintraffic", "winter navigation restrictions")), p(site.get("/api/ice").get("fetched_utc"))
    if ice_api and (not ice_t or abs((ice_t - ice_api).total_seconds()) > 31 * 60):
        disagree.append(f"winter navigation {ice_t} vs /api/ice {ice_api}")
    checks = [check("the site lists its sources, each with how it is read", ok_list, f"{len(srcs)} sources"),
              check("every source named on the public pages is in that list", not unread,
                    "; ".join(unread[:6]) or f"{len(named)} names on {len(PUBLIC_PAGES)} pages"),
              check("no page claims more satellite sources than the list shows", not over,
                    "; ".join(over[:4]) or f"list: {n_sat}"),
              check("fixed datasets and methods are in the deployed code", not fixed_bad, ", ".join(fixed_bad)),
              check("the list's read times agree with the APIs that serve the same data", not disagree,
                    "; ".join(disagree[:3])),
              check("every live source was read within its interval, and its newest data is not too old", not stale,
                    "; ".join(stale[:4]))]
    st = "fail" if not all(c["ok"] for c in checks[:5]) else ("weak" if stale else "pass")
    used = sorted({alias[n] for n in named if n in alias})
    names = ", ".join(by[i].get("short") or by[i]["name"] for i in used)
    # the oldest data behind a live source (its data date where it has one, else when it was read)
    parts = [(p(x.get("data_to") or x.get("read_utc")), by[s["id"]].get("short") or s["name"], x)
             for s in srcs if s.get("kind") == "live" for x in s.get("parts") or [] if x.get("read_utc")]
    old = min(parts, key=lambda t: t[0]) if parts else None
    en_old = tr_old = ""
    if old:
        d, nm, x = old
        en_old = f" Oldest data: {nm} {x['what']} up to {iso(d)[:10]}, read {str(x['read_utc'])[:10]}."
        tr_old = f" En eski veri: {nm} {x['what']}, {iso(d)[:10]} tarihine kadar; {str(x['read_utc'])[:10]} tarihinde okundu."
    ans = {"en": f"The public pages name {len(used)} sources ({names}); each is on the site's list of sources it reads, "
                 f"with evidence, and no page claims more satellite sources than the {n_sat} listed." + en_old
                 + (f" Named but not shown to be read: {', '.join(unread[:4])}." if unread else "")
                 + (f" Not read within its interval: {'; '.join(stale[:2])}." if stale else ""),
           "tr": f"Kamuya açık sayfalar {len(used)} kaynağın adını veriyor ({names}); her biri sitenin okuduğu kaynaklar "
                 f"listesinde, kanıtıyla; hiçbir sayfa listelenen {n_sat} uydu kaynağından fazlasını iddia etmiyor." + tr_old
                 + (f" Adı geçen ama okunduğu gösterilmeyen: {', '.join(unread[:4])}." if unread else "")
                 + (f" Zamanında okunmayan: {'; '.join(stale[:2])}." if stale else "")}
    return st, ans, checks, {"call": "/api/sources", "pages": PUBLIC_PAGES}


DIGITS_ID = re.compile(r"\b\d{7}\b|\b\d{9}\b")


def _strings(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in ("url", "id", "form"):
                yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)
    elif isinstance(obj, str):
        yield obj


def cq_act(site, ctx):
    d = site.get("/api/act")
    act, cal = d.get("act"), d.get("calibration")
    form = d.get("form") or ""
    c = ((cal or {}).get("tr_bosphorus") or {}).get("passage_share") or {}
    # what K6 used: the share on the Bosphorus waiting event
    wt = [e for b in ctx["te_bodies"] for e in (b.get("events") or []) if e.get("eventType") == "STRAIT_WAITING"]
    used = (wt[0]["basis"].get("passage_share"), wt[0]["basis"].get("share_source")) if wt else (None, None)
    if c.get("active"):
        cal_ok = (c.get("n") or 0) >= (c.get("min_n") or 5) and c["bounds"][0] <= c["value"] <= c["bounds"][1] \
            and used == (c["value"], "calibrated")
        cal_txt = f"calibrated {c['value']} from {c.get('n')} reports; K6 used {used}"
    else:
        cal_ok = used[1] in (None, "default") and (used[0] is None or abs(used[0] - 0.5) < 1e-9)
        cal_txt = f"default 0.5 ({c.get('reason') or 'no calibration yet'}); K6 used {used}"
    # The site form (/act): its check must apply the issue form's rules. Only /api/act/check is
    # called, which opens nothing: a report with a bad time is refused, a complete one passes.
    sf, state = d.get("site_form") or "", d.get("site_form_state")
    page = site.get_text(sf) if sf.startswith("/") else ""
    day = now_utc().replace(second=0, microsecond=0)
    good = {"gate": "Istanbul Strait (Bosphorus): transit", "direction": "Southbound (Black Sea to Marmara)",
            "port": "", "arrived": f"{day - timedelta(days=3):%Y-%m-%d %H:%M}",
            "passed": f"{day - timedelta(days=1):%Y-%m-%d %H:%M}", "ship_type": "Crude oil tanker",
            "length": "250-299 m", "dwt": "Not applicable", "ice_class": "Not applicable",
            "icebreaker": "Not applicable", "times_from": "Agent or operator record", "confirm": True}
    s_bad, a_bad = site.post("/api/act/check", dict(good, arrived="yesterday morning"))
    s_id, a_id = site.post("/api/act/check", dict(good, port="IMO 9876543"))
    s_ok, a_ok = site.post("/api/act/check", good)
    served = 'id="actform"' in page
    form_ok = (served and "/api/act/check" in page and s_ok == 200 and a_ok.get("ok") is True
               and s_bad == 400 and any("not YYYY-MM-DD HH:MM" in x for x in a_bad.get("problems") or [])
               and s_id == 400 and any("IMO or MMSI" in x for x in a_id.get("problems") or []))
    site_txt = (f"/act served: {served}; bad time -> {s_bad}, identity -> {s_id}, "
                f"complete report -> {s_ok}; token {state}")
    checks = [check("the report form is linked", form.startswith("https://github.com/") and "act_report" in form, form),
              check("the site form (/act) checks a report by the issue form's rules: a bad time and anything like an "
                    "IMO number are refused, a complete report passes (nothing is opened)", form_ok, site_txt),
              check("the site form's token is not rejected by GitHub (off is allowed: the GitHub form is then the "
                    "way in)", state in ("on", "off", "unknown"), state),
              check("a share learned from reports is used only inside its guards (enough reports, bounds), "
                    "otherwise the default", cal_ok, cal_txt)]
    reps = (act or {}).get("reports") or []
    if act:
        evs = [e for r in reps for e in r.get("events") or []]
        bad = event_checks(evs)
        late = [e["id"] for e in evs if e.get("eventClassifierCode") != "ACT" or
                (e.get("eventDateTime") and p(e["eventDateTime"]) > now_utc() + timedelta(minutes=10))]
        ids = find_identity(act, "act") + [x[:40] for x in _strings(act) if DIGITS_ID.search(x)]
        arith = []
        for r in reps:
            ch = r.get("check") or {}
            if r.get("gate") == "bosphorus" and ch.get("error_h") is not None:
                if abs(ch["actual_wait_h"] - ch["estimated_delay_h"] - ch["error_h"]) > 0.15:
                    arith.append(f"#{r['report']} error")
                ru = ch.get("report_used") or {}
                if ru and ch["estimated_delay_h"] + 0.2 < (ch.get("passage_share") or 0.5) * ru["round_trip_days"] * 24:
                    arith.append(f"#{r['report']} estimate below the reported queue")
        checks += [check("every reported event is a tirion.time-event/1 ACT with an ISO time, not in the future",
                         not bad and not late, ", ".join((bad + late)[:3]) or f"{len(evs)} events"),
                   check("no ship identity in the reports (IMO, MMSI, name, call sign)", not ids, ", ".join(ids[:3])),
                   check("each Bosphorus check worked out again: error = actual wait - estimate, and the estimate is "
                         "at least the reported queue share", not arith, ", ".join(arith[:3]))]
    else:
        checks.append(check("the ACT record is served (none published yet is fine)",
                            d.get("error") in (None, "not_published_yet"), d.get("error")))
    n = len(reps)
    st = status_of(checks, weak=n == 0)
    b, w = (act or {}).get("bosphorus") or {}, (act or {}).get("winter_port") or {}
    if n:
        en = (f"{n} reported actual times. Bosphorus: {b.get('n', 0)} transits, Tirion's estimate off by "
              f"{b.get('mean_error_h')} h on average ({b.get('mean_abs_error_h')} h absolute). Winter ports: "
              f"{w.get('agree', 0)} agree, {w.get('disagree', 0)} disagree with the ice window.")
        tr = (f"{n} gerçekleşen saat bildirildi. Boğaz: {b.get('n', 0)} geçiş, Tirion'un tahmini ortalama "
              f"{b.get('mean_error_h')} sa sapmış ({b.get('mean_abs_error_h')} sa mutlak). Kış limanları: "
              f"{w.get('agree', 0)} uyuşuyor, {w.get('disagree', 0)} uyuşmuyor.")
    else:
        en = "No reported actual times yet: the form is open, and every report will check Tirion's estimate."
        tr = "Henüz bildirilen gerçekleşen saat yok: form açık, her bildirim Tirion'un tahminini sınayacak."
    en += f" Passage share: {cal_txt}. Site form (/act): {state}."
    tr += f" Geçiş payı: {cal_txt}. Site formu (/act): {state}."
    return st, {"en": en, "tr": tr}, checks, {"call": "/api/act", "form": form}


def cq_gates(site, ctx):
    reg = site.get("/api/gates")
    gates = reg.get("gates") or []
    known = {q["id"] for q in QUESTIONS}
    res = {r["id"]: r["status"] for r in ctx.get("results") or []}
    ids = [g.get("id") for g in gates]
    unknown = [f"{g['id']}: {q}" for g in gates for q in g.get("questions") or [] if q not in known]
    uncovered = [g["id"] for g in gates if g.get("focus") and
                 not any(res.get(q) in ("pass", "weak") for q in g.get("questions") or [])]
    straits = [g for g in gates if g.get("kind") == "strait"]
    need = ("stale_days", "transit_h", "approach_nm", "day_rate_usd", "passage_share", "passage_share_bounds",
            "ledger", "rules")
    cfg_bad = [f"{g['id']}: {k}" for g in straits for k in need if k not in (g.get("config") or {})]
    lab = [g["id"] for g in gates if not g.get("focus")]
    lab_open = [g["id"] for g in gates if not g.get("focus") and not g.get("questions")]
    checks = [check("the registry lists gates with unique ids", bool(gates) and len(set(ids)) == len(ids), f"{len(gates)} gates"),
              check("every question a gate names exists", not unknown, ", ".join(unknown[:3])),
              check("every focus gate (Black Sea, Baltic) is covered by a question that answered today", not uncovered,
                    ", ".join(uncovered) or ", ".join(g["id"] for g in gates if g.get("focus"))),
              check("every strait is fully configured in the registry", not cfg_bad and bool(straits), ", ".join(cfg_bad[:3]))]
    ans = {"en": f"{len(gates)} gates in the registry; the {len(gates) - len(lab)} focus gates are each covered by a "
                 f"question that answered today." + (f" Laboratory gates without a question: {', '.join(lab_open)}." if lab_open else ""),
           "tr": f"Kayıt defterinde {len(gates)} kapı var; {len(gates) - len(lab)} odak kapının her birini bugün cevap veren bir "
                 f"soru kapsıyor." + (f" Sorusu olmayan laboratuvar kapıları: {', '.join(lab_open)}." if lab_open else "")}
    return status_of(checks), ans, checks, {"call": "/api/gates"}


XW_SCHEMA = "tirion.crosswalk/1"
XW_MATCH = ("exactMatch", "closeMatch", "relatedMatch", "none")
XW_HOSTS = {"aviation": ("eurocontrol.int", "icao.int"), "maritime": ("dcsa.org", "imo.org", "iala.int", "iho.int")}
XW_REVIEW_D = 400


def _host_ok(url, side):
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return url.startswith("https://") and any(host == h or host.endswith("." + h) for h in XW_HOSTS[side])


def cq_crosswalk(site, ctx):
    """T11: the time language set beside Airport CDM. Every classifier Tirion defines and every kind of event
    it published today has a row; a pair is 'the same' only where both standards use the same word; every
    'same' or 'close' pair cites the standard of each side it names, on that standard body's own site."""
    xw = site.get("/api/crosswalk")
    cls_rows = [r for r in xw.get("classifiers") or [] if isinstance(r, dict)]
    ev_rows = [r for r in xw.get("events") or [] if isinstance(r, dict)]
    src = {x.get("id"): x for x in xw.get("sources") or [] if isinstance(x, dict) and x.get("id")}
    evs = [e for b in ctx["te_bodies"] for e in (b.get("events") or [])]
    used_ev = {e.get("eventType") for e in evs} - {None}
    mapped_cls = {r.get("tirion") for r in cls_rows if r.get("tirion")}
    mapped_ev = {r.get("tirion") for r in ev_rows if r.get("tirion")}
    rows = [("kind", r) for r in cls_rows] + [("event", r) for r in ev_rows]
    bad_match = [f"{k} {r.get('tirion') or r.get('acdm')}" for k, r in rows if r.get("match") not in XW_MATCH]
    # 'no equivalent' exactly where one side is empty
    incoherent = [f"{k} {r.get('tirion') or r.get('acdm')}" for k, r in rows
                  if r.get("match") in XW_MATCH and (r.get("match") == "none") != (not (r.get("tirion") and r.get("acdm")))]
    bad_exact = [f"kind {r.get('tirion')}" for r in cls_rows if r.get("match") == "exactMatch"
                 and not (r.get("dcsa_word") and r.get("dcsa_word") == r.get("acdm_word"))]
    bad_exact += [f"event {r.get('tirion')}" for r in ev_rows if r.get("match") == "exactMatch"]

    def cited(r, side):
        return any((src.get(i) or {}).get("side") == side and _host_ok((src.get(i) or {}).get("url"), side)
                   for i in r.get("sources") or [])
    unsourced = []
    for k, r in rows:
        if r.get("match") in ("exactMatch", "closeMatch"):
            sides = ["aviation"] + (["maritime"] if k == "kind" else [])
            unsourced += [f"{k} {r.get('tirion')}: {sd}" for sd in sides if not cited(r, sd)]
    age_d = None
    if xw.get("reviewed_utc"):
        try:
            age_d = (now_utc() - p(xw["reviewed_utc"])).total_seconds() / 86400
        except (TypeError, ValueError):
            age_d = None
    checks = [check("the crosswalk is served in its schema, with kinds of time and events", xw.get("schema") == XW_SCHEMA
                    and bool(cls_rows) and bool(ev_rows), f"{len(cls_rows)} kinds, {len(ev_rows)} events"),
              check("every time classifier Tirion defines has a row, and no other", mapped_cls == CLASSIFIERS,
                    ",".join(sorted(mapped_cls ^ CLASSIFIERS))),
              check("every kind of event the site published today has a row", bool(used_ev) and used_ev <= mapped_ev,
                    ",".join(sorted(used_ev - mapped_ev)) or f"{len(used_ev)} kinds published"),
              check("every pair says how close it is, and 'no equivalent' exactly where one side is empty",
                    not bad_match and not incoherent, ", ".join((bad_match + incoherent)[:3])),
              check("'same' only where both standards use the same word; no event is called the same", not bad_exact,
                    ", ".join(bad_exact[:3])),
              check("every 'same' or 'close' pair cites the standard of each side, on that body's own site", not unsourced,
                    ", ".join(unsourced[:3])),
              ]
    review = check("reviewed within the last 400 days (otherwise weak: the standards may have moved on)",
                   age_d is not None and age_d <= XW_REVIEW_D, "—" if age_d is None else f"{age_d:.0f} d")
    status = status_of(checks, weak=not review["ok"])
    checks.append(review)
    n = {m: sum(1 for _, r in rows if r.get("match") == m) for m in XW_MATCH}
    ans = {"en": f"{len(cls_rows)} kinds of time and {len(ev_rows)} events set beside Airport CDM: {n['exactMatch']} the same, "
                 f"{n['closeMatch']} close, {n['relatedMatch']} related, {n['none']} with no equivalent.",
           "tr": f"{len(cls_rows)} zaman türü ve {len(ev_rows)} olay havalimanı CDM'inin yanına kondu: {n['exactMatch']} aynı, "
                 f"{n['closeMatch']} yakın, {n['relatedMatch']} ilişkili, {n['none']} karşılığı yok."}
    return status, ans, checks, {"call": "/api/crosswalk, /api/time-events"}


SEAL_RAW = os.environ.get("SEAL_RAW", "https://raw.githubusercontent.com/Batimetrix/batimetrix")
SAT_RAW = os.environ.get("SAT_RAW", SEAL_RAW + "/sat-data")
SAT_RULES = {"radius_km": 15.0, "min_n": 3, "end_km": 30.0, "max_lead_h": 120, "window_d": 30}
SAT_LEADS = [("0-24", 0, 24), ("24-48", 24, 48), ("48-72", 48, 72), ("72-120", 72, 120)]
SAT_WEAK_H, SAT_FAIL_H = 30, 72       # sat_truth.yml runs every 6 hours
SAT_VERDICT_N = 30
SAT_SAMPLE = 6


def _km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def _fc_at(data, route, idx, t):
    """Hs (m) of one forecast version at a route point and time, written again here (not imported)."""
    r = (data.get("routes") or {}).get(route) or {}
    ts = [p(x) for x in r.get("times") or []]
    hs = r.get("hs") or []
    for k in range(len(ts) - 1):
        if ts[k] <= t <= ts[k + 1]:
            w = (t - ts[k]).total_seconds() / (ts[k + 1] - ts[k]).total_seconds()
            return (hs[k][idx] + w * (hs[k + 1][idx] - hs[k][idx])) / 10.0
    return None


def _sat_scores(ms):
    out = {}
    for name, lo, hi in SAT_LEADS:
        xs = [m for m in ms if lo <= m["lead_h"] < hi]
        if not xs:
            out[name] = {"n": 0}
            continue
        d = [m["hs_fc"] - m["hs_sat"] for m in xs]
        out[name] = {"n": len(xs), "bias_m": sum(d) / len(d), "rmse_m": math.sqrt(sum(x * x for x in d) / len(d))}
    return out


def cq_sat_check(site, ctx):
    """K8: the Black Sea wave forecasts against what satellite altimeters measured. The scores are
    recomputed here from matchups.jsonl; a sample of forecast values is read again from the issued
    waves_blacksea.json at its commit; every matchup keeps the rules (issued before the pass, lead,
    distance, away from the ends of the route)."""
    api = site.get("/api/sat")
    r = api.get("report")
    if not r:
        err = api.get("error") or "none"
        chk = [check("the satellite check is published", False, err)]
        ans = {"en": "The satellite check is not published yet: sat_truth.yml makes it on its first run.",
               "tr": "Uydu kontrolü henüz yayımlanmadı: sat_truth.yml ilk çalışmasında üretir."}
        return ("weak" if err == "not_published_yet" else "fail"), ans, chk, {"call": "/api/sat"}
    made = p(r.get("made_utc"))
    age_h = (now_utc() - made).total_seconds() / 3600 if made else None
    n_total = (r.get("counts") or {}).get("matchups") or 0
    read_err = None
    try:
        lines = [json.loads(l) for l in _get_bytes(f"{SAT_RAW}/matchups.jsonl").decode().splitlines() if l.strip()]
        passes = [json.loads(l) for l in _get_bytes(f"{SAT_RAW}/passes.jsonl").decode().splitlines() if l.strip()]
    except Exception as e:  # noqa
        lines, passes, read_err = [], [], f"{type(e).__name__}"
    # the file only grows: the report was made from its first n_total lines
    ms = lines[:n_total]
    short = not read_err and len(lines) < n_total
    pkey = {f"{c['mission']}|{c['route']}|{c['pt']}|{c['t']}": c for c in passes}
    rules_bad, dup = [], set()
    for m in ms:
        key = (m.get("pass"), m.get("commit"))
        if key in dup:
            rules_bad.append(f"twice: {m.get('pass')}")
        dup.add(key)
        c = pkey.get(m.get("pass"))
        t, g = p(m.get("t")), p(m.get("generated_utc"))
        lead = (t - g).total_seconds() / 3600 if t and g else None
        if c is None:
            rules_bad.append(f"no pass {m.get('pass')}")
        elif abs(c["hs"] - m["hs_sat"]) > 1e-6 or (c.get("n") or 0) < SAT_RULES["min_n"]:
            rules_bad.append(f"measured value {m.get('pass')}")
        elif _km((c["lat"], c["lon"]), (c["pt_lat"], c["pt_lon"])) > SAT_RULES["radius_km"]:
            rules_bad.append(f"too far {m.get('pass')}")
        if lead is None or lead < 0 or lead > SAT_RULES["max_lead_h"] or abs(lead - m["lead_h"]) > 0.05:
            rules_bad.append(f"lead {m.get('pass')} {m.get('lead_h')}")
        if len(rules_bad) > 20:
            break
    # a sample of forecast values, read again from the file as issued
    sample, fc_bad, ends_bad, file_err = [], [], [], []
    for m in sorted(ms, key=lambda m: m["t"], reverse=True):
        if m["commit"] not in {x["commit"] for x in sample}:
            sample.append(m)
        if len(sample) >= SAT_SAMPLE:
            break
    for m in sample:
        try:
            data = json.loads(_get_bytes(f"{SEAL_RAW}/{m['commit']}/waves_blacksea.json"))
        except Exception as e:  # noqa
            file_err.append(f"{m['commit'][:10]}: {type(e).__name__}")
            continue
        if data.get("generated_utc") and p(data["generated_utc"]) != p(m["generated_utc"]):
            fc_bad.append(f"{m['commit'][:10]} issued {data.get('generated_utc')}")
            continue
        pts = ((data.get("routes") or {}).get(m["route"]) or {}).get("pts") or []
        if m["pt"] >= len(pts):
            fc_bad.append(f"{m['commit'][:10]} no point {m['pt']}")
            continue
        along = sum(_km(a, b) for a, b in zip(pts[:m["pt"]], pts[1:m["pt"] + 1]))
        total = sum(_km(a, b) for a, b in zip(pts, pts[1:]))
        if along < SAT_RULES["end_km"] or total - along < SAT_RULES["end_km"]:
            ends_bad.append(f"{m['route']} {m['pt']}")
        fc = _fc_at(data, m["route"], m["pt"], p(m["t"]))
        if fc is None or abs(fc - m["hs_fc"]) > 0.011:
            fc_bad.append(f"{m['commit'][:10]} {m['route']}#{m['pt']}: {m['hs_fc']} vs {fc if fc is None else round(fc, 3)}")
    # the scores, recomputed
    recent = [m for m in ms if made and made - p(m["t"]) <= timedelta(days=SAT_RULES["window_d"])]
    mine, theirs, score_bad = _sat_scores(recent), r.get("scores_30d") or {}, []
    for name, _, _ in SAT_LEADS:
        a, b = mine[name], theirs.get(name) or {}
        if a["n"] != (b.get("n") or 0) or (a["n"] and (abs(a["bias_m"] - b["bias_m"]) > 0.002 or abs(a["rmse_m"] - b["rmse_m"]) > 0.002)):
            score_bad.append(f"{name}: site n={b.get('n')} bias={b.get('bias_m')}, here n={a['n']} bias={round(a.get('bias_m', 0), 3)}")
    n48 = mine["0-24"]["n"] + mine["24-48"]["n"]
    v = r.get("verdict") or {}
    want = "measured" if n48 >= SAT_VERDICT_N else "too_few"
    bias48 = ((mine["0-24"].get("bias_m", 0) * mine["0-24"]["n"] + mine["24-48"].get("bias_m", 0) * mine["24-48"]["n"]) / n48) if n48 else None
    verdict_ok = v.get("status") == want and (want == "too_few" or abs((v.get("bias_m") or 0) - bias48) <= 0.002)
    rules_same = all((r.get("method") or {}).get(k) == x for k, x in SAT_RULES.items())
    checks = [check(f"the check is at most {SAT_FAIL_H} h old (it runs every 6 hours)", age_h is not None and age_h <= SAT_FAIL_H,
                    "—" if age_h is None else f"{age_h:.1f} h"),
              check("it uses the same rules as this check", rules_same, json.dumps({k: (r.get("method") or {}).get(k) for k in SAT_RULES})),
              check("the record could be read and holds every matchup the report counts", not read_err and not short,
                    read_err or f"{len(lines)} lines, report counts {n_total}"),
              check("every matchup keeps the rules: a real pass, at least 3 measurements within 15 km, issued before it",
                    not rules_bad, "; ".join(rules_bad[:3]) or f"{len(ms)} matchups"),
              check("forecast values read again from the file as issued agree", not fc_bad and not file_err,
                    "; ".join((fc_bad + file_err)[:3]) or f"{len(sample)} versions checked"),
              check("no matchup is at a port approach (within 30 km of a route end)", not ends_bad, "; ".join(ends_bad[:3])),
              check("the scores are what the matchups give (recomputed here)", not score_bad, "; ".join(score_bad[:2])),
              check("the verdict follows from the numbers", verdict_ok, f"{v.get('status')} (here {want}, {n48} within 48 h)")]
    weak_checks = [check(f"the check ran within {SAT_WEAK_H} h", age_h is not None and age_h <= SAT_WEAK_H,
                         "—" if age_h is None else f"{age_h:.1f} h"),
                   check("at least one satellite's measurements came through on the last run", (api.get("missions_read") or 0) > 0,
                         f"{api.get('missions_read')} missions"),
                   check(f"at least {SAT_VERDICT_N} matchups within 48 h of issue, enough for a verdict", n48 >= SAT_VERDICT_N, f"{n48}")]
    status = status_of(checks, weak=not all(c["ok"] for c in weak_checks))
    s24 = mine["24-48"]
    if want == "measured":
        side_en, side_tr = ("higher", "yüksek") if bias48 > 0 else ("lower", "düşük")
        en = (f"Within 48 h of issue the Black Sea wave forecasts were on average {abs(bias48):.2f} m {side_en} than the satellites "
              f"measured ({n48} matchups over {SAT_RULES['window_d']} days"
              + (f"; 24-48 h ahead RMSE {s24['rmse_m']:.2f} m" if s24["n"] else "") + "). Reported, not applied.")
        tr = (f"Yayımdan sonraki 48 saat içinde Karadeniz dalga tahminleri uyduların ölçtüğünden ortalama {abs(bias48):.2f} m daha {side_tr} "
              f"çıktı ({SAT_RULES['window_d']} günde {n48} eşleşme"
              + (f"; 24-48 saat öncesi RMSE {s24['rmse_m']:.2f} m" if s24["n"] else "") + "). Yalnızca raporlanır, uygulanmaz.")
        tr = re.sub(r"(\d)\.(\d)", r"\1,\2", tr)
    else:
        en = (f"{len(passes)} satellite passes near the routes so far, {n48} matchups within 48 h of issue; "
              f"a verdict waits for {SAT_VERDICT_N}.")
        tr = (f"Şu ana kadar rotaların yakınından {len(passes)} uydu geçişi, yayımdan sonraki 48 saat içinde {n48} eşleşme; "
              f"karar için {SAT_VERDICT_N} bekleniyor.")
    return status, {"en": en, "tr": tr}, checks + weak_checks, {"call": "/api/sat + sat-data/matchups.jsonl + waves_blacksea.json at each commit"}

SEAL_GH_API = os.environ.get("SEAL_GH_API", "https://api.github.com/repos/Batimetrix/batimetrix")
SEAL_SOURCES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seal_sources.json")
SEAL_STALE_H = 8          # seal.yml runs after every data workflow and at least every 6 hours
SEAL_LAG_H = 8            # a version older than this must be sealed
SEAL_PENDING_H = 30       # a batch should be anchored in Bitcoin within about a day
SEAL_SAMPLE = 6
TAG_BITCOIN = bytes.fromhex("0588960d73d71901")


def _get_bytes(url, token=None):
    h = {"User-Agent": "tirion-competency"}
    if token and url.startswith("https://api.github.com"):
        h["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return r.read()


def _newest_commit(branch, path):
    """(sha, commit time) of the newest commit on branch that touched path, from GitHub's API."""
    if SEAL_GH_API.startswith("file://"):
        url = f"{SEAL_GH_API}/{branch}/{path}.json"
    else:
        url = (f"{SEAL_GH_API}/commits?sha={urllib.parse.quote(branch)}&path={urllib.parse.quote(path)}&per_page=1")
    d = json.loads(_get_bytes(url, os.environ.get("GITHUB_TOKEN")))
    c = d[0]
    return c["sha"], p(c["commit"]["committer"]["date"])


def cq_seals(site, ctx):
    """T12: the sealed record. Every forecast and record in seal_sources.json is sealed within hours of
    being made; the fingerprints are recomputed here from the files GitHub serves; the batches chain;
    and the proofs reach Bitcoin."""
    api = site.get("/api/seals")
    ix = api.get("index")
    if not ix:
        checks = [check("the sealed record is published", False, api.get("error") or "none")]
        ans = {"en": "The sealed record is not published yet: seal.yml makes it on its first run.",
               "tr": "Mühürlü kayıt henüz yayımlanmadı: seal.yml ilk çalışmasında üretecek."}
        return "weak", ans, checks, {"call": "/api/seals"}
    with open(SEAL_SOURCES, encoding="utf-8") as f:
        manifest = json.load(f)["sources"]
    st = ix.get("sources") or {}
    missing = [m["id"] for m in manifest if (st.get(m["id"]) or {}).get("branch") != m["branch"]
               or (st.get(m["id"]) or {}).get("path") != m["path"] or not (st.get(m["id"]) or {}).get("last")]
    # a source added to the manifest has nothing to seal until its producer's first run: that is a wait,
    # not a gap, for as long as any version may wait (SEAL_LAG_H)
    waiting = []
    for mid in list(missing):
        m = next(x for x in manifest if x["id"] == mid)
        try:
            _, when = _newest_commit(m["branch"], m["path"])
        except Exception:  # noqa: no branch or no file yet
            waiting.append(f"{mid} (no version yet)")
            missing.remove(mid)
            continue
        if now_utc() - when <= timedelta(hours=SEAL_LAG_H):
            waiting.append(f"{mid} (first version {(now_utc() - when).total_seconds() / 3600:.1f} h old)")
            missing.remove(mid)
    made = p(ix["made_utc"]) if ix.get("made_utc") else None
    age_h = (now_utc() - made).total_seconds() / 3600 if made else None
    # fingerprints recomputed from the bytes GitHub serves for each sealed commit
    sample = []
    for e in ix.get("recent") or []:
        if e.get("source") not in {x["source"] for x in sample}:
            sample.append(e)
        if len(sample) >= SEAL_SAMPLE:
            break
    wrong, unread = [], []
    for e in sample:
        try:
            b = _get_bytes(f"{SEAL_RAW}/{e['commit']}/{e['path']}")
            if hashlib.sha256(b).hexdigest() != e.get("sha256"):
                wrong.append(f"{e['source']} {e['commit'][:10]}")
        except Exception as x:  # noqa
            unread.append(f"{e['source']}: {type(x).__name__}")
    # the newest batches: their own fingerprints, and each names the one before
    bs = (ix.get("batches") or [])[-3:]
    chain_bad, files = [], {}
    for b in bs:
        try:
            files[b["path"]] = _get_bytes(f"{SEAL_RAW}/seal-data/{b['path']}")
        except Exception as x:  # noqa
            chain_bad.append(f"{b['path']}: {type(x).__name__}")
    for k, b in enumerate(bs):
        body = files.get(b["path"])
        if body is None:
            continue
        if hashlib.sha256(body).hexdigest() != b.get("sha256"):
            chain_bad.append(f"{b['path']}: fingerprint")
        try:
            inner = json.loads(body)
            if len(inner.get("entries") or []) != b.get("entries") or inner.get("prev") != b.get("prev"):
                chain_bad.append(f"{b['path']}: contents")
        except ValueError:
            chain_bad.append(f"{b['path']}: not JSON")
        if k > 0 and bs[k - 1]["path"] in files and b.get("prev") != hashlib.sha256(files[bs[k - 1]["path"]]).hexdigest():
            chain_bad.append(f"{b['path']}: prev")
    # the newest version of every source, as GitHub lists it, is sealed once it is a few hours old
    unsealed, api_err = [], []
    wait_ids = {w.split(" ")[0] for w in waiting}
    for m in manifest:
        if m["id"] in wait_ids:
            continue
        last = (st.get(m["id"]) or {}).get("last") or {}
        try:
            sha, when = _newest_commit(m["branch"], m["path"])
        except Exception as x:  # noqa
            api_err.append(f"{m['id']}: {type(x).__name__}")
            continue
        if sha == last.get("commit") or now_utc() - when <= timedelta(hours=SEAL_LAG_H):
            continue
        try:
            fp = hashlib.sha256(_get_bytes(f"{SEAL_RAW}/{sha}/{m['path']}")).hexdigest()
        except Exception as x:  # noqa
            api_err.append(f"{m['id']}: {type(x).__name__}")
            continue
        if fp != last.get("sha256"):
            unsealed.append(f"{m['id']} {sha[:10]} ({(now_utc() - when).total_seconds() / 3600:.0f} h)")
    # Bitcoin: the proof files themselves hold the attestation
    late = []
    for b in ix.get("batches") or []:
        if now_utc() - p(b["made_utc"]) <= timedelta(hours=SEAL_PENDING_H):
            continue
        if b.get("ots") != "complete":
            late.append(b["path"])
    last_b = bs[-1] if bs else None
    proof_ok = None
    if last_b and last_b.get("ots") == "complete":
        try:
            proof_ok = TAG_BITCOIN in _get_bytes(f"{SEAL_RAW}/seal-data/{last_b['path']}.ots")
        except Exception:  # noqa
            proof_ok = False
    checks = [check("the sealed record is published and lists every source in seal_sources.json", not missing,
                    ", ".join(missing[:4]) or f"{len(manifest)} sources"),
              check(f"the seal loop ran within {SEAL_STALE_H} h", age_h is not None and age_h <= SEAL_STALE_H,
                    "—" if age_h is None else f"{age_h:.1f} h ago"),
              check("fingerprints recomputed from the files GitHub serves match the record", bool(sample) and not wrong
                    and not unread, ", ".join((wrong + unread)[:3]) or f"{len(sample)} checked"),
              check("the newest batches are intact and each names the one before", bool(bs) and not chain_bad,
                    ", ".join(chain_bad[:3]) or f"{len(bs)} batches"),
              check(f"the newest version of every source is sealed once it is {SEAL_LAG_H} h old", not unsealed,
                    ", ".join(unsealed[:3]) or "all sealed"),
              check("a proof marked as anchored in Bitcoin holds the Bitcoin attestation", proof_ok is not False,
                    "not yet anchored" if proof_ok is None else ("ok" if proof_ok else last_b["path"]))]
    weak_checks = [check(f"every batch older than {SEAL_PENDING_H} h is anchored in Bitcoin", not late,
                         ", ".join(late[:3]) or "all anchored"),
                   check("GitHub's list of commits could be read for every source", not api_err, ", ".join(api_err[:3])),
                   check("every source in seal_sources.json has its first version sealed", not waiting,
                         ", ".join(waiting[:3]) or "all")]
    status = status_of(checks, weak=not all(c["ok"] for c in weak_checks))
    c = ix.get("counts") or {}
    lag = (ix.get("lag_h") or {}).get("median")
    ans = {"en": f"{c.get('versions', 0)} versions sealed in {c.get('batches', 0)} batches since {str(ix.get('started_utc'))[:10]}; "
                 f"{c.get('bitcoin', 0)} batches anchored in Bitcoin, {c.get('pending', 0)} waiting. Median time to seal: "
                 + ("—" if lag is None else f"{lag} h") + ".",
           "tr": f"{str(ix.get('started_utc'))[:10]} tarihinden bu yana {c.get('batches', 0)} pakette {c.get('versions', 0)} sürüm mühürlendi; "
                 f"{c.get('bitcoin', 0)} paket Bitcoin'e bağlandı, {c.get('pending', 0)} paket bekliyor. Mühre ortanca süre: "
                 + ("—" if lag is None else f"{lag} sa") + "."}
    return status, ans, checks + weak_checks, {"call": "/api/seals, raw.githubusercontent.com, api.github.com"}


def gap(keywords, plan):
    def run(site, ctx):
        body = site.get("/api/time-events")
        names = (body.get("locations") or []) + (body.get("routes") or []) + (body.get("tide_rules") or []) + \
            (body.get("straits") or [])
        hit = [n for n in names if any(k in n.lower() for k in keywords)]
        if hit:
            return "pass", {"en": f"Object exists: {hit[0]}.", "tr": f"Nesne var: {hit[0]}."}, \
                [check("object listed by /api/time-events", True, hit[0])], {"call": "/api/time-events"}
        return "gap", {"en": "No object yet. " + plan["en"], "tr": "Henüz nesne yok. " + plan["tr"]}, \
            [check("object listed by /api/time-events", False, "planned")], {"call": "/api/time-events"}
    return run


QUESTIONS = [
    # Black Sea
    {"id": "K1", "sea": "black_sea", "branch": "departure", "kind": "question",
     "q": {"tr": "İstanbul → Trabzon'a çıkacak referans gemi şimdi mi çıkmalı; 24 saat içinde daha iyi bir saat var mı, fark kaç puan?",
           "en": "Should the reference ship leave Istanbul for Trabzon now, is there a better hour within 24 h, and by how many points?"},
     "run": lambda s, c: cq_departure(s, c, "black_sea", BS_ROUTE)},
    {"id": "K2", "sea": "black_sea", "branch": "time_language", "kind": "question",
     "q": {"tr": "Aynı rota için talep edilecek kalkış (REQ) ve tahmini varış (EST), DCSA zaman dilinde ne?",
           "en": "For the same route, what are the requested departure (REQ) and the estimated arrival (EST) in the DCSA time language?"},
     "run": lambda s, c: cq_req(s, c, "black_sea", BS_ROUTE)},
    {"id": "K3", "sea": "black_sea", "branch": "value_of_time", "kind": "question",
     "q": {"tr": "Beklemek kaç avro kazandırır ve gemi günü kaça mal olursa beklemek zarar eder?",
           "en": "What is waiting worth in euros, and above which day cost does waiting lose money?"},
     "run": lambda s, c: cq_value(s, c, "black_sea")},
    {"id": "K4", "sea": "black_sea", "branch": "windows", "kind": "question",
     "q": {"tr": "Kalkış penceresinde rotada aktif seyir uyarısı var mı (metin değil, olgu ve bağlantı)?",
           "en": "Is there an active navigational warning on the route in the departure window (facts and a link, not the text)?"},
     "run": lambda s, c: cq_warnings(s, c)},
    {"id": "K5", "sea": "black_sea", "branch": "evidence", "kind": "question",
     "q": {"tr": "Karadeniz tahmini ne zaman üretildi ve taze mi?",
           "en": "When was the Black Sea forecast issued, and is it fresh?"},
     "run": lambda s, c: cq_fresh(s, c, "black_sea")},
    {"id": "C1", "sea": "chile", "branch": "closures", "kind": "question",
     "q": {"tr": "Önümüzdeki günlerde hangi Şili limanları dalga yüzünden büyük olasılıkla kapalı olacak ve her limanın taze bir tahmini var mı?",
           "en": "Which Chilean ports are likely closed by swell in the coming days, and does every port have a fresh forecast?"},
     "run": lambda s, c: cq_chile(s, c)},
    {"id": "C2", "sea": "chile", "branch": "closures", "kind": "question",
     "q": {"tr": "Şili kapanma tahmini, limanların kendi bildirdiği durumla karşılaştırıldığında nasıl puan aldı: isabet, kaçırma ve yanlış alarm?",
           "en": "How did the Chile closure outlook score against what the ports themselves reported: hits, misses and false alarms?"},
     "run": lambda s, c: cq_chile_check(s, c)},
    {"id": "K7", "sea": "black_sea", "branch": "windows", "kind": "question",
     "q": {"tr": "Boğaz kuzey girişine gelen bir gemi için 2 saatlik bir kılavuz kaptan transferi ne zaman başlayabilir, pencere ne kadar açık kalır ve beklemenin bedeli ne?",
           "en": "For a ship arriving at the Bosphorus north approach, when can a 2-hour pilot transfer start, how long does the window stay open, and what does waiting cost?"},
     "run": lambda s, c: cq_window(s, c)},
    {"id": "K8", "sea": "black_sea", "branch": "evidence", "kind": "question",
     "q": {"tr": "Karadeniz dalga tahminleri, uyduların gerçekten ölçtüğü dalga yüksekliğinden ne kadar sapıyor?",
           "en": "How far off are the Black Sea wave forecasts from the wave heights satellites actually measured?"},
     "run": lambda s, c: cq_sat_check(s, c)},
    {"id": "K6", "sea": "black_sea", "branch": "windows", "kind": "question",
     "q": {"tr": "İstanbul Boğazı'nı geçecek bir tanker bugün kaç gün bekler, ne zaman varmalı ve bunun bedeli ne?",
           "en": "How long will a tanker wait for the Bosphorus today, when should it arrive, and what does the wait cost?"},
     "run": lambda s, c: cq_bosphorus(s, c)},
    # Baltic
    {"id": "B1", "sea": "baltic", "branch": "departure", "kind": "question",
     "q": {"tr": "Baltık rotalarında şimdi mi çıkmalı; tavsiyeler kendi kurallarıyla tutarlı mı?",
           "en": "On the Baltic routes, leave now or wait, and is every piece of advice consistent with its rules?"},
     "run": lambda s, c: cq_departure(s, c, "baltic", None)},
    {"id": "B2", "sea": "baltic", "branch": "time_language", "kind": "question",
     "q": {"tr": "Bir Baltık rotası için REQ kalkış ve EST varış, DCSA zaman dilinde ne?",
           "en": "For a Baltic route, what are the REQ departure and the EST arrival in the DCSA time language?"},
     "run": lambda s, c: cq_req(s, c, "baltic", None)},
    {"id": "B3", "sea": "baltic", "branch": "value_of_time", "kind": "question",
     "q": {"tr": "Baltık'ta beklemenin değeri ve başa baş gün maliyeti ne?",
           "en": "In the Baltic, what is waiting worth and what is the break-even day cost?"},
     "run": lambda s, c: cq_value(s, c, "baltic")},
    {"id": "B4", "sea": "baltic", "branch": "windows", "kind": "question",
     "q": {"tr": "Hangi Baltık rotaları modelin taşıyamayacağı buzdan geçiyor?",
           "en": "Which Baltic routes cross ice the model cannot handle?"},
     "run": lambda s, c: cq_ice(s, c)},
    {"id": "B5", "sea": "baltic", "branch": "arrival_queue", "kind": "question",
     "q": {"tr": "Fin limanlarına erken varıp bekleyen gemiler toplam kaç saat bekledi; tam zamanında varışla ne kadar yakıt kurtulurdu?",
           "en": "How long did ships that arrived early wait before Finnish ports, and how much fuel would just-in-time arrival have saved?"},
     "run": lambda s, c: cq_arrivals(s, c)},
    {"id": "B6", "sea": "baltic", "branch": "evidence", "kind": "question",
     "q": {"tr": "Baltık tahmin kaydı ne zaman üretildi ve taze mi?",
           "en": "When was the Baltic forecast log issued, and is it fresh?"},
     "run": lambda s, c: cq_fresh(s, c, "baltic")},
    {"id": "B7", "sea": "baltic", "branch": "windows", "kind": "question",
     "q": {"tr": "Oulu'ya giden IA buz sınıfı 3.000 DWT bir gemi buzkıran yardımı alabilir mi; pencere ne zaman kapanıyor ya da açılıyor?",
           "en": "Can a 3,000 DWT ice-class IA ship bound for Oulu get icebreaker assistance, and when does that window close or open?"},
     "run": lambda s, c: cq_ice_window(s, c)},
    {"id": "B8", "sea": "baltic", "branch": "arrival_queue", "kind": "question",
     "q": {"tr": "Bir geminin beklediğini kendi 'Demirde' durumu mu yoksa hızı mı daha iyi gösteriyor; büyük gemiler Danimarka sularında boylarına göre ne kadar bekliyor?",
           "en": "Does a ship's own 'At anchor' status or its speed better show that it is waiting, and how long do large ships wait in Danish waters, by size?"},
     "run": lambda s, c: cq_dk_waits(s, c)},
    {"id": "B9", "sea": "baltic", "branch": "departure", "kind": "question",
     "q": {"tr": "Pruvadan dalgada gerçek gemiler, Baltık modelinin verdiği kadar mı zaman kaybediyor; iki ayrı fırtına aynı sonucu veriyor mu?",
           "en": "In head seas, do real ships lose the time the Baltic model gives, and do two separate storms agree?"},
     "run": lambda s, c: cq_model_check(s, c)},
    # Core axioms (Tirion as a whole)
    {"id": "T1", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: her olay DCSA zaman dilinde (EST / REQ / PLN / ACT) ve şemaya uygun yazılır.",
           "en": "Axiom: every event is written in the DCSA time language (EST / REQ / PLN / ACT) and fits the schema."},
     "run": lambda s, c: cq_schema(s, c), "last": True},
    {"id": "T2", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: ETA verildiğinde talep edilen zaman ETA'dan önce olamaz.",
           "en": "Axiom: given an ETA, the requested time is never before it."},
     "run": lambda s, c: cq_eta_axiom(s, c)},
    {"id": "T3", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: maliyet/kayıp oranı (C/L) büyüdükçe talep edilen zaman asla gecikmez.",
           "en": "Axiom: a higher cost/loss ratio never gives a later requested time."},
     "run": lambda s, c: cq_cl_axiom(s, c)},
    {"id": "T4", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: bekleme payı büyüdükçe seçilen kalkışın hava maliyeti asla artmaz (Karadeniz ve Baltık).",
           "en": "Axiom: a bigger slack never gives a departure with a higher weather cost (Black Sea and Baltic)."},
     "run": lambda s, c: cq_slack_axiom(s, c)},
    {"id": "T5", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: kamuya açık çıktılarda gemi kimliği (IMO, MMSI, ad, çağrı işareti) yoktur.",
           "en": "Axiom: public outputs carry no ship identity (IMO, MMSI, name, call sign)."},
     "run": lambda s, c: cq_privacy(s, c), "last": True},
    {"id": "T6", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: kamuya açık sayfalarda adı geçen her veri kaynağının okunduğu kanıtıyla gösterilir ve yakın zamanda okunmuştur.",
           "en": "Axiom: every data source the public pages name is shown to be read, with evidence, and recently."},
     "run": lambda s, c: cq_sources(s, c)},
    {"id": "T7", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: bildirilen gerçekleşen saatler (ACT) düzgün, anonim ve sınanmış; onlardan öğrenilen kalibrasyon "
                 "korumalarının içinde kalıyor.",
           "en": "Axiom: reported actual times (ACT) are well-formed, anonymous and checked, and a calibration learned "
                 "from them stays inside its guards."},
     "run": lambda s, c: cq_act(s, c)},
    {"id": "T10", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: daha sıkı bir sınır ya da daha uzun bir işlem, operasyon penceresini hiçbir zaman öne çekmez.",
           "en": "Axiom: a stricter limit or a longer operation never gives an earlier operation window."},
     "run": lambda s, c: cq_window_axiom(s, c)},
    {"id": "T9", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: bir kararı değiştiren her kural, bir insanın onayıyla yürürlükte ve yalnızca onaylandığı gibi uygulanıyor.",
           "en": "Axiom: every rule that changes a decision is in force only with a person's approval, and is applied only as approved."},
     "run": lambda s, c: cq_rules(s, c)},
    {"id": "T11", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: Tirion'un zaman dili satır satır havalimanı CDM'inin yanına konur; iki standart aynı kelimeyi kullanmadıkça hiçbir çift 'aynı' sayılmaz.",
           "en": "Axiom: Tirion's time language is set beside Airport CDM row by row, and no pair is called the same unless both standards use the same word."},
     "run": lambda s, c: cq_crosswalk(s, c), "last": True},
    {"id": "T12", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: her tahmin ve kayıt, yayımlandıktan birkaç saat içinde değiştirilemez biçimde mühürlenir ve mühür herkesçe doğrulanabilir.",
           "en": "Axiom: every forecast and record is sealed within hours of being published, so anyone can check it was not changed later."},
     "run": lambda s, c: cq_seals(s, c)},
    {"id": "T8", "sea": "core", "branch": "axiom", "kind": "axiom",
     "q": {"tr": "Aksiyom: kayıt defterindeki her odak kapıyı bugün cevap veren bir soru kapsıyor.",
           "en": "Axiom: every focus gate in the registry is covered by a question that answered today."},
     "run": lambda s, c: cq_gates(s, c), "last": True},
]


def run_all(base, log):
    site = Site(base, log)
    ctx = {"te_bodies": [], "results": []}
    t0 = now_utc()
    try:
        ctx["bulletin"] = site.get("/api/bulletin")
    except Exception as e:  # noqa
        ctx["bulletin"] = {"seas": [], "error": str(e)}
    results = ctx["results"]                   # T8 reads the answers given so far
    order = [q for q in QUESTIONS if not q.get("last")] + [q for q in QUESTIONS if q.get("last")]
    for q in order:
        try:
            st, ans, checks, ev = q["run"](site, ctx)
        except Exception as e:  # noqa
            st, ans, checks, ev = "error", None, [check("reached the site", False, f"{type(e).__name__}: {e}")], None
        log(f"{q['id']:3s} {st:5s} {q['q']['en'][:70]}")
        results.append({"id": q["id"], "sea": q["sea"], "branch": q["branch"], "kind": q["kind"], "q": q["q"],
                        "status": st, "answer": ans, "checks": checks, "evidence": ev})
    results.sort(key=lambda r: [x["id"] for x in QUESTIONS].index(r["id"]))
    counts = {k: sum(1 for r in results if r["status"] == k) for k in ("pass", "weak", "fail", "gap", "error")}
    built = len(results) - counts["gap"]
    return {"made_utc": iso(t0), "base": base, "seconds": round((now_utc() - t0).total_seconds()),
            "method": "Gruninger & Fox (1995): an ontology is scoped and validated by the questions it must answer. "
                      "Each question is asked of the live public API and its answer checked.",
            "counts": counts, "answered_of_built": f"{counts['pass'] + counts['weak']}/{built}",
            "questions": results}


def write(out, rep):
    d = os.path.join(out, "competency")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    with open(os.path.join(d, "history.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"made_utc": rep["made_utc"], "counts": rep["counts"],
                            "status": {r["id"]: r["status"] for r in rep["questions"]}}) + "\n")
    md = ["# Tirion competency questions", "", rep["method"], "",
          f"Run {rep['made_utc']} against {rep['base']}: " + ", ".join(f"{k} {v}" for k, v in rep["counts"].items()), "",
          "| id | sea | question | status | answer |", "|---|---|---|---|---|"]
    for r in rep["questions"]:
        a = (r["answer"] or {}).get("en", "") if r["answer"] else ""
        md.append(f"| {r['id']} | {r['sea']} | {r['q']['en']} | {r['status']} | {a} |")
    with open(os.path.join(d, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://batimetrix.onrender.com")
    ap.add_argument("--out", default="ontologybranch")
    a = ap.parse_args()
    log = lambda s: print(s, flush=True)
    rep = run_all(a.base, log)
    write(a.out, rep)
    log(f"Competency: {rep['counts']} ({rep['answered_of_built']} built questions answered) in {rep['seconds']} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
