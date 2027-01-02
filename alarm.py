"""
Tirion - alarm loop: the daily self-test tells us when something breaks, instead of us asking.

After competency.py, this reads the run and keeps one GitHub issue labelled "tirion-alarm" in step
with it: opened when a problem appears, updated (with a comment) when the set of problems
changes, closed with an "all clear" when the run is clean again. GitHub sends the issue to the
repository owner's notifications (and e-mail, if it is switched on).

A problem is
  - a question that failed, raised an error or has no object (fail / error / gap);
  - weak on a question whose weakness means something stopped (T6 sources or data too old, K5 and
    B6 forecasts not fresh); other weak answers (an old press report, too few AIS waits) are known
    and listed only as notes;
  - a run that did not finish (the newest result is more than 3 hours old);
  - an ACT report that held something like an IMO or MMSI number ("act-identity"): GitHub keeps the
    issue's earlier version visible until a maintainer deletes it;
  - a self-running loop that stopped: the newest finished run of an ACT, calibration, discovery, after-deploy, seal or
    approval workflow (ledger or rule proposal) failed; an ACT report that the intake never answered (neither "act-recorded"
    nor "act-invalid" an hour after it was opened); calibration.json older than 2 days;
    discovery that has not had an answer from GDELT for 7 days.

Usage:  python alarm.py --run ontologybranch/competency/latest.json [--dry-run]
Standard library only (gh CLI with GH_TOKEN; the workflow needs issues: write).
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import os

REPO = os.environ.get("GITHUB_REPOSITORY", "Batimetrix/batimetrix")
LABEL = "tirion-alarm"
ALARM_WEAK = {"T6", "K5", "B6"}
SITE = "https://batimetrix.onrender.com/ontology"
MARK = re.compile(r"<!-- alarm-ids: (.*?) -->")
ACT_BASE = os.environ.get("ACT_BASE", "https://raw.githubusercontent.com/Batimetrix/batimetrix/act-data")
LOOPS = ("act_intake.yml", "calibrate.yml", "ledger_discovery.yml", "ledger_approve.yml", "proposal_approve.yml",
         "after_deploy.yml", "seal.yml", "sat_truth.yml")
BAD_END = {"failure", "timed_out", "startup_failure"}
UNANSWERED_H = 1
CALIBRATION_MAX_H = 50      # calibrate.yml runs daily at 14:23, heartbeat.py retries a missed slot
DISCOVERY_MAX_D = 7


def p(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None


def problems(run, now):
    probs, notes = [], []
    made = p((run or {}).get("made_utc"))
    if not run or not made or now - made > timedelta(hours=3):
        probs.append(("run", f"the self-test did not finish: newest result {made.isoformat() if made else 'none'}"))
        return probs, notes
    for q in run.get("questions") or []:
        bad = [c for c in q.get("checks") or [] if not c.get("ok")]
        why = "; ".join(f"{c['name']}: {c.get('detail')}" for c in bad[:2]) or (q.get("answer") or {}).get("en", "")[:160]
        if q["status"] in ("fail", "error", "gap"):
            probs.append((q["id"], f"{q['status']}: {why}"))
        elif q["status"] == "weak":
            (probs if q["id"] in ALARM_WEAK else notes).append((q["id"], f"weak: {why}"))
    return probs, notes


def loop_problems(now, gh_json, fetch_json):
    """The loops that run by themselves: did one stop? gh_json(*args) -> parsed gh output,
    fetch_json(url) -> (data, error)."""
    probs, notes = [], []
    for wf in LOOPS:
        try:
            runs = gh_json("run", "list", "--repo", REPO, "--workflow", wf, "--limit", "10",
                           "--json", "databaseId,status,conclusion,createdAt,url")
        except Exception as e:  # noqa
            notes.append((f"loop:{wf[:-4]}", f"runs could not be listed: {e}"[:160]))
            continue
        done = [r for r in runs or [] if r.get("status") == "completed"
                and r.get("conclusion") not in ("cancelled", "skipped", "neutral")]
        if done and done[0].get("conclusion") in BAD_END:
            probs.append((f"loop:{wf[:-4]}", f"its newest run ended '{done[0]['conclusion']}' ({done[0].get('url')}): "
                                             "read the log, fix it, run it again"))
    try:
        reps = gh_json("issue", "list", "--repo", REPO, "--label", "act-report", "--state", "all", "--limit", "100",
                       "--json", "number,createdAt,labels")
    except Exception as e:  # noqa
        reps = []
        notes.append(("ACT", f"reports could not be listed: {e}"[:160]))
    for r in reps or []:
        names = {x.get("name") for x in r.get("labels") or []}
        made = p(r.get("createdAt"))
        if not names & {"act-recorded", "act-invalid"} and made and now - made > timedelta(hours=UNANSWERED_H):
            probs.append((f"ACT #{r['number']} unanswered", "act_intake.yml never answered this report: close and "
                                                           "reopen the issue to run it again"))
    cal, err = fetch_json(f"{ACT_BASE}/calibration.json")
    made = p((cal or {}).get("made_utc"))
    if err or not made:
        notes.append(("calibration", f"calibration.json not read: {err or 'no made_utc'}"))
    elif now - made > timedelta(hours=CALIBRATION_MAX_H):
        probs.append(("calibration", f"calibration.json is from {cal['made_utc']}: calibrate.yml has stopped"))
    disc, err = fetch_json(f"{ACT_BASE}/discovery/seen.json")
    if err or not disc:
        notes.append(("discovery", f"discovery/seen.json not read: {err or 'empty'}"))
    else:
        ok = p(disc.get("last_ok_utc")) or p(disc.get("first_checked_utc"))
        if ok and now - ok > timedelta(days=DISCOVERY_MAX_D):
            probs.append(("discovery", f"GDELT has not answered since {disc.get('last_ok_utc') or 'the start'} "
                                       f"(last error: {disc.get('last_error')})"))
        elif disc.get("last_error"):
            notes.append(("discovery", f"last GDELT try failed ({disc['last_error'][:80]}), answered {disc.get('last_ok_utc')}"))
    return probs, notes


def fetch_json(url):
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tirion-alarm", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8")), None
    except Exception as e:  # noqa
        return None, f"{type(e).__name__}: {e}"[:120]


def gh(*args, ok_fail=False):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0 and not ok_fail:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {r.stderr.strip()[:300]}")
    return r.stdout


def body_for(probs, notes, run):
    ids = ",".join(sorted(i for i, _ in probs))
    lines = [f"<!-- alarm-ids: {ids} -->",
             f"Tirion's daily self-test ({(run or {}).get('made_utc', '?')}) found something that needs a look.", "",
             "| what | detail |", "|---|---|"]
    lines += [f"| {i} | {d.replace('|', '/')[:300]} |" for i, d in probs]
    if notes:
        lines += ["", "Known weak answers (notes, no alarm): " + "; ".join(f"{i} ({d[:80]})" for i, d in notes)]
    lines += ["", f"Answers and checks: {SITE} · this issue closes itself when a run is clean again (alarm.py)."]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="ontologybranch/competency/latest.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now")
    a = ap.parse_args()
    now = p(a.now) if a.now else datetime.now(timezone.utc)
    try:
        run = json.load(open(a.run, encoding="utf-8"))
    except (OSError, ValueError):
        run = None
    probs, notes = problems(run, now)
    if not a.dry_run:
        for n in json.loads(gh("issue", "list", "--repo", REPO, "--label", "act-identity", "--state", "open",
                               "--json", "number", ok_fail=True) or "[]"):
            probs.append((f"ACT #{n['number']}", "a report held something like an IMO or MMSI number: delete the issue's "
                                                 "earlier version (or the issue), then remove the act-identity label"))
        lp, ln = loop_problems(now, lambda *x: json.loads(gh(*x) or "[]"), fetch_json)
        probs += lp
        notes += ln
    ids = ",".join(sorted(i for i, _ in probs))
    print(f"Alarm: {len(probs)} problem(s) [{ids}], {len(notes)} note(s)", flush=True)
    if a.dry_run:
        print(body_for(probs, notes, run))
        return 0
    gh("label", "create", LABEL, "--repo", REPO, "--color", "B60205", "--force",
       "--description", "Tirion's daily self-test found a problem (alarm.py)")
    open_ = json.loads(gh("issue", "list", "--repo", REPO, "--label", LABEL, "--state", "open",
                          "--json", "number,body") or "[]")
    if probs and not open_:
        gh("issue", "create", "--repo", REPO, "--label", LABEL, "--title", f"Tirion alarm: {ids}",
           "--body", body_for(probs, notes, run))
        print("opened the alarm issue")
    elif probs:
        num, old = open_[0]["number"], MARK.search(open_[0].get("body") or "")
        if not old or old.group(1) != ids:
            gh("issue", "edit", str(num), "--repo", REPO, "--title", f"Tirion alarm: {ids}",
               "--body", body_for(probs, notes, run))
            gh("issue", "comment", str(num), "--repo", REPO, "--body",
               f"Changed in the run of {(run or {}).get('made_utc')}: now {ids or 'none'} (was {old.group(1) if old else '?'}).")
            print(f"updated alarm issue #{num}")
    elif open_:
        for o in open_:
            gh("issue", "comment", str(o["number"]), "--repo", REPO, "--body",
               f"All clear in the run of {(run or {}).get('made_utc')}.")
            gh("issue", "close", str(o["number"]), "--repo", REPO)
        print("closed the alarm issue")
    return 0


if __name__ == "__main__":
    sys.exit(main())
