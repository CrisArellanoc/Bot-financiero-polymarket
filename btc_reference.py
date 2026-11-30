"""Referencia pública de Gamma y TWAP de Chainlink a través de PolyBolt."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import sqlite3
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from paper_db import BTC, asset_for

SOURCE = "https://polymarket.com/api/crypto/crypto-price"
WEB_TWAP_SOURCE = SOURCE + "?twapEnabled=true&twapLookbackSeconds=60"
GAMMA_SOURCE = "https://gamma-api.polymarket.com/events/slug/"
LEGACY_OPENING_SOURCE = "Polymarket RTDS · Chainlink TWAP 60 s · apertura exacta"
STREAM = "wss://ws-live-v2.polymarket.com/ws"
TOPIC = "price.crypto.twap"
QUOTE_SOURCE = "Polymarket PolyBolt · Chainlink TWAP 60 s"
OPENING_TWAP_SOURCE = QUOTE_SOURCE + " · apertura exacta"
TARGET_SOURCES = (GAMMA_SOURCE, WEB_TWAP_SOURCE, OPENING_TWAP_SOURCE, LEGACY_OPENING_SOURCE)
CREDENTIALS = ("POLYMARKET_CLOB_API_KEY", "POLYMARKET_CLOB_API_SECRET",
               "POLYMARKET_CLOB_API_PASSPHRASE", "CHAINLINK_API_KEY")


class PolyBoltAccessError(ValueError):
    """Error de credenciales que requiere revisar la configuración local."""


def tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS btc_targets(start INTEGER PRIMARY KEY,seen REAL,price REAL,source TEXT);
        CREATE TABLE IF NOT EXISTS btc_target_status(id INTEGER PRIMARY KEY CHECK(id=1),at REAL,detail TEXT);
        CREATE TABLE IF NOT EXISTS btc_target_meta(start INTEGER PRIMARY KEY,kind TEXT,reference_ts REAL,checked_at REAL);
        CREATE TABLE IF NOT EXISTS btc_target_revisions(id INTEGER PRIMARY KEY,start INTEGER,seen REAL,
            price REAL,source TEXT,previous_price REAL);
        CREATE TABLE IF NOT EXISTS btc_quotes(ts REAL PRIMARY KEY,seen REAL,price REAL,source TEXT);
        CREATE TABLE IF NOT EXISTS btc_twap_quotes(
            ts REAL PRIMARY KEY,seen REAL,price REAL,source TEXT,raw_value TEXT);
        CREATE TABLE IF NOT EXISTS btc_feed_status(
            id INTEGER PRIMARY KEY CHECK(id=1),state TEXT,at REAL,last_ok REAL,detail TEXT);
        CREATE TABLE IF NOT EXISTS yahoo_price_predictions(
            start INTEGER PRIMARY KEY,ready REAL,price REAL,anchor REAL,model TEXT,detail TEXT);
    """)


def feed_status(db, state, detail, success=False):
    now = time.time()
    with db:
        db.execute("""INSERT INTO btc_feed_status VALUES(1,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET state=excluded.state,at=excluded.at,
                last_ok=coalesce(excluded.last_ok,btc_feed_status.last_ok),detail=excluded.detail""",
                   (state,now,now if success else None,detail))


def twap_points(message, observed, asset=BTC):
    """Solo TWAP BTC/USD de 60 s con precio decimal del proveedor Chainlink."""
    if not isinstance(message,dict) or message.get("v") != 1 or message.get("channel") != TOPIC:
        return []
    payload = message.get("payload")
    if (not isinstance(payload,dict) or payload.get("symbol") != asset.symbol.lower()+"usd"
            or payload.get("source") != "chainlink" or payload.get("window_seconds") != 60):
        return []
    records = payload.get("data") if message.get("snapshot") is True else [payload]
    if not isinstance(records,list) or len(records) > 300:
        return []
    result = {}
    for row in records:
        try:
            if not isinstance(row,dict) or isinstance(row.get("timestamp"),bool):
                continue
            ts = float(row["timestamp"])/1000
            full = row.get("full_accuracy_value")
            price = Decimal(str(full if full is not None else row["value"]))
            if not math.isfinite(ts) or not price.is_finite() or price <= 0 or not math.isfinite(float(price)) or not observed-120 <= ts <= observed+2:
                continue
            if full is not None and "value" in row and not math.isclose(float(price),float(row["value"]),rel_tol=1e-8):
                continue
            result[ts] = (ts,observed,float(price),QUOTE_SOURCE,str(price))
        except (KeyError,TypeError,ValueError,InvalidOperation,OverflowError):
            continue
    return sorted(result.values())


