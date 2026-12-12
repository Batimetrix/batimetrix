"""
Batimetrix patch: Ship Card in the 7 site languages (en, tr, el, zh, ru, es, fr).
Replaces the Ship Card panel (same ids and behaviour: search, examples, card, chart,
?imo= links) with a version that follows the site's language menu (lang_sel / setLang).
Also translates the sidebar item, its section label and the top tab, and the EU MRV ship types.
Texts: sk_i18n.py (needed only when running this patch).
Idempotent, all-or-nothing, backup first, compiles after writing.
No backslashes and no '{{', '{%', '{#' in the injected HTML (Python string + Jinja safe).
Usage: python patch_ship_i18n.py
"""
import json
import py_compile
import shutil
import sys

import sk_i18n

FILE = "app2.py"
BACKUP = "app2_backup_ski18n.py"
MARK_PANEL = "<!-- SHIP_CARD_TAB -->"
MARK_I18N = "/* SK_I18N_1 */"
ENDS = ["<!-- ROUTE_CHECK_PANEL -->", "<script>/* SK_OPEN_3 */"]
LOC = {"en": "en-US", "tr": "tr-TR", "el": "el-GR", "zh": "zh-CN", "ru": "ru-RU", "es": "es-ES", "fr": "fr-FR"}

CSS = """<style>
#ship_tab *{ box-sizing:border-box; } /* SK_FIX_1 */ #ship_tab{ position:relative; z-index:5; } #ship_tab .sk-search, #ship_tab .sk-picks, #ship_tab .sk-results{ position:relative; z-index:6; } #ship_tab input, #ship_tab button{ pointer-events:auto; user-select:text; -webkit-user-select:text; } #ship_tab .sk-picks{ margin-top:10px; font-size:13px; color:#6E6E73; } #ship_tab .sk-picks button{ margin:4px 6px 0 0; padding:6px 12px; border:1px solid #D2D2D7; border-radius:16px; background:#fff; color:#1D1D1F; font-size:13px; cursor:pointer; } #ship_tab .sk-picks button:hover{ background:#F5F5F7; }
#ship_tab .sk-wrap{ max-width:980px; margin:0 auto; padding:8px 4px 24px; color:#1D1D1F; }
#ship_tab h2{ font-size:22px; font-weight:700; margin:0 0 4px; }
#ship_tab .sk-sub{ color:#6E6E73; font-size:13px; margin:0 0 16px; }
#ship_tab .sk-search{ display:flex; gap:8px; }
#ship_tab .sk-search input{ flex:1; min-width:0; padding:11px 14px; border:1px solid #D2D2D7; border-radius:10px; font-size:15px; background:#fff; color:#1D1D1F; }
#ship_tab .sk-search button{ padding:11px 18px; border:0; border-radius:10px; background:#0071E3; color:#fff; font-size:15px; font-weight:600; cursor:pointer; }
#ship_tab .sk-results{ margin-top:8px; border:1px solid #E5E5EA; border-radius:10px; overflow:hidden; display:none; background:#fff; }
#ship_tab .sk-res{ padding:10px 14px; cursor:pointer; border-top:1px solid #F2F2F7; font-size:14px; }
#ship_tab .sk-res:first-child{ border-top:0; }
#ship_tab .sk-res:hover{ background:#F5F5F7; }
#ship_tab .sk-res small{ color:#6E6E73; margin-left:6px; }
#ship_tab .sk-msg{ margin-top:12px; color:#6E6E73; font-size:14px; }
#ship_tab .sk-card{ margin-top:18px; display:none; }
#ship_tab .sk-name{ font-size:24px; font-weight:700; }
#ship_tab .sk-meta{ color:#6E6E73; font-size:13px; margin-top:2px; }
#ship_tab .sk-grid{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; margin:16px 0; }
#ship_tab .sk-box{ border:1px solid #E5E5EA; border-radius:14px; padding:14px 16px; background:#fff; }
#ship_tab .sk-lbl{ font-size:12px; color:#6E6E73; text-transform:uppercase; letter-spacing:.04em; }
#ship_tab .sk-val{ font-size:26px; font-weight:700; margin-top:4px; }
#ship_tab .sk-small{ font-size:13px; color:#6E6E73; margin-top:4px; line-height:1.4; }
#ship_tab .sk-bar{ height:8px; background:#F2F2F7; border-radius:4px; margin-top:10px; overflow:hidden; }
#ship_tab .sk-bar div{ height:100%; background:#34C759; border-radius:4px; width:0; }
#ship_tab .sk-amber{ color:#B25000; }
#ship_tab .sk-green{ color:#248A3D; }
#ship_tab .sk-gray{ color:#6E6E73; }
#ship_tab .sk-chartbox{ border:1px solid #E5E5EA; border-radius:14px; padding:14px 16px; background:#fff; }
#ship_tab table{ width:100%; border-collapse:collapse; margin-top:14px; font-size:14px; }
#ship_tab th{ text-align:right; color:#6E6E73; font-weight:600; padding:8px; border-bottom:1px solid #E5E5EA; }
#ship_tab td{ text-align:right; padding:8px; border-bottom:1px solid #F2F2F7; }
#ship_tab th:first-child, #ship_tab td:first-child{ text-align:left; }
#ship_tab .sk-cta{ margin-top:16px; border-radius:14px; padding:14px 16px; background:#F5F5F7; font-size:14px; line-height:1.5; }
#ship_tab .sk-cta a{ color:#0071E3; font-weight:600; text-decoration:none; }
#ship_tab .sk-src{ margin-top:12px; font-size:12px; color:#86868B; }
</style>"""

