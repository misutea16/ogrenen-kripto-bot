"""ÖDÜL / CEZA İLE ÖĞRENEN SİSTEM (çarpımsal ağırlıklar, 'Hedge' algoritması).

152 strateji sürümü (4 strateji x ayarlar x stoplar x rejim filtresi) aynı anda, sanal olarak çalışır.
Her gün kapanışta her sürümün o günkü kâr/zararı hesaplanır:
    kazandıran sürüm ÖDÜLLENİR (payı artar), kaybettiren CEZALANDIRILIR (payı azalır).
Formül: sürüm i'nin payı ∝ (başlangıçtan bugüne büyüme katsayısı) ^ ÖĞRENME_HIZI
Öğrenme hızı 20 = hızlı: parayı büyük ölçüde en iyi geçmişe sahip 1-2 sürüme yığar, lider değişince hızla geçer.

Botun parası: her gün, dünkü paylarla sürümlerin bugünkü getirilerinin ağırlıklı ortalaması kadar değişir.
Paylar değişince el değiştiren pozisyonlar için komisyon + kayma ödenir (aynı coin iki sürümde de varsa el
değiştirmez)."""
import json

import numpy as np
import pandas as pd

from bot import motor, stratejiler as S

ISIM = {"ema_trend": "EMA trend", "donchian": "Donchian kırılım", "momentum": "Momentum", "rsi_dip": "RSI dip alımı"}


def surumler(adlar):
    return [(ad, p) for ad in adlar for p in S.tum_kombinasyonlar(ad)]


def anahtar(ad, p):
    return f"{ad} {json.dumps(p, sort_keys=True)}"


def okunur(k):
    """'momentum {"gun": 30, ...}' -> 'Momentum 30 gün, stop 2 ATR, iz 5 ATR, BTC filtresi yok'"""
    ad, js = k.split(" ", 1)
    p = json.loads(js)
    ana = {"ema_trend": lambda: f"{p['hizli']}/{p['yavas']} EMA, trend {p['trend']}",
           "donchian": lambda: f"giriş {p['giris_n']} / çıkış {p['cikis_n']} gün",
           "momentum": lambda: f"{p['gun']} gün",
           "rsi_dip": lambda: f"RSI<{p['rsi_esik']}, çıkış SMA{p['cikis_sma']}"}[ad]()
    return (f"{ISIM[ad]} {ana}, stop {p['stop_atr']:g} ATR, iz {p['iz_atr']:g} ATR, "
            f"{'BTC filtresi var' if p['rejim'] else 'BTC filtresi yok'}")


def gunluk_uret(alt: pd.DataFrame, kapanis_utc: int, simdi=None) -> pd.DataFrame:
    """Alt mumlardan (4h / 1h) her gün kapanis_utc saatinde kapanan günlük mumlar. Sadece KAPANMIŞ günler.
    'time' = günün başlangıcı. Başı kesik ilk gün atılır."""
    d = alt.set_index("time").sort_index()
    kova = dict(rule="24h", offset=pd.Timedelta(hours=kapanis_utc % 24))
    kural = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    g = d[list(kural)].resample(**kova).agg(kural)
    say = d["open"].resample(**kova).count()
    g = g[say > 0].dropna()
    n_tam = say.max()
    if len(g) and say.loc[g.index[0]] < n_tam:
        g = g.iloc[1:]
    if simdi is not None:
        g = g[g.index + pd.Timedelta(hours=24) <= simdi]
    return g.rename_axis("time").reset_index()


def hepsini_kos(ver: dict, liste, ayar: motor.MotorAyar):
    """Tüm sürümleri koşar. -> (E: günlük özsermaye DataFrame [gün x sürüm], H: {sürüm: [gün x coin] pozisyon oranı},
    coinler)"""
    btc = next(c for c in ver if c.startswith("BTC"))
    rejim = motor.rejim_serisi(ver[btc], ayar.rejim_gun, 1)
    coinler = list(ver)
    ci = {c: j for j, c in enumerate(coinler)}
    E, H, onbellek = {}, {}, {}
    for ad, p in liste:
        fn = S.STRATEJILER[ad][0]
        sp = json.dumps({k: v for k, v in p.items() if k not in ("stop_atr", "iz_atr", "rejim")}, sort_keys=True)
        if (ad, sp) not in onbellek:
            onbellek[(ad, sp)] = motor.hazirla(ver, fn, p, 1)
        s = motor.calistir(ver, fn, p, 1, ayar, hazir=onbellek[(ad, sp)], rejim=rejim)
        k = anahtar(ad, p)
        E[k] = s.ozsermaye
        gunler = s.ozsermaye.index
        h = np.zeros((len(gunler), len(coinler)))
        isl = s.islemler
        if len(isl):
            a = gunler.searchsorted(pd.DatetimeIndex(isl["giris_zaman"]))
            b = gunler.searchsorted(pd.DatetimeIndex(isl["cikis_zaman"]))
            for ai, bi, c, w in zip(a, b, isl["coin"], isl["poz_orani"]):
                h[ai:bi, ci[c]] += w
        for p_ in s.acik or []:                      # hâlâ açık pozisyonlar: girişten sona kadar
            h[gunler.searchsorted(pd.Timestamp(p_["giris_zaman"])):, ci[p_["coin"]]] += p_["poz_orani"]
        H[k] = h
    return pd.DataFrame(E), H, coinler


