"""
Batimetrix patch: "Route Check" - Emission Control Areas + wave forecast on a route.
 1) API (before the /api/satellite_status route):
      GET /api/route_check/options -> routes, vessel types, wave forecast date
      GET /api/route_check?route=&vessel=&speed=&vlsfo=&mgo=&reverse=0|1
          -> ECA distance, ECA fuel and extra cost, wave-based best departure
    Uses eca_zones.py and wave_model.py (same folder) and waves_blacksea.json
    (written by fetch_waves.py). Missing files never break the site.
 2) Panel #rc_wrap: shown right under the Ship Card (follows it on the page),
    in the 7 site languages (follows the site's language menu; texts in rc_i18n.py).
Idempotent, all-or-nothing, backup first, compiles after writing.
No backslashes and no '{{', '{%', '{#' in the injected HTML (Python string + Jinja safe).
Usage: python patch_route_check.py
"""
import json as _json
import py_compile
import re
import shutil
import sys

import rc_i18n as _i18n

FILE = "app2.py"
BACKUP = "app2_backup_routecheck.py"
MARK_API = "# ROUTE_CHECK_API (ECA + waves)"
MARK_UI = "<!-- ROUTE_CHECK_PANEL -->"
ANCHOR_API = "@app.route('/api/satellite_status')"
ANCHOR_UI = "<script>/* SK_OPEN_3 */"

BLOCK = MARK_API + '''
import json as _rc_json
import os as _rc_os
try:
    from eca_zones import route_eca as _rc_route_eca, NOT_INCLUDED as _RC_NOT_INCLUDED
    from wave_model import departures as _rc_departures
    _RC_ERR = None
except Exception as _rc_e:  # noqa
    _RC_ERR = str(_rc_e)
    _RC_NOT_INCLUDED = []

_RC_WAVES = {"mtime": None, "data": None}


def _rc_waves():
    path = _rc_os.path.join(_rc_os.path.dirname(_rc_os.path.abspath(__file__)), "waves_blacksea.json")
    try:
        mt = _rc_os.path.getmtime(path)
        if _RC_WAVES["mtime"] != mt:
            with open(path, encoding="utf-8") as f:
                _RC_WAVES["data"] = _rc_json.load(f)
            _RC_WAVES["mtime"] = mt
    except (OSError, ValueError):
        return None
    return _RC_WAVES["data"]


def _rc_wps(route):
    wps = route.get("waypoints", []) if isinstance(route, dict) else route
    return [{"lat": float(w["lat"]), "lon": float(w["lon"])} for w in wps]


def _rc_name(key, route):
    return route.get("name", key) if isinstance(route, dict) else key


@app.route('/api/route_check/options')
@limiter.limit("30 per minute")
def route_check_options():
    waves = _rc_waves() or {}
    wr = waves.get("routes", {})
    routes = [{"key": k, "name": _rc_name(k, r), "waves": k in wr} for k, r in ROUTES.items()]
    routes.sort(key=lambda x: (not x["waves"], str(x["name"])))
    vessels = [{"name": n, "dwt": p.get("dwt"), "speed": p.get("speed")} for n, p in VESSEL_PROFILE.items()]
    return jsonify({"routes": routes, "vessels": vessels,
                    "waves_generated": waves.get("generated_utc"), "error": _RC_ERR})


@app.route('/api/route_check')
@limiter.limit("30 per minute")
def route_check():
    if _RC_ERR:
        return jsonify({"error": "Route check files missing on the server: " + _RC_ERR}), 500
    key = request.args.get("route", "")
    vessel = request.args.get("vessel", "")
    if key not in ROUTES:
        return jsonify({"error": "Unknown route"}), 404
    if vessel not in VESSEL_PROFILE:
        return jsonify({"error": "Unknown vessel type"}), 400
    try:
        speed = float(request.args.get("speed", "12"))
        vlsfo = float(request.args.get("vlsfo", "650"))
        mgo = float(request.args.get("mgo", "850"))
    except ValueError:
        return jsonify({"error": "Speed and prices must be numbers"}), 400
    if not (3 <= speed <= 30) or vlsfo < 0 or mgo < 0 or vlsfo > 10000 or mgo > 10000:
        return jsonify({"error": "Speed must be 3-30 kn, prices 0-10000 USD/t"}), 400
    reverse = request.args.get("reverse", "0") in ("1", "true", "yes")
    prof = VESSEL_PROFILE[vessel]
    wps = _rc_wps(ROUTES[key])
    if reverse:
        wps = wps[::-1]
    eca = _rc_route_eca(wps)
    hours = eca["total_nm"] / speed
    try:
        fuel_day = float(fuel_at_speed(prof, speed))
    except Exception:  # noqa
        fuel_day = float(prof.get("fuel", 0))
    fuel_total = fuel_day * hours / 24.0
    fuel_eca = fuel_day * (eca["eca_nm"] / speed) / 24.0
    res = {
        "route": key, "route_name": _rc_name(key, ROUTES[key]), "vessel": vessel,
        "speed_kn": speed, "reverse": reverse,
        "total_nm": eca["total_nm"], "hours": round(hours, 1),
        "eca_nm": eca["eca_nm"], "eca_pct": eca["eca_pct"],
        "eca_by_zone": eca["by_zone"], "eca_entries": eca["entries"],
        "fuel_day_t": round(fuel_day, 2), "fuel_total_t": round(fuel_total, 1),
        "fuel_eca_t": round(fuel_eca, 1),
        "extra_cost_usd": round(fuel_eca * max(0.0, mgo - vlsfo)),
        "eca_not_included": _RC_NOT_INCLUDED,
        "waves": None,
    }
    waves = _rc_waves()
    rw = (waves or {}).get("routes", {}).get(key)
    if rw:
        deps = _rc_departures(rw, speed, prof.get("dwt", 10000), "container" in vessel.lower(), reverse)
        res["waves"] = {"generated_utc": waves.get("generated_utc"),
                        "source": waves.get("source"), "departures": deps}
    return jsonify(res)


'''

