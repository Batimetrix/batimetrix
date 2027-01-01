"""
Tirion - Chile: raising a port's swell threshold, proposed from the port reports and applied only after a
person approves it.

The Chile outlook calls a closure likely when the wave height off a port reaches its threshold X
(chile_forecast.py). chile_events.py sets each Camport report against the outlook issued before it. When,
at one port, the outlook said "closure likely" on many reports over separate swell periods and the port
was open nearly every time, Tirion proposes raising that port's X, on a GitHub issue. Raising X makes
Tirion less cautious there, so the bar is higher than for the ice rule, which only makes it more cautious:

  - at least NEED_REPORTS reports with the outlook at or above X, in at least NEED_PERIODS periods
    (report days more than PERIOD_GAP_D days apart), and the port open on FA_SHARE of them or more
    ("open" counts a port only limited or partly closed for another reason: it was working);
  - the step is the TARGET_Q quantile of how far the outlook went above X on those open reports, rounded up
    to 0.05 m, at most MAX_STEP and at least MIN_STEP;
  - no report in the record where the port was closed or limited by swell with the outlook less than that
    step above X: raising X must not turn a closure Tirion got right into one it would miss.

Once a raise is in force, a report closed or limited by swell with the wave height between the old and the
new threshold is a closure the raise made Tirion miss: Tirion then proposes undoing it, on a new issue.
Nothing changes before a person approves (label "proposal-approved"; ice_rules.py apply hands Chile issues
to this module). An open proposal is withdrawn when its evidence no longer holds; none is made again within
QUIET_D days of a rejection.

  python chile_rules.py propose --branch chilebranch --rules rules.json [--dry-run]
  python chile_rules.py evidence --branch chilebranch                       (print, change nothing)
Standard library only (gh CLI with GH_TOKEN; the workflow needs issues: write).
"""
import argparse
import gzip
import json
import math
import os
import re
import sys
from datetime import date, datetime, timezone

import chile_events as ce
import ice_rules as ir

NEED_REPORTS, NEED_PERIODS, PERIOD_GAP_D = 8, 2, 3
FA_SHARE, TARGET_Q = 0.80, 0.75
MIN_STEP, MAX_STEP, STEP_ROUND = 0.10, 0.50, 0.05
QUIET_D = 30
RULE, UNDO = "chile_threshold", "chile_threshold_undo"
# Tirion's Chile ports (chile_forecast.X_MY): a marker naming another port is not valid
PORTS = ("Arica", "Iquique", "Mejillones", "Puerto Angamos", "Antofagasta", "Quintero", "Ventanas",
         "Valparaiso", "San Antonio", "Lirquen", "Penco", "Coronel")
MARK = re.compile(r"<!-- tirion-proposal: (chile_threshold|chile_threshold_undo) ([A-Za-z ]{4,20}) \+(\d\.\d{2}) -->")
ATTRIBUTION = ("Port states: Camport, Situación Operativa de Puertos (facts only). Wave forecast: E.U. Copernicus "
               "Marine Service Information")


def is_chile(body):
    return bool(MARK.search(body or ""))


def parse_key(body):
    m = MARK.search(body or "")
    if not m or m.group(2) not in PORTS:
        return None
    dx = float(m.group(3))
    if m.group(1) == RULE and not (MIN_STEP <= dx <= MAX_STEP):
        return None
    return m.group(1), m.group(2), dx


# ---------- the record: every report against the outlook issued before it ----------

def _archive(path, cache):
    if path not in cache:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            cache[path] = json.load(f)
    return cache[path]


