# Baltic validation report

Generated: 2026-12-18T21:39:47Z

- period: ['2026-12-18T12:36Z', '2026-12-18T15:21Z']
- snapshots: 9
- positions_raw: 1657
- obs: 463
- legs: 78
- ships: 78
- ice_dropped: 0
- wind_used: False
- n_used: 462
- n_trimmed: 1
- sd_dsog_kn: 0.575
- skill_pct: 1.5
- r2_fit_pct: 2.1
- conditions: {'hs_max_m': 1.8, 'hs_p90_m': 1.4, 'share_hs_over_2m_pct': 0.0, 'cur_max_kn': 0.87, 'wind_max_kn': None}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | -0.0 | -1.5 .. 0.62 | 0.043 |
| current | 0.96 | -0.05 .. 1.99 | 0.087 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.068 | 0.015 | 58 |
| -0.004 | 0.099 | 58 |
| 0.0 | -0.054 | 58 |
| 0.0 | -0.077 | 58 |
| 0.0 | 0.064 | 58 |
| 0.0 | 0.089 | 58 |
| 0.004 | -0.042 | 57 |
| 0.07 | -0.007 | 57 |

## Verdict
- waves: no clear effect yet (b=-0.0, 95% -1.5..0.62)
- current: no clear effect yet (b=0.96, 95% -0.05..1.99)
- whole model as it is: explains 1.5% of within-leg speed changes (b=0.76, 95% -0.0..1.52)
- wind data missing: the waves figure also carries the wind effect

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
