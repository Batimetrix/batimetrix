"""
Observed sea ice at the approaches of the Finnish and Swedish winter ports.

The Baltic ice charts are drawn every day of the ice season by the ice analysts of FMI and SMHI
and gridded at about 1 km by the Copernicus Marine Service (SEAICE_BAL_SEAICE_L4_NRT_OBSERVATIONS_011_004:
FMI-BAL-SEAICE_CONC-L4-NRT-OBS, ice_concentration in %, and FMI-BAL-SEAICE_THICK-L4-NRT-OBS,
ice_thickness in cm; the chart shows the situation at about 13-14 UTC and is out by about 15:30 UTC).

For every winter port with a restriction this season (the ice window's snapshot) this reads the
cells within RADIUS_KM of the port: the highest and mean ice concentration, the share of cells
with at least 30 % ice, and the mean and highest thickness where there is ice. Beside it, the
Copernicus Baltic model's sea-ice concentration (siconc, the field Tirion's Baltic routes use, B4)
for the same cells at the chart's time: the daily check of that model against what the analysts saw.

Out of season the charts stop; the file then says so (in_season false) instead of going stale.

  python baltic_ice.py --snapshot aisbranch/winter          (writes aisbranch/winter/charts.json)
"""
import argparse
import json
import math
import os
from datetime import datetime, timedelta, timezone

import numpy as np

CONC_ID, CONC_VAR = "FMI-BAL-SEAICE_CONC-L4-NRT-OBS", "ice_concentration"
THICK_ID, THICK_VAR = "FMI-BAL-SEAICE_THICK-L4-NRT-OBS", "ice_thickness"
PRODUCT = "SEAICE_BAL_SEAICE_L4_NRT_OBSERVATIONS_011_004"
RADIUS_KM = 20.0
ICE_PCT = 30.0                   # "ice" for the share of cells
DAYS_BACK = 4
SEASON_GAP_D = 4                 # no chart for this long: out of season (or the charts have stopped)
ATTRIBUTION = ("E.U. Copernicus Marine Service Information: Baltic Sea ice charts by the Finnish "
               "Meteorological Institute (FMI) and the Swedish Meteorological and Hydrological Institute (SMHI)")


