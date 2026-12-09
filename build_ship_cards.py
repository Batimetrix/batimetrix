"""
Batimetrix: build the compact 'ship card' dataset from EU MRV 2018-2025.
Output: ship_cards.csv.gz  (one row per ship and year), read by the site's /api/ship/<imo>.

Columns
  imo, name, type, year
  speed_kn      average speed at sea (distance / time at sea)
  fuel_day      fuel per sea-day (t), EU at-berth share removed
  fuel_t        total reported fuel (t)
  size_t        DWT carried (general cargo) or average cargo mass (others), if reported
  peers_n       ships of the same type, year and size class
  better_than   % of peers this ship beats on speed-normalised fuel (100 = best)
  trend_pct     speed-normalised fuel vs the ship's OWN multi-year average (%),
                fleet-wide year effects removed (+ = worse than its usual)

Source: EU MRV public emission reports, European Commission / EMSA THETIS-MRV
(reuse under the Commission's reuse policy, CC BY 4.0; derived and aggregated by Batimetrix).
Usage: python build_ship_cards.py <mrv files...>
"""
import sys

import numpy as np
import pandas as pd

from mrv_multi import CANDS, B

MIN_PEERS = 20


def load(path):
    df = pd.read_excel(path, header=2)
    year = int(pd.to_numeric(df["Reporting Period"], errors="coerce").mode()[0])
    cols = {"name": "Name"}
    for k, names in CANDS.items():
        if k == "h" and year <= 2023:
            names = names[1:] + names[:1]
        cols[k] = next(n for n in names if n in df.columns)
    d = pd.DataFrame({k: df[v] for k, v in cols.items()})
    for k in cols:
        if k not in ("type", "name"):
            d[k] = pd.to_numeric(d[k], errors="coerce")
    d["type"] = d["type"].astype(str).str.strip()
    d["name"] = d["name"].astype(str).str.strip()
    d = d[(d.h > 1000) & (d.fuel > 0) & (d.fpd > 0) & d.imo.notna()].copy()
    d["v"] = d.fuel * 1000 / d.fpd / d.h
    d = d[(d.v > 5) & (d.v < 25)]
    bf = (d.berth / d.co2).clip(0, .5).fillna(0)
    d["fd"] = d.fuel * (1 - bf) / (d.h / 24)
    dwt = d.fpd * 1000 / d.fdwt
    cargo = d.fpd * 1000 / d.fm
    d["size"] = dwt.where(np.isfinite(dwt) & (dwt > 0), cargo)
    d.loc[~np.isfinite(d["size"]) | (d["size"] <= 0), "size"] = np.nan
    d = d[(d.fd >= 0.5) & (d.fd <= 400)]          # drop obvious reporting errors
    d["year"] = year
    return d


def main():
    P = pd.concat([load(f) for f in sys.argv[1:]], ignore_index=True)
    P["imo"] = P["imo"].astype(int)
    P = P.drop_duplicates(["imo", "year"])

    # peer groups: type x year x size quintile (within type-year)
    def qbin(s):
        if s.notna().sum() < 5 * MIN_PEERS:
            return pd.Series(0, index=s.index)
        return pd.qcut(s.rank(method="first"), 5, labels=False)
    P["sbin"] = P.groupby(["type", "year"])["size"].transform(qbin).fillna(-1)
    g = P.groupby(["type", "year", "sbin"])
    vref = g["v"].transform("median")
    P["idx"] = P.fd / (B + (1 - B) * (P.v / vref) ** 3)
    P["peers_n"] = g["idx"].transform("count")
    P["better_than"] = 100 * (1 - g["idx"].rank(pct=True))
    P.loc[P.peers_n < MIN_PEERS, "better_than"] = np.nan

    # time trend for the same ship: normalise to the ship's own median speed,
    # remove the type's fleet median of that year
    vs = P.groupby("imo")["v"].transform("median")
    lt = np.log(P.fd / (B + (1 - B) * (P.v / vs) ** 3))
    lt = lt - lt.groupby([P.type, P.year]).transform("median")
    lt = lt - lt.groupby(P.imo).transform("mean")     # vs the ship's own average
    P["trend_pct"] = 100 * (np.exp(lt) - 1)

    out = pd.DataFrame({
        "imo": P.imo, "name": P.name, "type": P.type, "year": P.year,
        "speed_kn": P.v.round(1), "fuel_day": P.fd.round(1), "fuel_t": P.fuel.round(0),
        "size_t": P["size"].round(-2), "peers_n": P.peers_n.astype(int),
        "better_than": P.better_than.round(0), "trend_pct": P.trend_pct.round(1),
    }).sort_values(["imo", "year"])
    out.to_csv("ship_cards.csv.gz", index=False, compression="gzip")
    print(f"Yazildi: ship_cards.csv.gz | {len(out)} satir, {out.imo.nunique()} gemi, "
          f"yillar {out.year.min()}-{out.year.max()}")


if __name__ == "__main__":
    main()
