# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-18T21:18:01Z

- period: ['2026-12-14T05:15Z', '2026-12-18T19:34Z']
- departures_found: 59
- departures_evaluated: 16
- skipped: {'no_port_position': 40, 'route_too_short': 0, 'no_wave_data': 3}
- ice_on_route_not_counted: 7
- with_mrv_fuel: 7
- wind_used_share: 0.0
- missed_pct: {'median': 0.21, 'mean': 0.21, 'share_over_1pct': 0.0, 'share_over_3pct': 0.0}
- extra_actual_pct_median: 0.14
- best_offset: {'earlier': 5, 'same_hour': 1, 'later': 3}
- planned_vs_actual: {'n': 9, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- totals: {'missed_fuel_t': 0.2, 'missed_co2_t': 0.7, 'missed_ets_eur': 44.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIUKI -> DKAAR | 1 | 0.08 | 0.43 |
| FIMHQ -> FITKU | 1 | 0.06 | 0.27 |
| FITKU -> NOKRS | 1 | 0.03 | 0.21 |
| FIMHQ -> SESTO | 1 | 0.03 | 0.19 |
| FIKTK -> EESLM | 1 | 0.02 | 0.25 |
| FIKTK -> SESLI | 1 | 0.02 | 0.14 |
| FIECK -> SEGRH | 2 | 0.01 | 0.18 |
| FIANK -> FIUKI | 1 | 0.0 | 0.0 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
