# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-31T17:51:58Z

- period: ['2026-12-24T18:00Z', '2026-12-31T17:12Z']
- departures_found: 413
- departures_evaluated: 332
- skipped: {'no_port_position': 74, 'route_too_short': 2, 'no_wave_data': 5}
- port_positions: {'digitraffic': 90, 'unlocode': 3, 'builtin': 4, 'missing': ['DZBJA', 'FIFOR', 'FIINK', 'FILAN', 'GBSHS', 'GBTHP', 'GBWPT', 'LVVNT', 'USPHL']}
- ice_on_route_not_counted: 26
- with_mrv_fuel: 270
- wind_used_share: 0.71
- missed_pct: {'median': 0.9, 'mean': 1.58, 'share_over_1pct': 0.47, 'share_over_3pct': 0.16}
- by_segment: {'liner': {'departures': 215, 'median_missed_pct': 0.86, 'share_over_1pct': 0.45, 'missed_fuel_t': 71.24, 'missed_ets_eur': 18964.0}, 'tramp': {'departures': 55, 'median_missed_pct': 1.12, 'share_over_1pct': 0.53, 'missed_fuel_t': 22.06, 'missed_ets_eur': 5600.0}, 'unknown': {'departures': 36, 'median_missed_pct': 0.95, 'share_over_1pct': 0.47, 'missed_fuel_t': 10.17, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 3.46
- best_offset: {'earlier': 135, 'same_hour': 19, 'later': 152}
- planned_vs_actual: {'n': 254, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- followed: {'departures': 203, 'median_gain_pct': 0.49, 'mean_gain_pct': 1.28, 'share_better_than_actual': 0.78, 'share_worse_than_actual': 0.13, 'captured_share_of_hindsight': 0.76, 'fuel_t': 44.68, 'ets_eur': 11652.0, 'note': 'recommendations issued at least 6 h before ATD, forecast data only'}
- totals: {'missed_fuel_t': 103.5, 'missed_co2_t': 321.9, 'missed_ets_eur': 24565.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIHEL -> EETLL | 74 | 12.71 | 1.86 |
| FIHEL -> DETRV | 4 | 10.21 | 2.0 |
| FIHEL -> FIMHQ | 14 | 10.15 | 1.51 |
| FIMHQ -> SESTO | 30 | 7.09 | 0.58 |
| FIHEL -> DEKEL | 1 | 6.36 | 3.32 |
| FIHKO -> BEANR | 2 | 3.63 | 1.72 |
| FISKV -> BEANR | 2 | 3.32 | 3.46 |
| FIHKO -> PLGDY | 2 | 3.31 | 3.25 |
| FIHKO -> DERSK | 3 | 3.18 | 1.64 |
| FIRAU -> DEHAM | 2 | 2.72 | 1.92 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
