"""
Batimetrix - check the wave/wind/current model against real ships (Baltic Sea).

Reads the AIS snapshots written by fetch_baltic_ais.py, samples Copernicus Marine data
at every ship position (hourly waves VHM0/VMDR, surface currents uo/vo, sea ice siconc,
hourly L4 wind), runs the same model as the site (wave_model.py) and compares.

Method (within-leg comparison):
  A leg = one ship's consecutive positions with gaps under 90 minutes. Within a leg the
  engine setting is taken as steady, so the speed over ground (SOG) changes because of
  waves, wind and current, plus noise and manoeuvres. For every position the model gives
  three predicted speed changes in knots:
      waves   = -V * Aertssen speed loss       (V = the leg's median speed)
      wind    = -V * air-drag speed loss
      current = current component along the course over ground
  Each one minus its leg mean is compared with the observed SOG minus the leg mean:
      dSOG = b_waves * dWaves + b_wind * dWind + b_current * dCurrent
  b = 1: the model has the size of the effect right. b = 0: it explains nothing.
  b_current is also a check of the pipeline itself: a current adds to SOG directly.
  95 % intervals come from resampling whole ships (cluster bootstrap).
  Skill = share of the within-leg speed variance the model explains as it is (b = 1).

  Within a leg, ships mostly hold the speed they chose for it: the within-leg figures show how
  ships react to short changes, not how much a whole leg slows in rough seas. That is measured
  between legs.

Method (between legs, the one that answers "how much time does rough weather cost?"):
  Every leg in rough seas (Hs >= 2 m) is set against the same ship's own legs in calm seas
  (Hs < 1 m) at a similar draught (within 10 %, when the ship reports it), so the ship's own
  service speed and load drop out. Legs where the model gives waves a cost of at least 0.4 kn
  are "head or bow seas"; the rest "beam or following seas". One value per ship and class, then
  the observed slowdown over the model's, with a 95 % interval from resampling ships. The legs of
  every run are kept (validation/legs_history.csv.gz) so that storms add up across runs; a change to
  the model is not suggested before two separate storms agree.

Data: E.U. Copernicus Marine Service Information (BALTICSEA_ANALYSISFORECAST_WAV_003_010,
BALTICSEA_ANALYSISFORECAST_PHY_003_006, WIND_GLO_PHY_L4_NRT_012_004).
AIS: Source: Fintraffic / digitraffic.fi, license CC 4.0 BY.

Usage (Copernicus login needed):
    python validate_baltic.py --ais aisbranch/ais --out aisbranch/validation --days 14
Do not add copernicusmarine or pandas to requirements.txt; the workflow installs them.
"""
import argparse
import glob
import json
import math
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import wave_model as wm

WAV_IDS = ["cmems_mod_bal_wav_anfc_PT1H-i", "cmems_mod_bal_wav_anfc_PT1h-i"]
PHY_IDS = ["cmems_mod_bal_phy_anfc_PT1H-i", "cmems_mod_bal_phy_anfc_PT15M-i"]
ICE_IDS = ["cmems_mod_bal_phy_anfc_PT1H-i"]
WIND_IDS = ["cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H"]

GAP_S = 90 * 60          # a longer gap starts a new leg
MIN_LEG_N = 5
MIN_LEG_SPAN_S = 60 * 60
MIN_SOG, MAX_SOG = 5.0, 25.0
MIN_LEN = 50.0           # m
MAX_DRIFT = 30.0         # deg between heading and course: more = manoeuvring
STEADY = (0.6, 1.25)     # keep positions within this share of the leg's median speed
TRIM_KN = 4.0            # |SOG - leg mean| above this = a manoeuvre, not weather
ICE_MAX = 0.01           # sea-ice concentration above this: dropped
MAX_DT_S = 90 * 60       # model field must be this close in time
SEARCH = 3               # cells searched for the nearest sea cell
BOOT = 500
MS_TO_KN = wm.MS_TO_KN
CALM_HS, ROUGH_HS = 1.0, 2.0     # m (the leg's highest Hs)
HEAD_KN = 0.4                    # the model gives waves at least this cost on the leg: head or bow seas
MIN_BASE_KN = 6.0
DRAUGHT_TOL = 0.10               # a calm leg is a reference only at a draught within 10 %
EPISODE_GAP_D = 2                # rough-sea days further apart than this are separate storms
NEED_EPISODES, NEED_SHIPS = 2, 30
HISTORY_KEEP_D = 400


