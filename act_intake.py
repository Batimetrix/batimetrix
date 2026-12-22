"""
Tirion - ACT intake: a reported actual time becomes a DCSA "ACT" event, checked against what
Tirion estimated, and is kept on the act-data branch.

Reports come in through a GitHub issue form (.github/ISSUE_TEMPLATE/act_report.yml): a ship that
passed the Istanbul Strait, or arrived at a Finnish or Swedish winter port. The form has no
free-text field: every answer is a choice, a strict date-time (YYYY-MM-DD HH:MM, UTC) or a
UN/LOCODE. This script
  1. reads the issue (gh CLI) and keeps only the answers in the expected format; anything else
     (and anything that looks like an IMO or MMSI number) is removed from the issue itself, which
     is rewritten to a canonical form with a neutral title;
  2. builds the ACT events (tirion.time-event/1, eventClassifierCode ACT);
  3. checks them against Tirion: for the Bosphorus, the delay Tirion would have estimated for that
     arrival with the reports known on that day (bosphorus.plan, as_of); for a winter port,
     whether Tirion's ice window said the ship qualified for icebreaker assistance then;
  4. writes act/events.jsonl (one line per report, an edited issue replaces its line) and
     act/latest.json (summary), and answers on the issue.
The reporter's account name is never stored; the public issue number is the only link.
A report is a claim, not a measurement: it is labelled "reported, not verified" everywhere.

Usage:  python act_intake.py --issue N --out actbranch            (GH_TOKEN for the gh CLI)
        python act_intake.py --body-file report.md --out dir --dry-run   (local test)
Standard library + the repository's bosphorus.py and ice_window.py.
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

SCHEMA_EVENT = "tirion.time-event/1"
SCHEMA_ACT = "tirion.act/1"
REPO = os.environ.get("GITHUB_REPOSITORY", "Batimetrix/batimetrix")
FORM_URL = f"https://github.com/{REPO}/issues/new?template=act_report.yml"
ICE_SNAPSHOT_URL = os.environ.get(
    "ICE_SNAPSHOT_URL", "https://raw.githubusercontent.com/Batimetrix/batimetrix/ais-baltic/winter/latest.json")

# Form labels (must match the issue form) -> keys
L_GATE = "Gate"
L_DIR = "Direction (Bosphorus)"
L_PORT = "Winter port UN/LOCODE (winter ports only, e.g. FIOUL)"
L_ARR = "Arrived at the gate (UTC, YYYY-MM-DD HH:MM)"
L_PASS = "Passed the gate (UTC, YYYY-MM-DD HH:MM)"
L_TYPE = "Ship type"
L_LEN = "Length overall"
L_DWT = "Deadweight (winter ports)"
L_ICE = "Ice class (winter ports)"
L_IB = "Icebreaker assistance (winter ports)"
L_FROM = "Where the times come from"
L_OK = "Confirmation"
ORDER = [L_GATE, L_DIR, L_PORT, L_ARR, L_PASS, L_TYPE, L_LEN, L_DWT, L_ICE, L_IB, L_FROM, L_OK]

GATES = {"Istanbul Strait (Bosphorus): transit": "bosphorus",
         "Finnish or Swedish winter port: arrival": "winter_port"}
DIRS = {"Southbound (Black Sea to Marmara)": "southbound", "Northbound (Marmara to Black Sea)": "northbound",
        "Not applicable": None}
TYPES = {"Crude oil tanker": "crude_tanker", "Product or chemical tanker": "product_tanker",
         "LNG or LPG carrier": "gas_carrier", "Bulk carrier": "bulk", "General cargo": "general_cargo",
         "Container ship": "container", "Other": "other"}
LENGTHS = {"Under 150 m": (0, 150), "150-199 m": (150, 200), "200-249 m": (200, 250), "250-299 m": (250, 300),
           "300 m or more": (300, 500)}
DWTS = {"Under 2,000 t": (1000, 1999), "2,000-3,999 t": (2000, 3999), "4,000-9,999 t": (4000, 9999),
        "10,000 t or more": (10000, 10 ** 6), "Not applicable": None}
ICE = {"IA Super": [5], "IA": [4], "IB": [3], "IC": [2], "II": [1], "III or none": [0, -1], "Not applicable": None}
IB = {"Yes, the ship was assisted": "assisted", "No, it was not needed": "not_needed",
      "No, the ship was not eligible": "not_eligible", "Not applicable": None}
FROM = {"On board or own fleet record": "own_record", "Agent or operator record": "agent_record",
        "Public information (AIS site, press)": "public"}
CHOICES = {L_GATE: GATES, L_DIR: DIRS, L_TYPE: TYPES, L_LEN: LENGTHS, L_DWT: DWTS, L_ICE: ICE, L_IB: IB, L_FROM: FROM}

TIME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::00)?\s*(?:Z|UTC)?$")
LOCODE_RE = re.compile(r"^[A-Z]{2}[A-Z2-9]{3}$")
IDENTITY_RE = re.compile(r"\b\d{7}\b|\b\d{9}\b|\bIMO\b|\bMMSI\b", re.I)
NO_RESPONSE = "_No response_"
REMOVED = "_removed: not in the required format_"
MAX_AGE_D, MAX_SPAN_D = 365, 45


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_form(body):
    """GitHub renders a form answer as '### Label' followed by the value."""
    out, cur = {}, None
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        m = re.match(r"^###\s+(.*\S)\s*$", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def _time(v):
    m = TIME_RE.match(v or "")
    if not m:
        return None
    try:
        return datetime(*(int(x) for x in m.groups()), tzinfo=timezone.utc)
    except ValueError:
        return None


def validate(form, now):
    """-> (report or None, problems, kept {label: canonical value})"""
    kept, problems = {}, []
    for lab, opts in CHOICES.items():
        v = (form.get(lab) or "").strip()
        if v in ("", NO_RESPONSE):
            continue
        if v in opts:
            kept[lab] = v
        else:
            problems.append(f"{lab}: not one of the choices")
    port = (form.get(L_PORT) or "").strip().upper()
    if port and port != NO_RESPONSE.upper():
        if LOCODE_RE.match(port):
            kept[L_PORT] = port
        else:
            problems.append(f"{L_PORT}: not a UN/LOCODE")
    times = {}
    for lab in (L_ARR, L_PASS):
        v = (form.get(lab) or "").strip()
        if v in ("", NO_RESPONSE):
            continue
        t = _time(v)
        if t is None:
            problems.append(f"{lab}: not YYYY-MM-DD HH:MM")
        else:
            kept[lab], times[lab] = t.strftime("%Y-%m-%d %H:%M"), t
    ok_box = "[x]" in (form.get(L_OK) or "").lower()
    if ok_box:
        kept[L_OK] = "- [X] I entered no ship name, IMO or MMSI number, call sign or personal name."
    unknown = [k for k in form if k not in ORDER and form[k] not in ("", NO_RESPONSE)]
    if unknown:
        problems.append("fields that are not in the form were removed")
    typed = [k for k in form if k not in CHOICES and k != L_OK]      # where someone could type anything
    if any(IDENTITY_RE.search(form.get(k) or "") for k in typed):
        problems.append("something that looks like an IMO or MMSI number was removed")
    gate = GATES.get(kept.get(L_GATE))
    if not gate:
        problems.append(f"{L_GATE}: missing")
    if not ok_box:
        problems.append(f"{L_OK}: not confirmed")
    a, b = times.get(L_ARR), times.get(L_PASS)
    if not a or not b:
        problems.append("both times are needed")
    else:
        if b < a:
            problems.append("passed before it arrived")
        if b - a > timedelta(days=MAX_SPAN_D):
            problems.append(f"more than {MAX_SPAN_D} days between the two times")
        if b > now + timedelta(minutes=10):
            problems.append("a time in the future")
        if a < now - timedelta(days=MAX_AGE_D):
            problems.append(f"older than {MAX_AGE_D} days")
    if gate == "bosphorus" and not DIRS.get(kept.get(L_DIR, "Not applicable")):
        problems.append(f"{L_DIR}: needed for the Bosphorus")
    if gate == "winter_port":
        if not kept.get(L_PORT):
            problems.append(f"{L_PORT}: needed for a winter port")
        for lab, opts in ((L_DWT, DWTS), (L_ICE, ICE), (L_IB, IB)):
            if not opts.get(kept.get(lab, "Not applicable")):
                problems.append(f"{lab}: needed for a winter port")
    if not kept.get(L_LEN):
        problems.append(f"{L_LEN}: missing")
    if problems:
        return None, problems, kept
    rep = {"gate": gate, "arrived": a, "passed": b, "ship_type": TYPES.get(kept.get(L_TYPE)),
           "length_m": LENGTHS[kept[L_LEN]], "times_from": FROM.get(kept.get(L_FROM))}
    if gate == "bosphorus":
        rep["direction"] = DIRS[kept[L_DIR]]
    else:
        rep.update(port=kept[L_PORT], dwt=DWTS[kept[L_DWT]], ice_ranks=ICE[kept[L_ICE]], icebreaker=IB[kept[L_IB]],
                   ice_class=kept[L_ICE])
    return rep, [], kept


def canonical_body(form, kept):
    """The issue rewritten with only what was kept: anything else is shown as removed."""
    out = ["_Rewritten by act_intake.py: only answers in the form's formats are kept._", ""]
    for lab in ORDER:
        v = kept.get(lab)
        if v is None:
            raw = (form.get(lab) or "").strip()
            v = NO_RESPONSE if raw in ("", NO_RESPONSE) else REMOVED
        out += [f"### {lab}", "", v, ""]
    return "\n".join(out)


def title_for(rep, kept):
    if rep and rep["gate"] == "bosphorus":
        return f"ACT: Bosphorus {rep['direction']} {rep['passed']:%Y-%m-%d}"
    if rep:
        return f"ACT: winter port {rep['port']} {rep['passed']:%Y-%m-%d}"
    return "ACT: report (incomplete)"


# ---------- checking a report against Tirion ----------
def check_bosphorus(rep):
    """The delay Tirion would have estimated for this arrival with the reports known that day."""
    import bosphorus as bp
    lo, _ = rep["length_m"]
    large = lo >= 250 or (lo >= 200 and rep.get("ship_type") != "container")
    pl = bp.plan(rep["arrived"], large=large, now=rep["arrived"], as_of=rep["arrived"].date())
    q = pl["queue"]
    rt = q["round_trip"]
    actual_h = (rep["passed"] - rep["arrived"]).total_seconds() / 3600.0
    out = {"actual_wait_h": round(actual_h, 1), "estimated_delay_h": round(pl["delay_h"], 1),
           "error_h": round(actual_h - pl["delay_h"], 1), "large_ship_daylight": large,
           "daylight_shift_h": round(pl["daylight_shift_h"], 1), "passage_share": q.get("passage_share"),
           "share_source": q.get("share_source"),
           "report_used": {"date": rt["date"], "round_trip_days": rt["value"], "url": rt["url"]} if rt else None}
    if rt:
        age = (rep["arrived"].date() - datetime.fromisoformat(rt["date"]).date()).days
        out["report_age_days"] = age
        # the queue part of the wait, as a share of the reported round trip (calibrate.py)
        q_h = max(0.0, actual_h - max(0.0, pl["daylight_shift_h"]))
        out["share_sample"] = round(q_h / 24.0 / rt["value"], 3) if rt["value"] > 0 else None
        out["share_sample_usable"] = age <= 21 and rt["value"] > 0
    return out


def check_winter(rep, snapshot):
    """Did Tirion's ice window say the ship qualified for icebreaker assistance on arrival?"""
    import ice_window as iw
    ports = iw.from_json((snapshot or {}).get("ports") or [])
    port = next((p for p in ports if p.get("locode") == rep["port"]), None)
    if not port:
        return {"port_known": False, "agrees": None, "note": "port not in the winter navigation feed"}
    outs = {iw.window(port, r, d, rep["arrived"])["eligible"] for r in rep["ice_ranks"] for d in rep["dwt"]}
    pred = outs.pop() if len(outs) == 1 else None
    cur = iw.active(port["restrictions"], rep["arrived"])
    rep_ok = {"assisted": True, "not_eligible": False}.get(rep["icebreaker"])
    agrees = None if pred is None or rep_ok is None else (pred == rep_ok)
    return {"port_known": True, "port_name": port.get("name"), "restriction_at_arrival": cur["text"] if cur else None,
            "tirion_eligible": pred, "reported": rep["icebreaker"], "agrees": agrees,
            "berth_wait_h": round((rep["passed"] - rep["arrived"]).total_seconds() / 3600.0, 1),
            "note": None if pred is not None else "the deadweight or ice-class band spans the restriction"}