def records(branch):
    """{port: [{day, report_local, hs, x, dx, state, reason, outcome}]} over the whole Camport record."""
    path = os.path.join(branch, "events", "camport.jsonl")
    reps = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            reps = [json.loads(ln) for ln in f if ln.strip()]
    fcl, cache, out = ce.forecasts(branch), {}, {}
    for r in sorted(reps, key=lambda r: r["report_utc"]):
        when = ce._t(r["report_utc"])
        prior = [x for x in fcl if x[0] <= when]
        if not prior:
            continue
        issued, fpath = prior[-1]
        ports = {p["port"]: p for p in _archive(fpath, cache).get("ports") or []}
        for p in r["ports"]:
            for tir in p.get("tirion") or []:
                fp = ports.get(tir)
                if not fp:
                    continue
                st = [s for s in fp.get("steps") or [] if s and s[1] is not None]
                if not st:
                    continue
                near = min(st, key=lambda s: abs((ce._t(s[0]) - when).total_seconds()))
                if abs((ce._t(near[0]) - when).total_seconds()) > ce.STEP_MAX_S:
                    continue
                hs, x = float(near[1]), float(fp["x_m"])
                dx = float(((fp.get("x_rule") or {}).get("dx_m")) or 0.0)
                o = ce.outcome(p["state"], p["reason"], hs, x) or {}
                out.setdefault(tir, []).append({
                    "day": r["report_local"][:10], "report_local": r["report_local"], "issued": issued.strftime("%Y-%m-%dT%H:%MZ"),
                    "hs": round(hs, 2), "x": x, "dx": dx, "state": p["state"], "reason": p["reason"],
                    "outcome": (o.get("outcome") or "no forecast").split(" (")[0]})
    return out


def periods(days):
    """Report days -> separate periods (days more than PERIOD_GAP_D apart)."""
    out = []
    for d in sorted(set(days)):
        if out and (date.fromisoformat(d) - date.fromisoformat(out[-1][1])).days <= PERIOD_GAP_D:
            out[-1][1] = d
        else:
            out.append([d, d])
    return out


def _quantile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def raise_evidence(rows):
    """Whether the record supports raising X at one port, and by how much."""
    base = [r for r in rows if r["outcome"] in ("hit", "miss", "false alarm", "correct open")]
    said = [r for r in base if r["hs"] >= r["x"]]                       # the outlook said "closure likely"
    fa = [r for r in said if r["outcome"] == "false alarm"]
    swell = [r for r in base if r["outcome"] in ("hit", "miss")]        # closed or limited by swell
    per = periods([r["day"] for r in said])
    share = len(fa) / len(said) if said else 0.0
    q = _quantile([r["hs"] - r["x"] for r in fa], TARGET_Q)
    step = None if q is None else min(MAX_STEP, math.ceil(round(q / STEP_ROUND, 6)) * STEP_ROUND)
    blockers = [r for r in swell if step is not None and r["hs"] - r["x"] < step]
    ev = {"said_closed": len(said), "false_alarms": len(fa), "false_alarm_share": round(share, 2),
          "periods": per, "swell_closures": len(swell), "step_m": None if step is None else round(step, 2),
          "blocking_closures": [{"report": r["report_local"], "hs": r["hs"], "x": r["x"]} for r in blockers],
          "rows": said}
    ev["supported"] = (len(said) >= NEED_REPORTS and len(per) >= NEED_PERIODS and share >= FA_SHARE
                       and step is not None and step >= MIN_STEP and not blockers)
    return ev


def undo_evidence(rows, rule):
    """Reports since the raise where swell closed the port with the wave height between the old and the new X."""
    since = str(rule.get("approved_utc") or "")[:16]
    hurt = [r for r in rows if r["outcome"] == "miss" and r["dx"] > 0 and r["issued"][:16] >= since
            and r["hs"] >= r["x"] - r["dx"]]
    return {"missed_by_the_raise": hurt, "supported": bool(hurt)}


# ---------- issues ----------

