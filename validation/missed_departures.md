# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-28T07:25:16Z

- period: ['2026-12-21T08:13Z', '2026-12-28T06:45Z']
- departures_found: 390
- departures_evaluated: 307
- skipped: {'no_port_position': 77, 'route_too_short': 1, 'no_wave_data': 5}
- port_positions: {'digitraffic': 83, 'unlocode': 2, 'builtin': 4, 'missing': ['DZBJA', 'ESTAR', 'FIINK', 'FILAN', 'GBTHP', 'LVVNT', 'SEDOM', 'USPHL', 'ZZUKN']}
- ice_on_route_not_counted: 31
- with_mrv_fuel: 250
- wind_used_share: 0.76
- missed_pct: {'median': 0.94, 'mean': 1.51, 'share_over_1pct': 0.48, 'share_over_3pct': 0.14}
- by_segment: {'liner': {'departures': 206, 'median_missed_pct': 0.96, 'share_over_1pct': 0.5, 'missed_fuel_t': 64.06, 'missed_ets_eur': 17097.0}, 'tramp': {'departures': 44, 'median_missed_pct': 0.77, 'share_over_1pct': 0.39, 'missed_fuel_t': 6.55, 'missed_ets_eur': 1602.0}, 'unknown': {'departures': 26, 'median_missed_pct': 1.05, 'share_over_1pct': 0.5, 'missed_fuel_t': 8.17, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 1.96
- best_offset: {'earlier': 144, 'same_hour': 23, 'later': 109}
- planned_vs_actual: {'n': 243, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- followed: {'departures': 188, 'median_gain_pct': 0.76, 'mean_gain_pct': 1.32, 'share_better_than_actual': 0.81, 'share_worse_than_actual': 0.09, 'captured_share_of_hindsight': 0.81, 'fuel_t': 40.17, 'ets_eur': 10551.0, 'note': 'recommendations issued at least 6 h before ATD, forecast data only'}
- totals: {'missed_fuel_t': 78.8, 'missed_co2_t': 244.5, 'missed_ets_eur': 18699.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIHEL -> EETLL | 73 | 11.48 | 1.15 |
| FIHEL -> FIMHQ | 14 | 11.17 | 2.49 |
| FIHEL -> DETRV | 4 | 5.44 | 1.11 |
| FIMHQ -> SESTO | 24 | 4.07 | 0.48 |
| FIMHQ -> FIHEL | 13 | 3.63 | 0.66 |
| FIHKO -> BEANR | 2 | 2.84 | 1.31 |
| FIHKO -> PLGDY | 1 | 2.38 | 4.69 |
| FIHEL -> DEWVN | 2 | 2.27 | 1.64 |
| FIHEL -> LTKLJ | 1 | 2.2 | 2.89 |
| FIHKO -> DELBC | 3 | 2.03 | 0.63 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
