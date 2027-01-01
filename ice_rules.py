"""
Tirion - rules that change a decision: proposed by Tirion from evidence, applied only after a person
approves them.

The first rule is ice_chart_floor. The Baltic routes are flagged "sea ice" when the Copernicus Baltic
model shows more than 15 % ice on them. At a winter port where the observed ice chart (FMI and SMHI,
baltic_ice.py) shows far more ice than the model, day after day, the model lets routes through that
are in ice. Tirion then proposes that, at that port's approach, the ice used in its decisions be at
least the chart's. A maintainer reads the evidence on the GitHub issue and approves it by adding the
label "proposal-approved" (only people with triage or write access can add labels), or rejects it by
closing the issue. Nothing changes before that.

  log      add the newest chart day to winter/charts_log.json (chart and model concentration per port);
           when the log is short, fill it from the branch's git history through the GitHub API
  propose  open a proposal issue (label "tirion-proposal") when on at least NEED of the last WINDOW
           chart days the model shows GAP_PP points or more less ice than the chart; refresh its evidence
           while it is open; withdraw it when the gap is gone; never propose again within QUIET_D days of
           a rejection, nor a rule already in force
  apply    run by proposal_approve.yml on the label: checks that the issue was opened by Tirion, is
           open and names a known rule and a Finnish or Swedish port, then writes rules.json (the
           workflow commits it to main and the site redeploys) and closes the issue with a note.
           A Chile threshold proposal (chile_rules.py) is handed to chile_rules.apply_issue.

The issue text is never executed: only a fixed marker is read from it with a strict pattern.
The site applies a rule only while the chart is fresh (3 days) and in season; competency.py
checks that every changed value cites a rule in force (B4, T9).

Usage:
  python ice_rules.py log --winter aisbranch/winter
  python ice_rules.py propose --winter aisbranch/winter --rules rules.json [--dry-run]
  python ice_rules.py apply --issue N --rules rules.json            (SENDER = who added the label)
Standard library only (gh CLI with GH_TOKEN; the workflows need issues: write).
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone

REPO = os.environ.get("GITHUB_REPOSITORY", "Batimetrix/batimetrix")
BRANCH = "ais-baltic"
CHARTS_PATH = "winter/charts.json"
LOG_SCHEMA = "tirion.ice-charts-log/1"
RULES_SCHEMA = "tirion.rules/1"
LABEL, APPROVED = "tirion-proposal", "proposal-approved"
RULE_IDS = {"ice_chart_floor"}
WINDOW, NEED, GAP_PP = 7, 5, 25.0     # 5 of the last 7 chart days with the model 25 points or more under the chart
MAX_AGE_D = 10                         # the newest of those days must be this recent
WITHDRAW_BELOW = 3                     # an open proposal is withdrawn when fewer than 3 of 7 days still show the gap
QUIET_D = 30                           # no new proposal for the same port within 30 days of a rejection
LOG_KEEP_D = 120
BACKFILL_D = 30
MARK = re.compile(r"<!-- tirion-proposal: ([a-z_]{3,40}) ([A-Z0-9]{5}) -->")
PORT_MARK = re.compile(r"<!-- tirion-port: ([A-Za-zÅÄÖåäö .'-]{2,40}) -->")
LOCODE = re.compile(r"^(FI|SE)[A-Z0-9]{3}$")
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
BOTS = {"github-actions", "github-actions[bot]", "app/github-actions"}
ATTRIBUTION = ("E.U. Copernicus Marine Service Information: Baltic Sea ice charts by the Finnish Meteorological "
               "Institute (FMI) and the Swedish Meteorological and Hydrological Institute (SMHI); "
               "Copernicus Marine Baltic Sea physics model")


def utcnow():
    return datetime.now(timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def gh(*args, input_text=None):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, input=input_text)
    if r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])}: {r.stderr.strip()[:300]}")
    return r.stdout


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, obj, compact=False):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1, allow_nan=False)
        f.write("\n")
    os.replace(tmp, path)


# ---------- the log ----------

def chart_day(charts):
    """(day, {locode: [chart %, model %]}, {locode: name}) of one charts.json, or None outside the season."""
    if not isinstance(charts, dict) or not charts.get("in_season") or not charts.get("chart_time"):
        return None
    day = str(charts["chart_time"])[:10]
    vals, names = {}, {}
    for p in charts.get("ports") or []:
        lc = p.get("locode")
        if not lc or not LOCODE.match(lc):
            continue
        c, m = p.get("conc_mean"), p.get("model_conc_mean")
        vals[lc] = [None if c is None else round(float(c), 1), None if m is None else round(float(m), 1)]
        names[lc] = p.get("name") or lc
    return day, vals, names


def update_log(log, charts):
    """Adds (or replaces with a newer run's) one chart day. Returns the day, or None."""
    got = chart_day(charts)
    if not got:
        return None
    day, vals, names = got
    log.setdefault("schema", LOG_SCHEMA)
    log.setdefault("days", {})[day] = vals
    log.setdefault("names", {}).update(names)
    keep_from = (date.fromisoformat(max(log["days"])) - timedelta(days=LOG_KEEP_D)).isoformat()
    log["days"] = {d: v for d, v in sorted(log["days"].items()) if d >= keep_from}
    log["attribution"] = ATTRIBUTION
    log["note"] = "per chart day and port: [ice chart concentration %, model concentration %] within the chart radius"
    return day


def backfill(log, since_days=BACKFILL_D, api=None):
    """Fills the log from earlier versions of charts.json on the data branch (GitHub API). Oldest first,
    so for a chart day the newest run's values stay. Returns the number of versions read."""
    api = api or (lambda path: json.loads(gh("api", path)))
    since = iso(utcnow() - timedelta(days=since_days))
    commits = api(f"repos/{REPO}/commits?sha={BRANCH}&path={CHARTS_PATH}&since={since}&per_page=100")
    n = 0
    for c in reversed(commits or []):
        sha = c.get("sha")
        if not sha or not re.fullmatch(r"[0-9a-f]{40}", sha):
            continue
        try:
            body = api(f"repos/{REPO}/contents/{CHARTS_PATH}?ref={sha}")
            charts = json.loads(base64.b64decode(body.get("content") or "").decode("utf-8"))
        except (RuntimeError, ValueError, AttributeError):
            continue
        if update_log(log, charts):
            n += 1
    return n


# ---------- evidence ----------

def evidence(log, locode, today):
    """The last WINDOW chart days with both values for a port: [(day, chart, model, model - chart)], and
    how many of them have the model GAP_PP points or more under the chart."""
    rows = []
    for d in sorted((log.get("days") or {}), reverse=True):
        v = (log["days"][d] or {}).get(locode)
        if v and v[0] is not None and v[1] is not None:
            rows.append((d, v[0], v[1], round(v[1] - v[0], 1)))
        if len(rows) == WINDOW:
            break
    fresh = bool(rows) and (today - date.fromisoformat(rows[0][0])).days <= MAX_AGE_D
    under = sum(1 for r in rows if r[3] <= -GAP_PP)
    return {"rows": rows, "under": under, "fresh": fresh,
            "supported": fresh and len(rows) == WINDOW and under >= NEED}


def candidates(log, today):
    newest = max(log.get("days") or {"": 0})
    return [lc for lc in sorted((log.get("days") or {}).get(newest) or {})
            if evidence(log, lc, today)["supported"]]


# ---------- proposals ----------

def issue_body(locode, name, ev, today):
    rows = "\n".join(f"| {d} | {c:.1f} % | {m:.1f} % | {g:+.1f} |" for d, c, m, g in ev["rows"])
    mean_gap = sum(r[3] for r in ev["rows"]) / len(ev["rows"])
    return f"""**Tirion proposes a rule change. Nothing changes until a maintainer approves it.**

**Rule:** `ice_chart_floor` at **{name} ({locode})**: at this port's approach, the ice used in Tirion's
decisions is at least the observed ice chart's, while the chart is fresh (3 days) and in season.

**Why:** on {ev['under']} of the last {len(ev['rows'])} chart days the Baltic model showed {GAP_PP:.0f} points or more
less ice than the FMI/SMHI ice chart within the chart radius (mean difference {mean_gap:+.1f} points).
Routes are flagged "sea ice" above 15 %, so the model can let routes through that are in ice.

| Chart day | Ice chart | Model | Model minus chart |
|---|---|---|---|
{rows}

**What changes if approved:** routes from or to {locode} are flagged "sea ice" when the chart there is
above 15 %, and /ice says that the chart is used for decisions at {name}. The model stays everywhere else,
and the official icebreaker assistance restrictions are not touched.
**Checks:** B4 (every "sea ice" flag matches the ice used) and T9 (every changed value cites a rule in
force with its approval) run daily.

- To approve: add the label `{APPROVED}`.
- To reject: close this issue. Tirion will not propose it again for {QUIET_D} days.
- Tirion withdraws the proposal itself if the gap goes away.

---
**Tirion bir kural değişikliği öneriyor; onaylanmadan hiçbir şey değişmez.** {name} yaklaşımında son
{len(ev['rows'])} harita gününün {ev['under']} tanesinde model, buz haritasından en az {GAP_PP:.0f} puan az buz gösterdi.
Onaylanırsa bu limanda kararlarda kullanılan buz en az haritanınki olur. Onaylamak için `{APPROVED}`
etiketini ekleyin; reddetmek için issue'yu kapatın.

Evidence: winter/charts_log.json on the {BRANCH} branch (updated {today.isoformat()}).
{ATTRIBUTION}.
<!-- tirion-proposal: ice_chart_floor {locode} -->
<!-- tirion-port: {name} -->
"""


def parse_key(body):
    m = MARK.search(body or "")
    if not m or m.group(1) not in RULE_IDS or not LOCODE.match(m.group(2)):
        return None
    return m.group(1), m.group(2)


def list_proposals():
    out = gh("issue", "list", "--repo", REPO, "--label", LABEL, "--state", "all", "--limit", "200",
             "--json", "number,state,body,closedAt,stateReason,labels")
    return json.loads(out or "[]")


def plan(log, rules, issues, today):
    """What to do: [("create", key, body, title) | ("refresh", n, body) | ("withdraw", n, text)]."""
    active = {(r.get("rule"), r.get("locode")) for r in (rules or {}).get("rules") or []}
    by_key = {}
    for i in issues:
        k = parse_key(i.get("body"))
        if k:
            by_key.setdefault(k, []).append(i)
    names = log.get("names") or {}
    acts = []
    for lc in candidates(log, today):
        key = ("ice_chart_floor", lc)
        if key in active:
            continue
        ev = evidence(log, lc, today)
        body = issue_body(lc, names.get(lc, lc), ev, today)
        mine = by_key.get(key, [])
        open_ = [i for i in mine if i.get("state") == "OPEN"]
        if open_:
            acts.append(("refresh", open_[0]["number"], body))
            continue
        recent = [i for i in mine if i.get("closedAt") and
                  (today - date.fromisoformat(i["closedAt"][:10])).days < QUIET_D]
        if recent:
            continue
        acts.append(("create", key, body,
                     f"Proposal: use the observed ice chart as the floor for ice at {names.get(lc, lc)} ({lc})"))
    for key, mine in by_key.items():
        for i in mine:
            if i.get("state") != "OPEN" or key in active:
                continue
            ev = evidence(log, key[1], today)
            if not ev["fresh"] or ev["under"] < WITHDRAW_BELOW:
                acts.append(("withdraw", i["number"],
                             f"Withdrawn by Tirion on {today.isoformat()}: the gap is gone ({ev['under']} of the last "
                             f"{len(ev['rows'])} chart days still show it; fewer than {WITHDRAW_BELOW}), or there is no "
                             "fresh chart. Nothing was changed. / Fark kalmadığı için Tirion öneriyi geri çekti; hiçbir şey değişmedi."))
    return acts


def ensure_labels():
    gh("label", "create", LABEL, "--repo", REPO, "--color", "5319E7", "--force",
       "--description", "A rule change Tirion proposes from evidence; nothing changes before approval")
    gh("label", "create", APPROVED, "--repo", REPO, "--color", "0E8A16", "--force",
       "--description", "A maintainer approved this Tirion proposal; proposal_approve.yml applies it")


def run_plan(acts, dry=False):
    for a in acts:
        print(f"  {a[0]} {a[1]}", flush=True)
        if dry:
            continue
        if a[0] == "create":
            gh("issue", "create", "--repo", REPO, "--title", a[3], "--label", LABEL, "--body-file", "-", input_text=a[2])
        elif a[0] == "refresh":
            gh("issue", "edit", str(a[1]), "--repo", REPO, "--body-file", "-", input_text=a[2])
        elif a[0] == "withdraw":
            gh("issue", "close", str(a[1]), "--repo", REPO, "--reason", "not planned", "--comment", a[2])


# ---------- applying an approved proposal ----------

def check_issue(issue, rules):
    """Problems that stop an approval, and the rule record it would add."""
    probs = []
    labels = {x.get("name") for x in issue.get("labels") or []}
    if LABEL not in labels or APPROVED not in labels:
        probs.append(f"the issue needs both labels {LABEL} and {APPROVED}")
    if issue.get("state") != "OPEN":
        probs.append("the issue is not open")
    author = ((issue.get("author") or {}).get("login") or "")
    if author not in BOTS:
        probs.append(f"the proposal was not opened by Tirion (author {author or 'unknown'})")
    key = parse_key(issue.get("body"))
    if not key:
        probs.append("no valid proposal marker (a known rule and a Finnish or Swedish port)")
    pm = PORT_MARK.search(issue.get("body") or "")
    active = {(r.get("rule"), r.get("locode")) for r in (rules or {}).get("rules") or []}
    if key and key in active:
        probs.append("this rule is already in force")
    rec = None
    if key:
        rec = {"id": f"{key[0]}:{key[1]}", "rule": key[0], "locode": key[1], "port": pm.group(1).strip() if pm else key[1],
               "issue": issue.get("number"), "proposed_utc": issue.get("createdAt"), "evidence": issue.get("url")}
    return probs, rec


def apply_rule(rules, rec, sender, now):
    rules = dict(rules or {})
    rules["schema"] = RULES_SCHEMA
    rules["note"] = ("Rules that change a decision. Each was proposed by Tirion from evidence and approved by a "
                     "maintainer on its GitHub issue (ice_rules.py). The site applies ice_chart_floor only while the "
                     "ice chart is fresh (3 days) and in season.")
    rec = dict(rec, approved_by=sender, approved_utc=iso(now))
    rules["rules"] = sorted([r for r in rules.get("rules") or [] if r.get("id") != rec["id"]] + [rec],
                            key=lambda r: r["id"])
    return rules


def main():
    ap = argparse.ArgumentParser(description="Tirion rule proposals and approvals.")
    ap.add_argument("cmd", choices=("log", "propose", "apply"))
    ap.add_argument("--winter", default="aisbranch/winter")
    ap.add_argument("--rules", default="rules.json")
    ap.add_argument("--issue", type=int)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    today = utcnow().date()
    log_path = os.path.join(a.winter, "charts_log.json")
    if a.cmd == "log":
        log = load(log_path, {})
        if len(log.get("days") or {}) < WINDOW and os.environ.get("GH_TOKEN"):
            try:
                print(f"  backfill: {backfill(log)} earlier chart versions read", flush=True)
            except RuntimeError as e:
                print(f"  backfill failed: {e}", flush=True)
        day = update_log(log, load(os.path.join(a.winter, "charts.json"), {}))
        if log.get("days"):
            save(log_path, log, compact=True)
        print(f"Ice chart log: {len(log.get('days') or {})} chart days; newest {max(log.get('days') or {'-': 0})}"
              + ("" if day else " (no chart in season this run)"))
        for lc in sorted(((log.get("days") or {}).get(max(log.get("days") or {"": 0})) or {})):
            ev = evidence(log, lc, today)
            if ev["under"]:
                print(f"  {lc} {log['names'].get(lc, '')}: model {GAP_PP:.0f}+ points under the chart on "
                      f"{ev['under']} of {len(ev['rows'])} days" + (" -> proposal" if ev["supported"] else ""))
        return 0
    if a.cmd == "propose":
        log, rules = load(log_path, {}), load(a.rules, {})
        if not log.get("days"):
            print("no ice chart log yet")
            return 0
        if not a.dry_run:
            ensure_labels()
        acts = plan(log, rules, [] if a.dry_run and not os.environ.get("GH_TOKEN") else list_proposals(), today)
        print(f"Rule proposals: {len(acts)} action(s)" + (" (dry run)" if a.dry_run else ""))
        run_plan(acts, a.dry_run)
        return 0
    # apply
    if not a.issue:
        sys.exit("--issue is needed")
    sender = os.environ.get("SENDER", "")
    if not LOGIN.match(sender):
        sys.exit("SENDER must be the GitHub login that added the label")
    issue = json.loads(gh("issue", "view", str(a.issue), "--repo", REPO, "--json",
                          "number,state,body,labels,author,createdAt,url"))
    import chile_rules                                  # Chile threshold proposals are checked and applied there
    if chile_rules.is_chile(issue.get("body")):
        return chile_rules.apply_issue(issue, a.rules, sender, a.dry_run)
    rules = load(a.rules, {"schema": RULES_SCHEMA, "rules": []})
    probs, rec = check_issue(issue, rules)
    if probs == ["this rule is already in force"]:     # labelled twice: nothing to do, not an error
        print("already in force; nothing to do")
        if not a.dry_run:
            gh("issue", "close", str(a.issue), "--repo", REPO, "--reason", "completed", "--comment",
               "This rule is already in force (rules.json); nothing changed.")
        return 0
    if probs:
        msg = "Not applied: " + "; ".join(probs) + "."
        print(msg)
        if not a.dry_run:
            gh("issue", "comment", str(a.issue), "--repo", REPO, "--body", msg)
            gh("issue", "edit", str(a.issue), "--repo", REPO, "--remove-label", APPROVED)
        return 1
    new = apply_rule(rules, rec, sender, utcnow())
    if a.dry_run:
        print(json.dumps(new, indent=1, ensure_ascii=False))
        return 0
    save(a.rules, new)
    gh("issue", "close", str(a.issue), "--repo", REPO, "--reason", "completed", "--comment",
       f"Approved by @{sender} and applied: `{rec['id']}` is now in rules.json on main. The site uses it after "
       "the redeploy, only while the ice chart is fresh and in season; B4 and T9 check it daily. "
       "To undo it, remove the entry from rules.json. / Onaylandı ve uygulandı.")
    print(f"applied {rec['id']} from issue #{a.issue}, approved by {sender}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
