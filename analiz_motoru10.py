#!/usr/bin/env python3
"""AKILLI BIST SISTEM PRO - analiz motoru.
5 motor: 1 Kalite, 2 Adil Deger, 3 Zamanlama, 4 Risk, 5 Para Akisi.
Cikti: analiz.json  (analiz.html bunu okur)
Veri: Yahoo Finance (BIST ~15 dk gecikmeli, ucretsiz). Eksik veri yuksek puana donusmez."""
import json, os, sys, re, time, urllib.request, datetime as dt
import numpy as np
import pandas as pd

# ---------------- gostergeler ----------------
def ema(c, n): return c.ewm(span=n, adjust=False).mean()

def rsi(c, n=14):
    d = c.diff()
    g = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    return 100 - 100 / (1 + g / l.replace(0, np.nan))

def atr(h, l, c, n=14):
    tr = pd.concat([h-l, (h-c.shift()).abs(), (l-c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/n, adjust=False).mean()

def adx(h, l, c, n=14):
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=c.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=c.index)
    a = atr(h, l, c, n)
    pdi = 100 * pdm.ewm(alpha=1/n, adjust=False).mean() / a
    mdi = 100 * mdm.ewm(alpha=1/n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1/n, adjust=False).mean(), pdi, mdi

# ---------------- yardimcilar ----------------
def num(x):
    try:
        x = float(x)
        return x if np.isfinite(x) else None
    except Exception:
        return None

def lin(x, lo, hi):
    """x lo'da 0, hi'da 1 (lo>hi ise ters). None -> None"""
    if x is None: return None
    v = (x - lo) / (hi - lo)
    return float(min(1, max(0, v)))

def wscore(items):
    """items: [(agirlik, 0..1 veya None)] -> (puan 0-100, kapsama 0-1)"""
    tot = sum(w for w, _ in items)
    ok = [(w, v) for w, v in items if v is not None]
    if not ok: return None, 0.0
    got = sum(w for w, _ in ok)
    return 100 * sum(w * v for w, v in ok) / got, got / tot

USDTRY = [None]

def kur_al():
    try:
        import yfinance as yf
        h = yf.Ticker("USDTRY=X").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if len(h) else None
    except Exception:
        return None

# ---------------- veri ----------------
def veri_al(sembol):
    import yfinance as yf
    t = yf.Ticker(sembol + ".IS")
    df = None
    for deneme in range(3):
        try:
            df = t.history(period="5y", interval="1d", auto_adjust=True)
            if df is not None and len(df): break
        except Exception:
            pass
        time.sleep(1.5 * (deneme + 1))
    try: info = t.info or {}
    except Exception: info = {}
    return df, info, temel_tablo(t, info)

def _satir(tablo, adlar):
    for a in adlar:
        if tablo is not None and a in tablo.index:
            return tablo.loc[a]
    return None

def temel_tablo(t, info):
    """Ozkaynak ve son 12 ay net kari finansal tablodan al (hazir oranlara guvenme)."""
    try:
        bs, inc = t.quarterly_balance_sheet, t.quarterly_income_stmt
        eq = _satir(bs, ["Stockholders Equity", "Common Stock Equity"])
        ni = _satir(inc, ["Net Income Common Stockholders", "Net Income"])
        ozk = num(eq.dropna().iloc[0]) if eq is not None and len(eq.dropna()) else None
        kar = None
        if ni is not None and len(ni.dropna()) >= 4:
            kar = num(ni.dropna().iloc[:4].sum())
        return {"ozkaynak": ozk, "ttm_kar": kar, "fin_para": info.get("financialCurrency")}
    except Exception:
        return None

def oran_duzelt(m, info, fin):
    """TL bazinda oranlari yeniden hesapla; tutarsizsa NONE yap ve uyari ver."""
    uy = []
    yf_pe, yf_pb = m["pe"], m["pb"]
    m["ttm_kar"] = (fin or {}).get("ttm_kar"); m["ozkaynak"] = (fin or {}).get("ozkaynak")
    para = (fin or {}).get("fin_para") or info.get("financialCurrency")
    mc = m["piyasa_degeri"]
    if para not in (None, "TRY"):
        kur = USDTRY[0] if para == "USD" else None
        if kur and fin and mc and fin.get("ozkaynak") and fin["ozkaynak"] > 0:
            ozk = fin["ozkaynak"] * kur
            m["pb"] = mc / ozk
            kar = fin["ttm_kar"] * kur if fin.get("ttm_kar") is not None else None
            m["pe"] = mc / kar if (kar and kar > 0) else None
            m["roe"] = kar / ozk if kar is not None else None
            m["ev_ebitda"] = None
            uy.append(f"Dolar bazlı tablo güncel kurla TL'ye çevrildi (yaklaşık, kur {kur:.2f}): F/K ve PD/DD'yi teyit et")
        else:
            uy.append(f"Finansal tablolar {para} cinsinden: F/K, PD/DD, FD/FAVÖK kullanılmadı")
            m["pe"] = m["pb"] = m["ev_ebitda"] = m["roe"] = None
    elif fin and mc and fin.get("ozkaynak") and fin["ozkaynak"] > 0:
        m["pb"] = mc / fin["ozkaynak"]
        if fin.get("ttm_kar") is not None:
            m["pe"] = mc / fin["ttm_kar"] if fin["ttm_kar"] > 0 else None
            m["roe"] = fin["ttm_kar"] / fin["ozkaynak"]
    else:
        uy.append("Finansal tablodan oran hesaplanamadı; Yahoo hazır oranı kullanıldı (düşük güven)")
    for ad, yeni, eski in (("F/K", m["pe"], yf_pe), ("PD/DD", m["pb"], yf_pb)):
        if yeni and eski and not (0.7 <= yeni / eski <= 1.4):
            uy.append(f"{ad}: tablodan hesap {yeni:.2f}, Yahoo {eski:.2f} — kaynaklar uyuşmuyor, kontrol et")
    # mantik kontrolu
    for k, lo, hi in (("pb", 0.05, 15), ("pe", 1, 150), ("ev_ebitda", 0.5, 80)):
        if m[k] is not None and not (lo <= m[k] <= hi):
            uy.append(f"{k.upper()} olağandışı ({m[k]:.2f}) — veri şüpheli, kullanılmadı")
            m[k] = None
    return uy

# ---------------- tek hisse: ham metrikler ----------------
def ham(sembol, df, info, fin=None):
    if df is None or len(df) < 120: return None
    df = df.dropna(subset=["Close"])
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    fiyat = float(c.iloc[-1])
    macd = ema(c, 12) - ema(c, 26)
    sig = ema(macd, 9)
    hist = macd - sig
    a, pdi, mdi = adx(h, l, c)
    ret = c.pct_change().dropna()
    dd = (c / c.rolling(252, min_periods=60).max() - 1).min()
    mfm = ((c - l) - (h - c)) / (h - l).replace(0, np.nan)
    cmf = (mfm * v).rolling(20).sum() / v.rolling(20).sum()
    m = {
        "sembol": sembol, "fiyat": fiyat,
        "son_veri": str(df.index[-1])[:10],
        "rsi": num(rsi(c).iloc[-1]),
        "macd_hist": num(hist.iloc[-1]), "macd_hist_onceki": num(hist.iloc[-2]),
        "ema20": num(ema(c, 20).iloc[-1]), "ema50": num(ema(c, 50).iloc[-1]),
        "ema200": num(ema(c, 200).iloc[-1]) if len(c) >= 200 else None,
        "adx": num(a.iloc[-1]), "pdi": num(pdi.iloc[-1]), "mdi": num(mdi.iloc[-1]),
        "atr": num(atr(h, l, c).iloc[-1]),
        "hacim_orani": num(v.tail(5).mean() / v.tail(60).mean()) if v.tail(60).mean() > 0 else None,
        "cmf20": num(cmf.iloc[-1]),
        "vol_yillik": num(ret.tail(252).std() * np.sqrt(252)),
        "maks_dusus": num(dd),
        "gunluk_tl_hacim": num((c * v).tail(20).mean()),
        "getiri20": num(c.iloc[-1] / c.iloc[-21] - 1),
        "destek": num(l.tail(60).min()), "direnc": num(h.tail(252).max()),
        "hedef_ort": num(info.get("targetMeanPrice")), "hedef_yuk": num(info.get("targetHighPrice")),
        "hedef_dus": num(info.get("targetLowPrice")), "analist_sayi": num(info.get("numberOfAnalystOpinions")),
        "oneri": info.get("recommendationKey"),
        "temettu": (lambda dr: dr / fiyat if dr and 0 < dr / fiyat < 0.5 else None)(num(info.get("dividendRate"))),
        "pe": num(info.get("trailingPE")), "pb": num(info.get("priceToBook")),
        "ev_ebitda": num(info.get("enterpriseToEbitda")),
        "roe": num(info.get("returnOnEquity")), "borc_ozk": num(info.get("debtToEquity")),
        "cari_oran": num(info.get("currentRatio")), "faal_nakit": num(info.get("operatingCashflow")),
        "serbest_nakit": num(info.get("freeCashflow")),
        "ciro_buyume": num(info.get("revenueGrowth")), "kar_buyume": num(info.get("earningsGrowth")),
        "net_marj": num(info.get("profitMargins")),
        "piyasa_degeri": num(info.get("marketCap")), "firma_degeri": num(info.get("enterpriseValue")),
        "sektor": info.get("sector") or "Diger", "sanayi": info.get("industry") or "",
        "ad": info.get("longName") or sembol,
    }
    m["banka"] = "bank" in m["sanayi"].lower() or m["sektor"] == "Financial Services"
    m["uyarilar"] = oran_duzelt(m, info, fin)
    m["_df"] = df
    return m

# ---------------- sektor medyanlari ----------------
def medyanlar(hamlar):
    df = pd.DataFrame(hamlar)
    out = {"_tum": {}}
    for k in ("pe", "pb", "ev_ebitda"):
        s = df[k].where((df[k] > 0) & (df[k] < 200)).dropna()
        out["_tum"][k] = float(s.median()) if len(s) else None
    for sek, g in df.groupby("sektor"):
        out[sek] = {}
        for k in ("pe", "pb", "ev_ebitda"):
            s = g[k].where((g[k] > 0) & (g[k] < 200)).dropna()
            out[sek][k] = float(s.median()) if len(s) >= 4 else out["_tum"][k]
    return out

def referans(df, m):
    """Hissenin kendisi HARIC referans carpanlar: sektor (>=4 hisse) ile tum evrenin ortalamasi."""
    diger = df[df["sembol"] != m["sembol"]]
    out = {}
    for k in ("pe", "pb", "ev_ebitda"):
        gec = lambda g: g[k].where((g[k] > 0) & (g[k] < 200)).dropna()
        tum = gec(diger); sek = gec(diger[diger["sektor"] == m["sektor"]])
        t = float(tum.median()) if len(tum) else None
        sv = float(sek.median()) if len(sek) >= 4 else None
        out[k] = 0.5 * sv + 0.5 * t if (sv and t) else (sv or t)
    return out

def zayif_yonler(m):
    z = []
    if m["roe"] is not None and m["roe"] < 0.08: z.append(f"özkaynak getirisi düşük (%{m['roe']*100:.0f})")
    if m["net_marj"] is not None and m["net_marj"] < 0.03 and not m["banka"]: z.append("net kâr marjı çok düşük")
    if m["borc_ozk"] is not None and m["borc_ozk"] > 150 and not m["banka"]: z.append(f"borç/özkaynak yüksek ({m['borc_ozk']:.0f})")
    if m["cari_oran"] is not None and m["cari_oran"] < 1 and not m["banka"]: z.append("cari oran 1'in altında")
    if m["faal_nakit"] is not None and m["faal_nakit"] < 0: z.append("faaliyet nakit akışı negatif")
    if m["ciro_buyume"] is not None and m["ciro_buyume"] < 0.15: z.append(f"ciro büyümesi zayıf (%{m['ciro_buyume']*100:.0f})")
    if m["kar_buyume"] is not None and m["kar_buyume"] < 0: z.append("kâr düşüyor")
    if m["vol_yillik"] is not None and m["vol_yillik"] > 0.5: z.append(f"oynaklık yüksek (%{m['vol_yillik']*100:.0f})")
    if m["maks_dusus"] is not None and m["maks_dusus"] < -0.4: z.append(f"1 yıllık maks. düşüş %{abs(m['maks_dusus'])*100:.0f}")
    return z[:4]

def eksik_notlari(m, vd, qk, tk, rk):
    n = []
    if vd is None:
        yok = [ad for ad, k in (("F/K", "pe"), ("PD/DD", "pb"), ("FD/FAVÖK", "ev_ebitda")) if m[k] is None]
        n.append("Adil değer hesaplanamadı (en az 2 yöntem gerekir)" + ("; eksik: " + ", ".join(yok) if yok else ""))
    for ad, k in (("Kalite", qk), ("Zamanlama", tk), ("Risk", rk)):
        if k < 0.6: n.append(f"{ad} verisi eksik (kapsam %{k*100:.0f})")
    return n

# ---------------- MOTOR 1: kalite ----------------
def pct(x, arr):
    if x is None or len(arr) == 0: return None
    return float((np.asarray(arr) <= x).mean())

def evren_dagilimi(hamlar):
    U = {"banka": {}, "diger": {}}
    for k in ("roe", "net_marj", "ciro_buyume", "kar_buyume"):
        for ad, bank in (("banka", True), ("diger", False)):
            U[ad][k] = [x[k] for x in hamlar if x[k] is not None and bool(x["banka"]) == bank]
    return U

def motor_kalite(m, U=None):
    """ROE, marj ve buyume: evrene gore yuzdelik (Turkiye'de enflasyon muhasebesi nedeniyle mutlak esikler anlamsiz);
    borc, cari oran ve nakit akisi: mutlak esik."""
    g = (U["banka" if m["banka"] else "diger"] if U else None)
    def sk(k, lo, hi):
        if g is not None and len(g[k]) >= 8 and m[k] is not None:
            return pct(m[k], g[k])
        return lin(m[k], lo, hi)
    nakit_ok = None if m["faal_nakit"] is None else (1.0 if m["faal_nakit"] > 0 else 0.0)
    ser_ok = None if m["serbest_nakit"] is None else (1.0 if m["serbest_nakit"] > 0 else 0.3)
    if m["banka"]:
        items = [(20, sk("roe", 0.10, 0.40)), (10, sk("net_marj", 0.0, 0.4)),
                 (14, sk("ciro_buyume", 0.15, 0.70)), (14, sk("kar_buyume", 0.0, 0.70))]
    else:
        items = [(20, sk("roe", 0.05, 0.30)), (10, sk("net_marj", 0.0, 0.15)),
                 (15, lin(m["borc_ozk"], 250, 40)), (10, lin(m["cari_oran"], 0.8, 1.8)),
                 (12, nakit_ok), (5, ser_ok),
                 (14, sk("ciro_buyume", 0.15, 0.70)), (14, sk("kar_buyume", 0.0, 0.70))]
    return wscore(items)

# ---------------- MOTOR 2: adil deger ----------------
def motor_deger(m, med):
    p = m["fiyat"]
    md = med.get(m["sektor"]) or med["_tum"]
    yontem = {}
    if m["pe"] and m["pe"] > 0 and md.get("pe"):
        yontem["F/K"] = p / m["pe"] * md["pe"]
    if m["pb"] and m["pb"] > 0 and md.get("pb") and (m["roe"] or 0) > 0:
        yontem["PD/DD"] = p / m["pb"] * md["pb"]
    if (not m["banka"]) and m["ev_ebitda"] and m["ev_ebitda"] > 0 and md.get("ev_ebitda") \
            and m["firma_degeri"] and m["piyasa_degeri"]:
        net_borc = m["firma_degeri"] - m["piyasa_degeri"]
        fair_ev = m["firma_degeri"] / m["ev_ebitda"] * md["ev_ebitda"]
        f = p * (fair_ev - net_borc) / m["piyasa_degeri"]
        if f > 0: yontem["FD/FAVOK"] = f
    if len(yontem) < 2:
        return None, 0.0, None   # tek yontemle adil deger iddia edilmez
    vals = sorted(yontem.values())
    adil = float(np.median(vals))
    sonuc = {
        "adil_deger": adil, "kotumser": vals[0], "iyimser": vals[-1],
        "yontemler": {k: round(v, 2) for k, v in yontem.items()},
        "iskonto": 1 - p / adil,
        "iskonto_fiyatlari": {"%20": round(adil*0.8, 2), "%30": round(adil*0.7, 2), "%40": round(adil*0.6, 2)},
        "yontem_sayisi": len(yontem),
    }
    puan = 100 * lin(sonuc["iskonto"], 0.0, 0.40)
    kap = min(1.0, len(yontem) / 3)
    return puan, kap, sonuc

# ---------------- MOTOR 3: zamanlama ----------------
def motor_zaman(m):
    p = m["fiyat"]
    trend = None
    if m["ema50"] and m["ema200"]:
        trend = (0.5 * (p > m["ema50"]) + 0.5 * (m["ema50"] > m["ema200"]))
    r = m["rsi"]
    rs = None if r is None else (0.6 if r < 30 else 1.0 if r <= 55 else 0.6 if r <= 70 else 0.2)
    mc = None
    if m["macd_hist"] is not None and m["macd_hist_onceki"] is not None:
        mc = 0.5 * (m["macd_hist"] > 0) + 0.5 * (m["macd_hist"] > m["macd_hist_onceki"])
    ad = None
    if m["adx"] is not None and m["pdi"] is not None:
        ad = (0.5 if m["adx"] > 20 else 0.0) + (0.5 if m["pdi"] > m["mdi"] else 0.0)
    hc = lin(m["hacim_orani"], 0.8, 1.6)
    bolge = None
    if m["ema50"]:
        bolge = lin(abs(p / m["ema50"] - 1), 0.12, 0.02)
    puan, kap = wscore([(25, trend), (20, rs), (20, mc), (15, ad), (10, hc), (10, bolge)])
    return puan, kap

# ---------------- MOTOR 4: risk (yuksek = guvenli) ----------------
def motor_risk(m):
    liq = None
    if m["gunluk_tl_hacim"]:
        liq = lin(np.log10(max(m["gunluk_tl_hacim"], 1)), 6.3, 8.0)   # ~2M TL -> 100M TL
    puan, kap = wscore([
        (30, lin(m["vol_yillik"], 0.60, 0.25)),
        (25, lin(-m["maks_dusus"] if m["maks_dusus"] is not None else None, 0.50, 0.15)),
        (25, liq),
        (20, None if m["banka"] else lin(m["borc_ozk"], 250, 40)),
    ])
    return puan, kap

def risk_plani(m, sermaye_risk=0.01, maks_pozisyon=0.10):
    p, a = m["fiyat"], m["atr"]
    if not a: return None
    stop = p - 2 * a
    if m["destek"] and m["destek"] < p: stop = max(stop, m["destek"] * 0.98)
    mesafe = (p - stop) / p
    if mesafe <= 0: return None
    poz = min(maks_pozisyon, sermaye_risk / mesafe)
    return {"zarar_kes": round(stop, 2), "zarar_mesafe": round(mesafe, 4),
            "onerilen_pozisyon_orani": round(poz, 4),
            "not": "Sermayenin %1'ini riske atan boyut, tek hisse en fazla %10"}

# ---------------- MOTOR 5: para akisi ----------------
def motor_akis(m):
    puan, kap = wscore([(60, lin(m["cmf20"], -0.15, 0.20)), (40, lin(m["hacim_orani"], 0.7, 1.6))])
    return puan, kap


# ---------------- hisse detay sayfasi verisi ----------------
def detay_temel(df, m):
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    p = m["fiyat"]
    ret = c.pct_change().dropna()
    r = lambda x, d=2: None if x is None or not np.isfinite(x) else round(float(x), d)
    sma = lambda n: c.rolling(n).mean()
    sev = []
    for ad, ser in (("EMA 21", ema(c, 21)), ("SMA 20", sma(20)), ("SMA 50", sma(50)), ("SMA 200", sma(200))):
        x = ser.iloc[-1]
        if np.isfinite(x): sev.append({"ad": ad, "seviye": r(x), "uzaklik": r(p / x - 1, 4)})
    s50, s200 = sma(50), sma(200)
    kes = None
    if s200.notna().sum() > 5:
        up = (s50 > s200)[s200.notna()]
        ch = up.ne(up.shift()).iloc[1:]
        idx = ch[ch].index
        if len(idx):
            kes = {"tur": "Altın Kesişim" if up.iloc[-1] else "Ölüm Kesişimi", "tarih": str(idx[-1])[:10]}
    mid, sd = sma(20), c.rolling(20).std()
    ust, alt = mid + 2 * sd, mid - 2 * sd
    pctb = (c - alt) / (ust - alt)
    dd = c / c.cummax() - 1
    gun = (c.index[-1] - c.index[0]).days
    cagr = (c.iloc[-1] / c.iloc[0]) ** (365.25 / gun) - 1 if gun > 365 else None
    maxdd = dd.min()
    ath_i = c.idxmax()
    tl = (c * v).tail(20)
    amihud = (ret.tail(20).abs().values / tl.iloc[-len(ret.tail(20)):].replace(0, np.nan).values).mean() * 1e6 * 100
    son1y = ret.tail(252)
    # aylik duzenli yatirim (DCA) son 12 ay, 2.500 TL
    aylik = c.tail(260).resample("MS").first().dropna().tail(12)
    dca = None
    if len(aylik) >= 6:
        yat = 2500 * len(aylik); lot = (2500 / aylik).sum()
        dca = {"ay": len(aylik), "yatirilan": yat, "deger": r(lot * p), "getiri": r(lot * p / yat - 1, 4), "ort_maliyet": r(yat / lot)}
    graham = None
    eps = p / m["pe"] if m["pe"] else None
    bv = p / m["pb"] if m["pb"] else None
    if eps and bv and eps > 0 and bv > 0 and not m["banka"]:
        gv = (22.5 * eps * bv) ** 0.5
        graham = {"deger": r(gv), "iskonto": r(1 - p / gv, 4)}
    senaryo = None
    if eps and eps > 0:
        senaryo = [{"fk": k, "fiyat": r(eps * k), "fark": r(eps * k / p - 1, 4)} for k in (8, 10, 12)]
    mc = m["piyasa_degeri"]
    return {
        "gunluk_degisim": r(c.iloc[-1] / c.iloc[-2] - 1, 4),
        "piyasa_degeri": mc, "net_kar_12ay": m.get("ttm_kar"), "ozkaynak": m.get("ozkaynak"),
        "graham": graham, "kazanc_verimi": r(1 / m["pe"], 4) if m["pe"] else None, "fk_senaryo": senaryo,
        "ortalamalar": sev, "kesisim": kes, "mayer": r(p / s200.iloc[-1]) if np.isfinite(s200.iloc[-1]) else None,
        "bollinger": {"pctb": r(pctb.iloc[-1]), "bant_genislik": r(((ust - alt) / mid).iloc[-1], 4)},
        "macd_hist": r(m["macd_hist"], 3), "rsi": r(m["rsi"], 1),
        "zirve_52h": r(c.tail(252).max()), "dip_52h": r(c.tail(252).min()),
        "ath": r(c.max()), "ath_uzaklik": r(p / c.max() - 1, 4), "ath_gun": int(len(c) - 1 - c.index.get_loc(ath_i)),
        "atl": r(c.min()), "veri_yil": r(gun / 365.25, 1),
        "toplam_getiri": r(c.iloc[-1] / c.iloc[0] - 1, 4), "yillik_bilesik": r(cagr, 4),
        "maks_dusus": r(maxdd, 4), "mevcut_dusus": r(dd.iloc[-1], 4), "calmar": r(cagr / abs(maxdd)) if cagr is not None and maxdd < 0 else None,
        "var95_gunluk": r(np.percentile(ret.tail(504), 5), 4), "oynaklik": r(m["vol_yillik"], 4),
        "amihud_1mn": r(amihud, 3), "tavan_1y": int((son1y >= 0.095).sum()), "taban_1y": int((son1y <= -0.095).sum()),
        "hacim_20g_orani": r(m["hacim_orani"]), "dca_12ay": dca,
    }


# ---------------- TUZAK FILTRELERI ----------------
def tuzaklar(m, vd, d, hb=None, kalite=None, risk=None):
    """Her kayit: {kod, aciklama, siddet}. siddet 'ele' -> portfoye girmez, 'uyari' -> puan duser/not edilir."""
    t = []
    def ekle(kod, ac, sid): t.append({"kod": kod, "aciklama": ac, "siddet": sid})
    p = m["fiyat"]
    if (m["gunluk_tl_hacim"] or 0) < 5e6:
        ekle("likidite", "Günlük işlem hacmi 5 Mn ₺'nin altında: çıkış zor, fiyat kolay oynar", "ele")
    if m["ema200"] and m["ema50"] and p < m["ema200"] and m["ema50"] < m["ema200"] \
            and (m["mdi"] or 0) > (m["pdi"] or 0) and (m["adx"] or 0) > 25:
        iyi = (kalite is not None and kalite >= 55 and vd and vd["iskonto"] >= 0.25 and (risk or 0) >= 45)
        if iyi:
            ekle("dusen_trend", "Güçlü düşüş trendinde ama kaliteli ve iskontolu: trend dönüşü onayını (SMA50 üstüne çıkış) bekle", "uyari")
        else:
            ekle("dusen_bicak", "Güçlü düşüş trendi (fiyat < SMA200, SMA50 < SMA200, ADX>25) ve kalite/değer desteği yetersiz: düşmeye devam edebilir", "ele")
    if not m["banka"]:
        if (m["ttm_kar"] or 0) > 0 and m["faal_nakit"] is not None and m["faal_nakit"] < 0:
            ekle("nakit_kalitesi", "Kâr pozitif ama faaliyet nakit akışı negatif: kâr kâğıt üstünde olabilir", "ele")
        if (m["borc_ozk"] or 0) > 250 and m["cari_oran"] is not None and m["cari_oran"] < 1:
            ekle("borc", "Borç/özkaynak çok yüksek ve cari oran 1'in altında: finansman riski", "ele")
        elif (m["borc_ozk"] or 0) > 150:
            ekle("borc_uyari", "Borç/özkaynak yüksek (%.0f)" % m["borc_ozk"], "uyari")
        if (m["net_marj"] or 0) > 0.35:
            ekle("kar_sisme", "Net kâr marjı olağandışı yüksek: enflasyon muhasebesinin parasal kazancı veya tek seferlik gelir olabilir", "uyari")
    if vd:
        if vd["iskonto"] > 0.30 and ((m["kar_buyume"] is not None and m["kar_buyume"] < -0.20) or (m["roe"] is not None and m["roe"] < 0.05)):
            ekle("deger_tuzagi", "İskontolu görünüyor ama kâr düşüyor veya özkaynak getirisi çok zayıf: klasik değer tuzağı", "ele")
        if vd["iskonto"] < -1.0:
            ekle("asiri_pahali", "Fiyat adil değerin 2 katından fazla: hisse çok pahalı veya akran kıyaslaması bu şirkette güvenilmez", "uyari")
        if vd["iskonto"] > 0.70:
            ekle("asiri_iskonto", "İskonto %70'in üstünde: adil değer büyük ihtimalle güvenilmez, KAP'tan elle doğrula", "uyari")
        if vd["kotumser"] > 0 and vd["iyimser"] / vd["kotumser"] > 4:
            ekle("belirsiz_deger", "Değerleme yöntemleri birbirinden çok farklı sonuç veriyor", "uyari")
    if d:
        if (d["tavan_1y"] + d["taban_1y"]) >= 12:
            ekle("manipulasyon", "Son 1 yılda çok sık tavan/taban: aşırı spekülatif", "ele")
        elif (d["tavan_1y"] + d["taban_1y"]) >= 6:
            ekle("spekulatif", "Sık tavan/taban görülüyor", "uyari")
    if (m["getiri20"] or 0) > 0.60 and (m["rsi"] or 0) > 80:
        ekle("sisirme", "20 günde %60'tan fazla yükselmiş ve RSI>80: tepe alma riski", "ele")
    if hb:
        kat = set(hb.get("kategoriler", []))
        if "konkordato" in kat:
            ekle("konkordato", "KAP'ta yeniden yapılandırma/konkordato/iflas/tasfiye ifadesi geçen bildirim var: bildirimi mutlaka oku", "ele")
        if "bedelli" in kat:
            ekle("bedelli", "Son 60 günde bedelli sermaye artırımı bildirimi: seyrelme ve finansman ihtiyacı", "uyari")
        if "dava" in kat:
            ekle("dava", "Son 60 günde dava/soruşturma/ceza bildirimi var", "uyari")
        if (hb.get("yz") or {}).get("etki") == "olumsuz":
            ekle("haber_olumsuz", "Haber/KAP analizi olumsuz: " + (hb["yz"].get("ozet") or "")[:140], "uyari")
    if m.get("uyarilar"):
        ekle("veri", "Veri kaynakları uyuşmuyor veya şüpheli: sonuç düşük güvenli", "uyari")
    return t

ETIKET_K = {"konkordato": "yeniden yapılandırma/iflas", "geri_alim": "pay geri alımı", "yeni_is": "yeni iş ilişkisi",
            "bedelsiz": "bedelsiz sermaye artırımı", "bedelli": "bedelli sermaye artırımı", "tahsisli": "tahsisli sermaye artırımı",
            "sermaye_artirimi": "sermaye artırımı", "ortaklik": "ortaklık/iştirak", "temettu": "temettü", "dava": "dava/soruşturma",
            "borclanma": "borçlanma aracı"}

def ozet_yaz(r, m):
    """Kural tabanli Turkce analiz ozeti (API gerektirmez)."""
    g, M, v = [], r["motorlar"], r["adil_deger"]
    if m["roe"] is not None and m["roe"] > 0.2: g.append("özkaynak getirisi güçlü (%%%.0f)" % (m["roe"] * 100))
    if m["borc_ozk"] is not None and m["borc_ozk"] < 80 and not m["banka"]: g.append("borçluluk düşük")
    if m["faal_nakit"] is not None and m["faal_nakit"] > 0: g.append("faaliyet nakit akışı pozitif")
    if v and v["iskonto"] > 0.2: g.append("adil değerine göre %%%.0f iskontolu" % (v["iskonto"] * 100))
    if M["zamanlama"] and M["zamanlama"] >= 60: g.append("teknik görünüm olumlu")
    z = [x["aciklama"] for x in r.get("tuzaklar", [])]
    if M["risk"] is not None and M["risk"] < 45: z.append("risk skoru düşük (oynaklık/düşüş/likidite)")
    if M["zamanlama"] is not None and M["zamanlama"] < 40: z.append("zamanlama zayıf, alım için acele etme")
    hb = r.get("haber")
    h_ = ""
    if hb and hb.get("kategoriler"):
        h_ = " Son 60 gün KAP: " + ", ".join(ETIKET_K.get(k, k) for k in hb["kategoriler"] if k != "finansal_rapor") + "."
    if hb and hb.get("yz") and hb["yz"].get("ozet"):
        h_ += " Haber analizi: " + hb["yz"]["ozet"]
    a = ("Güçlü yanları: " + ", ".join(g) + ". ") if g else "Belirgin bir güçlü yanı yok. "
    b = ("Dikkat: " + "; ".join(z) + ".") if z else "Belirgin bir tuzak işareti bulunmadı."
    return a + b + h_


def trend_formasyon(df, m):
    """Trend yonu/gucu ve basit formasyon tespiti (kural tabanli; kesin sinyal degil)."""
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    o = df["Open"] if "Open" in df else c.shift(1)
    p = m["fiyat"]; f = []
    e50, e200 = m["ema50"], m["ema200"]
    if e50 and e200:
        if p > e50 > e200: tr = "Yükselen trend (fiyat > EMA50 > EMA200)"
        elif p < e50 < e200: tr = "Düşen trend (fiyat < EMA50 < EMA200)"
        elif p > e200: tr = "Yatay/karışık, EMA200 üstünde (uzun vade olumlu)"
        else: tr = "Yatay/karışık, EMA200 altında (uzun vade zayıf)"
    else:
        tr = "Trend için yeterli veri yok"
    adx = m["adx"]
    guc = "güçlü" if adx and adx > 25 else ("orta" if adx and adx >= 20 else "zayıf (trend belirgin değil)") if adx else "bilinmiyor"
    n = 5; H, L = h.tail(160).values, l.tail(160).values; hs, ls = [], []
    for i in range(n, len(H) - n):
        if H[i] == H[i-n:i+n+1].max(): hs.append((i, float(H[i])))
        if L[i] == L[i-n:i+n+1].min(): ls.append((i, float(L[i])))
    yapi = None
    if len(hs) >= 2 and len(ls) >= 2:
        hh, hl = hs[-1][1] > hs[-2][1], ls[-1][1] > ls[-2][1]
        yapi = ("Yüksek tepe + yüksek dip: yükseliş yapısı" if hh and hl else
                "Alçalan tepe + alçalan dip: düşüş yapısı" if (not hh) and (not hl) else
                "Tepe ve dipler karışık: yön belirsiz")
        f.append(yapi)
    if len(ls) >= 2 and ls[-1][0] - ls[-2][0] >= 10 and abs(ls[-1][1] / ls[-2][1] - 1) < 0.04:
        boyun = float(H[ls[-2][0]:ls[-1][0] + 1].max()) if ls[-2][0] < len(H) else None
        if boyun and p > ls[-1][1] * 1.02:
            f.append("Çift dip görünümü (iki benzer dip): dönüş ihtimali, boyun çizgisi %.2f kırılırsa güçlenir" % boyun)
    if len(hs) >= 2 and hs[-1][0] - hs[-2][0] >= 10 and abs(hs[-1][1] / hs[-2][1] - 1) < 0.04 and p < hs[-1][1] * 0.98:
        f.append("Çift tepe görünümü (iki benzer tepe): düşüş riski")
    mid, sd = c.rolling(20).mean(), c.rolling(20).std()
    bw = (4 * sd / mid).dropna().tail(120)
    if len(bw) > 40 and bw.iloc[-1] <= bw.quantile(0.15):
        f.append("Bollinger sıkışması: oynaklık son 6 ayın en düşük bölgesinde, sert bir hareket öncesi olabilir (yön belli değil)")
    u20, d20 = float(h.iloc[-21:-1].max()), float(l.iloc[-21:-1].min())
    hacim_ok = (m["hacim_orani"] or 0) > 1.2
    if p > u20: f.append("20 günlük zirve kırılımı" + (" (hacim destekli)" if hacim_ok else " (hacim zayıf: dikkat)"))
    if p < d20: f.append("20 günlük dip kırılımı (aşağı yönlü)" + (" (hacim destekli)" if hacim_ok else ""))
    try:
        o1, c1, o0, c0 = float(o.iloc[-1]), float(c.iloc[-1]), float(o.iloc[-2]), float(c.iloc[-2])
        gov = abs(c1 - o1); aralik = float(h.iloc[-1] - l.iloc[-1]) or 1e-9
        if c0 < o0 and c1 > o1 and c1 >= o0 and o1 <= c0: f.append("Son mum: yükselen yutan (boğa) mum")
        elif c0 > o0 and c1 < o1 and c1 <= o0 and o1 >= c0: f.append("Son mum: düşen yutan (ayı) mum")
        elif gov / aralik < 0.1: f.append("Son mum: doji (kararsızlık)")
        elif (min(o1, c1) - float(l.iloc[-1])) > 2 * gov and (float(h.iloc[-1]) - max(o1, c1)) < gov: f.append("Son mum: çekiç (alt gölge uzun)")
    except Exception:
        pass
    kes = None
    s50, s200 = c.rolling(50).mean(), c.rolling(200).mean()
    if s200.notna().sum() > 25:
        up = (s50 > s200)[s200.notna()]
        ch = up.ne(up.shift()).iloc[1:]
        idx = ch[ch].index
        if len(idx) and (c.index[-1] - idx[-1]).days <= 30:
            f.append(("Altın kesişim (SMA50 SMA200'ü yukarı kesti)" if up.iloc[-1] else "Ölüm kesişimi (SMA50 SMA200'ü aşağı kesti)") + " — son 30 gün içinde")
    return {"trend": tr, "trend_gucu": guc, "formasyonlar": f}

def detay(df, m):
    d = detay_temel(df, m)
    d.update(trend_formasyon(df, m))
    if m.get("hedef_ort"):
        d["analist"] = {"ort": round(m["hedef_ort"], 2), "yuk": m.get("hedef_yuk"), "dus": m.get("hedef_dus"),
                        "sayi": int(m["analist_sayi"]) if m.get("analist_sayi") else None, "oneri": m.get("oneri"),
                        "fark": round(m["hedef_ort"] / m["fiyat"] - 1, 4)}
    return d

# ---------------- DIP/TEPE, DESTEK/DIRENC, ALIM-SATIM BOLGELERI, GRAFIK ----------------
def seviyeler(df, m, r):
    c, h, l = df["Close"], df["High"], df["Low"]
    p = m["fiyat"]; a = m["atr"] or p * 0.03
    h1, l1 = h.tail(252), l.tail(252)
    H, L = h1.values, l1.values; N = len(H); n = 5
    piv = []
    for i in range(n, N - n):
        if H[i] == H[i-n:i+n+1].max(): piv.append((i, float(H[i]), "tepe"))
        if L[i] == L[i-n:i+n+1].min(): piv.append((i, float(L[i]), "dip"))
    kume = []
    for i, pr, t in sorted(piv, key=lambda x: x[1]):
        if kume and abs(pr / kume[-1]["fiyat"] - 1) < 0.015:
            k = kume[-1]; k["n"] += 1; k["fiyat"] = (k["fiyat"] * (k["n"] - 1) + pr) / k["n"]
        else:
            kume.append({"fiyat": pr, "n": 1})
    guclu = [k for k in kume if k["n"] >= 2] or kume
    dest = sorted([k for k in guclu if k["fiyat"] < p * 0.995], key=lambda k: -k["fiyat"])[:3]
    dirc = sorted([k for k in guclu if k["fiyat"] > p * 1.005], key=lambda k: k["fiyat"])[:3]
    if not dest: dest = [{"fiyat": float(min(L.min(), p - 2 * a)), "n": 0}]
    if not dirc: dirc = [{"fiyat": float(max(H.max(), p + 2 * a)), "n": 0}]
    d1, r1 = dest[0]["fiyat"], dirc[0]["fiyat"]
    rp = r.get("risk_plani")
    stop = rp["zarar_kes"] if rp else d1 - a
    vd = r.get("adil_deger")
    hedef = vd["adil_deger"] if vd and vd["adil_deger"] > p else r1
    iso = lambda i: str(h1.index[i])[:10]
    isr = [{"tur": "dip", "tarih": iso(int(np.argmin(L))), "fiyat": round(float(L.min()), 2), "etiket": "52h dip"},
           {"tur": "tepe", "tarih": iso(int(np.argmax(H))), "fiyat": round(float(H.max()), 2), "etiket": "52h tepe"}]
    for tip, et in (("dip", "son dip"), ("tepe", "son tepe")):
        son = [x for x in piv if x[2] == tip]
        if son and all(abs(son[-1][1] - z["fiyat"]) > 1e-9 for z in isr):
            isr.append({"tur": tip, "tarih": iso(son[-1][0]), "fiyat": round(son[-1][1], 2), "etiket": et})
    rd = lambda x: round(float(x), 2)
    cc = c.tail(130)
    e50, e200 = ema(c, 50).tail(130), ema(c, 200).tail(130)
    ok200 = len(c) >= 200
    mid_ = c.rolling(20).mean(); sd_ = c.rolling(20).std()
    bu, bl = (mid_ + 2 * sd_).tail(130), (mid_ - 2 * sd_).tail(130)
    rs_ = rsi(c).tail(130)
    mac = ema(c, 12) - ema(c, 26); sig = ema(mac, 9)
    q = lambda ser, d=2: [None if not np.isfinite(x) else round(float(x), d) for x in ser.values]
    return ({
        "destekler": [{"fiyat": rd(k["fiyat"]), "guc": k["n"]} for k in dest],
        "direncler": [{"fiyat": rd(k["fiyat"]), "guc": k["n"]} for k in dirc],
        "alim_bolgesi": [rd(d1), rd(min(d1 + a, (d1 + r1) / 2))], "satis_bolgesi": [rd(max(r1 - a, (d1 + r1) / 2)), rd(r1)],
        "uyari_cizgileri": [
            {"ad": "Zarar-kes", "fiyat": rd(stop), "tur": "stop"},
            {"ad": "Hedef", "fiyat": rd(hedef), "tur": "hedef"},
            {"ad": "Destek kırılımı", "fiyat": rd(d1 * 0.985), "tur": "uyari"},
            {"ad": "Direnç kırılımı", "fiyat": rd(r1 * 1.015), "tur": "uyari"}],
        "isaretler": isr,
    }, {"t": [str(x)[:10] for x in cc.index], "c": [rd(x) for x in cc.values],
        "e50": [rd(x) for x in e50.values],
        "e200": [rd(x) if ok200 else None for x in e200.values],
        "bu": q(bu), "bl": q(bl), "rsi": q(rs_, 1),
        "macd": q(mac.tail(130), 3), "sig": q(sig.tail(130), 3), "hist": q((mac - sig).tail(130), 3)})

# ---------------- SINYAL (yesil / sari / kirmizi) ----------------
def sinyal_uret(r):
    sinif, M, puan, p = r["sinif"], r["motorlar"], r["puan"], r["fiyat"]
    ele = [t["aciklama"] for t in r["tuzaklar"] if t["siddet"] == "ele"]
    uyr = [t["aciklama"] for t in r["tuzaklar"] if t["siddet"] == "uyari"]
    zy = r.get("zayif_yonler", [])
    sv = r.get("seviyeler")
    f = lambda x: "—" if x is None else f"{x:.0f}"
    skor = f"Kalite {f(M['kalite'])} · Değer {f(M['deger'])} · Zaman {f(M['zamanlama'])} · Risk {f(M['risk'])}"
    if sinif == "Veri yetersiz":
        return {"renk": "gri", "seviye": "Veri yetersiz", "aksiyon": "Devre dışı", "devre_disi": True,
                "gerekce": ["Veri kapsamı yetersiz: güvenilir analiz yapılamadı"] + r.get("veri_notu", [])}
    risk = M["risk"]
    if sinif in ("Uzak dur", "Tuzak şüphesi") or (risk is not None and risk < 35):
        if sinif == "Tuzak şüphesi": seviye = "Tuzak şüphesi"
        elif risk is not None and risk < 20: seviye = "Çok riskli"
        elif risk is not None and risk < 35: seviye = "Riskli"
        else: seviye = "Zayıf kalite"
        return {"renk": "kırmızı", "seviye": seviye, "aksiyon": "Uzak dur", "devre_disi": True,
                "gerekce": (ele[:3] or [skor]) + zy[:3]}
    yesil = sinif in ("Çok güçlü aday", "Güçlü aday") or (sinif == "Kademeli alım bölgesi" and puan >= 65)
    seviye = "Çok iyi" if sinif == "Çok güçlü aday" else ("İyi" if yesil else "Orta")
    g = [skor]
    vd = r.get("adil_deger")
    if vd: g.append(f"Adil değer {vd['adil_deger']:.2f} ₺, iskonto %{vd['iskonto']*100:.0f}")
    else: g.append("Adil değer hesaplanamadı: alım sinyali verilmez")
    aksiyon = "BEKLE"
    if sv:
        a_lo, a_hi = sv["alim_bolgesi"]; s_lo, s_hi = sv["satis_bolgesi"]
        pahali = bool(vd) and p >= vd["adil_deger"] * 0.98
        if pahali:
            aksiyon = "PAHALI — alma"
            g.append("Fiyat adil değere ulaşmış veya aşmış: yeni alım için uygun değil (pozisyonun varsa kâr almayı değerlendir)")
        elif p >= s_lo:
            aksiyon = "DİRENÇTE — alma"
            g.append(f"Fiyat direnç/satış bölgesinde ({s_lo}–{s_hi}): yeni alım için uygun değil")
        elif yesil and a_lo * 0.99 <= p <= a_hi * 1.01 and (M["zamanlama"] or 0) >= 45:
            aksiyon = "AL (kademeli)"
            g.append(f"Fiyat alım bölgesinde ({a_lo}–{a_hi}); zarar-kes {sv['uyari_cizgileri'][0]['fiyat']}")
        elif yesil:
            aksiyon = "İZLE"
            g.append(f"Kaliteli ama fiyat alım bölgesinde değil: {a_lo}–{a_hi} bandına gelmesini bekle")
        else:
            g.append("Orta düzey: alım için daha net bir fırsat bekle")
    if any(t["kod"] == "dusen_trend" for t in r["tuzaklar"]) and aksiyon in ("İZLE", "AL (kademeli)", "BEKLE"):
        aksiyon = "BEKLE (düşüş trendi)"
    g += zy[:2] + uyr[:2]
    return {"renk": "yeşil" if yesil else "sarı", "seviye": seviye, "aksiyon": aksiyon, "devre_disi": False, "gerekce": g}

def pozisyon_sinyalleri(sonuc, portfoy):
    """SAT yalniz modelde tutulan veya modelden cikarilan hisseler icin uretilir."""
    by = {x["sembol"]: x for x in sonuc}
    for p in portfoy["pozisyonlar"]:
        x = by.get(p["sembol"])
        if not x: continue
        if p["fiyat"] <= p["zarar_kes"]:
            x["sinyal"]["aksiyon"] = "SAT (zarar-kes geçildi)"
        elif x["sinyal"]["aksiyon"] in ("PAHALI — alma", "DİRENÇTE — alma"):
            x["sinyal"]["aksiyon"] = "SAT BÖLGESİ (kâr al)"
        else:
            x["sinyal"]["aksiyon"] = "TUT"
        p["sinyal"] = x["sinyal"]["aksiyon"]
    for c_ in portfoy.get("cikanlar", []):
        x = by.get(c_["sembol"])
        if x: x["sinyal"]["aksiyon"] = "SAT / çık (modelden çıkarıldı)"

# ---------------- birlestirme ----------------
def siniflandir(final, q, v_iskonto, t, r, kapsama, yakin_bolge):
    if kapsama < 0.60 or q is None or r is None:
        return "Veri yetersiz"
    if r < 30 or q < 30: return "Uzak dur"
    d = v_iskonto if v_iskonto is not None else -1
    if final >= 80 and q >= 70 and d >= 0.30 and (t or 0) >= 55 and r >= 55: return "Çok güçlü aday"
    if final >= 70 and q >= 60 and d >= 0.20 and r >= 45: return "Güçlü aday"
    if q >= 55 and d >= 0.15 and (t or 0) >= 50 and yakin_bolge: return "Kademeli alım bölgesi"
    if q >= 55: return "Takip et"
    return "Bekle"

def analiz_et(hamlar, haber=None):
    sade = pd.DataFrame([{k: x[k] for k in ("sembol", "sektor", "pe", "pb", "ev_ebitda")} for x in hamlar])
    U = evren_dagilimi(hamlar)
    sonuc = []
    mm = {x["sembol"]: x for x in hamlar}
    for m in hamlar:
        q, qk = motor_kalite(m, U)
        md = referans(sade, m)
        v, vk, vd = motor_deger(m, {m["sektor"]: md, "_tum": md})
        t, tk = motor_zaman(m)
        r, rk = motor_risk(m)
        f, fk = motor_akis(m)
        # eksik veri cezasi: agirlikli kapsama
        agir = [(0.30, q, qk), (0.30, v, vk), (0.20, t, tk), (0.20, r, rk)]
        top = sum(w * (s if s is not None else 0) * (k) for w, s, k in agir)
        if v is None:   # adil deger yok: hisse aday olamaz ama "veri yetersiz" de sayilmaz
            kapsama = (0.30 * qk + 0.20 * tk + 0.20 * rk) / 0.70
            final = min(69.0, top / 0.70)
        else:
            kapsama = sum(w * k for w, _, k in agir)
            final = top
        hb = (haber or {}).get(m["sembol"])
        if hb and v is not None:
            final = max(0.0, min(100.0, final + hb.get("kap_skoru", 0)))   # KAP/haber etkisi: -5..+5 puan
        yakin = bool(m["ema50"]) and abs(m["fiyat"] / m["ema50"] - 1) <= 0.06
        sinif = siniflandir(final, q, vd["iskonto"] if vd else None, t, r, kapsama, yakin)
        sonuc.append({
            "sembol": m["sembol"], "ad": m["ad"], "sektor": m["sektor"],
            "fiyat": round(m["fiyat"], 2), "son_veri": m["son_veri"],
            "puan": round(final, 1), "sinif": sinif, "veri_kapsami": round(kapsama, 2),
            "motorlar": {
                "kalite": None if q is None else round(q, 1),
                "deger": None if v is None else round(v, 1),
                "zamanlama": None if t is None else round(t, 1),
                "risk": None if r is None else round(r, 1),
                "para_akisi": None if f is None else round(f, 1),
            },
            "adil_deger": vd,
            "risk_plani": risk_plani(m),
            "gostergeler": {k: (None if m[k] is None else round(m[k], 3)) for k in
                            ("rsi", "adx", "cmf20", "hacim_orani", "vol_yillik", "maks_dusus",
                             "pe", "pb", "ev_ebitda", "roe", "borc_ozk", "ciro_buyume", "kar_buyume", "net_marj", "temettu")},
            "haber": hb,
            "uyarilar": m.get("uyarilar", []),
            "veri_notu": eksik_notlari(m, vd, qk, tk, rk),
            "zayif_yonler": zayif_yonler(m),
            "detay": detay(m["_df"], m) if m.get("_df") is not None else None,
            "yok_veri": ["AKD / aracı kurum dağılımı", "Takas", "Kademe (derinlik)"],
        })
    for r in sonuc:
        m = mm[r["sembol"]]
        r["tuzaklar"] = tuzaklar(m, r["adil_deger"], r["detay"], r.get("haber"), r["motorlar"]["kalite"], r["motorlar"]["risk"])
        if r["sinif"] in ("Çok güçlü aday", "Güçlü aday", "Kademeli alım bölgesi", "Takip et") \
                and any(x["siddet"] == "ele" for x in r["tuzaklar"]):
            r["sinif"] = "Tuzak şüphesi"
        elif r["tuzaklar"]:
            r["puan"] = round(max(0, r["puan"] - 3 * sum(1 for x in r["tuzaklar"] if x["siddet"] == "uyari")), 1)
        r["ozet"] = ozet_yaz(r, m)
        r["seviyeler"], r["grafik"] = None, None
        if r["sinif"] not in ("Veri yetersiz", "Uzak dur") and m.get("_df") is not None:
            try:
                r["seviyeler"], r["grafik"] = seviyeler(m["_df"], m, r)
            except Exception as e:
                print("seviye hesaplanamadi", r["sembol"], type(e).__name__)
        r["sinyal"] = sinyal_uret(r)
    sira = {"Çok güçlü aday": 0, "Güçlü aday": 1, "Kademeli alım bölgesi": 2, "Takip et": 3,
            "Bekle": 4, "Tuzak şüphesi": 5, "Uzak dur": 6, "Veri yetersiz": 7}
    sonuc.sort(key=lambda x: (sira[x["sinif"]], -x["puan"]))
    return sonuc


# ---------------- MODEL PORTFOY ----------------
KURALLAR = [
    "Yalnızca 'Çok güçlü', 'Güçlü' veya 'Kademeli alım' sınıfı, veri kapsamı ≥ %80 ve tuzak taramasını geçen hisseler girer",
    "En fazla 10 hisse, bir sektörden en fazla 3 hisse, tek hisse en fazla %10 (boyut, zarar-kes mesafesine göre sermayenin %1'ini riske atacak şekilde hesaplanır)",
    "Ağırlık düşük oynaklığa daha çok pay verir (ters oynaklık); en az %10 nakit",
    "Uygun aday azsa fazlası nakitte kalır; hiç aday yoksa portföy tamamen nakittir",
    "Mevcut hisse puanı 60'ın altına düşerse, 'Uzak dur', 'Tuzak şüphesi' veya 'Veri yetersiz' olursa çıkarılır (gereksiz al-sat olmasın diye aksi halde korunur)",
]

def model_portfoy(sonuc, onceki, bugun):
    by = {x["sembol"]: x for x in sonuc}
    eski = {p["sembol"]: p for p in (onceki or {}).get("pozisyonlar", [])}
    ok_sinif = ("Çok güçlü aday", "Güçlü aday", "Kademeli alım bölgesi")
    cikar = {"Uzak dur", "Tuzak şüphesi", "Veri yetersiz"}
    secilen, cikanlar = [], []
    for s_, p in eski.items():
        x = by.get(s_)
        if x and x["puan"] >= 60 and x["sinif"] not in cikar:
            secilen.append(s_)
        else:
            sebep = "Hisse taramada yok" if not x else f"Puan {x['puan']}, sınıf '{x['sinif']}'"
            cikanlar.append({"sembol": s_, "sebep": sebep})
    sek = {}
    for s_ in secilen: sek[by[s_]["sektor"]] = sek.get(by[s_]["sektor"], 0) + 1
    aday = [x for x in sonuc if x["sinif"] in ok_sinif and x["veri_kapsami"] >= 0.8
            and x["risk_plani"] and x["adil_deger"] and x["sembol"] not in secilen]
    for x in sorted(aday, key=lambda z: -z["puan"]):
        if len(secilen) >= 10: break
        if sek.get(x["sektor"], 0) >= 3: continue
        secilen.append(x["sembol"]); sek[x["sektor"]] = sek.get(x["sektor"], 0) + 1
    if not secilen:
        return {"olusturma": bugun, "nakit_orani": 1.0, "pozisyonlar": [], "sektor_dagilimi": {}, "cikanlar": cikanlar,
                "kurallar": KURALLAR, "not": "Şu an kriterleri geçen hisse yok: tamamen nakitte kal."}
    # boyut: her hisse icin tavan = min(%15, risk planinin onerdigi oran); fazlasi nakitte kalir
    cap = {s_: min(0.15, by[s_]["risk_plani"]["onerilen_pozisyon_orani"]) for s_ in secilen}
    kalan = min(0.90, sum(cap.values()))
    ters = {s_: 1 / max(by[s_]["gostergeler"].get("vol_yillik") or 0.4, 0.15) for s_ in secilen}
    w, acik = {}, set(secilen)
    for _ in range(12):
        if not acik or kalan <= 1e-9: break
        tt = sum(ters[k] for k in acik)
        pay = {k: kalan * ters[k] / tt for k in acik}
        tasan = [k for k in acik if pay[k] >= cap[k] - 1e-12]
        if not tasan:
            w.update(pay); break
        for k in tasan:
            w[k] = cap[k]; kalan -= cap[k]; acik.discard(k)
    poz = []
    for s_ in secilen:
        x = by[s_]; o = eski.get(s_, {})
        giris = o.get("giris_fiyati", x["fiyat"])
        poz.append({"sembol": s_, "ad": x["ad"], "sektor": x["sektor"], "agirlik": round(w[s_], 4),
                    "giris_tarihi": o.get("giris_tarihi", bugun), "giris_fiyati": giris,
                    "fiyat": x["fiyat"], "getiri": round(x["fiyat"] / giris - 1, 4),
                    "hedef": round(x["adil_deger"]["adil_deger"], 2), "zarar_kes": x["risk_plani"]["zarar_kes"],
                    "puan": x["puan"], "sinif": x["sinif"], "ozet": x["ozet"]})
    poz.sort(key=lambda z: -z["agirlik"])
    sd = {}
    for q in poz: sd[q["sektor"]] = round(sd.get(q["sektor"], 0) + q["agirlik"], 4)
    return {"olusturma": bugun, "nakit_orani": round(1 - sum(q["agirlik"] for q in poz), 4),
            "pozisyonlar": poz, "sektor_dagilimi": sd, "cikanlar": cikanlar, "kurallar": KURALLAR}

def yz_yorum(portfoy, tuzak_sayisi):
    """Opsiyonel: ANTHROPIC_API_KEY varsa Claude'a portfoyu elestirtir. Yoksa None."""
    anahtar = os.environ.get("ANTHROPIC_API_KEY")
    if not anahtar: return None
    import urllib.request
    veri = {"nakit_orani": portfoy["nakit_orani"], "elenen_tuzak_hisse_sayisi": tuzak_sayisi,
            "sektor_dagilimi": portfoy.get("sektor_dagilimi"), "sistem_sinyalleri": portfoy.get("sinyal_ozeti"),
            "pozisyonlar": [{k: p[k] for k in ("sembol", "sektor", "agirlik", "puan", "getiri", "ozet")} for p in portfoy["pozisyonlar"]]}
    istek = ("Aşağıdaki BIST model portföyü bir kural tabanlı sistem üretti. SADECE verilen verilere dayan, "
             "yeni rakam veya haber uydurma. Türkçe, en fazla 230 kelime yaz: (1) portföyün genel riski ve yoğunlaşma, "
             "(2) en zayıf 2 pozisyon ve neden, (3) 'sistem_sinyalleri' içindeki AL ve SAT sinyallerini önem sırasına koy, her biri için tek cümlelik gerekçe yaz (yeni sinyal ÜRETME), "
             "(4) elle doğrulanması gereken noktalar (AKD, takas, KAP). "
             "Getiri garantisi verme, al-sat emri verme.\n\n" + json.dumps(veri, ensure_ascii=False))
    try:
        r = urllib.request.Request("https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": "claude-sonnet-5-5", "max_tokens": 700,
                             "messages": [{"role": "user", "content": istek}]}).encode(),
            headers={"content-type": "application/json", "x-api-key": anahtar, "anthropic-version": "2023-06-01"})
        j = json.load(urllib.request.urlopen(r, timeout=60))
        return "".join(b.get("text", "") for b in j.get("content", []))
    except Exception as e:
        print("YZ yorumu alinamadi:", e); return None


