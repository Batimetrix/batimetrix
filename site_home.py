"""
Batimetrix site: the home page (/) and the shared shell (top bar, tabs, footer) of the Tirion pages.

Every number on the home page is read from the same functions the APIs serve (bulletin.py), at the
time the page is asked for: the ontology's last run, the Danish detector's held-out score, the Camport
record, the weekly model check, the rules in force and the source registry. A number that cannot be
read shows as a dash; nothing is typed in by hand. The data pages keep their light reading surface;
the shell gives them one top bar, one set of tabs, one footer and one typeface.
"""
import html
from datetime import datetime

GITHUB = "https://github.com/Batimetrix/batimetrix"
FACES = [("Inter", 400, "inter-400"), ("Inter", 500, "inter-500"), ("Inter", 600, "inter-600"),
         ("Inter Display", 500, "inter-display-500"), ("Inter Display", 600, "inter-display-600"),
         ("JetBrains Mono", 400, "jetbrains-mono-400")]
# Served from this site (static/fonts, SIL Open Font License), so no visitor's address goes to a font host.
FONTS = "<style>" + "".join(
    f'@font-face{{font-family:"{fam}";font-style:normal;font-weight:{w};font-display:swap;src:url("/static/fonts/{f}.woff") format("woff")}}'
    for fam, w, f in FACES) + "</style>"
MARK = ('<svg width="20" height="20" viewBox="0 0 22 22" aria-hidden="true"><path d="M1 15 L21 15" stroke="#ECEEF1" stroke-width="1.5"/>'
        '<path d="M1 19 L21 19" stroke="#5EEAD4" stroke-width="1.5"/><path d="M11 2 L11 15" stroke="#ECEEF1" stroke-width="1.5"/>'
        '<circle cx="11" cy="6" r="2.2" fill="none" stroke="#ECEEF1" stroke-width="1.5"/></svg>')
ICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 22 22'%3E%3Crect width='22' height='22' fill='%230B0D10'/%3E"
        "%3Cpath d='M3 15H19M3 18.5H19' stroke='%235EEAD4' stroke-width='1.6'/%3E%3Cpath d='M11 3V15' stroke='%23ECEEF1' stroke-width='1.6'/%3E%3C/svg%3E")

TABS = [("/bulletin", "Departure", "Kalkış", "Salida"), ("/bosphorus", "Bosphorus", "Boğaz", "Bósforo"),
        ("/ice", "Ice", "Buz", "Hielo"), ("/arrivals", "Arrivals", "Varışlar", "Llegadas"),
        ("/window", "Operation window", "Operasyon penceresi", "Ventana operativa"), ("/chile", "Chile", "Şili", "Chile"),
        ("/latam", "Latin America", "Latin Amerika", "Latinoamérica"), ("/oceania", "Cook Strait", "Cook Boğazı", "Estrecho de Cook"),
        ("/decisions", "Record", "Kayıt", "Registro"), ("/ontology", "Checks", "Denetimler", "Controles")]
SHELL_PATHS = {t[0] for t in TABS} | {"/act"}
MONTHS = {"en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                 "November", "December"],
          "tr": ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]}
DESCR = {"copernicus": ("waves, currents, sea ice", "dalga, akıntı, deniz buzu"),
         "ecmwf": ("wind, wave ensemble", "rüzgâr, dalga topluluğu"),
         "fintraffic": ("AIS, port calls, winter navigation", "AIS, liman kayıtları, kış seyri"),
         "dma": ("AIS, counts only", "AIS, yalnızca sayımlar"),
         "camport": ("Chilean port states", "Şili liman durumları"),
         "emsa_mrv": ("fuel per mile of reference ships", "referans gemilerin mil başına yakıtı"),
         "nasa_ssh": ("sea surface height", "deniz yüzeyi yüksekliği"),
         "nasa_oscar": ("surface currents", "yüzey akıntıları"),
         "gebco": ("depth", "derinlik"),
         "noaa": ("AIS for validation; sun times", "doğrulama için AIS; gün doğumu ve batımı"),
         "tr_straits_ref": ("strait transit statistics", "boğaz geçiş istatistikleri")}

