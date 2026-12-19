"""Panama Canal: monthly waiting time and what a booked slot is worth.

The Panama Canal Authority (ACP) publishes a Monthly Canal Operations Summary as an Advisory
to Shipping (PDF). Its traffic table gives, per month, the daily average, highest and lowest
Canal Waters Time (CWT: hours from arrival in Canal waters to completing the transit) and
In-Transit Time (hours in the locks and the cut). Waiting = CWT - in-transit.

Decision this supports: arrive on a booked slot, or arrive unbooked and queue?
  value of the waiting a slot avoids = waiting hours / 24 x the ship's day cost
  (a lower bound for unbooked ships: the monthly average mixes booked and unbooked ships).
  If the ship will wait anyway, it can arrive later instead: fuel saved by sailing the last
  S hours slower (latam_common, same physics as the Baltic early-arrival ledger).

Data: a table of months read from the advisories (each with its PDF link) is kept in
panama/months.json. Each run looks for new monthly summaries on pancanal.com (WordPress media
search), reads their text (pypdf) and adds the month. Only the figures are stored; the
advisories are linked, not copied.

Usage: python panama_canal.py --out latambranch/panama [--no-fetch]
"""
import argparse
import io
import json
import os
import re
import statistics
from datetime import datetime, timezone

import latam_common as lc

# Read from the ACP advisories (Monthly Canal Operations Summary). Values: daily average,
# high, low. None = not in the text we could read; the run fills gaps when it reads the PDF.
U = "https://pancanal.com/wp-content/uploads/"
SEED = [
    ("2025-07", (20.8, 26.9, 15.7), (10.3, 12.3, 9.2), None, (32.6, 38, 25), U + "2025/01/ADV-24-2025-Monthly-Canal-Operations-Summary-July-2025.pdf"),
    ("2025-08", (21.6, 32.2, 16.4), (10.7, 12.8, 9.3), None, (32.5, 37, 26), U + "2025/01/ADV-26-2025-Monthly-Canal-Operations-Summary-August-2025.pdf"),
    ("2025-09", (21.4, 27.0, 15.8), None, (34.2, 49, 19), (33.1, 39, 26), U + "2025/01/ADV-30-2025-Monthly-Canal-Operations-Summary-September-2025.pdf"),
    ("2025-10", (20.2, 28.1, 15.9), None, (33.6, 43, 21), (33.2, 38, 28), U + "2025/11/ADV-35-2025-Monthly-Canal-Operations-Summary-October-2025-.pdf"),
    ("2025-11", (18.4, 23.4, 15.3), None, (33.9, 45, 23), (33.5, 38, 22), U + "2025/12/ADV-36-2025-Monthly-Canal-Operations-Summary-November-2025.pdf"),
    ("2025-12", (20.81, 33.63, 14.4), None, (34.6, 45, 21), (34.68, 40, 28), U + "2026/01/ADV-01-2026-Monthly-Canal-Operations-Summary-December-2025.pdf"),
    ("2026-01", (20.30, 29.52, 16.13), (10.02, 12.13, 8.70), None, None, U + "2026/02/ADV-03-2026-Monthly-Canal-Operations-Summary-January-2026.pdf"),
    ("2026-02", (19.1, 23.7, 16.3), None, (36.7, 46, 26), (35.0, 38, 32), U + "2026/03/ADV-04-2026-Monthly-Canal-Operations-Summary-February-2026.pdf"),
    ("2026-03", (21.39, 32.02, 15.96), None, (37.2, 56, 23), (37.03, 41, 34), U + "2026/04/ADV-09-2026-Monthly-Canal-Operations-Summary-March-2026.pdf"),
    ("2026-04", (32.33, 56.72, 18.92), (11.84, 14.22, 9.77), (40.5, 54, 29), (38.70, 42, 31), U + "2026/04/ADV-14-2026-Monthly-Canal-Operations-Summary-April-2026-.pdf"),
    ("2026-05", (31.20, 61.68, 17.26), (11.06, 12.76, 8.75), (35.4, 47, 26), (37.06, 41, 32), U + "2026/06/ADV-19-2026-Monthly-Canal-Operations-Summary-May-2026.pdf"),
    ("2026-06", (23.80, 52.06, 16.65), (11.01, 14.34, 9.27), None, None, U + "2026/07/ADV-23-2026-Monthly-Canal-Operations-Summary-June-2026.pdf"),
    ("2026-07", (25.38, 41.13, 17.42), None, (35.4, 48, 25), (34.03, 37, 25), U + "2026/08/ADV-26-2026-Monthly-Canal-Operations-Summary-July-2026.pdf"),
    ("2026-08", (34.90, 69.41, 20.25), (11.27, 13.03, 10.33), None, None, U + "2026/09/adv-34-2026-monthly-canal-operations-summary-august-2026.pdf"),
    ("2026-09", (37.97, 78.15, 17.60), (11.59, 12.73, 10.24), None, None, U + "2026/10/ADV-38-2026-Monthly-Canal-Operations-Summary-September-2026.pdf"),
    ("2026-10", (20.24, 28.07, 15.85), (10.53, 12.39, 8.85), None, None, U + "2026/04/ADV-41-2026-Monthly-Canal-Operations-Summary-November-2026.pdf"),
]
NOTES = {
    "2026-10": "The file is named November 2026 but its subject line is October 2026. Its CWT figures "
               "(20.24 / 28.07 / 15.85) are within 0.05 h of October 2025 (20.2 / 28.1 / 15.9): check "
               "against the ACP before quoting.",
}
EVENTS = [
    ("2026-08-20", "A-29-2026: additional measures for reduced rainfall in the Canal watershed (conditioned "
                   "Neopanamax slot not available)",
     U + "2026/08/ADV-29-2026-Additional-Measures-to-Address-Reduced-Precipitation-in-the-Canal-Watershed.pdf"),
    ("2026-08-20", "A-28-2026: Transit Reservation (Booking) System rule changes",
     U + "2026/08/ADV-28-2026-Transit-Reservation-Booking-System-Rule-modifications.pdf"),
    ("2026-08", "A-25-2026: maximum allowable draft in the Neopanamax locks adjusted",
     U + "2026/08/ADV-25-2026-Adjustment-to-the-Maximum-Allowable-Draft-in-the-Neopanamax-Locks.pdf"),
    ("2026-10", "A-36-2026: more Neopanamax booking slots, draft adjustment",
     U + "2026/04/ADV-36-2026-Increase-in-the-Number-of-Neopanamax-Booking-Slots-Draft-Adjustment-and-Transit-Reservation-System.pdf"),
]
SEARCH = ("https://pancanal.com/wp-json/wp/v2/media?search={q}&per_page=100&page={page}"
          "&orderby=date&order=desc&_fields=source_url,date,title")
