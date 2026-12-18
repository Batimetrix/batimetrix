"""
Batimetrix - NAVAREA III navigational warnings for the Black Sea routes.
Second ontology object: "Warning" (linked to Route, and through the voyage time to the
Departure Recommendation). Run after fetch_wind.py.

Source: NAVAREA III warnings in force, published by the NAVAREA III coordinator,
Instituto Hidrografico de la Marina (Spain), for the Mediterranean, Black and Azov Seas.
Only facts are kept: number, issue date, subject line, our category, positions, safety
distance and validity. The warning text itself is not stored or republished; the site
links to the official page. For planning only, never for navigation.

For every route in waves_blacksea.json it adds
  "warnings": [{"id", "cat", "subject", "dist_nm", "inside", "margin_nm", "from", "to", "issued"}]
for warnings whose area is within (safety distance + 5 nm) of the route, and at top level
  "warnings_general" (Black Sea warnings without positions, e.g. drifting mines),
  "warnings_url", "warnings_source", "warnings_fetched_utc".
Fail-safe: on any error the forecast file is left unchanged and the script exits 0.

Usage:  python fetch_navwarnings.py [--in waves_blacksea.json] [--xml saved_file.xml]
Needs only the Python standard library.
"""
import argparse
import html
import json
import math
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone

FEED = "https://armada.defensa.gob.es/ihm/XML/navareas_crudo.xml"
PAGE = "https://armada.defensa.gob.es/ihm/Aplicaciones/Navareas/Index_Navareas_xml_en.html"
SOURCE = "NAVAREA III warnings in force, Instituto Hidrografico de la Marina (Spain)"
BUFFER_NM = 5.0
MAX_PER_ROUTE = 8
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
MON = r"(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\.?"


# ---------- tolerant XML reading (the feed is not always well-formed) ----------
def _tag(name):
    return r"\s*".join(re.escape(c) for c in name)


REC = re.compile(r"<\s*" + _tag("NAVAREASVIGOR") + r"\s*>(.*?)<\s*/\s*" + _tag("NAVAREASVIGOR") + r"\s*>",
                 re.S | re.I)


def field(rec, name):
    m = re.search(r"<\s*" + _tag(name) + r"\s*>(.*?)<\s*/\s*" + _tag(name) + r"\s*>", rec, re.S | re.I)
    if not m:
        return ""
    return re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()


