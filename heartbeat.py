"""
Batimetrix - heartbeat: starts scheduled workflows that GitHub's scheduler skipped.

GitHub runs cron schedules on a best-effort basis, and in this repository it dropped many:
the hourly Baltic sampler ran 3 times in 16 hours and the daily Black Sea refresh did not
run on 19 Dec 2026. Every workflow ends with this script. For each workflow below it finds
the latest slot that has passed; if no run of that workflow succeeded since that slot and
none is queued or running, it starts one (workflow_dispatch). A run that failed or was
cancelled is retried once (MAX_TRIES runs per slot), so a broken workflow is not restarted
over and over, and a workflow is only started for a slot it missed: no endless chain.

Uses the GitHub CLI with the job token (the workflow needs permissions: actions: write).
Usage:  python heartbeat.py [--dry-run]
Standard library only.
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

REPO = os.environ.get("GITHUB_REPOSITORY", "Batimetrix/batimetrix")
# workflow file -> slots (UTC): ("daily", "HH:MM"), ("weekly", weekday 0=Mon, "HH:MM"),
# ("every", minutes) = at least one run in that many minutes
SLOTS = {
    "refresh_forecast.yml": [("daily", "04:43")],
    "baltic_forecast.yml": [("daily", "05:41"), ("daily", "17:41")],
    "baltic_validate.yml": [("weekly", 0, "06:17")],
    "dk_waits.yml": [("weekly", 2, "03:29")],
    "baltic_ais.yml": [("every", 180)],
    "chile_forecast.yml": [("daily", "10:37"), ("daily", "22:37")],
    "chile_events.yml": [("daily", "18:47"), ("daily", "23:47")],
    "latam_data.yml": [("daily", "15:23")],
    "oceania_data.yml": [("daily", "09:13"), ("daily", "21:13")],
    "ensemble_decisions.yml": [("daily", "11:07"), ("daily", "23:07")],
    "ontology_check.yml": [("daily", "13:47")],
    "seal.yml": [("every", 420)],
    "sat_truth.yml": [("every", 420)],
    "calibrate.yml": [("daily", "14:23")],
    "ledger_discovery.yml": [("daily", "06:31")],
}
GRACE_MIN = 20          # give GitHub's own scheduler this long before starting a missed run
MAX_TRIES = 2           # runs per slot, counting failed and cancelled ones
BUSY = {"queued", "in_progress", "waiting", "requested", "pending"}


def _at(day, hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return day.replace(hour=h, minute=m, second=0, microsecond=0)


def last_slot(rules, now):
    """The latest slot time <= now over all rules of one workflow."""
    cands = []
    for r in rules:
        if r[0] == "daily":
            cands += [t for t in (_at(now - timedelta(days=b), r[1]) for b in (0, 1)) if t <= now]
        elif r[0] == "weekly":
            for b in range(8):
                d = now - timedelta(days=b)
                if d.weekday() == r[1] and _at(d, r[2]) <= now:
                    cands.append(_at(d, r[2]))
                    break
        elif r[0] == "every":
            cands.append(now - timedelta(minutes=r[1]))
    return max(cands)


def gh(args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True, timeout=60).stdout


def list_runs(wf):
    out = gh(["run", "list", "-R", REPO, "--workflow", wf, "--limit", "20",
              "--json", "databaseId,status,conclusion,createdAt,event"])
    return json.loads(out or "[]")


def start(wf):
    gh(["workflow", "run", wf, "-R", REPO, "--ref", "main"])


def _t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def decide(wf, rules, runs, now, me, my_status=""):
    """'start', or a reason not to. my_status: how the calling run ended (job.status)."""
    slot = last_slot(rules, now)
    if rules[0][0] != "every" and now - slot < timedelta(minutes=GRACE_MIN):
        return f"slot {slot:%m-%d %H:%M} is too recent (GitHub may still start it)"
    others = [r for r in runs if str(r.get("databaseId")) != str(me)]
    if any(r.get("status") in BUSY for r in others):
        return "a run is already queued or running"
    since = []
    for r in runs:
        if r.get("createdAt") and _t(r["createdAt"]) >= slot:
            ok = (my_status.lower() == "success") if str(r.get("databaseId")) == str(me) and my_status \
                else r.get("conclusion") == "success"
            since.append(ok)
    if any(since):
        return f"ok, ran since its slot {slot:%m-%d %H:%M}"
    if len(since) >= MAX_TRIES:
        return f"failed {len(since)} times since its slot {slot:%m-%d %H:%M}: not retrying, needs a look"
    return "start"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    me = os.environ.get("GITHUB_RUN_ID", "")
    my_status = os.environ.get("JOB_STATUS", "")
    for wf, rules in SLOTS.items():
        try:
            runs = list_runs(wf)
        except Exception as e:  # noqa: never fail the calling workflow
            print(f"heartbeat {wf}: cannot list runs ({str(e)[:120]})")
            continue
        why = decide(wf, rules, runs, now, me, my_status)
        if why != "start":
            print(f"heartbeat {wf}: {why}")
            continue
        print(f"heartbeat {wf}: missed its slot -> starting a run" + (" (dry run)" if a.dry_run else ""))
        if not a.dry_run:
            try:
                start(wf)
            except Exception as e:  # noqa
                print(f"heartbeat {wf}: could not start ({str(e)[:120]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
