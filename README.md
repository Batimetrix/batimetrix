# Batimetrix - Chile port-closure risk (data branch)

- `latest.json`: newest 10-day outlook per port (read by the site's /chile page)
- `forecasts/<day>/<HHMM>.json.gz`: every outlook as issued, never changed (for scoring)
- `thresholds.json`: offshore wave-height thresholds per port

Experimental: thresholds calibrated on yearly closure counts, not yet validated day by day.

E.U. Copernicus Marine Service Information