def raise_body(port, ev, today):
    rows = "\n".join(f"| {r['report_local'].replace('T', ' ')} | {r['hs']:.2f} m | {r['x']:.2f} m | {r['hs'] - r['x']:+.2f} | "
                     f"{r['state']}{' · ' + r['reason'] if r['reason'] else ''} | {r['outcome']} |" for r in ev["rows"])
    per = ", ".join(f"{a}" + ("" if a == b else f"..{b}") for a, b in ev["periods"])
    step = ev["step_m"]
    return f"""**Tirion proposes a rule change. Nothing changes until a maintainer approves it.**

**Rule:** `{RULE}` at **{port}**: the swell threshold X there is raised by **{step:.2f} m** above the
calibrated value, so "closure likely" needs {step:.2f} m more wave height off the port.

**Why:** on {ev['said_closed']} Camport reports the outlook said "closure likely" at {port}, in
{len(ev['periods'])} separate periods ({per}); the port was working on {ev['false_alarms']} of them
({ev['false_alarm_share']:.0%}). The step is the {TARGET_Q:.0%} point of how far the outlook went above X on
those reports. No report in the record shows {port} closed or limited by swell with the outlook less than
{step:.2f} m above X ({ev['swell_closures']} swell closure(s) in the record), so the raise would not turn a
closure Tirion got right into a miss.

| Camport report (Chile time) | Outlook Hs | X | Above X | Port | Result |
|---|---|---|---|---|---|
{rows}

**This makes Tirion less cautious at {port}.** If, after approval, swell closes {port} with the wave height
between the old and the new X, Tirion proposes undoing the raise on a new issue.
**Checks:** C1 (the outlook uses the X it shows), C2 (the score against the port reports) and T9 (every
changed value cites a rule in force with its approval) run daily.

- To approve: add the label `{ir.APPROVED}`.
- To reject: close this issue. Tirion will not propose it again for {QUIET_D} days.
- Tirion withdraws the proposal itself if the evidence stops holding.

---
**Tirion bir kural değişikliği öneriyor; onaylanmadan hiçbir şey değişmez.** {port} için görünüm
{ev['said_closed']} Camport raporunda "kapanma olası" dedi ({len(ev['periods'])} ayrı dönem); liman bunların
{ev['false_alarms']} tanesinde çalışıyordu. Onaylanırsa {port} eşiği {step:.2f} m yükselir. Bu, Tirion'u orada
daha az temkinli yapar; sonradan dalga eski ile yeni eşik arasında limanı kapatırsa Tirion geri almayı önerir.
Onaylamak için `{ir.APPROVED}` etiketini ekleyin; reddetmek için issue'yu kapatın.

Evidence: events/camport.jsonl and forecasts/ on the chile-data branch (updated {today.isoformat()}).
{ATTRIBUTION}.
<!-- tirion-proposal: {RULE} {port} +{step:.2f} -->
"""


def undo_body(port, rule, ev, today):
    rows = "\n".join(f"| {r['report_local'].replace('T', ' ')} | {r['hs']:.2f} m | {r['x'] - r['dx']:.2f} m | {r['x']:.2f} m | "
                     f"{r['state']} · {r['reason']} |" for r in ev["missed_by_the_raise"])
    return f"""**Tirion proposes undoing a rule. Nothing changes until a maintainer approves it.**

**Rule in force:** `{RULE}` at **{port}**, +{float(rule.get('dx_m') or 0):.2f} m (issue #{rule.get('issue')}).

**Why:** since it was approved, swell closed or limited {port} with the wave height between the old and the
new threshold: Tirion said "open" because of the raise.

| Camport report (Chile time) | Outlook Hs | Old X | New X | Port |
|---|---|---|---|---|
{rows}

**What changes if approved:** the raise is removed from rules.json and {port} goes back to its calibrated X.

- To approve: add the label `{ir.APPROVED}`.
- To keep the raise: close this issue.

---
**Tirion bir kuralı geri almayı öneriyor.** Yükseltmeden sonra dalga, eski ile yeni eşik arasında {port}
limanını kapattı. Onaylanırsa eşik kalibre edilmiş değerine döner.

Evidence: events/camport.jsonl and forecasts/ on the chile-data branch (updated {today.isoformat()}).
{ATTRIBUTION}.
<!-- tirion-proposal: {UNDO} {port} +{float(rule.get('dx_m') or 0):.2f} -->
"""


