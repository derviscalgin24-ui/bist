import subprocess, sys, json, os, time, datetime
from concurrent.futures import ThreadPoolExecutor
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "borsapy"], capture_output=True)
import borsapy as bp

ISCI = 6

def sayi(x):
    try:
        x = float(x)
        return x if x == x and abs(x) != float("inf") else None
    except Exception:
        return None

def zaman_tr():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M")

def endeks_bilgi(kod):
    try:
        c = bp.Index(kod).history(period="5g")["Close"].dropna()
        return {"son": round(float(c.iloc[-1]), 2), "degisim": round((float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100, 2)}
    except Exception:
        return None

def bul(cols, adaylar):
    kucuk = {str(c).lower(): c for c in cols}
    for a in adaylar:
        if a in kucuk:
            return kucuk[a]
    return None

def toplu_fiyat():
    for evren in ("XUTUM", "XU100"):
        try:
            df = bp.scan(evren, "price > 0")
            if df is None or len(df) < 50:
                continue
            cs = bul(df.columns, ["symbol", "ticker", "code"])
            cp = bul(df.columns, ["price", "close", "last"])
            cc = bul(df.columns, ["change_percent", "change_pct", "change"])
            cv = bul(df.columns, ["volume"])
            if cs is None or cp is None:
                continue
            out = {}
            for _, r in df.iterrows():
                p = sayi(r[cp])
                if p:
                    sym = str(r[cs]).split(":")[-1]
                    d = sayi(r[cc]) if cc is not None else None
                    out[sym] = [round(p, 2), round(d, 2) if d is not None else None,
                                sayi(r[cv]) if cv is not None else None]
            if len(out) >= 50:
                print("Toplu fiyat alindi:", evren, len(out))
                return out
        except Exception as e:
            print(evren, "tarama hatasi:", str(e)[:120])
    return None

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

def oku_cur(nesne):
    c = nesne.current
    if hasattr(c, "to_dict"):
        c = c.to_dict()
    if isinstance(c, dict):
        for a in ("last", "price", "current", "value", "close", "selling", "sell"):
            if sayi(c.get(a)) is not None:
                return sayi(c.get(a))
        return None
    return sayi(c)

def degisim(nesne):
    try:
        k = nesne.history(period="5g")["Close"].dropna()
        return round((float(k.iloc[-1]) / float(k.iloc[-2]) - 1) * 100, 2)
    except Exception:
        return None

def piyasa_bilgi():
    cikti = {}
    try:
        xau, usd = bp.FX("XAU"), bp.FX("USD")
        ons, kur = oku_cur(xau), oku_cur(usd)
        if ons and kur:
            gram = ons * kur / 31.1035
            dg = degisim(xau)
            oran = 1.6065
            try:
                rg, rc = oku_cur(bp.FX("gram-altin")), oku_cur(bp.FX("ceyrek-altin"))
                if rg and rc:
                    oran = rc / rg
            except Exception:
                pass
            cikti["gram"] = {"son": round(gram, 2), "degisim": dg}
            cikti["ceyrek"] = {"son": round(gram * oran, 2), "degisim": dg}
    except Exception as e:
        print("altin hesaplanamadi:", str(e)[:100])
    for ad, kod in (("gram", "gram-altin"), ("ceyrek", "ceyrek-altin")):
        if ad not in cikti:
            try:
                n = bp.FX(kod)
                s = oku_cur(n)
                if s:
                    cikti[ad] = {"son": round(s, 2), "degisim": degisim(n)}
            except Exception as e:
                print(ad, "alinamadi:", str(e)[:100])
    for ad, kod in (("btc", "BTCTRY"), ("eth", "ETHTRY")):
        try:
            n = bp.Crypto(kod)
            s = oku_cur(n)
            if s:
                cikti[ad] = {"son": round(s, 2), "degisim": degisim(n)}
        except Exception as e:
            print(ad, "alinamadi:", str(e)[:100])
    return cikti

kayit = json.load(open("bist.json", encoding="utf-8"))
hepsi = [s["symbol"] for s in kayit["stocks"]]
kume = set(hepsi)
eski = json.load(open("fiyat.json", encoding="utf-8")) if os.path.exists("fiyat.json") else {}
f = eski.get("f", {})

toplu = toplu_fiyat()
if toplu:
    for k, v in toplu.items():
        if k in kume:
            f[k] = v
    yeni = sum(1 for k in hepsi if k in toplu)
    secilen = hepsi
else:
    yuz = [s["symbol"] for s in kayit["stocks"] if "BIST 100" in (s.get("indices") or [])]
    diger = [x for x in hepsi if x not in set(yuz)]
    secilen = yuz + diger[int(time.time() // 900) % 5::5]
    yeni = 0
    with ThreadPoolExecutor(max_workers=ISCI) as ex:
        for kod, v in ex.map(hizli, secilen):
            if v:
                f[kod] = v
                yeni += 1

eks = {k: v for k, v in ((k, endeks_bilgi(k)) for k in ("XU100", "XU030")) if v}
pz = piyasa_bilgi()
eski["f"] = f
eski["zaman"] = zaman_tr()
eski["hata"] = len(secilen) - yeni
eski["yontem"] = "toplu" if toplu else "tek tek"
if eks:
    eski["endeks"] = {**eski.get("endeks", {}), **eks}
if pz:
    eski["piyasa"] = {**eski.get("piyasa", {}), **pz}
json.dump(eski, open("fiyat.json", "w", encoding="utf-8"), ensure_ascii=False)
print("Fiyat guncellendi:", yeni, "/", len(secilen), "| yontem:", eski["yontem"], "| piyasa:", list(pz))
