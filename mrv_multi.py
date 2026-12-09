"""
Batimetrix: multi-year EU MRV analysis.
  1) per-year calibration of the 15 vessel profiles (same method as the site)
  2) same ship across years (IMO match): speed-normalised fuel change

Usage: python mrv_multi.py file2024.xlsx file2025.xlsx [...]
"""
import re
import sys

import numpy as np
import pandas as pd

B = 0.15
PROFILES = {  # name: (types, size field, range, ref speed, site fuel)
    "Aframax Tanker": (["Oil tanker"], "cargo", (55e3, 80e3), 13, 45),
    "Suezmax Tanker": (["Oil tanker"], "cargo", (80e3, 110e3), 13, 46),
    "MR Product Tanker": (["Oil tanker", "Chemical tanker"], "cargo", (22e3, 35e3), 13, 30),
    "ULCC Tanker": (["Oil tanker"], "cargo", (200e3, 1e9), 13, 95),
    "Supramax Bulk": (["Bulk carrier"], "cargo", (28e3, 40e3), 13, 29),
    "Panamax Bulk": (["Bulk carrier"], "cargo", (40e3, 55e3), 13, 31),
    "VLOC Valemax": (["Bulk carrier"], "cargo", (180e3, 1e9), 13, 65),
    "ULCV Container": (["Container ship"], "cargo", (90e3, 1e9), 17, 132),
    "Feeder Container": (["Container ship"], "cargo", (5e3, 12e3), 15, 34),
    "VLCC Tanker": (["Oil tanker"], "cargo", (130e3, 200e3), 13, 70),
    "Panamax Container": (["Container ship"], "cargo", (20e3, 40e3), 16, 76),
    "Capesize Bulk": (["Bulk carrier"], "cargo", (80e3, 130e3), 13, 53),
    "LNG Carrier": (["LNG carrier"], None, None, 17, 90),
    "Handy Bulk": (["Bulk carrier"], "cargo", (15e3, 25e3), 13, 23),
    "Black Sea Cargo": (["General cargo ship"], "dwt", (5e3, 12e3), 12, 16),
}
# exact column names, newest format first (2024+), then 2020-2023, then 2018-2019
CANDS = {
    "imo": ["IMO Number"],
    "type": ["Ship type"],
    "fuel": ["Total fuel consumption [m tonnes]"],
    "h": ["Time spent at sea [hours]", "Annual Time spent at sea [hours]",
          "Annual Total time spent at sea [hours]"],
    "fpd": ["Fuel consumption per distance [kg / n mile]",
            "Annual average Fuel consumption per distance [kg / n mile]"],
    "fm": ["Fuel consumption per transport work (mass) [g / m tonnes · n miles]",
           "Annual average Fuel consumption per transport work (mass) [g / m tonnes · n miles]"],
    "fdwt": ["Fuel consumption per transport work (dwt) [g / dwt carried · n miles]",
             "Annual average Fuel consumption per transport work (dwt) [g / dwt carried · n miles]"],
    "berth": ["CO₂ emissions which occurred within ports under a MS jurisdiction at berth [m tonnes]"],
    "co2": ["Total CO₂ emissions [m tonnes]"],
}


def load(path):
    df = pd.read_excel(path, header=2)
    year = int(pd.to_numeric(df["Reporting Period"], errors="coerce").mode()[0])
    cols = {}
    for k, names in CANDS.items():
        if k == "h" and year <= 2023:      # older files: prefer the annual total
            names = names[1:] + names[:1]
        hit = next((n for n in names if n in df.columns), None)
        if hit is None:
            raise SystemExit(f"{path}: sutun yok -> {k}")
        cols[k] = hit
    d = pd.DataFrame({k: df[v] for k, v in cols.items()})
    for k in cols:
        if k != "type":
            d[k] = pd.to_numeric(d[k], errors="coerce")
    d["type"] = d["type"].astype(str).str.strip()
    d = d[(d.h > 1000) & (d.fuel > 0) & (d.fpd > 0)].copy()
    d["v"] = d.fuel * 1000 / d.fpd / d.h
    d = d[(d.v > 5) & (d.v < 25)]
    bf = (d.berth / d.co2).clip(0, .5).fillna(0)
    d["fd"] = d.fuel * (1 - bf) / (d.h / 24)
    d["dwt"] = d.fpd * 1000 / d.fdwt
    d["cargo"] = d.fpd * 1000 / d.fm
    d["year"] = year
    return d


