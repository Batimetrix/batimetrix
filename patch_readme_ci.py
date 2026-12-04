p = 'README.md'
s = open(p, encoding='utf-8-sig').read()
def rep(old, new, label):
    global s
    print(('OK ' if old in s else 'MISS ') + label)
    s = s.replace(old, new, 1)

ci = """### Uncertainty: days as independent samples

Consecutive AIS positions are correlated, so per-position statistics overstate precision. A more
conservative view treats each analysed day (one per month) as one independent sample and computes
95% confidence intervals across the 11 days (t-distribution, 10 degrees of freedom):

| Quantity | Mean of days | 95% CI |
|---|---|---|
| Slope, Florida Straits | 0.61 | 0.52 to 0.71 |
| Slope, Cape Hatteras | 0.82 | 0.61 to 1.03 |
| Speed variance reduction (cross-validated), Florida Straits | 15.9% | 11.5% to 20.3% |
| Speed variance reduction (cross-validated), Cape Hatteras | 23.4% | 11.6% to 35.1% |

None of the intervals includes zero.

### 4. Fuel tests: FuelCast dataset"""
rep('### 4. Fuel tests: FuelCast dataset', ci, 'CI table')
rep('- Surface currents: OSCAR v2.0 Near Real Time, Earth & Space Research / NASA PO.DAAC,\n  doi:10.5067/OSCAR-25N20.',
    '- Surface currents: Dohan, K. (2021). Ocean Surface Current Analyses Real-time (OSCAR) Surface\n'
    '  Currents, Near Real Time 0.25 Degree (Version 2.0). Earth & Space Research / NASA PO.DAAC.\n'
    '  doi:10.5067/OSCAR-25N20 (accessed November 2026).', 'OSCAR citation')
open(p, 'w', encoding='utf-8').write(s)
