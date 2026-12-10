"""
Batimetrix patch: Ship Card always visible on the opening page, right under the map.
Replaces the SK_OPEN_1 / SK_OPEN_2 script with SK_OPEN_3.
 - On load it finds the visible map (Leaflet map, or an element whose id contains "map",
   or a large canvas), climbs to that map's block in the page, and puts Ship Card right after it.
 - Ship Card stays visible under the map while the map block is visible. Clicking
   Ship Card (sidebar or tab) scrolls to it.
 - If no map is found, Ship Card opens at the top on its own (SK_OPEN_2 behaviour).
 - Keeps /?imo=NUMBER links and the address bar update.
 - window.skInfo tells what was found (for diag_layout.py).
Idempotent, all-or-nothing, backup first, compiles after writing.
No backslashes and no '{{', '{%', '{#' in the injected code (Python string + Jinja safe).
Usage: python patch_ship_undermap.py
"""
import py_compile
import shutil
import sys

FILE = "app2.py"
BACKUP = "app2_backup_skmap.py"
OLD_MARKS = ["<script>/* SK_OPEN_1 */", "<script>/* SK_OPEN_2 */"]
NEW_MARK = "/* SK_OPEN_3 */"

JS = """<script>/* SK_OPEN_3 */
(function(){
  var info = window.skInfo = { map: 'yok', anchor: 'yok', mode: 'bekliyor' };
  var anchor = null, hidden = [];
  function desc(e){ return e ? ('<' + e.tagName.toLowerCase() + '> id=' + (e.id || '-') + ' class=' + String(e.className || '-').slice(0, 50)) : 'yok'; }
  function vis(e){ return !!(e && e.offsetParent !== null && e.offsetHeight > 0); }
  function findMap(){
    var c = document.querySelectorAll('.leaflet-container');
    for(var i = 0; i < c.length; i++){ if(vis(c[i]) && c[i].offsetHeight > 120){ return c[i]; } }
    var all = document.querySelectorAll('[id]');
    for(var j = 0; j < all.length; j++){
      var e = all[j];
      if(e.id.toLowerCase().indexOf('map') >= 0 && e.id !== 'ship_tab' && vis(e) && e.offsetHeight > 150){ return e; }
    }
    var cv = document.querySelectorAll('canvas');
    for(var k = 0; k < cv.length; k++){ if(vis(cv[k]) && cv[k].offsetHeight > 200 && cv[k].id !== 'sk_chart'){ return cv[k]; } }
    return null;
  }
  function isStop(p){
    if(!p || p === document.body || p === document.documentElement){ return true; }
    var cl = p.classList;
    return !!(cl && (cl.contains('content') || cl.contains('main') || cl.contains('main-wrap')));
  }
  function pin(){
    var t = document.getElementById('ship_tab');
    var m = findMap();
    if(!t || !m){ return false; }
    var a = m;
    while(a.parentElement && !isStop(a.parentElement)){ a = a.parentElement; }
    if(a === t || a.contains(t)){ return false; }
    a.parentNode.insertBefore(t, a.nextSibling);
    anchor = a;
    info.map = desc(m); info.anchor = desc(a); info.mode = 'harita alti';
    t.style.display = 'block';
    t.style.marginTop = '16px';
    return true;
  }
  function isTabThing(c){
    if(c.id && /_tab$/.test(c.id)){ return true; }
    if(c.classList && c.classList.contains('tab')){ return true; }
    return !!(c.querySelector && c.querySelector('.tab'));
  }
  function focusOn(t){
    var par = t.parentElement;
    if(!par){ return; }
    Array.prototype.forEach.call(par.children, function(c){
      if(c === t || c.tagName === 'SCRIPT' || c.tagName === 'STYLE' || isTabThing(c)){ return; }
      if(window.getComputedStyle(c).display === 'none'){ return; }
      hidden.push([c, c.style.display]);
      c.style.display = 'none';
    });
  }
  function unfocus(){ hidden.forEach(function(p){ p[0].style.display = p[1]; }); hidden = []; }
  function wrap(){
    var orig = window.showTab;
    if(typeof orig !== 'function' || orig.skOpen){ return; }
    var wrapped = function(id, el){
      var r = orig.apply(this, arguments);
      var t = document.getElementById('ship_tab');
      if(!t){ return r; }
      if(anchor){
        t.style.display = (id === 'ship_tab' || vis(anchor)) ? 'block' : 'none';
        if(id === 'ship_tab'){ try { t.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch(e){} }
      } else if(id === 'ship_tab'){
        unfocus(); focusOn(t); t.style.display = 'block';
        try { window.scrollTo({ top: 0, behavior: 'smooth' }); } catch(e){ window.scrollTo(0, 0); }
      } else {
        unfocus();
      }
      return r;
    };
    wrapped.skOpen = true;
    window.showTab = wrapped;
  }
  function links(){
    var s = window.location.search || '';
    var m = s.match(/[?&]imo=([0-9]{7})/);
    if(m || /[?&]ship=1/.test(s)){
      var sb = document.getElementById('sbnav_ship_tab');
      if(typeof window.sbNav === 'function' && sb){ window.sbNav('ship_tab', sb); }
      else { window.showTab('ship_tab', null); }
      if(m){
        var q = document.getElementById('sk_q'), go = document.getElementById('sk_go');
        if(q && go){ q.value = m[1]; go.click(); }
      }
    }
    var meta = document.getElementById('sk_meta');
    if(meta && window.MutationObserver && window.history && window.history.replaceState){
      new MutationObserver(function(){
        var mm = (meta.textContent || '').match(/IMO ([0-9]{7})/);
        if(mm){ window.history.replaceState(null, '', window.location.pathname + '?imo=' + mm[1]); }
      }).observe(meta, { childList: true, characterData: true, subtree: true });
    }
  }
  function init(){
    wrap();
    var tries = 0;
    (function attempt(){
      if(pin() || tries >= 12){
        if(!anchor){ info.mode = 'harita bulunamadi, en ustte acilir'; }
        links();
        return;
      }
      tries += 1;
      setTimeout(attempt, 500);
    })();
  }
  if(document.readyState === 'complete'){ setTimeout(init, 0); }
  else { window.addEventListener('load', function(){ setTimeout(init, 0); }); }
})();
</script>
"""