S = {
 "en": {
  "title": "Batimetrix · Tirion, the maritime time engine",
  "desc": "Tirion turns sea, ice and port data into one decision: leave now or wait, with the cost of each hour and a public record of how often it was right.",
  "nav": ["Tirion", "Method", "Evidence", "Data", "About"], "open": "Open Tirion",
  "eyebrow": "TIRION · THE MARITIME TIME ENGINE",
  "h1": "When to sail,<br>and what waiting costs.",
  "lead": "Tirion turns sea, ice and port data into one decision: leave now or wait. Every answer carries the cost of each hour, and a public record of how often it was right.",
  "cta1": "Open the live bulletin", "cta2": "How it checks itself",
  "fig_t": "PILOT TRANSFER WINDOW", "fig_l": "Hs ≤ 1.5 m · wind ≤ 33 kn", "fig_start": "earliest start T+37 h",
  "fig_lim": "limit 1.5 m", "fig_wait": "waiting · ≈ $38.7k", "h": "h",
  "fig_cap": "Illustration from a storm test at the Bosphorus north approach. Live windows:",
  "fig_aria": "Wave height over 72 hours stays above the 1.5 metre pilot limit until hour 37, when the window opens",
  "q_h": "Six questions a ship asks about time.",
  "q_p": "Each one is a gate Tirion watches: a strait, an ice field, a port, a transfer limit. Each has its own live page.",
  "qs": [("/bulletin", "01 · BLACK SEA · BALTIC", "Leave now or wait?", "Extra voyage time for every departure slot, and the day cost above which waiting pays.", "Departure bulletin"),
         ("/bosphorus", "02 · TURKISH STRAITS", "How long at the Bosphorus?", "Tanker waiting time, and when to arrive so the wait is spent at sea rather than at anchor.", "Bosphorus"),
         ("/ice", "03 · GULF OF BOTHNIA", "Will the ice let her through?", "Ice on the route, icebreaker assistance by ice class, and the official chart set against the model.", "Ice"),
         ("/arrivals", "04 · FINLAND · DENMARK", "How long do early arrivals wait?", "Anchor waits measured from ships' own positions, by ship type and size, as counts only.", "Arrivals"),
         ("/window", "05 · PILOT · SHIP-TO-SHIP", "When can the operation start?", "The next window against published limits for pilot transfer, STS mooring and cargo transfer.", "Operation window"),
         ("/chile", "06 · CHILE", "Will swell close the port?", "Closure outlook for twelve ports, scored every day against the ports' own reports.", "Chile")],
  "m_eye": "METHOD", "m_h": "One language for time.",
  "m_p": "Every answer is written as the port-call events of the DCSA standard, so it fits the systems ports and carriers already run.",
  "ev": [("EST", "Estimated: when the ship will arrive if she leaves at the chosen slot."),
         ("REQ", "Requested: the departure or start Tirion asks for, never before the estimate allows."),
         ("PLN", "Planned: what a person accepted. Tirion proposes; people decide."),
         ("ACT", "Actual: what happened, reported back and used to score the forecast.")],
  "e_eye": "EVIDENCE", "e_h": "It checks itself in public, every day.",
  "e_p": "The live site is asked the questions it claims to answer. Each check is tested by breaking it on purpose. Where the record is thin, the page says so.",
  "s_q": "questions asked of the live site each day", "s_c": "pass · weak · fail, {d}",
  "s_dk": "precision of the Danish anchor-wait detector on held-out ships, {d}",
  "s_r": "rule changes in force. Tirion proposes them; only a person's approval puts one in force",
  "r_chile": "Chile outlook scored against Camport's daily port reports: {n} since {d}.", "rep": ("report", "reports"), "storm": ("storm", "storms"),
  "r_head": "Baltic head-sea slowdown: ships slowed {r}× what the model gives ({s} ships; {k} with enough ships). {v}",
  "r_head_wait": "The model waits for a second storm.", "r_head_ok": "The model's size is confirmed.",
  "r_dk": "Danish anchor waits: the detector is scored on ships it was not fitted on.",
  "r_src": "Every data source a page names is shown to be read, with its last successful read.",
  "st": {"pass": "PASS", "weak": "WEAK", "fail": "FAIL", None: "—"},
  "d_eye": "DATA", "d_h": "Open data, read honestly.",
  "d_p": "Listed here only because Tirion reads them, each with a health check. Naming a source implies no endorsement by it.",
  "live": "live", "fixed": "dataset", "late": "late",
  "a_eye": "ABOUT", "a_h": "Batimetrix builds decision software for the time dimension of shipping.",
  "a_p1": "Built in Türkiye. Tirion is the first product: forecasts you can check, rules a person approves, and no ship identities on any public page.",
  "a_p2": "Batimetrix is looking for design partners: ship agents, operators and terminals who want Tirion tested on their own calls.",
  "p_h": "Become a design partner", "p_p": "Describe the strait, port or operation that costs you waiting time.",
  "p_btn": "Write on GitHub", "p_code": "Code and data on GitHub →",
  "f_dis": "Tirion is decision support only; it does not replace the master's judgement or official notices.",
  "f_attr": "Generated using E.U. Copernicus Marine Service Information. Contains data from the Danish Maritime Authority that is used in accordance with the conditions for the use of Danish public data. Fintraffic / Digitraffic data, CC BY 4.0.",
  "f_links": [("/api/sources", "Sources"), ("/ontology", "Checks"), (GITHUB, "GitHub"), ("/lab", "Lab: the earlier V3 model")],
  "other": "Türkçe", "other_href": "?lang=tr",
 },
 "tr": {
  "title": "Batimetrix · Tirion, denizcilik zaman motoru",
  "desc": "Tirion deniz, buz ve liman verisini tek bir karara çevirir: şimdi çık ya da bekle; her saatin bedeli ve ne sıklıkla haklı çıktığının açık kaydıyla.",
  "nav": ["Tirion", "Yöntem", "Kanıt", "Veri", "Hakkında"], "open": "Tirion'u aç",
  "eyebrow": "TIRION · DENİZCİLİK ZAMAN MOTORU",
  "h1": "Ne zaman çıkmalı,<br>beklemenin bedeli ne?",
  "lead": "Tirion deniz, buz ve liman verisini tek bir karara çevirir: şimdi çık ya da bekle. Her cevap her saatin bedelini ve ne sıklıkla haklı çıktığının açık kaydını taşır.",
  "cta1": "Canlı bülteni aç", "cta2": "Kendini nasıl denetliyor",
  "fig_t": "KILAVUZ AKTARMA PENCERESİ", "fig_l": "Hs ≤ 1,5 m · rüzgâr ≤ 33 kn", "fig_start": "en erken başlangıç T+37 sa",
  "fig_lim": "sınır 1,5 m", "fig_wait": "bekleme · ≈ 38,7 bin $", "h": "sa",
  "fig_cap": "Boğaz kuzey girişinde bir fırtına testinden örnek. Canlı pencereler:",
  "fig_aria": "Dalga yüksekliği 72 saat boyunca 37. saate kadar 1,5 metrelik kılavuz sınırının üstünde kalıyor, sonra pencere açılıyor",
  "q_h": "Bir geminin zamanla ilgili altı sorusu.",
  "q_p": "Her biri Tirion'un izlediği bir kapı: bir boğaz, bir buz alanı, bir liman, bir aktarma sınırı. Her birinin kendi canlı sayfası var.",
  "qs": [("/bulletin", "01 · KARADENİZ · BALTIK", "Şimdi mi çıkmalı, beklemeli mi?", "Her kalkış dilimi için ek sefer süresi ve beklemenin kâra geçtiği günlük maliyet.", "Kalkış bülteni"),
         ("/bosphorus", "02 · TÜRK BOĞAZLARI", "Boğaz'da ne kadar beklenir?", "Tanker bekleme süresi ve beklemenin demirde değil denizde geçmesi için ne zaman varılmalı.", "Boğaz"),
         ("/ice", "03 · BOTNİYA KÖRFEZİ", "Buz geçit verir mi?", "Rotadaki buz, buz sınıfına göre buzkıran yardımı ve resmî haritanın modelle karşılaştırması.", "Buz"),
         ("/arrivals", "04 · FİNLANDİYA · DANİMARKA", "Erken gelen gemiler ne kadar bekliyor?", "Gemilerin kendi konumlarından ölçülen demir beklemeleri; gemi türü ve boyuna göre, yalnızca sayım olarak.", "Varışlar"),
         ("/window", "05 · KILAVUZ · GEMİDEN GEMİYE", "Operasyon ne zaman başlayabilir?", "Kılavuz aktarma, STS bağlama ve yük aktarma için yayımlanmış sınırlara göre bir sonraki pencere.", "Operasyon penceresi"),
         ("/chile", "06 · ŞİLİ", "Dalga limanı kapatır mı?", "On iki liman için kapanma görünümü; her gün limanların kendi raporlarıyla puanlanıyor.", "Şili")],
  "m_eye": "YÖNTEM", "m_h": "Zaman için tek dil.",
  "m_p": "Her cevap DCSA standardının liman olayları olarak yazılır; böylece limanların ve taşıyıcıların zaten kullandığı sistemlere uyar.",
  "ev": [("EST", "Tahmini: gemi seçilen dilimde çıkarsa ne zaman varır."),
         ("REQ", "İstenen: Tirion'un önerdiği kalkış ya da başlangıç; tahminin izin verdiğinden önce asla değil."),
         ("PLN", "Planlanan: bir insanın kabul ettiği. Tirion önerir, insanlar karar verir."),
         ("ACT", "Gerçekleşen: olan, geri bildirilir ve tahmini puanlamakta kullanılır.")],
  "e_eye": "KANIT", "e_h": "Her gün, herkesin önünde kendini sınıyor.",
  "e_p": "Canlı siteye cevapladığını söylediği sorular soruluyor. Her denetim bilerek bozularak sınanıyor. Kayıt zayıfsa sayfa bunu söylüyor.",
  "s_q": "soru, her gün canlı siteye soruluyor", "s_c": "geçti · zayıf · kaldı, {d}",
  "s_dk": "Danimarka demir bekleme dedektörünün, öğrenmediği gemilerdeki kesinliği, {d}",
  "s_r": "yürürlükteki kural değişikliği. Tirion önerir; yalnızca bir insanın onayı yürürlüğe koyar",
  "r_chile": "Şili görünümü Camport'un günlük liman raporlarıyla puanlanıyor: {d} tarihinden bu yana {n}.", "rep": ("rapor", "rapor"), "storm": ("fırtına", "fırtına"),
  "r_head": "Baltık pruvadan dalga yavaşlaması: gemiler modelin verdiğinin {r} katı yavaşladı ({s} gemi; yeterli gemili {k}). {v}",
  "r_head_wait": "Model ikinci bir fırtınayı bekliyor.", "r_head_ok": "Modelin büyüklüğü doğrulandı.",
  "r_dk": "Danimarka demir beklemeleri: dedektör öğrenmediği gemilerde puanlanıyor.",
  "r_src": "Bir sayfanın adını verdiği her veri kaynağının okunduğu, son başarılı okumasıyla gösteriliyor.",
  "st": {"pass": "GEÇTİ", "weak": "ZAYIF", "fail": "KALDI", None: "—"},
  "d_eye": "VERİ", "d_h": "Açık veri, dürüstçe okunur.",
  "d_p": "Burada yalnızca Tirion onları okuduğu için listeleniyorlar, her biri bir sağlık denetimiyle. Bir kaynağın adının geçmesi onun onayı anlamına gelmez.",
  "live": "canlı", "fixed": "veri seti", "late": "gecikmiş",
  "a_eye": "HAKKINDA", "a_h": "Batimetrix, denizcilikte zamanın karar yazılımını geliştiriyor.",
  "a_p1": "Türkiye'de geliştiriliyor. Tirion ilk ürün: sınanabilen tahminler, bir insanın onayladığı kurallar ve hiçbir açık sayfada gemi kimliği yok.",
  "a_p2": "Batimetrix tasarım ortakları arıyor: Tirion'u kendi seferlerinde denemek isteyen acenteler, işletmeciler ve terminaller.",
  "p_h": "Tasarım ortağı olun", "p_p": "Size bekleme süresine mal olan boğazı, limanı ya da operasyonu anlatın.",
  "p_btn": "GitHub'dan yazın", "p_code": "Kod ve veri GitHub'da →",
  "f_dis": "Tirion yalnızca karar desteğidir; kaptanın muhakemesinin ya da resmî duyuruların yerini tutmaz.",
  "f_attr": "E.U. Copernicus Marine Service Information kullanılarak üretilmiştir. Danimarka kamu verisinin kullanım koşullarına uygun olarak kullanılan Danish Maritime Authority verisini içerir. Fintraffic / Digitraffic verisi, CC BY 4.0.",
  "f_links": [("/api/sources", "Kaynaklar"), ("/ontology", "Denetimler"), (GITHUB, "GitHub"), ("/lab", "Lab: önceki V3 modeli")],
  "other": "English", "other_href": "?lang=en",
 },
}


