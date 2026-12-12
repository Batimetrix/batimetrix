"""
Batimetrix - Emission Control Areas (SOx ECA, MARPOL Annex VI) on a route.

Zones (sulphur limit 0.10 % m/m inside, 0.50 % outside):
  * Mediterranean SOx ECA  - in force 1 May 2025.
      West limit: meridian 5 deg 36' W (Strait of Gibraltar).
      Dardanelles limit: line Mehmetcik - Kumkale lighthouses (Marmara and
      Black Sea are outside). Northern entrance of the Suez Canal excluded.
  * North Sea & Baltic SOx ECA - 0.10 % since 1 Jan 2015.
      North Sea south of 62 N and east of 4 W, Skagerrak, Kattegat, Baltic,
      English Channel east of 5 W and north of 48 deg 30' N.

The polygons are drawn over land wherever possible, so only sea points matter.
They are an approximation of the legal boundaries for cost estimates, not
for navigation or compliance decisions.

Not yet included: North American, US Caribbean, Norwegian Sea (2026),
Canadian Arctic (2026) and North-East Atlantic (expected 2027) ECAs.

Pure Python, no dependencies.
"""
import math

# (lon, lat) vertices, clockwise or not - ray casting does not care.
MED = [
    (-5.6, 35.0), (-5.6, 37.5), (2.0, 42.5), (4.5, 44.2), (8.5, 45.0),
    (12.0, 46.0), (14.0, 46.0), (19.5, 42.5), (20.5, 40.5), (22.5, 41.0),
    (24.0, 41.3), (26.0, 41.2), (26.95, 40.8), (26.77, 40.52),
    (26.177, 40.044),            # Mehmetcik lighthouse (Gallipoli tip)
    (26.200, 40.004),            # Kumkale lighthouse (Asian side)
    (26.6, 40.05), (27.3, 39.9), (28.0, 39.0), (28.0, 37.2), (29.3, 36.9),
    (30.6, 37.2), (32.5, 36.7), (34.6, 37.2), (36.5, 37.2), (36.6, 35.5),
    (35.9, 33.0), (35.0, 31.3), (34.0, 31.0),
    (32.476, 31.0), (32.476, 31.4833), (32.267, 31.4833), (32.267, 31.0),  # Suez entrance cut-out
    (31.0, 30.8), (29.5, 30.6), (25.0, 31.0), (20.0, 30.0), (18.0, 30.0),
    (15.0, 31.0), (11.0, 32.5), (10.0, 33.6), (9.5, 35.5), (9.0, 36.8),
    (3.0, 36.3), (-1.0, 35.0), (-4.0, 34.9),
]

NORTH_EU = [
    (-4.0, 62.0), (5.5, 62.0), (8.0, 61.0), (14.0, 62.0), (20.0, 66.0),
    (25.5, 66.0), (26.0, 64.0), (25.0, 61.5), (30.5, 61.0), (31.0, 59.5),
    (28.5, 57.5), (24.0, 55.0), (19.0, 53.8), (14.5, 53.4), (11.0, 53.8),
    (10.2, 53.4), (9.0, 53.5), (6.5, 53.0), (4.5, 51.0), (2.0, 50.3),
    (0.0, 49.0), (-1.5, 48.4), (-4.0, 48.3), (-5.0, 48.5), (-5.0, 50.3),
    (-3.5, 51.0), (-2.0, 51.3), (-2.0, 53.0), (-2.5, 55.2), (-3.9, 55.85),
    (-4.2, 56.4), (-4.6, 57.5), (-4.6, 58.0), (-4.0, 58.45),
]

ZONES = [
    {"name": "Mediterranean SOx ECA", "since": "2025-05-01", "sulphur_pct": 0.10, "poly": MED},
    {"name": "North Sea & Baltic SOx ECA", "since": "2015-01-01", "sulphur_pct": 0.10, "poly": NORTH_EU},
]
for _z in ZONES:
    _xs = [p[0] for p in _z["poly"]]
    _ys = [p[1] for p in _z["poly"]]
    _z["bbox"] = (min(_xs), min(_ys), max(_xs), max(_ys))

NOT_INCLUDED = ["North American", "US Caribbean", "Norwegian Sea (2026)",
                "Canadian Arctic (2026)", "North-East Atlantic (expected 2027)"]

R_NM = 3440.065


def _in_poly(lon, lat, poly):
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > lat) != (yj > lat):
            x_cross = xi + (lat - yi) * (xj - xi) / (yj - yi)
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def zone_at(lat, lon):
    """Name of the ECA that contains the point, or None."""
    lon = ((lon + 180.0) % 360.0) - 180.0
    for z in ZONES:
        x0, y0, x1, y1 = z["bbox"]
        if x0 <= lon <= x1 and y0 <= lat <= y1 and _in_poly(lon, lat, z["poly"]):
            return z["name"]
    return None


