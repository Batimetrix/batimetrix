# Baltic validation report

Generated: 2026-12-31T17:44:29Z

- period: ['2026-12-18T12:36Z', '2026-12-31T00:13Z']
- snapshots: 450
- positions_raw: 64558
- obs: 31881
- legs: 4445
- ships: 775
- ice_dropped: 70
- wind_used: True
- n_used: 31869
- n_trimmed: 12
- sd_dsog_kn: 0.409
- skill_pct: 1.8
- r2_fit_pct: 4.7
- conditions: {'hs_max_m': 4.5, 'hs_p90_m': 1.8, 'share_hs_over_2m_pct': 8.1, 'cur_max_kn': 1.18, 'wind_max_kn': 32.4}

| effect | b | 95% interval | spread (kn) |
|---|---|---|---|
| waves | 0.38 | 0.18 .. 0.57 | 0.076 |
| wind | 1.33 | 1.06 .. 1.57 | 0.045 |
| current | 0.39 | 0.31 .. 0.47 | 0.089 |

| predicted weather change (kn) | observed (kn) | n |
|---|---|---|
| -0.17 | -0.117 | 3984 |
| -0.043 | -0.025 | 3984 |
| -0.014 | -0.005 | 3984 |
| -0.003 | 0.0 | 3984 |
| 0.004 | 0.01 | 3984 |
| 0.016 | 0.012 | 3983 |
| 0.045 | 0.038 | 3983 |
| 0.165 | 0.101 | 3983 |

## Between legs (a whole leg against the same ship's calm legs)

- legs kept: 4445 since 2026-12-18T12:36Z; rough-sea legs used: 171 (matched on draught: 171, skipped at another load: 111)

| seas | ships | observed | model | observed / model (95%) |
|---|---|---|---|---|
| head or bow | 72 | -8.2% | -6.7% | 1.23 (0.78 .. 2.14) |
| beam or following | 34 | -1.6% | -1.8% | - |

| storm | head-sea ships | observed / model (95%) |
|---|---|---|
| 2026-12-19 .. 2026-12-19 | 4 | too few ships |
| 2026-12-25 .. 2026-12-29 | 68 | 1.38 (0.89 .. 2.44) |

## Verdict
- between legs, head or bow seas: ships slowed -8.2% against the model's -6.7% (~1.23x, 95% 0.78..2.14; 72 ships, 1 storm with enough ships): wait for a second storm before changing the model
- between legs, beam or following seas: ships slowed -1.6% against the model's -1.8% (34 ships)
- within a leg, waves: model too strong, real effect ~0.38 x model (95% 0.18..0.57)
- within a leg, wind: model too weak, real effect ~1.33 x model (95% 1.06..1.57)
- within a leg, current: model too strong, real effect ~0.39 x model (95% 0.31..0.47)
- whole model as it is: explains 1.8% of within-leg speed changes (b=0.57, 95% 0.49..0.66)
- within a leg ships mostly hold the speed they chose for it: these figures show how ships react to short changes, not how much a whole leg slows (see 'between legs')

Sources: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY; E.U. Copernicus Marine Service Information
