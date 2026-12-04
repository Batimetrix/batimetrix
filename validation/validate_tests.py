import io, os, sys
import numpy as np, pandas as pd, requests, xarray as xr, zstandard as zstd, earthaccess

arg = sys.argv[1]
prefix, day_list = arg.split(':', 1)
REGION = prefix.split('-', 1)[1] if '-' in prefix else 'florida'
days = [d.strip() for d in day_list.split(',')]
BOX = {'florida': (23.5, 27.5, -81.5, -79.0), 'hatteras': (33.5, 36.5, -77.0, -74.0)}[REGION]
PORTS = {'florida': [(25.77, -80.17), (26.09, -80.12), (26.77, -80.05), (24.56, -81.80)],
         'hatteras': [(34.72, -76.71)]}[REGION]
COLS = ['mmsi', 'latitude', 'longitude', 'sog', 'cog', 'vessel_type', 'length', 'status']
OSCAR = ['OSCAR_L4_OC_NRT_V2.0', 'OSCAR_L4_OC_INTERIM_V2.0', 'OSCAR_L4_OC_FINAL_V2.0']
VARIANTS = ['tot', 'geo', 'plc']
earthaccess.login(strategy='environment')
os.makedirs('results', exist_ok=True)


def red(a, b):
    return round(100 * (1 - np.var(b) / np.var(a)), 1)


def load_ais(day):
    url = f'https://noaaocm.blob.core.windows.net/ais/csv2/csv2025/ais-{day}.csv.zst'
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        text = io.TextIOWrapper(zstd.ZstdDecompressor().stream_reader(r.raw), encoding='utf-8', errors='replace')
        parts = []
        for ch in pd.read_csv(text, chunksize=500_000, low_memory=False, usecols=COLS):
            for c in COLS[1:]:
                ch[c] = pd.to_numeric(ch[c], errors='coerce')
            parts.append(ch[ch['latitude'].between(BOX[0], BOX[1]) & ch['longitude'].between(BOX[2], BOX[3])])
    df = pd.concat(parts, ignore_index=True)
    big = df[df['vessel_type'].between(70, 89) & (df['length'] >= 100) & df['sog'].between(8, 25)
             & df['cog'].between(0, 360) & ((df['status'] == 0) | df['status'].isna())].copy()
    far = np.ones(len(big), dtype=bool)
    for plat, plon in PORTS:
        dkm = np.hypot((big['latitude'] - plat) * 111, (big['longitude'] - plon) * 111 * np.cos(np.deg2rad(plat)))
        far &= (dkm > 15).values
    return big[far]


def load_oscar(day):
    for sn in OSCAR:
        res = earthaccess.search_data(short_name=sn, temporal=(day, day))
        if res:
            f = earthaccess.download(res[:1], local_path='oscar')[0]
            od = xr.open_dataset(f, engine='h5netcdf', decode_times=False)
            o = {k: od[k].values[0] for k in ['u', 'v', 'ug', 'vg']}
            o['lat'], o['lon'] = od['lat'].values, od['lon'].values
            od.close()
            os.remove(f)
            return o, sn
    return None, 'none'


def along(o, ku, kv, df):
    lon, lat = o['lon'], o['lat']
    ii = np.clip(np.rint(((df['longitude'].values % 360) - lon[0]) / (lon[1] - lon[0])).astype(int), 0, len(lon) - 1)
    jj = np.clip(np.rint((df['latitude'].values - lat[0]) / (lat[1] - lat[0])).astype(int), 0, len(lat) - 1)
    cog = np.deg2rad(df['cog'].values)
    return (o[ku][ii, jj] * np.sin(cog) + o[kv][ii, jj] * np.cos(cog)) * 1.94384


rows, pooled = [], []
for day in days:
    big = load_ais(day)
    o, src = load_oscar(day)
    prev = f'{int(day[:4]) - 1}{day[4:]}'
    op, src_p = load_oscar(prev)
    big['c_tot'] = along(o, 'u', 'v', big)
    big['c_geo'] = along(o, 'ug', 'vg', big)
    big['c_plc'] = along(op, 'u', 'v', big) if op is not None else np.nan
    big = big.dropna(subset=['c_tot', 'c_geo', 'c_plc'])
    w = big[big.groupby('mmsi')['sog'].transform('size') >= 20].copy()
    if w['mmsi'].nunique() < 3:
        print(day, 'too few vessels', flush=True)
        continue
    w['sog_a'] = w['sog'] - w.groupby('mmsi')['sog'].transform('mean')
    row = {'day': day, 'vessels': w['mmsi'].nunique(), 'positions': len(w), 'oscar': src, 'placebo_day': prev,
           'placebo_src': src_p}
    for v in VARIANTS:
        w[f'a_{v}'] = w[f'c_{v}'] - w.groupby('mmsi')[f'c_{v}'].transform('mean')
        row[f'slope_{v}'] = round(np.polyfit(w[f'a_{v}'], w['sog_a'], 1)[0], 2)
        row[f'r_{v}'] = round(np.corrcoef(w[f'a_{v}'], w['sog_a'])[0, 1], 2)
    w['day'] = day
    pooled.append(w[['day', 'sog_a'] + [f'a_{v}' for v in VARIANTS]])
    rows.append(row)
    print(row, flush=True)

out = pd.DataFrame(rows)
P = pd.concat(pooled, ignore_index=True)
for v in VARIANTS:
    cv = []
    for d in out['day']:
        tr, te = P[P['day'] != d], P[P['day'] == d]
        k = np.polyfit(tr[f'a_{v}'], tr['sog_a'], 1)[0]
        cv.append(red(te['sog_a'], te['sog_a'] - k * te[f'a_{v}']))
    out[f'cv_{v}'] = cv
out.to_csv(f'results/tests_{REGION}.csv', index=False)
pd.set_option('display.width', 250)
print('\n' + out.drop(columns=['placebo_day']).to_string(index=False))
names = {'tot': 'total (u,v)', 'geo': 'geostrophic (ug,vg)', 'plc': 'placebo (1 year earlier)'}
print(f'\nREGION {REGION} | positions {len(P):,}')
for v in VARIANTS:
    s = np.polyfit(P[f'a_{v}'], P['sog_a'], 1)[0]
    r = np.corrcoef(P[f'a_{v}'], P['sog_a'])[0, 1]
    print(f'{names[v]:<26} slope {s:.2f} | r {r:.2f} | CV variance reduction mean {out[f"cv_{v}"].mean():.1f}%')
