"""
Bosphorus queue sampler (Batimetrix).

Listens to aisstream.io for a few minutes and counts cargo ships and tankers that are
WAITING (at anchor, or under 0.5 kn) in the anchorage areas at both ends of the
Istanbul Strait, plus ships moving through the strait.
Writes ONE aggregated line per run: no MMSI, no names, no positions are stored.

Usage (key only from the environment, never on the command line or in a file):
    AISSTREAM_KEY=...  python bosphorus_queue.py --minutes 6 --out bosphorus_queue.csv
Self-test without network:
    python bosphorus_queue.py --selftest
"""
import argparse
import asyncio
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone

URL = "wss://stream.aisstream.io/v0/stream"

# Approximate areas (lat_min, lon_min, lat_max, lon_max). First version: tune them once
# real samples show where ships actually wait.
AREAS = {
    "north": (41.20, 28.95, 41.40, 29.45),   # Black Sea entrance: ships waiting to go south
    "south": (40.93, 28.80, 41.01, 29.08),   # Marmara side (Ahirkapi, Zeytinburnu): also port/bunker calls
    "strait": (41.01, 28.97, 41.20, 29.12),  # the strait itself: ships moving through
}
WAIT_SOG = 0.5        # kn
MOVE_SOG = 2.0        # kn
ANCHORED, MOORED = 1, 5   # AIS navigational status codes

COLUMNS = ["utc", "minutes", "messages", "ships",
           "north_wait", "north_wait_tanker", "north_wait_cargo",
           "south_wait", "south_wait_tanker", "south_wait_cargo",
           "strait_moving"]


def kind(ship_type):
    """'tanker', 'cargo', 'unknown' or None (other kinds: tugs, ferries, fishing... are ignored)."""
    if ship_type is None or ship_type == 0:
        return "unknown"
    if 80 <= ship_type <= 89:
        return "tanker"
    if 70 <= ship_type <= 79:
        return "cargo"
    return None


def area_of(lat, lon):
    for name, (a, b, c, d) in AREAS.items():
        if a <= lat <= c and b <= lon <= d:
            return name
    return None


def handle(msg, ships, now):
    """Keep the latest position and the ship type for each MMSI (in memory only)."""
    mt = msg.get("MessageType")
    md = msg.get("MetaData") or {}
    mmsi = md.get("MMSI")
    if not mmsi or mt not in ("PositionReport", "ShipStaticData"):
        return
    body = (msg.get("Message") or {}).get(mt) or {}
    s = ships.setdefault(mmsi, {"type": None, "pos": None})
    if mt == "ShipStaticData":
        tp = body.get("Type")
        if isinstance(tp, int):
            s["type"] = tp
        return
    lat = body.get("Latitude", md.get("latitude"))
    lon = body.get("Longitude", md.get("longitude"))
    if lat is None or lon is None:
        return
    try:
        lat, lon = float(lat), float(lon)
        sog = float(body.get("Sog")) if body.get("Sog") is not None else None
    except (TypeError, ValueError):
        return
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return
    s["pos"] = (lat, lon, sog, body.get("NavigationalStatus"), now)


def is_waiting(sog, status):
    if status == ANCHORED:
        return True
    if status == MOORED:
        return False          # at a berth, not waiting for the strait
    return sog is not None and sog < WAIT_SOG


def summarize(ships):
    c = dict((k, 0) for k in COLUMNS[4:])
    seen = 0
    for s in ships.values():
        if not s["pos"]:
            continue
        k = kind(s["type"])
        if k is None:
            continue
        lat, lon, sog, status, _ = s["pos"]
        a = area_of(lat, lon)
        if a is None:
            continue
        seen += 1
        if a in ("north", "south") and is_waiting(sog, status):
            c[a + "_wait"] += 1
            if k in ("tanker", "cargo"):
                c[a + "_wait_" + k] += 1
        elif a == "strait" and sog is not None and sog >= MOVE_SOG:
            c["strait_moving"] += 1
    return c, seen


