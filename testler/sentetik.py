import numpy as np
import pandas as pd
def uret(n_coin=6, gun=2500, bpd=1, seed=0):
    rng = np.random.default_rng(seed); out = {}
    n = gun * bpd; freq = {1: "1D", 6: "4h", 24: "1h", 96: "15min"}[bpd]
    piyasa = rng.normal(0, 0.03/np.sqrt(bpd), n)
    # rejimler: trend dönemleri
    drift = np.repeat(rng.normal(0, 0.004/bpd, n // (60*bpd) + 1), 60*bpd)[:n]
    for k in range(n_coin):
        ad = "BTC/USDT" if k == 0 else f"C{k}/USDT"
        bas = 0 if k < 2 else rng.integers(0, n // 2)
        r = drift + piyasa + rng.normal(0, 0.03/np.sqrt(bpd), n)
        c = 100 * np.exp(np.cumsum(r))[bas:]
        o = np.r_[c[0], c[:-1]] * np.exp(rng.normal(0, 0.002, len(c)))
        h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.01, len(c))))
        l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.01, len(c))))
        t = pd.date_range("2018-01-01", periods=n, freq=freq)[bas:]
        out[ad] = pd.DataFrame({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": rng.lognormal(0, 0.6, len(c))})
    return out