def events_for(rep, number, received, evaluation, snapshot):
    attribution = f"reported by a user (GitHub issue #{number}), not verified"
    band = {"length_m": list(rep["length_m"]), "ship_type": rep.get("ship_type"), "times_from": rep.get("times_from"),
            "report": number}
    if rep["gate"] == "bosphorus":
        import bosphorus as bp
        loc = {"id": bp.LOC_ID, "name": bp.NAME, "region": "Black Sea", "lat": bp.POINT[0], "lon": bp.POINT[1]}
        b = dict(band, direction=rep["direction"])
        return [
            {"schema": SCHEMA_EVENT, "id": f"act:{number}:{bp.LOC_ID}:ARRIVAL", "location": loc, "eventType": "ARRIVAL",
             "eventClassifierCode": "ACT", "eventDateTime": iso(rep["arrived"]), "probability": None,
             "basis": dict(b, what="arrived at the strait (anchorage or reporting point)"),
             "issued": received, "attribution": attribution},
            {"schema": SCHEMA_EVENT, "id": f"act:{number}:{bp.LOC_ID}:STRAIT_TRANSIT", "location": loc,
             "eventType": "STRAIT_TRANSIT", "eventClassifierCode": "ACT", "eventDateTime": iso(rep["passed"]),
             "probability": None, "basis": dict(b, what="started the transit", check=evaluation),
             "issued": received, "attribution": attribution}]
    name = evaluation.get("port_name") or rep["port"]
    loc = {"id": f"ice:{rep['port']}", "name": name, "region": "Baltic Sea", "lat": None, "lon": None}
    b = dict(band, dwt_t=list(rep["dwt"]), ice_class=rep["ice_class"], icebreaker=rep["icebreaker"])
    return [
        {"schema": SCHEMA_EVENT, "id": f"act:{number}:ice:{rep['port']}:ARRIVAL", "location": loc, "eventType": "ARRIVAL",
         "eventClassifierCode": "ACT", "eventDateTime": iso(rep["arrived"]), "probability": None,
         "basis": dict(b, what="arrived at the port's approach", check=evaluation), "issued": received,
         "attribution": attribution},
        {"schema": SCHEMA_EVENT, "id": f"act:{number}:ice:{rep['port']}:BERTH", "location": loc, "eventType": "ARRIVAL",
         "eventClassifierCode": "ACT", "eventDateTime": iso(rep["passed"]), "probability": None,
         "basis": dict(b, what="berthed"), "issued": received, "attribution": attribution}]


