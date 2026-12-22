import ast, json, glob, datetime, os
import numpy as np
import xarray as xr

# 1) ROUTES sozlugunu app2.py'den guvenli sekilde oku (calistirmadan)
src = open('app2.py', encoding='utf-8').read()
tree = ast.parse(src)
ROUTES = None
for node in tree.body:
    if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'ROUTES' for t in node.targets):
        ROUTES = ast.literal_eval(node.value)
        break
if ROUTES is None:
    raise SystemExit('ROUTES not found')
print('Routes found:', len(ROUTES))

# The last build, read before it is replaced: if no OSCAR file can be opened this time, its
# currents are kept with their own date instead of being dropped.
try:
    PREV = json.load(open('ssh_live.json', encoding='utf-8'))
except (OSError, ValueError):
    PREV = {}

# 2) En son NASA-SSH dosyasini ac
f = sorted(glob.glob('ssh_data/*.nc'))[-1]
ds = xr.open_dataset(open(f, 'rb'), engine='h5netcdf')
ssha = ds['ssha'].values
counts = ds['counts'].values
lats = ds['latitude'].values
lons = ds['longitude'].values

g, omega, R = 9.81, 7.2921e-5, 6371000.0
dlat = np.deg2rad(0.5) * R

def sample(lat, lon):
    lon360 = lon % 360
    i = int(np.argmin(np.abs(lats - lat)))
    j = int(np.argmin(np.abs(lons - lon360)))
    nearest = False
    if np.isnan(ssha[i, j]):
        found = None
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                ii, jj = i + di, (j + dj) % len(lons)
                if 0 <= ii < len(lats) and not np.isnan(ssha[ii, jj]):
                    found = (ii, jj); break
            if found: break
        if not found:
            return None
        i, j = found
        nearest = True
    out = {'ssha': round(float(ssha[i, j]), 4),
           'counts': int(counts[i, j]),
           'nearest_cell': nearest,
           'u': None, 'v': None, 'speed': None}
    if abs(lat) > 5 and 1 <= i < len(lats) - 1:
        fc = 2 * omega * np.sin(np.deg2rad(lat))
        dlon = np.deg2rad(0.5) * R * np.cos(np.deg2rad(lat))
        n, s = ssha[i + 1, j], ssha[i - 1, j]
        e, w = ssha[i, (j + 1) % len(lons)], ssha[i, (j - 1) % len(lons)]
        if not np.isnan([n, s, e, w]).any():
            u = -(g / fc) * (n - s) / (2 * dlat)
            v = (g / fc) * (e - w) / (2 * dlon)
            out['u'] = round(float(u), 4)
            out['v'] = round(float(v), 4)
            out['speed'] = round(float((u ** 2 + v ** 2) ** 0.5), 4)
    return out

# 3) Tum rota noktalarini hesapla
points = {}
total = with_ssh = with_cur = 0
for rkey, route in ROUTES.items():
    for wp in route.get('waypoints', []):
        key = f"{wp['lat']:.2f},{wp['lon']:.2f}"
        if key in points:
            continue
        total += 1
        r = sample(wp['lat'], wp['lon'])
        points[key] = r
        if r:
            with_ssh += 1
            if r['speed'] is not None:
                with_cur += 1

meta = {
    'source': 'NASA_SSH_REF_SIMPLE_GRID_V11 (NASA PO.DAAC)',
    'file': f.replace('\\', '/').split('/')[-1],
    'data_start': ds.attrs.get('time_coverage_start'),
    'data_end': ds.attrs.get('time_coverage_end'),
    'grid_resolution_deg': 0.5,
    'generated_utc': datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
    'current_note': 'Anomaly geostrophic current derived from SSHA gradients (not total current).',
}
# 16 Ocean Intel / Globe zones (parsed from app2.py)
import re
zones = {}
for m in re.finditer(r'\{name:"([^"]+)",\s*lat:([-\d.]+),\s*lon:([-\d.]+),\s*dev:', src):
    zname, zlat, zlon = m.group(1), float(m.group(2)), float(m.group(3))
    zkey = f"{zlat:.2f},{zlon:.2f}"
    if zkey in zones:
        continue
    r = sample(zlat, zlon)
    if r:
        zones[zkey] = {'name': zname, 'ssha': r['ssha'], 'counts': r['counts'], 'nearest_cell': r['nearest_cell']}
print('Zones with SSH  :', len(zones))
currents = {}
try:
    # newest day by the date in the name (oscar_currents_nrt_YYYYMMDD / _interim_YYYYMMDD):
    # sorting the names would put any NRT file after any interim one
    of = max(glob.glob('oscar_data/*.nc'), key=lambda p: re.search(r'(\d{8})', os.path.basename(p)).group(1))
    product = 'OSCAR_L4_OC_INTERIM_V2.0' if 'interim' in os.path.basename(of) else 'OSCAR_L4_OC_NRT_V2.0'
    od = xr.open_dataset(open(of, 'rb'), engine='h5netcdf', decode_times=False)
    olat = od['lat'].values
    olon = od['lon'].values
    U = od['u'].values[0]
    V = od['v'].values[0]
    def osample(lat, lon):
        i = int(np.argmin(np.abs(olon - (lon % 360))))
        j = int(np.argmin(np.abs(olat - lat)))
        best = None
        for r in range(0, 3):
            for di in range(-r, r + 1):
                for dj in range(-r, r + 1):
                    ii, jj = (i + di) % len(olon), j + dj
                    if 0 <= jj < len(olat) and not np.isnan(U[ii, jj]):
                        d = di * di + dj * dj
                        if best is None or d < best[0]:
                            best = (d, ii, jj)
            if best:
                break
        if not best:
            return None
        _, ii, jj = best
        u, v = float(U[ii, jj]), float(V[ii, jj])
        return {'u': round(u, 4), 'v': round(v, 4), 'speed': round(float(np.hypot(u, v)), 4), 'nearest_cell': best[0] > 0}
    for rkey, route in ROUTES.items():
        for wp in route.get('waypoints', []):
            key = f"{wp['lat']:.2f},{wp['lon']:.2f}"
            if key not in currents:
                currents[key] = osample(wp['lat'], wp['lon'])
    for key in zones:
        la, lo = map(float, key.split(','))
        if key not in currents:
            currents[key] = osample(la, lo)
    meta['currents_source'] = product + ' (NASA PO.DAAC / ESR), total surface current, 0.25 deg, daily'
    meta['currents_date'] = od.attrs.get('time_coverage_start')
    print('Currents with data:', sum(1 for c in currents.values() if c), '/', len(currents))
except Exception as e:
    print('::warning::OSCAR not added: ' + str(e))
    pm = PREV.get('meta') or {}
    if PREV.get('currents') and pm.get('currents_date'):
        currents = PREV['currents']
        meta['currents_source'] = pm.get('currents_source')
        meta['currents_date'] = pm.get('currents_date')
        meta['currents_carried_over'] = True
        print('Kept the last currents, dated', pm.get('currents_date'))
json.dump({'meta': meta, 'points': points, 'zones': zones, 'currents': currents}, open('ssh_live.json', 'w', encoding='utf-8'), indent=1)

print('Unique waypoints:', total)
print('With SSH data   :', with_ssh)
print('With current    :', with_cur)
print('Saved ssh_live.json')
