import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from decimal import Decimal
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

import btc_reference
import coinbase_feed
import paper_audit
import paper_db
from autonomy import PaperLedger
from live_paper import Agent, LIMITS, Panel, snapshot
from paper_stake import shared_interval_budget
from remote_models import RemoteModelTimeout
from remote_paper import RemoteAgent


class DualPortfolioTests(unittest.TestCase):
    start = 3000

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.wallet_path = folder / "cut.sqlite"
        self.paths = {
            asset.symbol: paper_db.MarketDB(folder / f"{asset.symbol}.sqlite", self.wallet_path, asset)
            for asset in (paper_db.BTC, paper_db.ETH)
        }
        with closing(PaperLedger(self.wallet_path, "100")) as wallet, patch(
            "paper_db.time.time", return_value=2700
        ):
            paper_db.prepare_cut(wallet.db)
        self.archive = folder / "archive.sqlite"
        self.market_details = {
            "BTC": {"target": 60000, "spot": 60001, "bid": ".19", "ask": ".20", "side": "Up"},
            "ETH": {"target": 3000, "spot": 2999, "bid": ".49", "ask": ".50", "side": "Down"},
        }
        self._prepare_markets()

    def _prepare_markets(self):
        for symbol, path in self.paths.items():
            details = self.market_details[symbol]
            agent = RemoteAgent(path, None, exploration=True)
            try:
                with agent.db:
                    agent.db.executemany(
                        "INSERT INTO ticks VALUES(?,?,?,?,?,?,?)",
                        [(self.start, seen, seen - 1, .48, .50, 3, 2) for seen in (2980, 2996)],
                    )
                    agent.db.execute(
                        "INSERT INTO btc_targets VALUES(?,?,?,?)",
                        (self.start, 3001, details["target"], btc_reference.GAMMA_SOURCE),
                    )
                    agent.db.execute(
                        "INSERT INTO btc_spot_quotes VALUES(?,?,?,?)",
                        (2999, 2999, self.start, details["spot"]),
                    )
            finally:
                agent.ledger.close()

    def _market(self, start, asset=paper_db.BTC):
        market = {
            "slug": asset.slug(start),
            "asset": asset.symbol,
            "active": True,
            "closed": False,
            "accepting_orders": True,
        }
        raw = {"orderMinSize": 5, "feesEnabled": asset == paper_db.ETH}
        if raw["feesEnabled"]:
            raw["feeSchedule"] = {"exponent": 1, "takerOnly": True, "rate": ".05"}
        return {"asset": asset.symbol}, market, raw

    def _book(self, market, side):
        details = self.market_details[market["asset"]]
        self.assertEqual(side, details["side"])
        bid, ask = details["bid"], details["ask"]
        book = {"min_order_size": "5", "asks": [{"price": ask, "size": "50"}]}
        return book, {"best_bid": float(bid), "best_ask": float(ask)}, 3002, 3001

    def _open_both(self, *, timeout_asset=None):
        rendezvous = Barrier(2, timeout=5)

        def decide_one(symbol):
            def brain_response(evidence, **_):
                rendezvous.wait()
                if symbol == timeout_asset:
                    raise RemoteModelTimeout("Se agotó el plazo de decisión remota")
                side = self.market_details[symbol]["side"]
                return {
                    "action": side,
                    "p_up": .8 if side == "Up" else .2,
                    "reason": "Datos del mercado seleccionado",
                    "refs": ["E0", "E1"],
                }

            brain = Mock(name="brain")
            brain.name = "Profesor"
            brain.decide.side_effect = brain_response
            agent = RemoteAgent(self.paths[symbol], brain, exploration=True)
            try:
                agent.decide(self.start)
                agent.decide(self.start)
                brain.decide.assert_called_once()
                return brain.decide.call_args.args[0]
            finally:
                agent.ledger.close()

        with (
            patch("live_paper.time.time", return_value=3002),
            patch("live_paper.market_for", side_effect=self._market),
            patch("live_paper.orderbook", side_effect=self._book),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            return dict(zip(self.paths, pool.map(decide_one, self.paths), strict=True))

    @contextmanager
    def _server(self, archives=None):
        handler = partial(Panel, db_path=self.paths["BTC"], markets=self.paths, archives=archives or {})
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                worker.join()

    def test_concurrent_assets_keep_their_own_signals_and_share_the_budget(self):
        analyses = self._open_both()
        for symbol, evidence in analyses.items():
            with self.subTest(symbol=symbol):
                self.assertEqual(evidence["mercado"], self.paths[symbol].asset.slug(self.start))
                self.assertEqual(evidence["price_to_beat"]["price"], self.market_details[symbol]["target"])
                self.assertEqual(evidence[f"{symbol.lower()}_spot"]["price"], self.market_details[symbol]["spot"])
                other_symbol = "eth" if symbol == "BTC" else "btc"
                self.assertNotIn(f"{other_symbol}_spot", evidence)
                self.assertEqual(evidence["cartera"], {"capital": "100", "stake": "1.50", "stake_fraction": "0.015"})
                state = snapshot(self.paths[symbol], self.start)
                self.assertEqual(state["asset"], symbol)
                self.assertEqual(state["portfolio"]["initial"], 100)
                self.assertEqual(state["portfolio"]["cut_at"], 2700)
                self.assertEqual(state["portfolio"]["stake_fraction"], .015)
                self.assertEqual(state["summary"]["cash"], 95.9375)
                self.assertEqual({row["asset"] for row in state["portfolio"]["orders"]}, {"BTC", "ETH"})
                self.assertEqual({row["asset"] for row in state["bet_attempts"]}, {symbol})
                self.assertEqual(state["evaluation"]["overall"]["trading"]["orders"], 1)
                audit = paper_audit.export(self.paths[symbol], self.start)
                self.assertTrue(audit["chain_verified"] and audit["receipts_verified"])
                self.assertEqual(len(audit["orders"]), 1)
                self.assertEqual(audit["orders"][0]["market_id"], self.paths[symbol].asset.slug(self.start))

        with closing(PaperLedger(self.wallet_path, "100")) as wallet:
            self.assertEqual(wallet.db.execute("SELECT * FROM interval_budget").fetchall(), [(self.start, "100", "1.50")])
            fills = {
                market: (Decimal(shares), Decimal(cost))
                for market, shares, cost in wallet.db.execute("SELECT market_id,shares,cost FROM orders")
            }
        self.assertEqual(
            fills,
            {
                "btc-updown-5m-3000": (Decimal("7.5"), Decimal("1.5")),
                "eth-updown-5m-3000": (Decimal("5"), Decimal("2.56250")),
            },
        )

    def test_eth_twap_and_spot_feeds_reject_btc_data(self):
        with patch(
            "btc_reference.urlopen",
            return_value=io.BytesIO(b'{"openPrice":3000}'),
        ) as request:
            self.assertEqual(btc_reference.web_twap_target(self.start, paper_db.ETH), 3000)
            query = parse_qs(urlsplit(request.call_args.args[0].full_url).query)
            self.assertEqual(query["symbol"], ["ETH"])
            self.assertEqual(query["twapEnabled"], ["true"])
            self.assertEqual(query["twapLookbackSeconds"], ["60"])
        with patch(
            "btc_reference.urlopen",
            return_value=io.BytesIO(b'{"slug":"btc-updown-5m-3000","eventMetadata":{"priceToBeat":60000}}'),
        ):
            with self.assertRaisesRegex(ValueError, "otro intervalo"):
                btc_reference.target(self.start, paper_db.ETH)

        message = {
            "type": "ticker",
            "product_id": "BTC-USD",
            "time": "1970-01-01T00:50:00.000Z",
            "price": "3000",
        }
        self.assertIsNone(coinbase_feed.ticker_point(message, 3001, paper_db.ETH.product))
        message["product_id"] = "ETH-USD"
        self.assertEqual(coinbase_feed.ticker_point(message, 3001, paper_db.ETH.product)[-1], 3000)

    def test_budget_stays_fixed_when_previous_result_changes_equity_and_cut_survives_restart(self):
        with closing(PaperLedger(self.wallet_path, "100")) as wallet:
            with wallet.db:
                wallet.db.execute("UPDATE account SET cash='95'")
                wallet.db.execute(
                    "INSERT INTO orders VALUES('btc-updown-5m-2700','Up','10','5',3000,NULL,NULL,NULL)"
                )
            with closing(paper_db.connect(self.paths["BTC"])) as btc, closing(
                paper_db.connect(self.paths["ETH"])
            ) as eth:
                first = shared_interval_budget(btc, self.start)
                wallet.settle("btc-updown-5m-2700", "Up", 3003, 3003, final_verified=True)
                self.assertEqual(shared_interval_budget(eth, self.start), first)
                self.assertEqual(first, (Decimal("100"), Decimal("1.50")))
                self.assertEqual(shared_interval_budget(eth, self.start + 300), (Decimal("105"), Decimal("1.57")))

        with closing(PaperLedger(self.wallet_path, "100")) as reopened, patch(
            "paper_db.time.time", return_value=3600
        ):
            paper_db.prepare_cut(reopened.db)
            self.assertEqual(reopened.cash, Decimal("105"))
            self.assertEqual(reopened.db.execute("SELECT at FROM portfolio_cut").fetchone(), (2700,))

    def test_wallet_rejects_cross_asset_write_or_unbudgeted_order(self):
        def proposal(**changes):
            return {
                **dict(
                    market_id="btc-updown-5m-3000",
                    start=self.start,
                    end=self.start + 300,
                    now=3002,
                    book_time=3001,
                    inputs_available_at=2996,
                    model_version="LLM",
                    outcome="Up",
                    p_win=".8",
                    shares="7.5",
                    max_price=".20",
                    total_costs_extra="0",
                    min_order_size="5",
                    best_bid=".19",
                    asks=[[".20", "50"]],
                    model_approved=True,
                    costs_verified=True,
                    rules_verified=True,
                    market_open=True,
                    stake_fraction=".015",
                    stake_budget="1.50",
                    capital_basis="100",
                    stake_policy="dual_percent_or_minimum",
                    fee_market={"orderMinSize": 5, "feesEnabled": False},
                ),
                **changes,
            }

        with closing(PaperLedger(self.paths["BTC"], "100")) as btc, closing(
            PaperLedger(self.paths["ETH"], "100")
        ) as eth:
            self.assertEqual(btc.buy(proposal(), LIMITS)["status"], "rejected")
            shared_interval_budget(btc.db, self.start)
            missing_fraction = proposal()
            del missing_fraction["stake_fraction"]
            self.assertEqual(btc.buy(missing_fraction, LIMITS)["status"], "rejected")
            self.assertEqual(eth.buy(proposal(), LIMITS)["status"], "rejected")
            self.assertEqual(btc.buy(proposal(), LIMITS)["status"], "filled_paper")
            with self.assertRaisesRegex(ValueError, "otro mercado"):
                eth.settle("btc-updown-5m-3000", "Up", 3301, 3301, final_verified=True)
            self.assertEqual(eth.cash, Decimal("98.5"))

    def test_resolution_and_model_metrics_remain_per_asset(self):
        self._open_both()
        with (
            patch("live_paper.time.time", return_value=3400),
            patch("live_paper.market_for", side_effect=self._market) as market_for,
            patch("live_paper.normalize_resolved", return_value={"outcome": "Up"}),
        ):
            for path in self.paths.values():
                agent = RemoteAgent(path, None, exploration=True)
                try:
                    agent.resolve(3400)
                finally:
                    agent.ledger.close()

        self.assertEqual(market_for.call_args_list[0].args, (3000,))
        self.assertEqual(market_for.call_args_list[1].args, (3000, paper_db.ETH))
        btc = snapshot(self.paths["BTC"], self.start)
        eth = snapshot(self.paths["ETH"], self.start)
        self.assertEqual(btc["summary"]["cash"], eth["summary"]["cash"])
        self.assertEqual(btc["summary"]["cash"], 103.4375)
        self.assertEqual(btc["evaluation"]["overall"]["trading"]["wins"], 1)
        self.assertEqual(eth["evaluation"]["overall"]["trading"]["losses"], 1)
        self.assertTrue(paper_audit.export(self.paths["ETH"], self.start)["receipts_verified"])

    def test_chart_peer_reports_timeout_without_hiding_the_other_decision(self):
        self._open_both(timeout_asset="ETH")
        with self._server() as base, patch("live_paper.time.time", return_value=3060):
            for symbol in self.paths:
                with self.subTest(selected=symbol), urlopen(f"{base}/api/state?asset={symbol}", timeout=5) as response:
                    selected = json.load(response)
                    states = {chart["asset"]: chart["brain"] for chart in (selected, selected["peer"])}
                    self.assertEqual(states["BTC"]["decision"]["action"], "Up")
                    self.assertEqual(states["BTC"]["status"]["state"], "ok")
                    self.assertEqual(states["ETH"]["decision"]["status"], "timeout")
                    self.assertIsNone(states["ETH"]["decision"]["action"])
                    self.assertEqual(states["ETH"]["attempt"]["status"], "rejected")
                    self.assertFalse(states["ETH"]["accepting"])

    def test_api_routes_eth_exit_and_keeps_old_ledger_read_only(self):
        self._open_both()
        old = Agent(self.archive)
        try:
            with old.db:
                old.db.execute("UPDATE account SET cash='108'")
                old.db.execute(
                    "INSERT INTO orders VALUES('btc-updown-5m-2400','Up','10','2',2700,2701,'10','8')"
                )
        finally:
            old.ledger.close()
        archive_before = self.archive.read_bytes()

        def exit_quote(market, side):
            self.assertEqual((market["asset"], side), ("ETH", "Down"))
            return (
                {"min_order_size": "5", "bids": [{"price": ".60", "size": "10"}]},
                {"best_bid": .60, "best_ask": .61},
                3060,
                3059,
            )

        with (
            self._server({"archivo-exploracion": self.archive}) as base,
            patch("live_paper.time.time", return_value=3060),
            patch("live_paper.market_for", side_effect=self._market),
            patch("live_paper.read_book", side_effect=exit_quote),
        ):
            def get(path):
                with urlopen(base + path, timeout=5) as response:
                    return json.load(response)

            def exit_asset(symbol):
                req = Request(
                    base + "/api/paper-exit",
                    data=json.dumps({"start": self.start, "asset": symbol}).encode(),
                    headers={"Origin": base, "Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req, timeout=5) as response:
                    return json.load(response)

            dual = get("/api/state?asset=ETH")
            self.assertEqual((dual["asset"], dual["peer"]["asset"]), ("ETH", "BTC"))
            self.assertEqual((dual["btc"]["target"]["price"], dual["peer"]["btc"]["target"]["price"]), (3000, 60000))
            self.assertEqual((dual["brain"]["decision"]["action"], dual["peer"]["brain"]["decision"]["action"]), ("Down", "Up"))
            archived = get("/api/state?asset=archivo-exploracion")
            self.assertTrue(archived["archive"])
            self.assertNotIn("peer", archived)
            self.assertEqual(archived["summary"]["cash"], 108)
            self.assertEqual(archived["portfolio"]["orders"][0]["market_id"], "btc-updown-5m-2400")
            with self.assertRaises(HTTPError) as archived_exit:
                exit_asset("archivo-exploracion")
            self.assertEqual(archived_exit.exception.code, 400)
            archived_exit.exception.close()
            result = exit_asset("ETH")
            self.assertEqual(Decimal(result["pnl"]), Decimal(".3775"))
            self.assertEqual(Decimal(result["payout"]), Decimal("2.94"))
            with self.assertRaises(HTTPError) as repeated:
                exit_asset("ETH")
            self.assertEqual(repeated.exception.code, 409)
            repeated.exception.close()
            eth = get("/api/audit?asset=ETH&start=3000")
            btc = get("/api/audit?asset=BTC&start=3000")
            shared_overview = get("/api/state?asset=BTC")["portfolio"]["orders"]

        self.assertEqual(self.archive.read_bytes(), archive_before)
        self.assertEqual(snapshot(self.paths["BTC"])["summary"]["cash"], 98.8775)
        self.assertTrue(eth["receipts_verified"] and btc["receipts_verified"])
        self.assertIsNone(btc["orders"][0]["settled_at"])
        self.assertEqual(eth["orders"][0]["settled_at"], 3060)
        self.assertTrue(next(order for order in shared_overview if order["asset"] == "ETH")["exit_manual"])
        self.assertTrue(any(event["kind"] == "early_sale" for event in eth["events"]))
        self.assertFalse(any(event["kind"] == "early_sale" for event in btc["events"]))


if __name__ == "__main__":
    unittest.main()