PANEL_TEMPLATE = MARK_PANEL + """
<div id="ship_tab" style="display:none">
""" + CSS + """
<div class="sk-wrap">
  <h2>&#128199; <span data-sk="title">Ship Card</span></h2>
  <p class="sk-sub" data-sk="sub"></p>
  <div class="sk-search">
    <input id="sk_q" type="text" autocomplete="off">
    <button id="sk_go" type="button" data-sk="search">Search</button>
  </div>
  <div id="sk_results" class="sk-results"></div>
  <div id="sk_msg" class="sk-msg"></div>
  <div class="sk-picks" id="sk_picks"><span data-sk="examples">Examples:</span> <button type="button" data-imo="8914312">MEHMET AGA</button><button type="button" data-imo="7360605">MOBY VINCENT</button><button type="button" data-imo="9200029">MEHMET UNLU</button></div>

  <div id="sk_card" class="sk-card">
    <div class="sk-name" id="sk_name"></div>
    <div class="sk-meta" id="sk_meta"></div>
    <div class="sk-grid">
      <div class="sk-box">
        <div class="sk-lbl" data-sk="l_rank">Fleet ranking</div>
        <div class="sk-val" id="sk_rank">&ndash;</div>
        <div class="sk-small" id="sk_rank_txt"></div>
        <div class="sk-bar"><div id="sk_rank_bar"></div></div>
      </div>
      <div class="sk-box">
        <div class="sk-lbl" data-sk="l_last">Latest year</div>
        <div class="sk-val" id="sk_last">&ndash;</div>
        <div class="sk-small" id="sk_last_txt"></div>
      </div>
      <div class="sk-box">
        <div class="sk-lbl" data-sk="l_hull">Hull condition signal</div>
        <div class="sk-val" id="sk_hull" style="font-size:19px">&ndash;</div>
        <div class="sk-small" id="sk_hull_txt"></div>
      </div>
    </div>
    <div class="sk-chartbox">
      <div class="sk-lbl" data-sk="chart_lbl"></div>
      <canvas id="sk_chart" height="110"></canvas>
    </div>
    <table>
      <thead><tr><th data-sk="th_year">Year</th><th data-sk="th_speed">Speed</th><th data-sk="th_fuel">Fuel</th><th data-sk="th_total">Total</th><th data-sk="th_better">Better than</th></tr></thead>
      <tbody id="sk_tbody"></tbody>
    </table>
    <div class="sk-small" style="margin-top:8px" data-sk="hull_note"></div>
    <div class="sk-cta"><span data-sk="cta_a"></span><b data-sk="cta_b"></b><span data-sk="cta_c"></span><a href="https://github.com/Batimetrix/batimetrix" target="_blank" rel="noopener" data-sk="contact"></a></div>
    <div class="sk-src" data-sk="src"></div>
  </div>
</div>
<script>/* SK_I18N_1 */
(function(){
  var SK_T = SK_T_JSON;
  var SK_TYPES = SK_TYPES_JSON;
  var SK_LOC = SK_LOC_JSON;
  var W = document.getElementById('ship_tab');
  var q = document.getElementById('sk_q');
  var res = document.getElementById('sk_results');
  var msgEl = document.getElementById('sk_msg');
  var timer = null, chart = null, cur = 'en', lastCard = null, lastList = null, lastMsg = null;

  function g(id){ return document.getElementById(id); }
  function siteLang(){
    var s = g('lang_sel');
    var l = (s && s.value) ? s.value : (document.documentElement.getAttribute('lang') || 'en');
    l = String(l).slice(0, 2).toLowerCase();
    return SK_T[l] ? l : 'en';
  }
  function t(k, a){
    var s = (SK_T[cur] && SK_T[cur][k]) || SK_T.en[k] || k;
    (a || []).forEach(function(v, i){ s = s.split('$' + (i + 1)).join(String(v)); });
    return s;
  }
  function el(tag, txt, cls){ var e = document.createElement(tag); if(txt !== undefined && txt !== null) e.textContent = txt; if(cls) e.className = cls; return e; }
  function num(v, d){ return (v === null || v === undefined) ? '-' : Number(v).toLocaleString(SK_LOC[cur] || 'en-US', { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function typeName(s){ var m = SK_TYPES[String(s || '').toLowerCase()]; return (m && m[cur]) ? m[cur] : s; }
  function say(k, a){ lastMsg = k ? [k, a || []] : null; msgEl.textContent = k ? t(k, a) : ''; }

  function navLabels(){
    var sb = g('sbnav_ship_tab');
    if(sb){
      var nodes = sb.childNodes;
      for(var i = nodes.length - 1; i >= 0; i--){
        if(nodes[i].nodeType === 3 && nodes[i].nodeValue.trim()){ nodes[i].nodeValue = t('tab'); break; }
      }
      var sec = sb.parentNode ? sb.parentNode.querySelector('.sb-label') : null;
      if(sec){ sec.textContent = t('sb_section'); }
    }
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function(tb){
      var oc = tb.getAttribute('onclick') || '';
      if(oc.indexOf("'ship_tab'") >= 0){ tb.textContent = '📇 ' + t('tab'); }
    });
  }

  function renderList(list){
    res.innerHTML = '';
    list.forEach(function(it){
      var row = el('div', it.name, 'sk-res');
      row.appendChild(el('small', t('res_meta', [it.imo, typeName(it.type), it.last_year])));
      row.addEventListener('click', function(){ res.style.display = 'none'; lastList = null; q.value = it.name; loadCard(it.imo); });
      res.appendChild(row);
    });
    res.style.display = list.length ? 'block' : 'none';
  }

  function search(){
    var s = q.value.trim();
    res.style.display = 'none'; res.innerHTML = ''; lastList = null;
    if(/^[0-9]{7}$/.test(s)){ loadCard(s); return; }
    if(s.length < 3){ say(null); return; }
    fetch('/api/ship_search?q=' + encodeURIComponent(s)).then(function(r){ return r.json(); }).then(function(j){
      var list = (j && j.results) || [];
      if(!list.length){ say('no_ship'); return; }
      say(null);
      lastList = list;
      renderList(list);
    }).catch(function(){ say('search_na'); });
  }

  function hull(f){
    var h = g('sk_hull'), x = g('sk_hull_txt');
    var st = (f && f.status) || 'insufficient';
    if(st === 'possible_fouling'){
      h.textContent = t('h_foul'); h.className = 'sk-val sk-amber';
      x.textContent = t('h_foul_txt', [num(f.slope_pct_per_year, 1), f.since_year, num(f.r2, 2)]);
    } else if(st === 'recent_improvement'){
      h.textContent = t('h_impr'); h.className = 'sk-val sk-green';
      x.textContent = t('h_impr_txt', [f.since_year]);
    } else if(st === 'no_clear_signal'){
      h.textContent = t('h_none'); h.className = 'sk-val sk-gray';
      x.textContent = t('h_none_txt', [f.since_year]);
    } else {
      h.textContent = t('h_ins'); h.className = 'sk-val sk-gray';
      x.textContent = t('h_ins_txt');
    }
  }

  function renderCard(j){
    g('sk_name').textContent = j.name;
    g('sk_meta').textContent = t('meta', [typeName(j.type), j.imo, j.years.length]);
    var bt = j.latest.better_than;
    g('sk_rank').textContent = (bt === null) ? '-' : t('top', [Math.max(1, Math.round(100 - bt))]);
    g('sk_rank_txt').textContent = (bt === null) ? t('rank_na') : t('rank_txt', [Math.round(bt), j.latest.peers_n, j.latest.year]);
    g('sk_rank_bar').style.width = (bt === null ? 0 : bt) + '%';
    var last = j.years[j.years.length - 1];
    g('sk_last').textContent = t('t_day', [num(last.fuel_day, 1)]);
    g('sk_last_txt').textContent = t('last_txt', [num(last.speed_kn, 1), last.year]);
    hull(j.fouling);
    var tb = g('sk_tbody'); tb.innerHTML = '';
    j.years.forEach(function(y){
      var tr = document.createElement('tr');
      [String(y.year), num(y.speed_kn, 1), num(y.fuel_day, 1), num(y.fuel_t, 0),
       (y.better_than === null ? '-' : t('better_of', [Math.round(y.better_than), y.peers_n]))].forEach(function(v){ tr.appendChild(el('td', v)); });
      tb.appendChild(tr);
    });
    if(window.Chart){
      if(chart){ chart.destroy(); }
      chart = new Chart(g('sk_chart').getContext('2d'), {
        type: 'line',
        data: { labels: j.years.map(function(y){ return y.year; }),
                datasets: [ { label: t('chart_ds'), data: j.years.map(function(y){ return y.trend_pct; }),
                              borderColor: '#0071E3', backgroundColor: 'rgba(0,113,227,0.08)', fill: true, tension: 0.25, pointRadius: 4 } ] },
        options: { plugins: { legend: { display: false } }, scales: { y: { title: { display: true, text: '%' } } } }
      });
    }
    g('sk_card').style.display = 'block';
  }

  function loadCard(imo){
    say('loading');
    fetch('/api/ship/' + encodeURIComponent(imo)).then(function(r){ return r.json().then(function(j){ return { ok: r.ok, j: j }; }); }).then(function(o){
      if(!o.ok){ g('sk_card').style.display = 'none'; lastCard = null; say('not_in', [imo]); return; }
      say(null);
      lastCard = o.j;
      renderCard(o.j);
    }).catch(function(){ say('card_na'); });
  }

  function applyStatic(){
    W.querySelectorAll('[data-sk]').forEach(function(e){ e.textContent = t(e.getAttribute('data-sk')); });
    q.placeholder = t('ph');
    navLabels();
    if(lastList && res.style.display !== 'none'){ renderList(lastList); }
    if(lastCard){ renderCard(lastCard); }
    if(lastMsg){ msgEl.textContent = t(lastMsg[0], lastMsg[1]); }
  }
  function relang(force){
    var l = siteLang();
    if(l === cur && !force){ return; }
    cur = l;
    applyStatic();
  }

  ['keydown','keypress','keyup'].forEach(function(ev){ q.addEventListener(ev, function(e){ e.stopPropagation(); }); });
  document.querySelector('#ship_tab .sk-search').addEventListener('click', function(e){ if(e.target !== q && e.target.id !== 'sk_go'){ q.focus(); } });
  Array.prototype.forEach.call(document.querySelectorAll('#sk_picks button'), function(b){
    b.addEventListener('click', function(){ q.value = b.textContent; res.style.display = 'none'; lastList = null; loadCard(b.getAttribute('data-imo')); });
  });
  q.addEventListener('input', function(){ clearTimeout(timer); timer = setTimeout(search, 350); });
  q.addEventListener('keydown', function(e){ if(e.key === 'Enter'){ clearTimeout(timer); search(); } });
  g('sk_go').addEventListener('click', search);

  var ls = g('lang_sel');
  if(ls){ ls.addEventListener('change', function(){ setTimeout(function(){ relang(false); }, 0); }); }
  window.addEventListener('load', function(){
    var o = window.setLang;
    if(typeof o === 'function' && !o.skWrapped){
      var w = function(){ var r = o.apply(this, arguments); setTimeout(function(){ relang(false); }, 0); return r; };
      w.skWrapped = true;
      if(o.rcWrapped){ w.rcWrapped = true; }
      window.setLang = w;
    }
    relang(false);
  });
  var ticks = 0;
  (function tick(){ relang(false); ticks += 1; if(ticks < 24){ setTimeout(tick, 500); } })();
  relang(true);
})();
</script>
</div>
"""

