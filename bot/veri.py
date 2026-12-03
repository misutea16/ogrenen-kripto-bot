"""CSV veri okuma."""
import os

import pandas as pd

KLASOR = "veri"


def yukle(coinler, tf: str, klasor: str = KLASOR) -> dict:
    out = {}
    for c in coinler:
        yol = os.path.join(klasor, f"{c.replace('/', '')}_{tf}.csv")
        if not os.path.exists(yol):
            continue
        df = pd.read_csv(yol, parse_dates=["time"])
        df = df.dropna().drop_duplicates("time").sort_values("time").reset_index(drop=True)
        # Hacimsiz / donmuş mumlar (borsa bakımı) göstergeleri bozmasın
        df = df[(df["high"] >= df["low"]) & (df["close"] > 0)]
        if len(df) > 250:
            out[c] = df.reset_index(drop=True)
    return out


def canli_mumlar(ex, coin: str, tf: str, adet: int) -> pd.DataFrame:
    """Borsadan son `adet` mumu çeker. Son satır genelde henüz kapanmamış (oluşan) mumdur: 'kapandi' sütunu."""
    import time as _t
    tf_ms = ex.parse_timeframe(tf) * 1000
    simdi = ex.milliseconds()
    since = simdi - (adet + 1) * tf_ms
    satirlar = []
    while True:
        parca = ex.fetch_ohlcv(coin, tf, since=since, limit=1000)
        if not parca:
            break
        satirlar += parca
        since = parca[-1][0] + tf_ms
        if len(parca) < 1000 or since > simdi:
            break
        _t.sleep(ex.rateLimit / 1000)
    df = pd.DataFrame(satirlar, columns=["time", "open", "high", "low", "close", "volume"]).drop_duplicates("time")
    df["kapandi"] = df["time"] + tf_ms <= simdi
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    return df.sort_values("time").reset_index(drop=True)


def gunluk_mumlar(ex, coin: str, adet: int, kapanis_utc: int = 0) -> pd.DataFrame:
    """Günlük mumlar. kapanis_utc=0: Binance'in standart günlük mumu (UTC 00:00 = TR 03:00).
    Başka bir saat verilirse günlük mumlar 4 saatlik (saat 4'e bölünüyorsa) ya da 1 saatlik mumlardan üretilir ve
    her gün o saatte kapanır. 'time' = günün BAŞLANGICI (Binance ile aynı gelenek). Son satır oluşan gündür."""
    kapanis_utc %= 24
    if kapanis_utc == 0:
        return canli_mumlar(ex, coin, "1d", adet)
    alt = "4h" if kapanis_utc % 4 == 0 else "1h"
    n = {"4h": 6, "1h": 24}[alt]
    h = canli_mumlar(ex, coin, alt, (adet + 2) * n)
    if h.empty:
        return h
    d = h.set_index("time")
    kural = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    kova = dict(rule="24h", offset=pd.Timedelta(hours=kapanis_utc))
    g = d[list(kural)].resample(**kova).agg(kural)
    say = d["open"].resample(**kova).count()
    g = g[say > 0].dropna()
    if len(g) and say.loc[g.index[0]] < n:          # başı kesik ilk gün (pencerenin başı) atılır
        g = g.iloc[1:]
    simdi = pd.to_datetime(ex.milliseconds(), unit="ms")
    g["kapandi"] = g.index + pd.Timedelta(hours=24) <= simdi
    return g.rename_axis("time").reset_index()