PANEL_TEMPLATE = MARK_UI + """
<div id="rc_wrap" style="display:none">
<style>
#rc_wrap{ position:relative; z-index:5; margin-top:16px; }
#rc_wrap *{ box-sizing:border-box; }
#rc_wrap .rc-in{ max-width:980px; margin:0 auto; padding:8px 4px 24px; color:#1D1D1F; }
#rc_wrap h2{ font-size:22px; font-weight:700; margin:0 0 4px; }
#rc_wrap .rc-sub{ color:#6E6E73; font-size:13px; margin:0 0 16px; }
#rc_wrap .rc-form{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; align-items:end; }
#rc_wrap label{ display:block; font-size:12px; color:#6E6E73; margin-bottom:4px; }
#rc_wrap select, #rc_wrap input[type=number]{ width:100%; padding:10px 12px; border:1px solid #D2D2D7; border-radius:10px; font-size:14px; background:#fff; color:#1D1D1F; }
#rc_wrap .rc-chk{ display:flex; gap:6px; align-items:center; font-size:13px; color:#1D1D1F; padding:10px 0; margin:0; }
#rc_wrap button{ width:100%; padding:11px 18px; border:0; border-radius:10px; background:#0071E3; color:#fff; font-size:15px; font-weight:600; cursor:pointer; }
#rc_wrap .rc-msg{ margin-top:12px; color:#6E6E73; font-size:14px; }
#rc_wrap .rc-out{ display:none; margin-top:16px; }
#rc_wrap .rc-grid{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin-bottom:12px; }
#rc_wrap .rc-box{ border:1px solid #E5E5EA; border-radius:14px; padding:14px 16px; background:#fff; }
#rc_wrap .rc-lbl{ font-size:12px; color:#6E6E73; text-transform:uppercase; letter-spacing:.04em; }
#rc_wrap .rc-val{ font-size:24px; font-weight:700; margin-top:4px; color:#1D1D1F; }
#rc_wrap .rc-small{ font-size:13px; color:#6E6E73; margin-top:6px; line-height:1.45; }
#rc_wrap .rc-bars{ display:flex; align-items:flex-end; gap:2px; height:90px; margin-top:12px; border-bottom:1px solid #E5E5EA; }
#rc_wrap .rc-bar{ flex:1; background:#C7C7CC; border-radius:3px 3px 0 0; min-height:2px; }
#rc_wrap .rc-bar.best{ background:#34C759; }
#rc_wrap .rc-bar.now{ background:#0071E3; }
#rc_wrap .rc-axis{ display:flex; justify-content:space-between; font-size:11px; color:#6E6E73; margin-top:4px; }
#rc_wrap .rc-foot{ font-size:12px; color:#8E8E93; margin-top:12px; line-height:1.45; }
</style>
<div class="rc-in">
  <h2 data-rc="title">Route Check</h2>
  <p class="rc-sub" data-rc="sub"></p>
  <div class="rc-form">
    <div><label for="rc_route" data-rc="l_route">Route</label><select id="rc_route"></select></div>
    <div><label for="rc_vessel" data-rc="l_vessel">Vessel type</label><select id="rc_vessel"></select></div>
    <div><label for="rc_speed" data-rc="l_speed">Speed (kn)</label><input id="rc_speed" type="number" min="3" max="30" step="0.5" value="12"></div>
    <div><label for="rc_vlsfo" data-rc="l_vlsfo">VLSFO</label><input id="rc_vlsfo" type="number" min="0" step="10" value="650"></div>
    <div><label for="rc_mgo" data-rc="l_mgo">MGO</label><input id="rc_mgo" type="number" min="0" step="10" value="850"></div>
    <div><label class="rc-chk"><input id="rc_rev" type="checkbox"> <span data-rc="l_rev">Reverse direction</span></label></div>
    <div><button id="rc_go" type="button" data-rc="btn">Check route</button></div>
  </div>
  <div id="rc_msg" class="rc-msg"></div>
  <div id="rc_out" class="rc-out">
    <div class="rc-grid">
      <div class="rc-box"><div class="rc-lbl" data-rc="b_dist">Distance</div><div class="rc-val" id="rc_dist">-</div><div class="rc-small" id="rc_time"></div></div>
      <div class="rc-box"><div class="rc-lbl" data-rc="b_eca">Inside ECA</div><div class="rc-val" id="rc_eca">-</div><div class="rc-small" id="rc_eca_zone"></div></div>
      <div class="rc-box"><div class="rc-lbl" data-rc="b_eca_fuel">Fuel burned in ECA</div><div class="rc-val" id="rc_eca_fuel">-</div><div class="rc-small" id="rc_fuel_total"></div></div>
      <div class="rc-box"><div class="rc-lbl" data-rc="b_cost">Extra cost from ECA</div><div class="rc-val" id="rc_eca_cost">-</div><div class="rc-small" data-rc="cost_note"></div></div>
    </div>
    <div class="rc-box">
      <div class="rc-lbl" data-rc="w_title">Waves</div>
      <div class="rc-val" id="rc_wave_main" style="font-size:18px;line-height:1.35">-</div>
      <div id="rc_bars" class="rc-bars"></div>
      <div class="rc-axis"><span id="rc_ax0"></span><span id="rc_ax1"></span></div>
      <div class="rc-small" id="rc_wave_note"></div>
    </div>
    <div class="rc-foot" id="rc_foot"></div>
  </div>
</div>
<script>/* RC_I18N_1 */
(function(){
  var W = document.getElementById('rc_wrap');
  if(!W){ return; }
  var RC_T = RC_T_JSON;
  var RC_LOC = RC_LOC_JSON;
  function g(id){ return document.getElementById(id); }
  ['keydown','keypress','keyup'].forEach(function(ev){ W.addEventListener(ev, function(e){ e.stopPropagation(); }); });

  var cur = 'en', vessels = {}, routes = [], last = null, lastErr = null;
  function siteLang(){
    var s = g('lang_sel');
    var l = (s && s.value) ? s.value : (document.documentElement.getAttribute('lang') || 'en');
    l = String(l).slice(0, 2).toLowerCase();
    return RC_T[l] ? l : 'en';
  }
  function t(k, a){
    var s = (RC_T[cur] && RC_T[cur][k]) || RC_T.en[k] || k;
    (a || []).forEach(function(v, i){ s = s.split('$' + (i + 1)).join(String(v)); });
    return s;
  }
  function fmt(n, d){ return Number(n).toLocaleString(RC_LOC[cur] || 'en-US', { maximumFractionDigits: d, minimumFractionDigits: d }); }
  function when(iso){
    var d = new Date(iso);
    if(isNaN(d.getTime())){ return iso; }
    return d.toLocaleString(RC_LOC[cur] || 'en-US', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  }
  function zoneName(z){
    if(z.indexOf('Mediterranean') === 0){ return t('zone_med'); }
    if(z.indexOf('North Sea') === 0){ return t('zone_neu'); }
    return z;
  }
  function msg(k, a){ lastErr = k ? [k, a] : null; g('rc_msg').textContent = k ? t(k, a) : ''; }
  function msgRaw(s){ lastErr = null; g('rc_msg').textContent = s; }

  function applyStatic(){
    W.querySelectorAll('[data-rc]').forEach(function(el){ el.textContent = t(el.getAttribute('data-rc')); });
    var rs = g('rc_route');
    Array.prototype.forEach.call(rs.options, function(o){
      var r = routes.filter(function(x){ return x.key === o.value; })[0];
      if(r){ o.textContent = r.name + (r.waves ? t('waves_tag') : ''); }
    });
    if(lastErr){ g('rc_msg').textContent = t(lastErr[0], lastErr[1]); }
  }
  function relang(force){
    var l = siteLang();
    if(l === cur && !force){ return; }
    cur = l;
    applyStatic();
    if(last){ render(last); }
  }

  function place(){
    var s = g('ship_tab');
    if(s && s.parentNode && s.nextSibling !== W){ s.parentNode.insertBefore(W, s.nextSibling); }
    var show = s ? (window.getComputedStyle(s).display !== 'none') : true;
    W.style.display = show ? 'block' : 'none';
  }
  var ticks = 0;
  (function tick(){ place(); relang(false); ticks += 1; if(ticks < 24){ setTimeout(tick, 500); } })();
  var s0 = g('ship_tab');
  if(s0 && window.MutationObserver){ new MutationObserver(place).observe(s0, { attributes: true, attributeFilter: ['style'] }); }
  var ls = g('lang_sel');
  if(ls){ ls.addEventListener('change', function(){ setTimeout(function(){ relang(false); }, 0); }); }
  window.addEventListener('load', function(){
    var o = window.setLang;
    if(typeof o === 'function' && !o.rcWrapped){
      var w = function(){ var r = o.apply(this, arguments); setTimeout(function(){ relang(false); }, 0); return r; };
      w.rcWrapped = true;
      window.setLang = w;
    }
    relang(false);
  });

  function opt(sel, value, text){ var o = document.createElement('option'); o.value = value; o.textContent = text; sel.appendChild(o); }
  relang(true);

  fetch('/api/route_check/options').then(function(r){ return r.json(); }).then(function(o){
    var rs = g('rc_route'), vs = g('rc_vessel');
    routes = o.routes || [];
    routes.forEach(function(r){ opt(rs, r.key, r.name + (r.waves ? t('waves_tag') : '')); });
    (o.vessels || []).forEach(function(v){ vessels[v.name] = v; opt(vs, v.name, v.name); });
    if(rs.querySelector('option[value="istanbul_trabzon"]')){ rs.value = 'istanbul_trabzon'; }
    if(vessels['Black Sea Cargo']){ vs.value = 'Black Sea Cargo'; }
    var v = vessels[vs.value];
    if(v && v.speed){ g('rc_speed').value = v.speed; }
    if(o.error){ msg('not_installed', [o.error]); }
  }).catch(function(){ msg('load_fail'); });

  g('rc_vessel').addEventListener('change', function(){
    var v = vessels[this.value];
    if(v && v.speed){ g('rc_speed').value = v.speed; }
  });

  function renderWaves(w){
    var bars = g('rc_bars');
    bars.innerHTML = '';
    g('rc_ax0').textContent = '';
    g('rc_ax1').textContent = '';
    if(!w){
      g('rc_wave_main').textContent = t('no_waves');
      g('rc_wave_note').textContent = '';
      return;
    }
    var deps = w.departures || [];
    if(!deps.length){
      g('rc_wave_main').textContent = t('old_waves');
      g('rc_wave_note').textContent = t('made', [w.generated_utc ? when(w.generated_utc) : '?']);
      return;
    }
    var best = deps[0], worst = deps[0], partial = false;
    deps.forEach(function(d){
      if(d.extra_pct < best.extra_pct){ best = d; }
      if(d.extra_pct > worst.extra_pct){ worst = d; }
      if(d.partial){ partial = true; }
    });
    var now = deps[0];
    var top = Math.max(worst.extra_pct, 1);
    deps.forEach(function(d){
      var b = document.createElement('div');
      b.className = 'rc-bar' + (d === best ? ' best' : (d === now ? ' now' : ''));
      b.style.height = Math.max(2, Math.round(100 * d.extra_pct / top)) + '%';
      b.title = t('bar_tip', [when(d.depart), fmt(d.extra_pct, 1), fmt(d.max_hs, 1)]);
      bars.appendChild(b);
    });
    g('rc_ax0').textContent = when(deps[0].depart);
    g('rc_ax1').textContent = when(deps[deps.length - 1].depart);
    if(best === now){
      g('rc_wave_main').textContent = t('best_now', [fmt(now.extra_pct, 1)]);
    } else {
      g('rc_wave_main').textContent = t('best_dep', [when(best.depart), fmt(best.extra_pct, 1), fmt(now.extra_pct, 1)]);
    }
    g('rc_wave_note').textContent = t('w_note', [fmt(best.max_hs, 1), when(w.generated_utc)]) + (partial ? ((cur === 'zh') ? '' : ' ') + t('partial') : '');
  }

  function render(d){
    g('rc_dist').textContent = fmt(d.total_nm, 0) + ' nm';
    g('rc_time').textContent = t('time_fmt', [fmt(d.hours, 1), fmt(d.speed_kn, 1)]);
    g('rc_eca').textContent = fmt(d.eca_nm, 0) + ' nm';
    if(d.eca_nm > 0){
      var z = d.eca_entries && d.eca_entries.length ? d.eca_entries[0] : null;
      var sp = (cur === 'zh') ? '' : ' ';
      g('rc_eca_zone').textContent = t('eca_pct', [fmt(d.eca_pct, 1)]) +
        (z ? sp + t('eca_enter', [zoneName(z.zone), fmt(z.lat, 2), fmt(z.lon, 2)]) : '') + sp + t('eca_limit');
    } else {
      g('rc_eca_zone').textContent = t('no_eca');
    }
    g('rc_eca_fuel').textContent = fmt(d.fuel_eca_t, 1) + ' t';
    g('rc_fuel_total').textContent = t('whole', [fmt(d.fuel_total_t, 1), fmt(d.fuel_day_t, 1)]);
    g('rc_eca_cost').textContent = '$' + fmt(d.extra_cost_usd, 0);
    renderWaves(d.waves);
    var ni = (d.eca_not_included || []).length ? t('foot_ni', [d.eca_not_included.join(', ')]) : '';
    g('rc_foot').textContent = t('foot', [ni]);
    g('rc_out').style.display = 'block';
  }

  function check(){
    var p = 'route=' + encodeURIComponent(g('rc_route').value) +
      '&vessel=' + encodeURIComponent(g('rc_vessel').value) +
      '&speed=' + encodeURIComponent(g('rc_speed').value) +
      '&vlsfo=' + encodeURIComponent(g('rc_vlsfo').value) +
      '&mgo=' + encodeURIComponent(g('rc_mgo').value) +
      '&reverse=' + (g('rc_rev').checked ? '1' : '0');
    msg('checking');
    fetch('/api/route_check?' + p).then(function(r){ return r.json(); }).then(function(d){
      if(d.error){ msgRaw(d.error); g('rc_out').style.display = 'none'; last = null; return; }
      msg(null);
      last = d;
      render(d);
    }).catch(function(){ msg('fail'); });
  }
  g('rc_go').addEventListener('click', check);
})();
</script>
</div>
"""
PANEL = (PANEL_TEMPLATE
         .replace("RC_T_JSON", _json.dumps(_i18n.RC_T, ensure_ascii=False, separators=(", ", ": ")))
         .replace("RC_LOC_JSON", _json.dumps(_i18n.LOCALE, ensure_ascii=False, separators=(", ", ": "))))