def plan(recs, rules, issues, today):
    """[("create", key, body, title) | ("refresh", n, body) | ("withdraw", n, text)]"""
    active = {r.get("port"): r for r in (rules or {}).get("rules") or [] if r.get("rule") == RULE}
    by_key = {}
    for i in issues:
        k = parse_key(i.get("body"))
        if k:
            by_key.setdefault((k[0], k[1]), []).append(i)
    acts, want = [], set()

    def file(kind, port, body, title):
        key = (kind, port)
        want.add(key)
        mine = by_key.get(key, [])
        open_ = [i for i in mine if i.get("state") == "OPEN"]
        if open_:
            acts.append(("refresh", open_[0]["number"], body))
            return
        if any(i.get("closedAt") and (today - date.fromisoformat(i["closedAt"][:10])).days < QUIET_D for i in mine):
            return
        acts.append(("create", key, body, title))

    for port in PORTS:
        rows = recs.get(port) or []
        if port in active:
            ev = undo_evidence(rows, active[port])
            if ev["supported"]:
                file(UNDO, port, undo_body(port, active[port], ev, today),
                     f"Proposal: undo the raised swell threshold at {port} (Chile)")
            continue
        ev = raise_evidence(rows)
        if ev["supported"]:
            file(RULE, port, raise_body(port, ev, today),
                 f"Proposal: raise the swell threshold at {port} by {ev['step_m']:.2f} m (Chile)")
    for key, mine in by_key.items():
        for i in mine:
            if i.get("state") == "OPEN" and key not in want:
                acts.append(("withdraw", i["number"],
                             f"Withdrawn by Tirion on {today.isoformat()}: the evidence no longer holds "
                             f"(see chile_rules.py). Nothing was changed. / Kanıt artık yeterli olmadığı için Tirion "
                             "öneriyi geri çekti; hiçbir şey değişmedi."))
    return acts


# ---------- applying an approved proposal (called by ice_rules.py apply) ----------

def check_issue(issue, rules):
    probs = []
    labels = {x.get("name") for x in issue.get("labels") or []}
    if ir.LABEL not in labels or ir.APPROVED not in labels:
        probs.append(f"the issue needs both labels {ir.LABEL} and {ir.APPROVED}")
    if issue.get("state") != "OPEN":
        probs.append("the issue is not open")
    author = ((issue.get("author") or {}).get("login") or "")
    if author not in ir.BOTS:
        probs.append(f"the proposal was not opened by Tirion (author {author or 'unknown'})")
    key = parse_key(issue.get("body"))
    if not key:
        probs.append("no valid Chile proposal marker (a known rule, a Tirion port and a step of 0.10-0.50 m)")
        return probs, None
    kind, port, dx = key
    active = {r.get("port"): r for r in (rules or {}).get("rules") or [] if r.get("rule") == RULE}
    if kind == RULE and port in active:
        probs.append("a raise is already in force at this port")
    if kind == UNDO and port not in active:
        probs.append("no raise is in force at this port")
    if kind == UNDO and port in active and abs(float(active[port].get("dx_m") or 0) - dx) > 1e-6:
        probs.append("the raise in force is not the one this proposal would undo")
    rec = {"id": f"{RULE}:{port}", "rule": RULE, "port": port, "dx_m": dx, "issue": issue.get("number"),
           "proposed_utc": issue.get("createdAt"), "evidence": issue.get("url")}
    return probs, (kind, rec)


