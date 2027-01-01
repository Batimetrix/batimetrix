"""
Tirion - the sealed record: every forecast and record fingerprinted as soon as it is published.

For each file in seal_sources.json, seal.py walks the commits on its branch that changed the file
since the last seal and writes one entry per new version: the commit, when it was made, the SHA-256
of the exact bytes GitHub serves for it, and when it was sealed. The entries of one run form a batch
(seals/YYYY/MM/DD/HHMMSSZ.json). Each batch names the SHA-256 of the batch before it, so the batches
form a chain, and each batch is stamped with OpenTimestamps (<batch>.json.ots): a proof, anchored in
the Bitcoin blockchain within hours, that the batch existed at that time. Only hashes leave the
runner: the timestamp calendars never see the files.

Anyone can check a forecast:
    git show <commit>:<path> | sha256sum      # equals the entry's sha256
    sha256sum <batch>.json                     # equals the next batch's "prev"
    ots verify <batch>.json.ots                # Bitcoin attests when the batch existed

The record starts with the first run: a version is sealed when seal.py first sees it, and every
entry carries both times, so the lag is public. Earlier versions are not sealed after the fact.

Usage:  python seal.py --out sealbranch [--sources seal_sources.json] [--ots ots] [--dry-run]
Standard library only; needs git (with origin/<branch> fetched) and the ots command
(pip install opentimestamps-client) for stamping. Without ots, batches are chained but unstamped.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

SCHEMA = "tirion.seals/1"
BATCH_SCHEMA = "tirion.seal-batch/1"
TAG_BITCOIN = bytes.fromhex("0588960d73d71901")   # OpenTimestamps BitcoinBlockHeaderAttestation
TAG_PENDING = bytes.fromhex("83dfe30d2ef90c8e")   # OpenTimestamps PendingAttestation (a calendar's promise)
UPGRADE_DAYS = 14        # keep asking the calendars for the Bitcoin proof this long
RECENT_N = 40
LAG_DAYS = 30


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def p(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def git(*args, binary=False):
    r = subprocess.run(["git", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()[:200]}")
    return r.stdout if binary else r.stdout.decode()


def versions(branch, path, since):
    """(commit, commit_utc) of the versions of path on origin/branch after commit `since`
    (oldest first); only the newest one when there is no earlier seal or `since` is unknown."""
    ref = f"origin/{branch}"
    fmt = "--format=%H%x09%cI"
    if since:
        try:
            git("cat-file", "-e", f"{since}^{{commit}}")
            out = git("log", "--reverse", fmt, f"{since}..{ref}", "--", path)
            return [tuple(l.split("\t")) for l in out.splitlines() if l.strip()], None
        except RuntimeError:
            note = "the last sealed commit is no longer on the branch: sealing the newest version only"
    else:
        note = None
    out = git("log", "-1", fmt, ref, "--", path)
    return [tuple(l.split("\t")) for l in out.splitlines() if l.strip()], note


def bitcoin_state(ots_path):
    """complete: the proof holds a Bitcoin attestation; pending: only calendar promises; none: no proof."""
    try:
        with open(ots_path, "rb") as f:
            b = f.read()
    except OSError:
        return "none"
    if TAG_BITCOIN in b:
        return "complete"
    return "pending" if TAG_PENDING in b else "none"


def run_ots(ots, *args):
    if not ots or not shutil.which(ots):
        return False, "ots not installed"
    r = subprocess.run([ots, *args], capture_output=True, timeout=180)
    return r.returncode == 0, (r.stderr or r.stdout).decode(errors="replace").strip()[:200]


def canonical(obj):
    return (json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def seal(out, sources, ots, dry=False, now=None):
    now = now or now_utc()
    ipath = os.path.join(out, "index.json")
    index = {}
    if os.path.exists(ipath):
        with open(ipath, encoding="utf-8") as f:
            index = json.load(f)
    state = index.get("sources") or {}
    batches = index.get("batches") or []
    entries, notes = [], []
    for s in sources:
        sid, last = s["id"], (state.get(s["id"]) or {}).get("last") or {}
        try:
            vs, note = versions(s["branch"], s["path"], last.get("commit"))
        except RuntimeError as e:
            notes.append(f"{sid}: {e}")
            continue
        if note:
            notes.append(f"{sid}: {note}")
        prev_sha = last.get("sha256")
        for commit, cdate in vs:
            try:
                blob = git("cat-file", "blob", f"{commit}:{s['path']}", binary=True)
            except RuntimeError:
                notes.append(f"{sid}: {commit[:10]} removed the file")
                continue
            sha = hashlib.sha256(blob).hexdigest()
            if sha == prev_sha:
                continue
            entries.append({"source": sid, "kind": s["kind"], "branch": s["branch"], "path": s["path"],
                            "commit": commit, "commit_utc": iso(p(cdate)), "sha256": sha, "bytes": len(blob),
                            "sealed_utc": iso(now)})
            prev_sha = sha
    print(f"{len(entries)} new version(s) to seal" + (f"; notes: {notes}" if notes else ""))
    if dry:
        for e in entries:
            print(f"  {e['source']:14s} {e['commit'][:10]} {e['commit_utc']} {e['sha256'][:16]}")
        return entries

    # earlier batches: stamp the unstamped, ask the calendars for the Bitcoin proof of the pending
    for b in batches:
        bp = os.path.join(out, b["path"])
        if b.get("ots") == "none" and os.path.exists(bp):
            ok, msg = run_ots(ots, "stamp", bp)
            b["ots"] = bitcoin_state(bp + ".ots") if ok else "none"
            if ok:
                b["stamped_utc"] = iso(now)
        elif b.get("ots") == "pending" and now - p(b["made_utc"]) <= timedelta(days=UPGRADE_DAYS):
            run_ots(ots, "upgrade", bp + ".ots")
            if os.path.exists(bp + ".ots.bak"):
                os.remove(bp + ".ots.bak")
            b["ots"] = bitcoin_state(bp + ".ots")

    if entries:
        rel = now.strftime("seals/%Y/%m/%d/%H%M%SZ.json")
        bp = os.path.join(out, rel)
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        prev = None
        if batches:
            with open(os.path.join(out, batches[-1]["path"]), "rb") as f:
                prev = hashlib.sha256(f.read()).hexdigest()
        body = canonical({"schema": BATCH_SCHEMA, "made_utc": iso(now), "prev": prev, "entries": entries})
        with open(bp, "wb") as f:
            f.write(body)
        ok, msg = run_ots(ots, "stamp", bp)
        if not ok:
            print("not stamped:", msg)
        batches.append({"path": rel, "made_utc": iso(now), "entries": len(entries),
                        "sha256": hashlib.sha256(body).hexdigest(), "prev": prev,
                        "ots": bitcoin_state(bp + ".ots") if ok else "none",
                        "stamped_utc": iso(now) if ok else None})
        with open(os.path.join(out, "log.jsonl"), "a", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(dict(e, batch=rel), sort_keys=True) + "\n")
        for e in entries:
            st = state.setdefault(e["source"], {})
            st["last"] = {k: e[k] for k in ("commit", "commit_utc", "sha256", "bytes", "sealed_utc")}
            st["last"]["batch"] = rel
            st["versions"] = st.get("versions", 0) + 1

    for s in sources:   # the registry's own description, kept in step with seal_sources.json
        st = state.setdefault(s["id"], {"versions": 0})
        st.update({k: s.get(k) for k in ("branch", "path", "kind", "label", "label_tr")})
    recent = []
    lpath = os.path.join(out, "log.jsonl")
    if os.path.exists(lpath):
        with open(lpath, encoding="utf-8") as f:
            lines = [json.loads(l) for l in f if l.strip()]
        recent = lines[-RECENT_N:][::-1]
        start = p(index.get("started_utc") or iso(now))   # the first seal only starts the record
        lags = sorted(max(0.0, (p(e["sealed_utc"]) - p(e["commit_utc"])).total_seconds() / 3600) for e in lines
                      if now - p(e["sealed_utc"]) <= timedelta(days=LAG_DAYS) and p(e["commit_utc"]) >= start)
    else:
        lags = []
    cnt = {k: sum(1 for b in batches if b.get("ots") == k) for k in ("complete", "pending", "none")}
    index = {"schema": SCHEMA, "made_utc": iso(now), "started_utc": index.get("started_utc") or iso(now),
             "method": "SHA-256 of the exact bytes of each version, batched, each batch chained to the one before "
                       "and stamped with OpenTimestamps (Bitcoin). Only hashes are sent to the calendars.",
             "verify": ["git show <commit>:<path> | sha256sum", "sha256sum <batch>.json", "ots verify <batch>.json.ots"],
             "order": [s["id"] for s in sources],
             "counts": {"versions": sum(st.get("versions", 0) for st in state.values()), "batches": len(batches),
                        "bitcoin": cnt["complete"], "pending": cnt["pending"], "unstamped": cnt["none"]},
             "lag_h": {"median": round(lags[len(lags) // 2], 2) if lags else None,
                       "max": round(lags[-1], 2) if lags else None, "days": LAG_DAYS},
             "notes": notes, "sources": state, "batches": batches, "recent": recent}
    with open(ipath, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=1, ensure_ascii=False)
    print(f"sealed {len(entries)}; batches {len(batches)}: {cnt['complete']} in Bitcoin, {cnt['pending']} pending, "
          f"{cnt['none']} unstamped")
    return entries


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--out", required=True, help="the seal-data worktree")
    ap.add_argument("--sources", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "seal_sources.json"))
    ap.add_argument("--ots", default="ots", help="the OpenTimestamps command")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    with open(a.sources, encoding="utf-8") as f:
        sources = json.load(f)["sources"]
    seal(a.out, sources, a.ots, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
