"""
Tirion - discovery loop: finds news that may report a new Bosphorus delay and proposes it for
the ledger (ledger/tr_bosphorus.json), so the queue figure does not wait for someone to search.

Daily, it asks the GDELT DOC 2.0 API (public, no key) for recent articles about tanker delays in
the Turkish Straits. Only the list is read: title, link, date and domain; article pages are not
fetched or copied. For each new article whose title is about the straits it opens a GitHub issue
("ledger-candidate") with the facts and a prefilled JSON row (numbers taken from the title, if
any). A maintainer reads the article, corrects the row to what it states and adds the label
"ledger-approved"; ledger_apply.py then adds the row. Nothing reaches the ledger unapproved.
Links already in the ledger or already proposed are skipped (discovery/seen.json on act-data).
Every try is written there too (checked_utc, last_ok_utc, last_error): GDELT often answers 429 to
shared runner IPs, so it is tried four times, and alarm.py speaks up after 7 days without an answer.

Usage:  python ledger_discovery.py --state actbranch [--fixture gdelt.json] [--dry-run]
Standard library only (gh CLI with GH_TOKEN to open issues).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("GITHUB_REPOSITORY", "Batimetrix/batimetrix")
API = "https://api.gdeltproject.org/api/v2/doc/doc"
QUERY = '("turkish straits" OR bosphorus) (tanker OR tankers) (delay OR delays OR waiting OR queue)'
TOPIC = re.compile(r"bosphorus|bosporus|turkish strait|istanbul strait|bo[gğ]az", re.I)
DAYS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)?\s*(?:\d+(?:\.\d+)?\s*)?-?\s*days?\b", re.I)
SHIPS = re.compile(r"(\d+)\s+(?:oil\s+|crude\s+)?(?:tankers|ships|vessels)\b", re.I)
MAX_NEW = 3


RETRY_WAITS = (10, 30, 60)   # seconds; GDELT asks for one request every 5 s and often answers 429 at first


def fetch(timespan="14d", maxrecords=75, sleep=time.sleep, opener=urllib.request.urlopen):
    """GDELT's article list. GDELT limits requests per IP (429, "one every 5 seconds"), and runners share
    IPs, so a 429, a 5xx, a network error or a non-JSON answer is tried again after 10, 30 and 60 s
    (or after Retry-After, at most 120 s). Returns (articles, tries)."""
    q = urllib.parse.urlencode({"query": QUERY, "mode": "ArtList", "format": "json", "maxrecords": maxrecords,
                                "timespan": timespan, "sort": "DateDesc"})
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": "Batimetrix/tirion-ledger-discovery"})
    last, extra = None, 0
    for i, wait in enumerate((0,) + RETRY_WAITS):
        if wait:
            wait = max(wait, extra)
            print(f"  GDELT: {last}; trying again in {wait} s", flush=True)
            sleep(wait)
        try:
            with opener(req, timeout=60) as r:
                txt = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code != 429 and e.code < 500:
                raise RuntimeError(f"GDELT answered {last}")
            ra = str((e.headers or {}).get("Retry-After") or "")
            extra = min(int(ra), 120) if ra.isdigit() else 0
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last, extra = f"{type(e).__name__}: {e}"[:120], 0
            continue
        try:
            return json.loads(txt).get("articles") or [], i + 1
        except ValueError:
            last, extra = f"not JSON: {txt[:80]!r}", 0
    raise RuntimeError(f"GDELT did not answer after {len(RETRY_WAITS) + 1} tries ({last})")


def seen_date(s):
    try:
        return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def guess(title, date, domain, url):
    """A starting row for the maintainer: numbers from the title only, flagged as a guess."""
    t = title or ""
    d = DAYS.search(t)
    s = SHIPS.search(t)
    if d:
        metric = ("southbound_days" if re.search(r"southbound", t, re.I) else
                  "northbound_days" if re.search(r"northbound", t, re.I) else "round_trip_days")
        value = float(d.group(1))
    elif s:
        metric, value = "waiting_ships", int(s.group(1))
    else:
        metric, value = "round_trip_days", None
    return {"date": date, "metric": metric, "value": value if value is None or value != int(value) else int(value),
            "scope": "", "source": domain, "url": url}


def ledger_urls():
    with open(os.path.join(HERE, "ledger", "tr_bosphorus.json"), encoding="utf-8") as f:
        return {r["url"] for r in json.load(f)["reports"]}


def issue_body(a, row):
    nums = ", ".join(m.group(0) for m in list(DAYS.finditer(a.get("title") or "")) + list(SHIPS.finditer(a.get("title") or ""))) or "none"
    return "\n".join([
        "An article that may report a delay in the Turkish Straits (found by ledger_discovery.py through GDELT).",
        "",
        "Read it. If it states a delay figure, correct the JSON below to exactly what it states (facts only: date, "
        "metric, value, a short scope in your own words, source, link), then add the label `ledger-approved`. "
        "If it does not, close the issue.",
        "",
        f"- Link: {a.get('url')}",
        f"- Site: {a.get('domain')} ({a.get('sourcecountry') or '?'}, {a.get('language') or '?'})",
        f"- Seen by GDELT: {row['date']}",
        f"- Numbers in the headline: {nums}",
        "",
        "Allowed metrics: `round_trip_days` (excess delay for a Black Sea - Mediterranean round trip), "
        "`southbound_days`, `northbound_days`, `waiting_ships`, `cost_usd_bbl`. An average over a period also "
        "gets `\"period\": \"2026-12\"` (it is then shown, not used for the queue).",
        "",
        "```json",
        json.dumps(row, ensure_ascii=False, indent=1),
        "```",
    ])


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {r.stderr.strip()[:300]}")
    return r.stdout


def save(path, seen, checked, last_ok, error, tries=None, first=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    keep = dict(sorted(seen.items(), key=lambda kv: kv[1])[-2000:])
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"note": "links already looked at by ledger_discovery.py (GDELT list only)",
                   "first_checked_utc": first or checked, "checked_utc": checked, "last_ok_utc": last_ok,
                   "last_error": error, "tries": tries,
                   "seen": keep}, f, indent=0)
    return keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default="actbranch")
    ap.add_argument("--fixture")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    path = os.path.join(a.state, "discovery", "seen.json")
    seen, state = {}, {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
            seen = state.get("seen") or {}
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        if a.fixture:
            arts, tries = json.load(open(a.fixture, encoding="utf-8"))["articles"], 1
        else:
            arts, tries = fetch()
    except Exception as e:  # noqa
        # The attempt is still written down: alarm.py raises the alarm when GDELT has not answered for 7 days.
        print(f"::warning::discovery: {type(e).__name__}: {e}", flush=True)
        save(path, seen, checked=stamp, last_ok=state.get("last_ok_utc"), error=f"{type(e).__name__}: {e}"[:200],
             first=state.get("first_checked_utc"))
        return 0
    known = ledger_urls() | set(seen)
    fresh = [x for x in arts if x.get("url") and x["url"] not in known]
    cands = [x for x in fresh if TOPIC.search(x.get("title") or "")]
    print(f"Discovery: {len(arts)} articles, {len(fresh)} new, {len(cands)} about the straits", flush=True)
    opened = 0
    if cands and not a.dry_run:
        gh("label", "create", "ledger-candidate", "--repo", REPO, "--color", "C5DEF5", "--force",
           "--description", "A news article that may report a Bosphorus delay (ledger_discovery.py)")
        gh("label", "create", "ledger-approved", "--repo", REPO, "--color", "0E8A16", "--force",
           "--description", "Checked by a maintainer: ledger_apply.py adds the JSON row to the ledger")
    for x in cands:
        if opened >= MAX_NEW:
            break
        d = seen_date(x.get("seendate"))
        row = guess(x.get("title"), d.strftime("%Y-%m-%d") if d else now.strftime("%Y-%m-%d"), x.get("domain"), x["url"])
        title = f"Ledger candidate: {x.get('domain')} {row['date']}"
        print(f"  candidate: {title} | {x.get('title', '')[:90]} | guess {row['metric']}={row['value']}", flush=True)
        if not a.dry_run:
            gh("issue", "create", "--repo", REPO, "--title", title, "--label", "ledger-candidate",
               "--body", issue_body(x, row))
        opened += 1
        seen[x["url"]] = now.strftime("%Y-%m-%d")
    for x in fresh:                       # the rest is remembered too, so it is not looked at again
        if x["url"] not in seen and (opened < MAX_NEW or not TOPIC.search(x.get("title") or "")):
            seen[x["url"]] = now.strftime("%Y-%m-%d")
    keep = save(path, seen, checked=stamp, last_ok=stamp, error=None, tries=tries, first=state.get("first_checked_utc"))
    print(f"Opened {opened} candidate issue(s); {len(keep)} links remembered", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
