#!/usr/bin/env python3
"""AKILLI BIST SISTEM PRO - analiz motoru.
5 motor: 1 Kalite, 2 Adil Deger, 3 Zamanlama, 4 Risk, 5 Para Akisi.
Cikti: analiz.json  (analiz.html bunu okur)
Veri: Yahoo Finance (BIST ~15 dk gecikmeli, ucretsiz). Eksik veri yuksek puana donusmez."""
import json, os, sys, re, time, traceback, collections, urllib.request, datetime as dt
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


# ================= v19: veri tazeligi =================
INTRA = {}
TATIL = [False]

def tr_simdi():
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)

def beklenen_son_gun():
    """Su an (Turkiye saati) fiyat verisinde en az hangi gunun cubugu bulunmali?"""
    tr = tr_simdi(); gun = np.datetime64(tr.date())
    if tr.weekday() >= 5 or tr.time() < dt.time(10, 30):
        return np.busday_offset(gun, -1 if tr.weekday() < 5 else 0, roll="backward").astype(dt.date)
    return np.busday_offset(gun, 0, roll="backward").astype(dt.date)

def intraday_toplu(semboller, parca=80):
    """Tum hisselerin son 5 gunluk 5 dakikalik verisini toplu ceker (gunluk veri bir gun geri kalirsa tamamlamak icin)."""
    import yfinance as yf
    for i in range(0, len(semboller), parca):
        grup = semboller[i:i + parca]
        try:
            g = yf.download([x + ".IS" for x in grup], period="5d", interval="5m", group_by="ticker", progress=False, threads=True, auto_adjust=False)
            for x in grup:
                try:
                    d = g[x + ".IS"][["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
                    if len(d): INTRA[x] = d
                except Exception:
                    pass
        except Exception as e:
            print("intraday grup alinamadi:", type(e).__name__)

def bosluk_doldur(df, sembol):
    """Gunluk veride eksik kalan (veya yarim kalan) son gunleri 5 dakikalik veriden tamamlar."""
    ia = INTRA.get(sembol)
    if df is None or not len(df) or ia is None or not len(ia): return df, False
    try:
        ix = ia.index.tz_convert("Europe/Istanbul") if ia.index.tz is not None else ia.index
        gun = pd.Series(ix.date, index=ia.index)
        agg = ia.groupby(gun.values).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
        son = df.index[-1].date(); tz = df.index.tz; yapildi = False
        for tarih, r in agg.iterrows():
            if tarih < son: continue
            ts = pd.Timestamp(tarih); ts = ts.tz_localize(tz) if tz is not None else ts
            if tarih == son:
                df.loc[df.index[-1], ["Close", "High", "Low"]] = [r["Close"], max(df["High"].iloc[-1], r["High"]), min(df["Low"].iloc[-1], r["Low"])]
                df.loc[df.index[-1], "Volume"] = max(df["Volume"].iloc[-1], r["Volume"])
            else:
                df.loc[ts, ["Open", "High", "Low", "Close", "Volume"]] = [r["Open"], r["High"], r["Low"], r["Close"], r["Volume"]]
                yapildi = True
        return df.sort_index(), yapildi
    except Exception:
        return df, False

# ---------------- veri ----------------
INFO_ALANLARI = ["trailingPE", "priceToBook", "enterpriseToEbitda", "returnOnEquity", "debtToEquity", "currentRatio", "operatingCashflow", "freeCashflow",
                 "revenueGrowth", "earningsGrowth", "profitMargins", "marketCap", "enterpriseValue", "sector", "industry", "longName", "financialCurrency",
                 "floatShares", "sharesOutstanding", "heldPercentInsiders", "heldPercentInstitutions", "targetMeanPrice", "targetHighPrice", "targetLowPrice",
                 "numberOfAnalystOpinions", "recommendationKey", "dividendRate", "regularMarketPrice", "currentPrice"]
INFO_CACHE = {}
YAVAS = [0.4]     # hisseler arasi bekleme (saniye); hata artarsa yavaslar
ART_ARDA_INFO_HATA = [0]

def info_gecerli(i):
    return isinstance(i, dict) and len(i) >= 8 and (i.get("marketCap") or i.get("sector"))

def info_al(t, sembol):
    """Yahoo sirket bilgisi: 3 deneme -> fast_info -> onbellek (14 gune kadar). Kaynak etiketi doner."""
    for deneme in range(3):
        try:
            i = t.info or {}
            if info_gecerli(i):
                ART_ARDA_INFO_HATA[0] = 0
                INFO_CACHE[sembol] = {"t": dt.date.today().isoformat(), "d": {k: i[k] for k in INFO_ALANLARI if k in i and i[k] is not None}}
                return i, "canli"
        except Exception:
            pass
        time.sleep(2.5 * (deneme + 1))
    ART_ARDA_INFO_HATA[0] += 1
    YAVAS[0] = min(YAVAS[0] * 1.3, 3.0)
    if ART_ARDA_INFO_HATA[0] in (15, 40):
        print("Yahoo info art arda hata veriyor (%d): 60 sn bekleniyor" % ART_ARDA_INFO_HATA[0]); time.sleep(60)
    c = INFO_CACHE.get(sembol)
    if c:
        try:
            yas = (dt.date.today() - dt.date.fromisoformat(c["t"])).days
            if yas <= 14:
                return dict(c["d"]), "onbellek (%d gün eski)" % yas
        except Exception:
            pass
    try:
        fi = t.fast_info
        mc = fi.get("market_cap") if hasattr(fi, "get") else getattr(fi, "market_cap", None)
        sh = fi.get("shares") if hasattr(fi, "get") else getattr(fi, "shares", None)
        if mc: return {"marketCap": float(mc), "sharesOutstanding": float(sh) if sh else None}, "kismi (fast_info)"
    except Exception:
        pass
    return {}, "yok"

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
    info, kaynak = info_al(t, sembol)
    info["_kaynak"] = kaynak
    df, tamam = bosluk_doldur(df, sembol)
    if df is not None and tamam: df.attrs["gunici_tamam"] = True
    return df, info, temel_tablo(t, info)

def _satir(tablo, adlar):
    for a in adlar:
        if tablo is not None and a in tablo.index:
            return tablo.loc[a]
    return None

def temel_tablo(t, info):
    """Bilanco ve gelir tablosundan temel kalemler (Yahoo). Oranlar hazir degil, tablodan hesaplanir."""
    try:
        bs, inc = t.quarterly_balance_sheet, t.quarterly_income_stmt
        eq = _satir(bs, ["Stockholders Equity", "Common Stock Equity"])
        ni = _satir(inc, ["Net Income Common Stockholders", "Net Income"])
        ozk = num(eq.dropna().iloc[0]) if eq is not None and len(eq.dropna()) else None
        nis = ni.dropna() if ni is not None else None
        kar = num(nis.iloc[:4].sum()) if nis is not None and len(nis) >= 4 else None
        def b(adlar):
            sr = _satir(bs, adlar)
            return num(sr.dropna().iloc[0]) if sr is not None and len(sr.dropna()) else None
        yillik, ydonem = [], None
        try:
            ai = _satir(t.income_stmt, ["Net Income Common Stockholders", "Net Income"])
            if ai is not None and len(ai.dropna()):
                sy = ai.dropna(); yillik = [num(x) for x in sy.iloc[:3].values]; ydonem = str(sy.index[0])[:10]
        except Exception:
            pass
        return {"ozkaynak": ozk, "ttm_kar": kar, "fin_para": info.get("financialCurrency"),
                "toplam_varlik": b(["Total Assets"]), "cari_varlik": b(["Current Assets"]), "kv_borc": b(["Current Liabilities"]),
                "toplam_yuk": b(["Total Liabilities Net Minority Interest", "Total Liabilities"]), "toplam_borc": b(["Total Debt"]),
                "nakit": b(["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]),
                "hisse": b(["Ordinary Shares Number", "Share Issued"]),
                "sermaye": b(["Capital Stock", "Common Stock"]), "ydf": b(["Retained Earnings"]), "ek_odenmis": b(["Additional Paid In Capital"]),
                "azinlik": b(["Minority Interest"]),
                "ceyrek_kar": [num(x) for x in nis.iloc[:5].values] if nis is not None else [],
                "ceyrek_donem": str(nis.index[0])[:10] if nis is not None and len(nis) else None,
                "yillik_kar": yillik, "yillik_donem": ydonem}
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
    gunici = bool(getattr(df, "attrs", {}).get("gunici_tamam"))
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
        "son_veri": str(df.index[-1])[:10], "gunici": gunici, "info_kaynak": info.get("_kaynak", "canli"),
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
        "fiyat_info": num(info.get("regularMarketPrice") or info.get("currentPrice")),
        "hedef_ort": num(info.get("targetMeanPrice")), "hedef_yuk": num(info.get("targetHighPrice")),
        "hedef_dus": num(info.get("targetLowPrice")), "analist_sayi": num(info.get("numberOfAnalystOpinions")),
        "oneri": info.get("recommendationKey"),
        "temettu": (lambda dr: dr / fiyat if dr and 0 < dr / fiyat < 0.5 else None)(num(info.get("dividendRate"))),
        "float_hisse": num(info.get("floatShares")), "hisse_info": num(info.get("sharesOutstanding")),
        "ic_pay": num(info.get("heldPercentInsiders")), "kurum_pay": num(info.get("heldPercentInstitutions")),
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
    m["fin"] = fin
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
            "borclanma": "borçlanma aracı", "bolunme": "bölünme/bedelsiz"}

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
        "v": [int(x) if np.isfinite(x) else 0 for x in df["Volume"].tail(130).values], "o": q(df["Open"].tail(130)) if "Open" in df else None, "h": q(h.tail(130)), "l": q(l.tail(130)),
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
        elif x["sinyal"]["aksiyon"] == "PAHALI — alma" or (x["sinyal"]["aksiyon"] == "DİRENÇTE — alma" and (p.get("getiri") or 0) >= 0.05):
            x["sinyal"]["aksiyon"] = "SAT BÖLGESİ (kâr al)"
        elif x["sinyal"]["aksiyon"] == "DİRENÇTE — alma":
            x["sinyal"]["aksiyon"] = "TUT (dirençte, henüz kâr yok)"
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

# ================= v14: sinyal motoru (trend takip, maliyetli geri test), sektor karsilastirma =================
def supertrend_yon(df, n=10, mult=3.0):
    h, l, c = df["High"].values, df["Low"].values, df["Close"].values
    a = atr(df["High"], df["Low"], df["Close"], n).values
    orta = (h + l) / 2
    ust, alt = orta + mult * a, orta - mult * a
    yon = np.ones(len(c)); fu, fl = ust.copy(), alt.copy()
    for i in range(1, len(c)):
        if not np.isfinite(a[i]): yon[i] = yon[i-1]; continue
        fu[i] = ust[i] if (ust[i] < fu[i-1] or c[i-1] > fu[i-1]) else fu[i-1]
        fl[i] = alt[i] if (alt[i] > fl[i-1] or c[i-1] < fl[i-1]) else fl[i-1]
        if yon[i-1] == 1 and c[i] < fl[i]: yon[i] = -1
        elif yon[i-1] == -1 and c[i] > fu[i]: yon[i] = 1
        else: yon[i] = yon[i-1]
    return yon

def strateji_pozisyon(df, ad):
    c, h, l = df["Close"], df["High"], df["Low"]
    if ad == "SuperTrend+EMA50":
        st = supertrend_yon(df); e50 = ema(c, 50).values
        poz = np.zeros(len(c)); acik = 0
        for i in range(len(c)):
            if acik == 0 and st[i] == 1 and c.values[i] > e50[i]: acik = 1
            elif acik == 1 and st[i] == -1: acik = 0
            poz[i] = acik
        return poz
    if ad == "EMA20/50+ADX":
        e20, e50 = ema(c, 20).values, ema(c, 50).values; ax = adx(h, l, c)[0].values
        poz = np.zeros(len(c)); acik = 0
        for i in range(len(c)):
            if acik == 0 and e20[i] > e50[i] and ax[i] > 20: acik = 1
            elif acik == 1 and e20[i] < e50[i]: acik = 0
            poz[i] = acik
        return poz
    if ad == "MACD+EMA100":
        m_ = ema(c, 12) - ema(c, 26); hist = (m_ - ema(m_, 9)).values; e100 = ema(c, 100).values
        poz = np.zeros(len(c)); acik = 0
        for i in range(len(c)):
            if acik == 0 and hist[i] > 0 and c.values[i] > e100[i]: acik = 1
            elif acik == 1 and hist[i] < 0: acik = 0
            poz[i] = acik
        return poz
    if ad == "Donchian 55/20":
        yuk = h.rolling(55).max().shift(1).values; dus = l.rolling(20).min().shift(1).values
        poz = np.zeros(len(c)); acik = 0
        for i in range(len(c)):
            if acik == 0 and np.isfinite(yuk[i]) and c.values[i] > yuk[i]: acik = 1
            elif acik == 1 and np.isfinite(dus[i]) and c.values[i] < dus[i]: acik = 0
            poz[i] = acik
        return poz
    raise ValueError(ad)

STRATEJILER = ["SuperTrend+EMA50", "EMA20/50+ADX", "MACD+EMA100", "Donchian 55/20"]
MALIYET = 0.002   # her islemde (alim ve satim ayri) %0.2: komisyon + fiyat kaymasi varsayimi

def geri_test(df, poz, bas=0):
    """Karar kapanista verilir, islem ertesi gun uygulanir (1 bar gecikme); maliyet dahil, long-only."""
    c = df["Close"].values; r = np.zeros(len(c)); r[1:] = c[1:] / c[:-1] - 1
    p = np.zeros(len(c)); p[1:] = poz[:-1]
    ddeg = np.zeros(len(c)); ddeg[1:] = np.abs(p[1:] - p[:-1])
    net = p * r - MALIYET * ddeg
    net = net[bas:]; bh = r[bas:]
    eq = np.cumprod(1 + net); eqb = np.cumprod(1 + bh)
    dd = (eq / np.maximum.accumulate(eq) - 1).min() if len(eq) else 0
    ddb = (eqb / np.maximum.accumulate(eqb) - 1).min() if len(eqb) else 0
    # islemler
    islem, giris = [], None; pp = p[bas:]; nn = net
    for i in range(len(pp)):
        if pp[i] == 1 and (i == 0 or pp[i-1] == 0): giris = i
        if giris is not None and (pp[i] == 0 and i > 0 and pp[i-1] == 1 or i == len(pp) - 1 and pp[i] == 1):
            islem.append(float(np.prod(1 + nn[giris:i + 1]) - 1)); giris = None
    return {"getiri": float(eq[-1] - 1) if len(eq) else 0.0, "bh": float(eqb[-1] - 1) if len(eqb) else 0.0, "maks_dusus": float(dd), "bh_dusus": float(ddb),
            "islem": len(islem), "kazanan": float(np.mean([x > 0 for x in islem])) if islem else None,
            "ort_islem": float(np.mean(islem)) if islem else None}

def sinyal_motoru_sec(hamlar):
    """Evrendeki tum hisselerde son %40'lik (orneklem disi) donemde 4 trend stratejisini karsilastirir; en iyi risk-ayarli olani secer."""
    sonuc = {a: [] for a in STRATEJILER}
    for m in hamlar:
        df = m.get("_df")
        if df is None or len(df) < 500: continue
        bas = int(len(df) * 0.6)
        for a in STRATEJILER:
            try:
                g = geri_test(df, strateji_pozisyon(df, a), bas)
                if g["islem"] >= 0: sonuc[a].append(g)
            except Exception:
                pass
    tablo = []
    med = lambda x: float(np.median(x)) if len(x) else None
    for a, L in sonuc.items():
        if not L: continue
        calmar = [g["getiri"] / max(abs(g["maks_dusus"]), 0.05) for g in L]
        tablo.append({"ad": a, "hisse": len(L), "medyan_getiri": med([g["getiri"] for g in L]), "medyan_bh": med([g["bh"] for g in L]),
                      "bh_gecen": float(np.mean([g["getiri"] > g["bh"] for g in L])), "medyan_dusus": med([g["maks_dusus"] for g in L]),
                      "medyan_bh_dusus": med([g["bh_dusus"] for g in L]), "medyan_islem": med([g["islem"] for g in L]),
                      "medyan_calmar": med(calmar), "kazanan": med([g["kazanan"] for g in L if g["kazanan"] is not None])})
    if not tablo: return {"secilen": STRATEJILER[0], "adaylar": [], "not": "Karşılaştırma için yeterli veri yok; varsayılan strateji kullanıldı."}
    uygun = [t for t in tablo if (t["medyan_islem"] or 0) <= 10] or tablo   # donemde 10'dan fazla islem = gurultu
    en = max(uygun, key=lambda t: (t["medyan_calmar"] if t["medyan_calmar"] is not None else -9))
    return {"secilen": en["ad"], "adaylar": tablo, "maliyet": MALIYET, "donem": "son %40 (örneklem dışı)",
            "not": "Seçim, tüm hisselerde örneklem dışı dönemin getiri/maks.düşüş oranına göre yapılır; dönemde medyan 10'dan fazla işlem yapan (gürültülü) yöntemler elenir. Geçmiş performans geleceği garanti etmez; trend takip yöntemleri yatay piyasada sık yanlış sinyal verir."}

def hisse_sinyal_motoru(df, ad):
    poz = strateji_pozisyon(df, ad); n = len(df)
    gt = geri_test(df, poz, 0)
    dd = df.index
    gec = np.zeros(n); gec[1:] = poz[:-1]
    isaret, yukari = [], []
    bas = max(n - 130, 1); b0 = None
    for i in range(bas, n):
        if poz[i] == 1 and poz[i-1] == 0: isaret.append({"tarih": str(dd[i])[:10], "tur": "AL", "fiyat": round(float(df["Close"].iloc[i]), 2)})
        if poz[i] == 0 and poz[i-1] == 1: isaret.append({"tarih": str(dd[i])[:10], "tur": "SAT", "fiyat": round(float(df["Close"].iloc[i]), 2)})
        if poz[i] == 1 and b0 is None: b0 = str(dd[i])[:10]
        if poz[i] == 0 and b0 is not None: yukari.append([b0, str(dd[i])[:10]]); b0 = None
    if b0: yukari.append([b0, str(dd[-1])[:10]])
    son = n - 1; k = son
    while k > 0 and poz[k-1] == poz[son]: k -= 1
    gun = son - k + 1
    giris = float(df["Close"].iloc[k]) if poz[son] == 1 else None
    c_ = df["Close"]; e50_, e200_ = float(ema(c_, 50).iloc[-1]), float(ema(c_, 200).iloc[-1]) if len(c_) >= 200 else float("nan")
    asagi = poz[son] == 0 and float(c_.iloc[-1]) < e50_ and (not np.isfinite(e200_) or e50_ < e200_)
    if poz[son] == 1: durum, yon_ = "YUKARI TREND (AL/TUT)", "AL"
    elif asagi: durum, yon_ = "AŞAĞI TREND (SAT/NAKİT)", "SAT"
    else: durum, yon_ = "TREND ONAYI YOK (nakitte bekle: yükseliş onayı gelmedi)", "BEKLE"
    if len(isaret) >= 5: durum += " · ⚠ sık sinyal: yatay/testere piyasa, güvenilirlik düşük"
    taze = gun <= 5
    return {"strateji": ad, "durum": durum, "yon": yon_, "tarih": str(dd[k])[:10], "gun": int(gun), "taze": bool(taze),
            "giris": round(giris, 2) if giris else None, "getiri": round(float(df["Close"].iloc[-1]) / giris - 1, 4) if giris else None,
            "istatistik": {"getiri": round(gt["getiri"], 3), "bh": round(gt["bh"], 3), "islem": gt["islem"],
                           "kazanan": None if gt["kazanan"] is None else round(gt["kazanan"], 2), "ort_islem": None if gt["ort_islem"] is None else round(gt["ort_islem"], 3),
                           "maks_dusus": round(gt["maks_dusus"], 3), "bh_dusus": round(gt["bh_dusus"], 3), "yil": round(n / 252, 1)},
            "isaretler": isaret, "yukari": yukari}

def sektor_karsilastirma(sonuc):
    """Her hisseyi (kendisi haric) sektor medyaniyla kiyaslar; <5 hissede tum evren."""
    def al(r):
        f, g = r.get("finansal") or {}, r.get("gostergeler") or {}
        return {"F/K": (g.get("pe") if (g.get("pe") or 0) > 0 else None), "PD/DD": (g.get("pb") if (g.get("pb") or 0) > 0 else None),
                "FD/FAVÖK": (g.get("ev_ebitda") if (g.get("ev_ebitda") or 0) > 0 else None), "ROE": f.get("roe"), "ROA": f.get("roa"),
                "Net kâr marjı": g.get("net_marj"), "Borç/özkaynak": f.get("borc_ozk"), "Cari oran": f.get("cari_oran")}
    DUSUK_IYI = {"F/K", "PD/DD", "FD/FAVÖK", "Borç/özkaynak"}
    veri = {r["sembol"]: al(r) for r in sonuc}
    grup = collections.defaultdict(list)
    for r in sonuc: grup[r["sektor"]].append(r["sembol"])
    for r in sonuc:
        kendi = veri[r["sembol"]]; akran = [s for s in grup[r["sektor"]] if s != r["sembol"]]
        kapsam = r["sektor"] if len(akran) >= 5 else "Tüm BIST"
        havuz = akran if len(akran) >= 5 else [s for s in veri if s != r["sembol"]]
        satir = []
        for k, v in kendi.items():
            vals = [veri[s][k] for s in havuz if veri[s][k] is not None and np.isfinite(veri[s][k])]
            if v is None or len(vals) < 5: continue
            md = float(np.median(vals))
            if k in ("ROE", "ROA", "Net kâr marjı"):
                fark = v - md; et = "iyi (sektör üstü)" if fark > 0.03 else ("kötü (sektör altı)" if fark < -0.03 else "makul (sektöre yakın)")
                gos = round(fark * 100, 1); gtip = "puan"
            else:
                oran = (v / md - 1) if md else 0; gos = round(oran * 100, 0); gtip = "%"
                if k in DUSUK_IYI: et = "iyi (sektörden düşük)" if oran < -0.15 else ("kötü (sektörden yüksek)" if oran > 0.15 else "makul")
                else: et = "iyi (sektör üstü)" if oran > 0.15 else ("kötü (sektör altı)" if oran < -0.15 else "makul")
            yz = k in ("ROE", "ROA", "Net kâr marjı")
            satir.append({"ad": k, "deger": ("%.1f%%" % (v * 100)) if yz else round(float(v), 2), "medyan": ("%.1f%%" % (md * 100)) if yz else round(md, 2), "fark": gos, "tip": gtip, "etiket": et})
        r["sektor_kars"] = {"kapsam": kapsam, "n": len(havuz), "satirlar": satir}


# ================= v16: veri dogrulugu / guncellik denetimi =================
def veri_kontrol(r, m, bugun):
    """Her hisse icin veri kontrolleri; herhangi biri 'hata' ise hisse guvenilir sayilmaz ve sinyal uretilmez."""
    k = []
    def ekle(ad, durum, msg): k.append({"ad": ad, "durum": durum, "mesaj": msg})
    try:
        sd = dt.date.fromisoformat(m["son_veri"]); bek = beklenen_son_gun(); gec = int(np.busday_count(sd, bek))
        ek = " (gün içi veriyle tamamlandı)" if m.get("gunici") else ""
        if gec <= 0: ekle("Fiyat tarihi", "ok", "Son fiyat %s: güncel%s" % (m["son_veri"], ek))
        elif gec == 1: ekle("Fiyat tarihi", "uyari", "Son fiyat %s: beklenen %s'ten 1 işlem günü eski (tatil veya veri gecikmesi)" % (m["son_veri"], bek))
        elif TATIL[0]: ekle("Fiyat tarihi", "uyari", "Son fiyat %s: tüm piyasada veri eski, resmi tatil olabilir" % m["son_veri"])
        else: ekle("Fiyat tarihi", "hata", "Son fiyat %s: beklenen %s'ten %d işlem günü eski, GÜNCEL DEĞİL" % (m["son_veri"], bek, gec))
    except Exception:
        ekle("Fiyat tarihi", "uyari", "Fiyat tarihi okunamadı")
    fi = m.get("fiyat_info")
    if fi and m["fiyat"]:
        d = abs(fi / m["fiyat"] - 1)
        if d > 0.15: ekle("Fiyat çapraz kontrol", "hata", "Fiyat geçmişi %.2f, anlık fiyat %.2f: %%%.0f fark" % (m["fiyat"], fi, d * 100))
        elif d > 0.05: ekle("Fiyat çapraz kontrol", "uyari", "İki fiyat kaynağı %%%.0f farklı (seans içi hareket olabilir)" % (d * 100))
        else: ekle("Fiyat çapraz kontrol", "ok", "Fiyat geçmişi ile anlık fiyat uyumlu")
    else:
        ekle("Fiyat çapraz kontrol", "uyari", "İkinci fiyat kaynağı yok")
    fb = r.get("finansal") or {}
    dn = fb.get("ceyrek_donem")
    if dn:
        try:
            yas = (bugun - dt.date.fromisoformat(dn)).days
            if yas <= 200: ekle("Bilanço dönemi", "ok", "Son bilanço dönemi %s (%d gün önce)" % (dn, yas))
            elif yas <= 330: ekle("Bilanço dönemi", "uyari", "Son bilanço %s: %d gün eski, yeni rapor gelmemiş olabilir" % (dn, yas))
            else: ekle("Bilanço dönemi", "hata", "Son bilanço %s: %d gün eski, temel veriler güncel değil" % (dn, yas))
        except Exception:
            ekle("Bilanço dönemi", "uyari", "Bilanço tarihi okunamadı")
    else:
        ekle("Bilanço dönemi", "uyari", "Bilanço dönemi bulunamadı")
    if fb.get("hisse_uyari"): ekle("Hisse adedi", "uyari", fb["hisse_uyari"])
    else: ekle("Hisse adedi", "ok", "Hisse adedi piyasa değeriyle tutarlı")
    ik = m.get("info_kaynak", "canli")
    if ik == "yok": ekle("Şirket bilgisi", "hata", "Yahoo şirket bilgisi (piyasa değeri, çarpanlar) alınamadı")
    elif ik != "canli": ekle("Şirket bilgisi", "uyari", "Şirket bilgisi %s" % ik)
    else: ekle("Şirket bilgisi", "ok", "Şirket bilgisi canlı alındı")
    if r.get("uyarilar"): ekle("Oran tutarlılığı", "uyari", "; ".join(r["uyarilar"])[:160])
    else: ekle("Oran tutarlılığı", "ok", "F/K ve PD/DD tablodan hesaplanan değerlerle tutarlı")
    kp = r["veri_kapsami"]
    if kp < 0.6: ekle("Veri kapsamı", "hata", "Veri kapsamı %%%.0f: analiz için yetersiz" % (kp * 100))
    elif kp < 0.8: ekle("Veri kapsamı", "uyari", "Veri kapsamı %%%.0f" % (kp * 100))
    else: ekle("Veri kapsamı", "ok", "Veri kapsamı %%%.0f" % (kp * 100))
    guven = "Düşük" if any(x["durum"] == "hata" for x in k) else ("Orta" if any(x["durum"] == "uyari" for x in k) else "Yüksek")
    return k, guven


# ================= v19: zaman dilimleri (gunluk / haftalik / aylik) =================
def yeniden_ornekle(df, kural):
    o = df.resample(kural).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])
    return o

def grafik_seri(d, n, ka, kb):
    c, h, l = d["Close"], d["High"], d["Low"]
    q = lambda ser, k=2: [None if not np.isfinite(x) else round(float(x), k) for x in ser.tail(n).values]
    mid, sd = c.rolling(20, min_periods=5).mean(), c.rolling(20, min_periods=5).std()
    mac = ema(c, 12) - ema(c, 26); sig = ema(mac, 9)
    return {"t": [str(x)[:10] for x in d.index[-n:]], "c": q(c), "o": q(d["Open"]), "h": q(h), "l": q(l),
            "v": [int(x) if np.isfinite(x) else 0 for x in d["Volume"].tail(n).values],
            "e50": q(ema(c, ka)), "e200": q(ema(c, kb)), "bu": q(mid + 2 * sd), "bl": q(mid - 2 * sd), "rsi": q(rsi(c), 1),
            "macd": q(mac, 3), "sig": q(sig, 3), "hist": q(mac - sig, 3)}

def zaman_dilimleri(df):
    """Gunluk, haftalik, aylik ve uzun donem durum ozeti."""
    out = {}
    def ozet(d, ka, kb, ad, degisim_adlari):
        c = d["Close"]; son = float(c.iloc[-1]); ea, eb = float(ema(c, ka).iloc[-1]), float(ema(c, kb).iloc[-1])
        if son > ea > eb: tr = "Yükselen trend"
        elif son < ea < eb: tr = "Düşen trend"
        elif son > eb: tr = "Yatay, uzun ortalama üstünde"
        else: tr = "Yatay, uzun ortalama altında"
        mac = ema(c, 12) - ema(c, 26); hist = float((mac - ema(mac, 9)).iloc[-1]); r_ = float(rsi(c).iloc[-1]); r_ = r_ if np.isfinite(r_) else 50.0
        ch = {}
        for k, n in degisim_adlari.items():
            if len(c) > n: ch[k] = round(son / float(c.iloc[-1 - n]) - 1, 4)
        puan = (1 if son > ea else -1) + (1 if ea > eb else -1) + (1 if hist > 0 else -1) + (0.5 if r_ > 50 else -0.5)
        out[ad] = {"trend": tr, "rsi": round(r_, 1), "macd": "pozitif" if hist > 0 else "negatif", "degisim": ch,
                   "yon": "Olumlu" if puan >= 2 else ("Olumsuz" if puan <= -2 else "Nötr"), "kisa_ema": ka, "uzun_ema": kb}
    ozet(df, 20, 50, "gunluk", {"1g": 1, "1h": 5, "1a": 21})
    hf = yeniden_ornekle(df, "W-FRI")
    if len(hf) > 60: ozet(hf, 20, 50, "haftalik", {"1h": 1, "1a": 4, "3a": 13})
    try:
        ay = yeniden_ornekle(df, "ME")
    except Exception:
        ay = yeniden_ornekle(df, "M")
    if len(ay) > 24: ozet(ay, 10, 20, "aylik", {"1a": 1, "6a": 6, "1y": 12})
    c = df["Close"]; son = float(c.iloc[-1])
    uz = {}
    for ad, n in (("1 yıl", 252), ("3 yıl", 756), ("5 yıl", 1250)):
        if len(c) > n: uz[ad] = round(son / float(c.iloc[-1 - n]) - 1, 4)
    out["uzun"] = {"getiriler": uz, "zirveye_uzaklik": round(son / float(c.max()) - 1, 4), "dipten_uzaklik": round(son / float(c.min()) - 1, 4), "veri_yil": round(len(c) / 252, 1)}
    return out


# ================= v20: guvenli JSON yazimi =================
def temizle(x):
    """NaN/sonsuz degerleri null yapar (tarayici JSON.parse NaN'i okuyamaz)."""
    if isinstance(x, dict): return {k: temizle(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [temizle(v) for v in x]
    if isinstance(x, (np.floating, float)): return None if not np.isfinite(x) else float(x)
    if isinstance(x, np.integer): return int(x)
    if isinstance(x, np.bool_): return bool(x)
    return x

def guvenli_yaz(yol, veri, min_hisse_orani=None, eski_say=None, say=None):
    """Gecici dosyaya yazar, sıkı JSON olarak geri okuyup dogrular, ancak o zaman asil dosyanin yerine koyar."""
    def kotu(c): raise ValueError("gecersiz sabit " + c)
    tmp = yol + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(temizle(veri), f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        with open(tmp, "r", encoding="utf-8") as f:
            json.load(f, parse_constant=kotu)
        if min_hisse_orani and eski_say and say is not None and say < eski_say * min_hisse_orani:
            print("%s YAZILMADI: yeni veri yetersiz (%d hisse, eski %d)" % (yol, say, eski_say)); os.remove(tmp); return False
        os.replace(tmp, yol); return True
    except Exception as e:
        print("%s YAZILAMADI (eski dosya korundu): %s %s" % (yol, type(e).__name__, str(e)[:100]))
        try: os.remove(tmp)
        except Exception: pass
        return False

EK_HATA = collections.Counter()

def _adim(r, anahtar, fn):
    """Ek analiz adimi: biri patlarsa digerleri etkilenmez, hata ozetlenir."""
    try:
        r[anahtar] = fn()
    except Exception as e:
        r[anahtar] = None
        r.setdefault("ek_hata", []).append(anahtar)
        tb = traceback.extract_tb(e.__traceback__)[-1]
        EK_HATA[(anahtar, type(e).__name__, str(e)[:70], "%s:%d" % (tb.name, tb.lineno))] += 1

def analiz_et(hamlar, haber=None, secim=None):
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
                try:
                    r["grafik"]["H"] = grafik_seri(yeniden_ornekle(m["_df"], "W-FRI"), 104, 20, 50)
                    try: ay_ = yeniden_ornekle(m["_df"], "ME")
                    except Exception: ay_ = yeniden_ornekle(m["_df"], "M")
                    r["grafik"]["A"] = grafik_seri(ay_, 60, 10, 20)
                except Exception as e:
                    EK_HATA[("grafik_tf", type(e).__name__, str(e)[:70], "analiz_et")] += 1
            except Exception as e:
                print("seviye hesaplanamadi", r["sembol"], type(e).__name__)
        r["sinyal"] = sinyal_uret(r)
        r["gunluk_hacim"] = m["gunluk_tl_hacim"]; r["pd"] = m["piyasa_degeri"]
        _adim(r, "finansal", lambda: finansal_blok(m))
        if not r.get("finansal"): r["finansal"] = {}
        fb = r["finansal"]
        if r.get("detay") and fb:
            r["detay"]["net_kar_12ay"] = fb.get("net_kar_12ay"); r["detay"]["ozkaynak"] = fb.get("ozkaynak")
        _adim(r, "zaman_dilimleri", lambda: zaman_dilimleri(m["_df"]))
        _adim(r, "bilanco_etiketleri", lambda: bilanco_etiketleri(fb))
        _adim(r, "korku_hirs", lambda: korku_hirs(m["_df"]))
        _adim(r, "makul_dip_tepe", lambda: makul_dip_tepe(m["_df"], m["fiyat"]))
        _adim(r, "teknik_sinyal", lambda: teknik_isaretler(m["_df"]))
        _adim(r, "ucuz", lambda: ucuz_mu(r, fb))
        _adim(r, "vade", lambda: vade_gorunumu(r, m, r["detay"] or {}, fb, r.get("korku_hirs")))
        _adim(r, "saglik_karti", lambda: saglik_karti(r))
        _adim(r, "sinyal_motoru", lambda: hisse_sinyal_motoru(m["_df"], (secim or {}).get("secilen", STRATEJILER[0])))
        r["hacim"] = {"gunluk_tl": m["gunluk_tl_hacim"], "oran": m["hacim_orani"], "cmf": m["cmf20"]}
        try:
            r["veri_kontrol"], r["guvenilirlik"] = veri_kontrol(r, m, dt.date.today())
        except Exception as e:
            r["veri_kontrol"], r["guvenilirlik"] = [], "Orta"
            EK_HATA[("veri_kontrol", type(e).__name__, str(e)[:70], "analiz_et")] += 1
        if r["guvenilirlik"] == "Düşük":
            r["veri_notu"] = [x["mesaj"] for x in r["veri_kontrol"] if x["durum"] == "hata"] + r.get("veri_notu", [])
            r["sinif"] = "Veri yetersiz"
            r["sinyal"] = sinyal_uret(r)
        _adim(r, "rapor", lambda: rapor_yaz(r, m))
    try:
        sektor_karsilastirma(sonuc)
    except Exception as e:
        EK_HATA[("sektor_kars", type(e).__name__, str(e)[:70], "analiz_et")] += 1
    for i_, x_ in enumerate(sorted([z for z in sonuc if z.get("pd")], key=lambda z: -z["pd"])): x_["pd_sira"] = i_ + 1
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
    "Yeni giriş için puan ≥60; mevcut hisse puanı 55'in altına düşerse, 'Uzak dur', 'Tuzak şüphesi' veya 'Veri yetersiz' olursa çıkarılır (gereksiz al-sat olmasın diye aksi halde korunur)",
]

# ================= v11: finansal blok, NCAV, korku/hirs, vade gorunumu, ucuz mu, rapor, havuz =================
def finansal_blok(m):
    f = m.get("fin") or {}
    para = f.get("fin_para") or "TRY"
    carp = 1.0 if para == "TRY" else (USDTRY[0] if para == "USD" and USDTRY[0] else None)
    p, mc = m["fiyat"], m["piyasa_degeri"]
    g = lambda k: f.get(k)
    tl = lambda x: None if x is None or carp is None else round(x * carp)
    rt = lambda a, b: round(a / b, 4) if a is not None and b not in (None, 0) else None
    ozk, kar = g("ozkaynak"), g("ttm_kar")
    nb = (g("toplam_borc") - g("nakit")) if g("toplam_borc") is not None and g("nakit") is not None else None
    out = {"para": para, "piyasa_degeri": mc, "net_kar_12ay": tl(kar), "ozkaynak": tl(ozk), "toplam_varlik": tl(g("toplam_varlik")),
           "toplam_borc": tl(g("toplam_borc")), "nakit": tl(g("nakit")), "net_borc": tl(nb), "cari_varlik": tl(g("cari_varlik")),
           "kv_borc": tl(g("kv_borc")), "ceyrek_kar": [tl(x) for x in (g("ceyrek_kar") or [])], "ceyrek_donem": g("ceyrek_donem"),
           "yillik_kar": [tl(x) for x in (g("yillik_kar") or [])], "yillik_donem": g("yillik_donem")}
    out["roe"] = rt(kar, ozk); out["roa"] = rt(kar, g("toplam_varlik"))
    out["borc_ozk"] = rt(g("toplam_borc"), ozk)
    out["cari_oran"] = rt(g("cari_varlik"), g("kv_borc")); out["nakit_orani"] = rt(g("nakit"), g("kv_borc"))
    out["nakit_akis_kvb"] = rt(m["faal_nakit"], g("kv_borc")) if para == "TRY" else None
    pe, kb = m["pe"], m["kar_buyume"]
    out["peg"] = round(pe / (kb * 100), 2) if pe and pe > 0 and kb and 0.05 <= kb <= 1.5 else None
    out["atr"] = round(m["atr"], 3) if m["atr"] else None; out["atr_yuzde"] = rt(m["atr"], p)
    sh_mc = (mc / p) if (mc and p) else None
    sh_st = g("hisse") or m.get("hisse_info")
    sh0 = sh_mc or sh_st
    if sh_mc and sh_st and abs(sh_st / sh_mc - 1) > 0.2:
        out["hisse_uyari"] = "Yahoo hisse adedi tutarsız (%.0f kat); piyasa değeri/fiyattan hesaplandı" % (sh_st / sh_mc)
    ydf, serm = g("ydf"), g("sermaye")
    yed = (ozk - serm - ydf) if None not in (ozk, serm, ydf) else None
    out["sermaye_yapisi"] = {"odenmis_sermaye": tl(serm), "gecmis_yil_karlari": tl(ydf), "yedekler_diger": tl(yed), "ozkaynak": tl(ozk),
        "hisse_adedi": sh0, "halka_aciklik": round(m["float_hisse"] / m["hisse_info"], 4) if m.get("float_hisse") and m.get("hisse_info") else None,
        "icerdekiler": m.get("ic_pay"), "kurumsal": m.get("kurum_pay"),
        "nominal_hisse_basi": round(serm / sh0, 2) if serm and sh0 else None}
    ca, ty = g("cari_varlik"), g("toplam_yuk")
    sh = sh0
    if ca is not None and ty is not None and sh and carp:
        ncav = (ca - ty) * carp; ps = ncav / sh
        out.update({"ncav": round(ncav), "ncav_hisse": round(ps, 2), "ncav_oran": round(p / ps, 2) if ps > 0 else None,
                    "ncav_uygun": bool(ps > 0 and p < ps * 0.67)})
    return out

def bilanco_etiketleri(fb):
    e = []
    c = [x for x in (fb.get("ceyrek_kar") or []) if x is not None]; y = [x for x in (fb.get("yillik_kar") or []) if x is not None]
    d = fb.get("ceyrek_donem")
    if c:
        e.append({"t": "kar" if c[0] > 0 else "zarar", "m": "Son bilançoda (%s) %s açıkladı" % (d, "KÂR" if c[0] > 0 else "ZARAR")})
        if len(c) > 1 and c[0] > 0 and c[1] < 0: e.append({"t": "donus", "m": "ZARARDAN KÂRA GEÇTİ (önceki çeyrek zarardı)"})
        if len(c) > 1 and c[0] < 0 and c[1] > 0: e.append({"t": "dusus", "m": "KÂRDAN ZARARA DÜŞTÜ (önceki çeyrek kârdı)"})
        if len(c) > 4 and c[4] is not None:
            if c[0] > 0 and c[4] < 0: e.append({"t": "donus", "m": "Geçen yıl aynı çeyrekte zarardı, bu yıl kâr"})
            elif c[0] > 0 and c[4] > 0 and c[0] > c[4] * 1.2: e.append({"t": "artis", "m": "Kâr geçen yılın aynı çeyreğine göre belirgin arttı"})
    if len(y) > 1 and y[0] > 0 and y[1] < 0: e.append({"t": "donus", "m": "Yıllık bazda zarardan kâra geçti"})
    return e

def korku_hirs(df):
    c = df["Close"]
    ret = c.pct_change()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std()
    mn, mx = c.rolling(252, min_periods=60).min(), c.rolling(252, min_periods=60).max()
    comp = pd.concat({
        "RSI": rsi(c),
        "Bollinger": ((c - (mid - 2 * sd)) / (4 * sd)).clip(0, 1) * 100,
        "52h aralık": ((c - mn) / (mx - mn)).clip(0, 1) * 100,
        "SMA200 sapması": ((c / c.rolling(200, min_periods=100).mean() - 0.8) / 0.4).clip(0, 1) * 100,
        "20g momentum": ((c.pct_change(20) + 0.15) / 0.30).clip(0, 1) * 100,
        "Oynaklık": ((1.5 - ret.rolling(20).std() / ret.rolling(120, min_periods=60).std()) / 0.8).clip(0, 1) * 100}, axis=1)
    skor = comp.mean(axis=1, skipna=True)
    son = float(skor.iloc[-1])
    et = "Aşırı korku" if son < 25 else "Korku" if son < 45 else "Nötr" if son <= 55 else "Coşku" if son <= 75 else "Aşırı coşku"
    return {"deger": round(son), "etiket": et,
            "seri": [None if not np.isfinite(x) else int(round(x)) for x in skor.tail(130).values],
            "bilesenler": {k: (None if not np.isfinite(v) else int(round(v))) for k, v in comp.iloc[-1].items()}}

def makul_dip_tepe(df, p):
    out = {}
    for ad, n in (("52h", 252), ("3y", 756)):
        h, l = df["High"].tail(n), df["Low"].tail(n)
        if len(h) < 120: continue
        dip, tepe = float(l.min()), float(h.max())
        if tepe <= dip: continue
        konum = (p - dip) / (tepe - dip)
        orta = dip + (tepe - dip) * 0.5
        yorum = ("dibe çok yakın (ucuz bölge)" if konum < 0.2 else "makul bölgenin altında" if konum < 0.38 else
                 "makul bölgede" if konum <= 0.62 else "makul bölgenin üstünde" if konum <= 0.8 else "tepeye yakın (pahalı bölge)")
        out[ad] = {"dip": round(dip, 2), "tepe": round(tepe, 2), "makul": round(orta, 2),
                   "bolge": [round(dip + (tepe - dip) * 0.382, 2), round(dip + (tepe - dip) * 0.618, 2)],
                   "konum": round(konum, 3), "fark": round(p / orta - 1, 4), "yorum": yorum}
    return out

def teknik_isaretler(df):
    c = df["Close"]; e21, e50 = ema(c, 21), ema(c, 50)
    mac = ema(c, 12) - ema(c, 26); hist = mac - ema(mac, 9); r_ = rsi(c)
    n = len(c); bas = max(n - 130, 6); out = []; son = {}
    def ekle(i, tur):
        if i - son.get(tur, -99) >= 6:
            son[tur] = i
            out.append({"tarih": str(c.index[i])[:10], "tur": tur, "fiyat": round(float(c.iloc[i]), 2)})
    for i in range(bas, n):
        if hist.iloc[i-1] <= 0 < hist.iloc[i] and c.iloc[i] > e50.iloc[i]: ekle(i, "AL")
        elif r_.iloc[i-1] < 30 <= r_.iloc[i] and c.iloc[i] > e21.iloc[i]: ekle(i, "AL")
        if hist.iloc[i-1] >= 0 > hist.iloc[i] and c.iloc[i] < e21.iloc[i]: ekle(i, "SAT")
        elif r_.iloc[i-1] > 70 >= r_.iloc[i] and c.iloc[i] < e21.iloc[i]: ekle(i, "SAT")
        if c.iloc[i-2] < e50.iloc[i-2] and c.iloc[i-1] >= e50.iloc[i-1] and c.iloc[i] > e50.iloc[i] and e50.iloc[i] >= e50.iloc[i-5]: ekle(i, "TREND_YUKARI")
        if c.iloc[i-2] > e50.iloc[i-2] and c.iloc[i-1] <= e50.iloc[i-1] and c.iloc[i] < e50.iloc[i] and e50.iloc[i] <= e50.iloc[i-5]: ekle(i, "TREND_ASAGI")
    out.sort(key=lambda x: x["tarih"])
    return {"isaretler": out, "son": out[-4:]}

def _yon(s, e=1.5): return "Olumlu" if s >= e else ("Olumsuz" if s <= -e else "Nötr")

def vade_gorunumu(r, m, d, fb, kh):
    p, M, vd = m["fiyat"], r["motorlar"], r.get("adil_deger")
    hb = r.get("haber") or {}
    def topla(l):
        s = sum(x for x, _ in l)
        ney = [("▲ " if x > 0 else "▼ ") + t for x, t in sorted(l, key=lambda z: -abs(z[0])) if x != 0][:4]
        return {"skor": round(s, 1), "yon": _yon(s), "nedenler": ney}
    k, o, u = [], [], []
    mh, mp = m["macd_hist"], m["macd_hist_onceki"]
    if mh is not None and mp is not None:
        k.append((1 if mh > 0 else -1, "MACD histogramı " + ("pozitif" if mh > 0 else "negatif")))
        k.append((0.5 if mh > mp else -0.5, "MACD momentumu " + ("güçleniyor" if mh > mp else "zayıflıyor")))
    if m["rsi"] is not None:
        rs = m["rsi"]
        k.append((1 if rs < 30 else -1 if rs > 70 else 0.5 if rs >= 50 else -0.5, "RSI %.0f (%s)" % (rs, "aşırı satım: tepki ihtimali" if rs < 30 else "aşırı alım: geri çekilme riski" if rs > 70 else "50 üstü" if rs >= 50 else "50 altı")))
    if m["ema20"]: k.append((1 if p > m["ema20"] else -1, "Fiyat EMA20 " + ("üstünde" if p > m["ema20"] else "altında")))
    bp = (d.get("bollinger") or {}).get("pctb")
    if bp is not None and (bp < 0.1 or bp > 0.9): k.append((0.5 if bp < 0.1 else -0.5, "Bollinger %B " + ("alt bantta" if bp < 0.1 else "üst bantta")))
    for f in d.get("formasyonlar", []):
        if "zirve kırılımı" in f: k.append((1.5 if "hacim destekli" in f else 0.7, "20 günlük zirve kırılımı"))
        if "dip kırılımı" in f: k.append((-1.5, "20 günlük dip kırılımı"))
        if "yutan (boğa)" in f or "çekiç" in f: k.append((0.5, "Son mum yükseliş işareti"))
        if "yutan (ayı)" in f: k.append((-0.5, "Son mum düşüş işareti"))
    if kh: k.append((1 if kh["deger"] < 20 else -1 if kh["deger"] > 80 else 0, "Korku/coşku %s (%d)" % (kh["etiket"], kh["deger"])))
    e50, e200 = m["ema50"], m["ema200"]
    if e50 and e200:
        o.append((2 if p > e50 > e200 else -2 if p < e50 < e200 else 0, "Trend " + ("yükselen (fiyat>EMA50>EMA200)" if p > e50 > e200 else "düşen (fiyat<EMA50<EMA200)" if p < e50 < e200 else "karışık")))
        o.append((0.5 if p > e200 else -0.5, "Fiyat EMA200 " + ("üstünde" if p > e200 else "altında")))
    yp = [f for f in d.get("formasyonlar", []) if "yükseliş yapısı" in f or "düşüş yapısı" in f]
    if yp: o.append((1 if "yükseliş" in yp[0] else -1, "Tepe-dip yapısı " + ("yükseliş" if "yükseliş" in yp[0] else "düşüş") + " yönlü"))
    if vd: o.append((1 if vd["iskonto"] >= 0.2 else -1 if vd["iskonto"] <= -0.2 else 0, "Adil değere göre %%%.0f %s" % (abs(vd["iskonto"]) * 100, "iskonto" if vd["iskonto"] > 0 else "prim")))
    if M["kalite"] is not None: o.append((1 if M["kalite"] >= 60 else -1 if M["kalite"] <= 40 else 0, "Kalite skoru %.0f" % M["kalite"]))
    if hb.get("kap_skoru"): o.append((0.5 if hb["kap_skoru"] > 0 else -0.5, "KAP/haber akışı " + ("olumlu" if hb["kap_skoru"] > 0 else "olumsuz")))
    if m["adx"] and m["adx"] > 25 and m["pdi"] is not None: o.append((0.5 if m["pdi"] > m["mdi"] else -0.5, "ADX %.0f: trend güçlü, yön %s" % (m["adx"], "yukarı" if m["pdi"] > m["mdi"] else "aşağı")))
    if M["kalite"] is not None: u.append((2 if M["kalite"] >= 65 else 1 if M["kalite"] >= 55 else -2 if M["kalite"] <= 40 else 0, "Kalite %.0f/100" % M["kalite"]))
    if vd: u.append((2 if vd["iskonto"] >= 0.3 else 1 if vd["iskonto"] >= 0.15 else -2 if vd["iskonto"] <= -0.3 else -1 if vd["iskonto"] <= -0.15 else 0, "Adil değer farkı %%%.0f" % (vd["iskonto"] * 100)))
    if fb.get("roe") is not None: u.append((1 if fb["roe"] >= 0.15 else -1 if fb["roe"] < 0.05 else 0, "ROE %%%.0f" % (fb["roe"] * 100)))
    if fb.get("borc_ozk") is not None and not m["banka"]: u.append((-1 if fb["borc_ozk"] > 1.5 else 0.5 if fb["borc_ozk"] < 0.8 else 0, "Borç/özkaynak %.2f" % fb["borc_ozk"]))
    if m["faal_nakit"] is not None: u.append((1 if m["faal_nakit"] > 0 else -1, "Faaliyet nakit akışı " + ("pozitif" if m["faal_nakit"] > 0 else "negatif")))
    if m["kar_buyume"] is not None: u.append((0.5 if m["kar_buyume"] > 0.2 else -0.5 if m["kar_buyume"] < 0 else 0, "Kâr büyümesi %%%.0f" % (m["kar_buyume"] * 100)))
    if fb.get("ncav_uygun"): u.append((1, "NCAV'ın 2/3'ünün altında (net-net)"))
    if M["risk"] is not None: u.append((1 if M["risk"] >= 60 else -1 if M["risk"] <= 35 else 0, "Risk skoru %.0f" % M["risk"]))
    if m.get("temettu") and m["temettu"] > 0.03: u.append((0.5, "Temettü verimi %%%.1f" % (m["temettu"] * 100)))
    return {"kisa": topla(k), "orta": topla(o), "uzun": topla(u)}

def ucuz_mu(r, fb):
    vd, M, p = r.get("adil_deger"), r["motorlar"], r["fiyat"]
    if not vd: return {"durum": "Belirsiz", "aciklama": "Adil değer hesaplanamadı; ucuz veya pahalı denemez.", "kanit": [], "eksik": []}
    ele = any(t["siddet"] == "ele" for t in r["tuzaklar"])
    ok = [k for k, v in vd["yontemler"].items() if v >= p * 1.15]
    kanit, eksik = [], []
    if vd["iskonto"] >= 0.25: kanit.append("Adil değerin %%%.0f altında" % (vd["iskonto"] * 100))
    else: eksik.append("İskonto %25'in altında")
    if len(ok) >= 2: kanit.append("%d yöntem fiyatın en az %%15 üstünde (%s)" % (len(ok), ", ".join(ok)))
    else: eksik.append("Değerleme yöntemlerinin çoğu iskonto göstermiyor")
    if (M["kalite"] or 0) >= 55: kanit.append("Kalite %.0f" % M["kalite"])
    else: eksik.append("Kalite düşük: ucuzluk 'değer tuzağı' olabilir")
    if (M["risk"] or 0) >= 45: kanit.append("Risk skoru yeterli (%.0f)" % M["risk"])
    else: eksik.append("Risk skoru düşük")
    if ele: eksik.append("Tuzak filtresi 'ele' verdi")
    if r["veri_kapsami"] < 0.8: eksik.append("Veri kapsamı düşük")
    if fb.get("ncav_uygun"): kanit.append("NCAV'ın 2/3'ünün altında (Graham net-net)")
    pb = (r.get("gostergeler") or {}).get("pb")
    if pb and pb < 1: kanit.append("PD/DD %.2f (defter değerinin altında)" % pb)
    if vd["iskonto"] >= 0.25 and not eksik: durum = "UCUZ"
    elif vd["iskonto"] >= 0.15: durum = "Ucuz görünüyor (teyit gerekli)"
    elif vd["iskonto"] <= -0.15: durum = "Pahalı"
    else: durum = "Makul"
    aciklama = {"UCUZ": "Birden fazla yöntem, kalite ve risk filtresi aynı yönde: adil değerinin belirgin altında işlem görüyor.",
                "Ucuz görünüyor (teyit gerekli)": "İskonto var ama şu koşullar sağlanmıyor: " + "; ".join(eksik),
                "Pahalı": "Adil değerinin üzerinde işlem görüyor.", "Makul": "Adil değerine yakın işlem görüyor."}[durum]
    return {"durum": durum, "aciklama": aciklama, "kanit": kanit, "eksik": eksik}

def saglik_karti(r):
    M = r["motorlar"]; hb = r.get("haber") or {}
    return {"genel": r["puan"], "finansal": M["kalite"], "teknik": M["zamanlama"], "deger": M["deger"], "risk": M["risk"],
            "para_akisi": M["para_akisi"], "haber": max(0, min(100, 50 + 10 * hb.get("kap_skoru", 0))), "veri": round(r["veri_kapsami"] * 100)}

def rapor_yaz(r, m):
    fb, d, vd, M = r["finansal"], r.get("detay") or {}, r.get("adil_deger"), r["motorlar"]
    sg, f = r["sinyal"], lambda x, k=0: "—" if x is None else ("%.*f" % (k, x))
    pc = lambda x: "—" if x is None else "%%%.0f" % (x * 100)
    P = []
    P.append("GENEL: %s (%s) %.2f ₺. Sistem sinyali: {AKSIYON} (%s). Sağlık skoru %s/100." % (r["ad"], r["sembol"], r["fiyat"], sg["seviye"], r["puan"]))
    t = "TEMEL: ROE %s, ROA %s, borç/özkaynak %s, cari oran %s, nakit oranı %s." % (pc(fb.get("roe")), pc(fb.get("roa")), f(fb.get("borc_ozk"), 2), f(fb.get("cari_oran"), 2), f(fb.get("nakit_orani"), 2))
    if fb.get("peg"): t += " PEG %.2f." % fb["peg"]
    if r.get("bilanco_etiketleri"): t += " " + "; ".join(x["m"] for x in r["bilanco_etiketleri"][:2]) + "."
    P.append(t)
    u = r.get("ucuz") or {}
    v = "DEĞERLEME: %s." % u.get("durum", "—")
    if vd: v += " Adil değer %.2f ₺ (iskonto %%%.0f)." % (vd["adil_deger"], vd["iskonto"] * 100)
    if fb.get("ncav_oran"): v += " Fiyat/NCAV %.2f." % fb["ncav_oran"]
    mk = (r.get("makul_dip_tepe") or {}).get("52h")
    if mk: v += " 52 haftalık dip-tepe aralığında konum %s: %s (makul %.2f ₺)." % (pc(mk["konum"]), mk["yorum"], mk["makul"])
    P.append(v)
    tk = "TEKNİK: %s, güç %s." % (d.get("trend", "—"), d.get("trend_gucu", "—"))
    if d.get("formasyonlar"): tk += " " + "; ".join(d["formasyonlar"][:3]) + "."
    kh = r.get("korku_hirs")
    if kh: tk += " Korku/coşku: %s (%d/100)." % (kh["etiket"], kh["deger"])
    sv = r.get("seviyeler")
    if sv: tk += " Alım bölgesi %s–%s, satış bölgesi %s–%s, zarar-kes %s." % (sv["alim_bolgesi"][0], sv["alim_bolgesi"][1], sv["satis_bolgesi"][0], sv["satis_bolgesi"][1], sv["uyari_cizgileri"][0]["fiyat"])
    P.append(tk)
    vg = r.get("vade") or {}
    if vg: P.append("VADE: kısa %s, orta %s, uzun %s." % (vg["kisa"]["yon"], vg["orta"]["yon"], vg["uzun"]["yon"]))
    hb = r.get("haber")
    if hb and hb.get("kategoriler"): P.append("HABER/KAP: " + ", ".join(ETIKET_K.get(k, k) for k in hb["kategoriler"] if k != "finansal_rapor") + ".")
    rk = [t_["aciklama"] for t_ in r["tuzaklar"]][:3] + r.get("zayif_yonler", [])[:2]
    if rk: P.append("DİKKAT: " + "; ".join(rk) + ".")
    P.append("Kural tabanlı rapordur; yatırım tavsiyesi değildir. KAP, AKD ve takas bilgisini elle teyit et.")
    return P

def havuz_karsilastirma(sonuc, havuz):
    """Sektor kiyasina ek referans: SAGLAM 50 havuzunun medyani."""
    uye = set(havuz.get("s50", []))
    ref = collections.defaultdict(list)
    for r in sonuc:
        if r["sembol"] in uye and r.get("sektor_kars"):
            for sat in r["sektor_kars"]["satirlar"]:
                v = sat["deger"]
                if isinstance(v, str): v = float(v.strip("%")) / 100
                ref[sat["ad"]].append(v)
    med = {k: float(np.median(v)) for k, v in ref.items() if len(v) >= 5}
    for r in sonuc:
        for sat in (r.get("sektor_kars") or {}).get("satirlar", []):
            if sat["ad"] in med:
                m_ = med[sat["ad"]]; yz = sat["ad"] in ("ROE", "ROA", "Net kâr marjı")
                sat["havuz"] = ("%.1f%%" % (m_ * 100)) if yz else round(m_, 2)

def havuz_olustur(sonuc):
    uygun = [x for x in sonuc if not x["sinyal"]["devre_disi"] and not any(t["siddet"] == "ele" for t in x["tuzaklar"])
             and (x["motorlar"]["kalite"] or 0) >= 55 and (x["motorlar"]["risk"] or 0) >= 50
             and x["veri_kapsami"] >= 0.85 and (x.get("gunluk_hacim") or 0) >= 10e6]
    uygun.sort(key=lambda x: -x["puan"])
    for i, x in enumerate(uygun):
        x["havuz"] = "SAĞLAM 30" if i < 30 else ("SAĞLAM 50" if i < 50 else "SAĞLAM havuz")
    return {"s30": [x["sembol"] for x in uygun[:30]], "s50": [x["sembol"] for x in uygun[:50]], "uygun": len(uygun),
            "olcut": "Devre dışı değil, 'ele' tuzağı yok, kalite ≥55, risk ≥50, veri kapsamı ≥%85, günlük hacim ≥10 Mn ₺; puana göre sıralı"}

def yz_raporlari(sonuc, portfoy, alt):
    anahtar = os.environ.get("ANTHROPIC_API_KEY")
    if not anahtar: return 0
    by = {x["sembol"]: x for x in sonuc}
    ilk = [p["sembol"] for p in portfoy["pozisyonlar"]] + [p["sembol"] for a in alt.values() for p in a["pozisyonlar"]]
    ek = [x["sembol"] for x in sorted(sonuc, key=lambda z: -z["puan"]) if x["sinyal"]["aksiyon"].startswith(("AL", "İZLE")) or (x.get("ucuz") or {}).get("durum") == "UCUZ"]
    liste = list(dict.fromkeys(ilk + ek))[:int(os.environ.get("YZ_RAPOR_MAKS", "12"))]
    n = 0
    for s_ in liste:
        x = by[s_]
        veri = {"hisse": s_, "sinyal": x["sinyal"]["aksiyon"], "puan": x["puan"], "rapor_ozeti": x["rapor"], "ucuz": x["ucuz"]["durum"],
                "vade": {k: v["yon"] for k, v in (x.get("vade") or {}).items()}}
        istek = ("Sen titiz bir BIST analistisin. Verilen kural tabanlı rapora dayanarak 120 kelimeyi geçmeyen Türkçe bir yorum yaz: "
                 "güçlü yönler, zayıf yönler ve izlenecek 2 şey. Veride olmayan rakam veya haber UYDURMA, getiri garantisi verme, al/sat emri verme.\n\n" + json.dumps(veri, ensure_ascii=False))
        try:
            rq = urllib.request.Request("https://api.anthropic.com/v1/messages",
                data=json.dumps({"model": "claude-sonnet-5-5", "max_tokens": 500, "messages": [{"role": "user", "content": istek}]}).encode(),
                headers={"content-type": "application/json", "x-api-key": anahtar, "anthropic-version": "2023-06-01"})
            j = json.load(urllib.request.urlopen(rq, timeout=60))
            x["yz_rapor"] = "".join(b.get("text", "") for b in j.get("content", []))[:1200]; n += 1
        except Exception as e:
            print("YZ rapor alinamadi", s_, type(e).__name__)
    return n


def model_portfoy(sonuc, onceki, bugun, filtre=None, maks=10, siniflar=None, sek_limit=3, cap_ust=0.15):
    by = {x["sembol"]: x for x in sonuc}
    eski = {p["sembol"]: p for p in (onceki or {}).get("pozisyonlar", [])}
    ok_sinif = siniflar or ("Çok güçlü aday", "Güçlü aday", "Kademeli alım bölgesi")
    cikar = {"Uzak dur", "Tuzak şüphesi", "Veri yetersiz"}
    secilen, cikanlar = [], []
    for s_, p in eski.items():
        x = by.get(s_)
        if x and x["puan"] >= 55 and x["sinif"] not in cikar and (filtre is None or filtre(x)):   # cikis esigi 55 (giris 60): gunluk gir-cik olmasin
            secilen.append(s_)
        else:
            sebep = "Hisse taramada yok" if not x else f"Puan {x['puan']}, sınıf '{x['sinif']}'"
            cikanlar.append({"sembol": s_, "sebep": sebep})
    dusen = {c["sembol"] for c in cikanlar}
    sek = {}
    for s_ in secilen: sek[by[s_]["sektor"]] = sek.get(by[s_]["sektor"], 0) + 1
    aday = [x for x in sonuc if x["sinif"] in ok_sinif and (filtre is None or filtre(x)) and x["veri_kapsami"] >= 0.8
            and x["risk_plani"] and x["adil_deger"] and x["puan"] >= 60 and x["sembol"] not in secilen and x["sembol"] not in dusen]
    for x in sorted(aday, key=lambda z: -z["puan"]):
        if len(secilen) >= maks: break
        if sek.get(x["sektor"], 0) >= sek_limit: continue
        secilen.append(x["sembol"]); sek[x["sektor"]] = sek.get(x["sektor"], 0) + 1
    if not secilen:
        return {"olusturma": bugun, "nakit_orani": 1.0, "pozisyonlar": [], "sektor_dagilimi": {}, "cikanlar": cikanlar,
                "kurallar": KURALLAR, "not": "Şu an kriterleri geçen hisse yok: tamamen nakitte kal."}
    # boyut: her hisse icin tavan = min(%15, risk planinin onerdigi oran); fazlasi nakitte kalir
    cap = {s_: min(cap_ust, by[s_]["risk_plani"]["onerilen_pozisyon_orani"]) for s_ in secilen}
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

def veri_sagligi_ozeti(sonuc, alinamayan):
    t = len(sonuc) or 1
    say = lambda ad, d: sum(1 for x in sonuc for c in (x.get("veri_kontrol") or []) if c["ad"] == ad and c["durum"] == d)
    eski_f, eski_b, tut, dus = say("Fiyat tarihi", "hata"), say("Bilanço dönemi", "hata"), say("Fiyat çapraz kontrol", "hata"), sum(1 for x in sonuc if x.get("guvenilirlik") == "Düşük")
    durum = "SORUNLU" if (dus / t > 0.15 or alinamayan / (t + alinamayan) > 0.15) else ("DİKKAT" if dus > 0 or alinamayan > 0 else "SAĞLIKLI")
    return {"calisma": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "toplam": len(sonuc), "veri_alinamayan": alinamayan,
            "eski_fiyat": eski_f, "tutarsiz_fiyat": tut, "eski_bilanco": eski_b, "dusuk_guven": dus,
            "yuksek_guven": sum(1 for x in sonuc if x.get("guvenilirlik") == "Yüksek"), "durum": durum,
            "mesaj": "Güvenilirliği düşük hisseler otomatik olarak devre dışı bırakılır ve sinyal üretilmez."}

def main():
    semboller = evren_yukle()
    USDTRY[0] = kur_al()
    print("USDTRY:", USDTRY[0])
    try:
        import yfinance as _yf
        print("yfinance surum:", getattr(_yf, "__version__", "?"))
        intraday_toplu(semboller)
        print("gun ici veri alinan hisse:", len(INTRA))
    except Exception as e:
        print("gun ici veri alinamadi:", type(e).__name__)
    try:
        INFO_CACHE.update(json.load(open("info_cache.json", encoding="utf-8")))
        print("info onbellegi:", len(INFO_CACHE), "hisse")
    except Exception:
        pass
    hamlar, hatali = [], []
    for s in semboller:
        time.sleep(YAVAS[0])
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
    try:
        bek = beklenen_son_gun()
        dag = collections.Counter(x["son_veri"] for x in hamlar)
        gec_say = sum(1 for x in hamlar if np.busday_count(dt.date.fromisoformat(x["son_veri"]), bek) >= 2)
        TATIL[0] = bool(hamlar) and gec_say / len(hamlar) > 0.8
        print("BEKLENEN SON GUN:", bek, "| TATIL algilandi:", TATIL[0], "| gun ici tamamlanan:", sum(1 for x in hamlar if x.get("gunici")))
        print("SON BAR DAGILIMI:", dict(sorted(dag.items())[-6:]))
    except Exception as e:
        print("tazelik tanisi yapilamadi:", type(e).__name__)
    secim = sinyal_motoru_sec(hamlar) if hamlar else None
    if secim: print("SINYAL MOTORU:", secim["secilen"], [(t["ad"], round(t["medyan_calmar"] or 0, 2)) for t in secim["adaylar"]])
    sonuc = analiz_et(hamlar, haber, secim) if hamlar else []
    onceki, onceki_j = None, {}
    try:
        onceki_j = json.load(open("analiz.json", encoding="utf-8"))
        onceki = onceki_j.get("model_portfoy")
    except Exception:
        pass
    bugun = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    portfoy = model_portfoy(sonuc, onceki, bugun)
    pozisyon_sinyalleri(sonuc, portfoy)
    for x in sonuc:
        if x.get("rapor"): x["rapor"][0] = x["rapor"][0].replace("{AKSIYON}", x["sinyal"]["aksiyon"])
    havuz = havuz_olustur(sonuc)
    try: havuz_karsilastirma(sonuc, havuz)
    except Exception as e: print("havuz karsilastirma yapilamadi:", type(e).__name__)
    onc_alt = onceki_j.get("alt_portfoyler", {})
    SIN_ALT = ("Çok güçlü aday", "Güçlü aday", "Kademeli alım bölgesi", "Takip et")
    alt = {"deger": model_portfoy(sonuc, onc_alt.get("deger"), bugun,
                                  filtre=lambda x: (x.get("ucuz") or {}).get("durum") == "UCUZ" and (x.get("pd_sira") or 999) <= 150,
                                  maks=10, siniflar=SIN_ALT),
           "yan_tahta": model_portfoy(sonuc, onc_alt.get("yan_tahta"), bugun,
                                      filtre=lambda x: (x.get("ucuz") or {}).get("durum") in ("UCUZ", "Ucuz görünüyor (teyit gerekli)")
                                      and (x.get("pd_sira") or 0) > 150 and (x.get("gunluk_hacim") or 0) >= 10e6 and (x["motorlar"]["kalite"] or 0) >= 55,
                                      maks=8, siniflar=SIN_ALT, cap_ust=0.06)}
    alt["deger"]["ad"] = "Değer portföyü"; alt["yan_tahta"]["ad"] = "Yan tahta portföyü"
    kh = [x["korku_hirs"]["deger"] for x in sonuc if x.get("korku_hirs")]
    piyasa_kh = {"deger": round(sum(kh) / len(kh)) if kh else None, "sayi": len(kh),
                 "korku": sum(1 for v in kh if v < 45), "notr": sum(1 for v in kh if 45 <= v <= 55), "cosku": sum(1 for v in kh if v > 55)}
    n_yzr = yz_raporlari(sonuc, portfoy, alt)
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
    vy = sum(1 for x in sonuc if x["sinif"] == "Veri yetersiz"); kotu = len(sonuc) >= 50 and vy / max(len(sonuc), 1) > 0.5
    info_yok = sum(1 for x in hamlar if x.get("info_kaynak") == "yok")
    print("VERI TANISI: %d/%d hisse 'Veri yetersiz'; Yahoo info alinamayan: %d; onbellekten: %d" % (vy, len(sonuc), info_yok, sum(1 for x in hamlar if str(x.get("info_kaynak", "")).startswith("onbellek"))))
    if kotu: print("!!! YAHOO VERISI BOZUK GELDI: analiz.json ve grafik.json YAZILMAYACAK (onceki iyi veri korunur)")
    grafikler = {}
    for x in sonuc:
        if x.get("grafik") and x["sinyal"]["renk"] in ("yeşil", "sarı"):
            grafikler[x["sembol"]] = x["grafik"]; x["grafik_var"] = True
        x["grafik"] = None
        if x["sinyal"]["renk"] in ("kırmızı", "gri"):   # devre disi hisselerde agir alanlar tasinmaz
            x["rapor"] = None; x["teknik_sinyal"] = None; x["seviyeler"] = None
            if x.get("sinyal_motoru"): x["sinyal_motoru"]["isaretler"] = []; x["sinyal_motoru"]["yukari"] = []
            if x.get("korku_hirs"): x["korku_hirs"]["seri"] = None
    try:
        if not kotu: guvenli_yaz("grafik.json", grafikler)
    except Exception as e:
        print("grafik.json yazilamadi:", type(e).__name__)
    cikti = {
        "guncelleme": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "kaynak": "Yahoo Finance (BIST fiyatları gecikmeli, temel veriler bildirim tarihine bağlı)",
        "uyari": "Yatırım tavsiyesi değildir. Garanti getiri vermez. Karar öncesi KAP raporlarını kontrol edin.",
        "taranan": len(hamlar), "veri_alinamayan": hatali,
        "haber_durumu": haber_ozet,
        "sinyal_ozeti": sinyal_ozeti,
        "performans": performans, "sinyal_kaydi": kayit, "sinyal_kaydi_ozeti": kayit_ozeti,
        "veri_sagligi": veri_sagligi_ozeti(sonuc, len(hatali)),
        "sinyal_motoru_secim": secim, "model_portfoy": portfoy, "alt_portfoyler": alt, "havuz": havuz, "piyasa_korku_hirs": piyasa_kh,
        "yz_yorum": yz or "Yapay zeka yorumu kapalı (API anahtarı yok). Aşağıdaki özetler kural tabanlıdır.",
        "yz_aktif": bool(yz),
        "hisseler": sonuc,
    }
    eski = len(onceki_j.get("hisseler", [])) if isinstance(onceki_j, dict) else 0
    yazildi = False if kotu else guvenli_yaz("analiz.json", cikti, 0.5, eski, len(sonuc))
    guvenli_yaz("info_cache.json", INFO_CACHE)
    print("analiz.json:", "yazildi" if yazildi else "ESKI DOSYA KORUNDU", "| hisse:", len(sonuc))
    print("Tamam:", len(hamlar), "hisse,", len(hatali), "veri alinamadi")
    if EK_HATA:
        print("EK-HATA OZETI (adim, hata, mesaj, yer): toplam", sum(EK_HATA.values()))
        for (ad, tip, msg, yer), say in EK_HATA.most_common(6): print("EK-HATA", say, "x", ad, tip, msg, yer)
    else:
        print("EK-HATA OZETI: hata yok")
    print("TESHIS sembol|sinif|K/D/Z/R|kapsam|FK|PDDD|FDFAV|ROE|BO|CIRO|KAR|tuzaklar|veri_notu")
    for x in sonuc:
        g, M = x["gostergeler"], x["motorlar"]
        fm = lambda v: "-" if v is None else f"{v:.2f}"
        print("TESHIS", "|".join([x["sembol"], x["sinif"], "/".join("-" if M[k] is None else f"{M[k]:.0f}" for k in ("kalite", "deger", "zamanlama", "risk")),
              f"{x['veri_kapsami']:.2f}", fm(g.get("pe")), fm(g.get("pb")), fm(g.get("ev_ebitda")), fm(g.get("roe")), fm(g.get("borc_ozk")),
              fm(g.get("ciro_buyume")), fm(g.get("kar_buyume")), ",".join(t["kod"] for t in x["tuzaklar"]), ";".join(x.get("veri_notu", []))[:80]]))

if __name__ == "__main__":
    main()
