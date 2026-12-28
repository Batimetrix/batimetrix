# Missed departures (Finnish ports, weather-only upper bound)

Generated: 2026-12-28T16:58:42Z

- period: ['2026-12-21T17:03Z', '2026-12-28T14:32Z']
- departures_found: 381
- departures_evaluated: 302
- skipped: {'no_port_position': 73, 'route_too_short': 1, 'no_wave_data': 5}
- port_positions: {'digitraffic': 80, 'unlocode': 2, 'builtin': 4, 'missing': ['DZBJA', 'ESTAR', 'FIINK', 'FILAN', 'GBTHP', 'LVVNT', 'SEDOM', 'USPHL', 'ZZUKN']}
- ice_on_route_not_counted: 27
- with_mrv_fuel: 247
- wind_used_share: 0.81
- missed_pct: {'median': 0.94, 'mean': 1.71, 'share_over_1pct': 0.48, 'share_over_3pct': 0.17}
- by_segment: {'liner': {'departures': 202, 'median_missed_pct': 0.91, 'share_over_1pct': 0.47, 'missed_fuel_t': 69.92, 'missed_ets_eur': 18626.0}, 'tramp': {'departures': 45, 'median_missed_pct': 0.95, 'share_over_1pct': 0.47, 'missed_fuel_t': 14.41, 'missed_ets_eur': 3635.0}, 'unknown': {'departures': 28, 'median_missed_pct': 1.13, 'share_over_1pct': 0.54, 'missed_fuel_t': 10.47, 'missed_ets_eur': 0.0}}
- extra_actual_pct_median: 2.05
- best_offset: {'earlier': 148, 'same_hour': 23, 'later': 104}
- planned_vs_actual: {'n': 239, 'median_pct_points': 0.0, 'note': 'planned (first ETD) minus actual extra; > 0 = leaving at the plan would have cost more'}
- followed: {'departures': 188, 'median_gain_pct': 0.7, 'mean_gain_pct': 1.55, 'share_better_than_actual': 0.81, 'share_worse_than_actual': 0.09, 'captured_share_of_hindsight': 0.83, 'fuel_t': 48.01, 'ets_eur': 12484.0, 'note': 'recommendations issued at least 6 h before ATD, forecast data only'}
- totals: {'missed_fuel_t': 94.8, 'missed_co2_t': 294.5, 'missed_ets_eur': 22261.0}
- eua_eur_per_t: 86.22
- eua_note: Platts nearest-December EUA, assessed 18 Dec 2026
- fields: {'waves': 'cmems_mod_bal_wav_anfc_PT1H-i', 'currents': 'cmems_mod_bal_phy_anfc_PT1H-i', 'ice': 'cmems_mod_bal_phy_anfc_PT1H-i', 'wind': 'cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H'}

| route | departures | missed fuel (t) | median missed % |
|---|---|---|---|
| FIHEL -> EETLL | 73 | 13.06 | 1.16 |
| FIHEL -> FIMHQ | 13 | 10.6 | 1.64 |
| FIHEL -> DETRV | 5 | 8.57 | 1.19 |
| FIMHQ -> SESTO | 24 | 5.95 | 0.48 |
| FIHEL -> DEKEL | 1 | 3.84 | 2.0 |
| FIMHQ -> FIHEL | 13 | 3.79 | 0.66 |
| FIHKO -> BEANR | 2 | 3.31 | 1.53 |
| FIRAU -> DEHAM | 1 | 2.92 | 4.11 |
| FISKV -> BEANR | 3 | 2.73 | 1.2 |
| FIHEL -> DEWVN | 2 | 2.43 | 1.75 |

Sources: E.U. Copernicus Marine Service Information; EMSA THETIS-MRV (EU MRV publication of information); Source: Fintraffic / digitraffic.fi, license CC 4.0 BY
