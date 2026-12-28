# Baltic validation report

Generated: 2026-12-28T16:53:21Z

- period: ['2026-12-18T12:36Z', '2026-12-28T00:21Z']
- snapshots: 340
- positions_raw: 48559
- obs: 23506
- legs: 3282
- ships: 662
- ice_dropped: 47
- wind_used: True
- n_used: 23498
- n_trimmed: 8
- sd_dsog_kn: 0.407
- skill_pct: 1.4
- r2_fit_pct: 4.7
- conditions: {'hs_max_m': 4.5, 'hs_p90_m': 1.9, 'share_hs_over_2m_pct': 9.2, 'cur_max_kn': 1.16, 'wind_max_kn': 32.4}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | 0.33 | 0.12 .. 0.53 | 0.076 |
| wind | 1.33 | 1.02 .. 1.63 | 0.046 |
| current | 0.38 | 0.29 .. 0.48 | 0.088 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.17 | -0.111 | 2938 |
| -0.041 | -0.025 | 2938 |
| -0.014 | -0.002 | 2937 |
| -0.003 | 0.005 | 2937 |
| 0.004 | 0.011 | 2937 |
| 0.016 | 0.008 | 2937 |
| 0.043 | 0.031 | 2937 |
| 0.165 | 0.095 | 2937 |

## Verdict
- waves: model too strong, real effect ~0.33 x model (95% 0.12..0.53)
- wind: model too weak, real effect ~1.33 x model (95% 1.02..1.63)
- current: model too strong, real effect ~0.38 x model (95% 0.29..0.48)
- whole model as it is: explains 1.4% of within-leg speed changes (b=0.56, 95% 0.46..0.65)

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