def decode(raw):
    m = re.search(rb'encoding=["\']([A-Za-z0-9_\-]+)["\']', raw[:200])
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return raw.decode(enc, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def records(text):
    out = []
    for m in REC.finditer(text):
        r = m.group(1)
        out.append({"nnuna": field(r, "nnuna"), "id": field(r, "nnunaf"), "issued": field(r, "nfemi"),
                    "loc": field(r, "nlocai"), "subject": field(r, "nasuni"), "text": field(r, "ntein")})
    return out


# ---------- facts from the English text ----------
COORD = re.compile(r"(\d{2})[\s-]+(\d{1,2}(?:[.,]\d+)?)\s*([NS])\s*[-,;]?\s*"
                   r"(\d{3})[\s-]+(\d{1,2}(?:[.,]\d+)?)\s*([EW])")


def coords(text):
    """Positions in order, split into groups wherever words or numbers sit between two positions."""
    groups, cur, prev_end = [], [], None
    for m in COORD.finditer(text):
        la_d, la_m, ns, lo_d, lo_m, ew = m.groups()
        la_m, lo_m = float(la_m.replace(",", ".")), float(lo_m.replace(",", "."))
        if la_m >= 60 or lo_m >= 60:
            continue
        lat = (int(la_d) + la_m / 60.0) * (1 if ns == "N" else -1)
        lon = (int(lo_d) + lo_m / 60.0) * (1 if ew == "E" else -1)
        if prev_end is not None and re.search(r"[A-Za-z0-9]", text[prev_end:m.start()]):
            groups.append(cur)
            cur = []
        cur.append((lat, lon))
        prev_end = m.end()
    if cur:
        groups.append(cur)
    return groups


def category(subject, text):
    """Subject line first (it names the warning), the full text only if the subject says nothing."""
    subj = subject.upper()
    if re.search(r"IN FORCE|NAVTEX|NAVAREA III WARNINGS|WEEKLY GROUP", subj):
        return "admin"
    for s in (subj, (subject + " " + text).upper()):
        if "MINE" in s:
            return "mines"
        if "WAR RISK" in s or "WARLIKE" in s:
            return "war_risk"
        if re.search(r"PLATFORM|DRILLING|\bRIG\b", s):
            return "drilling"
        if re.search(r"CORRIDOR|ENTRY AND EXIT|PORTS|FAIRWAY|CHANNEL", s):
            return "corridor"
    return "other"


KEEP = r"BERTH|DISTANCE|CLEARANCE|RECEIPT|MARGIN|AWAY|KEEP|RESGUARDO|SAFETY"


def margin_nm(text, cat):
    if cat == "corridor":
        return 0.0
    t = text.upper()
    for rx, scale in ((r"(\d+(?:[.,]\d+)?)\s*(?:NM|MN|N\.M\.|NAUTICAL MILES?|MILES?)\b", 1.0),
                      (r"(\d+(?:[.,]\d+)?)\s*(?:METERS|METRES|MTS|M)\b", 1 / 1852.0)):
        for m in re.finditer(rx, t):
            ctx = t[max(0, m.start() - 40): m.end() + 40]
            if re.search(KEEP, ctx):
                return round(float(m.group(1).replace(",", ".")) * scale, 2)
    return 0.0


DTG = re.compile(r"\b(\d{2})(\d{2})(\d{2})\s*Z?\s*(?:UTC\s*)?" + MON + r"\s+(\d{2})\b")
DATE = re.compile(r"\b(\d{1,2})\s+" + MON + r"\s+(\d{4}|\d{2})\b")


def _year(y):
    y = int(y)
    return y + 2000 if y < 100 else y


def validity(text, issued):
    """(from, to) as ISO strings; to is None when open-ended or unknown."""
    t = text.upper()
    cancel = None
    m = re.search(r"CANCEL\s+THIS\s+(?:MSG|MESSAGE|PARAGRAPH|PARA)\w*\s+(?:ON\s+)?" + DTG.pattern, t)
    if m:
        d, hh, mm, mon, yy = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        try:
            cancel = datetime(_year(yy), MONTHS[mon], int(d), int(hh), int(mm), tzinfo=timezone.utc)
        except ValueError:
            cancel = None
    plain = DTG.sub(" ", t)
    dates = []
    for m in DATE.finditer(plain):
        try:
            dates.append(datetime(_year(m.group(3)), MONTHS[m.group(2)], int(m.group(1)), tzinfo=timezone.utc))
        except ValueError:
            pass
    start = dates[0] if dates else None
    end = None
    if "FURTHER NOTICE" not in t:
        if cancel:
            end = cancel
        elif len(dates) >= 2:
            end = dates[1].replace(hour=23, minute=59)
    if start is None and issued:
        try:
            start = datetime.fromisoformat(issued[:19]).replace(tzinfo=timezone.utc)
        except ValueError:
            start = None
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None
    return iso(start), iso(end)


def half_plane(text):
    m = re.search(r"\b(NORTH|SOUTH|EAST|WEST)\w*\s+OF\s+(?:THE\s+)?LINE", text.upper())
    return m.group(1) if m else None


# ---------- geometry in a local flat frame (nautical miles) ----------
class Frame:
    def __init__(self, lat0):
        self.k = math.cos(math.radians(lat0))

    def xy(self, p):
        return (p[1] * 60.0 * self.k, p[0] * 60.0)


def _pt_seg(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    u = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
    return math.hypot(p[0] - ax - u * dx, p[1] - ay - u * dy)


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _intersect(a, b, c, d):
    d1, d2, d3, d4 = _cross(c, d, a), _cross(c, d, b), _cross(a, b, c), _cross(a, b, d)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def _seg_seg(a, b, c, d):
    if _intersect(a, b, c, d):
        return 0.0
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def _inside(p, poly):
    x, y = p
    n, ins = len(poly), False
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            ins = not ins
    return ins


def route_distance(route, groups, side=None):
    """Smallest distance (nm) between the route polyline and the warning geometry; 0 = crosses it."""
    if not route or not groups:
        return None
    fr = Frame(sum(p[0] for p in route) / len(route))
    R = [fr.xy(p) for p in route]
    segs = list(zip(R, R[1:])) or [(R[0], R[0])]
    if side:                                   # area on one side of a line
        line = [fr.xy(p) for g in groups for p in g]
        xs = sorted(x for x, _ in line)
        for p in R:
            if xs[0] <= p[0] <= xs[-1] or side in ("EAST", "WEST"):
                for a, b in zip(line, line[1:]):
                    if side in ("NORTH", "SOUTH") and min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and a[0] != b[0]:
                        y_line = a[1] + (p[0] - a[0]) * (b[1] - a[1]) / (b[0] - a[0])
                        if (side == "NORTH" and p[1] > y_line) or (side == "SOUTH" and p[1] < y_line):
                            return 0.0
                    if side in ("EAST", "WEST") and min(a[1], b[1]) <= p[1] <= max(a[1], b[1]) and a[1] != b[1]:
                        x_line = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                        if (side == "EAST" and p[0] > x_line) or (side == "WEST" and p[0] < x_line):
                            return 0.0
        best = min(_seg_seg(a, b, c, d) for a, b in segs for c, d in zip(line, line[1:])) if len(line) > 1 \
            else min(_pt_seg(line[0], a, b) for a, b in segs)
        return best
    best = float("inf")
    for g in groups:
        G = [fr.xy(p) for p in g]
        if len(G) >= 3:
            if any(_inside(p, G) for p in R):
                return 0.0
            edges = list(zip(G, G[1:] + G[:1]))
        elif len(G) == 2:
            edges = [(G[0], G[1])]
        else:
            best = min(best, min(_pt_seg(G[0], a, b) for a, b in segs))
            continue
        best = min(best, min(_seg_seg(a, b, c, d) for a, b in segs for c, d in edges))
    return best


# ---------- putting it together ----------
def parse_feed(text):
    out = []
    for r in records(text):
        loc = r["loc"].upper()
        if "BLACK SEA" not in loc and "AZOV" not in loc:
            continue
        cat = category(r["subject"], r["text"])
        if cat == "admin":
            continue
        f, t = validity(r["text"], r["issued"])
        out.append({"id": r["id"], "cat": cat, "subject": r["subject"][:80],
                    "issued": (r["issued"][:10] or None), "from": f, "to": t,
                    "margin_nm": margin_nm(r["text"], cat),
                    "groups": coords(r["text"]), "side": half_plane(r["text"])})
    return out


def link_routes(data, warns, now=None):
    now = now or datetime.now(timezone.utc)
    live = [w for w in warns if not w["to"] or datetime.fromisoformat(w["to"].replace("Z", "+00:00")) >= now]
    general = [{k: w[k] for k in ("id", "cat", "subject", "from", "to", "issued")}
               for w in live if not w["groups"]]
    for key, r in data.get("routes", {}).items():
        pts = r.get("pts") or []
        near = []
        for w in live:
            if not w["groups"]:
                continue
            d = route_distance(pts, w["groups"], w["side"])
            if d is not None and d <= w["margin_nm"] + BUFFER_NM:
                near.append({"id": w["id"], "cat": w["cat"], "subject": w["subject"],
                             "dist_nm": round(d, 1), "inside": d == 0.0, "margin_nm": w["margin_nm"],
                             "from": w["from"], "to": w["to"], "issued": w["issued"]})
        near.sort(key=lambda x: (x["dist_nm"], x["id"]))
        r["warnings"] = near[:MAX_PER_ROUTE]
    data["warnings_general"] = general
    data["warnings_url"] = PAGE
    data["warnings_source"] = SOURCE
    data["warnings_fetched_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    return live, general


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="path", default="waves_blacksea.json")
    ap.add_argument("--xml", default=None, help="use a saved copy of the feed instead of downloading")
    a = ap.parse_args()
    try:
        data = json.load(open(a.path, encoding="utf-8"))
        if a.xml:
            raw = open(a.xml, "rb").read()
        else:
            req = urllib.request.Request(FEED, headers={"User-Agent": "Batimetrix route planner (+github.com/Batimetrix)"})
            raw = urllib.request.urlopen(req, timeout=60).read()
        text = decode(raw)
        n_all = len(records(text))
        if n_all == 0:
            raise ValueError("no warning records found in the feed")
        warns = parse_feed(text)
        live, general = link_routes(data, warns)
        print(f"NAVAREA III: {n_all} uyari yururlukte, Karadeniz: {len(warns)}, "
              f"suresi dolmamis: {len(live)}, konumsuz genel: {len(general)}")
        for key, r in data["routes"].items():
            items = ", ".join(f"{w['id']} {w['cat']} {w['dist_nm']} nm" for w in r["warnings"]) or "-"
            print(f"  {key}: {items}")
        tmp = a.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, a.path)
        print("Uyarilar eklendi: " + a.path)
    except Exception as e:  # noqa
        print(f"Uyarilar eklenemedi, tahmin dosyasi degismedi: {str(e)[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
