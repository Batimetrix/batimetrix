p = 'README.md'
s = open(p, encoding='utf-8-sig').read()
def rep(old, new, label):
    global s
    print(('OK ' if old in s else 'MISS ') + label)
    s = s.replace(old, new, 1)

rep('(by 3-27%; largest where currents were strongest).',
    '(by 3-27%; largest where currents were strongest).\n'
    '- **Robustness:** the SSH-derived geostrophic current alone gives the same result as the total\n'
    '  current. About three quarters of the gain remains with one-year-old currents (the Gulf Stream is\n'
    '  persistent); day-specific satellite data adds about 5 points (22 days, 95% CI 1 to 10).', 'key results')

sec = """They do not yet measure fuel savings from using Batimetrix.

### 5. Robustness: geostrophic currents and a placebo test

Same AIS days, vessels and method as sections 1-3, with three current fields (code:
`validation/validate_tests.py`; tables: `validation/tests_florida_2025.csv`,
`validation/tests_hatteras_2025.csv`):

| Current used | Florida Straits | Cape Hatteras |
|---|---|---|
| Total OSCAR current (u, v), same day | 15.9% | 23.4% |
| Geostrophic OSCAR current only (ug, vg; from sea surface height), same day | 15.8% | 23.1% |
| Placebo: total current from the same date one year earlier | 11.7% | 16.9% |

Values are mean leave-one-day-out reductions in within-vessel speed variance.

- **Geostrophic vs total:** almost identical in both regions, so the signal comes from the sea
  surface height (altimetry) part of the current. The Gulf Stream is mainly geostrophic; regions
  dominated by wind-driven currents may differ.
- **Placebo:** currents from one year earlier keep about 72-73% of the gain, so most of the effect
  comes from the persistent position of the Gulf Stream. Same-day data was better on 14 of 22 days;
  the extra gain was 4.2 points in Florida (95% CI -0.4 to 8.9) and 6.4 points at Hatteras (-1.9 to
  14.8), and 5.3 points for both regions together (1.0 to 9.7, p of about 0.02). The two regions share
  dates and the same current system, so the combined interval is somewhat optimistic. The largest
  differences occurred on 15 September, when the one-year-old currents failed in both regions.
- **Implication:** live satellite currents add value beyond a climatological current map, but in a
  persistent current that added value is modest and concentrated on unusual days."""
rep('They do not yet measure fuel savings from using Batimetrix.', sec, 'section 5')
open(p, 'w', encoding='utf-8').write(s)