async def sample(key, minutes, connect=None):
    if connect is None:
        import websockets
        connect = websockets.connect
    sub = {"APIKey": key,
           "BoundingBoxes": [[[a[0], a[1]], [a[2], a[3]]] for a in AREAS.values()],
           "FilterMessageTypes": ["PositionReport", "ShipStaticData"]}
    ships, msgs = {}, 0
    deadline = time.monotonic() + minutes * 60
    while time.monotonic() < deadline:
        try:
            async with connect(URL, open_timeout=20, ping_interval=20) as ws:
                await ws.send(json.dumps(sub))          # must arrive within 3 s of connecting
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    raw = await asyncio.wait_for(ws.recv(), timeout=min(left, 90))
                    msgs += 1
                    try:
                        m = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(m, dict) and m.get("error"):
                        raise RuntimeError("aisstream: " + str(m.get("error"))[:120])
                    handle(m, ships, time.time())
        except asyncio.TimeoutError:
            if deadline - time.monotonic() > 1:
                print("  90 sn mesaj gelmedi, yeniden baglaniliyor...", flush=True)
        except RuntimeError:
            raise
        except Exception as e:  # noqa  (dropped connection: reconnect until the time is up)
            print(f"  baglanti koptu ({type(e).__name__}), 5 sn sonra tekrar...", flush=True)
            await asyncio.sleep(5)
    return ships, msgs


def write_row(path, row):
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)


def selftest():
    ships, t = {}, time.time()
    def pr(mmsi, lat, lon, sog, st=0):
        return {"MessageType": "PositionReport", "MetaData": {"MMSI": mmsi},
                "Message": {"PositionReport": {"Latitude": lat, "Longitude": lon, "Sog": sog, "NavigationalStatus": st}}}
    def sd(mmsi, tp):
        return {"MessageType": "ShipStaticData", "MetaData": {"MMSI": mmsi}, "Message": {"ShipStaticData": {"Type": tp}}}
    msgs = [pr(1, 41.30, 29.20, 0.1), sd(1, 82),          # north, tanker, waiting
            pr(2, 41.25, 29.10, 0.0, 1), sd(2, 71),        # north, cargo, at anchor
            pr(3, 41.28, 29.15, 9.5), sd(3, 70),           # north, moving: not waiting
            pr(4, 40.98, 28.95, 0.2),                      # south, unknown type, waiting
            pr(5, 40.99, 29.01, 0.0, 5), sd(5, 70),        # south, moored at a berth: not waiting
            pr(6, 41.00, 28.98, 0.1), sd(6, 60),           # south, ferry: ignored
            pr(7, 41.10, 29.05, 11.0), sd(7, 80),          # strait, moving
            pr(8, 43.00, 31.00, 0.0), sd(8, 80),           # outside every area
            {"MessageType": "PositionReport", "MetaData": {}}]
    for m in msgs:
        handle(m, ships, t)
    c, seen = summarize(ships)
    want = {"north_wait": 2, "north_wait_tanker": 1, "north_wait_cargo": 1, "south_wait": 1,
            "south_wait_tanker": 0, "south_wait_cargo": 0, "strait_moving": 1}
    ok = all(c[k] == v for k, v in want.items()) and seen == 6
    print("selftest:", "OK" if ok else "FAILED", c, "seen", seen)
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=6.0)
    ap.add_argument("--out", default="bosphorus_queue.csv")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    key = os.environ.get("AISSTREAM_KEY", "").strip()
    if not key:
        print("AISSTREAM_KEY ortam degiskeni yok. (GitHub'da: Settings > Secrets > Actions)")
        return 2
    started = datetime.now(timezone.utc)
    print(f"Bogaz ornegi: {a.minutes} dk dinleniyor...", flush=True)
    ships, msgs = asyncio.run(sample(key, a.minutes))
    c, seen = summarize(ships)
    row = {"utc": started.strftime("%Y-%m-%dT%H:%MZ"), "minutes": a.minutes, "messages": msgs, "ships": seen}
    row.update(c)
    write_row(a.out, row)
    print("Kaydedildi:", row)
    if msgs == 0:
        print("UYARI: hic mesaj gelmedi (anahtar ya da baglanti?).")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
