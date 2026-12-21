"""
Batimetrix - Bosphorus transit window: when a tanker should arrive at the Istanbul Strait,
and what the wait costs.

Three parts, each as good as its evidence:

  daylight  exact. The Turkish Straits rules define day as sunrise to sunset ("Gündüz:
            Güneşin doğuşundan batışına kadar geçen süre", Türk Boğazları Deniz Trafik Düzeni
            Yönetmeliği 2019, Art. 3). The implementing directive (Uygulama Yönergesi, 2023)
            strongly recommends a daylight Istanbul transit for ships of 200 m and more
            (other than Ro-Ro and container ships) and for all ships of 250 m and more
            (Art. 15(1)); ships of 300 m and more go in daylight only (Art. 6(1)). Aframax and
            Suezmax tankers (about 245-275 m) fall under these. Sunrise and sunset are computed
            for the strait (NOAA sunrise equation, about one minute).
  queue     reported, not measured. A hand-kept ledger of figures published by shipping
            agencies and the press (Riverlake, Tribeca, Platts, Argus via news), with date
            and link; facts only. The latest round-trip excess delay is split in half for one
            passage (an assumption, said so). Older than 14 days = weak.
  cost      the delay (wait plus any shift to daylight) times a day rate (Riverlake's demurrage
            for Aframax and Suezmax, Dec 2026, or the user's own). The delay costs ship-time
            whatever the ship does; what just-in-time arrival saves is fuel: sailing the
            approach slower so part of the wait is spent at sea (same physics as the Baltic and Latin
            American ledgers: V' = V*S/(S+W), not below 0.7 V, fuel per mile ~ V^2, waits
            exponential around the reported mean).

Not yet: weather. Currents above 4 knots, orkoz and visibility under 1-2 miles suspend or
restrict traffic (Yönerge Art. 14; Yönetmelik Art. 37), but no open record of suspensions
exists to calibrate a forecast against, so none is claimed.
"""
import math
from datetime import date, datetime, timedelta, timezone

from latam_common import REF_SHIPS, expected_saving, jit_absorbed_h

POINT = (41.12, 29.07)               # mid-strait (Istanbul Bosphorus)
LOC_ID = "tr_bosphorus"
STALE_DAYS = 14
TRANSIT_H = 2.0                      # a daylight transit must start at least this long before sunset
DAY_RATE_USD = {                     # Riverlake via Dunya / Eastern Herald, 5 Dec 2026
    "aframax": 250000, "suezmax": 310000,
}
RATE_SOURCE = "https://easternherald.com/2026/12/05/turkish-straits-tanker-delays-cost-3-million/"
APPROACH_NM = 450                    # e.g. Novorossiysk -> Bosphorus northern entrance
RULES = [
    {"id": "day", "text": {"en": "Day = sunrise to sunset (Regulation 2019, Art. 3).",
                           "tr": "Gündüz = güneşin doğuşundan batışına kadar (Yönetmelik 2019, Md. 3)."},
     "url": "https://www.alomaliye.com/2019/08/15/turk-bogazlari-deniz-trafik-duzeni-yonetmeligi/"},
    {"id": "daylight", "text": {"en": "Daylight Istanbul transit strongly recommended for ships of 200 m+ (not Ro-Ro or "
                                      "container) and all ships of 250 m+ (Directive Art. 15(1)); 300 m+ daylight only (Art. 6(1)).",
                                "tr": "200 m ve üzeri gemilere (Ro-Ro ve konteyner hariç) ve 250 m ve üzeri tüm gemilere "
                                      "İstanbul geçişi gündüz önemle tavsiye edilir (Yönerge Md. 15(1)); 300 m ve üzeri yalnızca gündüz (Md. 6(1))."},
     "url": "https://denizcilik.uab.gov.tr/uploads/pages/yonerge-talimat/tbdtduy.pdf"},
    {"id": "current", "text": {"en": "Current 4-6 kn: large, deep-draught and dangerous-cargo ships under 10 kn are not "
                                     "admitted; 6-7 kn: one direction only; 7+ kn: both directions suspended (Directive Art. 14).",
                               "tr": "Akıntı 4-6 kn: manevra hızı 10 kn altındaki büyük, derin su çekimli ve tehlikeli yüklü "
                                     "gemiler alınmaz; 6-7 kn: tek yön; 7 kn üzeri: iki yön kapalı (Yönerge Md. 14)."},
     "url": "https://denizcilik.uab.gov.tr/uploads/pages/yonerge-talimat/tbdtduy.pdf"},
    {"id": "visibility", "text": {"en": "Visibility 1 mile or less anywhere in the strait: one-way traffic; dangerous-cargo, "
                                        "large and deep-draught ships not admitted (Regulation Art. 37, as amended 2020).",
                                  "tr": "Boğazın herhangi bir yerinde görüş 1 mil ve altı: tek yön trafik; tehlikeli yüklü, "
                                        "büyük ve derin su çekimli gemiler alınmaz (Yönetmelik Md. 37, 2020 değişikliği)."},
     "url": "https://denizhukuku.bilgi.edu.tr/media/document/2021/11/21/turk-bogazlari-deniz-trafik-duzeni-yonetmeligi-hakkinda.pdf"},
]