def store_twap(db, message, observed, asset=BTC):
    points = twap_points(message,observed,asset)
    if not points:
        return None
    with db:
        db.executemany("INSERT OR IGNORE INTO btc_twap_quotes VALUES(?,?,?,?,?)",points)
        db.execute("DELETE FROM btc_twap_quotes WHERE ts<?",(observed-86400,))
    return points[-1][0]


def read_message(connection):
    raw = connection.recv()
    if not connection.connected:
        raise OSError("PolyBolt cerró la conexión")
    if not isinstance(raw,str) or not raw or len(raw) > 262144:
        raise ValueError("Trama de PolyBolt inválida")
    message = json.loads(raw)
    if not isinstance(message,dict):
        raise ValueError("Mensaje de PolyBolt inválido")
    if message.get("op") == "error":
        code = message.get("code")
        if code in ("auth_required", "auth_invalid"):
            raise PolyBoltAccessError("PolyBolt rechazó las credenciales CLOB. Revísalas en .env y reinicia.")
        if code == "chainlink_key_required":
            raise PolyBoltAccessError("PolyBolt requiere una clave de Chainlink Data Streams válida.")
        raise ValueError("PolyBolt informó un error al abrir el flujo")
    return message


def stream(path, stop, config=None):
    """Conecta el canal de lectura autenticado de Polymarket."""
    config = config or {}
    asset = asset_for(path)
    with closing(sqlite3.connect(path,timeout=10)) as db:
        if not all(config.get(key,"").strip() for key in CREDENTIALS):
            feed_status(db,"unconfigured",f"{asset.symbol}/USD requiere credenciales CLOB y una clave de Chainlink Data Streams en .env.")
            return
        try:
            import websocket
        except ImportError:
            feed_status(db,"error","Falta websocket-client. Instala las dependencias del proyecto.")
            return
        api_key,secret,passphrase,chainlink_key = (config[key].strip() for key in CREDENTIALS)
        retry = 1
        while not stop.is_set():
            try:
                feed_status(db,"waiting","Conectando con el TWAP de Chainlink en PolyBolt")
                # TLS validado y destino fijo. Los secretos solo se envían en esta conexión.
                with closing(websocket.create_connection(STREAM,timeout=10,suppress_origin=True,redirect_limit=0)) as ws:
                    ws.send(json.dumps({"op":"auth","rid":"btc-auth",
                                        "auth":{"apiKey":api_key,"secret":secret,"passphrase":passphrase},
                                        "chainlink_api_key":chainlink_key}))
                    ack = read_message(ws)
                    if ack.get("op") != "authed" or ack.get("rid") != "btc-auth":
                        raise ValueError("PolyBolt no confirmó la autenticación")
                    ws.send(json.dumps({"op":"subscribe","rid":"btc-twap","subscriptions":[
                        {"channel":TOPIC,"filter":{"symbol":asset.symbol.lower()+"usd","window_seconds":60,"provider":"chainlink"}}]}))
                    ws.settimeout(1)
                    last_price = time.monotonic()
                    while not stop.is_set():
                        if time.monotonic()-last_price > 20:
                            raise ValueError("PolyBolt no entregó cotizaciones recientes")
                        try:
                            message = read_message(ws)
                        except websocket.WebSocketTimeoutException:
                            continue
                        latest = store_twap(db,message,time.time(),asset)
                        if latest is not None and time.time()-latest <= 10:
                            last_price,retry = time.monotonic(),1
                            feed_status(db,"ok",f"{asset.symbol}/USD recibido de PolyBolt · Chainlink TWAP 60 s",True)
            except PolyBoltAccessError as exc:
                feed_status(db,"unconfigured",str(exc))
                return
            except (OSError,ValueError,TypeError,sqlite3.Error,websocket.WebSocketException):
                feed_status(db,"error",f"Flujo {asset.symbol}/USD de PolyBolt interrumpido. Reconectando.")
            if stop.is_set() or stop.wait(retry):
                break
            retry = min(30,retry*2)
        feed_status(db,"stopped",f"Flujo {asset.symbol} detenido")


def target(start, asset=BTC):
    if start % 300:
        raise ValueError("Intervalo BTC inválido")
    expected_slug = asset.slug(start)
    request = Request(GAMMA_SOURCE+expected_slug,headers={"Accept":"application/json","User-Agent":"BTC-Research/1.0","Cache-Control":"no-cache"})
    try:
        with urlopen(request,timeout=4) as response:
            raw = json.load(response)
    except HTTPError as exc:
        exc.close()
        raise ValueError("Consulta pública de referencia no disponible") from None
    if not isinstance(raw,dict):
        raise ValueError("Formato público de referencia inesperado")
    if raw.get("slug") != expected_slug:
        raise ValueError("Gamma devolvió una referencia de otro intervalo")
    metadata=raw.get("eventMetadata")
    value = metadata.get("priceToBeat") if isinstance(metadata,dict) else None
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or value <= 0:
        raise ValueError("Polymarket aún no publica el precio a superar")
    return float(value)


