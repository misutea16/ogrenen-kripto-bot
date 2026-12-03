# Öğrenen Kripto Bot

Binance spot piyasasında günde bir kez karar veren, **152 farklı strateji sürümünü ödül/ceza ile ağırlıklandıran** bir işlem botu. Python ile yazıldı. Paper (sanal para), demo, gerçek ve **manuel** (sadece talimat üreten) modları var.

> **English summary:** A Python trading bot for Binance spot (no leverage). Every day it runs 152 variants of four classic strategies (EMA trend, Donchian breakout, momentum, RSI dip) and shifts capital toward the variants that have been winning, using a multiplicative-weights ("Hedge") rule. It includes a no-look-ahead backtest engine, a fake exchange for tests, a read-only "manual" mode that only prints a daily to-do list, and safety checks (refuses to start if the API key has withdrawal permission, capital cap, drawdown lock).

> ⚠️ **Uyarı:** Bu proje eğitim ve araştırma amaçlıdır, **yatırım tavsiyesi değildir.** Geçmiş veriyle yapılan testler gelecekteki kârı garanti etmez. Gerçek parayla kullanırsan kaybedebilirsin. Kaybetmeyi göze alamayacağın parayla kullanma. Yazılım "olduğu gibi" sunulur (bkz. LICENSE).

## Ne yapıyor?

1. **Dört klasik strateji**, farklı ayarlarla çalışır:

   | Strateji | Fikir |
   |---|---|
   | EMA trend | Hızlı EMA yavaş EMA'yı yukarı keserse ve fiyat uzun vadeli trendin üstündeyse al |
   | Donchian kırılım | Son N günün zirvesi kırılınca al, son M günün dibi kırılınca sat |
   | Momentum | Haftada bir bak; son X günde yükselmiş ve ortalamanın üstündeyse tut |
   | RSI dip | Yükselen trendde RSI(2) aşırı satıma düşünce al, kısa ortalamanın üstüne çıkınca sat |

   Her strateji ayarlarıyla, **2 stop mesafesi × 2 iz süren stop × BTC rejim filtresi (var/yok)** ile çarpılınca toplam **152 sürüm** olur (`bot/stratejiler.py`).

2. **Ödül/ceza ile öğrenme** (`ogren.py`): Her gün kapanışta 152 sürümün sanal özsermayesi hesaplanır. Bir sürümün payı, başlangıçtan beri büyüme katsayısının `ÖĞRENME_HIZI` kuvvetiyle orantılıdır (çarpımsal ağırlıklar / Hedge algoritması). Kazandıran sürümün payı artar, kaybettirenin azalır.

3. **Hedef portföy:** Sürümlerin o anki pozisyonları paylarla ağırlıklandırılır, ortaya bir hedef portföy ve stop seviyeleri çıkar. Bot spot hesabı bu hedefe getirir (ya da manuel modda sana yapılacaklar listesi verir).

4. **Backtest motoru** (`bot/motor.py`): Geleceği görme hatası olmayacak şekilde yazıldı. Sinyal mum kapanışında hesaplanır, işlem bir sonraki mumun açılışında yapılır, stop mum içinde kontrol edilir. Komisyon (%0.1) ve kayma (%0.05) her işlemde düşülür. Risk: işlem başına özsermayenin %1'i, tek coine en fazla %25, aynı anda en fazla 5 pozisyon.

İşlem yapılan coinler (`ayarlar.py`): BTC, ETH, BNB, SOL, XRP, ADA, DOGE, LINK, AVAX, LTC (hepsi USDT paritesi).

## Modlar

| Mod | Komut | Ne yapar |
|---|---|---|
| Paper | `python calistir.py` | Gerçek fiyatlar, sahte para. Risk yok. |
| Demo | `python calistir.py --mod demo` | Binance demo hesabında emir akışı (sahte bakiye). |
| Gerçek | `python calistir.py --mod gercek` | **Gerçek emir gönderir**, sadece spot. Onay ister. |
| Manuel | `python manuel.py` | **Emir göndermez.** Sadece okuma izinli API anahtarıyla bakiyeni okur, bugünkü yapılacaklar listesini (iptal, sat, al, stop koy) üretir. İstersen Telegram'a gönderir. |

Diğer komutlar: `--durum` (hesap özeti), `--gecmis` (aynı kuralın 2020'den bugüne çevrimdışı sonucu, kendi indirdiği veriyle), `--emir-testi` (~7 USDT'lik al-sat testi).

Örnek manuel talimat (testlerden, sentetik veriyle):

```
ÖĞRENEN BOT — 30.05 19:00 TR talimatı
Özsermaye 4319.49 USDT | yatırılan 3995.98 -> kâr +323.51 (+8.10%) | model kârı +335.15 (+8.39%)
Hedef: C2 %14, C1 %12, C4 %10, BTC %8, C3 %8

1) BU STOP EMİRLERİNİ İPTAL ET (Binance > Spot > Açık Emirler):
   - C4: stop 241.83, adet 1.211367

4) STOP KOY (Spot > Stop Limit > Sat). Alışlardan sonra elindeki miktarı yaz:
   - C4: Stop 248.74  Limit 243.765  Miktar ~1.211367 (elindekinin tamamı)
```

