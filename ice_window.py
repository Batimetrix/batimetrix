"""
Batimetrix - Baltic ice window: may a ship get icebreaker assistance at a winter port, and
until when (or from when)?

In winter, Finland and Sweden set assistance restrictions for each port: the minimum ice
class and deadweight a ship needs to be given icebreaker assistance (for example "IA, 2000"
or "II, 2000 or IC, 1300"). They are announced in advance with a start date, so they form a
time window: a ship that qualifies today may not qualify from next week, and must arrive
before then; one that does not qualify may have to wait for the spring easing.

Source: Fintraffic / Digitraffic winter navigation API v2 (Finnish Transport Infrastructure
Agency, IBNet), CC BY 4.0. Read live by the site; snapshots kept as issued on the ais-baltic
branch (winter/) by the Baltic forecast workflow.

Ice classes (Finnish-Swedish), highest first: IA Super, IA, IB, IC, II, III. In the
restrictions "I" stands for the class I group, so its minimum is IC.

The API's field names are read defensively: restrictions are recognised by their text
("IA, 2000", "Minimum ice class IC and 2000 DWT") or by numeric ice-class / deadweight fields,
wherever they sit in a location's record.

Usage:
    python ice_window.py --snapshot aisbranch/winter     # fetch, parse, save, print a summary
"""
import argparse
import gzip
import json
import os
import re
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

URL = "https://meri.digitraffic.fi/api/winter-navigation/v2/locations"
USER = "Batimetrix/tirion-ice-window"
ATTRIBUTION = "Source: Fintraffic / digitraffic.fi (Finnish Transport Infrastructure Agency, IBNet), license CC 4.0 BY"
RANK = {"IAS": 5, "IA SUPER": 5, "1A SUPER": 5, "IA": 4, "1A": 4, "IB": 3, "1B": 3, "IC": 2, "1C": 2,
        "I": 2, "II": 1, "III": 0, "NONE": -1}
LABEL = {5: "IA Super", 4: "IA", 3: "IB", 2: "IC", 1: "II", 0: "III", -1: "none"}
PAIR = re.compile(r"\b(1A\s*SUPER|IA\s*SUPER|IAS|1A|IA|1B|IB|1C|IC|III|II|I)\b\s*(?:,|and|&|/|-)?\s*(\d[\d\s]{2,6}\d)"
                  r"\s*(?:DWT|dwt|t\b)?", re.I)
LOCODE = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}$")


def get_json(url=URL, timeout=60, tries=3):
    req = Request(url, headers={"Digitraffic-User": USER, "Accept-Encoding": "gzip", "Accept": "application/json"})
    last = None
    for i in range(tries):
        try:
            with urlopen(req, timeout=timeout) as r:
                raw = r.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
        except HTTPError as e:
            if 400 <= e.code < 500 and e.code != 429:
                raise
            last = e
        except (URLError, TimeoutError, ValueError, OSError) as e:
            last = e
        time.sleep(4 * (i + 1))
    raise last


def norm_class(s):
    s = re.sub(r"\s+", " ", str(s or "").strip().upper()).replace("ICE CLASS ", "")
    return RANK.get(s)


def pairs_in(text):
    out = []
    for cls, dwt in PAIR.findall(str(text or "")):
        r = norm_class(cls)
        if r is not None:
            out.append({"class": LABEL[r], "rank": r, "dwt": int(re.sub(r"\s", "", dwt))})
    return out


def _parse_time(v):
    if not v or not isinstance(v, str):
        return None
    try:
        t = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except ValueError:
        return None


def _is_end(k):
    k = k.lower()
    return "end" in k or "until" in k or k.endswith("to")


def _is_start(k):
    k = k.lower()
    return ("start" in k or "from" in k or "begin" in k) and not _is_end(k)


def _time_field(d, test):
    for k, v in d.items():
        if test(k):
            t = _parse_time(v)
            if t:
                return t
    return None


def _restriction(d):
    """A restriction record: its alternatives (class, dwt), start, end and text, or None."""
    alts, texts = [], []
    for k, v in d.items():
        if isinstance(v, str):
            ps = pairs_in(v)
            if ps:
                alts += ps
                texts.append(v)
    if not alts:
        cls = next((v for k, v in d.items() if "iceclass" in k.lower().replace("_", "") and isinstance(v, str)), None)
        dwt = next((v for k, v in d.items() if any(w in k.lower() for w in ("dwt", "deadweight", "tonnage"))
                    and isinstance(v, (int, float))), None)
        if cls is not None and dwt is not None and norm_class(cls) is not None:
            r = norm_class(cls)
            alts = [{"class": LABEL[r], "rank": r, "dwt": int(dwt)}]
            texts = [f"{cls}, {int(dwt)}"]
    if not alts:
        return None
    seen, uniq = set(), []
    for a in alts:
        if (a["rank"], a["dwt"]) not in seen:
            seen.add((a["rank"], a["dwt"]))
            uniq.append(a)
    return {"alts": uniq, "text": " / ".join(dict.fromkeys(texts)),
            "start": _time_field(d, _is_start), "end": _time_field(d, _is_end)}


def _walk(obj, found, depth=0):
    if depth > 8:
        return
    if isinstance(obj, dict):
        r = _restriction(obj)
        if r:
            found.append(r)
            return
        for v in obj.values():
            _walk(v, found, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, found, depth + 1)


