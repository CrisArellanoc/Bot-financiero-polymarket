"""Captura pública del último precio negociado en Coinbase Exchange."""
from contextlib import closing
from datetime import datetime
import json
import math
import sqlite3
import time

import service_status
from paper_db import BTC, asset_for

STREAM = "wss://ws-feed.exchange.coinbase.com"
PRODUCT = "BTC-USD"
SOURCE = "Coinbase Exchange · BTC/USD spot"
MAX_AGE = 10


def tables(db, asset=BTC):
    db.execute("""CREATE TABLE IF NOT EXISTS btc_spot_quotes(
        second INTEGER PRIMARY KEY, ts REAL NOT NULL, seen REAL NOT NULL, price REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS btc_trade_minutes(
        minute INTEGER PRIMARY KEY, known_at REAL NOT NULL, high REAL NOT NULL,
        low REAL NOT NULL, volume_btc REAL NOT NULL, trades INTEGER NOT NULL)""")
    service_status.record(db, "coinbase", "waiting", f"Esperando el ticker {asset.symbol}/USD")


def ticker_point(message, observed, product=PRODUCT):
    if (not isinstance(message,dict) or message.get("type") != "ticker"
            or message.get("product_id") != product):
        return None
    try:
        timestamp = datetime.fromisoformat(message["time"])
        if timestamp.tzinfo is None or isinstance(message["price"],bool):
            return None
        ts, price = timestamp.timestamp(), float(message["price"])
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    if math.isfinite(price) and price > 0 and observed-MAX_AGE <= ts <= observed+2:
        return int(ts), ts, observed, price
    return None


class TradeMinutes:
    """Resume ejecuciones consecutivas. Descarta minutos abiertos, truncos o con huecos."""
    def __init__(self, product=PRODUCT):
        self.product = product
        self.minute = None
        self.trade_id = None
        self.complete = False

    def add(self, message, observed):
        if not isinstance(message, dict) or message.get("type") != "match" or message.get("product_id") != self.product:
            return None
        try:
            timestamp = datetime.fromisoformat(message["time"])
            trade_id = message["trade_id"]
            if isinstance(message["price"],bool) or isinstance(message["size"],bool):
                return None
            price, size = (float(message[key]) for key in ("price", "size"))
            if (timestamp.tzinfo is None or type(trade_id) is not int or trade_id < 0
                    or not all(math.isfinite(v) and v > 0 for v in (price, size))):
                return None
            ts = timestamp.timestamp()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            return None
        if not observed-MAX_AGE <= ts <= observed+2 or (self.trade_id is not None and trade_id <= self.trade_id):
            return None
        minute = int(ts)//60*60
        contiguous = self.trade_id is not None and trade_id == self.trade_id+1
        self.trade_id = trade_id
        closed = None
        if self.minute is None or minute > self.minute:
            if self.complete and contiguous and minute == self.minute+60:
                closed = (self.minute, max(observed,ts), self.high, self.low, self.volume, self.trades)
            self.complete = self.minute is not None and contiguous and minute == self.minute+60
            self.minute, self.high, self.low = minute, price, price
            self.volume, self.trades = size, 1
        elif minute == self.minute:
            self.complete = self.complete and contiguous
            self.high, self.low = max(self.high, price), min(self.low, price)
            self.volume += size
            self.trades += 1
        else:
            self.complete = False
        return closed


def stream(path, stop):
    asset = asset_for(path)
    with closing(sqlite3.connect(path,timeout=10)) as db:
        try:
            import websocket
        except ImportError:
            service_status.record(db,"coinbase","error","Falta websocket-client.")
            return
        last_second = db.execute("SELECT max(second) FROM btc_spot_quotes").fetchone()[0] or 0
        retry, last_prune = 1, 0
        while not stop.is_set():
            service_status.record(db,"coinbase","waiting","Conectando con Coinbase Exchange")
            try:
                with closing(websocket.create_connection(STREAM,timeout=8,suppress_origin=True,redirect_limit=0)) as ws:
                    ws.send(json.dumps({"type":"subscribe","product_ids":[asset.product],
                                        "channels":["ticker","heartbeat","matches"]}))
                    ws.settimeout(1)
                    last_price = time.monotonic()
                    trades = TradeMinutes(asset.product)
                    while not stop.is_set():
                        if time.monotonic()-last_price > 20:
                            raise ValueError("Ticker sin cotizaciones recientes")
                        try:
                            raw = ws.recv()
                        except websocket.WebSocketTimeoutException:
                            continue
                        if not ws.connected or not isinstance(raw,str) or not raw or len(raw)>262144:
                            raise ValueError("Conexión o trama inválida")
                        message = json.loads(raw)
                        if isinstance(message,dict) and message.get("type") == "error":
                            raise ValueError("Coinbase rechazó la suscripción")
                        now = time.time()
                        bar = trades.add(message,now)
                        if bar:
                            with db:
                                db.execute("INSERT OR IGNORE INTO btc_trade_minutes VALUES(?,?,?,?,?,?)",bar)
                        point = ticker_point(message,now,asset.product)
                        if not point or point[0] <= last_second:
                            continue
                        # Conserva la primera operación válida de cada segundo con su hora real.
                        with db:
                            db.execute("INSERT OR IGNORE INTO btc_spot_quotes VALUES(?,?,?,?)",point)
                            if now-last_prune >= 60:
                                db.execute("DELETE FROM btc_spot_quotes WHERE second<?",(int(now)-86400,))
                                db.execute("DELETE FROM btc_trade_minutes WHERE minute<?",(int(now)-86400,))
                                last_prune = now
                        last_second = point[0]
                        last_price, retry = time.monotonic(), 1
                        service_status.record(db,"coinbase","ok",asset.coinbase_source,True)
            except (OSError, ValueError, TypeError, sqlite3.Error, websocket.WebSocketException):
                service_status.record(db,"coinbase","error","Ticker de Coinbase interrumpido. Reconectando.")
            if stop.is_set() or stop.wait(retry):
                break
            retry = min(30,retry*2)
        service_status.record(db,"coinbase","stopped","Ticker de Coinbase detenido")
