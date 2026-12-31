"""
Chile: what actually happened at the ports, report by report, and how Tirion's swell-closure
outlook scored against it.

Source: Camport (Cámara Marítima y Portuaria de Chile), "Situación Operativa de Puertos",
https://camport.cl/puertos: a plain-text list, one line per port, with its state and the reason.
Only facts are kept: the report time, and for each port its state (open / limited / partly closed /
closed) and the kind of reason (swell / wind / other). No text of the report is stored or shown;
robots.txt is asked first and the page is read at most twice a day.

Scoring (events/score.json): each report is set against the outlook Tirion issued before it
(forecasts/ on the chile-data branch), at the forecast step nearest to the report hour:
  hit           closed, partly closed or limited by swell, and the forecast reached the threshold
  miss          the same, but the forecast was below it ("watch" is counted apart)
  false alarm   the forecast reached the threshold and the port was open
  correct open  both open
A port wholly closed for another reason (or with no reason given) says nothing about swell, so it is
left out of that report's score; a port only limited or partly closed for another reason (wind, one
berth's fenders) was working, so swell did not close it: it counts as open. Several terminal rows of
one port are merged: any row closed or limited by swell makes the port closed or limited by swell. Ports Tirion has no forecast for are recorded
but not scored.

  python chile_events.py --branch chilebranch            (read the page, add the report, rescore)
  python chile_events.py --branch chilebranch --html saved.html
Standard library only.
"""
import argparse
import glob
import gzip
import html as htmlmod
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

