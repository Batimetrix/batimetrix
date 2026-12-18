# Baltic validation report

Generated: 2026-12-18T15:47:45Z

- period: ['2026-12-18T12:36Z', '2026-12-18T15:21Z']
- snapshots: 6
- positions_raw: 1114
- obs: 463
- legs: 78
- ships: 78
- ice_dropped: 0
- wind_used: False
- n_used: 462
- n_trimmed: 1
- sd_dsog_kn: 0.575
- skill_pct: 1.0
- r2_fit_pct: 1.8
- conditions: {'hs_max_m': 1.7, 'hs_p90_m': 1.3, 'share_hs_over_2m_pct': 0.0, 'cur_max_kn': 0.81, 'wind_max_kn': None}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | -0.13 | -1.13 .. 0.45 | 0.043 |
| current | 0.87 | -0.12 .. 1.85 | 0.089 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.072 | 0.031 | 58 |
| -0.009 | 0.106 | 58 |
| -0.0 | 0.081 | 58 |
| 0.0 | -0.009 | 58 |
| 0.0 | -0.103 | 58 |
| 0.0 | 0.02 | 58 |
| 0.01 | -0.076 | 57 |
| 0.072 | 0.037 | 57 |

## Verdict
- waves: no clear effect yet (b=-0.13, 95% -1.13..0.45)
- current: no clear effect yet (b=0.87, 95% -0.12..1.85)
- whole model as it is: explains 1.0% of within-leg speed changes (b=0.65, 95% -0.03..1.34)
- wind data missing: the waves figure also carries the wind effect

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