# ---------------- ILERIYE DONUK TEST (kagit uzerinde takip) ----------------
def bist_seviye():
    try:
        import yfinance as yf
        h = yf.Ticker("XU100.IS").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if len(h) else None
    except Exception:
        return None

def performans_guncelle(onceki, portfoy, sonuc, bist, bugun):
    """Model portfoyun BIST 100'e karsi performansini her calistirmada gunceller (gercek emir yok, kagit uzerinde)."""
    st = onceki or {}
    seri = list(st.get("seri", []))
    model = seri[-1]["model"] if seri else 100.0
    bist_i = seri[-1]["bist"] if seri else 100.0
    by = {x["sembol"]: x for x in sonuc}
    if seri and st.get("agirliklar"):
        ret = 0.0
        for s_, w in st["agirliklar"].items():
            x, p0 = by.get(s_), st.get("fiyatlar", {}).get(s_)
            if x and p0: ret += w * (x["fiyat"] / p0 - 1)
        model *= 1 + ret
        if bist and st.get("bist_son"): bist_i *= bist / st["bist_son"]
    nokta = {"t": bugun, "model": round(model, 2), "bist": round(bist_i, 2)}
    if seri and seri[-1]["t"] == bugun: seri[-1] = nokta
    else: seri.append(nokta)
    return {"baslangic": st.get("baslangic", bugun), "seri": seri[-400:],
            "agirliklar": {q["sembol"]: q["agirlik"] for q in portfoy["pozisyonlar"]},
            "fiyatlar": {q["sembol"]: q["fiyat"] for q in portfoy["pozisyonlar"]},
            "bist_son": bist or st.get("bist_son")}