def _e(x):
    return html.escape(str(x), quote=True)


def _date(iso, lang):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return f"{d.day} {MONTHS[lang][d.month - 1]} {d.year}"
    except (TypeError, ValueError):
        return "—"


def _days(days, lang):
    try:
        a, b = datetime.fromisoformat(days[0]), datetime.fromisoformat(days[-1])
        m = MONTHS[lang][b.month - 1]
        return f"{a.day}–{b.day} {m[:3] if lang == 'en' else m} {b.year}" if a.month == b.month else f"{_date(days[0], lang)} – {_date(days[-1], lang)}"
    except (TypeError, ValueError, IndexError):
        return "—"


def _num(x, lang, nd=2):
    if x is None:
        return "—"
    s = f"{x:.{nd}f}"
    return s.replace(".", ",") if lang == "tr" else s


def _count(n, words):
    return "—" if not isinstance(n, int) else f"{n} {words[0] if n == 1 else words[1]}"


def pick_lang(request):
    q = (request.args.get("lang") or "").lower()
    if q in S:
        return q
    return "tr" if (request.headers.get("Accept-Language") or "").lower().startswith("tr") else "en"


def context(b, lang):
    """The live numbers, each read through the function the matching API uses."""
    def safe(f, *a):
        try:
            return f(*a)
        except Exception:  # noqa: a number that cannot be read shows as a dash
            return {}
    onto = (safe(b.ontology_data) or {}).get("report") or {}
    qs = {q.get("id"): q.get("status") for q in onto.get("questions") or []}
    dk = (safe(b.dk_waits) or {}).get("report") or {}
    ch = (safe(b.chile_check) or {}).get("report") or {}
    mc = safe(b.model_check) or {}
    rules = (safe(b.rules_in_force) or {}).get("rules") or []
    src = (safe(b.sources_data) or {}).get("sources") or []
    return {"onto": onto, "qs": qs, "counts": onto.get("counts") or {}, "n_q": len(onto.get("questions") or []) or None,
            "dk_prec": ((dk.get("detector") or {}).get("held_out") or {}).get("precision"), "dk_days": dk.get("days") or [],
            "chile": ch, "mc": mc, "n_rules": len(rules), "sources": src}


