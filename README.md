# seal-data
Written by .github/workflows/seal.yml (seal.py). Every new version of Tirion's forecasts and
records (seal_sources.json on main) is fingerprinted with SHA-256 when it appears; the entries
of one run form a batch under seals/, each batch names the SHA-256 of the one before, and each
is stamped with OpenTimestamps (.ots, anchored in Bitcoin). index.json is the summary,
log.jsonl one line per sealed version. To check a version:
    git show <commit>:<path> | sha256sum
    ots verify seals/<...>.json.ots