def sinyal_kaydi(onceki, sonuc, bist, bugun):
    """Her AL sinyalini kaydeder; sonraki calistirmalarda getirisini BIST 100 ile kiyaslar."""
    liste = list(onceki or [])
    bu = dt.date.fromisoformat(bugun)
    yeni = {e["sembol"] for e in liste if (bu - dt.date.fromisoformat(e["tarih"])).days < 10}
    for x in sonuc:
        if x["sinyal"]["aksiyon"].startswith("AL") and x["sembol"] not in yeni:
            liste.append({"tarih": bugun, "sembol": x["sembol"], "fiyat": x["fiyat"], "bist": bist})
    liste = liste[-300:]
    by = {x["sembol"]: x for x in sonuc}
    for e in liste:
        x = by.get(e["sembol"])
        e["yas"] = (bu - dt.date.fromisoformat(e["tarih"])).days
        if x:
            e["getiri"] = round(x["fiyat"] / e["fiyat"] - 1, 4)
            e["bist_getiri"] = round(bist / e["bist"] - 1, 4) if bist and e.get("bist") else None
    olgun = [e for e in liste if e["yas"] >= 7 and "getiri" in e]
    ort = lambda a: round(sum(a) / len(a), 4) if a else None
    ozet = {"toplam": len(liste), "olgun": len(olgun),
            "ort_getiri": ort([e["getiri"] for e in olgun]),
            "ort_bist": ort([e["bist_getiri"] for e in olgun if e.get("bist_getiri") is not None]),
            "kazanan_orani": round(sum(1 for e in olgun if e["getiri"] > 0) / len(olgun), 3) if olgun else None}
    return liste, ozet


