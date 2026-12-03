"""ÖĞRENEN BOT (ödül/ceza) — ayarlar. Paper, demo ve gerçek mod aynı öğrenme ayarlarını kullanır."""

COINLER = [
    "BTC/USDT", "ETH/USDT", "BNB/USDT", "SOL/USDT", "XRP/USDT",
    "ADA/USDT", "DOGE/USDT", "LINK/USDT", "AVAX/USDT", "LTC/USDT",
]

# Öğrenilecek stratejiler: her birinin tüm ayar/stop/filtre sürümleri (toplam 152 sürüm)
STRATEJILER = ["ema_trend", "donchian", "momentum", "rsi_dip"]

# Ödül/ceza öğrenme hızı. 20 = hızlı (parayı en iyi 1-2 sürüme yığar). 1 = yavaş (geniş dağıtır, daha az düşüş).
OGRENME_HIZI = 20

# Günlük karar saati (Türkiye saati). 3, 7, 11, 15, 19, 23 -> 4 saatlik mumlardan; diğerleri 1 saatlik mumlardan.
GUN_KAPANIS_TR = 22

# Sürümlerin geçmişi bu tarihten itibaren sayılır (öğrenme için tüm geçmiş kullanılır; araştırma da böyleydi).
GECMIS_BAS = "2017-08-17"

# Her sürümün kendi kuralları (günlük botla aynı)
RISK_ORANI = 0.01
MAX_POZ_ORANI = 0.25
MAX_POZ = 5
REJIM_GUN = 200
KOMISYON = 0.001
KAYMA = 0.0005
MIN_ISLEM_USDT = 6.0

PAPER_BASLANGIC = 10_000.0
MAX_DUSUS_UYARI = 0.40   # özsermaye zirveden %40 düşerse günlüğe büyük uyarı (paper olduğu için işlem durmaz)

# ---------------- DEMO / GERÇEK (sadece spot, kaldıraç yok)
GERCEK_SERMAYE_TAVANI = 500.0   # GERÇEK hesapta bot en fazla bu kadar USDT'lik özsermayeyle çalışır
DEMO_BUTCE = 5_000.0            # demo hesabında kullanılacak en fazla USDT
DENGELEME_ESIGI = 0.02          # hedef ile hesaptaki arasındaki fark özsermayenin %2'sinden azsa işlem yapma
MAX_DUSUS_KILIDI = 0.35         # gerçek/demo: özsermaye zirveden %35 düşerse hepsini sat ve kilitle
STOP_LIMIT_PAYI = 0.02          # borsadaki stop emri: fiyat stopa inince en düşük stop x 0.98'den satar
