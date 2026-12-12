"""
Batimetrix patch: Route Check panel in the 7 site languages (en, tr, el, zh, ru, es, fr).
 - If Route Check is not installed yet: run patch_route_check.py (already multilingual).
 - If the English-only panel is installed: replaces only the panel (API unchanged).
The panel follows the site's language menu (lang_sel / setLang). Texts: rc_i18n.py.
Idempotent, all-or-nothing, backup first, compiles after writing.
Usage: python patch_route_check_i18n.py
"""
import py_compile
import shutil
import sys

import patch_route_check as base

FILE = "app2.py"
BACKUP = "app2_backup_rci18n.py"
MARK_I18N = "/* RC_I18N_1 */"


def main():
    with open(FILE, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if MARK_I18N in src:
        print("Zaten uygulanmis (panel 7 dilde). Degisiklik yok.")
        return 0
    if base.MARK_UI not in src:
        print("Route Check henuz kurulu degil -> patch_route_check.py calistiriliyor (7 dilli surum).")
        return base.main()
    if src.count(base.MARK_UI) != 1 or src.count(base.ANCHOR_UI) != 1:
        print("HATA: panel ya da SK_OPEN_3 isareti tam bir kez bulunamadi. Dosya degistirilmedi.")
        return 1
    a = src.index(base.MARK_UI)
    b = src.index(base.ANCHOR_UI)
    old = src[a:b]
    if b < a or old.count('id="rc_wrap"') != 1:
        print("HATA: eski panelin sinirlari beklenen gibi degil. Dosya degistirilmedi.")
        return 1
    for bad in ("{{", "{%", "{#", "\\"):
        if bad in base.PANEL:
            print("HATA: panelde guvensiz karakter:", bad)
            return 1
    eol = "\r\n" if "\r\n" in src else "\n"
    new = src[:a] + base.PANEL.replace("\n", eol) + src[b:]

    shutil.copyfile(FILE, BACKUP)
    with open(FILE, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        py_compile.compile(FILE, doraise=True)
        if (new.count(MARK_I18N) != 1 or new.count('id="rc_wrap"') != 1
                or new.count(base.MARK_API) != 1 or new.count(base.ANCHOR_UI) != 1):
            raise ValueError("dogrulama basarisiz")
    except Exception as e:  # noqa
        shutil.copyfile(BACKUP, FILE)
        print("HATA:", e, "-> yedek geri yuklendi.")
        return 1
    print("Tamam: Route Check paneli artik 7 dilde (EN TR EL ZH RU ES FR). Yedek:", BACKUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
