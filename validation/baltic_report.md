# Baltic validation report

Generated: 2026-12-19T19:37:58Z

- period: ['2026-12-18T12:36Z', '2026-12-19T17:07Z']
- snapshots: 30
- positions_raw: 4704
- obs: 1678
- legs: 244
- ships: 180
- ice_dropped: 6
- wind_used: False
- n_used: 1676
- n_trimmed: 2
- sd_dsog_kn: 0.495
- skill_pct: 2.9
- r2_fit_pct: 3.2
- conditions: {'hs_max_m': 2.3, 'hs_p90_m': 1.6, 'share_hs_over_2m_pct': 3.1, 'cur_max_kn': 0.87, 'wind_max_kn': None}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | 0.92 | 0.09 .. 1.71 | 0.073 |
| current | 0.68 | 0.17 .. 1.17 | 0.074 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.127 | -0.06 | 210 |
| -0.033 | -0.052 | 210 |
| -0.007 | 0.007 | 210 |
| -0.0 | 0.004 | 210 |
| 0.0 | 0.018 | 209 |
| 0.008 | -0.01 | 209 |
| 0.033 | 0.02 | 209 |
| 0.128 | 0.119 | 209 |

## Verdict
- waves: size confirmed (b=0.92, 95% 0.09..1.71)
- current: size confirmed (b=0.68, 95% 0.17..1.17)
- whole model as it is: explains 2.9% of within-leg speed changes (b=0.8, 95% 0.36..1.29)
- wind data missing: the waves figure also carries the wind effect

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
