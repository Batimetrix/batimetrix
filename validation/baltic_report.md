# Baltic validation report

Generated: 2026-12-21T15:41:08Z

- period: ['2026-12-18T12:36Z', '2026-12-21T00:23Z']
- snapshots: 95
- positions_raw: 13832
- obs: 5399
- legs: 776
- ships: 293
- ice_dropped: 21
- wind_used: True
- n_used: 5396
- n_trimmed: 3
- sd_dsog_kn: 0.411
- skill_pct: 1.5
- r2_fit_pct: 3.9
- conditions: {'hs_max_m': 2.3, 'hs_p90_m': 1.3, 'share_hs_over_2m_pct': 1.0, 'cur_max_kn': 1.16, 'wind_max_kn': 26.3}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | 0.46 | 0.03 .. 0.82 | 0.063 |
| wind | 1.06 | 0.25 .. 1.8 | 0.041 |
| current | 0.44 | 0.25 .. 0.61 | 0.087 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.147 | -0.076 | 675 |
| -0.041 | -0.039 | 675 |
| -0.015 | -0.007 | 675 |
| -0.003 | 0.021 | 675 |
| 0.003 | 0.006 | 674 |
| 0.015 | 0.026 | 674 |
| 0.041 | 0.013 | 674 |
| 0.147 | 0.078 | 674 |

## Verdict
- waves: model too strong, real effect ~0.46 x model (95% 0.03..0.82)
- wind: size confirmed (b=1.06, 95% 0.25..1.8)
- current: model too strong, real effect ~0.44 x model (95% 0.25..0.61)
- whole model as it is: explains 1.5% of within-leg speed changes (b=0.57, 95% 0.36..0.74)

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