QUERIES = ("Monthly Canal Operations Summary", "Monthly-Canal-Operations-Summary", "Canal Operations Summary",
           "Operations Summary")
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"])}
HORIZON_H = 24          # slow-down horizon for the fuel figure (IMO GIA 24-hour scenario)
REF = "container"       # most Neopanamax transits are container ships


def _triple(rx, text):
    m = re.search(rx + r"\s+([\d.,]+)\s+([\d.,]+)\s+([\d.,]+)", text)
    if not m:
        return None
    try:
        return tuple(float(x.replace(",", "")) for x in m.groups())
    except ValueError:
        return None


def parse_summary(text):
    """(YYYY-MM, record) from the text of a Monthly Canal Operations Summary, or (None, None)."""
    t = re.sub(r"[ \t\u00a0]+", " ", text)
    m = re.search(r"Monthly Canal Operations Summary\s*[\u2013\u2014-]?\s*([A-Za-z]+)\s*(\d{4})", t)
    if not m or m.group(1).lower() not in MONTHS:
        return None, None
    month = f"{int(m.group(2)):04d}-{MONTHS[m.group(1).lower()]:02d}"
    rec = {"cwt": _triple(r"Canal Waters Time \(hours\)", t),
           "in_transit": _triple(r"In-Transit Time \(hours\)", t),
           "arrivals": _triple(r"\bArrivals", t),
           "transits": _triple(r"Oceangoing Transits(?! :)", t)}
    if not rec["cwt"] or not (5 < rec["cwt"][0] < 200):
        return None, None
    return month, rec


def pdf_text(raw):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(raw))
    return "\n".join((p.extract_text() or "") for p in r.pages[:4])


def discover(known_urls, log):
    """New monthly-summary PDFs on pancanal.com (WordPress media search, several wordings, paged)."""
    seen, urls = set(), []
    for q in QUERIES:
        n = 0
        for page in range(1, 6):
            try:
                items = json.loads(lc.http_get(SEARCH.format(q=q.replace(" ", "%20"), page=page),
                                               timeout=40, tries=2).decode("utf-8"))
            except Exception as e:  # noqa
                if page == 1:
                    lc.note(log, f"media search '{q}' failed: {type(e).__name__}: {e}")
                break                       # WordPress answers 400 past the last page
            if not isinstance(items, list) or not items:
                break
            n += len(items)
            for it in items:
                u = (it.get("source_url") or "").strip()
                key = u.lower()
                if (key.endswith(".pdf") and "canal-operations-summary" in key and u not in known_urls
                        and key not in seen):
                    seen.add(key)
                    urls.append(u)
            if len(items) < 100:
                break
        lc.note(log, f"media search '{q}': {n} items")
    lc.note(log, f"{len(urls)} new summary PDFs")
    return urls


def load_months(path):
    months = {}
    for mo, cwt, it, arr, tr, url in SEED:
        months[mo] = {"cwt": list(cwt), "in_transit": list(it) if it else None,
                      "arrivals": list(arr) if arr else None, "transits": list(tr) if tr else None,
                      "source": url, "from": "seed"}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for mo, rec in json.load(f).get("months", {}).items():
                if rec.get("from") == "pdf":
                    months.setdefault(mo, rec)
                    for k in ("in_transit", "arrivals", "transits"):     # fill seed gaps
                        if months[mo].get(k) is None and rec.get(k):
                            months[mo][k] = rec[k]
    return months


