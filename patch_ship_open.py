"""
Batimetrix patch: open Ship Card without running an analysis + shareable ship links.
 1) If #ship_tab sits inside a container that is hidden until "Run Analysis",
    opening Ship Card (sidebar or tab) moves the panel just before that hidden
    container so it shows at once. When the container becomes visible again
    (after an analysis), the panel goes back to its original place.
 2) Deep link: /?imo=8914312 opens Ship Card with that ship; /?ship=1 opens it empty.
 3) When a card loads, the address bar changes to /?imo=<imo> so it can be copied and shared.
Idempotent, all-or-nothing, backup first, compiles after writing.
No backslashes and no '{{', '{%', '{#' in the injected code (Python string + Jinja safe).
Usage: python patch_ship_open.py
"""
import py_compile
import shutil
import sys

FILE = "app2.py"
BACKUP = "app2_backup_skopen.py"
MARK = "/* SK_OPEN_1 */"
ANCHOR = '<div id="gap_tab" style="display:none">'

JS = """<script>/* SK_OPEN_1 */
(function(){
  var home = null;
  function hiddenTop(n){
    var top = null;
    while(n && n !== document.body && n !== document.documentElement){
      if(window.getComputedStyle(n).display === 'none'){ top = n; }
      n = n.parentElement;
    }
    return top;
  }
  function place(){
    var t = document.getElementById('ship_tab');
    if(!t){ return; }
    if(home){
      if(!hiddenTop(home.parent)){
        var nx = (home.next && home.next.parentNode === home.parent) ? home.next : null;
        home.parent.insertBefore(t, nx);
        home = null;
      }
      return;
    }
    var h = hiddenTop(t.parentElement);
    if(h && h.parentNode){
      home = { parent: t.parentElement, next: t.nextSibling };
      h.parentNode.insertBefore(t, h);
    }
  }
  function init(){
    var orig = window.showTab;
    if(typeof orig !== 'function' || orig.skOpen){ return; }
    var wrapped = function(id, el){
      var r = orig.apply(this, arguments);
      if(id === 'ship_tab'){
        place();
        var t = document.getElementById('ship_tab');
        if(t){
          t.style.display = 'block';
          try { t.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch(e){}
        }
      } else if(home){
        place();
      }
      return r;
    };
    wrapped.skOpen = true;
    window.showTab = wrapped;

    var s = window.location.search || '';
    var m = s.match(/[?&]imo=([0-9]{7})/);
    if(m || /[?&]ship=1/.test(s)){
      var sb = document.getElementById('sbnav_ship_tab');
      if(typeof window.sbNav === 'function' && sb){ window.sbNav('ship_tab', sb); }
      else { window.showTab('ship_tab', null); }
      if(m){
        var q = document.getElementById('sk_q');
        var go = document.getElementById('sk_go');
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
  if(document.readyState === 'complete'){ setTimeout(init, 0); }
  else { window.addEventListener('load', function(){ setTimeout(init, 0); }); }
})();
</script>
"""


def main():
    with open(FILE, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if MARK in src:
        print("Zaten uygulanmis. Degisiklik yok.")
        return 0
    if 'id="ship_tab"' not in src:
        print("HATA: ship_tab paneli yok (once patch_ship_tab.py). Dosya degistirilmedi.")
        return 1
    if src.count(ANCHOR) != 1:
        print("HATA: gap_tab paneli bulunamadi ya da birden fazla. Dosya degistirilmedi.")
        return 1
    for bad in ("{{", "{%", "{#", "\\"):
        if bad in JS:
            print("HATA: yamada guvensiz karakter:", bad)
            return 1
    eol = "\r\n" if "\r\n" in src else "\n"
    p = src.index(ANCHOR)
    new = src[:p] + JS.replace("\n", eol) + src[p:]

    shutil.copyfile(FILE, BACKUP)
    with open(FILE, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        py_compile.compile(FILE, doraise=True)
        if new.count(MARK) != 1:
            raise ValueError("dogrulama basarisiz")
    except Exception as e:  # noqa
        shutil.copyfile(BACKUP, FILE)
        print("HATA:", e, "-> yedek geri yuklendi.")
        return 1
    print("Tamam: Ship Card artik analiz olmadan acilir; /?imo=NUMARA linki calisir. Yedek:", BACKUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
