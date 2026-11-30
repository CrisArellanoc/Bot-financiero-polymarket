import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

import btc_reference as btc
from live_paper import Agent, snapshot
import service_status
import yahoo_predictor as yahoo


class ReferenceTests(unittest.TestCase):
    def test_public_reference_has_exact_window_and_no_authentication(self):
        for price in (59960.125,None,False,-1,float("nan")):
            response=Mock()
            response.__enter__=Mock(return_value=response)
            response.__exit__=Mock(return_value=False)
            with patch("btc_reference.urlopen",return_value=response) as fetch, \
                 patch("btc_reference.json.load",return_value={"slug":"btc-updown-5m-3000","eventMetadata":{"priceToBeat":price}}):
                if price == 59960.125:
                    self.assertEqual(btc.target(3000),price)
                else:
                    with self.assertRaises(ValueError): btc.target(3000)
                request=fetch.call_args.args[0]
                self.assertEqual(request.full_url,btc.GAMMA_SOURCE+"btc-updown-5m-3000")
                self.assertNotIn("Authorization",request.headers)

    def test_reference_is_rechecked_and_errors_never_invent_a_price(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"paper.sqlite"
            agent=Agent(path)
            try:
                stop=Mock()
                stop.is_set.side_effect=[False,False,True]
                with patch("btc_reference.time.time",return_value=3005), \
                     patch("btc_reference.web_twap_target",side_effect=[ValueError("no price"),59960.]) as get, \
                     patch("btc_reference.target") as gamma:
                    btc.collect(path,stop)
                gamma.assert_not_called()
                self.assertEqual(get.call_count,2)
                self.assertEqual(snapshot(path,3000)["btc"]["target"]["price"],59960.)
                stop.is_set.side_effect=[False,True]
                with agent.db:
                    agent.db.execute("INSERT INTO btc_targets VALUES(2700,2750,60001,?)",(btc.GAMMA_SOURCE,))
                with patch("btc_reference.time.time",return_value=3016),patch("btc_reference.target",return_value=59962.) as get:
                    btc.collect(path,stop)
                    self.assertEqual(get.call_count,1)
                self.assertEqual(snapshot(path,3000)["btc"]["target"]["price"],59962.)
                self.assertIsNone(snapshot(path,3300)["btc"]["target"])
            finally: agent.ledger.close()

    def test_web_target_requests_exact_market_with_twap_flags(self):
        from urllib.parse import parse_qs, urlsplit
        response = MagicMock()
        with patch("btc_reference.urlopen",return_value=response) as fetch, \
             patch("btc_reference.json.load",return_value={"openPrice":59001.25,"closePrice":None,"incomplete":True}):
            self.assertEqual(btc.web_twap_target(3000),59001.25)
        request = fetch.call_args.args[0]
        self.assertNotIn("Authorization",request.headers)
        self.assertEqual(parse_qs(urlsplit(request.full_url).query),{
            "symbol":["BTC"],"variant":["fiveminute"],
            "eventStartTime":["1970-01-01T00:50:00Z"],"endDate":["1970-01-01T00:55:00Z"],
            "twapEnabled":["true"],"twapLookbackSeconds":["60"]})
        for price in (None,True,0,float("inf")):
            with patch("btc_reference.urlopen",return_value=response), \
                 patch("btc_reference.json.load",return_value={"openPrice":price}):
                with self.assertRaises(ValueError):
                    btc.web_twap_target(3000)

    def test_web_target_is_visible_before_gamma_and_persists_through_outages(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"paper.sqlite"
            agent = Agent(path)
            try:
                with patch("btc_reference.target",side_effect=ValueError("Gamma pendiente")), \
                     patch("btc_reference.web_twap_target",side_effect=[59001.25,OSError("fuera de servicio")]), \
                     patch("btc_reference.time.time",return_value=3004):
                    self.assertTrue(btc.refresh_target(agent.db,3000))
                    self.assertTrue(btc.refresh_target(agent.db,3000))
                target = snapshot(path,3000)["btc"]["target"]
                self.assertEqual(target["kind"],"web_twap")
                self.assertEqual(target["source"],btc.WEB_TWAP_SOURCE)
                self.assertEqual(target["price"],59001.25)
                with patch("btc_reference.target",return_value=59001.5):
                    self.assertTrue(btc.refresh_target(agent.db,3000))
                confirmed = snapshot(path,3000)["btc"]["target"]
                self.assertEqual(confirmed["kind"],"confirmed")
                self.assertEqual(confirmed["price"],59001.5)
            finally:
                agent.ledger.close()

    def test_twap_rejects_wrong_source_symbol_window_and_stale_prices(self):
        base={"v":1,"channel":btc.TOPIC,"payload":{
            "symbol":"btcusd","source":"chainlink","window_seconds":60,"timestamp":3001000,
            "value":60000.125,"full_accuracy_value":"60000.125"}}
        points=btc.twap_points(base,3005)
        self.assertEqual(points[0][:4],(3001,3005,60000.125,btc.QUOTE_SOURCE))
        self.assertEqual(points[0][4],"60000.125")
        for changes in ({"symbol":"ethusd"},{"source":"pyth"},{"window_seconds":30},{"value":1},
                        {"timestamp":2700000},{"timestamp":3010000},
                        {"full_accuracy_value":"NaN"},{"full_accuracy_value":"1e999"}):
            self.assertEqual(btc.twap_points({**base,"payload":{**base["payload"],**changes}},3005),[])
        self.assertEqual(btc.twap_points({**base,"channel":"price.crypto"},3005),[])
        self.assertEqual(btc.twap_points({**base,"channel":"Yahoo"},3005),[])

    def test_snapshot_is_ordered_deduplicated_and_never_mixed_with_yahoo(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"paper.sqlite"
            agent=Agent(path)
            try:
                message={"v":1,"channel":btc.TOPIC,"snapshot":True,"payload":{
                    "symbol":"btcusd","source":"chainlink","window_seconds":60,"data":[
                        {"timestamp":3002000,"value":60002},
                        {"timestamp":3001000,"value":60001}]}}
                with agent.db:
                    agent.db.execute("INSERT INTO btc_quotes VALUES(3003,3004,123,'Yahoo Finance BTC-USD')")
                self.assertEqual(btc.store_twap(agent.db,message,3005),3002)
                btc.store_twap(agent.db,message,3006)
                data=snapshot(path,3000)["btc"]["quotes"]
                self.assertEqual([r["price"] for r in data],[60001,60002])
                self.assertTrue(all(r["source"]==btc.QUOTE_SOURCE for r in data))
                self.assertTrue(all(r["seen"]==3005 for r in data))
            finally: agent.ledger.close()

    def test_stream_recovers_after_disconnect_and_stops_without_yahoo_fallback(self):
        from threading import Event
        import websocket
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"paper.sqlite"
            agent=Agent(path)
            stop=Event()
            conn=Mock(connected=True)
            frames = iter([
                {"op":"authed","rid":"btc-auth"},
                {"op":"subscribed","rid":"btc-twap","channel":btc.TOPIC},
                {"v":1,"channel":btc.TOPIC,"payload":{"symbol":"btcusd","source":"chainlink",
                    "window_seconds":60,"timestamp":3001000,"value":60000}},
            ])

            def recv():
                frame = next(frames)
                if frame.get("v") == 1:
                    stop.set()
                return json.dumps(frame)

            conn.recv.side_effect = recv
            config = dict(zip(btc.CREDENTIALS,("test-key","test-secret","test-passphrase","test-chainlink")))
            try:
                # First failure uses the retry wait, then a genuine accepted message.
                with patch("websocket.create_connection",side_effect=[websocket.WebSocketException(),conn]) as connect, \
                     patch("btc_reference.time.time",return_value=3002), \
                     patch.object(stop,"wait",return_value=False) as wait:
                    btc.stream(path,stop,config)
                self.assertEqual(connect.call_count,2)
                wait.assert_called_once_with(1)
                self.assertNotIn("header",connect.call_args.kwargs)
                self.assertEqual(connect.call_args.args,(btc.STREAM,))
                auth, subscription = [json.loads(call.args[0]) for call in conn.send.call_args_list]
                self.assertEqual(auth["auth"],{"apiKey":"test-key","secret":"test-secret","passphrase":"test-passphrase"})
                self.assertEqual(auth["chainlink_api_key"],"test-chainlink")
                self.assertEqual(subscription["subscriptions"],[{"channel":btc.TOPIC,
                    "filter":{"symbol":"btcusd","window_seconds":60,"provider":"chainlink"}}])
                self.assertEqual(snapshot(path,3000)["btc"]["quotes"][0]["price"],60000)
                state=snapshot(path,3000)["btc"]["feed"]
                self.assertEqual(state["state"],"stopped")
                self.assertEqual(state["last_ok"],3002)
                conn.close.assert_called_once()
            finally: agent.ledger.close()

    def test_missing_or_rejected_credentials_are_explained_without_leaking_values(self):
        from threading import Event
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"paper.sqlite"
            agent = Agent(path)
            try:
                config = dict.fromkeys(btc.CREDENTIALS,"private-fixture")
                connection = Mock(connected=True)
                connection.recv.return_value = json.dumps({"op":"error","code":"auth_invalid",
                                                           "message":"private-fixture"})
                with patch("websocket.create_connection",return_value=connection) as connect:
                    btc.stream(path,Event())
                    connect.assert_not_called()
                    self.assertEqual(snapshot(path)["btc"]["feed"]["state"],"unconfigured")
                    self.assertIn("Chainlink",snapshot(path)["btc"]["feed"]["detail"])
                    btc.stream(path,Event(),config)
                feed = snapshot(path)["btc"]["feed"]
                self.assertEqual(feed["state"],"unconfigured")
                self.assertIn("rechazó las credenciales",feed["detail"])
                self.assertNotIn("private-fixture",feed["detail"])
                connection.close.assert_called_once()
            finally:
                agent.ledger.close()

    def test_usd_forecast_uses_frozen_input_close_and_cannot_follow_new_prices(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"paper.sqlite"
            agent=Agent(path)
            try:
                start=7500
                network={"mean":[0]*28,"scale":[1]*28,"layers":[{"weights":[[0] for _ in range(28)],"bias":[1.]}]}
                weights={**network,"a":1,"b":0,"price_model":{**network,"target_scale":.001}}
                with agent.db:
                    agent.db.execute("INSERT INTO yahoo_models VALUES('test',?,?,?)",(start-100,json.dumps(weights),'{}'))
                candles=[dict(start=i*300,open=100.,high=102.,low=99.,close=101.,volume=10.) for i in range(24)]
                yahoo.store_candles(agent.db,candles,start-10)
                with patch("yahoo_predictor.time.time",return_value=start+2): yahoo.forecast(agent.db,start)
                f=snapshot(path,start)["btc"]["forecast"]
                self.assertAlmostEqual(f["price"],101.10105051683755)
                self.assertEqual(f["anchor"],101.)
                candles[-1]["close"]=100.
                yahoo.store_candles(agent.db,candles,start+20)
                with patch("yahoo_predictor.time.time",return_value=start+21): yahoo.forecast(agent.db,start)
                self.assertEqual(snapshot(path,start)["btc"]["forecast"],f)
                self.assertEqual(agent.ledger.cash,100)
            finally: agent.ledger.close()

    def test_teacher_confirmation_is_separate_from_local_status_and_resets_on_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"paper.sqlite"
            agent=Agent(path)
            try:
                service_status.record(agent.db,"supervisor","ok","Local",True)
                self.assertEqual(snapshot(path)["teacher"],[])
                with patch("service_status.time.time",return_value=3010):
                    service_status.teacher(agent.db,"supervisor","ok",True)
                with patch("service_status.time.time",return_value=3020):
                    service_status.teacher(agent.db,"supervisor","error")
                self.assertEqual(snapshot(path)["teacher"],[dict(service="supervisor",state="error",at=3020,last_ok=3010)])
                service_status.initialize(agent.db)
                self.assertEqual(snapshot(path)["teacher"],[])
            finally: agent.ledger.close()

    def test_reference_of_another_market_is_never_used(self):
        response=Mock()
        response.__enter__=Mock(return_value=response)
        response.__exit__=Mock(return_value=False)
        with patch('btc_reference.urlopen',return_value=response),patch('btc_reference.json.load',return_value={
            'slug':'btc-updown-5m-3300','eventMetadata':{'priceToBeat':60000}}):
            with self.assertRaisesRegex(ValueError,'otro intervalo'):btc.target(3000)