URL = os.environ.get("CAMPORT_URL", "https://camport.cl/puertos")
UA = "Batimetrix-Tirion/1.0 (+https://github.com/Batimetrix/batimetrix)"
TZ = ZoneInfo("America/Santiago")
SCHEMA_EVENT, SCHEMA_SCORE = "tirion.chile-port-report/1", "tirion.chile-score/1"
WATCH_M = 0.3
STEP_MAX_S = 3 * 3600          # the forecast step must be within 3 h of the report
MONTHS = {m: i + 1 for i, m in enumerate(["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                          "septiembre", "octubre", "noviembre", "diciembre"])}
# keyword (accents stripped, lower case) -> port name as Camport groups it, Tirion's port names it covers
PORTS = [("arica", "Arica", ["Arica"]), ("iquique", "Iquique", ["Iquique"]),
         ("mejillones", "Mejillones", ["Mejillones"]), ("angamos", "Puerto Angamos", ["Puerto Angamos"]),
         ("antofagasta", "Antofagasta", ["Antofagasta"]), ("coquimbo", "Coquimbo", []),
         ("quintero", "Quintero", ["Quintero"]), ("ventanas", "Ventanas", ["Ventanas"]),
         ("valparaiso", "Valparaiso", ["Valparaiso"]), ("san antonio", "San Antonio", ["San Antonio"]),
         ("lirquen", "Lirquen", ["Lirquen"]), ("penco", "Penco", ["Penco"]), ("svti", "San Vicente", []),
         ("san vicente", "San Vicente", []), ("coronel", "Coronel", ["Coronel"]),
         ("puerto montt", "Puerto Montt", []), ("chacabuco", "Chacabuco", []), ("punta arenas", "Punta Arenas", []),
         ("patache", "Patache", []), ("collahuasi", "Collahuasi", []), ("patillos", "Patillos", []),
         ("tocopilla", "Tocopilla", []), ("huasco", "Huasco", []), ("guacolda", "Huasco", []), ("las losas", "Huasco", []),
         ("caldera", "Caldera", []), ("talcahuano", "Talcahuano", [])]
# Terminals that are a place of their own, tens of km from the city Camport lists them under: their rows
# go to that place only, never into the city's state (Huasco is not Antofagasta, Patache is not Iquique).
OWN_PLACE = {"Patache", "Collahuasi", "Patillos", "Tocopilla", "Huasco", "Caldera"}
CLOSED = ("cerrad", "suspendid", "suspension", "no opera", "inhabilitad", "sin operacion", "paralizad")
LIMITED = ("limitad", "restringid", "restriccion", "parcial")
OPEN = ("normal", "operativ", "abiert", "operando", "habilitad", "sin novedad")   # not "opera": "(opera Ultraport)" names an operator
SWELL = ("marejad", "oleaje", "braveza", "mar de fondo", "condiciones de mar", "estado de mar", "estado del mar",
         "rompiente")
WIND = ("viento", "nudos", "rachas")


def plain(s):
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# ---------- reading the page ----------

def allowed(url, opener=urllib.request.urlopen):
    p = urllib.parse.urlsplit(url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        with opener(urllib.request.Request(f"{p.scheme}://{p.netloc}/robots.txt", headers={"User-Agent": UA}),
                    timeout=30) as r:
            rp.parse(r.read().decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:   # 401/403: robots.txt is closed to us, so the site is too
        return e.code not in (401, 403)
    except Exception:  # noqa: no robots.txt (404) or no answer
        return True
    return rp.can_fetch(UA, url)


def fetch(url=URL, opener=urllib.request.urlopen):
    with opener(urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "es"}), timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def text_lines(page):
    page = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</(p|li|div|tr|h\d|td)>", "\n", page)
    page = htmlmod.unescape(re.sub(r"<[^>]+>", " ", page))
    return [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in page.splitlines() if ln.strip()]


def report_time(lines):
    for ln in lines:
        m = re.search(r"fecha:?\s*\w*\s*(\d{1,2})\s+(?:de\s+)?([a-z]+)\s+(?:de\s+)?(\d{4})\D+?(\d{1,2})[:.](\d{2})", plain(ln))
        if m and m.group(2) in MONTHS:
            d, mon, y, hh, mm = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)), int(m.group(4)), int(m.group(5))
            return datetime(y, mon, d, hh, mm, tzinfo=TZ)
    return None


def entries(lines):
    """The report's port entries: a line starting with a dash opens one, the lines after it belong to it."""
    out, cur = [], None
    for ln in lines:
        if re.match(r"^[-–—•·]\s*\S", ln):
            cur = re.sub(r"^[-–—•·]\s*", "", ln)
            out.append(cur)
        elif cur is not None and not re.match(r"(?i)^(fecha|situaci)", ln) and len(ln) < 400:
            out[-1] = out[-1] + " " + ln
    return out


NEGATED = re.compile(r"\b(?:sin|no hay|no presenta|no registra|ningun[ao]?s?)\s+(?:\w+\s+){0,2}?"
                     r"(?:restriccion\w*|limitacion\w*|cierre\w*|novedad\w*|problemas?|inconvenientes?|suspension\w*)")


def words(seg):
    """Which of Tirion's own state and reason words a text matched (for the log: no text of the report)."""
    t = NEGATED.sub(" sin_novedad ", plain(seg))
    return sorted({w.strip() for w in CLOSED + LIMITED + OPEN + SWELL + WIND if w in t} | ({"sin ..."} if "sin_novedad" in t else set()))


def classify(seg):
    t = NEGATED.sub(" sin novedad ", plain(seg))      # "sin restricciones" is open, not limited
    rest = t
    for w in CLOSED:                      # "no opera", "inhabilitado" must not also read as open
        rest = rest.replace(w, " ")
    c, l, o = any(w in t for w in CLOSED), any(w in t for w in LIMITED), any(w in rest for w in OPEN)
    state = "partial" if (c and o) else "closed" if c else "limited" if l else "open" if o else None
    if state in ("open", None):
        why = None
    elif any(w in t for w in SWELL):
        why = "swell"
    elif any(w in t for w in WIND):
        why = "wind"
    else:
        why = "other" if state in ("closed", "partial", "limited") else None
    return state, why


def _cell(h):
    h = re.sub(r"(?i)<br\s*/?>", " ", h)
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", h))).replace("\u00a0", " ").strip()


EXPLAIN = []


def table_rows(page):
    """The page's table rows as lists of cell texts: <tr> with <td>/<th> (a city cell spanning several
    rows is repeated in each), else <li> items split at their block children."""
    page = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", page)
    rows, span_left, span_text = [], 0, ""
    for tr in re.findall(r"(?is)<tr\b[^>]*>(.*?)</tr>", page):
        cells = re.findall(r"(?is)<t[dh]\b([^>]*)>(.*?)</t[dh]>", tr)
        row = [_cell(c) for _, c in cells]
        if span_left > 0:
            row.insert(0, span_text)
            span_left -= 1
        elif cells:
            m = re.search(r"(?i)rowspan\s*=\s*[\"']?(\d+)", cells[0][0])
            if m and int(m.group(1)) > 1:
                span_left, span_text = int(m.group(1)) - 1, row[0]
        rows.append(row)
    if rows:
        return rows, "tr"
    for li in re.findall(r"(?is)<li\b[^>]*>(.*?)</li>", page):
        parts = [_cell(x) for x in re.split(r"(?is)</(?:div|span|p|td)>", li)]
        while parts and not parts[-1]:
            parts.pop()
        rows.append(parts)
    return rows, "li"


def _names(text):
    """Tirion's names for the ports a city or terminal cell names, in the order written."""
    t = plain(text)
    hits = sorted((m.start(), name, tir) for key, name, tir in PORTS for m in re.finditer(re.escape(key), t))
    out = []
    for _, name, tir in hits:
        if name not in [n for n, _ in out]:
            out.append((name, tir))
    return out


def merge(states):
    """One port from several terminal rows: [(state, reason)] -> (state, reason)."""
    ss = {s for s, _ in states}
    if ss == {"open"}:
        st = "open"
    elif ss == {"closed"}:
        st = "closed"
    elif ss & {"closed", "partial"}:
        st = "partial"
    else:
        st = "limited"
    why = [r for s, r in states if s != "open"]
    rs = "swell" if "swell" in why else "wind" if "wind" in why else ("other" if st != "open" else None)
    return st, rs


def from_table(rows):
    """Ports from the table (Ciudad | Terminal | Comentarios). A row without a city belongs to the city above
    it, unless its terminal names a port of its own (SVTI). A city Tirion does not know is kept under its
    own name, not scored."""
    hdr = next((i for i, r in enumerate(rows) if "ciudad" in plain(" ".join(r)) and "comentario" in plain(" ".join(r))), None)
    if hdr is None:
        return None
    data = [r for r in rows[hdr + 1:] if any(r)]
    widths = [len(r) for r in data if len(r) >= 2]
    hn = len(rows[hdr])
    headings = any(len(r) == 1 and classify(r[0])[0] is None for r in data)
    if hn in widths:                                  # rows as wide as the header: city | terminal | comments
        n = hn
    elif headings and widths:                         # the city is a heading row; terminal rows lack it
        n = max(widths) + 1
    else:                                             # a header wider or narrower than its rows
        n = max(set(widths), key=lambda w: (widths.count(w), w)) if widths else 3
    got, carry, heading = {}, [], False
    for r in data:
        if len(r) == 1 and classify(r[0])[0] is None:          # a city heading over its terminal rows
            carry, heading = _names(r[0]) or [(r[0][:40], [])], True
            EXPLAIN.append(f"1 cell, heading -> {carry[0][0]}")
            continue
        if len(r) >= n:
            city, term, com = r[0], (r[1] if n >= 3 else ""), " ".join(r[n - 1:])
        elif len(r) == n - 1 and n >= 3:
            city, term, com = "", r[0], " ".join(r[1:])
        else:
            city, term, com = "", "", " ".join(r)
        cn, tn = _names(city), _names(term)
        own = [x for x in tn + cn if x[0] in OWN_PLACE]
        if city:
            heading = False
        if own:                              # "Iquique | Patache": Patache, not Iquique
            names, src = own, "terminal (a place of its own)"
            if city:
                carry = cn[:1] or [(city[:40], [])]
        elif cn:                             # the row names its city ("Quintero | Puerto Ventanas": both)
            names, src = cn + [x for x in tn if x not in cn], "city"
            carry = cn[:1]
        elif city and tn:                    # "Región del Biobío | Puerto Lirquén": the terminal's port
            names, src = tn, "terminal"
            carry = [(city[:40], [])]
        elif city:                           # a city Tirion does not know: kept under its own name
            names, src = [(city[:40], [])], "city (not Tirion's)"
            carry = names[:1]
        elif heading:                        # under a city heading: the city, and a port its terminal names
            names, src = carry + [x for x in tn if x not in carry], "heading"
        else:                                # no city cell: the terminal's own port (SVTI), else the city above (TPV)
            names, src = (tn, "terminal") if tn else (carry, "row above")
        if not names:
            EXPLAIN.append(f"{len(r)} cells, no port")
            continue
        state, why = classify(com)
        if state is None:
            state, why = classify(term + " " + com)
        EXPLAIN.append(f"{len(r)} cells, {'/'.join(x for x, _ in names)} from {src}: {state} {why or ''} "
                       f"[{', '.join(words(com))}]")
        if state is None:
            continue
        for name, tir in names:
            got.setdefault(name, (tir, []))[1].append((state, why))
    return [{"name": k, "tirion": tir, "state": merge(v)[0], "reason": merge(v)[1]} for k, (tir, v) in got.items()]


def from_lines(lines):
    """Ports from a list of dashed lines ("- Port: state ..."): the older layout."""
    ports, seen = [], set()
    for e in entries(lines):
        pe = plain(e)
        hits = sorted((m.start(), key, name, tir) for key, name, tir in PORTS for m in re.finditer(re.escape(key), pe))
        if not hits:
            continue
        whole = classify(e)
        for k, (pos, key, name, tir) in enumerate(hits):
            end = hits[k + 1][0] if k + 1 < len(hits) else len(pe)
            state, why = classify(pe[pos:end])
            if state is None:                      # "Mejillones: Puerto Angamos ...": the entry speaks for it
                state, why = whole
            if name in seen or state is None:
                continue
            seen.add(name)
            ports.append({"name": name, "tirion": tir, "state": state, "reason": why})
    return ports


def shape(page, lines, rows, kind):
    """What the page is made of, for a log: counts only, no text of the report."""
    cnt = {t: len(re.findall(rf"(?i)<{t}\b", page)) for t in ("table", "tr", "td", "th", "ul", "li")}
    sizes = sorted({len(r) for r in rows})
    hdr = any("ciudad" in plain(" ".join(r)) for r in rows)
    dashed = sum(1 for ln in lines if re.match(r"^[-–—•·]", ln))
    return (f"{len(lines)} lines, {dashed} starting with a dash; tags {cnt}; {len(rows)} {kind} rows with "
            f"{sizes} cells; header row {'found' if hdr else 'not found'}")


def parse(page):
    """{report_local, report_utc, layout, ports: [{name, tirion, state, reason}]}: facts only."""
    lines = text_lines(page)
    t = report_time(lines)
    if not t:
        raise ValueError("no 'Fecha: ... a las HH:MM' line found")
    EXPLAIN.clear()
    rows, kind = table_rows(page)
    ports, layout = from_table(rows), "table"
    if not ports:
        ports, layout = from_lines(lines), "lines"
    known = [p for p in ports if p["tirion"]]
    if len(known) < 5:
        raise ValueError(f"only {len(known)} of Tirion's ports recognised ({len(ports)} entries); page: "
                         + shape(page, lines, rows, kind))
    return {"schema": SCHEMA_EVENT, "report_local": t.strftime("%Y-%m-%dT%H:%M"),
            "report_utc": t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": URL,
            "layout": layout, "ports": ports}


# ---------- the record and the score ----------

def add(path, rec):
    """Adds a report. The same report time read again replaces the earlier reading if the facts differ
    (a corrected page, or a better reading of it). Returns "added", "replaced" or "same"."""
    recs = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            recs = [json.loads(ln) for ln in f if ln.strip()]
    old = next((r for r in recs if r.get("report_utc") == rec["report_utc"]), None)
    if old and old.get("ports") == rec["ports"]:
        return "same"
    if old:
        rec["first_fetched_utc"] = old.get("first_fetched_utc") or old.get("fetched_utc")
        recs = [rec if r is old else r for r in recs]
    else:
        recs.append(rec)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)
    return "replaced" if old else "added"


def _t(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def forecasts(branch):
    """[(issued, path)] of the archived outlooks, oldest first."""
    out = []
    for p in glob.glob(os.path.join(branch, "forecasts", "*", "*.json.gz")):
        m = re.search(r"(\d{4}-\d{2}-\d{2})[/\\](\d{2})(\d{2})\.json\.gz$", p)
        if m:
            out.append((datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}:{m.group(3)}:00+00:00"), p))
    return sorted(out)


def forecast_at(fc_list, when, cache):
    """The newest outlook issued before `when`: {port: (hs at the nearest step, x_m, issued)}."""
    prior = [x for x in fc_list if x[0] <= when]
    if not prior:
        return None, None
    issued, path = prior[-1]
    if path not in cache:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            cache[path] = json.load(f)
    out = {}
    for p in cache[path].get("ports") or []:
        st = [s for s in p.get("steps") or [] if s and s[1] is not None]
        if not st:
            continue
        near = min(st, key=lambda s: abs((_t(s[0]) - when).total_seconds()))
        if abs((_t(near[0]) - when).total_seconds()) <= STEP_MAX_S:
            out[p["port"]] = (float(near[1]), float(p["x_m"]))
    return out, issued


def outcome(state, reason, hs, x):
    if hs is None:
        return None
    fc = "closed" if hs >= x else "watch" if hs >= x - WATCH_M else "open"
    swell = state in ("closed", "partial", "limited") and reason == "swell"
    if state == "closed" and not swell:
        return {"forecast": fc, "outcome": "left out (closed for another reason)"}
    # limited or partly closed for another reason (wind, a berth's fenders): the port works, so swell did not close it
    if swell:
        return {"forecast": fc, "outcome": "hit" if fc == "closed" else ("miss (watch)" if fc == "watch" else "miss")}
    return {"forecast": fc, "outcome": "false alarm" if fc == "closed" else ("correct open (watch)" if fc == "watch" else "correct open")}


def score(branch, now=None):
    now = now or datetime.now(timezone.utc)
    path = os.path.join(branch, "events", "camport.jsonl")
    recs = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            recs = [json.loads(ln) for ln in f if ln.strip()]
    recs.sort(key=lambda r: r["report_utc"])
    fcl, cache = forecasts(branch), {}
    tally, by_port, scored = {"hit": 0, "miss": 0, "false alarm": 0, "correct open": 0, "left out": 0}, {}, []
    watch = {"swell": 0, "open": 0}
    for r in recs:
        when = _t(r["report_utc"])
        fc, issued = forecast_at(fcl, when, cache)
        rows = []
        for p in r["ports"]:
            for tir in p.get("tirion") or []:
                hs, x = (fc or {}).get(tir, (None, None))
                o = outcome(p["state"], p["reason"], hs, x)
                row = {"port": tir, "state": p["state"], "reason": p["reason"], "hs_m": None if hs is None else round(hs, 2),
                       "x_m": x, **(o or {"forecast": None, "outcome": "no forecast"})}
                rows.append(row)
                k = row["outcome"].split(" (")[0]
                if k in tally:
                    tally[k] += 1
                    bp = by_port.setdefault(tir, {"hit": 0, "miss": 0, "false alarm": 0, "correct open": 0, "left out": 0})
                    bp[k] += 1
                if "(watch)" in row["outcome"]:
                    watch["swell" if k == "miss" else "open"] += 1
        scored.append({"report_local": r["report_local"], "report_utc": r["report_utc"],
                       "forecast_issued": issued.strftime("%Y-%m-%dT%H:%M:%SZ") if issued else None, "ports": rows})
    h, m, fa = tally["hit"], tally["miss"], tally["false alarm"]
    res = {"schema": SCHEMA_SCORE, "made_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "source": "Camport, Situación Operativa de Puertos (facts only: state and kind of reason)", "url": URL,
           "reports": len(recs), "from": recs[0]["report_local"] if recs else None,
           "to": recs[-1]["report_local"] if recs else None, "tally": tally, "watch": watch,
           "pod": round(h / (h + m), 3) if h + m else None, "far": round(fa / (h + fa), 3) if h + fa else None,
           "swell_observations": h + m, "by_port": by_port, "last": scored[-1] if scored else None,
           "recent": scored[-14:],
           "note": "At the forecast step nearest to each report hour; closed or limited for another reason is left out. "
                   "A report is a moment of the day, not the whole day."}
    os.makedirs(os.path.join(branch, "events"), exist_ok=True)
    tmp = os.path.join(branch, "events", "score.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1, allow_nan=False)
    os.replace(tmp, os.path.join(branch, "events", "score.json"))
    return res


def main():
    ap = argparse.ArgumentParser(description="Camport port reports and Tirion's Chile score.")
    ap.add_argument("--branch", required=True, help="the chile-data worktree")
    ap.add_argument("--html", help="a saved copy of the page instead of reading it")
    a = ap.parse_args()
    if a.html:
        with open(a.html, encoding="utf-8") as f:
            page = f.read()
    else:
        if not allowed(URL):
            sys.exit(f"robots.txt does not allow {URL}; stopping")
        page = fetch()
    rec = parse(page)
    rec["fetched_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    how = add(os.path.join(a.branch, "events", "camport.jsonl"), rec)
    print(f"Camport report {rec['report_local']} (Chile time): {len(rec['ports'])} ports, {rec['layout']} layout"
          + {"added": "", "replaced": " - read again, earlier reading replaced", "same": " - already recorded"}[how])
    print("How each row was read (port names and Tirion's own words only):")
    for e in EXPLAIN:
        print("  row: " + e)
    for p in rec["ports"]:
        print(f"  {p['name']:13} {p['state']:8} {p['reason'] or ''}")
    s = score(a.branch)
    t = s["tally"]
    print(f"Score over {s['reports']} reports: {t['hit']} hits, {t['miss']} misses, {t['false alarm']} false alarms, "
          f"{t['correct open']} correct opens, {t['left out']} left out; POD {s['pod']}, FAR {s['far']}")
    for r in (s["last"] or {}).get("ports", []):
        print(f"  {r['port']:13} {r['state']:8} {r['reason'] or '':6} forecast {r['forecast'] or '-':6} "
              f"(Hs {r['hs_m']} / X {r['x_m']}) -> {r['outcome']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
