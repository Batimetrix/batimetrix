# Baltic validation data (Batimetrix)

- `ais/`: snapshots of cargo ships and tankers under way (and at anchor, nav = 1) in
  Finnish waters, taken about every 20 minutes by `fetch_baltic_ais.py`, used to check the
  Batimetrix wave/wind/current model against real ship speeds (`validate_baltic.py`) and to
  measure waiting at anchor before port (`waiting_baltic.py`) and what arriving just in time
  would have saved (`arrivals_baltic.py`); reports in `validation/`.
- `portcalls/`: port calls at Finnish ports (estimated and actual arrival/departure times),
  fetched about hourly by `fetch_portcalls.py`; only new or changed records are written.
- `forecasts/`: the recommendation log (`baltic_forecast_log.py`, twice a day): for each route
  in `forecasts/routes.json`, the forecast extra voyage time of every departure hour for 72 h,
  as known when issued. Rows are never changed afterwards. `forecasts/latest.json` is a copy of
  the newest rows for the site's departure bulletin and is replaced every run. Contains
  modified ECMWF IFS open data (CC BY 4.0) and E.U. Copernicus Marine Service Information.

Source: Fintraffic / digitraffic.fi, license CC 4.0 BY - https://www.digitraffic.fi/en/marine-traffic/
License: https://creativecommons.org/licenses/by/4.0/
Changes: filtered to cargo ships and tankers under way, joined with static data,
positions rounded to 5 decimals. Provided as is, without warranty.

ais/ columns: t (UTC epoch s, time received), mmsi, imo, lat, lon, sog (kn), cog (deg),
hdg (deg, empty = not available), nav (AIS navigational status), type (AIS ship type),
len and beam (m, from AIS reference points), draught_dm (AIS draught, decimetres).

portcalls/ columns: seen_utc (when we fetched it), port_call_id, updated_utc, imo, mmsi,
vessel_type, port, prev_port, next_port (UN/LOCODE), area, berth, with_cargo, and for each of
eta / ata / etd / atd: the time, its source (_src) and when it was recorded (_rec).
Not kept: names of ships, agents or masters, crew and passenger counts, free text.