def _chip(status, lang):
    col = {"pass": "#5EEAD4", "weak": "#F5B454", "fail": "#FF8A80"}.get(status, "#7D8590")
    return f'<span class="chip" style="color:{col}">{_e(S[lang]["st"].get(status, "—"))}</span>'


def render_home(b, lang):
    t, c = S[lang], context(b, lang)
    cnt = c["counts"]
    mc, mh = c["mc"], (c["mc"].get("head_or_bow_seas") or {})
    rows = []
    ch = c["chile"]
    if ch:
        rows.append((c["qs"].get("C2"), t["r_chile"].format(n=_count(ch.get("reports"), t["rep"]), d=_date(ch.get("from"), lang)), "/chile"))
    if mh.get("ratio") is not None:
        k = mc.get("storms_with_enough_ships") or 0
        v = t["r_head_ok"] if mc.get("status") == "confirmed" else t["r_head_wait"]
        rows.append((c["qs"].get("B9"), t["r_head"].format(r=_num(mh.get("ratio"), lang), s=mh.get("ships"), k=_count(k, t["storm"]), v=v), "/bulletin"))
    if c["qs"].get("B8"):
        rows.append((c["qs"].get("B8"), t["r_dk"], "/arrivals"))
    rows.append((c["qs"].get("T6"), t["r_src"], "/api/sources"))
    ev_rows = "".join(f'<div class="row">{_chip(st, lang)}<span class="rt">{_e(txt)}</span><a class="rl" href="{_e(href)}">{_e(href)} →</a></div>'
                      for st, txt, href in rows)
    qcards = "".join(f'<a class="q" href="{_e(h)}"><span class="mono s12">{_e(e)}</span><span class="qh">{_e(q)}</span>'
                     f'<span class="qp">{_e(p)}</span><span class="ql">{_e(l)} →</span></a>' for h, e, q, p, l in t["qs"])
    evs = "".join(f'<div class="ev"><div class="mono evk">{_e(k)}</div><div class="evp">{_e(v)}</div></div>' for k, v in t["ev"])
    srcs = []
    for s in c["sources"]:
        d = DESCR.get(s.get("id"))
        desc = (d[1] if lang == "tr" else d[0]) if d else (s.get("provides") or "")
        if s.get("kind") == "live":
            ok = all(p.get("fresh") for p in s.get("parts") or []) and bool(s.get("parts"))
            state = f'<span class="dot" style="background:{"#5EEAD4" if ok else "#F5B454"}"></span>{_e(t["live"] if ok else t["late"])}'
        else:
            state = f'<span class="dot" style="background:#3A414B"></span>{_e(t["fixed"])}'
        srcs.append(f'<li><span>{_e(s.get("short") or s.get("name"))} <span class="m">· {_e(desc)}</span></span>'
                    f'<span class="st mono">{state}</span></li>')
    nav = "".join(f'<a href="#{a}">{_e(n)}</a>' for a, n in zip(("tirion", "method", "evidence", "data", "about"), t["nav"]))
    flinks = " · ".join(f'<a href="{_e(h)}">{_e(n)}</a>' for h, n in t["f_links"])
    p_c, w_c, f_c = cnt.get("pass"), cnt.get("weak"), cnt.get("fail")
    partner = f"{GITHUB}/issues/new?title=Design%20partner"
    return HOME.format(
        lang=lang, title=_e(t["title"]), desc=_e(t["desc"]), fonts=FONTS, icon=ICON, mark=MARK, nav=nav, open=_e(t["open"]),
        other=_e(t["other"]), other_href=_e(t["other_href"]), eyebrow=_e(t["eyebrow"]), h1=t["h1"], lead=_e(t["lead"]),
        cta1=_e(t["cta1"]), cta2=_e(t["cta2"]), fig_t=_e(t["fig_t"]), fig_l=_e(t["fig_l"]), fig_start=_e(t["fig_start"]),
        fig_lim=_e(t["fig_lim"]), fig_wait=_e(t["fig_wait"]), fig_cap=_e(t["fig_cap"]), fig_aria=_e(t["fig_aria"]), h=_e(t["h"]),
        q_h=_e(t["q_h"]), q_p=_e(t["q_p"]), qcards=qcards, m_eye=_e(t["m_eye"]), m_h=_e(t["m_h"]), m_p=_e(t["m_p"]), evs=evs,
        e_eye=_e(t["e_eye"]), e_h=_e(t["e_h"]), e_p=_e(t["e_p"]),
        n_q=_e(c["n_q"] or "—"), s_q=_e(t["s_q"]),
        c_p=_e("—" if p_c is None else p_c), c_w=_e("—" if w_c is None else w_c), c_f=_e("—" if f_c is None else f_c),
        s_c=_e(t["s_c"].format(d=_date(c["onto"].get("made_utc"), lang))),
        dk=_e(_num(c["dk_prec"], lang)), s_dk=_e(t["s_dk"].format(d=_days(c["dk_days"], lang))),
        n_r=_e(c["n_rules"]), s_r=_e(t["s_r"]), ev_rows=ev_rows,
        d_eye=_e(t["d_eye"]), d_h=_e(t["d_h"]), d_p=_e(t["d_p"]), srcs="".join(srcs),
        a_eye=_e(t["a_eye"]), a_h=_e(t["a_h"]), a_p1=_e(t["a_p1"]), a_p2=_e(t["a_p2"]),
        p_h=_e(t["p_h"]), p_p=_e(t["p_p"]), p_btn=_e(t["p_btn"]), partner=_e(partner), p_code=_e(t["p_code"]), github=GITHUB,
        f_dis=_e(t["f_dis"]), f_attr=_e(t["f_attr"]), flinks=flinks)