def main():
    with open(FILE, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if NEW_MARK in src:
        print("Zaten uygulanmis. Degisiklik yok.")
        return 0
    found = [m for m in OLD_MARKS if src.count(m) == 1]
    if len(found) != 1:
        print("HATA: eski Ship Card betigi (SK_OPEN_1/2) tam bir kez bulunamadi. Dosya degistirilmedi.")
        return 1
    for bad in ("{{", "{%", "{#", "\\"):
        if bad in JS:
            print("HATA: yamada guvensiz karakter:", bad)
            return 1
    eol = "\r\n" if "\r\n" in src else "\n"
    a = src.index(found[0])
    b = src.find("</script>", a)
    if b < 0:
        print("HATA: eski betigin sonu bulunamadi. Dosya degistirilmedi.")
        return 1
    b += len("</script>")
    if src.startswith(eol, b):
        b += len(eol)
    new = src[:a] + JS.replace("\n", eol) + src[b:]

    shutil.copyfile(FILE, BACKUP)
    with open(FILE, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        py_compile.compile(FILE, doraise=True)
        if new.count(NEW_MARK) != 1 or "SK_OPEN_1" in new or "SK_OPEN_2" in new:
            raise ValueError("dogrulama basarisiz")
    except Exception as e:  # noqa
        shutil.copyfile(BACKUP, FILE)
        print("HATA:", e, "-> yedek geri yuklendi.")
        return 1
    print("Tamam: Ship Card acilista haritanin altinda. Yedek:", BACKUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
