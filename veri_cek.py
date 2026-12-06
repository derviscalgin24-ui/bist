
import subprocess, sys, os, json, math, re, statistics, datetime, html, time
from concurrent.futures import ThreadPoolExecutor
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "borsapy"], capture_output=True)
import borsapy as bp

ISCI = 4       # Ayni anda kac hisse cekilsin (cok 429 hatasi alirsan 2 yap)
DETAY = True   # Bilanco, borc ve F-skoru icin True. Hizli calistirmak icin False
YEDEK = """AKBNK ARCLK ASELS BIMAS EKGYO ENKAI EREGL FROTO GARAN GUBRF HALKB HEKTS ISCTR KCHOL
KONTR KRDMD ODAS OYAKC PGSUS PETKM SAHOL SASA SISE TAVHL TCELL THYAO TOASO TUPRS VAKBN YKBNK
TTKOM MGROS DOHOL AEFES ALARK ENJSA ULKER DUNYH BIZIM""".split()
EKSTRA = []    # Elle sembol eklemek istersen: ["ASTOR", "KCAER"]
EK = True      # Temettu ve bilanco tarihi icin True (biraz yavaslatir). Hizli mod: False

def sayi(x):
    try:
        x = float(x)
        return x if x == x and abs(x) != float("inf") else None
    except Exception:
        return None

def norm(x):
    return re.sub(r"\s+", " ", str(x)).strip().lower()

def satirlar(df, ad):
    hedef = norm(ad)
    return [df.iloc[k] for k, idx in enumerate(df.index) if norm(idx) == hedef]

def deger(df, ad, j=0, n=0):
    try:
        s = satirlar(df, ad)
        return sayi(s[n].iloc[j]) if len(s) > n else None
    except Exception:
        return None

def toplam(df, ad, j=0):
    try:
        v = [sayi(x.iloc[j]) for x in satirlar(df, ad)]
        v = [x for x in v if x is not None]
        return sum(v) if v else None
    except Exception:
        return None

def dy(df, ad, y, n=0):
    try:
        cols = [str(c) for c in df.columns]
        return deger(df, ad, cols.index(str(y)), n) if str(y) in cols else None
    except Exception:
        return None

def fskor(bs, inc, cf):
    d = deger
    ni = [d(inc, "DÖNEM KARI (ZARARI)", j) for j in (0, 1)]
    cfo = [d(cf, "İşletme Faaliyetlerinden Kaynaklanan Net Nakit", j) for j in (0, 1)]
    ta = [d(bs, "TOPLAM VARLIKLAR", j) for j in (0, 1)]
    ca = [d(bs, "Dönen Varlıklar", j) for j in (0, 1)]
    cl = [d(bs, "Kısa Vadeli Yükümlülükler", j) for j in (0, 1)]
    borc = [toplam(bs, "Finansal Borçlar", j) or 0.0 for j in (0, 1)]
    gp = [d(inc, "BRÜT KAR (ZARAR)", j) for j in (0, 1)]
    rev = [d(inc, "Satış Gelirleri", j) for j in (0, 1)]
    sa = d(cf, "Sermaye Artırımı", 0) or 0.0
    c = [None] * 9
    roa = [ni[j] / ta[j] if ni[j] is not None and ta[j] else None for j in (0, 1)]
    lev = [borc[j] / ta[j] if ta[j] else None for j in (0, 1)]
    cr = [ca[j] / cl[j] if ca[j] is not None and cl[j] else None for j in (0, 1)]
    gm = [gp[j] / rev[j] if gp[j] is not None and rev[j] else None for j in (0, 1)]
    at = [rev[j] / ta[j] if rev[j] is not None and ta[j] else None for j in (0, 1)]
    if ni[0] is not None: c[0] = int(ni[0] > 0)
    if cfo[0] is not None: c[1] = int(cfo[0] > 0)
    if None not in roa: c[2] = int(roa[0] > roa[1])
    if cfo[0] is not None and ni[0] is not None: c[3] = int(cfo[0] > ni[0])
    if None not in lev: c[4] = int(lev[0] < lev[1])
    if None not in cr: c[5] = int(cr[0] > cr[1])
    if cfo[0] is not None: c[6] = int(sa <= 0)
    if None not in gm: c[7] = int(gm[0] > gm[1])
    if None not in at: c[8] = int(at[0] > at[1])
    n = sum(x is not None for x in c)
    if n < 6:
        return None
    return sum(x for x in c if x), n, c