def apply_change(rules, kind, rec, sender, now):
    rules = dict(rules or {})
    rules["schema"] = ir.RULES_SCHEMA
    rules["note"] = ("Rules that change a decision. Each was proposed by Tirion from evidence and approved by a "
                     "maintainer on its GitHub issue (ice_rules.py, chile_rules.py). The site applies ice_chart_floor "
                     "only while the ice chart is fresh (3 days) and in season; chile_threshold raises a Chile port's "
                     "swell threshold by dx_m.")
    keep = [r for r in rules.get("rules") or [] if r.get("id") != rec["id"]]
    if kind == RULE:
        keep.append(dict(rec, approved_by=sender, approved_utc=ir.iso(now)))
    rules["rules"] = sorted(keep, key=lambda r: r["id"])
    return rules


def apply_issue(issue, rules_path, sender, dry=False):
    """Returns an exit code. ice_rules.py has checked SENDER and fetched the issue."""
    rules = ir.load(rules_path, {"schema": ir.RULES_SCHEMA, "rules": []})
    probs, got = check_issue(issue, rules)
    n = str(issue.get("number"))
    if probs == ["a raise is already in force at this port"]:
        print("already in force; nothing to do")
        if not dry:
            ir.gh("issue", "close", n, "--repo", ir.REPO, "--reason", "completed", "--comment",
                  "A raise is already in force at this port (rules.json); nothing changed.")
        return 0
    if probs:
        msg = "Not applied: " + "; ".join(probs) + "."
        print(msg)
        if not dry:
            ir.gh("issue", "comment", n, "--repo", ir.REPO, "--body", msg)
            ir.gh("issue", "edit", n, "--repo", ir.REPO, "--remove-label", ir.APPROVED)
        return 1
    kind, rec = got
    new = apply_change(rules, kind, rec, sender, ir.utcnow())
    if dry:
        print(json.dumps(new, indent=1, ensure_ascii=False))
        return 0
    ir.save(rules_path, new)
    what = (f"`{rec['id']}` (+{rec['dx_m']:.2f} m) is now in rules.json on main. The Chile outlook uses it from its "
            "next run" if kind == RULE else f"`{rec['id']}` was removed from rules.json on main; the port is back to "
            "its calibrated threshold from the next outlook run")
    ir.gh("issue", "close", n, "--repo", ir.REPO, "--reason", "completed", "--comment",
          f"Approved by @{sender} and applied: {what}. C1, C2 and T9 check it daily. / Onaylandı ve uygulandı.")
    print(f"applied {kind} {rec['port']} from issue #{n}, approved by {sender}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Chile threshold proposals.")
    ap.add_argument("cmd", choices=("propose", "evidence"))
    ap.add_argument("--branch", default="chilebranch")
    ap.add_argument("--rules", default="rules.json")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    today = ir.utcnow().date()
    recs = records(a.branch)
    rules = ir.load(a.rules, {})
    active = {r.get("port") for r in rules.get("rules") or [] if r.get("rule") == RULE}
    print(f"Chile threshold evidence ({sum(len(v) for v in recs.values())} port reports):")
    for port in PORTS:
        rows = recs.get(port) or []
        if not rows:
            continue
        if port in active:
            print(f"  {port}: raise in force; missed by it: {len(undo_evidence(rows, next(r for r in rules['rules'] if r.get('port') == port))['missed_by_the_raise'])}")
            continue
        ev = raise_evidence(rows)
        print(f"  {port}: said closed {ev['said_closed']}/{NEED_REPORTS}, periods {len(ev['periods'])}/{NEED_PERIODS}, "
              f"open {ev['false_alarm_share']:.0%} (need {FA_SHARE:.0%}), step {ev['step_m']}, "
              f"blocking closures {len(ev['blocking_closures'])}" + (" -> proposal" if ev["supported"] else ""))
    if a.cmd == "evidence":
        return 0
    if not a.dry_run:
        ir.ensure_labels()
    issues = [] if a.dry_run and not os.environ.get("GH_TOKEN") else [
        i for i in ir.list_proposals() if is_chile(i.get("body"))]
    acts = plan(recs, rules, issues, today)
    print(f"Chile rule proposals: {len(acts)} action(s)" + (" (dry run)" if a.dry_run else ""))
    ir.run_plan(acts, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
