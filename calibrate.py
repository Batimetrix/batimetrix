"""
Tirion - learning loop: reported actual times correct Tirion's own estimates, under guards.

First parameter: the Bosphorus passage share, the part of the reported round-trip excess delay
that falls on one passage (gates.json: 0.5, an assumption said so on every answer). Each reported
transit (act_intake.py) gives a sample: the queue part of the actual wait (minus any daylight
shift) over the round-trip delay reported shortly before it. The calibrated share is the median
of recent samples, and it replaces 0.5 only when
  - there are at least MIN_N usable samples in the last WINDOW_D days (report at most 21 days
    older than the arrival), after dropping outliers (more than 3 median absolute deviations);
  - the median is inside the bounds in gates.json (0.25-1.0);
  - it has not just been rolled back.
Roll-back: Tirion tests itself every day (competency.py). If a question that depends on the share
(K6, T7) fails in a run made after the calibration went live, the calibration is switched off and
that value is blocked for BLOCK_D days; the alarm loop (alarm.py) reports the failure as well.
Every run is kept in the file's history.

Usage:  python calibrate.py --act actbranch [--competency path-or-url] [--now ISO]
Writes actbranch/calibration.json (schema tirion.calibration/1), which the site reads.
Standard library only.
"""
import argparse
import json
import os
import statistics
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = "tirion.calibration/1"
GATE = "tr_bosphorus"
MIN_N, WINDOW_D, BLOCK_D = 5, 120, 14
DEPENDS_ON = ("K6", "T7")
COMPETENCY_URL = "https://raw.githubusercontent.com/Batimetrix/batimetrix/ontology-data/competency/latest.json"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def p(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None


def load_json(src):
    if not src:
        return None
    try:
        if src.startswith("http"):
            req = urllib.request.Request(src, headers={"User-Agent": "tirion-calibrate"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        with open(src, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa
        print(f"could not read {src}: {type(e).__name__}", flush=True)
        return None


def bounds():
    with open(os.path.join(HERE, "gates.json"), encoding="utf-8") as f:
        g = next(x for x in json.load(f)["gates"] if x["id"] == GATE)
    return g["config"]["passage_share"], tuple(g["config"]["passage_share_bounds"])


def samples(records, now):
    out = []
    for r in records:
        if r.get("gate") != "bosphorus":
            continue
        c = r.get("check") or {}
        arr = next((e["eventDateTime"] for e in r.get("events") or [] if e.get("eventType") == "ARRIVAL"), None)
        if c.get("share_sample_usable") and c.get("share_sample") is not None and arr and \
                p(arr) >= now - timedelta(days=WINDOW_D):
            out.append({"report": r["report"], "share": c["share_sample"], "arrived": arr})
    return out


def trim(xs):
    """Drop samples more than 3 median absolute deviations from the median."""
    if len(xs) < 3:
        return xs, []
    vals = [x["share"] for x in xs]
    med = statistics.median(vals)
    mad = statistics.median(abs(v - med) for v in vals)
    if mad == 0:
        return xs, []
    keep = [x for x in xs if abs(x["share"] - med) <= 3 * mad]
    return keep, [x for x in xs if x not in keep]


def decide(records, prev, comp, now):
    default, (lo, hi) = bounds()
    prev_c = ((prev or {}).get(GATE) or {}).get("passage_share") or {}
    xs, dropped = trim(samples(records, now))
    n = len(xs)
    value = round(statistics.median(x["share"] for x in xs), 3) if xs else None
    blocked = prev_c.get("blocked")
    if blocked and p(blocked.get("until")) and p(blocked["until"]) <= now:
        blocked = None
    reason, active = None, False
    # roll back a live calibration that a later self-test run failed
    if prev_c.get("active") and comp:
        made = p(comp.get("made_utc"))
        bad = [q["id"] for q in comp.get("questions") or [] if q["id"] in DEPENDS_ON and q["status"] in ("fail", "error")]
        if made and p(prev_c.get("since")) and made > p(prev_c["since"]) and bad:
            blocked = {"value": prev_c.get("value"), "until": iso(now + timedelta(days=BLOCK_D)),
                       "why": f"{', '.join(bad)} failed in the run of {iso(made)}"}
            reason = f"rolled back: {blocked['why']}"
    if reason is None:
        if n < MIN_N:
            reason = f"not enough reported transits: {n} of {MIN_N} in {WINDOW_D} days"
        elif not lo <= value <= hi:
            reason = f"median {value} outside the bounds {lo}-{hi}"
        elif blocked and abs(value - (blocked.get("value") or -9)) < 0.02:
            reason = f"blocked until {blocked['until']}: {blocked['why']}"
        else:
            active = True
            reason = f"median of {n} reported transits"
    since = None
    if active:
        since = prev_c.get("since") if prev_c.get("active") and prev_c.get("value") == value else iso(now)
    return {"value": value if active else default, "median": value, "default": default, "active": active,
            "n": n, "min_n": MIN_N, "window_days": WINDOW_D, "bounds": [lo, hi], "since": since,
            "made_utc": iso(now), "reason": reason, "blocked": blocked,
            "samples": xs[-50:], "dropped_outliers": dropped,
            "method": "queue part of the actual wait (minus the daylight shift) / round-trip delay reported "
                      "at most 21 days before the arrival; median after dropping >3 MAD outliers"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--act", default="actbranch")
    ap.add_argument("--competency", default=COMPETENCY_URL)
    ap.add_argument("--now")
    a = ap.parse_args()
    now = p(a.now) if a.now else datetime.now(timezone.utc).replace(microsecond=0)
    path = os.path.join(a.act, "act", "events.jsonl")
    records = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            records = [json.loads(x) for x in f if x.strip()]
    prev = load_json(os.path.join(a.act, "calibration.json")) if os.path.exists(
        os.path.join(a.act, "calibration.json")) else None
    comp = load_json(a.competency)
    c = decide(records, prev, comp, now)
    hist = ((prev or {}).get("history") or [])[-49:] + [
        {"made_utc": c["made_utc"], "gate": GATE, "parameter": "passage_share", "value": c["value"],
         "median": c["median"], "n": c["n"], "active": c["active"], "reason": c["reason"]}]
    out = {"schema": SCHEMA, "made_utc": iso(now), GATE: {"passage_share": c}, "history": hist,
           "note": "Written by calibrate.py from reported actual times (act/events.jsonl). The site uses a value "
                   "only while active; otherwise the default in gates.json."}
    os.makedirs(a.act, exist_ok=True)
    with open(os.path.join(a.act, "calibration.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(f"Calibration {GATE} passage_share: {'ACTIVE ' + str(c['value']) if c['active'] else 'default ' + str(c['value'])}"
          f" ({c['reason']}; {c['n']} samples, {len(c['dropped_outliers'])} outliers dropped)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
