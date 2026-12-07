"""
Batimetrix - Copernicus Black Sea current effect on a route.
Data: Copernicus Marine Service, BLKSEA_ANALYSISFORECAST_PHY_007_001
Attribution: "Generated using E.U. Copernicus Marine Service Information".
Usage: python copernicus_route.py --speed 12 --days-back 7 --days-ahead 5
"""
import argparse
import csv
import math
from datetime import datetime, timedelta, timezone

import numpy as np

DATASET_ID = "cmems_mod_blk_phy-cur_anfc_2.5km_P1D-m"
KN = 0.514444  # 1 knot in m/s

ROUTE = [
    ("Bogaz Cikisi",    41.30, 29.15),
    ("Sile Aciklari",   41.35, 29.60),
    ("Bati Karadeniz",  41.80, 30.50),
    ("Zonguldak Ack.",  41.65, 31.75),
    ("Cide Ack.",       42.10, 33.00),
    ("Inebolu Ack.",    42.20, 33.80),
    ("Ince Burun Ack.", 42.25, 34.90),
    ("Sinop Ack.",      42.10, 35.30),
    ("Bafra Ack.",      41.95, 36.00),
    ("Samsun Ack.",     41.45, 36.45),
    ("Trabzon",         41.05, 39.73),
]
SAMPLES_PER_LEG = 25


def haversine_nm(lat1, lon1, lat2, lon2):
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r_nm * math.asin(math.sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def along_track(u, v, brg):
    b = math.radians(brg)
    return u * math.sin(b) + v * math.cos(b)


def route_effect(route, sampler, stw_kn):
    stw = stw_kn * KN
    t_still = t_curr = 0.0
    legs = []
    for (n1, la1, lo1), (n2, la2, lo2) in zip(route[:-1], route[1:]):
        dist_nm = haversine_nm(la1, lo1, la2, lo2)
        brg = bearing_deg(la1, lo1, la2, lo2)
        cs = []
        for f in np.linspace(0.02, 0.98, SAMPLES_PER_LEG):
            u, v = sampler(la1 + f * (la2 - la1), lo1 + f * (lo2 - lo1))
            if np.isfinite(u) and np.isfinite(v):
                cs.append(along_track(u, v, brg))
        c = float(np.mean(cs)) if cs else 0.0
        d_m = dist_nm * 1852
        t_still += d_m / stw
        t_curr += d_m / max(stw + c, 0.3 * stw)
        legs.append({"leg": f"{n1} -> {n2}", "nm": round(dist_nm, 1),
                     "c_ms": round(c, 3), "valid": len(cs)})
    pct = (t_curr / t_still - 1) * 100
    return {"fuel_pct": pct, "hours_still": t_still / 3600,
            "hours_curr": t_curr / 3600, "legs": legs}


def load_currents(days_back, days_ahead):
    import copernicusmarine
    now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    lats = [p[1] for p in ROUTE]
    lons = [p[2] for p in ROUTE]
    ds = copernicusmarine.open_dataset(
        dataset_id=DATASET_ID,
        variables=["uo", "vo"],
        minimum_longitude=min(lons) - 0.5, maximum_longitude=max(lons) + 0.5,
        minimum_latitude=min(lats) - 0.5, maximum_latitude=max(lats) + 0.5,
        minimum_depth=0, maximum_depth=5,
        start_datetime=(now - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00"),
        end_datetime=(now + timedelta(days=days_ahead)).strftime("%Y-%m-%dT00:00:00"),
    )
    if "depth" in ds.dims:
        ds = ds.isel(depth=0)
    return ds.load(), now


def make_sampler(day_ds):
    def sampler(lat, lon):
        p = day_ds.interp(latitude=lat, longitude=lon)
        return float(p["uo"]), float(p["vo"])
    return sampler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speed", type=float, default=12.0)
    ap.add_argument("--days-back", type=int, default=7)
    ap.add_argument("--days-ahead", type=int, default=5)
    a = ap.parse_args()

    print("Copernicus Karadeniz verisi indiriliyor...")
    ds, today = load_currents(a.days_back, a.days_ahead)
    print(f"Indirildi: {ds.sizes['time']} gun, grid {ds.sizes['latitude']}x{ds.sizes['longitude']}\n")

    rev = list(reversed(ROUTE))
    rows = []
    print(f"Hiz {a.speed} kn | Pozitif % = fazla yakit, negatif % = tasarruf")
    print(f"{'Tarih':<12}{'Tur':<10}{'Ist->Trb %':>12}{'Trb->Ist %':>12}")
    for t in ds["time"].values:
        day = ds.sel(time=t)
        s = make_sampler(day)
        e = route_effect(ROUTE, s, a.speed)
        w = route_effect(rev, s, a.speed)
        d = str(t)[:10]
        kind = "tahmin" if np.datetime64(d) > np.datetime64(today.strftime("%Y-%m-%d")) else "analiz"
        rows.append([d, kind, round(e["fuel_pct"], 2), round(w["fuel_pct"], 2)])
        print(f"{d:<12}{kind:<10}{e['fuel_pct']:>12.2f}{w['fuel_pct']:>12.2f}")

    last = make_sampler(ds.isel(time=-1))
    print("\nSon gun bacak detayi (Istanbul -> Trabzon):")
    for leg in route_effect(ROUTE, last, a.speed)["legs"]:
        print(f"  {leg['leg']:<34}{leg['nm']:>7} nm  akinti {leg['c_ms']:>+.3f} m/s  ({leg['valid']}/{SAMPLES_PER_LEG} nokta)")

    with open("copernicus_route_result.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        wr.writerow(["date", "type", "ist_trb_fuel_pct", "trb_ist_fuel_pct"])
        wr.writerows(rows)
    print("\nKaydedildi: copernicus_route_result.csv")
    print("Kaynak: E.U. Copernicus Marine Service Information")


if __name__ == "__main__":
    main()