# Reported delays: facts with date and link. metric: round_trip_days (excess delay for a
# Black Sea - Mediterranean round trip through both straits), southbound_days,
# northbound_days, waiting_ships, cost_usd_bbl, transits_year. Checked again on 22 Dec 2026:
# no newer published delay figure than 4 Dec 2026 was found.
REPORTS = [
    {"date": "2026-12-04", "metric": "round_trip_days", "value": 12, "scope": "crude tankers, Bosphorus + Dardanelles, both ways",
     "source": "Riverlake via Reuters (Baird Maritime)",
     "url": "https://www.bairdmaritime.com/shipping/tankers/tanker-bottlenecks-in-the-turkish-straits-push-up-russian-oil-export-costs"},
    {"date": "2026-12-04", "metric": "cost_usd_bbl", "value": 5.22, "scope": "80,000 t tanker, waiting only (2026 average 0.95)",
     "source": "Riverlake via Dunya (Eastern Herald)", "url": RATE_SOURCE},
    {"date": "2026-12-04", "metric": "cost_usd_bbl", "value": 3.84, "scope": "Suezmax, waiting only",
     "source": "Finway (Riverlake data)", "url": "https://finway.com.ua/en/waiting-for-tankers-the-bosporus/"},
    {"date": "2026-12-02", "metric": "waiting_ships", "value": 39, "north": 7, "south": 32,
     "scope": "vessels waiting to pass the Bosphorus, as the Transport Minister put it (7 north, 32 south)",
     "source": "Transport Minister via Eastern Herald", "url": RATE_SOURCE},
    {"date": "2026-11-30", "metric": "round_trip_days", "value": 7, "period": "2026-11", "scope": "November 2026 average",
     "source": "Riverlake via Reuters (Baird Maritime)",
     "url": "https://www.bairdmaritime.com/shipping/tankers/tanker-bottlenecks-in-the-turkish-straits-push-up-russian-oil-export-costs"},
    {"date": "2026-11-30", "metric": "round_trip_days", "value": 4, "period": "2026-01/2026-11", "scope": "2026 average to date",
     "source": "Riverlake via Dunya (Eastern Herald)", "url": RATE_SOURCE},
    {"date": "2025-12-31", "metric": "transits_year", "value": 40172, "period": "2025",
     "scope": "ships through the Istanbul Strait in 2025 (about 110 a day); 24,608 took a pilot",
     "source": "Halk TV (Ministry figures)", "url": "https://halktv.com.tr/gundem/dunyanin-incisinden-40-bin-gemi-gecti-1007562h"},
    {"date": "2025-12-12", "metric": "round_trip_days", "value": 12, "scope": "up from about 7 a week earlier",
     "source": "Reuters via MarineLink", "url": "https://www.marinelink.com/news/oil-tankers-delayed-days-turkish-straits-533460"},
    {"date": "2022-12-07", "metric": "southbound_days", "value": 10, "scope": "insurance-proof dispute after the G7 price cap (3 days before)",
     "source": "S&P Global Platts",
     "url": "https://www.spglobal.com/commodityinsights/en/market-insights/latest-news/oil/120722-turkish-straits-tanker-delays-jump-to-12-month-high-after-g7-price-cap"},
    {"date": "2021-11-26", "metric": "northbound_days", "value": 9, "scope": "end of November 2021",
     "source": "Argus", "url": "https://www.argusmedia.com/en/news/2277726-straits-delays-disrupt-black-sea-crude-loadings"},
    {"date": "2021-11-26", "metric": "southbound_days", "value": 7, "scope": "end of November 2021",
     "source": "Argus", "url": "https://www.argusmedia.com/en/news/2277726-straits-delays-disrupt-black-sea-crude-loadings"},
    {"date": "2021-11-15", "metric": "round_trip_days", "value": 19, "scope": "mid-November 2021, highest since Jan 2020 (fog, daylight, bridge works)",
     "source": "Argus", "url": "https://www.argusmedia.com/en/news/2277726-straits-delays-disrupt-black-sea-crude-loadings"},
]


