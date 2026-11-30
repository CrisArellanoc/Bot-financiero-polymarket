import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

import btc_reference
import coinbase_feed as coinbase
from live_paper import Agent, snapshot


def tick(**changes):
    return {"type":"ticker","product_id":"BTC-USD","time":"1970-01-01T00:50:01.125Z",
            "price":"60001.25",**changes}


class CoinbaseFeedTests(unittest.TestCase):
    def test_ticker_requires_fresh_trade_with_exchange_timestamp(self):
        self.assertEqual(coinbase.ticker_point(tick(),3002),(3001,3001.125,3002,60001.25))
        for changes in ({"type":"heartbeat"},{"product_id":"ETH-USD"},{"price":"nan"},
                        {"time":"1970-01-01T00:49:00Z"},{"time":"1970-01-01T00:50:10Z"},
                        {"time":"1970-01-01T00:50:01"}):
            with self.subTest(changes=changes):
                self.assertIsNone(coinbase.ticker_point(tick(**changes),3002))

    def test_spot_is_saved_for_the_chart_and_cannot_supply_the_opening_target(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"paper.sqlite"
            agent=Agent(path)
            try:
                stop=Event()
                ws=Mock(connected=True)
                messages=iter([tick(time="1970-01-01T00:50:00Z"), tick(price="60002"),
                               tick(price="300",time="1970-01-01T00:50:01.500Z")])

                def recv():
                    message=next(messages)
                    if message["price"]=="300":
                        stop.set()
                    return json.dumps(message)

                ws.recv.side_effect=recv
                with patch("websocket.create_connection",return_value=ws) as connect, \
                     patch("coinbase_feed.time.time",return_value=3002):
                    coinbase.stream(path,stop)
                self.assertEqual(connect.call_args.args,(coinbase.STREAM,))
                self.assertEqual(json.loads(ws.send.call_args.args[0]),
                                 {"type":"subscribe","product_ids":["BTC-USD"],"channels":["ticker","heartbeat","matches"]})
                data=snapshot(path,3000)["btc"]
                self.assertEqual([q["price"] for q in data["spot_quotes"]],[60001.25,60002])
                self.assertTrue(all(q["source"]==coinbase.SOURCE for q in data["spot_quotes"]))
                self.assertEqual(data["quotes"],[])
                with patch("btc_reference.target",side_effect=ValueError("Aún pendiente")), \
                     patch("btc_reference.web_twap_target",side_effect=ValueError("Aún pendiente")):
                    self.assertFalse(btc_reference.refresh_target(agent.db,3000))
                self.assertIsNone(snapshot(path,3000)["btc"]["target"])
            finally:
                agent.ledger.close()
