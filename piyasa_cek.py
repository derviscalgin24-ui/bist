import subprocess, sys, json, os, datetime
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "borsapy"], capture_output=True)
import borsapy as bp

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

if os.path.exists("fiyat.json"):
    f = json.load(open("fiyat.json", encoding="utf-8"))
else:
    f = {"f": {}}
yeni = piyasa_bilgi()
if yeni:
    f["piyasa"] = {**f.get("piyasa", {}), **yeni}
eks = {k: v for k, v in ((k, endeks_bilgi(k)) for k in ("XU100", "XU030")) if v}
if eks:
    f["endeks"] = {**f.get("endeks", {}), **eks}
f["zaman"] = zaman_tr()
json.dump(f, open("fiyat.json", "w", encoding="utf-8"), ensure_ascii=False)
print("Piyasa guncellendi:", list(yeni), list(eks))