## Güvenlik önlemleri

- **Para çekme izni açık bir API anahtarıyla bot çalışmaz** (`canli.py`, açılışta `Enable Withdrawals` kontrol edilir).
- Sadece **spot**, kaldıraç yok.
- Bot yalnızca **kendi aldığı coin miktarlarını** satar, hesaptaki diğer coinlere dokunmaz.
- Gerçek modda kullandığı para `GERCEK_SERMAYE_TAVANI` ile sınırlı (varsayılan 500 USDT).
- Özsermaye zirveden `MAX_DUSUS_KILIDI` (%35) düşerse **her şeyi satıp kilitlenir**.
- `DURDUR` dosyası: yeni alım yapma. `HEPSINI_KAPAT` dosyası: her şeyi sat ve kilitle (`bat/` içinde kısayolları var).
- Stop emirleri **borsada** durur, bilgisayar kapalıyken de çalışır.
- Ağ hatasında emir iki kez gönderilmesin diye `clientOrderId` ile durum sorgulanır.
- Durum dosyası **atomik** yazılır (yarıda kesilirse bozulmaz), aynı bot ikinci kez açılamaz (dosya kilidi).
- `saglik.py`: zirveden düşüş, gerçek hesabın modelden sapması ve uygulanmamış talimat uyarıları, haftalık özet.

## Kurulum

Python 3.10+ (3.12 ile test edildi).

```bash
git clone <depo-adresi>
cd ogrenen-kripto-bot
pip install -r requirements.txt

# Sadece paper/demo/manuel denemek için:
copy anahtarlar.example.txt anahtarlar.txt     # Linux/Mac: cp
```

`anahtarlar.txt` dosyasını doldur (**bu dosya `.gitignore`'dadır, asla GitHub'a yükleme**). Binance API anahtarı oluştururken **çekim iznini kapalı tut**. Manuel mod için sadece "Enable Reading" yeterlidir.

Önce `python kontrol.py` ile kurulumu kontrol et (paketler, anahtar satırları, zamanlanmış görev). İlk çalıştırmada bot, fiyat geçmişini Binance'in herkese açık verisinden `veri/` klasörüne indirir (bir kez, biraz sürebilir).

Windows'ta komutların kısayolları `bat/` klasöründe (`manuel.bat`, `kontrol.bat`, `rapor.bat` vb.). Her gün 22:03'te bilgisayarı uykudan uyandırıp talimatı hazırlayan görev için `bat/otomatik_kur.bat`.

## Testler

Gerçek borsaya bağlanmadan, sahte bir Binance (`testler/sahte_borsa.py`) ve sentetik fiyat verisiyle çalışır:

```bash
python -m testler.test_ogrenen          # canlı döngü = çevrimdışı hesap (kuruşu kuruşuna), pay kuralı, veri önbelleği
python -m testler.test_canli_ogrenen    # emir mantığı: kesinti, yeniden başlatma, DURDUR, ağ hatası, düşüş kilidi
python -m testler.test_manuel           # manuel mod: talimatı uygulayan kullanıcı modeli izliyor mu, para ekleme algılanıyor mu
python -m pytest testler/test_saglik.py # sağlık kontrolü ve haftalık özet
```

## Dosya yapısı

```
calistir.py      paper / demo / gerçek mod ana döngüsü
manuel.py        manuel mod (talimat üretir, emir göndermez)
ogren.py         ödül/ceza ile öğrenme, hedef portföy
canli.py         Binance spot emir katmanı (güvenlik kontrolleri burada)
saglik.py        sağlık uyarıları, haftalık özet
kontrol.py       kurulum kontrolü
ayarlar.py       tüm ayarlar (coinler, risk, tavan, kilit)
bot/             backtest motoru, stratejiler, göstergeler, veri, durum
testler/         sahte borsa, sentetik veri, testler
bat/             Windows kısayolları
```

## Sınırlar (dürüst not)

- Coin listesi bugünün büyük coinlerinden seçildi ve geçmişe de uygulanıyor. Bu **hayatta kalma yanlılığı** yaratır, geçmiş test sonuçları olduğundan iyimser olabilir.
- Strateji ayarları ve öğrenme hızı aynı geçmiş veri üzerinde seçildi (örneklem içi), görülmemiş veride sonuç daha kötü olabilir.
- `ÖĞRENME_HIZI = 20` parayı bir iki sürüme yığar. Sonuç yüksek varyanslı, çoğu zaman nakitte bekler.
- Maliyet modeli basit (sabit komisyon ve kayma), gerçek emir defteri derinliği modellenmedi.
- Günde bir karar verir, sadece Binance spot, 10 coin.
- Gerçek paradaki sonuç süresi kısa. Bu depoda kâr iddiası **yoktur**, testler mantığın doğru çalıştığını gösterir, kazancı değil.

## Lisans

MIT, bkz. [LICENSE](LICENSE).