def haversine_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_NM * math.asin(min(1.0, math.sqrt(a)))


def _pt(w):
    if isinstance(w, dict):
        return float(w["lat"]), float(w.get("lon", w.get("lng")))
    return float(w[0]), float(w[1])


def route_eca(waypoints, step_nm=2.0):
    """
    Distance inside each ECA along a route (list of {"lat","lon"} or (lat, lon)).
    Returns total_nm, eca_nm, by_zone {name: nm}, entries [{zone, lat, lon}].
    """
    pts = [_pt(w) for w in waypoints]
    total = 0.0
    by_zone = {}
    entries = []
    prev = None
    for (la1, lo1), (la2, lo2) in zip(pts[:-1], pts[1:]):
        if lo2 - lo1 > 180:       # antimeridian: take the short way
            lo2 -= 360
        elif lo1 - lo2 > 180:
            lo2 += 360
        d = haversine_nm(la1, lo1, la2, lo2)
        if d <= 0:
            continue
        total += d
        n = max(1, int(math.ceil(d / step_nm)))
        for i in range(n):
            f = (i + 0.5) / n
            la, lo = la1 + f * (la2 - la1), lo1 + f * (lo2 - lo1)
            z = zone_at(la, lo)
            if z:
                by_zone[z] = by_zone.get(z, 0.0) + d / n
                if z != prev:
                    entries.append({"zone": z, "lat": round(la, 3),
                                    "lon": round(((lo + 180) % 360) - 180, 3)})
            prev = z
    eca = sum(by_zone.values())
    return {
        "total_nm": round(total, 1),
        "eca_nm": round(eca, 1),
        "eca_pct": round(100.0 * eca / total, 1) if total else 0.0,
        "by_zone": {k: round(v, 1) for k, v in by_zone.items()},
        "entries": entries,
    }


if __name__ == "__main__":
    tests = [
        ("Aegean", 38.5, 25.0, "Mediterranean SOx ECA"),
        ("Saros Gulf", 40.5, 26.4, "Mediterranean SOx ECA"),
        ("Off Dardanelles entrance", 39.95, 26.05, "Mediterranean SOx ECA"),
        ("Dardanelles narrows", 40.15, 26.39, None),
        ("Dardanelles north", 40.34, 26.66, None),
        ("Marmara", 40.7, 28.0, None),
        ("Black Sea", 43.0, 31.0, None),
        ("Alboran Sea", 36.0, -4.0, "Mediterranean SOx ECA"),
        ("Atlantic off Cadiz", 36.3, -6.8, None),
        ("Port Said cut-out", 31.35, 32.35, None),
        ("Levant", 33.0, 34.5, "Mediterranean SOx ECA"),
        ("Iskenderun Gulf", 36.7, 36.0, "Mediterranean SOx ECA"),
        ("North Adriatic", 45.2, 12.8, "Mediterranean SOx ECA"),
        ("Gulf of Lion", 43.2, 4.0, "Mediterranean SOx ECA"),
        ("Gulf of Gabes", 34.0, 10.6, "Mediterranean SOx ECA"),
        ("Bay of Biscay", 45.0, -5.0, None),
        ("English Channel", 50.0, -2.0, "North Sea & Baltic SOx ECA"),
        ("Western approaches", 49.0, -6.0, None),
        ("Celtic Sea", 50.5, -6.5, None),
        ("Irish Sea", 53.5, -5.0, None),
        ("Bristol Channel", 51.3, -3.6, None),
        ("North Sea", 55.0, 3.0, "North Sea & Baltic SOx ECA"),
        ("Moray Firth", 57.7, -3.5, "North Sea & Baltic SOx ECA"),
        ("Firth of Forth", 56.05, -3.0, "North Sea & Baltic SOx ECA"),
        ("Skagerrak", 58.0, 9.0, "North Sea & Baltic SOx ECA"),
        ("Baltic proper", 57.0, 19.0, "North Sea & Baltic SOx ECA"),
        ("Gulf of Bothnia", 63.0, 20.5, "North Sea & Baltic SOx ECA"),
        ("Gulf of Finland", 60.0, 26.0, "North Sea & Baltic SOx ECA"),
        ("Norwegian Sea (not modelled)", 64.0, 5.0, None),
        ("North Atlantic", 55.0, -10.0, None),
        ("Rotterdam approach", 52.0, 3.8, "North Sea & Baltic SOx ECA"),
    ]
    bad = 0
    for name, la, lo, want in tests:
        got = zone_at(la, lo)
        ok = got == want
        bad += not ok
        print(f"{'OK ' if ok else 'BAD'} {name:<30} {la:>6},{lo:>7} -> {got}")
    r = route_eca([(39.7, 25.9), (40.2, 26.45), (40.6, 27.5)])
    print("Aegean -> Dardanelles -> Marmara:", r)
    print("FAILED:", bad)
