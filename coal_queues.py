"""Australian coal ports: the ship queue as time (a reference ledger, not automated yet).

The ship queue off a coal terminal is waiting time made visible. By Little's law, a queue of
L ships held for a month is L x (days in the month) ship-days at anchor, whatever the arrival
rate; at a day cost C that is L x days x C. The page multiplies by the user's own C.

Figures below are as published by the terminal operators and the coal chain coordinator and
reported with their source (Argus Media citing Port Waratah Coal Services data; Argus citing
Queensland government data). Each row keeps its link. Only the numbers are stored. A monthly
value may be a month average or a month-end count: the sources do not always say.

Not automated yet: the Hunter Valley Coal Chain Coordinator's weekly report and PWCS monthly
data are the sources to read directly next. AMSA vessel tracking (CC BY-NC) can check the
queue counts for research only (amsa_anchorage.py, run locally, never published).

Usage: python coal_queues.py --out oceaniabranch/coal
"""
import argparse
import calendar
import os
from datetime import datetime, timezone

import latam_common as lc

A1 = "https://www.argusmedia.com/en/news-and-insights/latest-market-news/2594651-australia-s-newcastle-coal-ship-queue-increases"
A2 = "https://www.argusmedia.com/en/news-and-insights/latest-market-news/2606548-australia-s-newcastle-coal-ship-queue-eases"
A3 = "https://argusmedia.com/en/news-and-insights/latest-market-news/2411957-australian-coal-ship-queues-rise-on-port-woes-demand"
A4 = "https://www.argusmedia.com/ja/news-and-insights/latest-market-news/1600462-dalrymple-bay-coal-vessel-queue-moving-slowly"
# port, month or date, queue (ships), PWCS turnaround (days) or None, loadings Mt or None, note, source
ROWS = [
    ("Newcastle (PWCS)", "2023-07", 13, 2.88, 8.79, "PWCS data", A1),
    ("Newcastle (PWCS)", "2023-08", 14, 2.17, 7.60, "PWCS data", A2),
    ("Newcastle (PWCS)", "2024-06", 31, 7.60, 7.90, "turnaround a 22-month high", A1),
    ("Newcastle (PWCS)", "2024-07", 41, 7.38, 8.61, "queue a two-year high of 41 on 5 August", A1),
    ("Newcastle (PWCS)", "2024-08", 22, 6.95, 9.09, "PWCS data", A2),
    ("Dalrymple Bay (DBCT)", "2018-01-03", 44, None, None,
     "more than double the usual queue of 18-20; waits up to a month", A4),
    ("DBCT + Hay Point", "2023-01-23", 52, None, None,
     "after the Mackay storms; past-year average about 24", A3),
]


def build(now=None):
    now = now or datetime.now(timezone.utc)
    rows = []
    for port, when, q, ta, mt, note, src in ROWS:
        days = calendar.monthrange(int(when[:4]), int(when[5:7]))[1] if len(when) == 7 else 1
        rows.append({"port": port, "when": when, "queue_ships": q, "turnaround_days": ta, "loadings_mt": mt,
                     "ship_days": q * days, "period_days": days, "note": note, "source": src})
    return {"issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "rows": rows,
            "method": "Little's law: a queue of L ships kept for D days is L x D ship-days at anchor; value = "
                      "ship-days x day cost. Single-day counts are shown as one day.",
            "automated": False,
            "next_sources": ["Hunter Valley Coal Chain Coordinator weekly report", "PWCS monthly data",
                             "AMSA vessel tracking (research only, CC BY-NC 3.0 AU)"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rep = build()
    os.makedirs(a.out, exist_ok=True)
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    for r in rep["rows"]:
        print(f"{r['port']:22s} {r['when']:10s} queue {r['queue_ships']:3d}  ship-days {r['ship_days']:5d}"
              + (f"  turnaround {r['turnaround_days']} d" if r["turnaround_days"] else ""))


if __name__ == "__main__":
    main()
