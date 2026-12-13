#!/usr/bin/env python3
"""AKILLI BIST SISTEM PRO - KAP ve Haber motoru (arka plan arastirma).
Kisa liste hisseler icin: (1) KAP bildirimleri (geri alim, sermaye artirimi, yeni is iliskisi, ortaklik,
dava, yeniden yapilandirma...), (2) haber basliklari (Google News RSS, yalniz baslik+baglanti),
(3) opsiyonel Claude yorumu (ANTHROPIC_API_KEY varsa; YZ_WEB=1 ise web aramasi da yapar).
Cikti: haber.json  -> analiz_motoru.py bunu puan/tuzak taramasina katar, uygulama gosterir."""
import json, os, sys, re, time, inspect, asyncio, email.utils, datetime as dt, urllib.request, urllib.parse
import xml.etree.ElementTree as ET

HATA_SAYAC = [0]
KAP_ART_ARDA = [0]   # ust uste basarisiz KAP cagrisi
KAP_KAPALI = [False]

def tr_kucuk(s):
    return (s or "").replace("İ", "i").replace("I", "ı").lower()

_TR = str.maketrans("ışğüöçâîû", "isguocaiu")
def norm(s):
    """Kucuk harf + aksansiz: 'geri alım' ile 'geri alim' ayni eslesir."""
    return tr_kucuk(s).translate(_TR)

# (kategori, regex, puan)  -- puan: haber skoruna katki
KATEGORI = [
    ("konkordato", r"konkordato|iflas|tasfiye|yeniden yapılandırma", -6),
    ("geri_alim", r"geri alım", 3),
    ("yeni_is", r"yeni iş ilişkisi", 3),
    ("bedelsiz", r"bedelsiz", 2),
    ("bolunme", r"pay bölünmesi|hisse bölünmesi|bölünme|nominal değer değişikliği|split", 1),
    ("bedelli", r"bedelli", -2),
    ("tahsisli", r"tahsisli", -1),
    ("sermaye_artirimi", r"sermaye artırım", 0),
    ("ortaklik", r"ortaklık|iştirak|pay devri|birleşme|devralma|satın alma|ortak girişim", 1),
    ("temettu", r"temettü|kâr payı|kar payı", 1),
    ("dava", r"dava|icra takibi|soruşturma|idari para cezası", -2),
    ("borclanma", r"borçlanma aracı|tahvil|sukuk|finansman bonosu", 0),
    ("finansal_rapor", r"finansal rapor|bilanço", 0),
]
PUAN = {k: p for k, _, p in KATEGORI}
ETIKET = {"konkordato": "Yeniden yapılandırma/iflas", "geri_alim": "Pay geri alımı", "yeni_is": "Yeni iş ilişkisi",
          "bedelsiz": "Bedelsiz sermaye artırımı", "bolunme": "Bölünme/pay bölünmesi", "bedelli": "Bedelli sermaye artırımı", "tahsisli": "Tahsisli sermaye artırımı",
          "sermaye_artirimi": "Sermaye artırımı", "ortaklik": "Ortaklık/iştirak/birleşme", "temettu": "Temettü",
          "dava": "Dava/soruşturma/ceza", "borclanma": "Borçlanma aracı", "finansal_rapor": "Finansal rapor"}

def kategorile(konu, ozet):
    metin = norm((konu or "") + " " + (ozet or ""))
    return [k for k, rx, _ in KATEGORI if re.search(norm(rx), metin)]

def skorla(olaylar, gun=60):
    """Son `gun` gundeki benzersiz kategorilerin puan toplami, -5..+5 araligina kirpilir."""
    sinir = (dt.date.today() - dt.timedelta(days=gun)).isoformat()
    kat = {k for o in olaylar if o["tarih"] >= sinir for k in o["kategoriler"]}
    return max(-5, min(5, sum(PUAN[k] for k in kat))), sorted(kat)

# ---------------- KAP ----------------
def kap_olaylar(kap, sembol, gun=90):
    if KAP_KAPALI[0]:
        return []
    bit = dt.date.today(); bas = bit - dt.timedelta(days=gun)
    parca = [(bas, bit)] if bas.year == bit.year else [(bas, dt.date(bas.year, 12, 31)), (dt.date(bit.year, 1, 1), bit)]
    ham = []
    for a, b in parca:
        try:
            res = kap.fetch_disclosures(sembol, a.isoformat(), b.isoformat())
            if inspect.isawaitable(res):
                res = asyncio.run(res)
            ham += list(res)
            KAP_ART_ARDA[0] = 0
        except Exception as e:
            KAP_ART_ARDA[0] += 1
            if KAP_ART_ARDA[0] >= 3 and not KAP_KAPALI[0]:
                KAP_KAPALI[0] = True
                print("  KAP art arda hata verdi (sunucu GitHub'dan baglantiyi kapatiyor olabilir): KAP bu calistirmada atlandi, haber basliklari kullaniliyor")
            HATA_SAYAC[0] += 1
            if HATA_SAYAC[0] <= 3:
                print(f"  KAP {sembol}: {type(e).__name__}: {str(e)[:300]}")
    out = []
    for d in ham:
        kat = kategorile(d.subject, getattr(d, "summary", ""))
        if kat and kat != ["finansal_rapor"]:
            out.append({"tarih": d.publish_datetime.strftime("%Y-%m-%d"), "konu": d.subject,
                        "ozet": (getattr(d, "summary", "") or "")[:200], "url": d.url, "kategoriler": kat})
    out.sort(key=lambda x: x["tarih"], reverse=True)
    return out

