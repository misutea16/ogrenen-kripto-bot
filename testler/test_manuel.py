"""Elle uygulama modu: talimatı her gün harfiyen uygulayan bir kullanıcı, modeli izleyebiliyor mu?
python -m testler.test_manuel"""
import json
import logging
import os
import shutil
import tempfile

import numpy as np
import pandas as pd

import ayarlar as A
import calistir
import canli as K
import manuel
from testler.sahte_borsa import SahteBorsa
from testler.sentetik import uret

GUN_MS = 86_400_000
SAAT = 3_600_000


def uygula(ex, plan):
    """Kullanıcı ne yapar: iptal -> sat -> al -> stop (miktar: elindekinin tamamı)."""
    for e in plan["iptal"]:
        ex.cancel_order(e["id"], e["coin"])
    for s in plan["sat"]:
        taban = s["coin"].split("/")[0]
        q = ex.bakiye.get(taban, 0) if s["tumu"] else min(s["adet"], ex.bakiye.get(taban, 0))
        q = float(ex.amount_to_precision(s["coin"], q))
        if q > 0:
            ex.create_order(s["coin"], "market", "sell", q)
    for a in plan["al"]:
        ex.create_market_buy_order_with_cost(a["coin"], min(a["tutar"], ex.bakiye["USDT"]))
    for s in plan["stop"]:
        taban = s["coin"].split("/")[0]
        q = float(ex.amount_to_precision(s["coin"], ex.bakiye.get(taban, 0)))
        if q > 0:
            ex.create_order(s["coin"], "limit", "sell", q, s["limit"], {"stopLossPrice": s["stop"]})


def test_manuel(seed=5, gec=(486, 493), atla=(500,)):
    eski = os.getcwd(); tmp = tempfile.mkdtemp(); os.chdir(tmp)
    eski_ayar = (A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR, A.GERCEK_SERMAYE_TAVANI, A.OGRENME_HIZI, A.DENGELEME_ESIGI)
    try:
        v = uret(n_coin=5, gun=520, bpd=6, seed=seed)
        A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR = list(v), ["donchian", "momentum"], 19
        A.GERCEK_SERMAYE_TAVANI, A.OGRENME_HIZI, A.DENGELEME_ESIGI = 1000.0, 200, 0.02
        ex = SahteBorsa(v, "4h", usdt=1000.0)
        calistir.borsa_kur = lambda: ex
        borsa = K.SpotBorsa(None, None, "manuel", ex=ex)
        t0 = int(v["BTC/USDT"]["time"].iloc[0].value // 10**6)
        ex.ilerle(t0 + 470 * GUN_MS + 16 * SAAT + 5 * 60_000)
        n_islem = 0
        for gun in range(470, 515):
            hedef_zaman = t0 + gun * GUN_MS + (23 if gun in gec else 16) * SAAT + 5 * 60_000
            ex.ilerle(hedef_zaman)                                  # gün içinde stoplar borsada çalışır
            if gun == 495:
                ex.bakiye["USDT"] += 3000.0                         # kullanıcı hesaba para ekledi
            if gun in atla:
                continue                                           # o gün hiç bakılmadı
            plan, yazi = manuel.calis(borsa=borsa, anahtarlar={}, yazdir=False)
            n_islem += len(plan["sat"]) + len(plan["al"])
            uygula(ex, plan)
        oz = pd.read_csv("durum/manuel_ozsermaye.csv")
        fark = np.abs(oz["ozsermaye"] / oz["model_ozsermaye"] - 1).max()
        print(f"OK  elle mod: {len(oz)} gün, {n_islem} alım/satım (2 gün geç, 1 gün hiç bakılmadı); gerçek "
              f"{(oz['ozsermaye'].iloc[-1] / oz['ozsermaye'].iloc[0] - 1) * 100:+.2f}% model "
              f"{(oz['model_ozsermaye'].iloc[-1] / oz['model_ozsermaye'].iloc[0] - 1) * 100:+.2f}%, en büyük sapma %{fark * 100:.2f}")
        print("\nÖrnek talimat:\n" + yazi)
        assert fark < 0.04, fark
        top = json.load(open("durum/manuel_durum.json", encoding="utf-8"))
        hareket = [x["usdt"] for x in top["para_hareketleri"]]
        assert len(hareket) == 1 and abs(hareket[0] / 3000 - 1) < 0.01, hareket
        assert abs(top["yatirilan"] - (1000 + hareket[0])) < 0.01 and oz["net_yatirilan"].iloc[-1] == round(top["yatirilan"], 2)
        print(f"OK  para ekleme algılandı: +{top['para_hareketleri'][0]['usdt']} USDT, yatırılan {top['yatirilan']:.2f}")
    finally:
        A.COINLER, A.STRATEJILER, A.GUN_KAPANIS_TR, A.GERCEK_SERMAYE_TAVANI, A.OGRENME_HIZI, A.DENGELEME_ESIGI = eski_ayar
        os.chdir(eski); shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    logging.getLogger("ogrenen").setLevel(logging.ERROR)
    test_manuel()
    print("\nElle mod testi geçti.")
