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
    issue's earlier version visible until a maintainer deletes it.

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
