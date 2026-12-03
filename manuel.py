"""ÖĞRENEN BOT — ELLE UYGULAMA MODU (sadece okuma izinli API anahtarı; bot emir GÖNDERMEZ).

Her gün 22:00'den (TR) sonra çalıştır:  manuel.bat   (ya da Görev Zamanlayıcı otomatik çalıştırır)
Bot bakiyeni okur, öğrenen sistemin bugünkü hedef portföyünü hesaplar ve sana kısa bir yapılacaklar listesi verir:
  1) iptal edilecek stop emirleri  2) satışlar  3) alışlar  4) konacak stop emirleri
Liste ekrana yazılır, durum/manuel_talimat.txt'ye kaydedilir ve (ayarlıysa) Telegram'la telefonuna gönderilir.
Aynı gün tekrar çalıştırırsan listeyi o anki bakiyene göre yeniden hesaplar (yaptıkların düşülür).
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd
import requests

import ayarlar as A
import ogren as O
import saglik as SG
from bot import durum as D

MOD = "manuel"


def coin_adi(c):
    return c.split("/")[0]


def plan_yap(hedef, stoplar, fiyat, bakiye, acik, tavan, borsa, esik_orani):
    """Saf hesap (test edilebilir). -> dict(E, iptal, sat, al, stop, ayni, coinler)
    hedef: {coin: oran}  stoplar: [{coin, stop, oran}]  bakiye: {varlık: toplam}  acik: {coin: [{id, stop, adet}]}"""
    coinler = list(fiyat)
    adet = {c: bakiye.get(coin_adi(c), 0.0) for c in coinler}
    coin_deger = sum(adet[c] * fiyat[c] for c in coinler)
    usdt = bakiye.get("USDT", 0.0)
    # tavan None: spot cüzdandaki her şey (USDT + 10 coin) botun parası sayılır. Diğer paranı Fonlama cüzdanında tut.
    E = coin_deger + (usdt if tavan is None else min(usdt, max(0.0, tavan - coin_deger)))
    sat, al, son_adet = [], [], dict(adet)
    for c in coinler:
        h = hedef.get(c, 0.0)
        mevcut = adet[c] * fiyat[c]
        min_t = borsa.min_tutar(c)
        esik = max(min_t * 1.1, esik_orani * E)
        fark = E * h - mevcut
        if h == 0 and mevcut >= min_t:
            sat.append({"coin": c, "adet": adet[c], "tutar": mevcut, "tumu": True})
            son_adet[c] = 0.0
        elif h > 0 and fark <= -esik:
            q = -fark / fiyat[c]
            sat.append({"coin": c, "adet": q, "tutar": -fark, "tumu": False})
            son_adet[c] = adet[c] - q
        elif h > 0 and fark >= esik:
            al.append({"coin": c, "tutar": fark})
            son_adet[c] = adet[c] + fark / fiyat[c] * (1 - A.KOMISYON)
    # alışlar eldeki USDT'yi (satışlar dahil) aşmasın
    kasa = (E - coin_deger) + sum(s["tutar"] for s in sat) * (1 - A.KOMISYON)
    for a in sorted(al, key=lambda x: -x["tutar"]):
        a["tutar"] = max(0.0, min(a["tutar"], kasa * 0.995))
        kasa -= a["tutar"]
    al = [a for a in al if a["tutar"] >= borsa.min_tutar(a["coin"]) * 1.05]
    # stop: her coin için en büyük paylı sürümün stopu, coinin tamamı için tek emir
    lider_stop = {}
    for s in sorted(stoplar, key=lambda x: -x["oran"]):
        lider_stop.setdefault(s["coin"], s["stop"])
    islem_goren = {x["coin"] for x in sat} | {x["coin"] for x in al}
    iptal, stop_koy, ayni = [], [], []
    for c in coinler:
        mevcut_emir = acik.get(c, [])
        q = son_adet.get(c, 0.0)
        st = lider_stop.get(c)
        istenen = st is not None and hedef.get(c, 0) > 0 and q * st * (1 - A.STOP_LIMIT_PAYI) >= borsa.min_tutar(c)
        if istenen and c not in islem_goren and len(mevcut_emir) == 1 and \
                abs(mevcut_emir[0]["stop"] / st - 1) < 0.02 and abs(mevcut_emir[0]["adet"] / max(q, 1e-12) - 1) < 0.03:
            # stop %2'den az değiştiyse dokunma (her gün uğraştırmasın)
            ayni.append({"coin": c, "stop": mevcut_emir[0]["stop"]})
            continue
        if mevcut_emir:
            iptal += [{"coin": c, **e} for e in mevcut_emir]
        if istenen:
            stop_koy.append({"coin": c, "adet": q, "stop": st, "limit": st * (1 - A.STOP_LIMIT_PAYI)})
    return {"E": E, "iptal": iptal, "sat": sat, "al": al, "stop": stop_koy, "ayni": ayni, "son_adet": son_adet}


def para_akisi(onceki, bakiye, fiyat):
    """Son çalıştırmadan beri spot cüzdana eklenen (+) / çekilen (-) para tahmini (USDT).
    Bakiyelerdeki değişim şimdiki fiyatlarla değerlenir; alım-satım ve stop dolumları kendi içinde birbirini götürür,
    geriye sadece dışarıdan giren/çıkan para kalır. Küçük farklar (fiyat oynaması, ücret) eşiğin altında kalır."""
    if not onceki:
        return 0.0
    d_usdt = bakiye.get("USDT", 0.0) - onceki.get("USDT", 0.0)
    d_coin = {c: (bakiye.get(coin_adi(c), 0.0) - onceki.get(coin_adi(c), 0.0)) * fiyat[c] for c in fiyat}
    akis = d_usdt + sum(d_coin.values())
    islem_hacmi = sum(abs(v) for v in d_coin.values())
    E = bakiye.get("USDT", 0.0) + sum(bakiye.get(coin_adi(c), 0.0) * fiyat[c] for c in fiyat)
    esik = max(3.0, 0.02 * E + 0.10 * islem_hacmi)
    return akis if abs(akis) > esik else 0.0


def metin(plan, borsa, kapanis_tr, hedef, model, yatirilan, akis=0.0):
    ex = borsa.ex
    a = lambda c, x: ex.amount_to_precision(c, x)
    p = lambda c, x: ex.price_to_precision(c, x)
    E = plan["E"]
    satir = [f"ÖĞRENEN BOT — {kapanis_tr} TR talimatı",
             f"Özsermaye {E:.2f} USDT | yatırılan {yatirilan:.2f} -> kâr {E - yatirilan:+.2f} "
             f"({(E / yatirilan - 1) * 100:+.2f}%) | model kârı {model - yatirilan:+.2f} ({(model / yatirilan - 1) * 100:+.2f}%)"]
    if akis:
        satir.append(f"(Hesaba {'para EKLENDİ' if akis > 0 else 'para ÇEKİLDİ'}: {akis:+.2f} USDT — kâra sayılmadı, "
                     f"yatırılana eklendi; hedefler yeni tutara göre)")
    hp = ", ".join(f"{coin_adi(c)} %{v * 100:.0f}" for c, v in sorted(hedef.items(), key=lambda x: -x[1]) if v > 0.005)
    satir.append(f"Hedef: {hp or 'tamamen nakit (USDT)'}")
    n = 0
    if not (plan["iptal"] or plan["sat"] or plan["al"] or plan["stop"]):
        satir.append("\nBUGÜN YAPILACAK BİR ŞEY YOK. Stoplar aynı kalsın.")
        return "\n".join(satir)
    if plan["iptal"]:
        satir.append("\n1) BU STOP EMİRLERİNİ İPTAL ET (Binance > Spot > Açık Emirler):")
        for e in plan["iptal"]:
            satir.append(f"   - {coin_adi(e['coin'])}: stop {p(e['coin'], e['stop'])}, adet {a(e['coin'], e['adet'])}")
    if plan["sat"]:
        satir.append("\n2) SAT (Spot > Market > Sat > Miktar):")
        for s in plan["sat"]:
            satir.append(f"   - {coin_adi(s['coin'])}: {'HEPSİNİ' if s['tumu'] else a(s['coin'], s['adet'])} "
                         f"(~{s['tutar']:.2f} USDT)")
    if plan["al"]:
        satir.append("\n3) AL (Spot > Market > Al > Toplam USDT):")
        for x in plan["al"]:
            satir.append(f"   - {coin_adi(x['coin'])}: {x['tutar']:.2f} USDT")
    if plan["stop"]:
        satir.append("\n4) STOP KOY (Spot > Stop Limit > Sat). Alışlardan sonra elindeki miktarı yaz:")
        for s in plan["stop"]:
            satir.append(f"   - {coin_adi(s['coin'])}: Stop {p(s['coin'], s['stop'])}  Limit {p(s['coin'], s['limit'])}  "
                         f"Miktar ~{a(s['coin'], s['adet'])} (elindekinin tamamı)")
    if plan["ayni"]:
        satir.append("\nAynı kalan stoplar: " + ", ".join(f"{coin_adi(x['coin'])} {x['stop']:g}" for x in plan["ayni"]))
    return "\n".join(satir)


def telegram_gonder(yazi, anahtarlar):
    tok = anahtarlar.get("TELEGRAM_TOKEN")
    if not tok:
        return False
    try:
        sohbet = anahtarlar.get("TELEGRAM_CHAT_ID")
        if not sohbet:
            r = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates", timeout=20).json()
            sohbetler = [u["message"]["chat"]["id"] for u in r.get("result", []) if "message" in u]
            if not sohbetler:
                print("Telegram: önce botuna Telegram'dan bir mesaj (ör. 'merhaba') gönder, sonra tekrar dene.")
                return False
            sohbet = sohbetler[-1]
            with open("anahtarlar.txt", "a", encoding="utf-8") as f:
                f.write(f"\nTELEGRAM_CHAT_ID={sohbet}\n")
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          data={"chat_id": sohbet, "text": yazi[:4000]}, timeout=20)
        return r.ok
    except requests.RequestException as e:
        print(f"Telegram'a gönderilemedi: {e}")
        return False


def ozsermaye_yaz(zaman, E, model, yatirilan, baslangic):
    """Günde bir satır. Eski (3 sütunlu) dosyayı net_yatirilan sütunuyla günceller."""
    yol = os.path.join(D.KLASOR, "manuel_ozsermaye.csv")
    os.makedirs(D.KLASOR, exist_ok=True)
    if os.path.exists(yol):
        with open(yol, encoding="utf-8") as f:
            satirlar = f.read().splitlines()
        if satirlar and "net_yatirilan" not in satirlar[0]:
            satirlar = [satirlar[0] + ",net_yatirilan"] + [x + f",{baslangic:.2f}" for x in satirlar[1:] if x.strip()]
            with open(yol, "w", encoding="utf-8") as f:
                f.write("\n".join(satirlar) + "\n")
    else:
        with open(yol, "w", encoding="utf-8") as f:
            f.write("gun_kapanisi_utc,ozsermaye,model_ozsermaye,net_yatirilan\n")
    with open(yol, "a", encoding="utf-8") as f:
        f.write(f"{zaman},{E:.2f},{model:.2f},{yatirilan:.2f}\n")


def calis(borsa=None, anahtarlar=None, yazdir=True):
    """Tek seferlik: hesapla, talimatı üret, kaydet, gönder. -> (plan, metin)"""
    import calistir as C
    anahtarlar = anahtarlar if anahtarlar is not None else C.anahtar_oku()
    borsa = borsa or C.spot_borsa_kur("manuel")
    bot = C.OgrenenCanli(MOD, borsa=borsa)
    son = bot.son_kapanan()
    ver = bot.gunluk_veri()
    if "BTC/USDT" not in ver or ver["BTC/USDT"]["time"].iloc[-1] < son:
        raise RuntimeError("Bugünün verisi henüz oluşmadı (22:00'yi birkaç dakika geçince tekrar dene).")
    ver = {c: g[g["time"] <= son].reset_index(drop=True) for c, g in ver.items()}
    Edf, H, coinler = O.hepsini_kos(ver, bot.liste, bot.ayar)
    gunler, E, anah = Edf.index, Edf.values, list(Edf.columns)
    i_son = int(gunler.get_loc(son))
    e0 = bot.ayar.baslangic
    w = O.paylar(E[i_son], e0, A.OGRENME_HIZI)
    fiyat = {c: borsa.fiyat(c) for c in coinler}
    hedef, stoplar = O.hedef_portfoy(ver, bot.liste, w, bot.ayar, fiyat)
    bakiye = borsa.bakiye(tum=True)
    acik = {c: borsa.acik_stoplar(c) for c in coinler if bakiye.get(coin_adi(c), 0) > 0}
    plan = plan_yap(hedef, stoplar, fiyat, bakiye, acik, None, borsa, A.DENGELEME_ESIGI)
    top = D.yukle(MOD)
    if top is None:
        top = {"baslangic_zamani": str(bot.simdi()), "baslangic": plan["E"], "model_M": plan["E"], "w": {},
               "son_islenen": None}
    top.setdefault("yatirilan", top["baslangic"])
    varliklar = ["USDT"] + [coin_adi(c) for c in coinler]
    simdiki = {k: float(bakiye.get(k, 0.0)) for k in varliklar}
    akis = para_akisi(top.get("son_bakiye"), simdiki, fiyat)
    if top["son_islenen"] != str(son):
        w_eski = np.array([top["w"].get(k, 0.0) for k in anah])
        if w_eski.sum() > 0 and top["son_islenen"]:
            w_eski = w_eski / w_eski.sum()
            i_bas = int(gunler.searchsorted(pd.Timestamp(top["son_islenen"]), side="right")) - 1
            M = top["model_M"]
            for i in range(i_bas + 1, i_son + 1):
                M, w_eski, _, _ = O.adim(M, w_eski, E, H, i, A.OGRENME_HIZI, e0, C.MAL)
            top["model_M"] = M
        top["w"] = dict(zip(anah, w.tolist()))
        top["son_islenen"] = str(son)
        yeni_gun = True
    else:
        yeni_gun = False
    if akis:
        # dışarıdan para girdi/çıktı: kâr sayılmaz; model de aynı parayı almış gibi düzeltilir
        top["yatirilan"] += akis
        top["model_M"] += akis
        top.setdefault("para_hareketleri", []).append({"zaman": str(bot.simdi()), "usdt": round(akis, 2)})
    top["son_bakiye"] = simdiki
    ek = []                                         # sağlık uyarıları + haftalık özet (talimatın altına)
    if yeni_gun:
        try:
            ek += SG.onceki_plan_uyarilari(top.get("son_plan"), simdiki, fiyat)
        except Exception:
            pass
        ozsermaye_yaz(son + pd.Timedelta(days=1), plan["E"], top["model_M"], top["yatirilan"], top["baslangic"])
    top["son_plan"] = {k: plan[k] for k in ("E", "iptal", "sat", "al", "stop")}
    bugun_tr = son + pd.Timedelta(days=1, hours=3)
    try:
        oz, _ = SG.oku(D.KLASOR)
        ek += SG.uyarilar(oz, son + pd.Timedelta(days=1))
        if yeni_gun and SG.ozet_zamani_mi(top, bugun_tr):
            ek += [""] + SG.haftalik_ozet(oz, top)
            top["son_haftalik_ozet"] = str(bugun_tr)
    except Exception as e:                          # rapor hatası talimatı asla engellemesin
        ek.append(f"(sağlık kontrolü yapılamadı: {e})")
    D.kaydet(MOD, top)
    kapanis_tr = bugun_tr.strftime("%d.%m %H:%M")
    yazi = metin(plan, borsa, kapanis_tr, hedef, top["model_M"], top["yatirilan"], akis)
    while ek and ek[0] == "":
        ek.pop(0)
    if ek:
        yazi += "\n\n" + "\n".join(x if (x == "" or x.startswith(("HAFTALIK", "  "))) else f"! {x}" for x in ek)
    with open(os.path.join(D.KLASOR, "manuel_talimat.txt"), "w", encoding="utf-8") as f:
        f.write(yazi + "\n")
    if yazdir:
        print("\n" + yazi + "\n")
    if telegram_gonder(yazi, anahtarlar):
        print("(Telegram'a gönderildi)")
    return plan, yazi


def uyanik_tut(acik=True):
    """Windows: çalışırken bilgisayar uykuya geçmesin (Görev Zamanlayıcı uyandırdığında)."""
    if os.name != "nt":
        return
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if acik else 0))


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    otomatik = "--otomatik" in sys.argv          # Görev Zamanlayıcı: veri hazır olana kadar bekle, sonra çık
    if otomatik:
        uyanik_tut(True)
    for deneme in range(30 if otomatik else 1):
        try:
            calis()
            break
        except RuntimeError as e:
            if not otomatik:
                sys.exit(str(e))
            time.sleep(60)
        except Exception as e:                     # internet yok vb.
            if not otomatik:
                raise
            print(f"Hata: {e}; 1 dk sonra tekrar")
            time.sleep(60)
    if otomatik:
        time.sleep(20 * 60)                        # talimat dosyası okunabilsin / Telegram gönderimi bitsin diye 20 dk uyanık kal
        uyanik_tut(False)
