"""Çok coinli portföy backtest motoru.

Zamanlama (geleceği görme hatası olmaması için):
  mum t KAPANIŞI : sinyaller hesaplanır, iz süren stop güncellenir
  mum t+1 AÇILIŞI: bekleyen satışlar, sonra bekleyen alışlar yapılır
  mum t+1 İÇİ    : fiyat stopa değdiyse stoptan (boşlukla açıldıysa açılıştan) satılır
Komisyon ve kayma (slippage) her alış/satışta düşülür.
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import gostergeler as g


@dataclass
class MotorAyar:
    baslangic: float = 10_000.0
    risk_orani: float = 0.01      # işlem başına riske edilen sermaye (stop'a kadar olan kayıp)
    max_poz_orani: float = 0.25   # tek coine en fazla sermayenin bu kadarı
    max_poz: int = 5              # aynı anda en fazla kaç coin
    komisyon: float = 0.001       # Binance spot %0.1
    kayma: float = 0.0005         # alış/satışta fiyat kayması %0.05
    min_islem: float = 10.0       # Binance minimum emir ~10 USDT
    rejim_gun: int = 200          # BTC, X günlük ortalamasının üstündeyse yeni alım serbest


@dataclass
class Sonuc:
    ozsermaye: pd.Series
    islemler: pd.DataFrame
    komisyon_toplam: float
    maruziyet: pd.Series = field(default=None)
    acik: list = field(default=None)   # veri bittiğinde hâlâ açık pozisyonlar
    acilis: dict = field(default=None) # son_acilis=True ise: son mumun AÇILIŞ işlemlerinden hemen sonraki durum


def gunluge_cevir(df: pd.DataFrame) -> pd.DataFrame:
    """Gün içi mumlardan günlük mum (UTC gün). Günlük veri verilirse aynen döner."""
    d = df.set_index("time")
    if len(d) > 1 and (d.index[1] - d.index[0]) >= pd.Timedelta(days=1):
        return df[["time", "close"]].reset_index(drop=True)
    g_ = d["close"].resample("1D").last().dropna()
    return pd.DataFrame({"time": g_.index, "close": g_.values})


def rejim_bar_serisi(btc_gunluk: pd.DataFrame, bar_zamanlari, tf_ms: int, gun: int) -> pd.Series:
    """Rejim filtresi: BTC günlük kapanış > gün-günlük ortalama. Her mum, KAPANIŞ anında tamamlanmış
    en son günü kullanır (gün içi mum, içinde bulunduğu günün sonucunu göremez)."""
    c = btc_gunluk.set_index("time")["close"]
    ok = (c > g.sma(c, gun))
    bitis = pd.DataFrame({"t": ok.index + pd.Timedelta(days=1), "ok": ok.values}).sort_values("t")
    barlar = pd.DataFrame({"t": pd.DatetimeIndex(bar_zamanlari) + pd.Timedelta(milliseconds=tf_ms)})
    barlar["t"] = barlar["t"].astype(bitis["t"].dtype)
    m = pd.merge_asof(barlar, bitis, on="t", direction="backward")
    return pd.Series(m["ok"].fillna(False).astype(bool).values, index=pd.DatetimeIndex(bar_zamanlari))


def rejim_serisi(btc: pd.DataFrame, gun: int, bpd: int) -> pd.Series:
    return rejim_bar_serisi(gunluge_cevir(btc), btc["time"], int(86_400_000 / bpd), gun)


def hazirla(veriler: dict, strateji_fn, p: dict, bpd: int):
    """Her coinin sinyallerini hesaplar ve ortak zaman eksenine hizalar -> numpy dizileri."""
    zamanlar = sorted(set().union(*[set(df["time"]) for df in veriler.values()]))
    idx = pd.DatetimeIndex(zamanlar)
    coinler = list(veriler)
    T, N = len(idx), len(coinler)
    A = {k: np.full((T, N), np.nan) for k in ["open", "high", "low", "close", "atr", "skor"]}
    A["giris"] = np.zeros((T, N), bool)
    A["cikis"] = np.zeros((T, N), bool)
    for j, c in enumerate(coinler):
        df = veriler[c].reset_index(drop=True)
        s = strateji_fn(df, p, bpd)
        pos = idx.get_indexer(df["time"])
        for k in ["open", "high", "low", "close"]:
            A[k][pos, j] = df[k].values
        for k in ["atr", "skor", "giris", "cikis"]:
            A[k][pos, j] = s[k].values
    return idx, coinler, A


def calistir(veriler: dict, strateji_fn, p: dict, bpd: int = 1, ayar: MotorAyar = None,
             hazir=None, rejim: pd.Series = None, giris_baslangic=None, son_acilis=False) -> Sonuc:
    """giris_baslangic: bu zamandan önceki mumlarda alım sinyali dikkate alınmaz (canlı botla kıyas için).
    son_acilis: son mum 'şu an açılan gün' kabul edilir: açılıştaki satış/alışlar ve açılış fiyatına göre stop
      kontrolü yapılır, sonra durulur. Canlı bot bugünkü hedef portföyü ve stop seviyelerini buradan alır."""
    ayar = ayar or MotorAyar()
    idx, coinler, A = hazir or hazirla(veriler, strateji_fn, p, bpd)
    T, N = A["close"].shape
    O, H, L, C, ATR, SK, GI, CI = (A[k] for k in ["open", "high", "low", "close", "atr", "skor", "giris", "cikis"])

    if p.get("rejim", False):
        if rejim is None:
            btc_ad = next(c for c in coinler if c.startswith("BTC"))
            rejim = rejim_serisi(veriler[btc_ad], ayar.rejim_gun, bpd)
        rj = rejim.reindex(idx).ffill().fillna(False).values.astype(bool)
    else:
        rj = np.ones(T, bool)

    stop_k, iz_k, max_mum = p["stop_atr"], p.get("iz_atr"), p.get("max_mum")
    fee, slip = ayar.komisyon, ayar.kayma
    nakit = ayar.baslangic
    poz = {}  # j -> dict(adet, giris_fiyat, stop, zirve, giris_zaman, maliyet)
    son_fiyat = np.full(N, np.nan)
    bekleyen_al, bekleyen_sat = [], {}
    ozs = np.empty(T)
    maruz = np.empty(T)
    onceki_ozs = nakit
    islemler = []
    komisyon_top = 0.0

    def sat(j, fiyat, t, neden):
        nonlocal nakit, komisyon_top
        ps = poz.pop(j)
        dolum = fiyat * (1 - slip)
        brut = ps["adet"] * dolum
        k = brut * fee
        nakit += brut - k
        komisyon_top += k
        net = brut - k - ps["maliyet"]
        islemler.append({"coin": coinler[j], "giris_zaman": idx[ps["t"]], "cikis_zaman": idx[t],
                         "giris": ps["giris_fiyat"], "cikis": dolum, "kar_usdt": net,
                         "kar_yuzde": net / ps["maliyet"] * 100, "mum": t - ps["t"], "neden": neden,
                         "poz_orani": ps["poz_orani"]})

    # Verisi erken biten coin (borsadan kaldırılmış): son mumunda pozisyon zorla kapatılır
    gecerli_mask = ~np.isnan(C)
    son_satir = np.where(gecerli_mask.any(0), T - 1 - np.argmax(gecerli_mask[::-1], axis=0), -1)
    erken_biten = {j: son_satir[j] for j in range(N) if 0 <= son_satir[j] < T - 1}

    for t in range(T):
        o_t, l_t = O[t], L[t]
        # 1) Açılış: önce satışlar
        for j, neden in bekleyen_sat.items():
            if j in poz and not np.isnan(o_t[j]):
                sat(j, o_t[j], t, neden)
        bekleyen_sat = {}
        # 1b) Açılış: alışlar (skora göre sıralı)
        for skor, j, atr_onceki in sorted(bekleyen_al, reverse=True):
            if len(poz) >= ayar.max_poz or j in poz or np.isnan(o_t[j]):
                continue
            fiyat = o_t[j] * (1 + slip)
            stop = o_t[j] - stop_k * atr_onceki
            birim_risk = fiyat - stop
            if birim_risk <= 0:
                continue
            deger = min(onceki_ozs * ayar.risk_orani / birim_risk * fiyat,
                        onceki_ozs * ayar.max_poz_orani,
                        nakit / (1 + fee))
            if deger < ayar.min_islem:
                continue
            k = deger * fee
            nakit -= deger + k
            komisyon_top += k
            poz[j] = {"adet": deger / fiyat, "giris_fiyat": fiyat, "stop": stop, "zirve": o_t[j],
                      "t": t, "maliyet": deger + k, "poz_orani": deger / onceki_ozs, "n": 0}
        bekleyen_al = []
        # 2) Mum içi stop kontrolü
        for j in list(poz):
            if not np.isnan(l_t[j]) and l_t[j] <= poz[j]["stop"]:
                neden = "iz-stop" if poz[j]["stop"] > poz[j]["giris_fiyat"] else "stop"
                sat(j, min(o_t[j], poz[j]["stop"]), t, neden)
        for j, ts in erken_biten.items():
            if ts == t and j in poz:
                sat(j, C[t][j], t, "borsadan-kalkti")
        if son_acilis and t == T - 1:
            acilis = {"nakit": nakit, "poz": {coinler[j]: {"adet": ps["adet"], "stop": ps["stop"]}
                                               for j, ps in poz.items()}}
            ozs[t] = np.nan
            maruz[t] = np.nan
            break
        # 3) Kapanış: değerleme, iz süren stop, yeni sinyaller
        gecerli = ~np.isnan(C[t])
        son_fiyat[gecerli] = C[t][gecerli]
        poz_deger = sum(ps["adet"] * son_fiyat[j] for j, ps in poz.items())
        ozs[t] = nakit + poz_deger
        maruz[t] = poz_deger / ozs[t] if ozs[t] > 0 else 0
        onceki_ozs = ozs[t]
        for j, ps in poz.items():
            if gecerli[j]:
                ps["zirve"] = max(ps["zirve"], H[t][j])
                if iz_k and not np.isnan(ATR[t][j]):
                    ps["stop"] = max(ps["stop"], ps["zirve"] - iz_k * ATR[t][j])
                ps["n"] += 1
                if CI[t][j]:
                    bekleyen_sat[j] = "sinyal"
                elif max_mum and ps["n"] >= max_mum:
                    bekleyen_sat[j] = "sure"
        if rj[t] and (giris_baslangic is None or idx[t] >= giris_baslangic):
            for j in np.nonzero(GI[t] & gecerli)[0]:
                if j not in poz and not np.isnan(ATR[t][j]):
                    bekleyen_al.append((SK[t][j], j, ATR[t][j]))

    acik = [{"coin": coinler[j], "giris_zaman": idx[ps["t"]], "poz_orani": ps["poz_orani"]} for j, ps in poz.items()]
    return Sonuc(pd.Series(ozs, idx), pd.DataFrame(islemler), komisyon_top, pd.Series(maruz, idx), acik,
                 acilis if son_acilis else None)


def metrikler(s: Sonuc, baslangic: str = None, bitis: str = None) -> dict:
    e = s.ozsermaye
    if baslangic:
        e = e[e.index >= baslangic]
    if bitis:
        e = e[e.index < bitis]
    gunluk = e.resample("1D").last().dropna()
    if len(gunluk) < 30:
        return {}
    r = gunluk.pct_change().dropna()
    yil = (gunluk.index[-1] - gunluk.index[0]).days / 365.25
    toplam = gunluk.iloc[-1] / gunluk.iloc[0]
    cagr = toplam ** (1 / yil) - 1 if yil > 0 and toplam > 0 else -1
    dd = (gunluk / gunluk.cummax() - 1).min()
    sharpe = r.mean() / r.std() * np.sqrt(365) if r.std() > 0 else 0
    isl = s.islemler
    if len(isl):
        isl = isl[(isl["cikis_zaman"] >= gunluk.index[0]) & (isl["cikis_zaman"] <= gunluk.index[-1])]
    kaz = isl[isl["kar_usdt"] > 0] if len(isl) else isl
    kay = isl[isl["kar_usdt"] <= 0] if len(isl) else isl
    return {
        "yillik_%": float(round(cagr * 100, 1)),
        "toplam_%": float(round((toplam - 1) * 100, 1)),
        "max_dusus_%": float(round(dd * 100, 1)),
        "sharpe": float(round(sharpe, 2)),
        "mar": float(round(cagr / abs(dd), 2)) if dd < 0 else 0.0,
        "islem": len(isl),
        "kazanma_%": round(len(kaz) / len(isl) * 100, 1) if len(isl) else 0,
        "kar_faktoru": float(round(kaz["kar_usdt"].sum() / abs(kay["kar_usdt"].sum()), 2)) if len(kay) and kay["kar_usdt"].sum() != 0 else 0,
        "maruziyet_%": float(round(s.maruziyet.loc[gunluk.index[0]:gunluk.index[-1]].mean() * 100, 1)) if s.maruziyet is not None else None,
    }


def al_tut(veriler: dict, coin: str, ayar: MotorAyar = None) -> Sonuc:
    """Kıyas: tek coini al ve tut."""
    ayar = ayar or MotorAyar()
    df = veriler[coin]
    c = df.set_index("time")["close"]
    e = ayar.baslangic * c / c.iloc[0] * (1 - ayar.komisyon)
    return Sonuc(e, pd.DataFrame(), 0.0, pd.Series(1.0, e.index))


def esit_sepet(veriler: dict, ayar: MotorAyar = None) -> Sonuc:
    """Kıyas: tüm coinlere eşit dağıt, ayda bir dengele (coin listelendikçe sepete girer)."""
    ayar = ayar or MotorAyar()
    kap = pd.DataFrame({c: df.set_index("time")["close"] for c, df in veriler.items()}).sort_index()
    r = kap.pct_change(fill_method=None)
    ay = kap.index.to_period("M")
    agirlik = pd.DataFrame(np.nan, index=kap.index, columns=kap.columns)
    ilk = ~pd.Series(ay, index=kap.index).duplicated()
    for t in kap.index[ilk.values]:
        mevcut = kap.loc[t].notna()
        agirlik.loc[t, mevcut] = 1 / mevcut.sum()
        agirlik.loc[t, ~mevcut] = 0
    agirlik = agirlik.ffill().fillna(0)
    port_r = (agirlik.shift() * r).sum(axis=1)
    e = ayar.baslangic * (1 + port_r).cumprod()
    return Sonuc(e, pd.DataFrame(), 0.0, pd.Series(1.0, e.index))
