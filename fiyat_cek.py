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

kayit = json.load(open("bist.json", encoding="utf-8"))
hepsi = [s["symbol"] for s in kayit["stocks"]]
yuz = [s["symbol"] for s in kayit["stocks"] if "BIST 100" in (s.get("indices") or [])]
yuzk = set(yuz)
diger = [x for x in hepsi if x not in yuzk]
dilim = int(time.time() // 900) % 5
secilen = yuz + diger[dilim::5]

eski = json.load(open("fiyat.json", encoding="utf-8")) if os.path.exists("fiyat.json") else {}
f = eski.get("f", {})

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

yeni = 0
with ThreadPoolExecutor(max_workers=ISCI) as ex:
    for kod, v in ex.map(hizli, secilen):
        if v:
            f[kod] = v
            yeni += 1

eks = {k: v for k, v in ((k, endeks_bilgi(k)) for k in ("XU100", "XU030")) if v}
eski["f"] = f
eski["zaman"] = zaman_tr()
eski["hata"] = len(secilen) - yeni
if eks:
    eski["endeks"] = {**eski.get("endeks", {}), **eks}
json.dump(eski, open("fiyat.json", "w", encoding="utf-8"), ensure_ascii=False)
print("Fiyat guncellendi:", yeni, "/", len(secilen), "| toplam kayit:", len(f))
