"""ÖĞRENEN BOT — ödül/ceza sistemiyle kendini güncelleyen günlük sistem.

  python calistir.py                 PAPER: gerçek fiyatlar, sahte para (her gün GUN_KAPANIS_TR saatinde karar)
  python calistir.py --mod demo      demo.binance.com spot hesabında gerçek emir akışı (sahte bakiye)
  python calistir.py --mod gercek    GERÇEK PARA, sadece spot, kaldıraçsız (README'deki kontrol listesi!)
  python calistir.py --durum [--mod demo|gercek]
  python calistir.py --gecmis        aynı kuralın 2020'den bugüne geçmiş sonucu (kendi verisiyle)

Demo/gerçek: her gün karar anında 152 sürümün o anki pozisyonları paylarla ağırlıklandırılır -> hedef portföy.
Bot spot hesabını bu hedefe getirir; gün içinde sürümlerin stop seviyeleri dakikada bir izlenir.
Çalışırken: 'DURDUR' dosyası -> yeni alım yok.  'HEPSINI_KAPAT' dosyası -> botun tüm coinleri satılır, kilitlenir.

Nasıl çalışır: ogren.py dosyasının başındaki açıklamaya bak.
"""
import argparse
import csv
import logging
import os
import shutil
import sys
import time

os.chdir(os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd

import ayarlar as A
import canli as K
import ogren as O
from bot import durum as D
from bot import motor

log = logging.getLogger("ogrenen")
MOD = "paper"
MAL = A.KOMISYON + A.KAYMA
GUN = pd.Timedelta(days=1)


def log_kur():
    os.makedirs(D.KLASOR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), D.log_dosyasi(os.path.join(D.KLASOR, f"{MOD}.log"))):
        h.setFormatter(fmt)
        log.addHandler(h)


def borsa_kur():
    import ccxt
    return ccxt.binance({"enableRateLimit": True, "options": {"fetchMarkets": {"types": ["spot"]}}})


def motor_ayari():
    return motor.MotorAyar(baslangic=10_000.0, risk_orani=A.RISK_ORANI, max_poz_orani=A.MAX_POZ_ORANI,
                           max_poz=A.MAX_POZ, komisyon=A.KOMISYON, kayma=A.KAYMA, min_islem=A.MIN_ISLEM_USDT,
                           rejim_gun=A.REJIM_GUN)