# ---------- daylight ----------
def sun_times(day, lat=POINT[0], lon=POINT[1]):
    """Sunrise and sunset (UTC) on a calendar day: the NOAA sunrise equation, Sun's centre
    0.833 degrees below the horizon (refraction and the solar disc)."""
    jd = datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() / 86400.0 + 2440587.5
    n = math.ceil(jd - 2451545.0 + 0.0008)          # days since J2000.0 (the day's noon)
    j_star = n - lon / 360.0                         # mean solar noon; longitude east positive
    m = (357.5291 + 0.98560028 * j_star) % 360.0
    mr = math.radians(m)
    c = 1.9148 * math.sin(mr) + 0.02 * math.sin(2 * mr) + 0.0003 * math.sin(3 * mr)
    lam = math.radians((m + c + 180.0 + 102.9372) % 360.0)
    j_transit = 2451545.0 + j_star + 0.0053 * math.sin(mr) - 0.0069 * math.sin(2 * lam)
    sin_d = math.sin(lam) * math.sin(math.radians(23.4397))
    cos_d = math.cos(math.asin(sin_d))
    phi = math.radians(lat)
    cos_w = (math.sin(math.radians(-0.833)) - math.sin(phi) * sin_d) / (math.cos(phi) * cos_d)
    w = math.degrees(math.acos(max(-1.0, min(1.0, cos_w))))
    to_dt = lambda j: datetime.fromtimestamp((j - 2440587.5) * 86400.0, tz=timezone.utc).replace(microsecond=0)
    return to_dt(j_transit - w / 360.0), to_dt(j_transit + w / 360.0)


def daylight_windows(start, days=10):
    out = []
    d0 = start.date() if isinstance(start, datetime) else start
    for k in range(days):
        rise, set_ = sun_times(d0 + timedelta(days=k))
        out.append((rise, set_))
    return out


def next_transit_start(t, large=True):
    """Earliest time >= t a transit can start: any time for small ships; for large ships
    inside daylight, at least TRANSIT_H hours before sunset."""
    if not large:
        return t
    for rise, set_ in daylight_windows(t - timedelta(days=1), days=12):
        latest = set_ - timedelta(hours=TRANSIT_H)
        if t <= latest:
            return max(t, rise)
    return t


# ---------- queue ----------
def latest(metric, reports=REPORTS):
    rows = [r for r in reports if r["metric"] == metric and not r.get("period")]
    return max(rows, key=lambda r: r["date"]) if rows else None


def queue_now(now=None):
    """The latest reported delay and the per-passage estimate drawn from it."""
    now = now or datetime.now(timezone.utc)
    rt = latest("round_trip_days")
    sb = latest("southbound_days")
    nb = latest("northbound_days")
    age = (now.date() - date.fromisoformat(rt["date"])).days if rt else None
    per_passage = rt["value"] / 2.0 if rt else None
    return {"round_trip": rt, "southbound": sb, "northbound": nb, "per_passage_days": per_passage,
            "age_days": age, "stale": age is None or age > STALE_DAYS,
            "assumption": "one passage = half of the reported round-trip excess delay",
            "ships": latest("waiting_ships"), "cost_bbl": latest("cost_usd_bbl"),
            "averages": [r for r in REPORTS if r.get("period")]}


# ---------- cost and timing ----------
def plan(eta, ship="aframax", rate_usd=None, approach_nm=APPROACH_NM, large=True, now=None):
    """Expected transit start, the just-in-time arrival (REQ), the fuel the slower approach
    saves and what the remaining wait costs."""
    q = queue_now(now)
    w_h = (q["per_passage_days"] or 0) * 24.0
    kg_nm, v, ref_label = REF_SHIPS["tanker"]
    s_h = approach_nm / v
    absorbed = jit_absorbed_h(w_h, s_h)
    rate = rate_usd if rate_usd is not None else DAY_RATE_USD.get(ship, DAY_RATE_USD["aframax"])
    t_free = eta + timedelta(hours=w_h)
    t_transit = next_transit_start(t_free, large)
    req = eta + timedelta(hours=absorbed)
    req = min(req, t_transit)
    wait_left_h = max(0.0, (t_transit - req).total_seconds() / 3600.0)
    delay_h = max(0.0, (t_transit - eta).total_seconds() / 3600.0)
    fuel_t = expected_saving(w_h, s_h, kg_nm, v) if w_h > 0 else 0.0
    return {"eta": eta, "queue": q, "wait_h": w_h, "daylight_shift_h": (t_transit - t_free).total_seconds() / 3600.0,
            "transit_start": t_transit, "req_arrival": req, "absorbed_h": absorbed, "wait_left_h": wait_left_h,
            "delay_h": delay_h, "day_rate_usd": rate, "rate_source": RATE_SOURCE if rate_usd is None else "user",
            "delay_cost_usd": delay_h / 24.0 * rate, "jit_fuel_t": fuel_t,
            "approach_nm": approach_nm, "ref_ship": f"{ref_label}: {kg_nm} kg/nm at {v} kn", "large": large, "ship": ship}
