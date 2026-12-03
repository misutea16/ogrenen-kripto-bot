"""ÖĞRENEN BOT — SAĞLIK KONTROLÜ ve HAFTALIK ÖZET (internetsiz, sadece durum klasöründeki dosyaları okur).

Talimat metninin sonuna eklenir (Telegram'a da gider). Böylece günlük/haftalık kontrol için ayrı bir araca gerek kalmaz:
  * Uyarılar: zirveden büyük düşüş, gerçek hesabın modelden sapması, atlanan günler, dünkü talimatın
    uygulanmamış görünmesi.
  * Haftalık özet: her pazartesi talimatında (ya da son özetten 7+ gün geçtiyse) bu hafta ve başlangıçtan beri.
Tek başına:  python saglik.py   (ya da rapor.bat) -> uzun rapor.
"""
import json
import os

import pandas as pd

KLASOR = "durum"
DUSUS_UYARI = 0.15        # özsermaye (yatırılana göre) zirveden %15 düştüyse uyar
DUSUS_ALARM = 0.25
SAPMA_UYARI = 0.03        # gerçek hesap modelden %3'ten fazla saptıysa uyar


def oku(klasor=KLASOR):
    """-> (özsermaye DataFrame ya da None, durum dict ya da None)"""
    oz, top = None, None
    yol = os.path.join(klasor, "manuel_ozsermaye.csv")
    if os.path.exists(yol):
        try:
            oz = pd.read_csv(yol, parse_dates=["gun_kapanisi_utc"])
            if "net_yatirilan" not in oz:
                oz["net_yatirilan"] = oz["ozsermaye"].iloc[0]
            oz = oz.dropna(subset=["ozsermaye"]).drop_duplicates("gun_kapanisi_utc", keep="last")
            oz = oz.sort_values("gun_kapanisi_utc").reset_index(drop=True)
        except Exception:
            oz = None
    yol = os.path.join(klasor, "manuel_durum.json")
    if os.path.exists(yol):
        try:
            with open(yol, encoding="utf-8") as f:
                top = json.load(f)
        except Exception:
            top = None
    return oz, top


def birim_seri(oz: pd.DataFrame, sutun="ozsermaye") -> pd.Series:
    """Para ekleme/çekmeden arındırılmış büyüme serisi (1 ile başlar): 'pay değeri' yöntemi.
    Her gün: getiri = (bugünkü özsermaye - bugün eklenen para) / dünkü özsermaye."""
    e = oz[sutun].astype(float).values
    y = oz["net_yatirilan"].astype(float).values
    deger = [1.0]
    for i in range(1, len(e)):
        akis = y[i] - y[i - 1]
        r = (e[i] - akis) / e[i - 1] if e[i - 1] > 0 else 1.0
        deger.append(deger[-1] * r)
    return pd.Series(deger, index=oz["gun_kapanisi_utc"])


def onceki_plan_uyarilari(onceki_plan, bakiye, fiyat):
    """Dünkü talimatta 'HEPSİNİ SAT' denen coin hâlâ duruyor ya da 'AL' denen coin hiç alınmamış görünüyorsa."""
    out = []
    if not onceki_plan:
        return out
    for s in onceki_plan.get("sat", []):
        c = s["coin"]
        ad = c.split("/")[0]
        if s.get("tumu") and c in fiyat and bakiye.get(ad, 0.0) * fiyat[c] >= 0.8 * s.get("tutar", 0) > 5:
            out.append(f"Önceki talimattaki {ad} SATIŞI yapılmamış görünüyor (bugünkü listeye göre davran).")
    for a in onceki_plan.get("al", []):
        c = a["coin"]
        ad = c.split("/")[0]
        if c in fiyat and a.get("tutar", 0) > 5 and bakiye.get(ad, 0.0) * fiyat[c] < 0.2 * a["tutar"]:
            out.append(f"Önceki talimattaki {ad} ALIMI yapılmamış görünüyor (stop çalışmış da olabilir; "
                       f"bugünkü listeye göre davran).")
    return out


