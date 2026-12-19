# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-19T19:39:04Z

- period: ['2026-12-14T05:15Z', '2026-12-19T16:28Z']
- departures_found: 116
- departures_evaluated: 91
- skipped: {'no_port_position': 23, 'route_too_short': 0, 'no_wave_data': 2}
- port_positions: {'digitraffic': 47, 'unlocode': 1, 'builtin': 4, 'missing': ['FIINK', 'FILAN', 'SESAE']}
- ice_on_route_not_counted: 16
- with_mrv_fuel: 68
- wind_used_share: 0.25
- missed_pct: {'median': 0.59, 'mean': 0.91, 'share_over_1pct': 0.32, 'share_over_3pct': 0.03}
- by_segment: {'liner': {'departures': 55, 'median_missed_pct': 0.65, 'share_over_1pct': 0.4, 'missed_fuel_t': 10.28, 'missed_ets_eur': 2754.0}, 'tramp': {'departures': 13, 'median_missed_pct': 0.41, 'share_over_1pct': 0.08, 'missed_fuel_t': 0.75, 'missed_ets_eur': 103.0}, 'unknown': {'departures': 7, 'median_missed_pct': 0.32, 'share_over_1pct': 0.14, 'missed_fuel_t': 0.4, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 1.12
- best_offset: {'earlier': 32, 'same_hour': 5, 'later': 38}
- planned_vs_actual: {'n': 72, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- followed: {'departures': 13, 'median_gain_pct': 0.74, 'mean_gain_pct': 0.93, 'share_better_than_actual': 1.0, 'share_worse_than_actual': 0.0, 'captured_share_of_hindsight': 0.97, 'fuel_t': 1.69, 'ets_eur': 451.0, 'note': 'recommendations issued at least 6 h before ATD, forecast data only'}
- totals: {'missed_fuel_t': 11.4, 'missed_co2_t': 35.6, 'missed_ets_eur': 2857.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIMHQ -> FIHEL | 2 | 2.17 | 3.28 |
| FIMHQ -> SESTO | 6 | 1.93 | 2.27 |
| FIHEL -> EETLL | 20 | 1.7 | 0.96 |
| FIHEL -> DETRV | 3 | 1.08 | 0.33 |
| FIHEL -> FIMHQ | 4 | 0.71 | 0.54 |
| FIHKO -> DELBC | 2 | 0.53 | 0.42 |
| FIRAU -> FIHEL | 1 | 0.43 | 2.01 |
| FIMHQ -> FITKU | 2 | 0.42 | 0.99 |
| FIHEL -> EEMUG | 2 | 0.25 | 2.09 |
| FIKTK -> DEBRV | 1 | 0.23 | 0.33 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
