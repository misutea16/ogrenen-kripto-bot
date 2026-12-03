"""Öğrenen bot DEMO/GERÇEK emir mantığı (sahte borsada).  python -m testler.test_canli_ogrenen

Botun gerçek hesap özsermayesi, aynı kuralın paper (model) hesabını yakından izlemeli: hedef portföy = paylarla
ağırlıklandırılmış sürüm pozisyonları, gün içi stoplar dakikalık takiple. Kesinti + yeniden başlatma dahil."""
import logging
import os
import shutil
import tempfile

import numpy as np
import pandas as pd

import ayarlar as A
import calistir
import canli as K
import ogren as O
from testler.sahte_borsa import SahteBorsa
from testler.sentetik import uret

GUN_MS = 86_400_000
SAAT = 3_600_000


def kos(seed=17, kesinti=((480, 482.6),), yeniden=(490.3, 500.8), usdt=3000.0, durdur_gunu=None, hata=None,
        hiz=60, esik=0.002, sadece_karar_saati=False, gec_ac=()):
    """sadece_karar_saati: bilgisayar her gün yalnızca karar saatinden sonraki 1 saat açık (stoplar borsada).
    gec_ac: bu günlerde bilgisayar karar saatinde değil, ~7 saat geç açılır."""
    eski = os.getcwd(); tmp = tempfile.mkdtemp(); os.chdir(tmp)
    eski_ayar = (A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR, A.DEMO_BUTCE, A.OGRENME_HIZI, A.DENGELEME_ESIGI)
    A.OGRENME_HIZI, A.DENGELEME_ESIGI = hiz, esik      # sentetik veride sürümler birbirine çok yakın: payları topla
    try:
        v = uret(n_coin=5, gun=520, bpd=6, seed=seed)
        A.COINLER = list(v)
        A.STRATEJILER = ["donchian", "momentum"]
        A.GUN_KAPANIS_TR = 19
        A.DEMO_BUTCE = 2000.0                       # hesapta 3000 var, bot en fazla 2000 kullanır
        ex = SahteBorsa(v, "4h", usdt=usdt)
        calistir.borsa_kur = lambda: ex
        borsa = K.SpotBorsa(None, None, "demo", ex=ex)
        t0 = int(v["BTC/USDT"]["time"].iloc[0].value // 10**6)
        ex.ilerle(t0 + 470 * GUN_MS + 5 * SAAT)
        b = calistir.OgrenenCanli("demo", borsa=borsa)
        b.isle()
        n_karar = 1
        while ex.simdi < t0 + 515 * GUN_MS:
            ex.ilerle(ex.simdi + SAAT)
            g = (ex.simdi - t0) / GUN_MS
            if any(a <= g < c for a, c in kesinti):
                continue
            if sadece_karar_saati:
                saat = (g % 1) * 24                      # UTC saat; karar 16:00 UTC (19:00 TR)
                gun_no = int(g)
                acilis = 23 if gun_no in gec_ac else 16
                if not (acilis <= saat < acilis + 1):
                    continue
            if any(y <= g < y + 1 / 24 for y in yeniden):
                b = calistir.OgrenenCanli("demo", borsa=borsa)
            if durdur_gunu and durdur_gunu[0] <= g < durdur_gunu[1]:
                open("DURDUR", "w").close()
            elif os.path.exists("DURDUR"):
                os.remove("DURDUR")
            if hata and int(g) == hata and not getattr(ex, "_hata_verildi", False):
                asil = ex.create_market_buy_order_with_cost
                def bozuk(*a, **k):
                    ex.create_market_buy_order_with_cost = asil
                    ex._hata_verildi = True
                    raise ConnectionError("sahte ağ hatası")
                ex.create_market_buy_order_with_cost = bozuk
            if b.isle():
                n_karar += 1
            b.stoplari_kontrol()
            # hesaptaki coinler hiçbir zaman botun kaydından az olmamalı; USDT eksiye düşmemeli
            for c, a in b.top["adet"].items():
                taban = c.split("/")[0]
                assert ex.bakiye.get(taban, 0) + ex.kilitli.get(taban, 0) >= a - 1e-9, (c, a)
            # borsada, botun kaydında olmayan (yetim) stop emri kalmamalı
            kayitli = {s.get("emir_id") for s in b.top.get("stoplar", []) if s.get("emir_id")} if b.top else set()
            acik = {e["id"] for e in ex.emirler.values() if e["status"] == "open"}
            assert acik <= kayitli, ("yetim stop emri", acik - kayitli)
            assert ex.bakiye["USDT"] >= -1e-9
        oz = pd.read_csv("durum/demo_ozsermaye.csv")
        isl = pd.read_csv("durum/demo_islemler.csv") if os.path.exists("durum/demo_islemler.csv") else pd.DataFrame()
        return b, ex, oz, isl, n_karar
    finally:
        A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR, A.DEMO_BUTCE, A.OGRENME_HIZI, A.DENGELEME_ESIGI = eski_ayar
        os.chdir(eski); shutil.rmtree(tmp, ignore_errors=True)


def test_model_takibi():
    b, ex, oz, isl, n = kos()
    r_gercek = oz["ozsermaye"].iloc[-1] / b.top["baslangic"] - 1
    r_model = oz["model_ozsermaye"].iloc[-1] / b.top["baslangic"] - 1
    fark = np.abs(oz["ozsermaye"] / oz["model_ozsermaye"] - 1).max()
    print(f"OK  {n} karar, {len(isl)} işlem, {(isl['neden'] == 'stop').sum() if len(isl) else 0} stop satışı: "
          f"gerçek hesap {r_gercek * 100:+.2f}%  model (paper) {r_model * 100:+.2f}%  en büyük günlük sapma %{fark * 100:.2f}")
    assert b.top["baslangic"] == 2000.0                   # tavan uygulanıyor
    assert len(isl) > 5
    assert fark < 0.03, fark                             # gerçek hesap modelden en fazla %3 sapıyor


def test_sadece_karar_saatinde_acik():
    b, ex, oz, isl, n = kos(seed=5, hiz=200, esik=0.005, sadece_karar_saati=True, gec_ac=(485, 497), kesinti=(),
                            yeniden=())
    fark = np.abs(oz["ozsermaye"] / oz["model_ozsermaye"] - 1).max()
    borsa_stop = (isl["neden"] == "stop (borsada)").sum() if len(isl) else 0
    print(f"OK  bilgisayar günde sadece 1 saat açık (2 gün geç açıldı): {n} karar, {len(isl)} işlem, "
          f"{borsa_stop} stop borsada doldu; gerçek {oz['ozsermaye'].iloc[-1] / b.top['baslangic'] * 100 - 100:+.2f}% "
          f"model {oz['model_ozsermaye'].iloc[-1] / b.top['baslangic'] * 100 - 100:+.2f}%, en büyük sapma %{fark * 100:.2f}")
    assert fark < 0.04, fark


def test_durdur_ve_hata():
    b, ex, oz, isl, n = kos(seed=29, durdur_gunu=(484.0, 490.0), hata=495)
    al = isl[isl["islem"] == "AL"]
    zaman = pd.to_datetime(al["zaman_utc"])
    t0 = pd.Timestamp("2018-01-01")
    gun = (zaman - t0).dt.total_seconds() / 86400
    assert not ((gun >= 484.2) & (gun < 489.9)).any(), "DURDUR varken alım yapıldı"
    print(f"OK  DURDUR dosyası varken alım yok; emir hatasında bot çökmedi ({len(isl)} işlem)")


def test_hepsini_kapat():
    eski_kilit = A.MAX_DUSUS_KILIDI
    A.MAX_DUSUS_KILIDI = 0.001                        # ilk küçük düşüşte kilitlensin
    try:
        b, ex, oz, isl, n = kos(seed=31)
    finally:
        A.MAX_DUSUS_KILIDI = eski_kilit
    assert b.top["kilit"] and not b.top["adet"], (b.top.get("kilit"), b.top["adet"])
    print(f"OK  düşüş kilidi: her şey satıldı ve bot kilitlendi ({b.top['kilit_nedeni']})")


if __name__ == "__main__":
    logging.getLogger("ogrenen").setLevel(logging.ERROR)
    test_model_takibi()
    test_sadece_karar_saatinde_acik()
    test_durdur_ve_hata()
    test_hepsini_kapat()
    print("\nÖğrenen bot canlı mod testleri geçti.")