def _ident(d):
    code = name = country = None
    for k, v in d.items():
        kl = k.lower()
        if isinstance(v, str):
            if code is None and LOCODE.match(v) and ("locode" in kl or "code" in kl or kl == "id"):
                code = v
            elif name is None and kl in ("name", "locationname", "portname", "namefi", "nameen"):
                name = v
            elif country is None and kl in ("nationality", "country", "countrycode"):
                country = v
    return code, name, country


def parse(data):
    """Locations with restrictions: [{locode, name, country, restrictions: [...]}]."""
    items = data
    if isinstance(data, dict):
        items = data.get("features") or data.get("locations") or data.get("ports") or data.get("items") or [data]
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        rec = it.get("properties") if isinstance(it.get("properties"), dict) else it
        code, name, country = _ident(rec)
        if code is None and isinstance(it.get("id"), str) and LOCODE.match(it["id"]):
            code = it["id"]
        found = []
        _walk(rec, found)
        if not (code or name):
            continue
        rs = sorted(found, key=lambda r: r["start"] or datetime.min.replace(tzinfo=timezone.utc))
        out.append({"locode": code, "name": name or code, "country": country or (code[:2] if code else None),
                    "restrictions": rs})
    return out


def active(restrictions, t):
    """The restriction in force at t: the latest one started at or before t and not ended."""
    cur = None
    for r in restrictions:
        s, e = r["start"], r["end"]
        if (s is None or s <= t) and (e is None or t < e):
            if cur is None or (s or datetime.min.replace(tzinfo=timezone.utc)) >= (cur["start"] or datetime.min.replace(tzinfo=timezone.utc)):
                cur = r
    return cur


def eligible(restrictions, t, rank, dwt):
    r = active(restrictions, t)
    if r is None:
        return True, None
    return any(rank >= a["rank"] and dwt >= a["dwt"] for a in r["alts"]), r


def window(port, rank, dwt, eta):
    """Is the ship eligible at its ETA, until when, or from when?"""
    rs = port["restrictions"]
    ok, cur = eligible(rs, eta, rank, dwt)
    changes = sorted({r["start"] for r in rs if r["start"] and r["start"] > eta} |
                     {r["end"] for r in rs if r["end"] and r["end"] > eta})
    until = since = None
    for t in changes:
        ok_t, _ = eligible(rs, t, rank, dwt)
        if ok and not ok_t:
            until = t
            break
        if not ok and ok_t:
            since = t
            break
    return {"eligible": ok, "restriction": cur, "eligible_until": until, "eligible_from": since}


def to_json(ports):
    def r_(r):
        return {"alts": r["alts"], "text": r["text"],
                "start": r["start"].strftime("%Y-%m-%dT%H:%M:%SZ") if r["start"] else None,
                "end": r["end"].strftime("%Y-%m-%dT%H:%M:%SZ") if r["end"] else None}
    return [dict(p, restrictions=[r_(r) for r in p["restrictions"]]) for p in ports]


def from_json(ports):
    return [dict(p, restrictions=[dict(r, start=_parse_time(r["start"]), end=_parse_time(r["end"]))
                                  for r in p["restrictions"]]) for p in ports]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default="winter")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    raw = get_json()
    ports = parse(raw)
    with_r = [p for p in ports if p["restrictions"]]
    shape = (list(raw.keys())[:8] if isinstance(raw, dict) else f"list of {len(raw)}")
    print(f"Winter navigation: response {shape}; {len(ports)} locations, {len(with_r)} with restrictions", flush=True)
    for p in with_r[:12]:
        cur = active(p["restrictions"], now)
        nxt = [r for r in p["restrictions"] if r["start"] and r["start"] > now]
        print(f"  {p['locode']} {p['name']}: now {cur['text'] if cur else 'none'}"
              + (f"; from {nxt[0]['start']:%Y-%m-%d} {nxt[0]['text']}" if nxt else ""), flush=True)
    if not ports:
        sample = json.dumps(raw)[:1500]
        print(f"  could not read locations; sample: {sample}", flush=True)
    os.makedirs(a.snapshot, exist_ok=True)
    snap = {"fetched_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": URL, "attribution": ATTRIBUTION,
            "ports": to_json(ports)}
    body = json.dumps(snap["ports"], sort_keys=True)
    latest = os.path.join(a.snapshot, "latest.json")
    old = None
    if os.path.exists(latest):
        with open(latest, encoding="utf-8") as f:
            old = json.dumps(json.load(f).get("ports"), sort_keys=True)
    with open(latest, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, ensure_ascii=False)
    if body != old:
        with open(os.path.join(a.snapshot, f"{now:%Y-%m-%dT%H%M}.json"), "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)
        print("  restrictions changed: snapshot kept", flush=True)
    with open(os.path.join(a.snapshot, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Winter navigation restrictions (as issued)\n\nIcebreaker assistance restrictions per port "
                "(minimum ice class and deadweight, with start dates), read from the Digitraffic winter navigation "
                "API v2 by ice_window.py twice a day. latest.json is the newest read; a timestamped copy is kept "
                f"whenever the restrictions change.\n\n{ATTRIBUTION}\nhttps://creativecommons.org/licenses/by/4.0/\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
