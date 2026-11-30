from datetime import datetime, timezone
import json
import sqlite3
import unittest
from unittest.mock import patch

import coinbase_feed
import opening_study as study
import paper_audit
from evaluation import opening_comparison


class OpeningStudyTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE forecasts(start INTEGER PRIMARY KEY, seen REAL, x TEXT, winner TEXT, labeled REAL);
            CREATE TABLE service_status(service TEXT PRIMARY KEY,state TEXT,at REAL,detail TEXT,last_ok REAL);
            CREATE TABLE orders(market_id TEXT PRIMARY KEY, outcome TEXT);
        """)
        paper_audit.tables(self.db)
        coinbase_feed.tables(self.db)

    def test_minute_aggregation_rejects_connection_edge_gaps_and_duplicates(self):
        collector = coinbase_feed.TradeMinutes()
        def send(ts, trade_id, price, size=1):
            return collector.add(dict(type="match",product_id="BTC-USD",trade_id=trade_id,
                time=datetime.fromtimestamp(ts,timezone.utc).isoformat(),price=price,size=size),ts+.1)
        self.assertIsNone(send(2999,1,100))
        self.assertIsNone(send(3001,2,101))
        self.assertIsNone(send(3002,2,800))
        self.assertIsNone(send(3003,3,105,.5))
        self.assertEqual(send(3060,4,102),(3000,3060.1,105,101,1.5,2))
        self.assertIsNone(send(3070,6,103))
        self.assertIsNone(send(3120,7,104))
        self.assertEqual(send(3180,8,99),(3120,3180.1,104,104,1,1))

    def test_features_respect_receipt_cutoff_and_never_fill_missing_minutes(self):
        start = 3600
        self.db.executemany("INSERT INTO btc_spot_quotes VALUES(?,?,?,?)",[
            (3478,3478.9,3479,100),(3479,3479.1,3601,900),(3299,3299.2,3300,99)])
        self.db.executemany("INSERT INTO btc_trade_minutes VALUES(?,?,?,?,?,?)",[
            (start-60*i,start-60*i+61,106,100,10 if i==2 else 5,100) for i in range(1,8)])
        snapshot = study.indicators(self.db,start,(3599.5,3599.6,105))
        self.assertEqual(snapshot["bars_through"],3540)
        self.assertEqual(snapshot["values"],dict(return_2m_bps=500,return_5m_bps=606.061,
                                                range_5m_bps=571.429,relative_volume_1m=2))
        self.db.execute("DELETE FROM btc_trade_minutes WHERE minute=3420")
        values = study.indicators(self.db,start,(3599.5,3599.6,105))["values"]
        self.assertIsNone(values["relative_volume_1m"])
        self.assertIsNone(values["range_5m_bps"])
        self.assertTrue(all(v is None for v in study.indicators(self.db,start,(3599.5,3601,105))["values"].values()))

    def seed(self,index,winner,*,version="plan/ampliada",model="qwen",label=None):
        start = index*300
        self.db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?)",
                        (start,start-1,json.dumps([.51,.02,0,0,0]),winner,label or start+310))
        self.db.execute("""INSERT INTO brain_decisions(start,ready,action,model,p_up,response_valid,
            requested_at,entry_window_seconds,prompt_version) VALUES(?,?,'Up',?,.57,1,?,30,?)""",
            (start,start+12,model,start+5,version))

    def test_prior_and_calibration_use_only_known_results_and_full_executable_cost(self):
        now = 9000
        for i in range(20):
            self.seed(i,"Up" if i<15 else "Down",version="plan/ampliada/memoria-v1")
        self.seed(20,"Down",label=now+30)
        self.seed(21,"Down",version="plan/base")
        self.seed(22,"Down",model="otro")
        for i in range(11):
            start = i*300
            self.db.execute("INSERT INTO orders VALUES(?,'Up')",(f"btc-updown-5m-{start}",))
            decision = "compraría" if i<6 else "omitiría"
            with patch("paper_audit.time.time",return_value=start+10 if i<10 else now+15):
                paper_audit.append(self.db,start,"paper_proposal",dict(
                    value_shadow=dict(policy="valor-calibrado-v1",decision=decision)))
        prior = study.prior_advice(self.db,now,.51,.02,.03)
        self.assertEqual(prior["sample"],22)
        self.assertEqual(prior["signal"],"Up")
        self.assertIn("orientativa",study.describe_advice(prior)["hecho"])
        self.assertEqual(prior["filter_history"],dict(approved=6,approved_correct=6,skipped=4,skipped_correct=4))
        fill = {"shares":"5","total_cost":"3.55"}
        result = study.value_filter(self.db,now,"qwen","plan/ampliada",.57,"Up",fill,".03")
        self.assertEqual((result["sample"],result["cost_per_share"],result["decision"]),(20,"0.71","omitiría"))
        result = study.value_filter(self.db,now,"qwen","plan/ampliada",.57,"Up",{**fill,"total_cost":"3.40"},".03")
        self.assertEqual(result["decision"],"compraría")
        other = study.value_filter(self.db,now,"qwen","plan/base",.57,"Up",fill,".03")
        self.assertEqual(other["decision"],"sin_muestra")

    def test_pair_assignment_and_shadow_hold_ignore_real_early_sales(self):
        for start in range(0,28800,600):
            self.assertEqual({study.arm(start),study.arm(start+300)},{"base","ampliada"})
        signals = {"values":dict.fromkeys(study.SIGNALS,1)}
        opening = {3000:dict(arm="base",signals=signals),3300:dict(arm="ampliada",signals=signals)}
        records = [dict(start=start,model="Q",on_time=True,in_extra_time=False,official_side=winner,labeled=start+310)
                   for start,winner in ((3000,"Up"),(3300,"Down"))]
        scored = [dict(start=start,p=.6,y=y,market=.5,prior=.5,action="Up",book_volatility=.001)
                  for start,y in ((3000,1),(3300,0))]
        proposals = {3000:dict(now=3012,value_shadow=dict(decision="compraría")),
                     3300:dict(now=3320,value_shadow=dict(decision="omitiría"))}
        orders = [dict(market_id=f"btc-updown-5m-{start}",outcome="Up",shares="5",cost="3",end=start+300,
                       settled_at=start+40,pnl="-1") for start in opening]
        result = opening_comparison(opening,records,scored,proposals,orders)
        self.assertEqual([g["paired"]["n"] for g in result["prompts"]],[1,1])
        self.assertEqual(result["shadow"]["matched"]["net"],-1)
        self.assertEqual(result["shadow"]["filtered"]["net"],2)
        self.assertEqual(result["by_entry"]["de_15_a_30"]["filtered"]["orders"],0)
