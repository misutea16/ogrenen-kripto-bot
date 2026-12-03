"""Binance'i taklit eden sahte borsa (ccxt arayüzü). Saat elle ilerletilir. Sadece testler için."""
import itertools

import ccxt
import numpy as np
import pandas as pd


class SahteBorsa:
    rateLimit = 0

    def __init__(self, veriler: dict, tf="1d", usdt=5000.0, komisyon=0.001):
        self.v = {c: df.reset_index(drop=True) for c, df in veriler.items()}
        self.tf = tf
        self.tf_ms = self.parse_timeframe(tf) * 1000
        self.simdi = 0
        self.bakiye = {"USDT": usdt}
        self.kilitli = {}
        self.emirler = {}
        self.id = itertools.count(1)
        self.kom = komisyon
        self.markets = {c: {"symbol": c, "base": c.split("/")[0], "quote": "USDT", "spot": True,
                            "limits": {"cost": {"min": 5.0}}} for c in veriler}
        self._ms = {c: df["time"].values.astype("datetime64[ms]").astype("int64") for c, df in self.v.items()}
        self.son_stop_kontrol = None

    # ---- zaman / piyasa
    def parse_timeframe(self, tf):
        return {"1d": 86400, "4h": 14400, "1h": 3600, "15m": 900}[tf]

    def milliseconds(self):
        return self.simdi

    def load_markets(self):
        return self.markets

    def market(self, s):
        return self.markets[s]

    def _i(self, c, ms=None):
        ms = self.simdi if ms is None else ms
        return int(np.searchsorted(self._ms[c], ms, side="right") - 1)

    def fetch_ohlcv(self, c, tf, since=None, limit=1000):
        if tf != self.tf:  # başka zaman aralığı istendi (ör. rejim için 1d): kendi verisinden üret
            return self._yeniden_ornekle(c, tf, since, limit)
        ms = self._ms[c]
        a = int(np.searchsorted(ms, since or 0, side="left"))
        b = self._i(c) + 1
        df = self.v[c].iloc[a:min(b, a + limit)]
        out = []
        for r in df.itertuples():
            t = int(r.time.value // 10**6)
            if t + self.tf_ms > self.simdi:  # oluşan mum: sadece açılış biliniyor
                out.append([t, r.open, r.open, r.open, r.open, 0.0])
            else:
                out.append([t, r.open, r.high, r.low, r.close, r.volume])
        return out

    def _yeniden_ornekle(self, c, tf, since, limit):
        df = self.v[c]
        df = df[df["time"] <= pd.to_datetime(self.simdi, unit="ms")]
        # sadece şu ana kadar KAPANMIŞ alt mumlar (oluşan mumun sadece açılışı)
        kapali = df["time"] + pd.Timedelta(milliseconds=self.tf_ms) <= pd.to_datetime(self.simdi, unit="ms")
        d = df[kapali].set_index("time")
        r = d.resample({"1d": "1D", "4h": "4h", "1h": "1h"}[tf]).agg({"open": "first", "high": "max", "low": "min", "close": "last",
                                                "volume": "sum"}).dropna()
        t = (r.index.values.astype("datetime64[ms]").astype("int64"))
        out = [[int(ti), row.open, row.high, row.low, row.close, row.volume] for ti, row in zip(t, r.itertuples())]
        out = [o for o in out if o[0] >= (since or 0)]
        return out[:limit]

    def fetch_ticker(self, c):
        i = self._i(c)
        r = self.v[c].iloc[i]
        return {"last": float(r.open)}  # basitlik: oluşan mumun açılışı

    # ---- hesap
    def fetch_balance(self):
        out = {k: {"free": v, "used": self.kilitli.get(k, 0.0), "total": v + self.kilitli.get(k, 0.0)}
               for k, v in self.bakiye.items()}
        for k, v in self.kilitli.items():
            out.setdefault(k, {"free": 0.0, "used": v, "total": v})
        return out

    def amount_to_precision(self, c, x):
        return f"{np.floor(x * 1e6) / 1e6:.6f}"

    def price_to_precision(self, c, x):
        return f"{x:.6g}"

    def cost_to_precision(self, c, x):
        return f"{np.floor(x * 100) / 100:.2f}"

    def _emir(self, **k):
        e = {"id": str(next(self.id)), "fees": [], "fee": None, **k}
        self.emirler[e["id"]] = e
        return e

    def create_market_buy_order_with_cost(self, c, cost, params=None):
        f = self.fetch_ticker(c)["last"] * 1.0005
        if cost > self.bakiye["USDT"] + 1e-9:
            raise ccxt.InsufficientFunds("usdt")
        adet = cost / f
        base = self.markets[c]["base"]
        self.bakiye["USDT"] -= cost
        self.bakiye[base] = self.bakiye.get(base, 0) + adet * (1 - self.kom)
        return self._emir(symbol=c, status="closed", filled=adet, cost=cost, average=f, side="buy",
                          fees=[{"currency": base, "cost": adet * self.kom}],
                          clientOrderId=(params or {}).get("newClientOrderId"))

    def create_order(self, c, tip, taraf, miktar, fiyat=None, params=None):
        params = params or {}
        base = self.markets[c]["base"]
        if miktar > self.bakiye.get(base, 0) + 1e-12:
            raise ccxt.InsufficientFunds(f"{base} {miktar} > {self.bakiye.get(base, 0)}")
        if tip == "market":
            f = self.fetch_ticker(c)["last"] * 0.9995
            self.bakiye[base] -= miktar
            gelir = miktar * f
            self.bakiye["USDT"] += gelir * (1 - self.kom)
            return self._emir(symbol=c, status="closed", filled=miktar, cost=gelir, average=f, side="sell",
                              fees=[{"currency": "USDT", "cost": gelir * self.kom}])
        # stop-limit: miktar kilitlenir
        self.bakiye[base] -= miktar
        self.kilitli[base] = self.kilitli.get(base, 0) + miktar
        return self._emir(symbol=c, status="open", filled=0.0, cost=0.0, average=None, price=fiyat,
                          stop=params["stopLossPrice"], amount=miktar, side="sell",
                          clientOrderId=params.get("newClientOrderId"))

    def fetch_open_orders(self, c=None):
        return [{"id": e["id"], "side": e["side"], "stopPrice": e.get("stop"), "amount": e.get("amount"), "filled": 0.0,
                 "symbol": e["symbol"]} for e in self.emirler.values()
                if e["status"] == "open" and (c is None or e["symbol"] == c)]

    def cancel_order(self, id_, c):
        e = self.emirler.get(id_)
        if not e or e["status"] != "open":
            raise ccxt.OrderNotFound(id_)
        base = self.markets[c]["base"]
        e["status"] = "canceled"
        self.bakiye[base] += e["amount"]
        self.kilitli[base] -= e["amount"]

    def fetch_order(self, id_, c, params=None):
        if id_ is None:
            cid = (params or {}).get("origClientOrderId")
            for e in self.emirler.values():
                if e.get("clientOrderId") == cid:
                    return e
            raise ccxt.OrderNotFound(cid)
        if id_ not in self.emirler:
            raise ccxt.OrderNotFound(id_)
        return self.emirler[id_]

    # ---- saat ilerlet: stop emirlerini mumların dibine göre doldur
    def ilerle(self, ms):
        onceki = self.simdi
        self.simdi = ms
        for e in self.emirler.values():
            if e["status"] != "open":
                continue
            c = e["symbol"]
            df = self.v[c]
            t = self._ms[c]
            m = (t + self.tf_ms > onceki) & (t <= self.simdi)  # bu aralıkta (kısmen) yaşanan mumlar
            for r in df[m].itertuples():
                if r.low <= e["stop"]:
                    dolum = min(r.open, e["stop"])
                    if dolum < e["price"]:
                        break  # fiyat limitin altına boşlukla kaçtı: emir dolmaz (bot bunu yakalamalı)
                    base = self.markets[c]["base"]
                    self.kilitli[base] -= e["amount"]
                    gelir = e["amount"] * e["price"]
                    self.bakiye["USDT"] += gelir * (1 - self.kom)
                    e.update(status="closed", filled=e["amount"], cost=gelir, average=e["price"],
                             fees=[{"currency": "USDT", "cost": gelir * self.kom}])
                    break