# ---------------- Haber basliklari (Google News RSS) ----------------
def haber_basliklari(sembol, adet=5):
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(f"{sembol} hisse when:30d") + "&hl=tr&gl=TR&ceid=TR:tr"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        kok = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        print(f"  Haber {sembol}: {type(e).__name__}"); return []
    out = []
    for it in kok.findall(".//item")[:adet]:
        kaynak = it.findtext("source") or ""
        baslik = (it.findtext("title") or "").rsplit(" - ", 1)[0]
        out.append({"baslik": baslik, "kaynak": kaynak, "url": it.findtext("link") or "", "tarih": (it.findtext("pubDate") or "")[:16]})
    return out


DUR = {"A.S.", "A.Ş.", "AS", "AŞ", "ANONIM", "ANONİM", "SIRKETI", "ŞİRKETİ", "SANAYI", "SANAYİ", "TICARET", "TİCARET", "VE", "T.A.S.", "T.A.Ş.", "T.A.S", "T.A.Ş"}
def kisa_ad(ad):
    w = [x for x in re.split(r"\s+", ad or "") if len(x) > 2 and x.upper() not in DUR]
    return " ".join(w[:2])

HABER_EK = [("yeni_is", r"sözleşme imzala|sipariş aldı|ihale kazan|anlaşma imzala|iş birliği anlaşması")]

def haber_kategorile(baslik):
    t = norm(baslik)
    # tahmin, beklenti, analiz, hedef fiyat gibi yorum basliklari gercek bir olay degildir
    if re.search(norm(r"tahmin|beklenti|hedef fiyat|analiz|yorum|nedir|ne zaman|kaç tl|iddia|olasılık|senaryo|neden|nasıl"), t):
        return []
    kat = [k for k, rx, _ in KATEGORI if re.search(norm(rx), t)]
    kat += [k for k, rx in HABER_EK if re.search(norm(rx), t) and k not in kat]
    # haber basligindan 'konkordato/iflas' kaynakli eleme yapma (yanlis alarm riski): yalniz KAP'tan gelirse gecerli
    return [k for k in kat if k not in ("konkordato", "finansal_rapor")]

def haber_basliklari_ad(sembol, ad, adet=8):
    kisa = kisa_ad(ad)
    q = f'{sembol} OR "{kisa}" hisse KAP when:30d' if kisa else f"{sembol} hisse KAP when:30d"
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + "&hl=tr&gl=TR&ceid=TR:tr"
    kok = None
    for deneme in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            kok = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
            break
        except Exception as e:
            if deneme == 2:
                print(f"  Haber {sembol}: {type(e).__name__}"); return []
            time.sleep(3 * (deneme + 1))   # Google News hiz sinirina takilirsa bekle ve tekrar dene
    time.sleep(0.6)
    anahtar = [norm(sembol)] + ([norm(kisa)] if kisa else [])
    out = []
    for it in kok.findall(".//item")[:20]:
        baslik = (it.findtext("title") or "").rsplit(" - ", 1)[0]
        if not any(a in norm(baslik) for a in anahtar):
            continue   # alakasiz haberi ele
        tarih = ""
        try:
            tarih = email.utils.parsedate_to_datetime(it.findtext("pubDate")).strftime("%Y-%m-%d")
        except Exception:
            tarih = dt.date.today().isoformat()
        out.append({"baslik": baslik, "kaynak": it.findtext("source") or "", "url": it.findtext("link") or "", "tarih": tarih})
        if len(out) >= adet: break
    return out