PANEL = (PANEL_TEMPLATE
         .replace("SK_T_JSON", json.dumps(sk_i18n.SK_T, ensure_ascii=False, separators=(", ", ": ")))
         .replace("SK_TYPES_JSON", json.dumps(sk_i18n.SHIP_TYPES, ensure_ascii=False, separators=(", ", ": ")))
         .replace("SK_LOC_JSON", json.dumps(LOC, ensure_ascii=False, separators=(", ", ": "))))


def main():
    with open(FILE, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if MARK_I18N in src:
        print("Zaten uygulanmis (Ship Card 7 dilde). Degisiklik yok.")
        return 0
    if src.count(MARK_PANEL) != 1:
        print("HATA: Ship Card paneli bulunamadi. Dosya degistirilmedi.")
        return 1
    a = src.index(MARK_PANEL)
    ends = [src.find(e, a) for e in ENDS]
    ends = [e for e in ends if e > a]
    if not ends:
        print("HATA: panelin bitisi (Route Check / SK_OPEN_3) bulunamadi. Dosya degistirilmedi.")
        return 1
    b = min(ends)
    old = src[a:b]
    if old.count('id="ship_tab"') != 1 or "SK_FIX_1" not in old or "loadCard" not in old:
        print("HATA: eski Ship Card paneli beklenen gibi degil. Dosya degistirilmedi.")
        return 1
    for bad in ("{{", "{%", "{#", "\\", '"""'):
        if bad in PANEL:
            print("HATA: panelde guvensiz karakter:", bad)
            return 1
    eol = "\r\n" if "\r\n" in src else "\n"
    new = src[:a] + PANEL.replace("\n", eol) + src[b:]

    shutil.copyfile(FILE, BACKUP)
    with open(FILE, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        py_compile.compile(FILE, doraise=True)
        ok = (new.count(MARK_I18N) == 1 and new.count('id="ship_tab"') == 1 and new.count(MARK_PANEL) == 1
              and new.count('id="sk_meta"') == 1 and "SK_FIX_1" in new)
        if not ok:
            raise ValueError("dogrulama basarisiz")
    except Exception as e:  # noqa
        shutil.copyfile(BACKUP, FILE)
        print("HATA:", e, "-> yedek geri yuklendi.")
        return 1
    print("Tamam: Ship Card artik 7 dilde (panel, yan menu, sekme, gemi tipleri). Yedek:", BACKUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