def evren_yukle():
    """BIST'in tum hisselerini bulur: mynet listesi -> repodaki JSON dosyalari -> hisseler.txt (en genisi secilir)."""
    kok = os.path.dirname(os.path.abspath(__file__))
    kay = {}
    try:
        req = urllib.request.Request("https://finans.mynet.com/borsa/hisseler/", headers={"User-Agent": "Mozilla/5.0"})
        html = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "ignore")
        kay["mynet"] = sorted({k.upper() for k in re.findall(r"/borsa/hisseler/([a-z0-9]{3,7})-", html)})
    except Exception as e:
        print("mynet evreni alinamadi:", type(e).__name__)
    for ad in ("fiyat.json", "bist.json"):
        try:
            j = json.load(open(os.path.join(kok, ad), encoding="utf-8"))
        except Exception:
            continue
        bul = set()
        def gez(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    if re.fullmatch(r"[A-Z][A-Z0-9]{2,5}", str(k)) and isinstance(v, (dict, list)): bul.add(k)
                    if str(k).lower() in ("kod", "sembol", "symbol", "ticker", "hisse", "code") and isinstance(v, str) and re.fullmatch(r"[A-Z][A-Z0-9]{2,5}", v): bul.add(v)
                    gez(v)
            elif isinstance(x, list):
                for y in x: gez(y)
        gez(j)
        if bul: kay[ad] = sorted(bul)
    try:
        kay["hisseler.txt"] = [x.strip().upper() for x in open(os.path.join(kok, "hisseler.txt"), encoding="utf-8") if x.strip() and not x.startswith("#")]
    except Exception:
        pass
    if not kay: return []
    en = max(kay, key=lambda k: len(kay[k]))
    haric = {"ISATR", "ISBTR", "ISKUR", "BUCIMR"}
    liste = [k for k in kay[en] if not k[-1].isdigit() and k not in haric]
    print("evren:", len(liste), "hisse, kaynak:", en, {k: len(v) for k, v in kay.items()})
    return liste

def main():
    semboller = evren_yukle()
    USDTRY[0] = kur_al()
    print("USDTRY:", USDTRY[0])
    hamlar, hatali = [], []
    for s in semboller:
        time.sleep(0.15)
        try:
            df, info, fin = veri_al(s)
            m = ham(s, df, info, fin)
            (hamlar if m else hatali).append(m if m else s)
        except Exception as e:
            hatali.append(s)
    haber, haber_ozet = None, None
    try:
        hj = json.load(open("haber.json", encoding="utf-8"))
        haber, haber_ozet = hj.get("hisseler"), {"guncelleme": hj.get("guncelleme"), "kaynaklar": hj.get("kaynaklar"), "yz_aktif": hj.get("yz_aktif")}
    except Exception:
        pass
    sonuc = analiz_et(hamlar, haber) if hamlar else []
    onceki, onceki_j = None, {}
    try:
        onceki_j = json.load(open("analiz.json", encoding="utf-8"))
        onceki = onceki_j.get("model_portfoy")
    except Exception:
        pass
    bugun = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    portfoy = model_portfoy(sonuc, onceki, bugun)
    pozisyon_sinyalleri(sonuc, portfoy)
    sinyal_ozeti = {
        "yesil": sum(1 for x in sonuc if x["sinyal"]["renk"] == "yeşil"), "sari": sum(1 for x in sonuc if x["sinyal"]["renk"] == "sarı"),
        "kirmizi": sum(1 for x in sonuc if x["sinyal"]["renk"] == "kırmızı"), "gri": sum(1 for x in sonuc if x["sinyal"]["renk"] == "gri"),
        "al": [x["sembol"] for x in sonuc if x["sinyal"]["aksiyon"].startswith("AL")],
        "sat": [x["sembol"] for x in sonuc if x["sinyal"]["aksiyon"].startswith("SAT")]}
    portfoy["sinyal_ozeti"] = sinyal_ozeti
    bist = bist_seviye()
    performans = performans_guncelle(onceki_j.get("performans"), portfoy, sonuc, bist, bugun)
    kayit, kayit_ozeti = sinyal_kaydi(onceki_j.get("sinyal_kaydi"), sonuc, bist, bugun)
    yz = yz_yorum(portfoy, sum(1 for x in sonuc if x["sinif"] == "Tuzak şüphesi")) if portfoy["pozisyonlar"] else None
    cikti = {
        "guncelleme": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "kaynak": "Yahoo Finance (BIST fiyatları gecikmeli, temel veriler bildirim tarihine bağlı)",
        "uyari": "Yatırım tavsiyesi değildir. Garanti getiri vermez. Karar öncesi KAP raporlarını kontrol edin.",
        "taranan": len(hamlar), "veri_alinamayan": hatali,
        "haber_durumu": haber_ozet,
        "sinyal_ozeti": sinyal_ozeti,
        "performans": performans, "sinyal_kaydi": kayit, "sinyal_kaydi_ozeti": kayit_ozeti,
        "model_portfoy": portfoy,
        "yz_yorum": yz or "Yapay zeka yorumu kapalı (API anahtarı yok). Aşağıdaki özetler kural tabanlıdır.",
        "yz_aktif": bool(yz),
        "hisseler": sonuc,
    }
    with open("analiz.json", "w", encoding="utf-8") as f:
        json.dump(cikti, f, ensure_ascii=False, separators=(",", ":"))
    print("Tamam:", len(hamlar), "hisse,", len(hatali), "veri alinamadi")
    print("TESHIS sembol|sinif|K/D/Z/R|kapsam|FK|PDDD|FDFAV|ROE|BO|CIRO|KAR|tuzaklar|veri_notu")
    for x in sonuc:
        g, M = x["gostergeler"], x["motorlar"]
        fm = lambda v: "-" if v is None else f"{v:.2f}"
        print("TESHIS", "|".join([x["sembol"], x["sinif"], "/".join("-" if M[k] is None else f"{M[k]:.0f}" for k in ("kalite", "deger", "zamanlama", "risk")),
              f"{x['veri_kapsami']:.2f}", fm(g.get("pe")), fm(g.get("pb")), fm(g.get("ev_ebitda")), fm(g.get("roe")), fm(g.get("borc_ozk")),
              fm(g.get("ciro_buyume")), fm(g.get("kar_buyume")), ",".join(t["kod"] for t in x["tuzaklar"]), ";".join(x.get("veri_notu", []))[:80]]))

if __name__ == "__main__":
    main()