def main():
    with open(FILE, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    has_api, has_ui = MARK_API in src, MARK_UI in src
    if has_api and has_ui:
        print("Zaten uygulanmis. Degisiklik yok.")
        return 0
    if has_api != has_ui:
        print("HATA: yama yarim uygulanmis gorunuyor. Yedekten donun. Dosya degistirilmedi.")
        return 1
    problems = []
    if src.count(ANCHOR_API) != 1:
        problems.append("satellite_status route")
    if src.count(ANCHOR_UI) != 1:
        problems.append("SK_OPEN_3 (once patch_ship_undermap.py)")
    if not re.search(r"^ROUTES\s*=\s*\{", src, re.M):
        problems.append("ROUTES")
    for need in ("VESSEL_PROFILE", "def fuel_at_speed", "limiter", "jsonify", "request", 'id="ship_tab"'):
        if need not in src:
            problems.append(need)
    if problems:
        print("HATA: bulunamayan yerler:", problems, "-> dosya degistirilmedi.")
        return 1
    for bad in ("{{", "{%", "{#", "\\"):
        if bad in PANEL:
            print("HATA: panelde guvensiz karakter:", bad)
            return 1
    if "\\" in BLOCK:
        print("HATA: API blokunda ters bolu var.")
        return 1
    eol = "\r\n" if "\r\n" in src else "\n"
    new = src.replace(ANCHOR_API, BLOCK.replace("\n", eol) + ANCHOR_API, 1)
    new = new.replace(ANCHOR_UI, PANEL.replace("\n", eol) + ANCHOR_UI, 1)

    shutil.copyfile(FILE, BACKUP)
    with open(FILE, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        py_compile.compile(FILE, doraise=True)
        if new.count(MARK_API) != 1 or new.count(MARK_UI) != 1 or new.count('id="rc_wrap"') != 1:
            raise ValueError("dogrulama basarisiz")
    except Exception as e:  # noqa
        shutil.copyfile(BACKUP, FILE)
        print("HATA:", e, "-> yedek geri yuklendi.")
        return 1
    print("Tamam: Route Check (ECA + dalga) eklendi: 2 API + panel. Yedek:", BACKUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