def detay_ekle(k, bs, inc, cf, mc, pb):
    eq = deger(bs, "Özkaynaklar", 0)
    olcek = 1
    if eq and eq > 0 and mc and pb and pb > 0:
        r = (mc / pb) / eq
        if r > 0:
            olcek = min([1, 1e3, 1e6], key=lambda x: abs(math.log10(r) - math.log10(x)))
    s = lambda v: v * olcek if v is not None else None
    k["equity"] = s(eq) or k.get("equity")
    k["assets"] = s(deger(bs, "TOPLAM VARLIKLAR", 0))
    borc = toplam(bs, "Finansal Borçlar", 0)
    k["debt"] = s(borc) if borc is not None else (0.0 if k["assets"] else None)
    nakit, fy = deger(bs, "Nakit ve Nakit Benzerleri", 0), deger(bs, "Finansal Yatırımlar", 0)
    cash = sum(x for x in (nakit, fy) if x is not None) if (nakit is not None or fy is not None) else None
    if k["debt"] is not None and cash is not None:
        k["netDebt"] = k["debt"] - s(cash)
    k["currentAssets"] = s(deger(bs, "Dönen Varlıklar", 0))
    k["currentLiabilities"] = s(deger(bs, "Kısa Vadeli Yükümlülükler", 0))
    ebit, amort = deger(inc, "FAALİYET KARI (ZARARI)", 0), deger(cf, "Amortisman & İtfa Payları", 0)
    k["ebit"] = s(ebit)
    k["ebitda"] = s(ebit + amort) if ebit is not None and amort is not None else s(ebit)
    fg = deger(cf, "Finansman Giderleri", 0)
    if fg is None:
        fg = deger(inc, "(Esas Faaliyet Dışı) Finansal Giderler (-)", 0)
    k["interestExpense"] = abs(s(fg)) if fg is not None else None
    ni = deger(inc, "Ana Ortaklık Payları", 0)
    if ni is None:
        ni = deger(inc, "DÖNEM KARI (ZARARI)", 0)
    if ni is not None:
        k["netIncome"] = s(ni)
    k["opCF"] = s(deger(cf, "İşletme Faaliyetlerinden Kaynaklanan Net Nakit", 0))
    k["fcf"] = s(deger(cf, "Serbest Nakit Akım", 0))
    k["period"] = str(bs.columns[0]) + " yıllık bilanço (KAP)"
    k["_olcek"] = olcek
    yillar = [str(c) for c in list(bs.columns)[:4]]

    def ni_y(y):
        v = dy(inc, "Ana Ortaklık Payları", y)
        return v if v is not None else dy(inc, "DÖNEM KARI (ZARARI)", y)

    def eb_y(y):
        e, a = dy(inc, "FAALİYET KARI (ZARARI)", y), dy(cf, "Amortisman & İtfa Payları", y)
        return e + a if e is not None and a is not None else e

    k["fin"] = {"y": yillar,
                "rev": [s(dy(inc, "Satış Gelirleri", y)) for y in yillar],
                "gp": [s(dy(inc, "BRÜT KAR (ZARAR)", y)) for y in yillar],
                "ebitda": [s(eb_y(y)) for y in yillar],
                "ni": [s(ni_y(y)) for y in yillar],
                "opCF": [s(dy(cf, "İşletme Faaliyetlerinden Kaynaklanan Net Nakit", y)) for y in yillar],
                "equity": [s(dy(bs, "Özkaynaklar", y)) for y in yillar],
                "assets": [s(dy(bs, "TOPLAM VARLIKLAR", y)) for y in yillar]}
    fs = fskor(bs, inc, cf)
    if fs:
        k["fscore"], k["fn"], k["fcrit"] = fs

