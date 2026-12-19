"""Brazil: waiting-to-berth ledger from ANTAQ port statistics.

Where do ships wait in Brazil, how much, and what would arriving on time be worth?

Source: Cunha, D. R. (2026). Brazil Port Data: consolidated ANTAQ port statistics, 2010-2026
(v1.0.1). Zenodo, https://doi.org/10.5281/zenodo.23158267 - github.com/darlianecunha/
antaq-port-statistics. Aggregated from ANTAQ's Estatistico Aquaviario. Licence: Open Database
License (ODbL) 1.0, so the table this script writes is ODbL too (attribution, share-alike).
ANTAQ is not responsible for the aggregation.

Per installation (port or private terminal, ANTAQ code) and year:
  berthings N, mean time from arrival at the anchorage to berthing W (t_espera_atracacao_h),
  ship-days waiting = N * W / 24.
  sea share = (deep-sea + cabotage tonnes) / all tonnes, 2023-2025: >= 0.85 sea port,
  0.3-0.85 mixed (river terminals where barges and ocean ships share the berths), else inland
  (barge and river traffic, e.g. Corumba, Porto Velho). Berthings are not split by navigation
  type in the aggregate, so the fuel estimate counts sea ports only.
Just-in-time value for sea ports: a ship that knows its wait sails the last S hours slower
(latam_common.jit_saving), with waits spread exponentially around the published mean.
Two horizons: S = 24 h (the IMO GIA's 24-hour scenario) and S = 96 h (a line-up known four
days ahead). Reference ship: MRV 2025 median bulk carrier (most of Brazil's tonnage is bulk).
The money (time at a day rate, fuel at a price) is worked out on the page, where each user
sets their own rates.

Usage: python brazil_waiting.py --src antaq-port-statistics --out latambranch/brazil
"""
import argparse
import os
import subprocess
from datetime import datetime, timezone

import pandas as pd

import latam_common as lc

HORIZONS_H = (24, 96)
SEA_MIN_SHARE = 0.85
INLAND_MAX_SHARE = 0.3
TOP_N = 40
SOURCE = {
    "name": "Brazil Port Data: consolidated ANTAQ port statistics, 2010-2026 (Cunha 2026)",
    "doi": "https://doi.org/10.5281/zenodo.23158267",
    "repo": "https://github.com/darlianecunha/antaq-port-statistics",
    "origin": "ANTAQ, Estatistico Aquaviario (open data)",
    "license": "ODbL-1.0",
    "note": "Derived database under the Open Database License 1.0. ANTAQ is not responsible "
            "for the aggregation.",
}


def load(src):
    d = os.path.join(src, "data")
    times = pd.read_csv(os.path.join(d, "port_times_by_installation_2010_2026.csv"))
    berth = pd.read_csv(os.path.join(d, "berthings_by_installation_2010_2026.csv"))
    cargo = pd.read_csv(os.path.join(d, "cargo_by_installation_2010_2026.csv"))
    nav = pd.read_csv(os.path.join(d, "cargo_by_navigation_detail_2010_2026.csv"))
    inst = pd.read_csv(os.path.join(d, "installations_2023_2025.csv"))
    return times, berth, cargo, nav, inst


def names(cargo, inst):
    """ANTAQ code -> installation name, matched on 2025 tonnes (the names file has no codes)."""
    c25 = cargo[cargo.ano == 2025].copy()
    c25["k"] = c25.toneladas.round(0).astype("int64")
    i = inst.dropna(subset=["tonnes_2025"]).copy()
    i["k"] = i.tonnes_2025.round(0).astype("int64")
    dup = i.k.duplicated(keep=False) | i.k.isin(c25.k[c25.k.duplicated(keep=False)])
    m = c25.merge(i[~dup][["k", "installation"]], on="k", how="inner")
    return dict(zip(m.codigo, m.installation))