# ---------- the act-data branch ----------
def load_records(out):
    path = os.path.join(out, "act", "events.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def summarize(records, now):
    bos = [r for r in records if r["gate"] == "bosphorus"]
    win = [r for r in records if r["gate"] == "winter_port"]
    errs = [r["check"]["error_h"] for r in bos if r["check"].get("error_h") is not None]
    ag = [r["check"].get("agrees") for r in win]
    return {"schema": SCHEMA_ACT, "made_utc": iso(now), "form": FORM_URL,
            "status": "reported, not verified",
            "privacy": "No ship name, IMO or MMSI number, call sign or person; the reporter's account is not stored.",
            "counts": {"reports": len(records), "bosphorus": len(bos), "winter_port": len(win)},
            "bosphorus": {"n": len(errs),
                          "mean_error_h": round(statistics.mean(errs), 1) if errs else None,
                          "median_error_h": round(statistics.median(errs), 1) if errs else None,
                          "mean_abs_error_h": round(statistics.mean(abs(e) for e in errs), 1) if errs else None,
                          "error": "actual wait minus the delay Tirion estimated with the reports known that day"},
            "winter_port": {"n": len(win), "agree": ag.count(True), "disagree": ag.count(False),
                            "undetermined": ag.count(None)},
            "reports": sorted(records, key=lambda r: r["received_utc"], reverse=True)[:100]}


def store(out, rec, now):
    os.makedirs(os.path.join(out, "act"), exist_ok=True)
    records = [r for r in load_records(out) if r["report"] != rec["report"]] + [rec]
    records.sort(key=lambda r: r["report"])
    with open(os.path.join(out, "act", "events.jsonl"), "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "act", "latest.json"), "w", encoding="utf-8") as f:
        json.dump(summarize(records, now), f, indent=1, ensure_ascii=False)
    return records


def drop(out, number, now):
    """An issue edited into an invalid report: its earlier record goes."""
    records = load_records(out)
    if not any(r["report"] == number for r in records):
        return
    records = [r for r in records if r["report"] != number]
    with open(os.path.join(out, "act", "events.jsonl"), "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "act", "latest.json"), "w", encoding="utf-8") as f:
        json.dump(summarize(records, now), f, indent=1, ensure_ascii=False)


def reply(rep, ev):
    if rep["gate"] == "bosphorus":
        r = ev.get("report_used") or {}
        return (f"Recorded as an ACT report. Actual wait {ev['actual_wait_h']} h; with the report known on that day "
                f"({r.get('date')}: {r.get('round_trip_days')} days round trip) Tirion would have estimated a delay of "
                f"{ev['estimated_delay_h']} h, so the estimate was off by {ev['error_h']:+} h. Thank you: once there "
                f"are enough reports, calibrate.py uses them to correct the estimate (reported, not verified).")
    word = {True: "agrees with", False: "disagrees with", None: "cannot be compared with"}[ev.get("agrees")]
    return (f"Recorded as an ACT report. Restriction in force at arrival: {ev.get('restriction_at_arrival') or 'none'}; "
            f"Tirion's ice window said the ship {'qualified' if ev.get('tirion_eligible') else 'did not qualify' if ev.get('tirion_eligible') is False else 'may or may not have qualified'} "
            f"for icebreaker assistance, which {word} your report ({ev.get('reported')}). Thank you (reported, not verified).")


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''}: {r.stderr.strip()[:300]}")
    return r.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=int)
    ap.add_argument("--body-file")
    ap.add_argument("--snapshot-file")
    ap.add_argument("--out", default="actbranch")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    number = a.issue or 0
    if a.body_file:
        body = open(a.body_file, encoding="utf-8").read()
    else:
        body = json.loads(gh("issue", "view", str(number), "--repo", REPO, "--json", "body"))["body"]
    form = parse_form(body)
    rep, problems, kept = validate(form, now)
    canon = canonical_body(form, kept)
    if problems:
        print("Not recorded:", "; ".join(problems))
        drop(a.out, number, now)
        identity = any("IMO or MMSI" in x for x in problems)
        if not a.dry_run:
            gh("issue", "edit", str(number), "--repo", REPO, "--body", canon, "--title", title_for(None, kept),
               "--add-label", "act-invalid", "--remove-label", "act-recorded")
            if identity:
                # GitHub keeps an issue's earlier versions visible: the maintainer has to delete that
                # revision (or the issue). Lock it and flag it; alarm.py reports it until it is handled.
                gh("issue", "edit", str(number), "--repo", REPO, "--add-label", "act-identity")
                gh("issue", "lock", str(number), "--repo", REPO)
            gh("issue", "comment", str(number), "--repo", REPO, "--body",
               "Not recorded yet: " + "; ".join(problems) + ". Anything outside the form's formats was removed from "
               "the issue." + (" The issue is locked until a maintainer deletes the earlier version that held it."
                               if identity else
                               " Please edit the issue with the missing answers (times as YYYY-MM-DD HH:MM in UTC)."))
        return 0
    snapshot = None
    if rep["gate"] == "winter_port":
        if a.snapshot_file:
            snapshot = json.load(open(a.snapshot_file, encoding="utf-8"))
        else:
            req = urllib.request.Request(ICE_SNAPSHOT_URL, headers={"User-Agent": "tirion-act-intake"})
            with urllib.request.urlopen(req, timeout=30) as r:
                snapshot = json.loads(r.read().decode("utf-8"))
    ev = check_bosphorus(rep) if rep["gate"] == "bosphorus" else check_winter(rep, snapshot)
    received = iso(now)
    rec = {"report": number, "received_utc": received, "gate": rep["gate"], "check": ev,
           "events": events_for(rep, number, received, ev, snapshot)}
    records = store(a.out, rec, now)
    print(f"Recorded report #{number} ({rep['gate']}); {len(records)} reports on the branch. Check: {json.dumps(ev)}")
    if not a.dry_run:
        gh("issue", "edit", str(number), "--repo", REPO, "--body", canon, "--title", title_for(rep, kept),
           "--add-label", "act-recorded", "--remove-label", "act-invalid")
        gh("issue", "comment", str(number), "--repo", REPO, "--body", reply(rep, ev))
        gh("issue", "close", str(number), "--repo", REPO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