def ek_bilgi(k, t):
    try:
        d = t.dividends
        if hasattr(d, "columns"):
            d = d.iloc[:, 0]
        d = d.dropna()
        oge = sorted(((str(i)[:10], float(v)) for i, v in d.items()), key=lambda x: x[0])
        k["div"] = [[a, round(b, 4)] for a, b in oge[-3:][::-1]]
    except Exception:
        pass
    try:
        e = t.earnings_dates
        bugun = datetime.date.today().isoformat()
        gun = sorted({str(i)[:10] for i in e.index if re.match(r"\d{4}-\d{2}-\d{2}", str(i)[:10])})
        gecmis = [x for x in gun if x <= bugun]
        gelecek = [x for x in gun if x > bugun]
        k["earn"] = {"last": gecmis[-1] if gecmis else None, "next": gelecek[0] if gelecek else None}
    except Exception:
        pass

def endeks_bilgi(kod):
    try:
        c = bp.Index(kod).history(period="5g")["Close"].dropna()
        return {"son": round(float(c.iloc[-1]), 2), "degisim": round((float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100, 2)}
    except Exception:
        return None

def piyasa_bilgi():
    cikti = {}

    def oku(nesne):
        c = nesne.current
        if hasattr(c, "to_dict"):
            c = c.to_dict()
        son, dg = None, None
        if isinstance(c, dict):
            for a in ("last", "price", "current", "value", "close", "selling", "sell"):
                if sayi(c.get(a)) is not None:
                    son = sayi(c.get(a))
                    break
            for a in ("change_percent", "change_pct", "changePercent", "change_rate"):
                if sayi(c.get(a)) is not None:
                    dg = sayi(c.get(a))
                    break
        else:
            son = sayi(c)
        if dg is None:
            try:
                k = nesne.history(period="5g")["Close"].dropna()
                dg = round((float(k.iloc[-1]) / float(k.iloc[-2]) - 1) * 100, 2)
            except Exception:
                dg = None
        return son, dg

    for ad, yap in (("gram", lambda: bp.FX("gram-altin")), ("ceyrek", lambda: bp.FX("ceyrek-altin")),
                    ("btc", lambda: bp.Crypto("BTCTRY")), ("eth", lambda: bp.Crypto("ETHTRY"))):
        try:
            son, dg = oku(yap())
            if son:
                cikti[ad] = {"son": round(son, 2), "degisim": dg}
        except Exception as e:
            print(ad, "alinamadi:", str(e)[:100])
    return cikti

def endeksler():
    return {k: v for k, v in ((k, endeks_bilgi(k)) for k in ("XU100", "XU030")) if v}

def zaman_tr():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M")

def semboller():
    for kod in ("XUTUM", "XU100"):
        try:
            liste = list(bp.Index(kod).component_symbols)
            if len(liste) > 50:
                print(kod, "endeksinden", len(liste), "sembol alindi")
                return liste
        except Exception as e:
            print(kod, "alinamadi:", str(e)[:150])
    print("Yedek liste kullaniliyor.")
    return YEDEK

MOD = sys.argv[1] if len(sys.argv) > 1 else "tam"
if MOD == "fiyat" and os.path.exists("bist.json"):
    kayit = json.load(open("bist.json", encoding="utf-8"))
    liste = [s["symbol"] for s in kayit["stocks"]]

    def hizli(kod):
        for deneme in range(2):
            try:
                fi = bp.Ticker(kod).fast_info
                p = sayi(fi["last_price"])
                try:
                    o = sayi(fi["previous_close"])
                except Exception:
                    o = None
                try:
                    v = sayi(fi["volume"])
                except Exception:
                    v = None
                if p:
                    return kod, [round(p, 2), round((p / o - 1) * 100, 2) if o else None, v]
            except Exception:
                time.sleep(1.5)
        return kod, None

    cikti = {}
    with ThreadPoolExecutor(max_workers=ISCI) as ex:
        for kod, v in ex.map(hizli, liste):
            if v:
                cikti[kod] = v
    json.dump({"zaman": zaman_tr(), "f": cikti, "hata": len(liste) - len(cikti), "piyasa": piyasa_bilgi(), "endeks": endeksler()},
              open("fiyat.json", "w", encoding="utf-8"), ensure_ascii=False)
    print("Fiyat guncellendi:", len(cikti), "/", len(liste))
    sys.exit(0)

SEMBOLLER = list(dict.fromkeys(semboller() + EKSTRA))
UYE = {}
for ad, ekod in (("BIST 30", "XU030"), ("BIST 50", "XU050"), ("BIST 100", "XU100")):
    try:
        UYE[ad] = set(bp.Index(ekod).component_symbols)
    except Exception as e:
        UYE[ad] = set()
        print(ad, "uyeleri alinamadi:", str(e)[:100])
print("Endeks uyeleri:", {a: len(u) for a, u in UYE.items()})
print(len(SEMBOLLER), "sembol taranacak, ekrani kapatma.")

def isle(kod):
    try:
        t = bp.Ticker(kod)
        fi = t.fast_info

        def g(a):
            try:
                return sayi(fi[a])
            except Exception:
                return None

        h = None
        for per in ("1y", "3ay"):
            try:
                h = t.history(period=per)
                if h is not None and len(h) >= 30:
                    break
            except Exception:
                h = None
        if h is None or len(h) < 30:
            return ("atlandi", kod, "gecmis veri yok")
        h = h.dropna(subset=["Close", "Open", "High", "Low"])
        fiyat = g("last_price") or float(h["Close"].iloc[-1])
        onceki = g("previous_close") or float(h["Close"].iloc[-2])
        pe, pb, mc, shares = g("pe_ratio"), g("pb_ratio"), g("market_cap"), g("shares")
        i = {}
        for deneme in range(3):
            try:
                i = t.info or {}
                if i.get("longName") or i.get("sector"):
                    break
            except Exception:
                i = {}
            time.sleep(1.5 * (deneme + 1))
        pe = sayi(i.get("trailingPE")) or pe
        pb = sayi(i.get("priceToBook")) or pb
        k = {
            "symbol": kod, "name": i.get("longName") or i.get("shortName") or kod,
            "sector": i.get("sector"),
            "indices": ["BIST Tüm"] + [a for a, u in UYE.items() if kod in u], "market": None,
            "price": round(fiyat, 2), "changePct": round((fiyat / onceki - 1) * 100, 2) if onceki else None,
            "volume": g("volume"),
            "eps": (fiyat / pe) if pe and pe > 0 else None,
            "bvps": (fiyat / pb) if pb and pb > 0 else None,
            "shares": shares,
            "equity": (mc / pb) if mc and pb and pb > 0 else None,
            "netIncome": (mc / pe) if mc and pe and pe != 0 else None,
            "dividendRate": sayi(i.get("dividendRate")),
            "period": "TradingView özeti",
            "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "source": "borsapy / TradingView (~15 dk gecikmeli), bilanço: KAP",
            "ohlcv": [[str(d)[:10], round(float(r["Open"]), 2), round(float(r["High"]), 2),
                       round(float(r["Low"]), 2), round(float(r["Close"]), 2),
                       int(r["Volume"]) if r["Volume"] == r["Volume"] else 0]
                      for d, r in h.tail(130).iterrows()],
            "_pe": pe, "_pb": pb, "_mc": mc,
        }
        if DETAY:
            for deneme in range(3):
                try:
                    detay_ekle(k, t.balance_sheet, t.income_stmt, t.cashflow, mc, pb)
                    k.pop("_detay_hata", None)
                    break
                except Exception as e:
                    k["_detay_hata"] = str(e)[:80]
                    time.sleep(1.5 * (deneme + 1))
        if EK:
            ek_bilgi(k, t)
        return k
    except Exception as e:
        return ("hata", kod, str(e)[:80])

CK = "ckpt2.json"
hisseler, sorunlar = [], []
if os.path.exists(CK):
    try:
        hisseler = json.load(open(CK, encoding="utf-8"))
        print("Kaldigi yerden devam ediliyor:", len(hisseler), "hisse onceden hazirdi")
    except Exception:
        hisseler = []
bitti = {s["symbol"] for s in hisseler}
kalan = [k for k in SEMBOLLER if k not in bitti]
print(len(kalan), "hisse cekilecek.")
with ThreadPoolExecutor(max_workers=ISCI) as ex:
    for n, sonuc in enumerate(ex.map(isle, kalan), 1):
        if isinstance(sonuc, tuple):
            sorunlar.append(sonuc)
        else:
            hisseler.append(sonuc)
        if n % 20 == 0:
            print(n, "/", len(kalan), "- toplam hazir:", len(hisseler))
            json.dump(hisseler, open(CK, "w", encoding="utf-8"), ensure_ascii=False)
json.dump(hisseler, open(CK, "w", encoding="utf-8"), ensure_ascii=False)

for s in hisseler:
    nd = s.get("netDebt")
    if s.get("_mc") and nd is not None and s.get("ebitda") and s["ebitda"] > 0 and s["_mc"] + nd > 0:
        s["_ev"] = (s["_mc"] + nd) / s["ebitda"]

def medyan(sektor, anahtar):
    v = [s[anahtar] for s in hisseler if s["sector"] == sektor and s.get(anahtar) and s[anahtar] > 0]
    return round(statistics.median(v), 2) if len(v) >= 2 else None

cars = [(medyan(s["sector"], "_pe"), medyan(s["sector"], "_pb"), medyan(s["sector"], "_ev")) for s in hisseler]
for s, (pe, pb, ev) in zip(hisseler, cars):
    s["sectorPE"], s["sectorPB"], s["sectorEVEBITDA"] = pe, pb, ev

detay_hata = sum(1 for s in hisseler if "_detay_hata" in s)
olcekler = {}
for s in hisseler:
    olcekler[s.get("_olcek")] = olcekler.get(s.get("_olcek"), 0) + 1
for s in hisseler:
    for k in ("_pe", "_pb", "_ev", "_mc", "_olcek", "_detay_hata"):
        s.pop(k, None)

veri = {"meta": {"source": "borsapy / TradingView (~15 dk gecikmeli), bilanço: KAP",
                 "asOf": datetime.date.today().isoformat(), "zaman": zaman_tr()}, "stocks": hisseler}
veri["meta"]["endeks"] = endeksler()
veri["meta"]["piyasa"] = piyasa_bilgi()
m = json.dumps(veri, ensure_ascii=False, separators=(",", ":"))
open("bist.json", "w", encoding="utf-8").write(m)
fsn = sum(1 for s in hisseler if "fscore" in s)
dn = [s for s in hisseler if s["symbol"] == "DUNYH"]
print(f"{len(hisseler)} hisse hazir, boyut {len(m)/1e6:.1f} MB, sorunlu {len(sorunlar)}, F-skoru hesaplanan {fsn}, bilanço hatasi {detay_hata}.")
print("Olcek dagilimi:", olcekler, "| DUNYH fiyat:", dn[0]["price"] if dn else "yok")
print("Endeks:", veri["meta"]["endeks"], "| temettu verisi olan:", sum(1 for s in hisseler if s.get("div")),
      "| bilanco tarihi olan:", sum(1 for s in hisseler if s.get("earn")),
      "| BIST100 uyesi:", sum(1 for s in hisseler if "BIST 100" in s["indices"]))
if sorunlar:
    print("Ornek sorunlar:", sorunlar[:3])