def fetch_new(months, log):
    known = {r["source"] for r in months.values()}
    for url in discover(known, log)[:40]:
        name = url.rsplit("/", 1)[-1]
        try:
            mo, rec = parse_summary(pdf_text(lc.http_get(url, timeout=60)))
        except Exception as e:  # noqa
            lc.note(log, f"read failed {name}: {type(e).__name__}: {str(e)[:120]}")
            continue
        if not mo:
            lc.note(log, f"no traffic table in {name}")
            continue
        rec = {k: list(v) if v else None for k, v in rec.items()}
        rec.update(source=url, **{"from": "pdf"})
        if mo in months:
            old = months[mo]
            if old["cwt"] and abs(old["cwt"][0] - rec["cwt"][0]) > 0.06:
                lc.note(log, f"{mo}: PDF CWT {rec['cwt'][0]} differs from table {old['cwt'][0]} (kept table)")
            for k in ("in_transit", "arrivals", "transits"):
                if old.get(k) is None and rec.get(k):
                    old[k] = rec[k]
                    lc.note(log, f"{mo}: filled {k} from the PDF")
        else:
            months[mo] = rec
            lc.note(log, f"{mo}: added from {name}")


def summarize(months, now):
    kg, v, label = lc.REF_SHIPS[REF]
    its = [r["in_transit"][0] for r in months.values() if r.get("in_transit")]
    it_med = statistics.median(its) if its else 11.0
    rows = []
    for mo in sorted(months):
        r = months[mo]
        it = r["in_transit"][0] if r.get("in_transit") else it_med
        wait = max(0.0, r["cwt"][0] - it)
        wait_hi = max(0.0, r["cwt"][1] - it)
        rows.append({
            "month": mo, "cwt_avg_h": r["cwt"][0], "cwt_high_h": r["cwt"][1], "cwt_low_h": r["cwt"][2],
            "in_transit_h": round(it, 2), "in_transit_estimated": not r.get("in_transit"),
            "wait_avg_h": round(wait, 2), "wait_busiest_day_h": round(wait_hi, 2),
            "arrivals_per_day": r["arrivals"][0] if r.get("arrivals") else None,
            "transits_per_day": r["transits"][0] if r.get("transits") else None,
            "jit_fuel_t": round(lc.expected_saving(wait, HORIZON_H, kg, v), 2),
            "jit_fuel_t_busiest": round(lc.jit_saving(wait_hi, HORIZON_H, kg, v), 2),
            "source": r["source"], "note": NOTES.get(mo),
        })
    last = rows[-1]
    ly, lm = int(last["month"][:4]), int(last["month"][5:])
    first = f"{ly - 1:04d}-{lm:02d}"                     # the 12 calendar months before the latest
    prev = [x["wait_avg_h"] for x in rows if first <= x["month"] < last["month"]]
    base = statistics.median(prev) if prev else None
    return {
        "issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "latest_month": last["month"],
        "latest": last,
        "baseline_wait_h": None if base is None else round(base, 2),
        "months": rows,
        "events": [{"date": d, "text": t, "url": u} for d, t, u in EVENTS],
        "method": {
            "wait": "Canal Waters Time minus In-Transit Time, monthly daily averages (ACP). Months without "
                    f"an in-transit figure use the median of the others ({it_med:.2f} h).",
            "slot_value": "waiting hours / 24 x day cost: what a booked slot saves an average ship; "
                          "unbooked ships wait longer than this average",
            "jit": f"fuel saved by sailing the last {HORIZON_H} h slower instead of waiting (V' >= 0.7 V), "
                   "waits spread exponentially around the monthly mean",
            "ref_ship": {"type": REF, "label": label, "kg_per_nm": kg, "vref_kn": v},
        },
        "ref_ships": {k: {"kg_per_nm": a, "vref_kn": b, "label": c} for k, (a, b, c) in lc.REF_SHIPS.items()},
        "source": {"name": "Panama Canal Authority (ACP), Advisories to Shipping: Monthly Canal Operations Summary",
                   "url": "https://pancanal.com", "note": "Figures only; advisories are linked, not copied."},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    mpath = os.path.join(a.out, "months.json")
    months = load_months(mpath)
    log = []
    if not a.no_fetch:
        fetch_new(months, log)
    os.makedirs(a.out, exist_ok=True)
    lc.write_json(mpath, {"updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "months": months})
    rep = summarize(months, now)
    rep["log"] = log
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    L = rep["latest"]
    print(f"Panama {L['month']}: CWT {L['cwt_avg_h']} h (busiest day {L['cwt_high_h']} h), "
          f"waiting {L['wait_avg_h']} h; 12-month median waiting {rep['baseline_wait_h']} h; {len(rep['months'])} months")
    for r in rep["months"][-6:]:
        print(f"  {r['month']}: wait {r['wait_avg_h']:5.1f} h (busiest {r['wait_busiest_day_h']:5.1f} h)"
              f"{' est.' if r['in_transit_estimated'] else ''}  JIT {r['jit_fuel_t']} t/transit")


if __name__ == "__main__":
    main()
