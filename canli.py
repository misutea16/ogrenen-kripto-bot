"""Öğrenen bot — GERÇEK / DEMO emir katmanı (sadece SPOT, kaldıraç yok).

Güvenlik:
  * Gerçek hesapta API anahtarının ÇEKİM izni açıksa bot BAŞLAMAZ.
  * Bot sadece kendi aldığı coin miktarlarını satar (durum dosyasında tutulur); hesaptaki diğer coinlere dokunmaz.
  * Kullandığı para AYARLAR'daki tavanla sınırlıdır.
"""
import logging
import time
import uuid

log = logging.getLogger("ogrenen")


class SpotBorsa:
    def __init__(self, anahtar, gizli, ag, ex=None):
        import ccxt
        self.ccxt = ccxt
        self.ag = ag                       # "demo" | "gercek"
        if ex is None:
            ex = ccxt.binance({"apiKey": anahtar, "secret": gizli, "enableRateLimit": True,
                               "options": {"defaultType": "spot", "adjustForTimeDifference": True,
                                           "recvWindow": 10000, "fetchMarkets": {"types": ["spot"]}}})
            if ag == "demo":
                ex.enable_demo_trading(True)
        self.ex = ex

    def hazirla(self):
        if hasattr(self.ex, "load_time_difference"):
            self.ex.load_time_difference()
        self.ex.load_markets()
        if self.ag in ("gercek", "manuel"):
            try:
                r = self.ex.sapiGetAccountApiRestrictions()
            except Exception as e:
                raise SystemExit(f"API anahtarının izinleri okunamadı ({str(e)[:120]}). 'Enable Reading' açık olmalı.")
            if str(r.get("enableWithdrawals")).lower() == "true":
                raise SystemExit("GÜVENLİK: Bu API anahtarında ÇEKİM (withdraw) izni AÇIK. Bot bu anahtarla çalışmaz.\n"
                                 "Binance > API Yönetimi'nde çekim iznini kapat (ya da yeni anahtar oluştur).")
            if self.ag == "gercek" and str(r.get("enableSpotAndMarginTrading")).lower() != "true":
                raise SystemExit("API anahtarında 'Enable Spot & Margin Trading' izni kapalı.")

    def bakiye(self, tum=False):
        """Serbest bakiye. tum=True: serbest + emirde kilitli (borsadaki stop emirleri coini kilitler)."""
        b = self.ex.fetch_balance()
        out = {}
        for k, v in b.items():
            if k in ("info", "free", "used", "total", "timestamp", "datetime") or not isinstance(v, dict):
                continue
            serbest = float(v.get("free") or 0)
            out[k] = serbest + float(v.get("used") or 0) if tum else serbest
        return out

    def fiyat(self, coin):
        return float(self.ex.fetch_ticker(coin)["last"])

    def min_tutar(self, coin):
        m = self.ex.market(coin)
        return float(((m.get("limits") or {}).get("cost") or {}).get("min") or 5.0)

    def _sonuc(self, e, coin):
        taban = coin.split("/")[0]
        for _ in range(20):
            if e.get("status") == "closed" or (e.get("filled") and not e.get("remaining")):
                break
            time.sleep(0.5)
            e = self.ex.fetch_order(e["id"], coin)
        ucret_coin = ucret_usdt = 0.0
        for f in (e.get("fees") or ([e["fee"]] if e.get("fee") else [])):
            if not f or f.get("cost") is None:
                continue
            if f.get("currency") == taban:
                ucret_coin += float(f["cost"])
            elif f.get("currency") == "USDT":
                ucret_usdt += float(f["cost"])
        dolan = float(e.get("filled") or 0)
        fiyat = float(e.get("average") or e.get("price") or 0)
        return {"adet": dolan, "fiyat": fiyat, "ucret_coin": ucret_coin, "ucret_usdt": ucret_usdt,
                "tutar": float(e.get("cost") or dolan * fiyat)}

    def al(self, coin, usdt):
        """usdt kadarlık piyasa alışı. -> net alınan coin (ücret coinden kesildiyse düşülmüş)"""
        tutar = float(self.ex.cost_to_precision(coin, usdt)) if hasattr(self.ex, "cost_to_precision") else usdt
        e = self.ex.create_market_buy_order_with_cost(coin, tutar)
        r = self._sonuc(e, coin)
        r["net_adet"] = r["adet"] - r["ucret_coin"]
        return r

    def sat(self, coin, adet):
        m = float(self.ex.amount_to_precision(coin, adet))
        if m <= 0:
            return {"adet": 0.0, "fiyat": 0.0, "ucret_coin": 0.0, "ucret_usdt": 0.0, "tutar": 0.0}
        e = self.ex.create_order(coin, "market", "sell", m)
        return self._sonuc(e, coin)

    # ------------------------------------------------ borsadaki stop emirleri (bilgisayar kapalıyken de çalışır)
    def _cid(self, onek):
        return f"og{onek}{uuid.uuid4().hex[:18]}"

    def _guvenli(self, fn, cid, coin):
        """Ağ hatasında emir gitmiş olabilir: aynı clientOrderId ile sorgula, ikinci kez gönderme."""
        try:
            return fn()
        except self.ccxt.NetworkError as e:
            log.warning(f"Ağ hatası emirde ({type(e).__name__}); emir durumu sorgulanıyor...")
            for _ in range(5):
                time.sleep(3)
                try:
                    return self.ex.fetch_order(None, coin, {"origClientOrderId": cid})
                except self.ccxt.OrderNotFound:
                    return fn()
                except self.ccxt.NetworkError:
                    continue
            raise

    def stop_koy(self, coin, adet, stop, pay):
        """STOP_LOSS_LIMIT satış: fiyat 'stop'a inince 'stop x (1-pay)' limitiyle satar. -> emir id (ya da None)"""
        miktar = float(self.ex.amount_to_precision(coin, adet))
        if miktar <= 0:
            return None
        tetik = float(self.ex.price_to_precision(coin, stop))
        limit = float(self.ex.price_to_precision(coin, stop * (1 - pay)))
        cid = self._cid("T")
        e = self._guvenli(lambda: self.ex.create_order(coin, "limit", "sell", miktar, limit,
                                                       {"stopLossPrice": tetik, "newClientOrderId": cid}), cid, coin)
        return e["id"]

    def stop_durumu(self, coin, emir_id):
        """-> None (bekliyor) | {'iptal': True} | {'adet','gelir','fiyat','ucret'} (doldu, kısmen de olabilir)"""
        try:
            e = self.ex.fetch_order(emir_id, coin)
        except self.ccxt.OrderNotFound:
            return {"iptal": True}
        dolan = float(e.get("filled") or 0)
        if e.get("status") == "closed" and dolan > 0:
            return self._stop_dolum(e, coin)
        if e.get("status") in ("canceled", "cancelled", "expired", "rejected"):
            return self._stop_dolum(e, coin) if dolan > 0 else {"iptal": True}
        return None

    def _stop_dolum(self, e, coin):
        ucret = sum(float(f["cost"]) for f in (e.get("fees") or ([e["fee"]] if e.get("fee") else []))
                    if f and f.get("cost") is not None and f.get("currency") == "USDT")
        return {"adet": float(e.get("filled") or 0), "gelir": float(e.get("cost") or 0) - ucret,
                "fiyat": float(e.get("average") or e.get("price") or 0), "ucret": ucret}

    def stop_iptal(self, coin, emir_id):
        """İptal eder. Bu arada (kısmen) dolduysa dolum bilgisini döndürür."""
        try:
            self.ex.cancel_order(emir_id, coin)
        except self.ccxt.OrderNotFound:
            pass
        d = self.stop_durumu(coin, emir_id)
        return d if d and not d.get("iptal") else None

    def acik_stoplar(self, coin):
        """Bu coindeki bekleyen stop satış emirleri: [{'id','stop','adet'}]"""
        out = []
        for e in self.ex.fetch_open_orders(coin):
            sp = e.get("stopPrice") or e.get("triggerPrice") or (e.get("info") or {}).get("stopPrice")
            if e.get("side") == "sell" and sp and float(sp) > 0:
                out.append({"id": e["id"], "stop": float(sp), "adet": float(e.get("amount") or 0) - float(e.get("filled") or 0)})
        return out
