"""Aday stratejiler.

Her strateji bir coinin mum verisini (time, open, high, low, close, volume) alır ve
her mum KAPANIŞINDA hesaplanan sütunları döndürür:
  giris : bu mum kapanışında al sinyali var mı (işlem bir sonraki mumun açılışında)
  cikis : bu mum kapanışında sat sinyali var mı (işlem bir sonraki mumun açılışında)
  atr   : stop mesafesi için ATR
  skor  : aynı anda birden çok sinyal olursa hangisinin önce alınacağı (büyük = önce)
Stop / iz süren stop çarpanları parametrelerden gelir ve motor tarafından uygulanır.

`bpd` = bir günde kaç mum var (1d için 1, 4h için 6). Gün cinsinden parametreler buna göre çevrilir.
"""
import itertools

import numpy as np
import pandas as pd

from . import gostergeler as g


def _cikti(df, giris, cikis, skor, atr_n=14):
    return pd.DataFrame({
        "giris": giris.fillna(False).astype(bool).values,
        "cikis": cikis.fillna(False).astype(bool).values,
        "atr": g.atr(df, atr_n).values,
        "skor": skor.fillna(0).values,
    }, index=df.index)


def ema_trend(df, p, bpd=1):
    """EMA kesişimi + uzun vadeli trend filtresi (v1'deki strateji)."""
    c = df["close"]
    hizli, yavas, trend = g.ema(c, p["hizli"]), g.ema(c, p["yavas"]), g.ema(c, p["trend"])
    yukari_kesti = (hizli > yavas) & (hizli.shift() <= yavas.shift())
    giris = yukari_kesti & (c > trend)
    cikis = (hizli < yavas) & p.get("kesisimde_cik", False)
    return _cikti(df, giris, cikis, g.roc(c, 20))


def donchian(df, p, bpd=1):
    """Kanal kırılımı (Turtle tarzı): son N mumun zirvesi kırılınca al, son M mumun dibi kırılınca sat."""
    c = df["close"]
    giris = c > g.onceki_en_yuksek(df["high"], p["giris_n"])
    cikis = c < g.onceki_en_dusuk(df["low"], p["cikis_n"])
    return _cikti(df, giris, cikis, g.roc(c, p["giris_n"]))


def momentum(df, p, bpd=1):
    """Zaman serisi momentumu: haftada bir bak; son X günde yükselmiş ve ortalamanın üstündeyse tut."""
    c = df["close"]
    n = p["gun"] * bpd
    getiri = g.roc(c, n)
    ortalama = g.sma(c, n)
    iyi = (getiri > 0) & (c > ortalama)
    # Haftalık kontrol günleri (takvime göre sabit: pazartesi 00:00 kapanan mum)
    t = pd.to_datetime(df["time"])
    kontrol = pd.Series((t.dt.dayofweek == 0) & (t.dt.hour == 0), index=df.index) if bpd > 1 \
        else pd.Series(t.dt.dayofweek == 0, index=df.index)
    giris = kontrol & iyi
    cikis = kontrol & ~iyi
    return _cikti(df, giris, cikis, getiri)


def rsi_dip(df, p, bpd=1):
    """Yükselen trendde kısa vadeli dip alımı (RSI(2) aşırı satım), kısa ortalamanın üstüne çıkınca sat.
    Trend: son 200 MUMUN ortalaması (günlükte 200 gün, saatlikte 200 saat)."""
    c = df["close"]
    trend_ok = c > g.sma(c, 200)
    r = g.rsi(c, 2)
    giris = trend_ok & (r < p["rsi_esik"])
    cikis = c > g.sma(c, p["cikis_sma"])
    return _cikti(df, giris, cikis, -r)


# ------------------------------------------------------------------ gün içi stratejiler
def _gun_bilgisi(df, bpd):
    t = pd.to_datetime(df["time"])
    gun = t.dt.floor("D")
    saat = t.dt.hour + t.dt.minute / 60
    son_mum = (saat + 24 / bpd) >= 24 - 1e-9     # bu mumun kapanışı = UTC gün sonu
    return gun, saat, son_mum


