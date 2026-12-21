# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-21T15:44:13Z

- period: ['2026-12-17T06:53Z', '2026-12-21T12:58Z']
- departures_found: 231
- departures_evaluated: 140
- skipped: {'no_port_position': 49, 'route_too_short': 0, 'no_wave_data': 42}
- port_positions: {'digitraffic': 64, 'unlocode': 1, 'builtin': 4, 'missing': ['DZAAE', 'FIFOR', 'FIINK', 'FILAN', 'SESAE']}
- ice_on_route_not_counted: 17
- with_mrv_fuel: 115
- wind_used_share: 0.72
- missed_pct: {'median': 0.95, 'mean': 1.17, 'share_over_1pct': 0.5, 'share_over_3pct': 0.03}
- by_segment: {'liner': {'departures': 108, 'median_missed_pct': 0.97, 'share_over_1pct': 0.5, 'missed_fuel_t': 20.85, 'missed_ets_eur': 5587.0}, 'tramp': {'departures': 7, 'median_missed_pct': 1.23, 'share_over_1pct': 0.57, 'missed_fuel_t': 0.61, 'missed_ets_eur': 169.0}, 'unknown': {'departures': 8, 'median_missed_pct': 0.61, 'share_over_1pct': 0.38, 'missed_fuel_t': 0.76, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 1.23
- best_offset: {'earlier': 63, 'same_hour': 6, 'later': 54}
- planned_vs_actual: {'n': 119, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- followed: {'departures': 63, 'median_gain_pct': 0.79, 'mean_gain_pct': 0.74, 'share_better_than_actual': 0.81, 'share_worse_than_actual': 0.1, 'captured_share_of_hindsight': 0.73, 'fuel_t': 6.44, 'ets_eur': 1710.0, 'note': 'recommendations issued at least 6 h before ATD, forecast data only'}
- totals: {'missed_fuel_t': 22.2, 'missed_co2_t': 69.2, 'missed_ets_eur': 5756.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIMHQ -> FIHEL | 6 | 5.46 | 1.57 |
| FIHEL -> EETLL | 40 | 4.16 | 1.39 |
| FIMHQ -> SESTO | 15 | 3.4 | 1.4 |
| FIHEL -> FIMHQ | 6 | 1.32 | 0.93 |
| FIHEL -> DETRV | 4 | 1.26 | 0.26 |
| FIHEL -> DEHAM | 1 | 1.03 | 1.83 |
| FIHKO -> DERSK | 3 | 0.83 | 0.4 |
| FIMHQ -> FITKU | 4 | 0.82 | 0.48 |
| FIHKO -> DELBC | 2 | 0.57 | 0.42 |
| FITKU -> PLGDN | 2 | 0.48 | 1.78 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