HOME = """<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta property="og:title" content="{title}"><meta property="og:description" content="{desc}"><meta property="og:type" content="website">
<meta name="theme-color" content="#0B0D10">
<link rel="icon" href="{icon}">
{fonts}
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#0B0D10;color:#ECEEF1;font-family:Inter,-apple-system,"Segoe UI",Roboto,sans-serif;font-size:16px;line-height:1.55;-webkit-font-smoothing:antialiased}}
a{{color:#ECEEF1;text-decoration:none}}a:hover{{color:#5EEAD4}}
a:focus-visible{{outline:2px solid #5EEAD4;outline-offset:3px;border-radius:3px}}
.w{{max-width:1200px;margin:0 auto;padding:0 32px}}
.mono{{font-family:"JetBrains Mono",ui-monospace,Menlo,monospace}}.s12{{font-size:12px;color:#7D8590}}
.eye{{font-family:"JetBrains Mono",ui-monospace,monospace;font-size:13px;letter-spacing:.12em;color:#5EEAD4;margin-bottom:20px}}
h1,h2,.qh,.ph{{font-family:"Inter Display",Inter,sans-serif;font-weight:500;letter-spacing:-.02em}}
h2{{margin:0;font-size:44px;line-height:1.1}}
.mute{{color:#A3AAB4}}
section{{border-bottom:1px solid #22272E}}.alt{{background:#0F1216}}
.pad{{padding-top:104px;padding-bottom:104px}}
.top{{border-bottom:1px solid #22272E}}
.nav{{display:flex;flex-wrap:wrap;align-items:center;gap:24px;padding-top:18px;padding-bottom:18px}}
.brand{{display:flex;align-items:center;gap:12px;font-family:"Inter Display",sans-serif;font-weight:600;letter-spacing:.18em;font-size:15px}}
.links{{display:flex;flex-wrap:wrap;gap:22px;font-size:14px;flex:1 1 360px}}.links a{{color:#A3AAB4}}.links a:hover{{color:#ECEEF1}}
.right{{display:flex;align-items:center;gap:16px;font-size:13px}}.right .mono{{color:#7D8590}}.right .mono a{{color:#7D8590}}
.btn{{display:inline-block;border:1px solid #3A414B;border-radius:4px;padding:14px 22px;font-weight:500}}
.btn.sm{{padding:10px 16px}}.btn.pri{{background:#5EEAD4;color:#07110F;border-color:#5EEAD4}}.btn.pri:hover{{color:#07110F;background:#8FF0E0}}
.hero{{background-image:linear-gradient(#15191F 1px,transparent 1px),linear-gradient(90deg,#15191F 1px,transparent 1px);background-size:80px 80px}}
.hero .w{{padding-top:112px;padding-bottom:96px}}
h1{{margin:0;font-size:clamp(42px,6.6vw,88px);line-height:1.02;letter-spacing:-.025em;max-width:1080px}}
.hrow{{display:flex;flex-wrap:wrap;gap:56px;align-items:flex-start;margin-top:56px}}
.lead{{margin:0;font-size:20px;line-height:1.5;color:#A3AAB4;max-width:600px}}
.ctas{{display:flex;flex-wrap:wrap;gap:14px;margin-top:44px}}
figure{{flex:1 1 420px;margin:0;border:1px solid #22272E;border-radius:6px;background:#0F1216;padding:22px 22px 16px;min-width:0}}
.fh{{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:12px;color:#7D8590;margin-bottom:14px}}
figcaption{{font-size:12px;color:#7D8590;margin-top:10px;line-height:1.45}}figcaption a{{color:#A3AAB4;text-decoration:underline}}
.head{{display:flex;flex-wrap:wrap;gap:32px;justify-content:space-between;align-items:flex-end;margin-bottom:56px}}
.head p{{margin:0;color:#A3AAB4;max-width:440px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:1px;background:#22272E;border:1px solid #22272E}}
.q{{background:#0B0D10;padding:32px;display:flex;flex-direction:column;gap:14px;min-height:200px}}.q:hover{{background:#0F1216;color:#ECEEF1}}
.qh{{font-size:22px}}.qp{{color:#A3AAB4;font-size:15px}}.ql{{margin-top:auto;font-size:14px;color:#5EEAD4}}
.split{{display:flex;flex-wrap:wrap;gap:64px}}.split>div:first-child{{flex:1 1 340px;min-width:0}}
.evg{{flex:2 1 560px;min-width:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:24px}}
.ev{{border-top:1px solid #3A414B;padding-top:18px}}.evk{{font-size:22px}}.evp{{color:#A3AAB4;font-size:15px;margin-top:8px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:24px;margin-bottom:64px}}
.stat{{border-top:1px solid #3A414B;padding-top:20px}}.big{{font-family:"Inter Display",sans-serif;font-size:56px;font-weight:500;letter-spacing:-.02em;line-height:1}}
.stat p{{color:#A3AAB4;font-size:15px;margin:10px 0 0}}
.rows{{border:1px solid #22272E;border-radius:6px}}
.row{{display:flex;flex-wrap:wrap;gap:8px 32px;padding:22px 26px;border-bottom:1px solid #22272E}}.row:last-child{{border-bottom:none}}
.chip{{font-family:"JetBrains Mono",monospace;font-size:12px;flex:0 0 90px;padding-top:3px}}.rt{{flex:1 1 420px}}.rl{{font-size:14px;color:#A3AAB4}}
ul.src{{flex:2 1 560px;min-width:0;margin:0;padding:0;list-style:none;display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:0 32px;font-size:15px}}
ul.src li{{border-top:1px solid #22272E;padding:14px 0;display:flex;justify-content:space-between;gap:12px}}ul.src .m{{color:#7D8590}}
.st{{font-size:12px;color:#7D8590;white-space:nowrap;display:flex;align-items:center;gap:6px}}.dot{{width:7px;height:7px;border-radius:50%;display:inline-block}}
.card{{flex:2 1 320px;min-width:0;border:1px solid #22272E;border-radius:6px;padding:28px;display:flex;flex-direction:column;gap:16px;align-self:flex-start}}
.ph{{font-size:22px}}
footer .w{{padding-top:48px;padding-bottom:64px;display:flex;flex-wrap:wrap;gap:32px;font-size:13px;color:#7D8590}}footer a{{color:#A3AAB4}}
@media (max-width:640px){{.w{{padding:0 20px}}.pad{{padding-top:72px;padding-bottom:72px}}.links{{display:none}}h2{{font-size:34px}}.hero .w{{padding-top:72px;padding-bottom:64px}}.big{{font-size:44px}}}}
</style>
</head>
<body>
<header class="top"><nav class="w nav" aria-label="Main">
<a class="brand" href="/">{mark}BATIMETRIX</a>
<div class="links">{nav}</div>
<div class="right"><span class="mono"><a href="{other_href}">{other}</a></span><a class="btn sm" href="/bulletin">{open}</a></div>
</nav></header>
<main>
<section class="hero"><div class="w">
<div class="eye">{eyebrow}</div>
<h1>{h1}</h1>
<div class="hrow">
<div style="flex:999 1 460px;min-width:0"><p class="lead">{lead}</p>
<div class="ctas"><a class="btn pri" href="/bulletin">{cta1}</a><a class="btn" href="#evidence">{cta2}</a></div></div>
<figure>
<div class="fh mono"><span>{fig_t}</span><span>{fig_l}</span></div>
<svg viewBox="0 0 400 190" style="width:100%;height:auto;display:block" role="img" aria-label="{fig_aria}">
<rect x="30" y="20" width="155" height="130" fill="#1A1F26"/>
<path d="M30 60 L365 60" stroke="#F5B454" stroke-width="1" stroke-dasharray="4 4"/>
<path d="M30 40 C60 30 90 25 120 35 C150 45 170 55 185 60 C215 75 250 95 290 105 C320 112 345 110 365 104" fill="none" stroke="#ECEEF1" stroke-width="2"/>
<path d="M185 20 L185 150" stroke="#5EEAD4" stroke-width="1.5"/><path d="M30 150 L365 150" stroke="#3A414B" stroke-width="1"/>
<text x="190" y="32" fill="#5EEAD4" font-family="JetBrains Mono, monospace" font-size="11">{fig_start}</text>
<text x="290" y="54" fill="#F5B454" font-family="JetBrains Mono, monospace" font-size="11">{fig_lim}</text>
<text x="40" y="140" fill="#A3AAB4" font-family="JetBrains Mono, monospace" font-size="11">{fig_wait}</text>
<text x="30" y="170" fill="#7D8590" font-family="JetBrains Mono, monospace" font-size="10">0 {h}</text>
<text x="170" y="170" fill="#7D8590" font-family="JetBrains Mono, monospace" font-size="10">36 {h}</text>
<text x="340" y="170" fill="#7D8590" font-family="JetBrains Mono, monospace" font-size="10">72 {h}</text>
</svg>
<figcaption>{fig_cap} <a href="/window">/window</a></figcaption>
</figure>
</div></div></section>

<section id="tirion"><div class="w pad">
<div class="head"><h2 style="max-width:760px">{q_h}</h2><p>{q_p}</p></div>
<div class="grid">{qcards}</div>
</div></section>

<section id="method" class="alt"><div class="w pad split">
<div><div class="eye">{m_eye}</div><h2 style="font-size:40px;margin-bottom:20px">{m_h}</h2><p class="mute" style="margin:0">{m_p}</p></div>
<div class="evg">{evs}</div>
</div></section>

<section id="evidence"><div class="w pad">
<div class="eye">{e_eye}</div>
<div class="head"><h2 style="max-width:640px">{e_h}</h2><p>{e_p}</p></div>
<div class="stats">
<div class="stat"><div class="big">{n_q}</div><p>{s_q}</p></div>
<div class="stat"><div class="big"><span style="color:#5EEAD4">{c_p}</span> · <span style="color:#F5B454">{c_w}</span> · {c_f}</div><p>{s_c}</p></div>
<div class="stat"><div class="big">{dk}</div><p>{s_dk}</p></div>
<div class="stat"><div class="big">{n_r}</div><p>{s_r}</p></div>
</div>
<div class="rows">{ev_rows}</div>
</div></section>

<section id="data" class="alt"><div class="w pad split" style="padding-top:96px;padding-bottom:96px">
<div><div class="eye">{d_eye}</div><h2 style="font-size:40px;margin-bottom:20px">{d_h}</h2><p class="mute" style="margin:0">{d_p}</p></div>
<ul class="src">{srcs}</ul>
</div></section>

<section id="about"><div class="w pad split" style="align-items:flex-start">
<div style="flex:3 1 520px"><div class="eye">{a_eye}</div><h2 style="margin-bottom:24px">{a_h}</h2>
<p class="mute" style="margin:0 0 16px;max-width:620px">{a_p1}</p><p class="mute" style="margin:0;max-width:620px">{a_p2}</p></div>
<div class="card"><span class="ph">{p_h}</span><span class="mute" style="font-size:15px">{p_p}</span>
<a class="btn pri" href="{partner}" style="align-self:flex-start">{p_btn}</a>
<a href="{github}" style="font-size:14px;color:#A3AAB4">{p_code}</a></div>
</div></section>
</main>
<footer><div class="w">
<div style="flex:1 1 260px;display:flex;flex-direction:column;gap:8px"><span style="font-family:'Inter Display',sans-serif;letter-spacing:.18em;color:#ECEEF1;font-weight:600">BATIMETRIX</span><span>{f_dis}</span></div>
<div style="flex:2 1 480px;line-height:1.6">{f_attr}<br>{flinks}</div>
</div></footer>
</body>
</html>
"""