def sea_share(nav, years):
    n = nav[nav.ano.isin(years)]
    tot = n.groupby("codigo").toneladas.sum()
    sea = n[n.navegacao.isin(["Longo Curso", "Cabotagem"])].groupby("codigo").toneladas.sum()
    return (sea.reindex(tot.index).fillna(0) / tot.where(tot > 0)).fillna(0.0)


def build(src, now=None):
    now = now or datetime.now(timezone.utc)
    times, berth, cargo, nav, inst = load(src)
    df = times.merge(berth, on=["ano", "complexo", "codigo"], how="inner")
    df = df.merge(cargo, on=["ano", "complexo", "codigo"], how="left")
    df = df[(df.atracacoes > 0) & df.t_espera_atracacao_h.notna()].copy()
    df["ship_h"] = df.t_espera_atracacao_h.clip(lower=0) * df.atracacoes
    full_years = sorted(y for y in df.ano.unique() if y < 2026)
    latest = int(full_years[-1])
    share = sea_share(nav, [latest - 2, latest - 1, latest])
    df["sea_share"] = df.codigo.map(share).fillna(0.0)
    df["sea"] = df.sea_share >= SEA_MIN_SHARE
    df["kind"] = ["sea" if x >= SEA_MIN_SHARE else "inland" if x < INLAND_MAX_SHARE else "mixed"
                  for x in df.sea_share]
    nm = names(cargo, inst)

    kg, vref, ref_label = lc.REF_SHIPS["bulk"]

    def jit_per_call(w):
        return {str(s): round(lc.expected_saving(w, s, kg, vref), 3) for s in HORIZONS_H}

    nat = []
    for y in full_years + [2026]:
        g = df[df.ano == y]
        if g.empty:
            continue
        s = g[g.sea]
        row = {"year": int(y), "partial": bool(y == 2026),
               "berthings_all": int(g.atracacoes.sum()), "ship_days_all": round(g.ship_h.sum() / 24, 0),
               "berthings_sea": int(s.atracacoes.sum()), "ship_days_sea": round(s.ship_h.sum() / 24, 0)}
        row["mean_wait_h_sea"] = round(s.ship_h.sum() / max(1, s.atracacoes.sum()), 1)
        fuel = {str(h): 0.0 for h in HORIZONS_H}
        for _, r in s.iterrows():
            for h, v in jit_per_call(r.t_espera_atracacao_h).items():
                fuel[h] += v * r.atracacoes
        row["jit_fuel_t_sea"] = {h: round(v, 0) for h, v in fuel.items()}
        nat.append(row)

    cur = df[df.ano == latest].sort_values("ship_h", ascending=False)
    ports = []
    for _, r in cur.head(TOP_N).iterrows():
        hist = df[df.codigo == r.codigo].sort_values("ano")
        ports.append({
            "code": r.codigo, "complex": r.complexo, "name": nm.get(r.codigo),
            "public_port": bool(r.org == 1), "sea": bool(r.sea), "kind": r.kind,
            "sea_share": round(float(r.sea_share), 2),
            "year": latest, "berthings": int(r.atracacoes), "wait_h": round(float(r.t_espera_atracacao_h), 1),
            "ship_days": round(float(r.ship_h) / 24, 0),
            "tonnes": None if pd.isna(r.toneladas) else round(float(r.toneladas), 0),
            "jit_fuel_t_per_call": jit_per_call(float(r.t_espera_atracacao_h)) if r.sea else None,
            "history": [[int(h.ano), round(float(h.t_espera_atracacao_h), 1), int(h.atracacoes)]
                        for _, h in hist.iterrows()],
        })
    share_top = cur.head(TOP_N).ship_h.sum() / max(1.0, cur.ship_h.sum())
    return {
        "issued_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "latest_full_year": latest,
        "source": SOURCE,
        "method": {
            "wait": "t_espera_atracacao_h: mean hours from arrival at the anchorage to berthing, per installation and year",
            "sea_port": f"deep-sea + cabotage share of tonnes {latest - 2}-{latest} >= {SEA_MIN_SHARE} "
                        f"(mixed from {INLAND_MAX_SHARE}, inland below)",
            "jit": "fuel saved if the ship sails its last S hours slower instead of waiting; V' = V*S/(S+W), "
                   "never below 0.7 V; propulsion fuel per mile ~ speed^2; waits spread exponentially "
                   "around the published mean",
            "horizons_h": list(HORIZONS_H),
            "ref_ship": {"type": "bulk", "label": ref_label, "kg_per_nm": kg, "vref_kn": vref},
            "caveats": ["Means only: no per-ship waits, so the spread is assumed.",
                        "Some waits have causes a slower ship cannot change (cargo not ready, weather, "
                        "tides, berth maintenance, documents).",
                        "Charter terms often reward arriving first (laytime starts at NOR), which is why "
                        "ships race and then wait."],
        },
        "ref_ships": {k: {"kg_per_nm": v[0], "vref_kn": v[1], "label": v[2]} for k, v in lc.REF_SHIPS.items()},
        "national": nat,
        "ports": ports,
        "top_share_of_ship_days": round(float(share_top), 3),
    }


