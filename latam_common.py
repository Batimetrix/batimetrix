"""Shared pieces of the Latin America modules (brazil_waiting, panama_canal, parana_draft).

Reference ships are EU MRV 2025 medians (reference/mrv_ships.csv.gz, ships with > 500 h at
sea): fuel per nautical mile and the speed it was measured at (Vref = fuel / kg-per-nm /
hours at sea). The just-in-time physics is the one used for the Baltic early-arrival ledger
(arrivals_baltic.py): a ship that knows it will wait W hours sails its last S hours at
V' = V*S/(S+W), never below 0.7 V, and propulsion fuel per mile scales with speed squared.
"""
import json
import math
import os
import time
import urllib.parse
import urllib.request

REF_SHIPS = {
    # type: (kg fuel per nm, Vref kn, label)
    "bulk": (82.3, 10.68, "Bulk carrier (MRV 2025 median)"),
    "container": (176.5, 13.39, "Container ship (MRV 2025 median)"),
    "tanker": (128.7, 10.70, "Oil tanker (MRV 2025 median)"),
}
MIN_SPEED_FRAC = 0.7
PROP_SHARE = 0.8
CO2_PER_FUEL = 3.151          # the site's factor
UA = "batimetrix-latam (+https://github.com/Batimetrix/batimetrix)"


def jit_saving(w_h, s_h, kg_nm, v):
    """Fuel saved (t) when a ship that would wait w_h hours sails its last s_h hours slower."""
    if w_h <= 0 or s_h <= 0:
        return 0.0
    v_jit = max(v * s_h / (s_h + w_h), MIN_SPEED_FRAC * v)
    return max(0.0, PROP_SHARE * kg_nm * (v * s_h) * (v * v - v_jit * v_jit) / (v * v) / 1000.0)


def jit_absorbed_h(w_h, s_h):
    """Hours of the wait the slower approach soaks up (the rest is still spent waiting)."""
    if w_h <= 0 or s_h <= 0:
        return 0.0
    return min(w_h, s_h / MIN_SPEED_FRAC - s_h)


def expected_saving(mean_w_h, s_h, kg_nm, v, steps=400):
    """Mean fuel saved per call when waits are exponential with the published mean.

    Only means are published; the saving is concave in the wait, so using the mean itself
    would overstate it. An exponential spread is the textbook shape of queue waits."""
    if mean_w_h <= 0:
        return 0.0
    tot, top = 0.0, mean_w_h * 12.0
    dw = top / steps
    for i in range(steps):
        w = (i + 0.5) * dw
        tot += jit_saving(w, s_h, kg_nm, v) * math.exp(-w / mean_w_h) / mean_w_h * dw
    return tot


def safe_url(url):
    """Percent-encode non-ASCII characters (some file names carry an en dash)."""
    return urllib.parse.quote(url, safe=":/?&=%#+,;@!$'()*~")


def note(log, msg):
    """Keep a log line and print it at once, so a later crash does not hide it."""
    log.append(msg)
    print("  " + msg, flush=True)


def http_get(url, timeout=60, tries=3, accept=None):
    url = safe_url(url)
    last = None
    for i in range(tries):
        try:
            headers = {"User-Agent": UA}
            if accept:
                headers["Accept"] = accept
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa
            last = e
            code = getattr(e, "code", None)
            if code in (400, 401, 403, 404):
                break
            time.sleep(3 * (i + 1))
    raise last


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1, allow_nan=False)
    except Exception:
        # A half-written file must not be left behind (and committed): the previous file stays,
        # the run fails loudly, and T6 shows the source going stale.
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    os.replace(tmp, path)
