# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-18T21:40:29Z

- period: ['2026-12-14T05:15Z', '2026-12-18T19:34Z']
- departures_found: 59
- departures_evaluated: 46
- skipped: {'no_port_position': 10, 'route_too_short': 0, 'no_wave_data': 3}
- port_positions: {'digitraffic': 35, 'unlocode': 1, 'builtin': 4, 'missing': ['FILAN']}
- ice_on_route_not_counted: 8
- with_mrv_fuel: 34
- wind_used_share: 0.03
- missed_pct: {'median': 0.36, 'mean': 0.5, 'share_over_1pct': 0.21, 'share_over_3pct': 0.0}
- by_segment: {'liner': {'departures': 28, 'median_missed_pct': 0.36, 'share_over_1pct': 0.21, 'missed_fuel_t': 2.73, 'missed_ets_eur': 728.0}, 'tramp': {'departures': 6, 'median_missed_pct': 0.32, 'share_over_1pct': 0.17, 'missed_fuel_t': 0.34, 'missed_ets_eur': 51.0}, 'unknown': {'departures': 4, 'median_missed_pct': 0.23, 'share_over_1pct': 0.25, 'missed_fuel_t': 0.14, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 0.33
- best_offset: {'earlier': 22, 'same_hour': 4, 'later': 12}
- planned_vs_actual: {'n': 37, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- totals: {'missed_fuel_t': 3.2, 'missed_co2_t': 10.0, 'missed_ets_eur': 779.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIHEL -> DETRV | 2 | 0.6 | 0.27 |
| FIHEL -> EETLL | 11 | 0.59 | 0.6 |
| FIRAU -> FIHEL | 1 | 0.28 | 1.33 |
| FIHKO -> DELBC | 2 | 0.24 | 0.2 |
| FIKTK -> LTKLJ | 1 | 0.24 | 0.62 |
| FIHKO -> PLGDY | 1 | 0.21 | 0.36 |
| FIHEL -> PLGDN | 1 | 0.15 | 0.55 |
| FIHKO -> ILHFA | 1 | 0.13 | 0.53 |
| FIHEL -> FIMHQ | 2 | 0.13 | 0.2 |
| FIHEL -> EEMUG | 2 | 0.12 | 1.01 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
