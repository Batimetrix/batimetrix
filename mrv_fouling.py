"""
Batimetrix: search for the hull-fouling 'sawtooth' in EU MRV 2018-2025.
Same ship (IMO) across years, speed-normalised fuel index, fleet-year effects removed.
Event study around large one-year improvements (likely dry-dock / hull cleaning):
  fouling hypothesis -> index RISES gradually for several years before the drop
                        and rises again afterwards
  pure noise         -> only the year just before the drop is high (regression to mean)
Usage: python mrv_fouling.py <mrv files...>
"""
import sys
import numpy as np
import pandas as pd
sys.path.insert(0, __import__("os").path.dirname(__file__))
from mrv_multi import load, B

files = sys.argv[1:]
P = pd.concat([load(f) for f in files], ignore_index=True)
P = P.dropna(subset=["imo"])
P["imo"] = P["imo"].astype(int)
# one type per ship
P = P[P.groupby("imo")["type"].transform(lambda s: s.nunique()) == 1]
vmed = P.groupby("imo")["v"].transform("median")
P = P[(P.v - vmed).abs() <= 0.15 * vmed]                      # similar speeds only
P["idx"] = np.log(P.fd / (B + (1 - B) * (P.v / vmed[P.index]) ** 3))
P["idx"] -= P.groupby(["type", "year"])["idx"].transform("median")   # fleet-year effect
P["r"] = P["idx"] - P.groupby("imo")["idx"].transform("mean")        # ship's own level
cnt = P.groupby("imo")["year"].transform("count")
P = P[cnt >= 6]
print(f"Gemi: {P.imo.nunique()} (>=6 yil verisi), gozlem: {len(P)}")

W = P.pivot_table(index="imo", columns="year", values="r")
years = list(W.columns)

def event_study(W, thresh=-0.10, win=3):
    rows = []
    for imo, s in W.iterrows():
        for t in years:
            if t - 1 not in s or t not in s:
                continue
            if np.isnan(s[t]) or np.isnan(s[t - 1]):
                continue
            if s[t] - s[t - 1] <= thresh:
                rel = {k: s.get(t + k, np.nan) for k in range(-win, win + 1)}
                rows.append(rel)
    return pd.DataFrame(rows)

E = event_study(W)
full = E.dropna(subset=[-3, -2, -1, 0])
print(f"\nBuyuk iyilesme olayi (>=~%10 tek yilda): {len(E)} | -3..0 penceresi tam: {len(full)}")
print("Olay etrafinda ortalama sapma (log, ~%):")
for k in range(-3, 4):
    col = E[k].dropna()
    print(f"  t{k:+d}: {100*col.mean():+6.1f}%  (n={len(col)})")

# placebo: shuffle each ship's years -> same noise, no time order
rng = np.random.default_rng(0)
Ws = W.apply(lambda s: pd.Series(rng.permutation(s.values), index=s.index), axis=1)
Es = event_study(Ws)
print("\nPlasebo (yillar karistirilmis, zaman sirasi yok):")
for k in range(-3, 4):
    col = Es[k].dropna()
    print(f"  t{k:+d}: {100*col.mean():+6.1f}%  (n={len(col)})")

# slope before the event: t-3 -> t-1 (fouling predicts > 0)
def pre_slope(E):
    d = E.dropna(subset=[-3, -1])
    return 100 * (d[-1] - d[-3]).mean(), len(d)
print("\nOlay oncesi egim (t-3 -> t-1): gercek {:+.1f}% (n={}), plasebo {:+.1f}% (n={})".format(*pre_slope(E), *pre_slope(Es)))
post = E.dropna(subset=[0, 2]); posts = Es.dropna(subset=[0, 2])
print("Olay sonrasi egim (t0 -> t+2): gercek {:+.1f}% (n={}), plasebo {:+.1f}% (n={})".format(
    100*(post[2]-post[0]).mean(), len(post), 100*(posts[2]-posts[0]).mean(), len(posts)))
E.to_csv("mrv_fouling_events.csv", index=False)

# ---- significance: gradual drift between events vs 200 shuffled placebos ----
def drift_stat(E):
    a = E.dropna(subset=[-3, -2]); b = E.dropna(subset=[1, 3])
    pre = (a[-2] - a[-3]).mean()            # 1 year, before the spike
    post = (b[3] - b[1]).mean() / 2         # per year, after the event
    return 100 * pre, 100 * post

real_pre, real_post = drift_stat(E)
null = []
for i in range(200):
    rng = np.random.default_rng(100 + i)
    Wi = W.apply(lambda s: pd.Series(rng.permutation(s.values), index=s.index), axis=1)
    null.append(drift_stat(event_study(Wi)))
null = np.array(null)
p_pre = (null[:, 0] >= real_pre).mean()
p_post = (null[:, 1] >= real_post).mean()
print(f"\nYavas kotulesme (yil basina), olaydan once:  gercek {real_pre:+.2f}% | plasebo ort {null[:,0].mean():+.2f}% "
      f"[%95: {np.percentile(null[:,0],2.5):+.2f}..{np.percentile(null[:,0],97.5):+.2f}] | p={p_pre:.3f}")
print(f"Yavas kotulesme (yil basina), olaydan sonra: gercek {real_post:+.2f}% | plasebo ort {null[:,1].mean():+.2f}% "
      f"[%95: {np.percentile(null[:,1],2.5):+.2f}..{np.percentile(null[:,1],97.5):+.2f}] | p={p_post:.3f}")
