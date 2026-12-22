"""
Tirion - adds an approved row to the Bosphorus ledger (ledger/tr_bosphorus.json).

Runs when a maintainer adds the label "ledger-approved" to a ledger-candidate issue (only people
with triage or write access can add labels). Reads the issue's ```json block, checks it (a known
metric, a plausible value, a date not in the future, an https link not already in the ledger with
the same figure) and adds it. The workflow then commits to main; the site redeploys and K6 uses
the new figure. A row that fails a check is not added: the issue gets a comment and the label is
removed, so it can be corrected and approved again.

Usage:  python ledger_apply.py --issue N [--body-file f.md] [--ledger ledger/tr_bosphorus.json] [--dry-run]
Standard library only (gh CLI with GH_TOKEN).
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone

REPO = os.environ.get("GITHUB_REPOSITORY", "Batimetrix/batimetrix")
BOUNDS = {"round_trip_days": (0.1, 60), "southbound_days": (0.1, 40), "northbound_days": (0.1, 40),
          "waiting_ships": (1, 500), "cost_usd_bbl": (0.01, 50), "transits_year": (1000, 100000)}
JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


def check_row(row, reports, today):
    probs = []
    if not isinstance(row, dict):
        return ["the JSON is not an object"]
    m = row.get("metric")
    if m not in BOUNDS:
        probs.append(f"metric must be one of {', '.join(BOUNDS)}")
    v = row.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        probs.append("value must be a number")
    elif m in BOUNDS and not BOUNDS[m][0] <= v <= BOUNDS[m][1]:
        probs.append(f"value {v} outside {BOUNDS[m][0]}-{BOUNDS[m][1]} for {m}")
    try:
        d = date.fromisoformat(str(row.get("date")))
        if d > today:
            probs.append("date in the future")
        if d.year < 2015:
            probs.append("date before 2015")
    except ValueError:
        probs.append("date must be YYYY-MM-DD")
    url = str(row.get("url") or "")
    if not re.match(r"^https://[^\s<>\"']+$", url):
        probs.append("url must be an https link")
    for k in ("source", "scope"):
        if len(str(row.get(k) or "")) > (80 if k == "source" else 220):
            probs.append(f"{k} too long")
    if not str(row.get("source") or "").strip():
        probs.append("source missing")
    if any(r.get("url") == url and r.get("metric") == m and r.get("value") == v and r.get("date") == row.get("date")
           for r in reports):
        probs.append("this row is already in the ledger")
    extra = set(row) - {"date", "metric", "value", "scope", "source", "url", "period", "north", "south"}
    if extra:
        probs.append(f"unknown fields: {', '.join(sorted(extra))}")
    return probs


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {r.stderr.strip()[:300]}")
    return r.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=int, default=0)
    ap.add_argument("--body-file")
    ap.add_argument("--ledger", default="ledger/tr_bosphorus.json")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    body = open(a.body_file, encoding="utf-8").read() if a.body_file else \
        json.loads(gh("issue", "view", str(a.issue), "--repo", REPO, "--json", "body"))["body"]
    with open(a.ledger, encoding="utf-8") as f:
        led = json.load(f)
    m = JSON_BLOCK.search(body or "")
    try:
        row = json.loads(m.group(1)) if m else None
    except ValueError:
        row = None
    probs = ["no ```json block with the row"] if row is None else check_row(row, led["reports"],
                                                                             datetime.now(timezone.utc).date())
    if probs:
        print("Not added:", "; ".join(probs))
        if not a.dry_run:
            gh("issue", "comment", str(a.issue), "--repo", REPO, "--body",
               "Not added to the ledger: " + "; ".join(probs) + ". Correct the JSON and add `ledger-approved` again.")
            gh("issue", "edit", str(a.issue), "--repo", REPO, "--remove-label", "ledger-approved")
        return 0
    row = {k: row[k] for k in ("date", "metric", "value", "north", "south", "period", "scope", "source", "url") if k in row}
    led["reports"].append(row)
    led["reports"].sort(key=lambda r: r["date"], reverse=True)
    with open(a.ledger, "w", encoding="utf-8") as f:
        json.dump(led, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"Added to the ledger: {row['date']} {row['metric']} = {row['value']} ({row['source']})")
    if not a.dry_run:
        gh("issue", "comment", str(a.issue), "--repo", REPO, "--body",
           f"Added to the ledger: {row['date']} {row['metric']} = {row['value']} ({row['source']}). The site picks it "
           f"up after the next deploy; K6 checks it the next day.")
        gh("issue", "close", str(a.issue), "--repo", REPO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
