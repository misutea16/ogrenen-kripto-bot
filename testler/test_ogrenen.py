"""Öğrenen bot testleri (sahte borsa + simüle saat).  python -m testler.test_ogrenen

1) Canlı döngü (her gün 19:00 TR'de karar, arada bilgisayar kapalı + yeniden başlatma) = aynı kuralın çevrimdışı
   hesabı (ogren.gecmis_simulasyon), kuruşu kuruşuna.
2) Ağırlıklar ödül/ceza kuralına uyuyor: en çok büyümüş sürüm en büyük payı alıyor; paylar toplamı 1.
3) Veri önbelleği: yeniden başlatınca sadece yeni mumlar indiriliyor, dosyada tekrar/eksik yok."""
import logging
import os
import shutil
import tempfile

import numpy as np
import pandas as pd

import ayarlar as A
import calistir
import ogren as O
from testler.sahte_borsa import SahteBorsa
from testler.sentetik import uret

GUN_MS = 86_400_000
SAAT = 3_600_000


def test_hepsi():
    eski = os.getcwd(); tmp = tempfile.mkdtemp(); os.chdir(tmp)
    eski_ayar = (A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR)
    try:
        v = uret(n_coin=4, gun=520, bpd=6, seed=17)
        A.COINLER = list(v)
        A.STRATEJILER = ["donchian", "momentum"]
        A.GUN_KAPANIS_TR = 19
        ex = SahteBorsa(v, "4h")
        indirilen = []
        asil = ex.fetch_ohlcv
        ex.fetch_ohlcv = lambda *a, **k: (indirilen.append(1), asil(*a, **k))[1]
        calistir.borsa_kur = lambda: ex
        t0 = int(v["BTC/USDT"]["time"].iloc[0].value // 10**6)
        ex.ilerle(t0 + 470 * GUN_MS + 5 * SAAT)
        b = calistir.Ogrenen()
        b.isle()
        ilk = pd.Timestamp(b.top["son_islenen"])
        n_ilk = len(indirilen)
        kesinti, yeniden = [(480, 483.4)], [490.3, 500.8]
        while ex.simdi < t0 + 515 * GUN_MS:
            ex.ilerle(ex.simdi + 2 * SAAT)
            g = (ex.simdi - t0) / GUN_MS
            if any(a <= g < c for a, c in kesinti):
                continue
            if any(y <= g < y + 2 / 24 for y in yeniden):
                b = calistir.Ogrenen()
            b.isle()
        son = pd.Timestamp(b.top["son_islenen"])
        n_gun = (son - ilk).days
        assert son.hour == 16 and n_gun >= 40, (ilk, son)
        # önbellek: tekrar yok, boşluk yok
        for c in A.COINLER:
            d = pd.read_csv(b.veri.yol(c), parse_dates=["time"])
            assert d["time"].is_unique and (d["time"].diff().dropna() == pd.Timedelta(hours=4)).all()
        assert len(indirilen) < n_ilk + 60 * 4, len(indirilen)   # günde ~1 küçük istek / coin
        # 1) çevrimdışı ile aynı
        simdi = pd.to_datetime(ex.simdi, unit="ms")
        ver = {c: O.gunluk_uret(df, 16, simdi) for c, df in v.items()}
        ver = {c: g[g["time"] <= son] for c, g in ver.items()}
        e = O.gecmis_simulasyon(ver, O.surumler(A.STRATEJILER), calistir.motor_ayari(), A.OGRENME_HIZI, ilk,
                                calistir.MAL)
        beklenen = A.PAPER_BASLANGIC * e.iloc[-1]
        assert abs(b.top["M"] - beklenen) < 1e-6 * beklenen, (b.top["M"], beklenen)
        # 2) paylar
        Edf, _, _ = O.hepsini_kos(ver, O.surumler(A.STRATEJILER), calistir.motor_ayari())
        w = pd.Series(b.top["w"])
        assert abs(w.sum() - 1) < 1e-9 and w.idxmax() == Edf.iloc[-1].idxmax()
        oz = pd.read_csv("durum/paper_ozsermaye.csv")
        assert len(oz) == n_gun and abs(oz["ozsermaye"].iloc[-1] - round(b.top["M"], 2)) < 0.011
        print(f"OK  öğrenen bot: {n_gun} gün (kesinti + 2 yeniden başlatma) = çevrimdışı hesap ({b.top['M']:.2f}); "
              f"lider pay %{w.max() * 100:.0f}; önbellek temiz")
    finally:
        A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR = eski_ayar
        os.chdir(eski); shutil.rmtree(tmp, ignore_errors=True)


def test_saat_degisimi_ve_gecmis_tamamlama():
    """19:00 (4h) ile çalışırken 22:00'ye (1h) geçiş + kripto_bot_v2'den kopyalanan geç başlayan 1h dosyasının başının
    2017'ye (burada veri başına) kadar tamamlanması."""
    eski = os.getcwd(); tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, "ogrenen")); os.makedirs(os.path.join(tmp, "kripto_bot_v2", "veri"))
    os.chdir(os.path.join(tmp, "ogrenen"))
    eski_ayar = (A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR, A.GECMIS_BAS)
    try:
        v = uret(n_coin=3, gun=240, bpd=24, seed=23)
        A.COINLER, A.STRATEJILER = list(v), ["donchian", "momentum"]
        A.GECMIS_BAS = str(v["BTC/USDT"]["time"].iloc[0].date())
        # kripto_bot_v2'nin 1h dosyası: 100. günden başlıyor ve 150. günde bitiyor (tohum)
        b0 = v["BTC/USDT"]["time"].iloc[0]
        tohum = v["BTC/USDT"][(v["BTC/USDT"]["time"] >= b0 + pd.Timedelta(days=100)) &
                              (v["BTC/USDT"]["time"] < b0 + pd.Timedelta(days=150))]
        tohum.to_csv(os.path.join(tmp, "kripto_bot_v2", "veri", "BTCUSDT_1h.csv"), index=False)
        ex = SahteBorsa(v, "1h")
        calistir.borsa_kur = lambda: ex
        t0 = int(b0.value // 10**6)
        A.GUN_KAPANIS_TR = 19
        ex.ilerle(t0 + 200 * GUN_MS + 3 * SAAT)
        b = calistir.Ogrenen(); b.isle()
        while ex.simdi < t0 + 210 * GUN_MS:
            ex.ilerle(ex.simdi + 3 * SAAT); b.isle()
        M_once = b.top["M"]
        A.GUN_KAPANIS_TR = 22
        b = calistir.Ogrenen(); b.isle()
        while not b.top["son_islenen"].endswith("19:00:00"):
            ex.ilerle(ex.simdi + 1 * SAAT); b.isle()
        assert abs(b.top["M"] - M_once) < 1e-9 and b.top["kapanis_tr"] == 22     # geçişte para değişmez
        gecis = pd.Timestamp(b.top["son_islenen"])
        while ex.simdi < t0 + 235 * GUN_MS:
            ex.ilerle(ex.simdi + 3 * SAAT); b.isle()
        son = pd.Timestamp(b.top["son_islenen"])
        # 1h önbelleği: veri başından itibaren eksiksiz (tohumun öncesi indirildi), işaret dosyası var
        for c in A.COINLER:
            d = pd.read_csv(b.veri.yol(c), parse_dates=["time"])
            assert d["time"].iloc[0] == v[c]["time"].iloc[0], (c, d["time"].iloc[0])
            assert d["time"].is_unique and (d["time"].diff().dropna() == pd.Timedelta(hours=1)).all()
            assert os.path.exists(b.veri.yol(c) + ".tam")
        # geçişten sonrası = çevrimdışı hesap (22:00 günleri)
        simdi = pd.to_datetime(ex.simdi, unit="ms")
        ver = {c: O.gunluk_uret(df, 19, simdi) for c, df in v.items()}
        ver = {c: g[g["time"] <= son] for c, g in ver.items()}
        e = O.gecmis_simulasyon(ver, O.surumler(A.STRATEJILER), calistir.motor_ayari(), A.OGRENME_HIZI, gecis,
                                calistir.MAL)
        assert abs(b.top["M"] - M_once * e.iloc[-1]) < 1e-6 * M_once, (b.top["M"], M_once * e.iloc[-1])
        print(f"OK  saat 19:00 -> 22:00 geçişi: para korundu ({M_once:.2f}), sonrası çevrimdışı hesapla aynı "
              f"({(son - gecis).days} gün); 1h geçmişi baştan tamamlandı")
    finally:
        A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR, A.GECMIS_BAS = eski_ayar
        os.chdir(eski); shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    logging.getLogger("ogrenen").setLevel(logging.WARNING)
    test_hepsi()
    test_saat_degisimi_ve_gecmis_tamamlama()
    print("\nÖğrenen bot testleri geçti.")