def iso(t):
    return datetime.fromtimestamp(float(t), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def season_start(now):
    y = now.year if now.month >= 7 else now.year - 1
    return datetime(y, 10, 1, tzinfo=timezone.utc)


def ports_this_season(snapshot_file, now):
    """Finnish and Swedish ports of the ice window with a restriction that started this season or is open."""
    with open(snapshot_file, encoding="utf-8") as f:
        snap = json.load(f)
    s0 = season_start(now)
    out = {}
    for p in snap.get("ports") or []:
        if (p.get("country") or "")[:2] not in ("FI", "SE") or not p.get("locode"):
            continue
        for r in p.get("restrictions") or []:
            st, en = r.get("start"), r.get("end")
            st = datetime.fromisoformat(st.replace("Z", "+00:00")) if st else None
            en = datetime.fromisoformat(en.replace("Z", "+00:00")) if en else None
            if (st and st >= s0) or (en is None or en >= s0):
                out[p["locode"]] = p.get("name") or p["locode"]
                break
    return out


def _clean(a):
    a = np.asarray(a, dtype="float32")
    return np.where(np.isfinite(a) & (a >= 0), a, np.nan)


def sample(lat, lon, grid, lat0, lon0, radius_km=RADIUS_KM):
    """Values of a 2-D grid (lat x lon) within radius_km of (lat0, lon0), land and fill removed."""
    lat, lon = np.asarray(lat), np.asarray(lon)
    dlat = radius_km / 111.2
    dlon = radius_km / (111.2 * max(0.2, math.cos(math.radians(lat0))))
    i = np.where((lat >= lat0 - dlat) & (lat <= lat0 + dlat))[0]
    j = np.where((lon >= lon0 - dlon) & (lon <= lon0 + dlon))[0]
    if not i.size or not j.size:
        return np.array([], dtype="float32")
    la, lo = np.meshgrid(lat[i], lon[j], indexing="ij")
    d = 111.2 * np.sqrt((la - lat0) ** 2 + ((lo - lon0) * math.cos(math.radians(lat0))) ** 2)
    v = _clean(np.asarray(grid)[np.ix_(i, j)])[d <= radius_km]
    return v[np.isfinite(v)]


def port_row(code, name, pos, conc, thick, model, radius_km=RADIUS_KM):
    """conc / thick / model: (lat, lon, 2-D array) or None."""
    lat0, lon0 = pos
    row = {"locode": code, "name": name, "lat": round(lat0, 4), "lon": round(lon0, 4)}
    c = sample(*conc[:2], conc[2], lat0, lon0, radius_km) if conc else np.array([])
    row["cells"] = int(c.size)
    if c.size:
        row.update(conc_max=round(float(c.max())), conc_mean=round(float(c.mean()), 1),
                   share_ice=round(float((c >= ICE_PCT).mean()), 3))
    if thick:
        th = sample(*thick[:2], thick[2], lat0, lon0, radius_km)
        th = th[th > 0]
        if th.size:
            row.update(thick_mean_cm=round(float(th.mean())), thick_max_cm=round(float(th.max())))
    if model and c.size:
        m = sample(*model[:2], model[2], lat0, lon0, radius_km)
        if m.size:
            row["model_conc_mean"] = round(float(m.mean()) * (100.0 if np.nanmax(m) <= 1.0 else 1.0), 1)
    return row


def agreement(rows):
    """The model against the charts, over the ports where either saw ice."""
    pairs = [(r["conc_mean"], r["model_conc_mean"]) for r in rows
             if "conc_mean" in r and "model_conc_mean" in r and max(r["conc_mean"], r["model_conc_mean"]) >= 5]
    if not pairs:
        return {"n": 0}
    d = np.array([m - c for c, m in pairs])
    both = sum(1 for c, m in pairs if (c >= ICE_PCT) == (m >= ICE_PCT))
    return {"n": len(pairs), "mae_pct": round(float(np.abs(d).mean()), 1), "bias_pct": round(float(d.mean()), 1),
            "same_side_of_30pct": round(both / len(pairs), 3),
            "note": "model minus chart, in percentage points of ice concentration, port approaches with ice in either"}


def open_latest(ds_id, var, bbox, t0, t1, log):
    """The newest daily chart of one dataset as (time, lat, lon, 2-D array), or None. The dimension
    names are found, not assumed (the product manual spells them both latitude/longitude and lat/lon)."""
    import copernicusmarine
    try:
        ds = copernicusmarine.open_dataset(
            dataset_id=ds_id, variables=[var],
            minimum_longitude=bbox[0], maximum_longitude=bbox[2], minimum_latitude=bbox[1], maximum_latitude=bbox[3],
            start_datetime=datetime.fromtimestamp(t0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
            end_datetime=datetime.fromtimestamp(t1, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"))
    except Exception as e:  # noqa
        log.append(f"{ds_id}: {str(e)[:160]}")
        return None
    names = {n.lower(): n for n in list(ds.dims) + list(ds.coords)}
    la = next((names[k] for k in ("latitude", "lat") if k in names), None)
    lo = next((names[k] for k in ("longitude", "lon") if k in names), None)
    tn = next((names[k] for k in ("time", "t") if k in names), None)
    log.append(f"{ds_id}: dims {dict(ds.sizes)}, vars {list(ds.data_vars)}")
    if not (la and lo and tn) or var not in ds or ds.sizes.get(tn, 0) == 0:
        return None
    da = ds[var].isel({tn: -1})
    extra = [d for d in da.dims if d not in (la, lo)]
    if extra:
        da = da.isel({d: 0 for d in extra})
    da = da.transpose(la, lo).load()
    tval = np.datetime64(ds[tn].values[-1], "s").astype("int64")
    return float(tval), ds[la].values.astype("float64"), ds[lo].values.astype("float64"), da.values.astype("float32")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--snapshot", required=True, help="the ice window's folder (holds latest.json)")
    a = ap.parse_args()
    import missed_departures as md
    from validate_baltic import ICE_IDS
    now = datetime.now(timezone.utc)
    log = []
    ports = ports_this_season(os.path.join(a.snapshot, "latest.json"), now)
    pos, src = md.port_positions(set(ports))
    log.append(f"{len(ports)} ports with a restriction this season; positions: {src}")
    have = {c: pos[c] for c in ports if c in pos}
    out = {"schema": "tirion.ice-charts/1", "made_utc": iso(now.timestamp()), "product": PRODUCT,
           "datasets": [CONC_ID, THICK_ID], "attribution": ATTRIBUTION, "radius_km": RADIUS_KM,
           "chart_time": None, "in_season": False, "ports": [], "agreement": {"n": 0}, "log": log}
    if have:
        lats = [p[0] for p in have.values()]
        lons = [p[1] for p in have.values()]
        pad = 0.5
        bbox = (min(lons) - pad, min(lats) - pad, max(lons) + pad, max(lats) + pad)
        t1 = now.timestamp()
        t0 = (now - timedelta(days=DAYS_BACK)).timestamp()
        got = open_latest(CONC_ID, CONC_VAR, bbox, t0, t1, log)
        if got is None:
            log.append("no ice chart in the last days (out of season, or the product is late)")
        else:
            tc, la, lo, vc = got
            out["chart_time"] = iso(tc)
            out["in_season"] = now.timestamp() - tc <= SEASON_GAP_D * 86400
            conc = (la, lo, vc)
            gt = open_latest(THICK_ID, THICK_VAR, bbox, t0, t1, log)
            thick = (gt[1], gt[2], gt[3]) if gt else None
            model = None
            mid, gm = md.load_period(ICE_IDS, ["siconc"], bbox, tc - 3 * 3600, tc + 3 * 3600, step_h=1)
            if gm is not None:
                k = int(np.argmin(np.abs(gm.t - tc)))
                model = (gm.lat, gm.lon, gm.arrs["siconc"][k])
                out["model"] = {"dataset": mid, "time": iso(gm.t[k])}
            else:
                log.append("model sea ice not available for the chart's time")
            out["ports"] = sorted((port_row(c, ports[c], have[c], conc, thick, model) for c in have),
                                  key=lambda r: (r["locode"][:2], -r.get("conc_mean", -1)))
            out["agreement"] = agreement(out["ports"])
    os.makedirs(a.snapshot, exist_ok=True)
    path = os.path.join(a.snapshot, "charts.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, allow_nan=False)
    os.replace(tmp, path)
    ag = out["agreement"]
    iced = sum(1 for r in out["ports"] if r.get("share_ice", 0) > 0)
    print(f"Ice charts: chart {out['chart_time']}, in season {out['in_season']}, {len(out['ports'])} ports, "
          f"{iced} with ice at the approach; model vs chart: n={ag.get('n')}, MAE {ag.get('mae_pct')} pp, "
          f"bias {ag.get('bias_pct')} pp")


if __name__ == "__main__":
    main()