class Veri:
    """4 saatlik (ya da 1 saatlik) mumları 'veri' klasöründe saklar; her seferinde sadece yenilerini indirir.
    İlk açılışta kripto_bot_v2'nin indirdiği dosyalar varsa onları başlangıç olarak kopyalar (hızlı başlar)."""

    def __init__(self, ex, kapanis_utc, klasor="veri"):
        self.ex = ex
        self.alt = "4h" if kapanis_utc % 4 == 0 else "1h"
        self.alt_ms = ex.parse_timeframe(self.alt) * 1000
        self.klasor = klasor
        os.makedirs(klasor, exist_ok=True)

    def yol(self, coin):
        return os.path.join(self.klasor, f"{coin.replace('/', '')}_{self.alt}.csv")

    def _indir(self, coin, since, bitis):
        """[since, bitis) aralığındaki KAPANMIŞ mumlar."""
        simdi = self.ex.milliseconds()
        bitis = min(bitis, simdi)
        out = []
        while since + self.alt_ms <= bitis:
            p = self.ex.fetch_ohlcv(coin, self.alt, since=since, limit=1000)
            if not p:
                since += 1000 * self.alt_ms          # coin o tarihte listelenmemiş
                continue
            out += [r for r in p if r[0] < bitis and r[0] + self.alt_ms <= simdi]
            if p[-1][0] + self.alt_ms >= bitis or len(p) < 1000:
                break
            since = p[-1][0] + self.alt_ms
        return out

    def guncelle(self, coin) -> pd.DataFrame:
        yol = self.yol(coin)
        tam = yol + ".tam"          # varsa: geçmişin başı (GECMIS_BAS'tan itibaren) eksiksiz
        tohum = os.path.join("..", "kripto_bot_v2", "veri", os.path.basename(yol))
        if not os.path.exists(yol) and os.path.exists(tohum):
            shutil.copy(tohum, yol)
        kolon = ["time", "open", "high", "low", "close", "volume"]
        df = pd.read_csv(yol, parse_dates=["time"]) if os.path.exists(yol) else pd.DataFrame(columns=kolon)
        df["time"] = pd.to_datetime(df["time"])
        bas = pd.Timestamp(A.GECMIS_BAS)
        ek = []
        if not os.path.exists(tam) and (not len(df) or df["time"].min() > bas + pd.Timedelta(days=2)):
            bitis = int(df["time"].min().value // 10**6) if len(df) else self.ex.milliseconds()
            log.info(f"{coin}: {self.alt} geçmişi {A.GECMIS_BAS}'den indiriliyor (bir kez, biraz sürebilir)...")
            ek += self._indir(coin, int(bas.value // 10**6), bitis)
        since = int(df["time"].max().value // 10**6) + self.alt_ms if len(df) else None
        if ek and since is None:
            since = ek[-1][0] + self.alt_ms
        if since is not None:
            ek += self._indir(coin, since, self.ex.milliseconds() + self.alt_ms)
        if ek:
            y = pd.DataFrame(ek, columns=kolon)
            y["time"] = pd.to_datetime(y["time"], unit="ms")
            df = pd.concat([df, y]) if len(df) else y
            df = df.drop_duplicates("time").sort_values("time")
            df.to_csv(yol + ".tmp", index=False)          # atomik: aynı klasörde paper + demo birlikte çalışabilir
            os.replace(yol + ".tmp", yol)
        if not os.path.exists(tam) and len(df):
            open(tam, "w").close()
        return df.reset_index(drop=True)


class Ogrenen:
    def __init__(self):
        self.ex = borsa_kur()
        self.ex.load_markets()
        self.coinler = [c for c in A.COINLER if c in self.ex.markets]
        self.kapanis_tr = int(A.GUN_KAPANIS_TR) % 24
        self.kapanis_utc = (self.kapanis_tr - 3) % 24
        self.veri = Veri(self.ex, self.kapanis_utc)
        self.ayar = motor_ayari()
        self.liste = O.surumler(A.STRATEJILER)
        self.top = D.yukle(MOD)
        if self.top:
            log.info(f"Kaldığı yerden devam ediyor. Son işlenen gün: {self.top['son_islenen']} | "
                     f"özsermaye {self.top['M']:.2f} USDT")

    # ---------------- zaman
    def simdi(self):
        return pd.to_datetime(self.ex.milliseconds(), unit="ms")

    def son_kapanan(self):
        """Son kapanan günün etiketi (gün başlangıcı, UTC)."""
        k = pd.Timedelta(hours=self.kapanis_utc)
        return (self.simdi() - k).normalize() + k - GUN

    def sonraki_karar_tr(self):
        return self.son_kapanan() + 2 * GUN + pd.Timedelta(hours=3)

    # ---------------- veri
    def gunluk_veri(self):
        simdi = self.simdi()
        ver = {}
        for c in self.coinler:
            g = O.gunluk_uret(self.veri.guncelle(c), self.kapanis_utc, simdi)
            g = g[g["time"] >= pd.Timestamp(A.GECMIS_BAS)].reset_index(drop=True)
            if len(g) >= 30:
                ver[c] = g
        return ver

    # ---------------- ana adım
    def isle(self):
        son = self.son_kapanan()
        if self.top and pd.Timestamp(self.top["son_islenen"]) >= son:
            return False
        ver = self.gunluk_veri()
        if "BTC/USDT" not in ver or ver["BTC/USDT"]["time"].iloc[-1] < son:
            return False                     # borsa son mumları henüz yayınlamadı; birazdan tekrar
        t0 = time.time()
        Edf, H, coinler = O.hepsini_kos(ver, self.liste, self.ayar)
        gunler, E, anah = Edf.index, Edf.values, list(Edf.columns)
        i_son = int(gunler.get_loc(son))
        e0 = self.ayar.baslangic
        if self.top is None:
            w = O.paylar(E[i_son], e0, A.OGRENME_HIZI)
            self.top = {"baslangic_zamani": str(self.simdi()), "baslangic": A.PAPER_BASLANGIC, "M": A.PAPER_BASLANGIC,
                        "zirve": A.PAPER_BASLANGIC, "son_islenen": str(son), "hiz": A.OGRENME_HIZI,
                        "kapanis_tr": self.kapanis_tr, "w": dict(zip(anah, w.tolist())), "poz": {}, "lider": None}
            log.info(f"ÖĞRENEN BOT başladı: {A.PAPER_BASLANGIC:.0f} USDT (sahte), {len(anah)} sürüm, öğrenme hızı "
                     f"{A.OGRENME_HIZI}, karar saati her gün {self.kapanis_tr:02d}:00 (TR).")
            self._rapor(w, anah, H, i_son, coinler, son, gunluk=None)
        elif self.top.get("kapanis_tr", self.kapanis_tr) != self.kapanis_tr:
            # Karar saati değişti: günler artık başka saatte kapanıyor. Paylar yeni günlere göre yeniden hizalanır;
            # eski son kapanış ile yeni kapanış arasındaki birkaç saatlik getiri hesaba katılmaz.
            w = O.paylar(E[i_son], e0, A.OGRENME_HIZI)
            log.info(f"Karar saati {self.top['kapanis_tr']:02d}:00 -> {self.kapanis_tr:02d}:00 (TR) olarak değişti. "
                     f"Paylar yeni saate göre yeniden hizalandı; özsermaye aynen devam ediyor.")
            self.top["kapanis_tr"] = self.kapanis_tr
            self._rapor(w, anah, H, i_son, coinler, son, gunluk=None)
        else:
            w = np.array([self.top["w"].get(k, 0.0) for k in anah])
            w = w / w.sum() if w.sum() > 0 else O.paylar(E[i_son - 1], e0, A.OGRENME_HIZI)
            onceki = pd.Timestamp(self.top["son_islenen"])
            i_bas = int(gunler.searchsorted(onceki, side="right")) - 1
            if i_son - i_bas > 1:
                log.info(f"{i_son - i_bas} gün işlenecek (bot kapalıyken geçenler dahil)")
            M = self.top["M"]
            for i in range(i_bas + 1, i_son + 1):
                M, w, g, m = O.adim(M, w, E, H, i, A.OGRENME_HIZI, e0, MAL)
                self.top["M"], self.top["zirve"] = M, max(self.top["zirve"], M)
                self._ozsermaye_kaydet(gunler[i], M, g, m, w, anah)
                self._rapor(w, anah, H, i, coinler, gunler[i], gunluk=(g, m))
        self.top["w"] = dict(zip(anah, w.tolist()))
        self.top["son_islenen"] = str(son)
        D.kaydet(MOD, self.top)
        log.info(f"(152 sürümün hesabı {time.time() - t0:.0f} sn sürdü) Sıradaki karar ~"
                 f"{self.sonraki_karar_tr():%d.%m %H:%M} (TR)")
        return True

    def _rapor(self, w, anah, H, i, coinler, gun, gunluk):
        top = self.top
        M = top["M"]
        sira = np.argsort(-w)
        lider = anah[sira[0]]
        payli = ", ".join(f"%{w[j] * 100:.0f} {O.okunur(anah[j])}" for j in sira[:3] if w[j] >= 0.01)
        kapanis = (gun + GUN + pd.Timedelta(hours=3)).strftime("%d.%m %H:%M")
        bas = f"Gün kapandı ({kapanis} TR) | özsermaye {M:.2f} USDT ({(M / top['baslangic'] - 1) * 100:+.2f}%)"
        if gunluk:
            bas += f" | bugün {gunluk[0] * 100:+.2f}%" + (f", pay değişimi maliyeti %{gunluk[1] * 100:.3f}" if gunluk[1] > 1e-6 else "")
        log.info(bas)
        log.info(f"  Paylar (ödül/ceza sonrası): {payli}")
        if top.get("lider") and top["lider"] != lider:
            log.info(f"  ÖĞRENME: lider sürüm değişti -> {O.okunur(lider)} (eski lider son dönemde geride kaldı)")
        top["lider"] = lider
        hs = np.stack([H[k][i] for k in anah])
        net = w @ hs
        poz = {c: float(v) for c, v in zip(coinler, net) if v > 0.005}
        eski = top.get("poz", {})
        degisim = []
        for c in sorted(set(poz) | set(eski)):
            a, b = eski.get(c, 0.0), poz.get(c, 0.0)
            if abs(b - a) >= 0.01:
                degisim.append(f"{c.split('/')[0]} %{a * 100:.0f}->%{b * 100:.0f}")
        top["poz"] = poz
        pz = ", ".join(f"{c.split('/')[0]} %{v * 100:.0f}" for c, v in sorted(poz.items(), key=lambda x: -x[1])) or "yok (nakitte)"
        log.info(f"  Pozisyonlar (paranın yüzdesi): {pz}" + (f" | değişenler: {', '.join(degisim)}" if degisim else ""))
        if M < top["zirve"] * (1 - A.MAX_DUSUS_UYARI):
            log.warning(f"  DİKKAT: özsermaye zirveden %{(1 - M / top['zirve']) * 100:.0f} aşağıda.")

    def _ozsermaye_kaydet(self, gun, M, g, m, w, anah):
        yol = os.path.join(D.KLASOR, f"{MOD}_ozsermaye.csv")
        yeni = not os.path.exists(yol)
        j = int(np.argmax(w))
        with open(yol, "a", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            if yeni:
                wr.writerow(["gun_kapanisi_utc", "ozsermaye", "gun_getirisi_%", "maliyet_%", "lider_surum", "lider_payi_%"])
            wr.writerow([gun + GUN, round(M, 2), round(g * 100, 3), round(m * 100, 4), anah[j], round(w[j] * 100, 1)])

    def dongu(self):
        import ccxt
        log.info(f"Öğrenen bot çalışıyor (paper). Karar saati: her gün {self.kapanis_tr:02d}:00 (TR). Ctrl+C ile durur.")
        son_nabiz = time.time()
        hata = None
        while True:
            try:
                self.isle()
                if time.time() - son_nabiz > 3600:
                    M = self.top["M"] if self.top else A.PAPER_BASLANGIC
                    log.info(f"Bot çalışıyor | özsermaye {M:.2f} USDT | sıradaki karar ~"
                             f"{self.sonraki_karar_tr():%d.%m %H:%M} (TR)")
                    son_nabiz = time.time()
                if hata:
                    log.info(f"Bağlantı geri geldi ({(time.time() - hata[0]) / 60:.0f} dk kesikti).")
                    hata = None
            except KeyboardInterrupt:
                raise
            except ccxt.NetworkError as e:
                if hata is None:
                    hata = [time.time(), time.time()]
                    log.warning(f"Borsaya ulaşılamıyor (internet bağlantısı?). Bot bekleyip tekrar deneyecek. "
                                f"[{type(e).__name__}]")
                elif time.time() - hata[1] > 1800:
                    hata[1] = time.time()
                    log.warning(f"Borsaya hâlâ ulaşılamıyor ({(time.time() - hata[0]) / 60:.0f} dk).")
            except Exception as e:
                log.exception(f"Hata (bot devam ediyor): {e}")
                time.sleep(30)
            time.sleep(60)


# ====================================================================== DEMO / GERÇEK (spot)
def anahtar_oku(yol="anahtarlar.txt"):
    out = {}
    if os.path.exists(yol):
        for satir in open(yol, encoding="utf-8-sig"):
            if "=" in satir and not satir.strip().startswith("#"):
                k, v = satir.split("=", 1)
                if v.strip():
                    out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def spot_borsa_kur(mod):
    a = anahtar_oku()
    on = "DEMO_" if mod == "demo" else "GERCEK_"          # manuel mod da GERCEK_ anahtarı (sadece okuma) kullanır
    k, g = a.get(on + "API_KEY"), a.get(on + "API_SECRET")
    if not k or not g:
        sys.exit(f"anahtarlar.txt içinde {on}API_KEY / {on}API_SECRET yok (README.md'ye bak; anahtarlar.example.txt dosyasını kopyalayıp doldur).")
    b = K.SpotBorsa(k, g, mod)
    b.hazirla()
    return b


class OgrenenCanli(Ogrenen):
    """Paper ile AYNI öğrenme (aynı sürümler, aynı paylar); fark: paylarla ağırlıklandırılmış sürüm pozisyonları
    gerçek spot hesapta tutulur."""

    def __init__(self, mod, borsa=None):
        self.mod = mod
        self.ex = borsa_kur()                          # veri: herkese açık Binance (anahtarsız)
        self.ex.load_markets()
        self.coinler = [c for c in A.COINLER if c in self.ex.markets]
        self.kapanis_tr = int(A.GUN_KAPANIS_TR) % 24
        self.kapanis_utc = (self.kapanis_tr - 3) % 24
        self.veri = Veri(self.ex, self.kapanis_utc)
        self.ayar = motor_ayari()
        self.liste = O.surumler(A.STRATEJILER)
        self.borsa = borsa or spot_borsa_kur(mod)
        self.tavan = A.DEMO_BUTCE if mod == "demo" else A.GERCEK_SERMAYE_TAVANI
        self.top = D.yukle(mod)
        if self.top:
            log.info(f"Kaldığı yerden devam ediyor ({mod}). Son karar günü: {self.top['son_islenen']} | "
                     f"coinler: {self._adet_yazi()}")

    def kaydet(self):
        D.kaydet(self.mod, self.top)

    def _adet_yazi(self):
        a = (self.top or {}).get("adet", {})
        return ", ".join(f"{c.split('/')[0]} {v:.6g}" for c, v in a.items()) or "yok (nakitte)"

    # ---------------- hesap
    def fiyatlar(self, coinler):
        return {c: self.borsa.fiyat(c) for c in coinler}

    def uzlastir(self):
        """Kayıttaki coin miktarı, hesapta gerçekten olandan fazlaysa hesaptakini esas al (elle satılmış olabilir).
        Borsadaki stop emirlerinde kilitli coinler de sayılır."""
        b = self.borsa.bakiye(tum=True)
        for c in list(self.top["adet"]):
            gercek = b.get(c.split("/")[0], 0.0)
            if gercek < self.top["adet"][c] * 0.999 - 1e-12:
                log.warning(f"{c}: kayıtta {self.top['adet'][c]:.8g}, hesapta {gercek:.8g}. Hesaptaki esas alındı.")
                self.top["adet"][c] = gercek
            if self.top["adet"][c] <= 0:
                del self.top["adet"][c]
        return b

    def ozsermaye(self, fiyat, b=None):
        """Botun kendi hesabı: başlangıçta ayrılan para (tavanla sınırlı) + kendi alım/satımlarının sonucu.
        Hesaptaki diğer USDT ve coinler sayılmaz. -> (özsermaye, coinlerin değeri, alım için kullanılabilir USDT)"""
        b = b if b is not None else self.borsa.bakiye()
        coin = sum(v * fiyat[c] for c, v in self.top["adet"].items() if c in fiyat)
        nakit = self.top["nakit"]
        return nakit + coin, coin, max(0.0, min(nakit, b.get("USDT", 0.0)))

    def _islem_kaydet(self, coin, tur, adet, fiyat, tutar, ucret, neden):
        os.makedirs(D.KLASOR, exist_ok=True)
        yol = os.path.join(D.KLASOR, f"{self.mod}_islemler.csv")
        yeni = not os.path.exists(yol)
        with open(yol, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if yeni:
                w.writerow(["zaman_utc", "coin", "islem", "adet", "fiyat", "tutar_usdt", "ucret_usdt", "neden"])
            w.writerow([self.simdi().floor("s"), coin, tur, round(adet, 10), fiyat, round(tutar, 4), round(ucret, 4),
                        neden])

    def al(self, coin, usdt, neden):
        r = self.borsa.al(coin, usdt)
        self.top["adet"][coin] = self.top["adet"].get(coin, 0.0) + r["net_adet"]
        self.top["nakit"] -= r["tutar"] + r["ucret_usdt"]
        ucret = r["ucret_usdt"] + r["ucret_coin"] * r["fiyat"]
        self._islem_kaydet(coin, "AL", r["net_adet"], r["fiyat"], r["tutar"], ucret, neden)
        log.info(f"  AL  {coin:10s} {r['tutar']:9.2f} USDT @ {r['fiyat']:.6g}  ({neden})")
        self.kaydet()

    def sat(self, coin, adet, neden, fiyat=None):
        adet = min(adet, self.top["adet"].get(coin, 0.0))
        if adet <= 0:
            return
        f = fiyat or self.borsa.fiyat(coin)
        if adet * f < self.borsa.min_tutar(coin):
            # borsanın en küçük emir tutarının altında: satılamaz. Tamamıysa kayıttan düş (toz olarak hesapta kalır).
            if adet >= self.top["adet"].get(coin, 0.0) * 0.999:
                self.top["adet"].pop(coin, None)
                self.kaydet()
            return
        r = self.borsa.sat(coin, adet)
        self.top["adet"][coin] = self.top["adet"].get(coin, 0.0) - r["adet"]
        self.top["nakit"] += r["tutar"] - r["ucret_usdt"]
        if self.top["adet"][coin] * r["fiyat"] < 1.0:      # toz kaldıysa kayıttan düş (hesapta kalır)
            self.top["adet"].pop(coin, None)
        self._islem_kaydet(coin, "SAT", r["adet"], r["fiyat"], r["tutar"], r["ucret_usdt"], neden)
        log.info(f"  SAT {coin:10s} {r['tutar']:9.2f} USDT @ {r['fiyat']:.6g}  ({neden})")
        self.kaydet()

    def dengele(self, hedef, fiyat):
        """Spot hesabı hedef portföye getir: önce satışlar, sonra alışlar. Küçük farklar için işlem yapılmaz."""
        b = self.uzlastir()
        E, _, _ = self.ozsermaye(fiyat, b)
        alim_serbest = not os.path.exists("DURDUR")
        plan = []
        for c in sorted(set(hedef) | set(self.top["adet"])):
            if c not in fiyat:
                continue
            hedef_deger = E * hedef.get(c, 0.0)
            mevcut = self.top["adet"].get(c, 0.0) * fiyat[c]
            esik = max(self.borsa.min_tutar(c) * 1.1, A.DENGELEME_ESIGI * E)
            fark = hedef_deger - mevcut
            if hedef.get(c, 0.0) == 0 and mevcut > 0:
                plan.append((0, c, -mevcut))                # hedefte yok: hepsini sat
            elif abs(fark) >= esik:
                plan.append((0 if fark < 0 else 1, c, fark))
        for sira, c, fark in sorted(plan):
            try:
                if fark < 0:
                    tumu = hedef.get(c, 0.0) == 0
                    self.sat(c, self.top["adet"][c] if tumu else -fark / fiyat[c], "hedef portföy", fiyat[c])
                elif alim_serbest:
                    _, _, kullanilabilir = self.ozsermaye(fiyat)
                    tutar = min(fark, kullanilabilir * 0.995)
                    if tutar >= self.borsa.min_tutar(c) * 1.05:
                        self.al(c, tutar, "hedef portföy")
            except Exception as e:
                log.error(f"{c}: emir hatası: {type(e).__name__}: {str(e)[:150]}")

    # ---------------- stoplar: borsada STOP_LOSS_LIMIT emri (bilgisayar kapalıyken de çalışır)
    def _stop_doldu(self, s, d, neden="stop (borsada)"):
        c = s["coin"]
        self.top["adet"][c] = self.top["adet"].get(c, 0.0) - d["adet"]
        self.top["nakit"] += d["gelir"]
        if self.top["adet"][c] * max(d["fiyat"], 1e-12) < 1.0:
            self.top["adet"].pop(c, None)
        s["bitti"], s["emir_id"] = True, None
        self._islem_kaydet(c, "SAT", d["adet"], d["fiyat"], d["gelir"] + d["ucret"], d["ucret"], neden)
        log.info(f"STOP DOLDU: {c} {d['adet']:.6g} adet @ {d['fiyat']:.6g} ({O.okunur(s['surum'])})")

    def stoplari_kontrol(self):
        """Borsadaki stop emirleri doldu mu? Fiyat limitin de altına kaçtıysa (emir dolmadıysa) piyasadan sat.
        Emri olmayan küçük stop payları için fiyat burada kontrol edilir (sadece bilgisayar açıkken)."""
        aktif = [s for s in self.top.get("stoplar", []) if not s["bitti"]]
        if not aktif:
            return
        fiyat = self.fiyatlar({s["coin"] for s in aktif})
        for s in aktif:
            c, p = s["coin"], fiyat[s["coin"]]
            if s.get("emir_id"):
                d = self.borsa.stop_durumu(c, s["emir_id"])
                if d is None:
                    if p < s["stop"] * (1 - A.STOP_LIMIT_PAYI):
                        log.warning(f"{c}: fiyat stop emrinin limitinin altına kaçtı ({p:.6g}); emir iptal, piyasadan satılıyor.")
                        d2 = self.borsa.stop_iptal(c, s["emir_id"])
                        kalan = s["adet"]
                        if d2:
                            self._stop_doldu(s, d2)
                            kalan -= d2["adet"]
                        s["bitti"], s["emir_id"] = True, None
                        self.sat(c, kalan, "stop (limit kaçtı)", p)
                    continue
                if not d.get("iptal"):
                    self._stop_doldu(s, d)
                    continue
                s["emir_id"] = None                           # emir borsada yok: aşağıda fiyatla kontrol
            if c in self.top["adet"] and p <= s["stop"]:
                log.info(f"STOP: {c} {p:.6g} <= {s['stop']:.6g} ({O.okunur(s['surum'])})")
                s["bitti"] = True
                self.sat(c, s["adet"], "stop", p)
        self.kaydet()

    def stoplari_kaldir(self):
        """Dengelemeden önce: bekleyen stop emirlerini iptal et (coinleri kilitliyorlar). Bu arada dolan varsa işle."""
        for s in self.top.get("stoplar", []):
            if s.get("emir_id") and not s["bitti"]:
                d = self.borsa.stop_iptal(s["coin"], s["emir_id"])
                if d:
                    self._stop_doldu(s, d)
                s["emir_id"] = None
        self.kaydet()

    def stoplari_koy(self, stoplar, fiyat, E):
        """Her sürüm payı için ayrı STOP_LOSS_LIMIT emri. Borsanın en küçük tutarının altındaki paylar için emir
        konmaz (bilgisayar açıkken yazılımla izlenir)."""
        b = self.borsa.bakiye()
        kalan = {c: min(v, b.get(c.split("/")[0], 0.0)) for c, v in self.top["adet"].items()}
        yeni = []
        for s in sorted(stoplar, key=lambda x: -x["oran"]):
            c = s["coin"]
            adet = float(min(E * s["oran"] / fiyat[c], kalan.get(c, 0.0)))
            st = {**s, "oran": float(s["oran"]), "stop": float(s["stop"]), "adet": adet, "bitti": bool(adet <= 0),
                  "emir_id": None}
            if adet > 0 and adet * s["stop"] * (1 - A.STOP_LIMIT_PAYI) >= self.borsa.min_tutar(c) * 1.05:
                try:
                    st["emir_id"] = self.borsa.stop_koy(c, adet, s["stop"], A.STOP_LIMIT_PAYI)
                    kalan[c] -= adet
                except Exception as e:
                    log.error(f"{c}: stop emri konamadı ({type(e).__name__}: {str(e)[:120]}); yazılımla izlenecek.")
            yeni.append(st)
        self.top["stoplar"] = yeni
        borsada = [f"{s['coin'].split('/')[0]} {s['stop']:.6g}" for s in yeni if s.get("emir_id")]
        if borsada:
            log.info(f"  Borsadaki stop emirleri: {', '.join(borsada)}")
        self.kaydet()

    # ---------------- günlük karar
    def isle(self):
        if self.top and self.top.get("kilit"):
            return False
        son = self.son_kapanan()
        if self.top and pd.Timestamp(self.top["son_islenen"]) >= son:
            return False
        ver = self.gunluk_veri()
        if "BTC/USDT" not in ver or ver["BTC/USDT"]["time"].iloc[-1] < son:
            return False
        ver = {c: g[g["time"] <= son].reset_index(drop=True) for c, g in ver.items()}
        t0 = time.time()
        Edf, H, coinler = O.hepsini_kos(ver, self.liste, self.ayar)
        gunler, E, anah = Edf.index, Edf.values, list(Edf.columns)
        i_son = int(gunler.get_loc(son))
        e0 = self.ayar.baslangic
        w = O.paylar(E[i_son], e0, A.OGRENME_HIZI)
        fiyat = self.fiyatlar(coinler)
        hedef, stoplar = O.hedef_portfoy(ver, self.liste, w, self.ayar, fiyat)
        if self.top is None:
            b = self.borsa.bakiye()
            E0 = min(b.get("USDT", 0.0), self.tavan)
            if E0 < 20:
                raise SystemExit(f"Spot hesapta yeterli USDT yok ({b.get('USDT', 0.0):.2f}). En az ~50 USDT gerekli.")
            self.top = {"mod": self.mod, "baslangic_zamani": str(self.simdi()), "son_islenen": None,
                        "kapanis_tr": self.kapanis_tr, "hiz": A.OGRENME_HIZI, "adet": {}, "stoplar": [], "kilit": False,
                        "w": {}, "poz": {}, "lider": None, "nakit": E0}
            self.top.update(baslangic=E0, zirve=E0, model_M=E0)
            log.info(f"ÖĞRENEN BOT ({self.mod.upper()}) başladı: {E0:.2f} USDT ile (tavan {self.tavan:.0f}).")
        else:
            self.stoplari_kontrol()
            self.stoplari_kaldir()
            # model (paper) özsermayesi: aynı paylarla, kaçırılan günler dahil — gerçek sonuçla kıyas için
            w_eski = np.array([self.top["w"].get(k, 0.0) for k in anah])
            if w_eski.sum() > 0:
                w_eski = w_eski / w_eski.sum()
                i_bas = int(gunler.searchsorted(pd.Timestamp(self.top["son_islenen"]), side="right")) - 1
                M = self.top["model_M"]
                for i in range(i_bas + 1, i_son + 1):
                    M, w_eski, _, _ = O.adim(M, w_eski, E, H, i, A.OGRENME_HIZI, e0, MAL)
                self.top["model_M"] = M
        self.dengele(hedef, fiyat)
        E_simdi, coin_deger, _ = self.ozsermaye(fiyat)
        self.top["zirve"] = max(self.top["zirve"], E_simdi)
        self.stoplari_koy(stoplar, fiyat, E_simdi)
        self.top["w"] = dict(zip(anah, w.tolist()))
        self.top["son_islenen"] = str(son)
        self.top["son_ozsermaye"] = E_simdi
        self.kaydet()
        self._gunluk_rapor(w, anah, hedef, fiyat, E_simdi, son)
        if E_simdi < self.top["zirve"] * (1 - A.MAX_DUSUS_KILIDI):
            self.hepsini_kapat(f"özsermaye zirveden %{(1 - E_simdi / self.top['zirve']) * 100:.0f} düştü "
                               f"(sınır %{A.MAX_DUSUS_KILIDI * 100:.0f})")
        log.info(f"(152 sürümün hesabı {time.time() - t0:.0f} sn sürdü) Sıradaki karar ~"
                 f"{self.sonraki_karar_tr():%d.%m %H:%M} (TR)")
        log.info("BUGÜNKÜ İŞLEM TAMAM. Stoplar Binance'te duruyor; bilgisayarı kapatabilirsin.")
        return True

    def _gunluk_rapor(self, w, anah, hedef, fiyat, E, son):
        top = self.top
        sira = np.argsort(-w)
        lider = anah[sira[0]]
        payli = ", ".join(f"%{w[j] * 100:.0f} {O.okunur(anah[j])}" for j in sira[:3] if w[j] >= 0.01)
        kapanis = (son + GUN + pd.Timedelta(hours=3)).strftime("%d.%m %H:%M")
        log.info(f"Karar ({kapanis} TR) | özsermaye {E:.2f} USDT ({(E / top['baslangic'] - 1) * 100:+.2f}%) | "
                 f"model (paper hesabı) {top['model_M']:.2f} ({(top['model_M'] / top['baslangic'] - 1) * 100:+.2f}%)")
        log.info(f"  Paylar: {payli}")
        if top.get("lider") and top["lider"] != lider:
            log.info(f"  ÖĞRENME: lider sürüm değişti -> {O.okunur(lider)}")
        top["lider"] = lider
        top["poz"] = {c: v for c, v in hedef.items() if v > 0.005}
        pz = ", ".join(f"{c.split('/')[0]} %{v * 100:.0f}" for c, v in sorted(hedef.items(), key=lambda x: -x[1])
                       if v > 0.005) or "yok (nakitte)"
        log.info(f"  Hedef portföy: {pz} | hesaptaki: {self._adet_yazi()}")
        yol = os.path.join(D.KLASOR, f"{self.mod}_ozsermaye.csv")
        yeni = not os.path.exists(yol)
        with open(yol, "a", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            if yeni:
                wr.writerow(["gun_kapanisi_utc", "ozsermaye", "model_ozsermaye", "lider_surum", "lider_payi_%"])
            wr.writerow([son + GUN, round(E, 2), round(top["model_M"], 2), lider, round(float(w.max()) * 100, 1)])
        self.kaydet()

    def hepsini_kapat(self, neden):
        log.error(f"HEPSİ SATILIYOR ve bot kilitleniyor: {neden}")
        try:
            self.stoplari_kaldir()
        except Exception as e:
            log.error(f"Stop emirleri iptal edilemedi: {str(e)[:150]}")
        for c in list(self.top.get("adet", {})):
            try:
                self.sat(c, self.top["adet"][c], "hepsini kapat")
            except Exception as e:
                log.error(f"{c} satılamadı: {str(e)[:150]} — Binance'ten elle kontrol et!")
        self.top["kilit"] = True
        self.top["kilit_nedeni"] = neden
        self.kaydet()

    def dongu(self):
        import ccxt
        log.info(f"Öğrenen bot çalışıyor ({self.mod.upper()}, en fazla {self.tavan:.0f} USDT). Karar saati: her gün "
                 f"{self.kapanis_tr:02d}:00 (TR). Stoplar Binance'te emir olarak durur (bilgisayar kapalıyken de).")
        son_nabiz = time.time()
        while True:
            try:
                if os.path.exists("HEPSINI_KAPAT") and self.top and not self.top.get("kilit"):
                    self.hepsini_kapat("HEPSINI_KAPAT dosyası bulundu")
                if self.top and self.top.get("kilit"):
                    if time.time() - son_nabiz > 3600:
                        log.error(f"Bot KİLİTLİ: {self.top.get('kilit_nedeni')}. Açmak için durum/{self.mod}_durum.json "
                                  f"içinde \"kilit\": false yap.")
                        son_nabiz = time.time()
                else:
                    if self.top and self.top.get("son_islenen") is not None:
                        if time.time() - getattr(self, "_son_stop", 0) > 110:
                            self.stoplari_kontrol()
                            self._son_stop = time.time()
                    self.isle()
                    if time.time() - son_nabiz > 3600:
                        log.info(f"Bot çalışıyor | coinler: {self._adet_yazi()} | sıradaki karar ~"
                                 f"{self.sonraki_karar_tr():%d.%m %H:%M} (TR)")
                        son_nabiz = time.time()
            except KeyboardInterrupt:
                raise
            except ccxt.NetworkError as e:
                log.warning(f"Borsaya ulaşılamıyor, tekrar denenecek [{type(e).__name__}]")
            except Exception as e:
                log.exception(f"Hata (bot devam ediyor): {e}")
                time.sleep(30)
            time.sleep(60)


def canli_durum_goster(mod):
    top = D.yukle(mod)
    if not top:
        sys.exit(f"{mod} botu henüz ilk kararını vermedi.")
    print(f"\n=== ÖĞRENEN BOT ({mod.upper()}) ===")
    if top.get("kilit"):
        print(f"!!! KİLİTLİ: {top.get('kilit_nedeni')}")
    E = top.get("son_ozsermaye", top["baslangic"])
    print(f"Başlangıç : {top['baslangic_zamani'][:16]}  {top['baslangic']:.2f} USDT")
    print(f"Son karar : {top['son_islenen']} (UTC gün başı) -> özsermaye {E:.2f} USDT "
          f"({(E / top['baslangic'] - 1) * 100:+.2f}%), model (paper hesabı) {top['model_M']:.2f} "
          f"({(top['model_M'] / top['baslangic'] - 1) * 100:+.2f}%)")
    print("Botun coinleri:", ", ".join(f"{c} {v:.6g}" for c, v in top.get("adet", {}).items()) or "yok (nakitte)")
    aktif = [s for s in top.get("stoplar", []) if not s["bitti"]]
    if aktif:
        print("Aktif stoplar:", ", ".join(f"{s['coin'].split('/')[0]} {s['stop']:.6g}" for s in aktif))
    y = os.path.join(D.KLASOR, f"{mod}_islemler.csv")
    if os.path.exists(y):
        df = pd.read_csv(y)
        print(f"\nSon işlemler ({len(df)} toplam):")
        print(df.tail(10).to_string(index=False))


def durum_goster():
    top = D.yukle(MOD)
    if not top:
        sys.exit("Henüz kayıtlı durum yok (bot ilk kararını vermedi).")
    M = top["M"]
    print(f"\n=== ÖĞRENEN BOT (paper, öğrenme hızı {top['hiz']}) ===")
    print(f"Başlangıç : {top['baslangic_zamani'][:16]}  {top['baslangic']:.2f} USDT")
    print(f"Özsermaye : {M:.2f} USDT ({(M / top['baslangic'] - 1) * 100:+.2f}%) | zirveden {(M / top['zirve'] - 1) * 100:.2f}%")
    print(f"Son gün   : {top['son_islenen']} (UTC başlangıç) | karar saati {top['kapanis_tr']:02d}:00 TR")
    print("\nEn büyük paylar:")
    for k, v in sorted(top["w"].items(), key=lambda x: -x[1])[:5]:
        if v >= 0.001:
            print(f"  %{v * 100:5.1f}  {O.okunur(k)}")
    print("\nPozisyonlar (paranın yüzdesi):")
    for c, v in sorted(top.get("poz", {}).items(), key=lambda x: -x[1]):
        print(f"  {c:10s} %{v * 100:.1f}")
    if not top.get("poz"):
        print("  yok (nakitte)")


def gecmis_goster():
    """Aynı kuralın geçmişteki sonucu, botun kendi verisi ve kodu ile."""
    ex = borsa_kur()
    ex.load_markets()
    o = Ogrenen.__new__(Ogrenen)
    o.ex, o.coinler = ex, [c for c in A.COINLER if c in ex.markets]
    o.kapanis_tr = int(A.GUN_KAPANIS_TR) % 24
    o.kapanis_utc = (o.kapanis_tr - 3) % 24
    o.veri = Veri(ex, o.kapanis_utc)
    ver = o.gunluk_veri()
    e = O.gecmis_simulasyon(ver, O.surumler(A.STRATEJILER), motor_ayari(), A.OGRENME_HIZI, "2020-01-01", MAL)
    yil = (e.index[-1] - e.index[0]).days / 365.25
    print(f"\n2020-01-01 -> bugün, öğrenme hızı {A.OGRENME_HIZI}, karar {o.kapanis_tr:02d}:00 TR:")
    print(f"  yıllık %{(e.iloc[-1] ** (1 / yil) - 1) * 100:.1f} | en büyük düşüş %{((e / e.cummax()) - 1).min() * 100:.1f}")
    for y in range(2020, e.index[-1].year + 1):
        a, b = e[e.index.year == y], e[e.index.year < y]
        print(f"  {y}: %{(a.iloc[-1] / (b.iloc[-1] if len(b) else 1) - 1) * 100:+.1f}")


def emir_testi(mod):
    """Anahtar/izin kontrolü: ~7 USDT'lik DOGE al, hemen sat."""
    b = spot_borsa_kur(mod)
    bak = b.bakiye()
    print(f"Spot USDT: {bak.get('USDT', 0):.2f}")
    r = b.al("DOGE/USDT", 7.0)
    print(f"Alındı: {r['net_adet']:.4f} DOGE @ {r['fiyat']:.5f}")
    time.sleep(2)
    s = b.sat("DOGE/USDT", r["net_adet"])
    print(f"Satıldı: {s['adet']:.4f} DOGE @ {s['fiyat']:.5f}  -> net maliyet ~{r['tutar'] - s['tutar'] + s['ucret_usdt']:.3f} USDT")
    print("EMİR TESTİ BİTTİ. Hata yoksa bot bu hesapla çalışmaya hazır.")


def main():
    global MOD
    ap = argparse.ArgumentParser()
    ap.add_argument("--mod", default="paper", choices=["paper", "demo", "gercek"])
    ap.add_argument("--durum", action="store_true")
    ap.add_argument("--gecmis", action="store_true")
    ap.add_argument("--evet", action="store_true", help="gerçek mod onayını sorma (sunucu servisi için)")
    ap.add_argument("--emir-testi", action="store_true")
    a = ap.parse_args()
    if a.emir_testi:
        if a.mod == "paper":
            sys.exit("Emir testi --mod demo ya da --mod gercek ile yapılır.")
        return emir_testi(a.mod)
    if a.durum:
        return durum_goster() if a.mod == "paper" else canli_durum_goster(a.mod)
    MOD = a.mod
    log_kur()
    if a.gecmis:
        return gecmis_goster()
    if a.mod != "paper":
        if not D.tek_kopya(a.mod):
            sys.exit(f"Öğrenen bot ({a.mod}) zaten çalışıyor. İkinci kopya açılmadı.")
        if a.mod == "gercek" and not a.evet:
            print(f"GERÇEK PARA MODU (sadece spot, kaldıraç yok). Bot en fazla {A.GERCEK_SERMAYE_TAVANI:.0f} USDT kullanır.")
            if input("Devam etmek için GERCEK yaz: ").strip().upper() != "GERCEK":
                sys.exit("Vazgeçildi.")
        try:
            OgrenenCanli(a.mod).dongu()
        except KeyboardInterrupt:
            log.info("Durduruldu. Coinler hesapta kaldı; tekrar başlatınca kaldığı yerden devam eder.")
        return
    if not D.tek_kopya(MOD):
        sys.exit("Öğrenen bot bu klasörde ZATEN ÇALIŞIYOR (başka bir pencerede). İkinci kopya açılmadı. "
                 "Bu pencereyi kapatabilirsin.")
    try:
        Ogrenen().dongu()
    except KeyboardInterrupt:
        log.info("Durduruldu. Tekrar başlatınca kaldığı yerden devam eder.")


if __name__ == "__main__":
    main()
