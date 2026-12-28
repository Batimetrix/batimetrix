# Baltic validation report

Generated: 2026-12-28T07:18:03Z

- period: ['2026-12-18T12:36Z', '2026-12-26T22:07Z']
- snapshots: 335
- positions_raw: 47891
- obs: 20839
- legs: 2897
- ships: 616
- ice_dropped: 47
- wind_used: True
- n_used: 20831
- n_trimmed: 8
- sd_dsog_kn: 0.4
- skill_pct: -1.5
- r2_fit_pct: 2.6
- conditions: {'hs_max_m': 2.8, 'hs_p90_m': 1.4, 'share_hs_over_2m_pct': 2.6, 'cur_max_kn': 1.16, 'wind_max_kn': 26.9}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | 0.16 | -0.13 .. 0.41 | 0.067 |
| wind | 1.1 | 0.77 .. 1.42 | 0.04 |
| current | 0.37 | 0.27 .. 0.47 | 0.088 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.15 | -0.074 | 2604 |
| -0.036 | -0.024 | 2604 |
| -0.012 | -0.002 | 2604 |
| -0.002 | 0.007 | 2604 |
| 0.004 | 0.008 | 2604 |
| 0.014 | 0.013 | 2604 |
| 0.038 | 0.025 | 2604 |
| 0.145 | 0.061 | 2603 |

## Verdict
- waves: no clear effect yet (b=0.16, 95% -0.13..0.41)
- wind: size confirmed (b=1.1, 95% 0.77..1.42)
- current: model too strong, real effect ~0.37 x model (95% 0.27..0.47)
- whole model as it is: does not explain within-leg speed changes yet (skill -1.5%, b=0.44, 95% 0.32..0.53)

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
