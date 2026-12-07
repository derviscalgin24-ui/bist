import subprocess, sys, json, os, re, math, datetime, time
from concurrent.futures import ThreadPoolExecutor
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "borsapy"], capture_output=True)
import borsapy as bp

ISCI = 4
BUGUN = datetime.date.today().isoformat()

def sayi(x):
    try:
        x = float(x)
        return x if x == x and abs(x) != float("inf") else None
    except Exception:
        return None

def iso(x):
    try:
        g, a, y = str(x).strip().split(".")
        return f"{y}-{a.zfill(2)}-{g.zfill(2)}"
    except Exception:
        return None

def norm(x):
    return re.sub(r"\s+", " ", str(x)).strip().lower()

def satir(df, ad, c):
    try:
        cols = [str(x) for x in df.columns]
        if str(c) not in cols:
            return None
        j = cols.index(str(c))
        for k, idx in enumerate(df.index):
            if norm(idx) == norm(ad):
                return sayi(df.iloc[k].iloc[j])
    except Exception:
        pass
    return None

def guv(f, deneme=2):
    for d in range(deneme):
        try:
            return f()
        except Exception:
            time.sleep(1.0 * (d + 1))
    return None

def zengin(sk):
    t = bp.Ticker(sk["symbol"])
    out = {}
    h = guv(lambda: t.analyst_price_targets)
    o = guv(lambda: t.recommendations_summary)
    r = guv(lambda: t.recommendations)
    a = {}
    if isinstance(h, dict) and any(sayi(h.get(x)) for x in ("mean", "median", "low", "high")):
        a["hedef"] = {x: sayi(h.get(x)) for x in ("low", "high", "mean", "median", "numberOfAnalysts")}
    anahtar = ("strongBuy", "buy", "hold", "sell", "strongSell")
    if isinstance(o, dict) and sum(int(o.get(x) or 0) for x in anahtar) > 0:
        a["oneri"] = {x: int(o.get(x) or 0) for x in anahtar}
    if isinstance(r, dict) and r.get("recommendation"):
        a["tavsiye"] = {"oneri": r.get("recommendation"), "hedef": sayi(r.get("target_price")),
                        "potansiyel": sayi(r.get("upside_potential"))}
    if a:
        out["analist"] = a
    e = guv(lambda: t.etf_holders)
    try:
        if e is not None and len(e):
            out["fon"] = {"adet": int(len(e)), "ilk": [str(x) for x in list(e["name"])[:3]]}
    except Exception:
        pass
    m = guv(lambda: t.major_holders)
    try:
        if m is not None and len(m):
            out["ortaklar"] = [[str(i), sayi(v)] for i, v in m.iloc[:, 0].items()][:6]
    except Exception:
        pass
    cal = guv(lambda: t.calendar)
    try:
        sat = []
        for _, rw in cal.iterrows():
            if str(rw.get("Subject", "")).strip() == "Finansal Rapor":
                d = iso(rw.get("EndDate"))
                if d:
                    sat.append((d, (str(rw.get("Period", "")) + " " + str(rw.get("Year", ""))).strip()))
        gel = sorted(x for x in sat if x[0] >= BUGUN)
        if gel:
            out["earn"] = {"next": gel[0][0], "donem": gel[0][1]}
    except Exception:
        pass
    qi = guv(lambda: t.quarterly_income_stmt)
    qb = guv(lambda: t.quarterly_balance_sheet)
    try:
        cols = [str(c) for c in qi.columns]
        son = cols[0]

        def bul(ad, c):
            for df in (qi, qb):
                if df is not None:
                    v = satir(df, ad, c)
                    if v is not None:
                        return v
            return None

        olcek = 1
        eq_q, eq_s = bul("Özkaynaklar", son), sk.get("equity")
        if eq_q and eq_s and eq_q > 0 and eq_s > 0:
            oran = eq_s / eq_q
            olcek = min([1, 1e3, 1e6], key=lambda x: abs(math.log10(oran) - math.log10(x)))

        def paket(c):
            ni = bul("Ana Ortaklık Payları", c)
            if ni is None:
                ni = bul("DÖNEM KARI (ZARARI)", c)
            rv = bul("Satış Gelirleri", c)
            return {"d": c, "rev": rv * olcek if rv is not None else None,
                    "ni": ni * olcek if ni is not None else None}

        q = {"son": paket(son)}
        mm = re.match(r"(\d{4})(Q\d)", son)
        if mm:
            onc = f"{int(mm.group(1)) - 1}{mm.group(2)}"
            if onc in cols:
                q["onceki"] = paket(onc)
        out["ceyrek"] = q
    except Exception:
        pass
    return sk["symbol"], out

veri = json.load(open("bist.json", encoding="utf-8"))
try:
    ham = subprocess.run(["git", "show", "HEAD:bist.json"], capture_output=True, text=True).stdout
    onceki = {s["symbol"]: s for s in json.loads(ham)["stocks"]}
except Exception:
    onceki = {}

sonuc = {}
with ThreadPoolExecutor(max_workers=ISCI) as ex:
    for n, (sym, out) in enumerate(ex.map(lambda s: zengin(s), veri["stocks"]), 1):
        sonuc[sym] = out
        if n % 50 == 0:
            print(n, "/", len(veri["stocks"]))

for s in veri["stocks"]:
    s.update(sonuc.get(s["symbol"], {}))
    q = s.get("ceyrek")
    if q:
        pq = (onceki.get(s["symbol"]) or {}).get("ceyrek") or {}
        etiket = q["son"]["d"]
        eski = (pq.get("son") or {}).get("d")
        if eski == etiket:
            q["yeni"] = pq.get("yeni")
        elif eski:
            q["yeni"] = BUGUN
        else:
            q["yeni"] = None

open("bist.json", "w", encoding="utf-8").write(json.dumps(veri, ensure_ascii=False, separators=(",", ":")))
print("Ek veri: analist", sum(1 for s in veri["stocks"] if s.get("analist")),
      "| fon", sum(1 for s in veri["stocks"] if s.get("fon")),
      "| ceyrek", sum(1 for s in veri["stocks"] if s.get("ceyrek")),
      "| takvim", sum(1 for s in veri["stocks"] if s.get("earn")))
