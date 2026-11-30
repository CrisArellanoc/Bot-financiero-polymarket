"""Archivos de análisis por mercado y un libro contable para el corte dual."""
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import time


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    rule_hash: str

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


BTC = Asset("BTC", "Bitcoin", "485ceb1dabc4aa12fb42c76184563b7378f01e5de9ded73df049c0d191cd5ad1")
ETH = Asset("ETH", "Ethereum", "189561e0d8b49e0e5e14327991c6f6b124f1523ce8f58627d431aae9d155b39f")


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