# ---------- the shell around the Tirion pages ----------

SHELL_CSS = """<style id="bx-shell">
#bx-top,#bx-foot{background:#0B0D10;color:#ECEEF1;font-family:Inter,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
#bx-top a,#bx-foot a{text-decoration:none}
#bx-top a:focus-visible,#bx-foot a:focus-visible{outline:2px solid #5EEAD4;outline-offset:3px}
#bx-top{border-bottom:1px solid #22272E}
.bx-in{max-width:1180px;margin:0 auto;padding:12px 18px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.bx-brand{display:flex;align-items:center;gap:10px;color:#ECEEF1!important;font:600 13px/1 "Inter Display",Inter,sans-serif;letter-spacing:.18em}
.bx-sep{color:#3A414B}.bx-prod{color:#ECEEF1!important;font:500 14px/1 "Inter Display",Inter,sans-serif}
.bx-grow{flex:1 1 40px}
.bx-pill{font:12px/1 "JetBrains Mono",ui-monospace,monospace;color:#A3AAB4!important;border:1px solid #22272E;border-radius:999px;padding:6px 11px}
.bx-pill b{font-weight:500;color:#ECEEF1}.bx-pill .p{color:#5EEAD4}.bx-pill .w{color:#F5B454}
.bx-tabs{max-width:1180px;margin:0 auto;padding:0 18px;display:flex;flex-wrap:wrap;gap:2px 22px;font-size:13.5px}
.bx-tabs a{color:#A3AAB4!important;padding:10px 0 9px;border-bottom:1px solid transparent}
.bx-tabs a:hover{color:#ECEEF1!important}.bx-tabs a[aria-current=page]{color:#ECEEF1!important;border-bottom-color:#5EEAD4}
#bx-foot{border-top:1px solid #22272E;margin-top:56px;font-size:12.5px;line-height:1.6;color:#7D8590}
#bx-foot .bx-in{align-items:flex-start;padding:28px 18px 40px;gap:12px 28px}#bx-foot a{color:#A3AAB4}
@media (max-width:640px){.bx-tabs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch}.bx-tabs a{white-space:nowrap}}
header a.logo,header a[data-t="back"]{display:none!important}
body{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif!important}
h1,h2{font-family:"Inter Display",Inter,-apple-system,sans-serif!important;letter-spacing:-.02em}
</style>"""


