"""Sağlık kontrolü / haftalık özet. python -m pytest testler/test_saglik.py"""
import os
import shutil
import tempfile

import pandas as pd

import saglik as S


def _dosya(klasor, satirlar):
    os.makedirs(klasor, exist_ok=True)
    with open(os.path.join(klasor, "manuel_ozsermaye.csv"), "w", encoding="utf-8") as f:
        f.write("gun_kapanisi_utc,ozsermaye,model_ozsermaye,net_yatirilan\n")
        for s in satirlar:
            f.write(",".join(map(str, s)) + "\n")


def test_para_ekleme_kar_sayilmaz_ve_uyarilar():
    tmp = tempfile.mkdtemp()
    try:
        g = pd.date_range("2026-10-01 19:00", periods=10, freq="D")
        e = [100, 101, 102, 302, 303, 290, 250, 240, 245, 246]      # 4. gün +200 para eklendi
        m = [100, 101, 102, 302, 303, 291, 251, 241, 246, 247]
        y = [100, 100, 100, 300, 300, 300, 300, 300, 300, 300]
        _dosya(tmp, zip(g, e, m, y))
        oz, _ = S.oku(tmp)
        b = S.birim_seri(oz)
        assert abs(b.iloc[3] - 1.02) < 1e-9                         # eklenen 200 getiri sayılmadı
        u = S.uyarilar(oz, g[-1])
        assert any("zirvesinden" in x for x in u), u                # 303 -> 246: ~%19 düşüş
        assert not any("sapmış" in x for x in u)
        o = S.haftalik_ozet(oz)
        assert o[0] == "HAFTALIK ÖZET" and "kârı" in o[2]
        assert S.ozet_zamani_mi({}, pd.Timestamp("2026-10-26 22:00"))           # pazartesi
        assert not S.ozet_zamani_mi({"son_haftalik_ozet": "2026-10-26 22:00"}, pd.Timestamp("2026-10-27 22:00"))
        assert S.ozet_zamani_mi({"son_haftalik_ozet": "2026-10-19 22:00"}, pd.Timestamp("2026-10-27 22:00"))
        assert "RAPOR" in S.uzun_rapor(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_onceki_plan():
    f = {"BNB/USDT": 1000.0, "ETH/USDT": 3000.0}
    u = S.onceki_plan_uyarilari({"sat": [{"coin": "BNB/USDT", "tumu": True, "tutar": 30}],
                                 "al": [{"coin": "ETH/USDT", "tutar": 20}]}, {"BNB": 0.03, "ETH": 0.0}, f)
    assert len(u) == 2
    u = S.onceki_plan_uyarilari({"sat": [{"coin": "BNB/USDT", "tumu": True, "tutar": 30}],
                                 "al": [{"coin": "ETH/USDT", "tutar": 20}]}, {"BNB": 0.0, "ETH": 0.0066}, f)
    assert u == []
    assert S.onceki_plan_uyarilari(None, {}, f) == []
