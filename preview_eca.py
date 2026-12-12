"""
Batimetrix - visual check of the ECA polygons and every site route (read-only).
Writes eca_preview.html: ECA areas (orange), route parts inside ECA (red), outside (blue).
Open it in the browser and check the coastlines, the Dardanelles and Gibraltar.
Usage: python preview_eca.py
"""
import json

import eca_zones as ez
from fetch_waves import routes_from_app2, waypoints


def split_route(wps, step_nm=2.0):
    """Polylines with an in/out-of-ECA flag."""
    parts, cur, cur_in = [], [], None
    for (la1, lo1), (la2, lo2) in zip(wps[:-1], wps[1:]):
        if lo2 - lo1 > 180:
            lo2 -= 360
        elif lo1 - lo2 > 180:
            lo2 += 360
        d = ez.haversine_nm(la1, lo1, la2, lo2)
        n = max(1, int(d // step_nm) + 1)
        for i in range(n + 1):
            f = i / n
            la, lo = la1 + f * (la2 - la1), lo1 + f * (lo2 - lo1)
            inside = ez.zone_at(la, lo) is not None
            if cur_in is None:
                cur_in = inside
            if inside != cur_in:
                cur.append([la, lo])
                parts.append({"eca": cur_in, "pts": cur})
                cur, cur_in = [[la, lo]], inside
            else:
                cur.append([la, lo])
    if cur:
        parts.append({"eca": cur_in, "pts": cur})
    return parts


def main():
    routes = routes_from_app2()
    rows, lines = [], []
    for key, r in routes.items():
        wps = waypoints(r)
        if len(wps) < 2:
            continue
        res = ez.route_eca([{"lat": a, "lon": b} for a, b in wps])
        name = r.get("name", key) if isinstance(r, dict) else key
        rows.append((key, name, res["total_nm"], res["eca_nm"], res["eca_pct"]))
        for p in split_route(wps):
            lines.append({"name": name, **p})
    zones = [{"name": z["name"], "poly": [[lat, lon] for lon, lat in z["poly"]]} for z in ez.ZONES]
    rows.sort(key=lambda x: -x[3])
    table = "".join(f"<tr><td>{n}</td><td>{t:,.0f}</td><td>{e:,.0f}</td><td>{p}%</td></tr>"
                    for _, n, t, e, p in rows)
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>ECA preview</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css">
<script src="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js"></script>
<style>body{{margin:0;font-family:sans-serif}}#m{{height:70vh}}table{{border-collapse:collapse;margin:12px}}
td,th{{border:1px solid #ddd;padding:4px 8px;font-size:13px}}</style></head><body>
<div id="m"></div>
<p style="margin:12px">Orange = ECA area, red = route inside ECA, blue = outside. Check Gibraltar, the Dardanelles,
Port Said, the English Channel (5&deg;W) and the 62&deg;N / 4&deg;W North Sea limits.</p>
<table><tr><th>Route</th><th>Total nm</th><th>ECA nm</th><th>ECA %</th></tr>{table}</table>
<script>
var m = L.map('m').setView([45, 15], 4);
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{maxZoom: 12, attribution: '&copy; OpenStreetMap'}}).addTo(m);
var zones = {json.dumps(zones)};
zones.forEach(function(z){{ L.polygon(z.poly, {{color:'#FF9500', weight:1, fillOpacity:0.15}}).bindTooltip(z.name).addTo(m); }});
var lines = {json.dumps(lines)};
lines.forEach(function(l){{ L.polyline(l.pts, {{color: l.eca ? '#FF3B30' : '#007AFF', weight: 3}}).bindTooltip(l.name).addTo(m); }});
</script></body></html>"""
    with open("eca_preview.html", "w", encoding="utf-8") as f:
        f.write(html)
    print(f"{len(rows)} rota. ECA'ya giren rotalar:")
    for _, n, t, e, p in rows:
        if e > 0:
            print(f"  {n:<40} {e:>7,.0f} / {t:>7,.0f} nm  ({p}%)")
    print("Kaydedildi: eca_preview.html  ->  start eca_preview.html")


if __name__ == "__main__":
    main()