def paylar(e_satir: np.ndarray, e0: float, hiz: float) -> np.ndarray:
    """Pay ∝ (özsermaye / başlangıç) ^ hız   (= exp(hız x toplam log-getiri))."""
    x = hiz * np.log(np.maximum(e_satir, 1e-12) / e0)
    x -= x.max()
    w = np.exp(x)
    return w / w.sum()


def adim(M, w, E, H, i, hiz, e0, maliyet_orani):
    """i. günün kapanışı: (1) dünkü paylarla bugünün getirisi, (2) yeni paylar, (3) pay değişiminin maliyeti.
    -> (yeni_M, yeni_w, gun_getirisi, maliyet_orani_bugun)"""
    r = E[i] / E[i - 1] - 1
    M = M * (1 + float(np.dot(w, r)))
    w_yeni = paylar(E[i], e0, hiz)
    hs = np.stack([H[k][i] for k in H.keys()])                  # sürüm x coin
    m = float(np.abs((w_yeni - w) @ hs).sum()) * maliyet_orani
    M *= 1 - m
    return M, w_yeni, float(np.dot(w, r)), m


def gecmis_simulasyon(ver, liste, ayar, hiz, bas, maliyet_orani):
    """Tüm geçmiş boyunca aynı kuralı uygular (bas tarihinden itibaren para 1 ile başlar). Test ve rapor için."""
    Edf, H, _ = hepsini_kos(ver, liste, ayar)
    E = Edf.values
    gunler = Edf.index
    i0 = int(gunler.searchsorted(pd.Timestamp(bas)))
    w = paylar(E[i0], ayar.baslangic, hiz)
    M, seri = 1.0, {gunler[i0]: 1.0}
    for i in range(i0 + 1, len(gunler)):
        M, w, _, _ = adim(M, w, E, H, i, hiz, ayar.baslangic, maliyet_orani)
        seri[gunler[i]] = M
    return pd.Series(seri)


def hedef_portfoy(ver: dict, liste, w, ayar: motor.MotorAyar, fiyat: dict, en_az_pay=0.002):
    """CANLI BOT İÇİN: bugünün açılışında (şu an, 'fiyat' ile) her sürümün ne tutacağı -> botun hedef portföyü.

    ver   : son KAPANMIŞ güne kadar günlük mumlar (paper ile aynı)
    w     : sürüm payları (anahtar sırası liste ile aynı)
    fiyat : {coin: şu anki fiyat}  (yeni günün açılışı sayılır)
    -> (hedef: {coin: paranın oranı}, stoplar: [{coin, stop, oran, surum}])
    Yöntem: her sürümün verisine, açılışı/kapanışı şu anki fiyat olan yapay bir gün eklenir; motor bu günün sadece
    AÇILIŞ işlemlerini yapar (dünkü sinyallerle alış/satış, açılışta stop). Sürümün o anki pozisyonları ve stopları
    alınır, paylarla ağırlıklandırılır. Paper hesabında sürümlerin yaptığı işlemin aynısı."""
    gun = max(df["time"].iloc[-1] for df in ver.values()) + pd.Timedelta(days=1)
    ver2 = {}
    for c, df in ver.items():
        if c in fiyat and df["time"].iloc[-1] == gun - pd.Timedelta(days=1):
            f = float(fiyat[c])
            ver2[c] = pd.concat([df, pd.DataFrame({"time": [gun], "open": [f], "high": [f], "low": [f], "close": [f],
                                                   "volume": [0.0]})], ignore_index=True)
        else:
            ver2[c] = df
    btc = next(c for c in ver2 if c.startswith("BTC"))
    rejim = motor.rejim_serisi(ver2[btc], ayar.rejim_gun, 1)
    hedef, stoplar = {}, []
    w = np.asarray(w, dtype=float)
    for j in np.flatnonzero(w >= en_az_pay):
        ad, p = liste[j]
        s = motor.calistir(ver2, S.STRATEJILER[ad][0], p, 1, ayar, rejim=rejim, son_acilis=True)
        a = s.acilis
        deger = {c: x["adet"] * float(fiyat[c]) for c, x in a["poz"].items() if c in fiyat}
        Ek = a["nakit"] + sum(deger.values())
        if Ek <= 0:
            continue
        for c, x in a["poz"].items():
            if c not in deger:
                continue
            oran = float(w[j]) * deger[c] / Ek
            hedef[c] = hedef.get(c, 0.0) + oran
            stoplar.append({"coin": c, "stop": float(x["stop"]), "oran": oran, "surum": anahtar(ad, p)})
    return hedef, stoplar
