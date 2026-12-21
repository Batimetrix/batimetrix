# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-21T06:40:18Z

- period: ['2026-12-17T13:23Z', '2026-12-21T05:56Z']
- departures_found: 205
- departures_evaluated: 124
- skipped: {'no_port_position': 46, 'route_too_short': 0, 'no_wave_data': 35}
- port_positions: {'digitraffic': 59, 'unlocode': 1, 'builtin': 4, 'missing': ['DZAAE', 'FIFOR', 'FIINK', 'FILAN', 'SESAE']}
- ice_on_route_not_counted: 15
- with_mrv_fuel: 101
- wind_used_share: 0.48
- missed_pct: {'median': 0.84, 'mean': 1.14, 'share_over_1pct': 0.42, 'share_over_3pct': 0.03}
- by_segment: {'liner': {'departures': 96, 'median_missed_pct': 0.84, 'share_over_1pct': 0.43, 'missed_fuel_t': 18.82, 'missed_ets_eur': 5051.0}, 'tramp': {'departures': 5, 'median_missed_pct': 0.86, 'share_over_1pct': 0.4, 'missed_fuel_t': 0.46, 'missed_ets_eur': 127.0}, 'unknown': {'departures': 8, 'median_missed_pct': 0.41, 'share_over_1pct': 0.38, 'missed_fuel_t': 0.82, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 1.07
- best_offset: {'earlier': 48, 'same_hour': 6, 'later': 55}
- planned_vs_actual: {'n': 106, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- followed: {'departures': 52, 'median_gain_pct': 0.62, 'mean_gain_pct': 0.76, 'share_better_than_actual': 0.87, 'share_worse_than_actual': 0.1, 'captured_share_of_hindsight': 0.76, 'fuel_t': 5.84, 'ets_eur': 1572.0, 'note': 'recommendations issued at least 6 h before ATD, forecast data only'}
- totals: {'missed_fuel_t': 20.1, 'missed_co2_t': 62.6, 'missed_ets_eur': 5178.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIMHQ -> FIHEL | 6 | 5.5 | 1.61 |
| FIHEL -> EETLL | 35 | 3.52 | 1.07 |
| FIMHQ -> SESTO | 14 | 3.27 | 1.62 |
| FIHEL -> DETRV | 4 | 1.63 | 0.38 |
| FIHEL -> FIMHQ | 6 | 1.23 | 0.82 |
| FIMHQ -> FITKU | 3 | 0.72 | 0.77 |
| FIHKO -> DELBC | 2 | 0.56 | 0.41 |
| FITKU -> PLGDN | 2 | 0.53 | 1.98 |
| FIHKO -> PLGDY | 2 | 0.49 | 0.48 |
| FIRAU -> LTKLJ | 1 | 0.43 | 1.57 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
