# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-18T21:32:49Z

- period: ['2026-12-14T05:15Z', '2026-12-18T19:34Z']
- departures_found: 59
- departures_evaluated: 37
- skipped: {'no_port_position': 19, 'route_too_short': 0, 'no_wave_data': 3}
- port_positions: {'digitraffic': 35, 'unlocode': 1, 'missing': ['FIHKO', 'FILAN', 'LTKLJ', 'LVRIX', 'SEHLD']}
- ice_on_route_not_counted: 7
- with_mrv_fuel: 27
- wind_used_share: 0.03
- missed_pct: {'median': 0.33, 'mean': 0.51, 'share_over_1pct': 0.23, 'share_over_3pct': 0.0}
- extra_actual_pct_median: 0.21
- best_offset: {'earlier': 18, 'same_hour': 3, 'later': 9}
- planned_vs_actual: {'n': 29, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- totals: {'missed_fuel_t': 2.2, 'missed_co2_t': 6.8, 'missed_ets_eur': 566.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIHEL -> DETRV | 2 | 0.6 | 0.27 |
| FIHEL -> EETLL | 11 | 0.59 | 0.6 |
| FIRAU -> FIHEL | 1 | 0.28 | 1.33 |
| FIHEL -> PLGDN | 1 | 0.15 | 0.55 |
| FIHEL -> FIMHQ | 2 | 0.13 | 0.2 |
| FIHEL -> EEMUG | 2 | 0.12 | 1.01 |
| FIHEL -> SENRK | 1 | 0.09 | 1.05 |
| FIUKI -> DKAAR | 1 | 0.08 | 0.43 |
| FIMHQ -> FITKU | 1 | 0.06 | 0.27 |
| FITKU -> NOKRS | 1 | 0.03 | 0.21 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