def shell_top(path, lang, counts):
    li = {"en": 1, "tr": 2, "es": 3}.get(lang, 1)
    tabs = "".join(f'<a href="{h}" data-en="{_e(en)}" data-tr="{_e(tr)}" data-es="{_e(es)}"'
                   f'{" aria-current=" + chr(34) + "page" + chr(34) if h == path else ""}>{_e((h, en, tr, es)[li])}</a>'
                   for h, en, tr, es in TABS)
    p_, w_, f_ = (counts.get(k) for k in ("pass", "weak", "fail"))
    pill = (f'<a class="bx-pill" href="/ontology" title="Competency questions: pass · weak · fail">'
            f'✓ <b class="p">{_e("—" if p_ is None else p_)}</b> · <b class="w">{_e("—" if w_ is None else w_)}</b> · '
            f'<b>{_e("—" if f_ is None else f_)}</b></a>')
    return (f'<div id="bx-top"><div class="bx-in"><a class="bx-brand" href="/">{MARK}BATIMETRIX</a>'
            f'<span class="bx-sep">/</span><a class="bx-prod" href="/bulletin">Tirion</a><span class="bx-grow"></span>{pill}</div>'
            f'<nav class="bx-tabs" aria-label="Tirion">{tabs}</nav></div>')


def shell_foot(lang):
    t = S["tr" if lang == "tr" else "en"]
    links = " · ".join(f'<a href="{_e(h)}">{_e(n)}</a>' for h, n in [("/", "Batimetrix")] + t["f_links"])
    return (f'<div id="bx-foot"><div class="bx-in"><span style="font:600 12px \'Inter Display\',sans-serif;letter-spacing:.18em;color:#ECEEF1">'
            f'BATIMETRIX</span><span style="flex:1 1 520px">{_e(t["f_dis"])} {_e(t["f_attr"])}</span><span>{links}</span></div></div>'
            '<script>(function(){function lab(l){document.querySelectorAll("#bx-top .bx-tabs a").forEach(function(a){'
            'a.textContent=a.getAttribute("data-"+l)||a.getAttribute("data-en");});}'
            'try{if(typeof L!=="undefined")lab(L);}catch(e){}'
            'try{if(typeof setLang==="function"){var o=setLang;setLang=function(l){o(l);lab(l);};}}catch(e){}})();</script>')