def web_twap_target(start, asset=BTC):
    """Lee la apertura en la misma consulta TWAP de 60 s de la página del mercado."""
    if start % 300:
        raise ValueError("Intervalo BTC inválido")
    opening = datetime.fromtimestamp(start,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ending = datetime.fromtimestamp(start+300,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    query = urlencode({"symbol":asset.symbol,"variant":"fiveminute","eventStartTime":opening,"endDate":ending,
                       "twapEnabled":"true","twapLookbackSeconds":"60"})
    request = Request(SOURCE+"?"+query,headers={"Accept":"application/json","User-Agent":"BTC-Research/1.0",
                                                "Cache-Control":"no-cache"})
    try:
        with urlopen(request,timeout=4) as response:
            payload = json.load(response)
    except HTTPError as exc:
        exc.close()
        raise ValueError("Consulta web de TWAP no disponible") from None
    price = payload.get("openPrice") if isinstance(payload,dict) else None
    if type(price) not in (float,int) or not math.isfinite(price) or price <= 0:
        raise ValueError("Polymarket aún no muestra la referencia TWAP de apertura")
    return float(price)


def refresh_target(db,start,*,opening=False,asset=BTC):
    old = db.execute("SELECT price,source FROM btc_targets WHERE start=?",(start,)).fetchone()
    if opening and old and old[1] in (GAMMA_SOURCE,WEB_TWAP_SOURCE):
        return True
    web = (web_twap_target,WEB_TWAP_SOURCE,"web_twap")
    # Gamma suele confirmar después de cerrar, fuera del plazo del LLM.
    sources = (web,) if opening else ((target,GAMMA_SOURCE,"confirmed"),web)
    for fetch,source,kind in sources:
        try:
            price = fetch(start) if asset == BTC else fetch(start,asset)
        except (OSError,ValueError,TypeError,KeyError):
            if old and old[1] == source:
                return True
            continue
        break
    else:
        # Como alternativa se acepta el TWAP exacto de PolyBolt o del antiguo RTDS.
        exact = db.execute("SELECT price,source FROM btc_twap_quotes WHERE ts=? AND seen<=?",
                           (start,time.time())).fetchone()
        if exact is None:
            return False
        price,quote_source = exact
        source = OPENING_TWAP_SOURCE if quote_source == QUOTE_SOURCE else LEGACY_OPENING_SOURCE
        kind = "opening_twap"
    observed = time.time()
    with db:
        if old is None or old[0]!=price or old[1]!=source:
            db.execute("INSERT INTO btc_target_revisions(start,seen,price,source,previous_price) VALUES(?,?,?,?,?)",
                       (start,observed,price,source,old[0] if old else None))
            db.execute("INSERT OR REPLACE INTO btc_targets VALUES(?,?,?,?)",(start,observed,price,source))
        db.execute("INSERT OR REPLACE INTO btc_target_meta VALUES(?,?,?,?)",(start,kind,start,observed))
        detail = {"confirmed":"Referencia confirmada por Gamma",
                  "web_twap":"TWAP 60 s de apertura publicado en Polymarket",
                  "opening_twap":"TWAP exacto de apertura; esperando confirmación de Gamma"}
        db.execute("INSERT OR REPLACE INTO btc_target_status VALUES(1,?,?)",(observed,detail[kind]))
    return True


def collect(path, stop):
    asset = asset_for(path)
    with closing(sqlite3.connect(path,timeout=10)) as db:
        while not stop.is_set():
            now = time.time()
            start = int(now)//300*300
            if now-start >= 285:
                stop.wait(start+300-now)
                continue
            if not refresh_target(db,start,opening=now-start<15,asset=asset):
                with db:
                    db.execute("INSERT OR REPLACE INTO btc_target_status VALUES(1,?,?)",
                               (time.time(),"Esperando que Polymarket publique el TWAP de apertura"))
            # Reconciliar también el intervalo anterior cuando Gamma publica su referencia.
            previous=start-300
            row=db.execute("SELECT source FROM btc_targets WHERE start=?",(previous,)).fetchone()
            phase=time.time()%300
            if 15 <= phase < 285 and (not row or row[0]!=GAMMA_SOURCE):
                refresh_target(db,previous,asset=asset)
            phase=time.time()%300
            stop.wait(min(1 if phase<15 else 15,300-phase))
