"""RESEARCH ONLY: count ships waiting off Australian coal ports in one month of AMSA data.

AMSA's Craft Tracking System data (Spatial@AMSA, "Vessel Traffic Data <month>") is licensed
Creative Commons Attribution-NonCommercial 3.0 Australia. So this script is for checking the
published queue figures in research, on your own computer: download a month by hand from
https://www.operations.amsa.gov.au/Spatial/DataServices/DigitalData (accepting AMSA's terms),
run this on the file, read the summary. Do not commit the data or the output, do not publish
the counts, and do not use them in the product (same rule as FuelCast).

A ship counts as waiting on a day if it is a cargo ship or tanker, inside the area, at under
1 kn. The areas are rough boxes around each port's offshore anchorage (approximate).

Usage:  python amsa_anchorage.py path\\to\\cts_month.zip   (zip, .shp or .csv)
Needs:  pip install pyshp   (only for shapefiles)
"""
import collections
import csv
import io
import os
import sys
import zipfile

AREAS = {  # name: (lat_min, lat_max, lon_min, lon_max), approximate anchorage boxes
    "Newcastle": (-33.15, -32.85, 151.75, 152.15),
    "Hay Point / DBCT": (-21.45, -20.95, 149.25, 149.75),
    "Abbot Point": (-19.95, -19.70, 147.95, 148.35),
    "Gladstone": (-23.95, -23.55, 151.30, 151.75),
}


def records(path):
    """Yield dicts with CRAFT_ID, LAT, LON, SPEED, TYPE, TIMESTAMP from a zip/shp/csv."""
    if path.lower().endswith(".zip"):
        z = zipfile.ZipFile(path)
        for n in z.namelist():
            if n.lower().endswith(".zip"):
                inner = os.path.join(os.path.dirname(path), "_amsa_inner.zip")
                with open(inner, "wb") as f:
                    f.write(z.read(n))
                yield from records(inner)
                os.remove(inner)
            elif n.lower().endswith(".csv"):
                yield from csv.DictReader(io.TextIOWrapper(z.open(n), "utf-8", "replace"))
            elif n.lower().endswith(".shp"):
                base = n[:-4]
                import shapefile  # pyshp
                r = shapefile.Reader(shp=io.BytesIO(z.read(n)), dbf=io.BytesIO(z.read(base + ".dbf")))
                names = [f[0] for f in r.fields[1:]]
                for rec in r.iterRecords():
                    yield dict(zip(names, rec))
    elif path.lower().endswith(".csv"):
        with open(path, encoding="utf-8", errors="replace") as f:
            yield from csv.DictReader(f)
    elif path.lower().endswith(".shp"):
        import shapefile
        r = shapefile.Reader(path)
        names = [f[0] for f in r.fields[1:]]
        for rec in r.iterRecords():
            yield dict(zip(names, rec))


def g(d, *keys):
    for k in keys:
        for kk in (k, k.lower(), k.upper()):
            if kk in d and d[kk] not in (None, ""):
                return d[kk]
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    days = collections.defaultdict(set)
    n = 0
    for d in records(sys.argv[1]):
        n += 1
        try:
            lat, lon = float(g(d, "LAT")), float(g(d, "LON"))
            sp = float(g(d, "SPEED") or 0)
        except (TypeError, ValueError):
            continue
        typ = str(g(d, "TYPE", "SUBTYPE") or "").lower()
        if sp >= 1.0 or not ("cargo" in typ or "tanker" in typ):
            continue
        day = str(g(d, "TIMESTAMP", "TIME", "DATETIME") or "")[:10]
        for name, (a, b, c, e) in AREAS.items():
            if a <= lat <= b and c <= lon <= e:
                days[(name, day)].add(g(d, "CRAFT_ID", "MMSI"))
    print(f"{n:,} position records read. RESEARCH ONLY (CC BY-NC 3.0 AU) - do not publish.")
    for name in AREAS:
        counts = sorted((day, len(ids)) for (nm, day), ids in days.items() if nm == name)
        if not counts:
            print(f"  {name}: no waiting ships found")
            continue
        vals = [c for _, c in counts]
        print(f"  {name}: {len(counts)} days, mean {sum(vals) / len(vals):.1f} ships waiting, max {max(vals)} "
              f"({max(counts, key=lambda x: x[1])[0]}), ship-days {sum(vals)}")


if __name__ == "__main__":
    main()
