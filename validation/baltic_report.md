# Baltic validation report

Generated: 2026-12-21T06:38:12Z

- period: ['2026-12-18T12:36Z', '2026-12-21T06:34Z']
- snapshots: 90
- positions_raw: 13091
- obs: 6338
- legs: 862
- ships: 313
- ice_dropped: 21
- wind_used: False
- n_used: 6333
- n_trimmed: 5
- sd_dsog_kn: 0.42
- skill_pct: 1.8
- r2_fit_pct: 3.0
- conditions: {'hs_max_m': 2.3, 'hs_p90_m': 1.3, 'share_hs_over_2m_pct': 0.8, 'cur_max_kn': 1.16, 'wind_max_kn': None}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | 0.79 | 0.36 .. 1.19 | 0.064 |
| current | 0.51 | 0.33 .. 0.71 | 0.09 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.109 | -0.078 | 792 |
| -0.023 | -0.019 | 792 |
| -0.003 | -0.001 | 792 |
| 0.0 | 0.009 | 792 |
| 0.0 | 0.009 | 792 |
| 0.004 | 0.004 | 791 |
| 0.024 | 0.023 | 791 |
| 0.106 | 0.083 | 791 |

## Verdict
- waves: size confirmed (b=0.79, 95% 0.36..1.19)
- current: model too strong, real effect ~0.51 x model (95% 0.33..0.71)
- whole model as it is: explains 1.8% of within-leg speed changes (b=0.61, 95% 0.43..0.79)
- wind data missing: the waves figure also carries the wind effect

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
