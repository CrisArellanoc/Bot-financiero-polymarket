"""Archivos de análisis por mercado y un libro contable para el corte dual."""
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import time


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    rule_hashes: tuple[str, ...]

    @property
    def prefix(self):
        return self.symbol.lower() + "-updown-5m-"

    def slug(self, start):
        return self.prefix + str(start)

    @property
    def resolution_source(self):
        return f"https://data.chain.link/streams/{self.symbol.lower()}-usd-twap-60s-streams"

    @property
    def product(self):
        return f"{self.symbol}-USD"

    @property
    def coinbase_source(self):
        return f"Coinbase Exchange · {self.symbol}/USD spot"


# Retener el texto anterior para leer y liquidar intervalos históricos.
# El texto vigente explicita el TWAP de 60 s en ambos extremos.
BTC = Asset("BTC", "Bitcoin", (
    "485ceb1dabc4aa12fb42c76184563b7378f01e5de9ded73df049c0d191cd5ad1",
    "86af274cb992872e7ca0c74288fdada598dd18918a88a65d8baa80399e9f5b5c",
))
ETH = Asset("ETH", "Ethereum", (
    "189561e0d8b49e0e5e14327991c6f6b124f1523ce8f58627d431aae9d155b39f",
    "748816f1acc3a4096ccd9078e12153a6415c0056c665385a3f950358d7beeb58",
))


@dataclass(frozen=True)
class MarketDB:
    path: Path
    ledger: Path
    asset: Asset

    def __fspath__(self):
        return str(self.path)


def asset_for(path):
    return path.asset if isinstance(path, MarketDB) else BTC


def connect(path, *, timeout=10, read_only=False):
    filename = Path(path).resolve().as_uri()+"?mode=ro" if read_only else path
    db = sqlite3.connect(filename,timeout=timeout,uri=read_only)
    try:
        if isinstance(path, MarketDB):
            ledger = path.ledger.resolve().as_uri()+"?mode=ro" if read_only else str(path.ledger)
            db.execute("ATTACH DATABASE ? AS wallet",(ledger,))
        return db
    except BaseException:
        db.close()
        raise


def prepare_cut(db):
    # Rollback journal permite confirmar juntos el abono y la auditoría en ambos archivos.
    db.execute("PRAGMA journal_mode=DELETE")
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS portfolio_cut(
            id INTEGER PRIMARY KEY CHECK(id=1), at REAL NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO portfolio_cut VALUES(1,?)",(time.time(),))
        db.execute("""CREATE TABLE IF NOT EXISTS interval_budget(
            start INTEGER PRIMARY KEY, capital TEXT NOT NULL, stake TEXT NOT NULL)""")


def uses_reserve(db):
    return any(name=="wallet" for _,name,_ in db.execute("PRAGMA database_list")) and bool(
        db.execute("SELECT 1 FROM wallet.sqlite_master WHERE name='profit_reserve'").fetchone())


def reserve_total(db):
    from decimal import Decimal
    if not uses_reserve(db):
        return Decimal(0)
    return sum((Decimal(amount) for amount, in db.execute("SELECT amount FROM profit_reserve")), Decimal(0))


def sweep_profit(db, market):
    from decimal import Decimal
    if not uses_reserve(db):
        return
    cash = Decimal(db.execute("SELECT cash FROM account").fetchone()[0])
    exposure = sum(Decimal(cost) for cost, in db.execute("SELECT cost FROM orders WHERE settled_at IS NULL"))
    excess = min(cash, cash + exposure - 100)
    if excess > 0:
        db.execute("INSERT INTO profit_reserve VALUES(?,?)",(market,str(excess)))
        db.execute("UPDATE account SET cash=? WHERE id=1",(str(cash-excess),))
