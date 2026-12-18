"""
Batimetrix - Ship object: verified fuel data per ship from the EU MRV publications.

Reads the EMSA THETIS-MRV "Publication of information" files (one .xlsx per reporting
year, downloadable at https://mrv.emsa.europa.eu/#public/emission-report) and writes one
small table, one row per ship (IMO) and year:

    imo, year, version, ship_type, ice_class, fuel_t, co2_t, ets_co2_t, sea_h,
    fuel_kg_nm, fuel_kg_nm_laden

  fuel_kg_nm        annual average fuel consumption per distance (kg / n mile)
  fuel_kg_nm_laden  the same on laden voyages
  ets_co2_t         CO2 to be reported under the EU ETS directive (2024 onwards)
  version           the publication version in the file name, e.g. v107-08122026
Only the "Full ERs" sheet is used (partial reports are left out). Values the file marks
as N/A or "Division by zero!" are left empty.

Source: EMSA THETIS-MRV / European Commission, EU MRV publication of information.
EMSA allows reproduction provided the source is acknowledged.

Usage:  python build_mrv_table.py --src "C:\\path\\to\\mrv_files" --out reference/mrv_ships.csv.gz
Needs openpyxl (local tool; not in requirements.txt).
"""
import argparse
import csv
import glob
import gzip
import io
import os
import re

import openpyxl

FIELDS = ["imo", "year", "version", "ship_type", "ice_class", "fuel_t", "co2_t", "ets_co2_t",
          "sea_h", "fuel_kg_nm", "fuel_kg_nm_laden"]

# output field -> header patterns, tried in order (names changed between years)
PATTERNS = {
    "imo": [r"^IMO Number$"],
    "ship_type": [r"^Ship type$"],
    "ice_class": [r"^Ice Class$"],
    "fuel_t": [r"^Total fuel consumption \[m tonnes\]$"],
    "co2_t": [r"^Total CO.? emissions \[m tonnes\]$"],
    "ets_co2_t": [r"^CO2 emissions to be reported under Directive 2003/87/EC"],
    "sea_h": [r"^Annual (Total )?[Tt]ime spent at sea \[hours\]$", r"^Time spent at sea \[hours\]$"],
    "fuel_kg_nm": [r"^Annual average Fuel consumption per distance \[kg / n mile\]$",
                   r"^Fuel consumption per distance \[kg / n mile\]$"],
    "fuel_kg_nm_laden": [r"^Fuel consumption per distance on laden voyages \[kg / n mile\]$"],
}
ROUND = {"fuel_t": 1, "co2_t": 1, "ets_co2_t": 1, "sea_h": 0, "fuel_kg_nm": 1, "fuel_kg_nm_laden": 1}


def _num(x, nd):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return ""
    if v != v or v < 0:
        return ""
    return round(v, nd) if nd else int(round(v))


def columns(header):
    """Position of each output field in this file's header (first match wins)."""
    pos = {}
    for key, pats in PATTERNS.items():
        for p in pats:
            hits = [i for i, h in enumerate(header) if re.search(p, h)]
            if hits:
                pos[key] = hits[0]
                break
    return pos


def read_file(path):
    name = os.path.basename(path)
    m = re.search(r"(20\d\d)-(v\d+)-(\d{8})", name)
    year, version = (int(m.group(1)), f"{m.group(2)}-{m.group(3)}") if m else (None, "")
    wb = openpyxl.load_workbook(path, read_only=True)
    sheet = next((s for s in wb.sheetnames if "Full" in s), wb.sheetnames[0])
    ws = wb[sheet]
    header, pos, rows = None, None, []
    for r in ws.iter_rows(values_only=True):
        if header is None:
            cells = ["" if c is None else str(c).strip() for c in r]
            if "IMO Number" in cells:
                header = cells
                pos = columns(header)
                missing = [k for k in ("imo", "fuel_t", "fuel_kg_nm") if k not in pos]
                if missing:
                    raise SystemExit(f"{name}: columns not found: {missing}")
            continue
        imo = r[pos["imo"]]
        try:
            imo = int(str(imo).strip())
        except (TypeError, ValueError):
            continue
        row = {"imo": imo, "year": year, "version": version}
        for key in ("ship_type", "ice_class"):
            row[key] = str(r[pos[key]]).strip() if key in pos and r[pos[key]] is not None else ""
        for key, nd in ROUND.items():
            row[key] = _num(r[pos[key]], nd) if key in pos else ""
        rows.append(row)
    wb.close()
    return rows, sheet, sorted(pos)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=".", help="folder with the *EU_MRV_Publication_of_information.xlsx files")
    ap.add_argument("--out", default="reference/mrv_ships.csv.gz")
    a = ap.parse_args()
    files = sorted(glob.glob(os.path.join(a.src, "*EU_MRV_Publication_of_information*.xlsx")))
    if not files:
        raise SystemExit(f"No MRV files in {a.src}")
    best = {}                                   # (imo, year) -> row (newest version wins)
    for f in files:
        rows, sheet, cols = read_file(f)
        print(f"{os.path.basename(f)}: {len(rows)} ships (sheet '{sheet}', columns: {', '.join(cols)})")
        for r in rows:
            k = (r["imo"], r["year"])
            if k not in best or r["version"] > best[k]["version"]:
                best[k] = r
    out = sorted(best.values(), key=lambda r: (r["imo"], r["year"]))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(out)
    with open(a.out, "wb") as f:
        f.write(gzip.compress(buf.getvalue().encode("utf-8"), mtime=0))
    years = sorted({r["year"] for r in out})
    print(f"-> {a.out}: {len(out)} rows, {len({r['imo'] for r in out})} ships, years {years[0]}-{years[-1]}, "
          f"{os.path.getsize(a.out) / 1e6:.1f} MB")
    print("Source: EMSA THETIS-MRV / European Commission, EU MRV publication of information")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