# ---------------- Claude (opsiyonel) ----------------
def yz_arastir(sembol, ad, olaylar, haberler, web=False):
    anahtar = os.environ.get("ANTHROPIC_API_KEY")
    if not anahtar: return None
    veri = {"hisse": sembol, "sirket": ad, "kap_bildirimleri": [{k: o[k] for k in ("tarih", "konu", "ozet", "kategoriler")} for o in olaylar[:8]],
            "haber_basliklari": [h["baslik"] + " (" + h["kaynak"] + ")" for h in haberler]}
    istek = ("Sen titiz bir BIST hisse araştırma analistisin. Aşağıdaki veriye dayanarak bu hissenin KISA VADELİ yatırım "
             "değerlendirmesine etkisi olan gelişmeleri yorumla (geri alım, sermaye artırımı/seyrelme, yeni iş ilişkisi, ortaklık, dava, borç). "
             "Veride olmayan rakam, haber veya tarih UYDURMA; yetersizse 'belirsiz' de. Getiri garantisi verme, al/sat emri verme. "
             "SADECE şu JSON'u döndür: {\"etki\":\"olumlu|nötr|olumsuz|belirsiz\",\"ozet\":\"en fazla 60 kelime Türkçe\","
             "\"riskler\":[en fazla 3 kısa madde],\"dogrulanacak\":[KAP/AKD/takas için en fazla 3 kısa madde]}\n\n" + json.dumps(veri, ensure_ascii=False))
    govde = {"model": "claude-sonnet-5-5", "max_tokens": 900, "messages": [{"role": "user", "content": istek}]}
    if web:
        govde["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]
    try:
        r = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(govde).encode(),
                                   headers={"content-type": "application/json", "x-api-key": anahtar, "anthropic-version": "2023-06-01"})
        j = json.load(urllib.request.urlopen(r, timeout=120))
        metin = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
        m = re.search(r"\{.*\}", metin, re.S)
        y = json.loads(m.group(0))
        if y.get("etki") not in ("olumlu", "nötr", "olumsuz", "belirsiz"): y["etki"] = "belirsiz"
        return {"etki": y["etki"], "ozet": str(y.get("ozet", ""))[:600],
                "riskler": [str(x)[:160] for x in y.get("riskler", [])][:3], "dogrulanacak": [str(x)[:160] for x in y.get("dogrulanacak", [])][:3]}
    except Exception as e:
        print(f"  YZ {sembol}: {type(e).__name__}"); return None

# ---------------- kisa liste ----------------
def kisa_liste(maks=40):
    ad = {}
    try:
        j = json.load(open("analiz.json", encoding="utf-8"))
        poz = [p["sembol"] for p in j.get("model_portfoy", {}).get("pozisyonlar", [])]
        sira = ["Çok güçlü aday", "Güçlü aday", "Kademeli alım bölgesi", "Takip et", "Bekle", "Tuzak şüphesi"]
        diger = [h["sembol"] for s in sira for h in j["hisseler"] if h["sinif"] == s]
        for h in j["hisseler"]: ad[h["sembol"]] = h["ad"]
        liste = list(dict.fromkeys(poz + diger))
    except Exception:
        yol = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hisseler.txt")
        liste = [s.strip().upper() for s in open(yol, encoding="utf-8") if s.strip() and not s.startswith("#")]
    return liste[:maks], ad

def main():
    semboller, adlar = kisa_liste(int(os.environ.get("HABER_MAKS", "220")))
    kap, kap_obj = None, None
    try:
        from kap_client import Kap
        kap_obj = Kap(timeout=30.0)
        kap = kap_obj.__enter__() if hasattr(kap_obj, "__enter__") else kap_obj
    except Exception as e:
        print("kap-client acilamadi, KAP atlandi:", type(e).__name__, str(e)[:200])
    web = os.environ.get("YZ_WEB") == "1"
    yz_maks = int(os.environ.get("YZ_MAKS", "25"))
    sonuc, yz_sayi = {}, 0
    for s in semboller:
        try:
            olaylar = kap_olaylar(kap, s) if kap else []
            haberler = haber_basliklari_ad(s, adlar.get(s, ""))
            for hb in haberler:
                kat = haber_kategorile(hb["baslik"])
                if kat:
                    olaylar.append({"tarih": hb["tarih"], "konu": hb["baslik"], "ozet": "", "url": hb["url"],
                                    "kategoriler": kat, "kaynak": "haber başlığı"})
            olaylar.sort(key=lambda x: x["tarih"], reverse=True)
        except Exception as e:
            print(f"  {s}: beklenmeyen hata {type(e).__name__}"); olaylar, haberler = [], []
        skor, kat = skorla(olaylar)
        if olaylar and all(o.get("kaynak") == "haber başlığı" for o in olaylar):
            skor = max(-3, min(3, skor))   # yalniz baslikla tespit edilen olaylar daha az guvenilir
        yz = None
        if (olaylar or haberler) and yz_sayi < yz_maks:
            yz = yz_arastir(s, adlar.get(s, s), olaylar, haberler, web)
            yz_sayi += 1 if yz else 0
        sonuc[s] = {"kap_skoru": skor, "kategoriler": kat, "olaylar": olaylar[:8], "haberler": haberler, "yz": yz}
    try:
        if kap_obj is not None:
            if hasattr(kap_obj, "__exit__"): kap_obj.__exit__(None, None, None)
            elif hasattr(kap_obj, "close"): kap_obj.close()
    except Exception as e:
        print("KAP kapatilirken hata (onemsiz):", type(e).__name__)
    cikti = {"guncelleme": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
             "kaynaklar": ("KAP (kap.org.tr)" if not KAP_KAPALI[0] else "KAP erişilemedi") + ", Google News başlıkları (başlıkla tespit edilen olaylar doğrulanmalı)" + (", Claude yorumu" if yz_sayi else ""),
             "yz_aktif": yz_sayi > 0, "hisseler": sonuc}
    json.dump(cikti, open("haber.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Tamam:", len(sonuc), "hisse, yz:", yz_sayi)

if __name__ == "__main__":
    main()