def select(d, prof):
    ts, f, r, vr, _ = PROFILES[prof]
    s = d[d.type.isin(ts)]
    if f:
        s = s[s[f].between(*r)]
    return s


def calib(s, vr, w=0.15):
    b = s[(s.v - vr).abs() <= w * vr]
    if len(b) < 30:
        b = s[(s.v - vr).abs() <= 0.20 * vr]
    if len(b) < 30:
        return len(b), np.nan
    return len(b), float((b.fd / (B + (1 - B) * (b.v / vr) ** 3)).median())


def main():
    data = [load(p) for p in sys.argv[1:]]
    data.sort(key=lambda d: int(d.year.iloc[0]))
    years = [int(d.year.iloc[0]) for d in data]
    print("Yillar:", years, "| gecerli gemi:", [len(d) for d in data])

    # 1) calibration per year
    print("\n1) PROFIL KALIBRASYONU (t/gun, referans hizda; n<30 -> '-')")
    hdr = f"{'Profil':<20}{'site':>6}" + "".join(f"{y:>12}" for y in years) + f"{'fark':>8}"
    print(hdr)
    rows = []
    for prof, (_, _, _, vr, site) in PROFILES.items():
        vals = [calib(select(d, prof), vr) for d in data]
        cells = "".join(f"{v:>7.1f}(n{n:<3})" if not np.isnan(v) else f"{'-':>7}(n{n:<3})" for n, v in vals)
        ok = [v for _, v in vals if not np.isnan(v)]
        spread = (max(ok) / min(ok) - 1) * 100 if len(ok) > 1 else np.nan
        print(f"{prof:<20}{site:>6}{cells}{spread:>7.0f}%")
        rows.append([prof, site] + [v for _, v in vals] + [n for n, _ in vals])

    # 2) same ships across consecutive years
    print("\n2) AYNI GEMI, ARDISIK YILLAR (hiz etkisi cikarilmis yakit degisimi)")
    print("   gosterge = deniz gunu yakiti / (B + (1-B)*(v/12)^3)  -> hizdan bagimsiz 'verim'")
    pair_rows = []
    for a, b in zip(data[:-1], data[1:]):
        m = a.merge(b, on="imo", suffixes=("_a", "_b"))
        m = m[(m.type_a == m.type_b) & ((m.v_a - m.v_b).abs() <= 1.5)]  # similar speeds only
        ia = m.fd_a / (B + (1 - B) * (m.v_a / 12) ** 3)
        ib = m.fd_b / (B + (1 - B) * (m.v_b / 12) ** 3)
        ch = (ib / ia - 1) * 100
        ch = ch[np.isfinite(ch)]
        ya, yb = int(a.year.iloc[0]), int(b.year.iloc[0])
        print(f"   {ya}->{yb}: eslesen gemi {len(ch)} | medyan degisim {ch.median():+.1f}% | "
              f"%10 ustu kotulesen {100 * (ch > 10).mean():.0f}% | %10 ustu iyilesen {100 * (ch < -10).mean():.0f}%")
        pair_rows.append(pd.DataFrame({"imo": m.imo, "type": m.type_a, "year_a": ya, "year_b": yb,
                                       "v_a": m.v_a, "v_b": m.v_b, "change_pct": ch}))
    if pair_rows:
        pd.concat(pair_rows).to_csv("mrv_pairs.csv", index=False)
    cols = ["profile", "site"] + [f"fuel_{y}" for y in years] + [f"n_{y}" for y in years]
    pd.DataFrame(rows, columns=cols).to_csv("mrv_multi_calibration.csv", index=False)
    print("\nKaydedildi: mrv_multi_calibration.csv, mrv_pairs.csv")
    print("Kaynak: EU MRV public emission reports (EMSA THETIS-MRV)")


if __name__ == "__main__":
    main()