def uyarilar(oz, simdi=None):
    """Özsermaye dosyasından uyarı satırları."""
    out = []
    if oz is None or len(oz) < 2:
        return out
    g = birim_seri(oz)
    dusus = 1 - g.iloc[-1] / g.cummax().iloc[-1]
    if dusus >= DUSUS_ALARM:
        out.append(f"ALARM: hesap zirvesinden %{dusus * 100:.0f} aşağıda (geçmiş testte en kötü ~%27-33). "
                   f"Kurala sadık kal; panikle elle satma, ama kaybetmeyi göze alamayacağın parayı da ekleme.")
    elif dusus >= DUSUS_UYARI:
        out.append(f"Uyarı: hesap zirvesinden %{dusus * 100:.0f} aşağıda (bu sistemde normal sayılabilir, izle).")
    son = oz.iloc[-1]
    if son["model_ozsermaye"] > 0:
        sapma = son["ozsermaye"] / son["model_ozsermaye"] - 1
        if abs(sapma) > SAPMA_UYARI:
            out.append(f"Uyarı: gerçek hesap modelden %{sapma * 100:+.1f} sapmış. Talimatlar tam uygulanıyor mu, "
                       f"stoplar konuyor mu, spot cüzdanda bota ait olmayan para/coin var mı?")
    if simdi is not None:
        bas = max(simdi - pd.Timedelta(days=14), oz["gun_kapanisi_utc"].iloc[0] - pd.Timedelta(days=1))
        pencere = int(round((simdi - bas) / pd.Timedelta(days=1)))
        eksik = pencere - int((oz["gun_kapanisi_utc"] > bas).sum())
        if pencere >= 7 and eksik >= 4:
            out.append(f"Not: son {pencere} günün {eksik}'inde talimat oluşmamış (bilgisayar kapalı/uykuda?). "
                       f"Stoplar Binance'te durduğu için sorun büyük değil ama alım/satımlar gecikiyor.")
    return out


def haftalik_ozet(oz, top=None):
    """Kısa haftalık özet satırları."""
    if oz is None or len(oz) < 2:
        return []
    g = birim_seri(oz)
    m = birim_seri(oz, "model_ozsermaye")
    son_t = g.index[-1]
    once = g[g.index <= son_t - pd.Timedelta(days=7)]
    hafta = g.iloc[-1] / once.iloc[-1] - 1 if len(once) else g.iloc[-1] / g.iloc[0] - 1
    hafta_m = m.iloc[-1] / m[m.index <= son_t - pd.Timedelta(days=7)].iloc[-1] - 1 if len(once) else m.iloc[-1] - 1
    son = oz.iloc[-1]
    gun = (son_t - g.index[0]).days
    dd = (g / g.cummax() - 1).min()
    return [
        "HAFTALIK ÖZET",
        f"  Bu hafta: hesap {hafta * 100:+.2f}% | model {hafta_m * 100:+.2f}%",
        f"  Başlangıçtan beri ({gun} gün): hesap kârı {(son['ozsermaye'] / son['net_yatirilan'] - 1) * 100:+.2f}% | "
        f"model kârı {(son['model_ozsermaye'] / son['net_yatirilan'] - 1) * 100:+.2f}% | en büyük düşüş %{abs(dd) * 100:.1f}",
        f"  Özsermaye {son['ozsermaye']:.2f} USDT, yatırılan {son['net_yatirilan']:.2f} USDT "
        f"({son['ozsermaye'] - son['net_yatirilan']:+.2f})",
        "  Hatırlatma: bu sistem çoğu zaman nakitte bekler; birkaç haftalık sonuca bakıp ayar değiştirme.",
    ]


def ozet_zamani_mi(top, bugun: pd.Timestamp) -> bool:
    """Pazartesi talimatında ya da son özetten 7+ gün geçtiyse True."""
    son = (top or {}).get("son_haftalik_ozet")
    if son is None:
        return bugun.dayofweek == 0
    gecen = bugun.normalize() - pd.Timestamp(son).normalize()
    return (bugun.dayofweek == 0 and gecen >= pd.Timedelta(days=1)) or gecen >= pd.Timedelta(days=7)


def uzun_rapor(klasor=KLASOR):
    oz, top = oku(klasor)
    if oz is None or len(oz) < 2:
        return "Henüz rapor için yeterli veri yok (durum\\manuel_ozsermaye.csv en az 2 gün içermeli)."
    satir = ["ÖĞRENEN BOT — RAPOR", ""]
    satir += haftalik_ozet(oz, top)
    g = birim_seri(oz)
    ay = g.resample("ME").last()
    onceki = pd.concat([pd.Series([1.0]), ay.iloc[:-1]]).values
    satir += ["", "AYLIK (hesap, para ekleme/çekme hariç):"]
    satir += [f"  {t:%Y-%m}: {(v / o - 1) * 100:+.2f}%" for t, v, o in zip(ay.index, ay.values, onceki)]
    u = uyarilar(oz, pd.Timestamp.now('UTC').tz_localize(None))
    satir += ["", "UYARILAR:"] + ([f"  - {x}" for x in u] or ["  yok"])
    if top and top.get("para_hareketleri"):
        satir += ["", "PARA HAREKETLERİ:"] + [f"  {x['zaman']}: {x['usdt']:+.2f} USDT" for x in top["para_hareketleri"]]
    return "\n".join(satir)


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    print(uzun_rapor())
