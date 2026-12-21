# Tirion competency questions

Gruninger & Fox (1995): an ontology is scoped and validated by the questions it must answer. Each question is asked of the live public API and its answer checked.

Run 2026-12-21T21:51:55Z against https://batimetrix.onrender.com: pass 16, weak 2, fail 0, gap 0, error 0

| id | sea | question | status | answer |
|---|---|---|---|---|
| K1 | black_sea | Should the reference ship leave Istanbul for Trabzon now, is there a better hour within 24 h, and by how many points? | pass | Istanbul → Trabzon: leaving now changes the voyage time by −2.9 % against calm water; best hour within 24 h 12-21 21:00 UTC (−2.9 %), 0.0 points better → advice: now. |
| K2 | black_sea | For the same route, what are the requested departure (REQ) and the estimated arrival (EST) in the DCSA time language? | pass | REQ departure 12-21 21:00 UTC (slack 24 h, voyage time −2.9 %), EST arrival 12-23 14:36 UTC. |
| K3 | black_sea | What is waiting worth in euros, and above which day cost does waiting lose money? | pass | Leave now: the best hour inside the slack gains less than the model's error, so waiting is worth nothing. |
| K4 | black_sea | Is there an active navigational warning on the route in the departure window (facts and a link, not the text)? | pass | 2 of 8 route-directions have an active navigational warning in their best departure window; 1 general warnings for the sea. |
| K5 | black_sea | When was the Black Sea forecast issued, and is it fresh? | pass | Forecast issued 2026-12-21T12:00:00Z, 10 h ago; every issue stays in the git history as issued. |
| K6 | black_sea | How long will a tanker wait for the Bosphorus today, when should it arrive, and what does the wait cost? | weak | Last report (2026-12-04, Riverlake via Reuters (Baird Maritime)): 12 days round trip → about 6 days per passage. An Aframax with ETA 12-23 21:00 UTC: REQ arrival 12-24 15:01, transit 12-30 05:28 (daylight), delay 6.4 days ≈ $1,588,296; a slower approach spends 18 h at sea and saves 22.5 t fuel. Daylight today 9.21 h. The report is 17 days old: the figure may be out of date. |
| B1 | baltic | On the Baltic routes, leave now or wait, and is every piece of advice consistent with its rules? | pass | Helsinki → Muuga: leaving now changes the voyage time by +5.2 % against calm water; best hour within 24 h 12-22 10:00 UTC (−0.6 %), 5.9 points better → advice: wait. |
| B2 | baltic | For a Baltic route, what are the REQ departure and the EST arrival in the DCSA time language? | pass | REQ departure 12-22 10:00 UTC (slack 24 h, voyage time −0.6 %), EST arrival 12-22 13:33 UTC. |
| B3 | baltic | In the Baltic, what is waiting worth and what is the break-even day cost? | pass | Waiting 12 h saves 0.15 t fuel ≈ €156; it pays while the ship's day costs less than €313 (or for free inside its slack). |
| B4 | baltic | Which Baltic routes cross ice the model cannot handle? | pass | 3 of 20 Baltic routes cross ice the model cannot handle (max cover 94%). |
| B5 | baltic | How long did ships that arrived early wait before Finnish ports, and how much fuel would just-in-time arrival have saved? | weak | Last report: 294 arrivals at Finnish ports, 70 tracked by AIS, 4 waited: 30 ship-hours; just-in-time arrival would have saved 24.8 t fuel. Thin sample: AIS snapshots cover few arrivals. |
| B6 | baltic | When was the Baltic forecast log issued, and is it fresh? | pass | Forecast issued 2026-12-21T21:30:29Z, 0 h ago; every issue stays in the git history as issued. |
| B7 | baltic | Can a 3,000 DWT ice-class IA ship bound for Oulu get icebreaker assistance, and when does that window close or open? | pass | OULU: an IA ship of 3,000 t qualifies for icebreaker assistance at ETA 12-23 21:00 (in force: II 2000); no stricter restriction announced. 117 winter ports have restrictions (live). |
| T1 | core | Axiom: every event is written in the DCSA time language (EST / REQ / PLN / ACT) and fits the schema. | pass | 851 events checked: EST ARRIVAL, EST DAYLIGHT_WINDOW, EST DEPARTURE_OPTION, EST ICE_RESTRICTION, EST PORT_CLOSURE, EST STRAIT_TRANSIT, EST STRAIT_WAITING, REQ ARRIVAL, REQ DEPARTURE. |
| T2 | core | Axiom: given an ETA, the requested time is never before it. | pass | cl_quintero: ETA 12-26 18:00 → REQ 12-28 00:00. |
| T3 | core | Axiom: a higher cost/loss ratio never gives a later requested time. | pass | cl_quintero, ETA 12-26 18:00 (event chance 86% in that 6-hour slot): C/L 0.1 / 0.3 / 0.6 / 0.9 → REQ 12-28 12:00 / 12-28 00:00 / 12-28 00:00 / 12-26 18:00. |
| T4 | core | Axiom: a bigger slack never gives a departure with a higher weather cost (Black Sea and Baltic). | pass | Slack 0/6/12/24/48 h → voyage time istanbul_trabzon −2.9 % / −2.9 % / −2.9 % / −2.9 % / −2.9 %; FIHEL-EEMUG +5.2 % / +1.7 % / −0.6 % / −0.6 % / −1.3 %. |
| T5 | core | Axiom: public outputs carry no ship identity (IMO, MMSI, name, call sign). | pass | No ship identities in the public outputs checked. |
