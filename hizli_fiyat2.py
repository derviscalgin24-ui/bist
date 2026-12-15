#!/usr/bin/env python3
"""BIST PRO - hizli fiyat guncelleme.
Portfoy ve aday hisselerin guncel fiyatini (Yahoo, ~15 dk gecikmeli) cekip fiyat_hizli.json'a yazar.
Tam analiz (analiz.json) gunde 3 kez calisir; bu betik borsa acikken ~15 dakikada bir calisir."""
import json, os, sys, datetime as dt

def sembol_listesi(maks=150):
    j = json.load(open("analiz.json", encoding="utf-8"))
    secim = []
    mp = j.get("model_portfoy") or {}
    for p in mp.get("pozisyonlar", []): secim.append(p["sembol"])
    for a in (j.get("alt_portfoyler") or {}).values():
        for p in a.get("pozisyonlar", []): secim.append(p["sembol"])
    hs = sorted(j["hisseler"], key=lambda x: -x["puan"])
    for x in hs:
        sg = x.get("sinyal") or {}
        if not sg.get("devre_disi") and (sg.get("aksiyon", "").startswith(("AL", "İZLE", "TUT", "SAT")) or (x.get("ucuz") or {}).get("durum") == "UCUZ"):
            secim.append(x["sembol"])
    for x in hs:
        if not (x.get("sinyal") or {}).get("devre_disi"): secim.append(x["sembol"])
    return list(dict.fromkeys(secim))[:maks]

def piyasa_acik(simdi_utc):
    tr = simdi_utc + dt.timedelta(hours=3)
    return tr.weekday() < 5 and dt.time(10, 0) <= tr.time() <= dt.time(18, 10)

def main():
    import yfinance as yf
    syms = sembol_listesi(int(os.environ.get("HIZLI_MAKS", "150")))
    tick = [s + ".IS" for s in syms]
    g = yf.download(tick, period="5d", interval="5m", group_by="ticker", progress=False, threads=True, auto_adjust=False)
    d = yf.download(tick, period="10d", interval="1d", group_by="ticker", progress=False, threads=True, auto_adjust=False)
    out = {}
    for s in syms:
        t = s + ".IS"
        try:
            gi = g[t]["Close"].dropna(); di = d[t]["Close"].dropna()
            if not len(gi): continue
            son, zaman = float(gi.iloc[-1]), gi.index[-1]
            gun = zaman.date()
            onceki = [float(v) for ix, v in di.items() if ix.date() < gun]
            if not onceki: continue
            z = zaman.tz_convert("UTC") if zaman.tzinfo else zaman.tz_localize("UTC")
            out[s] = {"f": round(son, 2), "t": z.strftime("%Y-%m-%dT%H:%M:%SZ"), "onceki": round(onceki[-1], 2), "deg": round(son / onceki[-1] - 1, 4)}
        except Exception:
            continue
    # gun ici (5 dakikalik) mumlar: portfoy ve en onemli adaylar icin
    gunici = {}
    for s_ in syms[:int(os.environ.get("GUNICI_MAKS", "60"))]:
        try:
            gi = g[s_ + ".IS"][["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"]).tail(90)
            if len(gi) < 5: continue
            z = gi.index.tz_convert("UTC") if gi.index.tz is not None else gi.index.tz_localize("UTC")
            gunici[s_] = {"t": [x.strftime("%Y-%m-%dT%H:%M") for x in z], "o": [round(float(v), 2) for v in gi["Open"]], "h": [round(float(v), 2) for v in gi["High"]],
                          "l": [round(float(v), 2) for v in gi["Low"]], "c": [round(float(v), 2) for v in gi["Close"]], "v": [int(v) for v in gi["Volume"].fillna(0)]}
        except Exception:
            continue
    if len(out) < max(5, len(syms) // 2):
        print("Yeterli fiyat alinamadi (%d/%d): dosya guncellenmedi" % (len(out), len(syms))); return
    simdi = dt.datetime.now(dt.timezone.utc)
    json.dump({"guncelleme": simdi.strftime("%Y-%m-%dT%H:%M:%SZ"), "piyasa_acik": piyasa_acik(simdi), "adet": len(out), "fiyatlar": out, "gunici": gunici},
              open("fiyat_hizli.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("Tamam:", len(out), "hisse")

if __name__ == "__main__":
    main()