def inject(text, path, lang, counts):
    """The page as served, inside the shell. A page without the usual tags is left as it is."""
    if "<body" not in text or "</body>" not in text or "</head>" not in text:
        return text
    icon = "" if 'rel="icon"' in text else f'<link rel="icon" href="{ICON}">'
    text = text.replace("</head>", icon + FONTS + SHELL_CSS + "</head>", 1)
    i = text.find(">", text.find("<body")) + 1
    text = text[:i] + shell_top(path, lang, counts) + text[i:]
    j = text.rfind("</body>")
    return text[:j] + shell_foot(lang) + text[j:]


def register(app, limiter, b):
    from flask import Response, request

    def home():
        resp = Response(render_home(b, pick_lang(request)), mimetype="text/html")
        resp.headers["Cache-Control"] = "public, max-age=300"
        resp.headers["Vary"] = "Accept-Language"
        return resp

    app.add_url_rule("/", "home", limiter.limit("60 per minute")(home))

    @app.after_request
    def _shell(resp):
        try:
            if (request.path in SHELL_PATHS and resp.status_code == 200 and resp.mimetype == "text/html"
                    and not resp.direct_passthrough):
                counts = ((b.ontology_data() or {}).get("report") or {}).get("counts") or {}
                resp.set_data(inject(resp.get_data(as_text=True), request.path, pick_lang(request), counts))
        except Exception as e:  # noqa: a page must never fail because of its frame
            print("shell not applied:", e)
        return resp