def git_rev(src):
    try:
        return subprocess.run(["git", "-C", src, "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=10).stdout.strip() or None
    except Exception:  # noqa
        return None


def readme(rep):
    n = {r["year"]: r for r in rep["national"]}
    y = rep["latest_full_year"]
    r = n[y]
    lines = [
        "# Brazil waiting-to-berth ledger", "",
        f"Issued {rep['issued_utc']}. Latest full year {y}.", "",
        f"- Sea ports: {r['berthings_sea']:,} berthings, {r['ship_days_sea']:,.0f} ship-days at anchor "
        f"({r['ship_days_sea'] / 365:,.0f} ship-years), mean {r['mean_wait_h_sea']} h per call.",
        f"- All installations: {r['berthings_all']:,} berthings, {r['ship_days_all']:,.0f} ship-days.",
        f"- Just-in-time fuel (reference bulk carrier): {r['jit_fuel_t_sea']['24']:,.0f} t with a 24 h "
        f"horizon, {r['jit_fuel_t_sea']['96']:,.0f} t with 96 h.", "",
        "| Port | Code | Berthings | Mean wait h | Ship-days |", "|---|---|---:|---:|---:|"]
    for p in rep["ports"][:20]:
        lines.append(f"| {p['name'] or p['complex']} | {p['code']} | {p['berthings']:,} | {p['wait_h']} | "
                     f"{p['ship_days']:,.0f} |")
    lines += ["", f"Source: {SOURCE['name']}, {SOURCE['doi']}. {SOURCE['note']}",
              "This table is made available under the Open Database License: "
              "https://opendatacommons.org/licenses/odbl/1-0/", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="clone of darlianecunha/antaq-port-statistics")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rep = build(a.src)
    rep["source"]["commit"] = git_rev(a.src)
    os.makedirs(a.out, exist_ok=True)
    lc.write_json(os.path.join(a.out, "latest.json"), rep)
    with open(os.path.join(a.out, "README.md"), "w", encoding="utf-8") as f:
        f.write(readme(rep))
    r = [x for x in rep["national"] if x["year"] == rep["latest_full_year"]][0]
    print(f"Brazil {rep['latest_full_year']}: sea ports {r['berthings_sea']:,} berthings, "
          f"{r['ship_days_sea']:,.0f} ship-days waiting (mean {r['mean_wait_h_sea']} h); "
          f"JIT fuel {r['jit_fuel_t_sea']['24']:,.0f} t (24 h) / {r['jit_fuel_t_sea']['96']:,.0f} t (96 h)")
    for p in rep["ports"][:12]:
        print(f"  {p['code']:8s} {(p['name'] or p['complex'])[:38]:38s} {p['kind']:6s} "
              f"N={p['berthings']:5d} W={p['wait_h']:6.1f} h  ship-days={p['ship_days']:8,.0f}")


if __name__ == "__main__":
    main()
