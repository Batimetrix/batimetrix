# Baltic AIS validation data (Batimetrix)

Snapshots of cargo ships and tankers under way in Finnish waters, taken about every
20 minutes by `fetch_baltic_ais.py`, used to check the Batimetrix wave/wind/current
model against real ship speeds (`validate_baltic.py`, reports in `validation/`).

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY - https://www.digitraffic.fi/en/marine-traffic/
License: https://creativecommons.org/licenses/by/4.0/
Changes: filtered to cargo ships and tankers under way, joined with static data,
positions rounded to 5 decimals. Provided as is, without warranty.

Columns: t (UTC epoch s, time received), mmsi, imo, lat, lon, sog (kn), cog (deg),
hdg (deg, empty = not available), nav (AIS navigational status), type (AIS ship type),
len and beam (m, from AIS reference points), draught_dm (AIS draught, decimetres).