# ---------- AIS ----------
def load_snapshots(ais_dir, days=None, now=None):
    files = sorted(glob.glob(os.path.join(ais_dir, "*", "*.csv.gz")))
    if days:
        now = now or datetime.now(timezone.utc)
        first = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        files = [f for f in files if os.path.basename(os.path.dirname(f)) >= first]
    frames = []
    for f in files:
        try:
            frames.append(pd.read_csv(f))
        except Exception as e:  # noqa: a broken file must not stop the report
            print(f"  skipped {f}: {str(e)[:80]}")
    if not frames:
        return pd.DataFrame(), 0
    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates(["mmsi", "t"]).sort_values(["mmsi", "t"]).reset_index(drop=True)
    return df, len(files)


def angle_diff(a, b):
    return np.abs((a - b + 180.0) % 360.0 - 180.0)


def dwt_for_length(length_m):
    """DWT that makes wave_model.lpp_from_dwt() return this ship's length (Lpp ~ 0.97 LOA)."""
    lpp = 0.97 * np.asarray(length_m, dtype=float)
    return (lpp / 5.8) ** (1.0 / 0.33)


def clean(df):
    n0 = len(df)
    df = df.copy()
    for c in ["sog", "cog", "hdg", "nav", "type", "len", "lat", "lon", "t"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["draught_dm"] = pd.to_numeric(df["draught_dm"], errors="coerce") if "draught_dm" in df else np.nan
    df.loc[~(df["draught_dm"] > 0), "draught_dm"] = np.nan          # 0 = not reported
    df = df[df["type"].between(70, 89) & df["sog"].between(MIN_SOG, MAX_SOG)]
    df = df[df["nav"].isna() | df["nav"].isin([0, 15])]
    df = df[df["cog"].notna() & (df["len"] >= MIN_LEN)]
    df["bow"] = df["hdg"].where(df["hdg"].notna(), df["cog"])
    df = df[angle_diff(df["bow"], df["cog"]) <= MAX_DRIFT]
    df = df.sort_values(["mmsi", "t"])
    new = (df["mmsi"] != df["mmsi"].shift()) | ((df["t"] - df["t"].shift()) > GAP_S)
    df["leg"] = new.cumsum()
    med = df.groupby("leg")["sog"].transform("median")
    df = df[(df["sog"] >= STEADY[0] * med) & (df["sog"] <= STEADY[1] * med)]
    df = keep_good_legs(df)
    df["v_leg"] = df.groupby("leg")["sog"].transform("median")
    df["dwt"] = dwt_for_length(df["len"])
    print(f"AIS positions: {n0} -> {len(df)} usable in {df['leg'].nunique()} legs "
          f"of {df['mmsi'].nunique()} ships")
    return df.reset_index(drop=True)


def keep_good_legs(df):
    g = df.groupby("leg")["t"]
    ok = (g.transform("size") >= MIN_LEG_N) & ((g.transform("max") - g.transform("min")) >= MIN_LEG_SPAN_S)
    return df[ok]


# ---------- model fields ----------
def _epoch(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()


class Grid:
    """Regular grid: t (epoch s), lat, lon (1-D, ascending), arrays [time, lat, lon]."""

    def __init__(self, t, lat, lon, arrs):
        t, lat, lon = (np.asarray(x, dtype=float) for x in (t, lat, lon))
        arrs = {k: np.asarray(v, dtype="float32") for k, v in arrs.items()}
        if lat.size > 1 and lat[0] > lat[-1]:
            lat = lat[::-1]
            arrs = {k: v[:, ::-1, :] for k, v in arrs.items()}
        if lon.size > 1 and lon[0] > lon[-1]:
            lon = lon[::-1]
            arrs = {k: v[:, :, ::-1] for k, v in arrs.items()}
        self.t, self.lat, self.lon, self.arrs = t, lat, lon, arrs

    @staticmethod
    def _nearest(axis, x):
        i = np.clip(np.searchsorted(axis, x), 1, max(axis.size - 1, 1))
        if axis.size == 1:
            return np.zeros_like(i)
        left = axis[i - 1]
        right = axis[i]
        return np.where(np.abs(x - left) <= np.abs(right - x), i - 1, i)

    def sample(self, var, ts, lats, lons):
        a = self.arrs[var]
        lons = np.where((lons < 0) & (self.lon.max() > 180), lons + 360.0, lons)
        k = self._nearest(self.t, ts)
        i = self._nearest(self.lat, lats)
        j = self._nearest(self.lon, lons)
        out = a[k, i, j].astype(float)
        far_t = np.abs(self.t[k] - ts) > MAX_DT_S
        outside = ((lats < self.lat[0] - 0.1) | (lats > self.lat[-1] + 0.1) |
                   (lons < self.lon[0] - 0.1) | (lons > self.lon[-1] + 0.1))
        miss = ~np.isfinite(out) & ~far_t & ~outside
        if miss.any():                                  # coast: nearest sea cell
            offs = sorted(((di, dj) for di in range(-SEARCH, SEARCH + 1)
                           for dj in range(-SEARCH, SEARCH + 1) if di or dj),
                          key=lambda o: o[0] ** 2 + o[1] ** 2)
            idx = np.where(miss)[0]
            for di, dj in offs:
                if idx.size == 0:
                    break
                ii = np.clip(i[idx] + di, 0, self.lat.size - 1)
                jj = np.clip(j[idx] + dj, 0, self.lon.size - 1)
                v = a[k[idx], ii, jj]
                good = np.isfinite(v)
                out[idx[good]] = v[good]
                idx = idx[~good]
        out[far_t | outside] = np.nan
        return out


def load_grid(ds_ids, variables, bbox, t0, t1, depth=False):
    """Open the first dataset that works and return (dataset id, Grid) or (None, None)."""
    import copernicusmarine
    for ds_id in ds_ids:
        try:
            kw = dict(dataset_id=ds_id, variables=variables,
                      minimum_longitude=bbox[0], maximum_longitude=bbox[2],
                      minimum_latitude=bbox[1], maximum_latitude=bbox[3],
                      start_datetime=datetime.fromtimestamp(t0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                      end_datetime=datetime.fromtimestamp(t1, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"))
            if depth:
                kw.update(minimum_depth=0, maximum_depth=3)
            ds = copernicusmarine.open_dataset(**kw).load()
            if "depth" in ds.dims:
                ds = ds.isel(depth=0)
            tt = [_epoch(str(x)[:19] + "Z") for x in ds["time"].values]
            arrs = {v: ds[v].transpose("time", "latitude", "longitude").values for v in variables}
            return ds_id, Grid(tt, ds["latitude"].values, ds["longitude"].values, arrs)
        except Exception as e:  # noqa
            print(f"    {ds_id}: {str(e)[:160]}")
    return None, None


def add_environment(df):
    """Adds hs, wdir, uo, vo, ice, wu, wv columns (NaN where missing), one UTC day at a time."""
    for c in ["hs", "wdir", "uo", "vo", "ice", "wu", "wv"]:
        df[c] = np.nan
    used = {"waves": set(), "currents": set(), "ice": set(), "wind": set()}
    day = (df["t"] // 86400).astype(int)
    for d in sorted(day.unique()):
        m = (day == d).to_numpy()
        sub = df.loc[m]
        ts, la, lo = sub["t"].to_numpy(float), sub["lat"].to_numpy(float), sub["lon"].to_numpy(float)
        bbox = (lo.min() - 0.2, la.min() - 0.2, lo.max() + 0.2, la.max() + 0.2)
        t0, t1 = d * 86400 - 3600, (d + 1) * 86400 + 3600
        print(f"  {datetime.fromtimestamp(d * 86400, tz=timezone.utc):%Y-%m-%d}: {m.sum()} positions")
        for key, ids, var_map, depth in (
                ("waves", WAV_IDS, {"VHM0": "hs", "VMDR": "wdir"}, False),
                ("currents", PHY_IDS, {"uo": "uo", "vo": "vo"}, True),
                ("ice", ICE_IDS, {"siconc": "ice"}, False),
                ("wind", WIND_IDS, {"eastward_wind": "wu", "northward_wind": "wv"}, False)):
            ds_id, g = load_grid(ids, list(var_map), bbox, t0, t1, depth)
            if g is None:
                print(f"    {key}: not available")
                continue
            used[key].add(ds_id)
            for var, col in var_map.items():
                df.loc[m, col] = g.sample(var, ts, la, lo)
            del g
    return df, {k: sorted(v) for k, v in used.items()}


# ---------- model ----------
def predict(df, use_wind):
    pw, pa, pc, rel = [], [], [], []
    for r in df.itertuples(index=False):
        v = r.v_leg
        rel_a = wm.relative_angle(r.bow, r.wdir)
        x_w = wm.speed_loss(r.hs, rel_a, r.dwt)
        x_a = 0.0
        if use_wind:
            area, res = wm.ship_wind_params(r.dwt, v)
            x_a = wm.wind_loss(r.wu, r.wv, r.bow, v, area, res)
        tot = min(x_w + x_a, wm.MAX_LOSS)                 # same cap as voyage()
        if x_w + x_a > 0 and tot < x_w + x_a:             # share the cap in proportion
            f = tot / (x_w + x_a)
            x_w, x_a = x_w * f, x_a * f
        h = math.radians(r.cog)
        pw.append(-v * x_w)
        pa.append(-v * x_a)
        pc.append((r.uo * math.sin(h) + r.vo * math.cos(h)) * MS_TO_KN)
        rel.append(rel_a)
    df["p_wave"], df["p_wind"], df["p_cur"], df["rel"] = pw, pa, pc, rel
    return df


# ---------- statistics ----------
def demean(df, cols):
    return df[cols] - df.groupby("leg")[cols].transform("mean")


def _solve(xtx, xty):
    try:
        return np.linalg.solve(xtx, xty)
    except np.linalg.LinAlgError:
        return np.linalg.lstsq(xtx, xty, rcond=None)[0]


def fit(df, names, seed=7):
    """Within-leg OLS of dSOG on the demeaned predictions, cluster bootstrap by ship."""
    X = demean(df, names).to_numpy(float)
    y = demean(df, ["sog"]).to_numpy(float)[:, 0]
    keep = np.abs(y) <= TRIM_KN
    X, y, ships = X[keep], y[keep], df["mmsi"].to_numpy()[keep]
    tot = X.sum(axis=1)
    beta = _solve(X.T @ X, X.T @ y)
    b_tot = float(tot @ y / (tot @ tot)) if tot @ tot > 0 else float("nan")
    sst = float(y @ y)
    skill = 1.0 - float(((y - tot) ** 2).sum()) / sst if sst > 0 else float("nan")
    r2 = 1.0 - float(((y - X @ beta) ** 2).sum()) / sst if sst > 0 else float("nan")
    # per-ship sums, then resample ships
    uniq, inv = np.unique(ships, return_inverse=True)
    k = len(names)
    xtx = np.zeros((len(uniq), k, k))
    xty = np.zeros((len(uniq), k))
    tt = np.zeros(len(uniq))
    ty = np.zeros(len(uniq))
    np.add.at(xtx, inv, X[:, :, None] * X[:, None, :])
    np.add.at(xty, inv, X * y[:, None])
    np.add.at(tt, inv, tot * tot)
    np.add.at(ty, inv, tot * y)
    rng = np.random.default_rng(seed)
    bs, bts = [], []
    for _ in range(BOOT):
        s = rng.integers(0, len(uniq), len(uniq))
        bs.append(_solve(xtx[s].sum(0), xty[s].sum(0)))
        d = tt[s].sum()
        bts.append(ty[s].sum() / d if d > 0 else np.nan)
    bs, bts = np.array(bs), np.array(bts)

    def ci(a):
        return [round(float(np.nanpercentile(a, 2.5)), 2), round(float(np.nanpercentile(a, 97.5)), 2)]

    coef = {n: {"b": round(float(beta[i]), 2), "ci95": ci(bs[:, i]),
                "spread_kn": round(float(X[:, i].std()), 3)} for i, n in enumerate(names)}
    return {"coef": coef, "total": {"b": round(b_tot, 2), "ci95": ci(bts)},
            "skill_pct": round(100 * skill, 1), "r2_fit_pct": round(100 * r2, 1),
            "n_used": int(keep.sum()), "n_trimmed": int((~keep).sum()),
            "sd_dsog_kn": round(float(y.std()), 3), "_X": X, "_y": y}


def calibration_bins(X, y, names, nbins=8):
    """Predicted vs observed weather speed change (current removed), in equal-count bins."""
    iw = [i for i, n in enumerate(names) if n != "p_cur"]
    ic = names.index("p_cur") if "p_cur" in names else None
    pred = X[:, iw].sum(axis=1)
    obs = y - (X[:, ic] if ic is not None else 0.0)
    order = np.argsort(pred)
    out = []
    for chunk in np.array_split(order, nbins):
        if chunk.size:
            out.append({"pred_kn": round(float(pred[chunk].mean()), 3),
                        "obs_kn": round(float(obs[chunk].mean()), 3), "n": int(chunk.size)})
    return out


def verdict(c, name):
    b, (lo, hi) = c["b"], c["ci95"]
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return f"{name}: no estimate"
    if c["spread_kn"] < 0.02:
        return f"{name}: too little variation in this period to judge"
    if lo <= 0 <= hi:
        return f"{name}: no clear effect yet (b={b}, 95% {lo}..{hi})"
    if lo <= 1 <= hi:
        return f"{name}: size confirmed (b={b}, 95% {lo}..{hi})"
    if hi < 1:
        return f"{name}: model too strong, real effect ~{b:.2f} x model (95% {lo}..{hi})"
    return f"{name}: model too weak, real effect ~{b:.2f} x model (95% {lo}..{hi})"


def leg_table(df):
    g = df.groupby("leg")
    out = pd.DataFrame({
        "mmsi": g["mmsi"].first(), "imo": g["imo"].first() if "imo" in df else "",
        "start_utc": pd.to_datetime(g["t"].min(), unit="s", utc=True).dt.strftime("%Y-%m-%dT%H:%MZ"),
        "end_utc": pd.to_datetime(g["t"].max(), unit="s", utc=True).dt.strftime("%Y-%m-%dT%H:%MZ"),
        "n": g.size(), "len_m": g["len"].first(), "sog_med_kn": g["sog"].median().round(1),
        "hs_max_m": g["hs"].max().round(1), "pred_wave_kn": g["p_wave"].mean().round(2),
        "pred_wind_kn": g["p_wind"].mean().round(2), "pred_cur_kn": g["p_cur"].mean().round(2),
        "draught_dm": g["draught_dm"].median() if "draught_dm" in df else np.nan,
        "rel_deg": g["rel"].median().round(0) if "rel" in df else np.nan,
    })
    return out


# ---------- between legs ----------
def merge_history(legs, path, now=None):
    """Adds this run's legs to the kept ones (same ship and start: this run's values win)."""
    now = now or datetime.now(timezone.utc)
    old = pd.DataFrame()
    seed = os.path.join(os.path.dirname(path), "legs.csv.gz")     # the first time: start from the last run's legs
    for src in ([path] if os.path.exists(path) else [seed] if os.path.exists(seed) else []):
        try:
            old = pd.read_csv(src, dtype={"mmsi": str})
        except Exception as e:  # noqa: a broken history must not stop the report
            print(f"  legs history unreadable, starting again: {str(e)[:80]}")
    new = legs.copy()
    new["mmsi"] = new["mmsi"].astype(str)
    if len(old):
        # a leg seen again (perhaps cut differently at the edge of the window): this run's version wins
        spans = {m: list(zip(g["start_utc"], g["end_utc"])) for m, g in new.groupby("mmsi")}
        keep = [not any(s0 < e1 and e0 > s1 for s1, e1 in spans.get(m, []))
                for m, s0, e0 in zip(old["mmsi"], old["start_utc"], old["end_utc"])]
        old = old[keep]
    allx = pd.concat([old, new], ignore_index=True) if len(old) else new
    allx = allx.drop_duplicates(["mmsi", "start_utc"], keep="last")
    first = (now - timedelta(days=HISTORY_KEEP_D)).strftime("%Y-%m-%dT%H:%MZ")
    allx = allx[allx["start_utc"] >= first].sort_values(["start_utc", "mmsi"]).reset_index(drop=True)
    return allx


def storm_episodes(days):
    """Sorted UTC days with rough-sea legs -> list of [first, last] storms."""
    out = []
    for d in sorted(set(days)):
        t = datetime.fromisoformat(d)
        if out and (t - datetime.fromisoformat(out[-1][1])).days <= EPISODE_GAP_D:
            out[-1][1] = d
        else:
            out.append([d, d])
    return out


def _class_stats(vals, seed, ratio=True):
    """[(observed share, model share)] one per ship -> medians, ratio and a 95 % interval (ships resampled)."""
    if not vals:
        return None
    obs = np.array([v[0] for v in vals])
    mod = np.array([v[1] for v in vals])
    out = {"ships": len(vals), "observed_pct": round(100 * float(np.median(obs)), 1),
           "model_pct": round(100 * float(np.median(mod)), 1),
           "slower_than_model_share": round(float((obs < mod).mean()), 2)}
    if ratio and len(vals) >= 10 and np.median(mod) < 0:
        rng = np.random.default_rng(seed)
        rs = []
        for _ in range(2000):
            s = rng.integers(0, len(vals), len(vals))
            m = np.median(mod[s])
            if m < 0:
                rs.append(np.median(obs[s]) / m)
        out["ratio"] = round(float(np.median(obs) / np.median(mod)), 2)
        out["ratio_ci95"] = [round(float(np.percentile(rs, 2.5)), 2), round(float(np.percentile(rs, 97.5)), 2)]
    return out


def between_legs(legs, seed=7):
    """A whole leg in rough seas against the same ship's calm legs (see the method above)."""
    lg = legs.copy()
    for c in ["sog_med_kn", "hs_max_m", "pred_wave_kn", "draught_dm"]:
        lg[c] = pd.to_numeric(lg[c], errors="coerce") if c in lg else np.nan
    lg = lg[lg["sog_med_kn"].notna() & lg["hs_max_m"].notna() & lg["pred_wave_kn"].notna()]
    per = {"head": {}, "other": {}}
    days, used, no_ref, other_load = [], 0, 0, 0
    draught_known = 0
    for ship, g in lg.groupby("mmsi"):
        calm = g[g["hs_max_m"] < CALM_HS]
        for r in g[g["hs_max_m"] >= ROUGH_HS].itertuples(index=False):
            ref = calm
            if pd.notna(r.draught_dm) and calm["draught_dm"].notna().any():
                ref = calm[(calm["draught_dm"] - r.draught_dm).abs() <= DRAUGHT_TOL * r.draught_dm]
                if ref.empty:
                    other_load += 1
                    continue
                draught_known += 1
            if ref.empty:
                no_ref += 1
                continue
            base = float(ref["sog_med_kn"].median())
            if base < MIN_BASE_KN:
                continue
            k = "head" if r.pred_wave_kn <= -HEAD_KN else "other"
            day = str(r.start_utc)[:10]
            per[k].setdefault(ship, []).append(((r.sog_med_kn - base) / base, r.pred_wave_kn / base, day))
            days.append(day)
            used += 1
    def one_per_ship(d, a=None, b=None):
        out = []
        for v in d.values():
            v = [x for x in v if a is None or a <= x[2] <= b]
            if v:
                out.append((float(np.median([x[0] for x in v])), float(np.median([x[1] for x in v]))))
        return out

    one = {k: one_per_ship(d) for k, d in per.items()}
    episodes = storm_episodes(days)
    res = {"rough_legs_used": used, "rough_legs_without_calm_reference": no_ref,
           "rough_legs_at_another_load": other_load, "rough_legs_matched_on_draught": draught_known,
           "storms": episodes, "head_or_bow_seas": _class_stats(one["head"], seed),
           "beam_or_following_seas": _class_stats(one["other"], seed + 1, ratio=False),
           "rules": {"calm_hs_m": CALM_HS, "rough_hs_m": ROUGH_HS, "head_if_model_cost_kn": HEAD_KN,
                     "draught_tolerance": DRAUGHT_TOL, "storm_gap_d": EPISODE_GAP_D,
                     "need_storms": NEED_EPISODES, "need_ships": NEED_SHIPS}}
    # each storm on its own, so that one storm cannot carry the result
    res["by_storm"] = [{"from": a, "to": b, "head_or_bow_seas": _class_stats(one_per_ship(per["head"], a, b), seed + 2)}
                       for a, b in episodes]
    h = res["head_or_bow_seas"]
    o = res["beam_or_following_seas"]
    # a storm counts only with enough head-sea ships of its own to give a ratio
    full = [x for x in res["by_storm"] if x["head_or_bow_seas"] and "ratio" in x["head_or_bow_seas"]]
    res["storms_with_enough_ships"] = len(full)
    v = []
    if not h or h["ships"] < 10 or "ratio" not in h:
        v.append("between legs, head or bow seas: not enough rough-sea legs yet")
        res["status"] = "too_few"
    else:
        lo, hi = h["ratio_ci95"]
        txt = (f"between legs, head or bow seas: ships slowed {h['observed_pct']}% against the model's "
               f"{h['model_pct']}% (~{h['ratio']}x, 95% {lo}..{hi}; {h['ships']} ships, "
               f"{len(full)} storm{'s' if len(full) != 1 else ''} with enough ships)")
        each = [x["head_or_bow_seas"]["ratio_ci95"] for x in full]
        if lo <= 0:
            v.append(txt + ": no clear effect yet")
            res["status"] = "no_clear_effect"
        elif len(full) < NEED_EPISODES or h["ships"] < NEED_SHIPS:
            v.append(txt + ": wait for a second storm before changing the model")
            res["status"] = "one_storm"
        elif lo <= 1 <= hi:
            v.append(txt + ": size confirmed")
            res["status"] = "confirmed"
        elif lo > 1 and all(c[0] > 1 for c in each):
            v.append(txt + ": model too weak in head seas, in every storm")
            res["status"] = "model_too_weak"
        elif hi < 1 and all(c[1] < 1 for c in each):
            v.append(txt + ": model too strong in head seas, in every storm")
            res["status"] = "model_too_strong"
        else:
            v.append(txt + ": the storms disagree; wait for more")
            res["status"] = "storms_disagree"
    if o and o["ships"] >= 5:
        v.append(f"between legs, beam or following seas: ships slowed {o['observed_pct']}% against the model's "
                 f"{o['model_pct']}% ({o['ships']} ships)")
    res["verdict"] = v
    return res


# ---------- main ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ais", default="aisbranch/ais")
    ap.add_argument("--out", default="aisbranch/validation")
    ap.add_argument("--days", type=int, default=14)
    a = ap.parse_args()

    raw, n_files = load_snapshots(a.ais, a.days)
    print(f"Snapshots: {n_files}, positions: {len(raw)}")
    report = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "snapshots": n_files, "positions_raw": int(len(raw)), "model": "wave_model.py (site model)",
              "sources": ["Source: Fintraffic / digitraffic.fi, license CC 4.0 BY",
                          "E.U. Copernicus Marine Service Information"]}
    os.makedirs(a.out, exist_ok=True)
    if raw.empty:
        print("No AIS snapshots yet.")
        return write(report, a.out, None)

    df = clean(raw)
    if df.empty:
        print("No usable legs yet.")
        return write(report, a.out, None)
    df, used = add_environment(df)
    report["datasets"] = used
    n_ice = int((df["ice"] > ICE_MAX).sum())
    df = df[~(df["ice"] > ICE_MAX)]
    df = df[df["hs"].notna() & df["wdir"].notna() & df["uo"].notna() & df["vo"].notna()]
    wind_share = float(df["wu"].notna().mean()) if len(df) else 0.0
    use_wind = wind_share >= 0.5
    if use_wind:
        df = df[df["wu"].notna() & df["wv"].notna()]
    df = keep_good_legs(df).copy()
    df["v_leg"] = df.groupby("leg")["sog"].transform("median")
    print(f"With model data: {len(df)} positions in {df['leg'].nunique()} legs "
          f"(ice dropped: {n_ice}, wind {'used' if use_wind else 'not used'}: {wind_share:.0%} covered)")
    report.update({"ice_dropped": n_ice, "wind_used": use_wind,
                   "obs": int(len(df)), "legs": int(df["leg"].nunique()), "ships": int(df["mmsi"].nunique())})
    if len(df) < 200 or df["leg"].nunique() < 10:
        report["verdict"] = ["Not enough data yet: wait for more snapshots (aim: 1000+ positions, 50+ legs)."]
        print(report["verdict"][0])
        return write(report, a.out, df)

    df = predict(df, use_wind)
    names = ["p_wave", "p_wind", "p_cur"] if use_wind else ["p_wave", "p_cur"]
    res = fit(df, names)
    X, y = res.pop("_X"), res.pop("_y")
    report.update(res)
    report["period"] = [datetime.fromtimestamp(df["t"].min(), tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                        datetime.fromtimestamp(df["t"].max(), tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")]
    report["conditions"] = {
        "hs_max_m": round(float(df["hs"].max()), 1), "hs_p90_m": round(float(df["hs"].quantile(0.9)), 1),
        "share_hs_over_2m_pct": round(100 * float((df["hs"] > 2).mean()), 1),
        "cur_max_kn": round(float(np.hypot(df["uo"], df["vo"]).max() * MS_TO_KN), 2),
        "wind_max_kn": round(float(np.hypot(df["wu"], df["wv"]).max() * MS_TO_KN), 1) if use_wind else None,
    }
    report["bins"] = calibration_bins(X, y, names)
    label = {"p_wave": "waves", "p_wind": "wind", "p_cur": "current"}
    report["coef"] = {label[k]: v for k, v in report["coef"].items()}
    report["verdict"] = [verdict(report["coef"][label[n]], "within a leg, " + label[n]) for n in names]
    tb, (tlo, thi) = report["total"]["b"], report["total"]["ci95"]
    if report["skill_pct"] > 0:
        report["verdict"].append(f"whole model as it is: explains {report['skill_pct']}% of within-leg speed "
                                 f"changes (b={tb}, 95% {tlo}..{thi})")
    else:
        report["verdict"].append(f"whole model as it is: does not explain within-leg speed changes yet "
                                 f"(skill {report['skill_pct']}%, b={tb}, 95% {tlo}..{thi})")
    if not use_wind:
        report["verdict"].append("wind data missing: the waves figure also carries the wind effect")
    report["verdict"].append("within a leg ships mostly hold the speed they chose for it: these figures show how "
                             "ships react to short changes, not how much a whole leg slows (see 'between legs')")
    # between legs, on every leg kept so far
    hist = merge_history(leg_table(df), os.path.join(a.out, "legs_history.csv.gz"))
    hist.to_csv(os.path.join(a.out, "legs_history.csv.gz"), index=False)
    bl = between_legs(hist)
    bl["legs_kept"] = int(len(hist))
    bl["kept_from"] = str(hist["start_utc"].min()) if len(hist) else None
    report["between_legs"] = bl
    report["verdict"] = bl["verdict"] + report["verdict"]
    return write(report, a.out, df)


def write(report, out, df):
    with open(os.path.join(out, "baltic_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    lines = ["# Baltic validation report", "", f"Generated: {report['generated_utc']}", ""]
    for k in ["period", "snapshots", "positions_raw", "obs", "legs", "ships", "ice_dropped", "wind_used",
              "n_used", "n_trimmed", "sd_dsog_kn", "skill_pct", "r2_fit_pct"]:
        if k in report:
            lines.append(f"- {k}: {report[k]}")
    if "conditions" in report:
        lines.append(f"- conditions: {report['conditions']}")
    if "coef" in report:
        lines += ["", "| effect | b | 95% interval | spread (kn) |", "|---|---|---|---|"]
        for k, c in report["coef"].items():
            lines.append(f"| {k} | {c['b']} | {c['ci95'][0]} .. {c['ci95'][1]} | {c['spread_kn']} |")
    if report.get("bins"):
        lines += ["", "| predicted weather change (kn) | observed (kn) | n |", "|---|---|---|"]
        lines += [f"| {b['pred_kn']} | {b['obs_kn']} | {b['n']} |" for b in report["bins"]]
    bl = report.get("between_legs")
    if bl:
        lines += ["", "## Between legs (a whole leg against the same ship's calm legs)", "",
                  f"- legs kept: {bl.get('legs_kept')} since {bl.get('kept_from')}; rough-sea legs used: "
                  f"{bl['rough_legs_used']} (matched on draught: {bl['rough_legs_matched_on_draught']}, "
                  f"skipped at another load: {bl['rough_legs_at_another_load']})",
                  "", "| seas | ships | observed | model | observed / model (95%) |", "|---|---|---|---|---|"]
        for k, lab in (("head_or_bow_seas", "head or bow"), ("beam_or_following_seas", "beam or following")):
            c = bl.get(k)
            if c:
                r = f"{c['ratio']} ({c['ratio_ci95'][0]} .. {c['ratio_ci95'][1]})" if "ratio" in c else "-"
                lines.append(f"| {lab} | {c['ships']} | {c['observed_pct']}% | {c['model_pct']}% | {r} |")
        lines += ["", "| storm | head-sea ships | observed / model (95%) |", "|---|---|---|"]
        for x in bl.get("by_storm") or []:
            c = x["head_or_bow_seas"] or {}
            r = f"{c['ratio']} ({c['ratio_ci95'][0]} .. {c['ratio_ci95'][1]})" if "ratio" in c else "too few ships"
            lines.append(f"| {x['from']} .. {x['to']} | {c.get('ships', 0)} | {r} |")
    if report.get("verdict"):
        lines += ["", "## Verdict"] + [f"- {v}" for v in report["verdict"]]
    lines += ["", "Sources: " + "; ".join(report["sources"])]
    with open(os.path.join(out, "baltic_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if df is not None and "p_wave" in df:
        leg_table(df).to_csv(os.path.join(out, "legs.csv.gz"), index=False)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