def seans_kirilim(df, p, bpd=1):
    """UTC günün ilk X saatinin en yükseği kırılınca al (günde bir kez); gün sonunda kapat."""
    c = df["close"]
    gun, saat, son_mum = _gun_bilgisi(df, bpd)
    aralikta = saat < p["saat"]
    tepe = df["high"].where(aralikta).groupby(gun).transform("max")
    sonra = ~aralikta
    kirdi = sonra & (c > tepe) & ~(c.shift() > tepe).where(sonra.shift(fill_value=False), False)
    kirdi &= kirdi.groupby(gun).cumsum() == 1       # günün İLK kırılımı
    giris = kirdi & ~son_mum
    if p.get("trend"):
        giris &= c > g.ema(c, p["trend"])
    return _cikti(df, giris, son_mum, (c - tepe) / c)


def vwap_donus(df, p, bpd=1):
    """Gün içi VWAP'ın (hacim ağırlıklı ortalama fiyat) belirgin altına sarkınca al, VWAP'a dönünce veya gün sonunda sat."""
    c, v = df["close"], df["volume"]
    gun, saat, son_mum = _gun_bilgisi(df, bpd)
    tipik = (df["high"] + df["low"] + c) / 3
    vwap = (tipik * v).groupby(gun).cumsum() / v.groupby(gun).cumsum().replace(0, np.nan)
    sapma = c - vwap
    z = sapma / sapma.rolling(bpd, min_periods=bpd // 2).std()
    giris = (z < -p["z"]) & ~son_mum & (saat >= 2)   # günün ilk 2 saatinde VWAP henüz oturmadı
    if p.get("trend"):
        giris &= c > g.ema(c, p["trend"])
    cikis = (c >= vwap) | son_mum
    return _cikti(df, giris, cikis, -z)


def kisa_kirilim(df, p, bpd=1):
    """Son N mumun zirvesi YÜKSEK HACİMLE kırılınca al; zaman stopu (max_mum) veya stoplarla çık."""
    c, v = df["close"], df["volume"]
    giris = (c > g.onceki_en_yuksek(df["high"], p["n"])) & (v > p["hacim_k"] * g.sma(v, p["n"]))
    return _cikti(df, giris, pd.Series(False, index=df.index), v / g.sma(v, p["n"]))


def _izgara(**secenekler):
    anahtarlar = list(secenekler)
    return [dict(zip(anahtarlar, v)) for v in itertools.product(*secenekler.values())]


# ad -> (fonksiyon, parametre ızgarası). Her parametre setine stop ayarları ve rejim filtresi de eklenir.
STRATEJILER = {
    "ema_trend": (ema_trend, _izgara(hizli=[12, 20], yavas=[26, 50], trend=[100, 200])),
    "donchian": (donchian, _izgara(giris_n=[20, 55], cikis_n=[10, 20])),
    "momentum": (momentum, _izgara(gun=[30, 60, 90])),
    "rsi_dip": (rsi_dip, _izgara(rsi_esik=[5, 10], cikis_sma=[5, 10])),
}

# Gün içi / kısa vade stratejileri (1h, 15m)
STRATEJILER.update({
    "seans_kirilim": (seans_kirilim, _izgara(saat=[4, 8], trend=[0, 200])),
    "vwap_donus": (vwap_donus, _izgara(z=[1.5, 2.0, 2.5], trend=[0, 200])),
    "kisa_kirilim": (kisa_kirilim, _izgara(n=[24, 96], hacim_k=[1.5, 2.5], max_mum=[12, 48])),
})
UZUN_VADE = ["ema_trend", "donchian", "momentum", "rsi_dip"]
KISA_VADE = ["ema_trend", "donchian", "rsi_dip", "seans_kirilim", "vwap_donus", "kisa_kirilim"]

STOP_IZGARASI = _izgara(stop_atr=[2.0, 3.0], iz_atr=[3.0, 5.0])
REJIM_IZGARASI = [True, False]


def tum_kombinasyonlar(ad):
    fn, izgara = STRATEJILER[ad]
    out = []
    for p in izgara:
        if ad == "ema_trend" and p["hizli"] >= p["yavas"]:
            continue
        for s in STOP_IZGARASI:
            for rj in REJIM_IZGARASI:
                out.append({**p, **s, "rejim": rj})
    return out
