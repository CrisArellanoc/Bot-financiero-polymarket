import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from remote_paper import RemoteAgent, opening_messages, opening_spot_changes
from live_paper import manual_paper_exit, record_contract_quote, snapshot
from polymarket_public import DataError
from paper_exit import training_rows
from remote_models import RemoteModelTimeout
import paper_audit as audit
import btc_reference as btc

class RemotePaperTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'paper.sqlite'
  self.brain=Mock(name='brain');self.brain.name='Profesor';self.brain.decide.return_value=dict(action='Up',p_up=.8,reason='E0 y E1 sustentan Up',refs=['E0','E1'])
  self.agent=RemoteAgent(self.path,self.brain);self.db=self.agent.db
  self.addCleanup(self.temp.cleanup);self.addCleanup(self.agent.ledger.close)
  with self.db:
   self.db.executemany('INSERT INTO ticks VALUES(?,?,?,?,?,?,?)',[(3000,t,t-1,.48,.50,3,2) for t in (2980,2996)])
   self.db.execute("INSERT INTO btc_targets VALUES(3000,3001,60000,?)",(btc.GAMMA_SOURCE,))
   self.db.execute("INSERT INTO btc_spot_quotes VALUES(2999,2999,3000,60001)")
  self.book=dict(min_order_size='5',asks=[dict(price='.50',size='50')]);self.raw=dict(orderMinSize=5,feesEnabled=False)
  self.view=dict(active=True,closed=False,accepting_orders=True)
 def decide(self):
  with patch('live_paper.time.time',return_value=3002),patch('live_paper.market_for',return_value=({},self.view,self.raw)),patch('live_paper.orderbook',return_value=(self.book,{'best_bid':.49,'best_ask':.50},3002,3001)),patch('live_paper.ml.fit_candidate',side_effect=AssertionError('Local training')),patch('yahoo_predictor.forecast',side_effect=AssertionError('Local prediction')):
   self.agent.decide(3000);self.agent.decide(3000);self.agent.train(3000)
 def test_remote_fill_exact_three_percent_and_audit_settlement(self):
  self.decide();self.brain.decide.assert_called_once()
  data=snapshot(self.path,3000)
  self.assertEqual(data['portfolio']['next_stake'],3)
  self.assertEqual(data['bet_attempts'][0]['status'],'filled_paper')
  self.assertEqual(data['summary']['cash'],97)
  self.assertEqual(self.db.execute('SELECT cost FROM orders').fetchone()[0],'3.00000000')
  report=audit.export(self.path,3000)
  self.assertTrue(report['chain_verified'] and report['decision_hashes_verified'] and report['receipts_verified'])
  with patch('live_paper.time.time',return_value=3400),patch('live_paper.market_for',return_value=({},None,None)),patch('live_paper.normalize_resolved',return_value={'outcome':'Up'}):self.agent.resolve(3400)
  data=snapshot(self.path,3000)
  self.assertEqual(data['portfolio']['capital_realized'],103)
  self.assertEqual(data['portfolio']['next_stake'],3.09)
  self.assertTrue(audit.export(self.path,3000)['receipts_verified'])
  with self.db:self.db.execute("UPDATE orders SET pnl='999' WHERE market_id='btc-updown-5m-3000'")
  self.assertFalse(audit.export(self.path,3000)['receipts_verified'])
 def test_opening_evidence_respects_direction_time_and_missing_history(self):
  for price in (59900,60100):
   with self.db:
    self.db.execute("DELETE FROM btc_spot_quotes")
    self.db.executemany("INSERT INTO btc_spot_quotes VALUES(?,?,?,?)",
                        [(2920,2920,2920,61000),(2984,2984,2984,60000),(2985,2985,3003,62000),(3000,3000,3000,price)])
   changes=opening_spot_changes(self.db,3000,price,3001)
   self.assertEqual(changes[15],round((price/60000-1)*10000,3))
   self.assertIsNone(changes[60])
  for mid,side in ((.635,"Up"),(.365,"Down"),(.5,"empate")):
   book,reference,trend=opening_messages(3000,[mid,.02,0,.0,0],60000,3000,60000,changes)
   self.assertIn(f"por precio: {side}.",book["hecho"])
   self.assertIn("entre fuentes +0.0000 USD",reference["hecho"])
   self.assertIn("60 s: sin muestra",trend["hecho"])
 def test_abstention_and_unreachable_api_never_place_order(self):
  for reply in ('abstain','error'):
   with self.subTest(reply=reply):
    if reply=='abstain':self.brain.decide.return_value=dict(action='abstain',p_up=None,reason='Evidencia insuficiente',refs=['E1'])
    else:self.brain.decide.side_effect=ValueError('Servidor inaccesible')
    self.decide()
    self.assertEqual(self.agent.ledger.cash,100)
    self.assertEqual(self.db.execute('SELECT count(*) FROM orders').fetchone()[0],0)
    with self.db:
     for table in ('bet_attempts','brain_decisions','forecasts','audit_events'):self.db.execute('DELETE FROM '+table)
 def test_abstention_without_probability_can_learn_its_official_outcome(self):
  self.brain.decide.return_value=dict(action="abstain",p_up=None,reason="Sin señal",refs=["E0"])
  self.decide()
  with patch("live_paper.time.time",return_value=3400),patch("live_paper.market_for",return_value=({},None,None)),patch("live_paper.normalize_resolved",return_value={"outcome":"Up"}):
   self.agent.resolve(3400)
  self.assertEqual(self.db.execute("SELECT p,winner,labeled FROM forecasts").fetchone(),(None,"Up",3400))
  self.assertEqual(self.agent.ledger.cash,100)
  self.assertEqual(snapshot(self.path)["evaluation"]["overall"]["prediction"]["classification_n"],0)

 def test_manual_exit_credits_subcent_profit_once_and_keeps_official_label(self):
  self.decide()
  result=(dict(self.book,bids=[dict(price=".5001",size="20")]),dict(best_bid=.5001,best_ask=.501),3060,3060)
  with patch('live_paper.time.time',return_value=3060),patch('live_paper.market_for',return_value=({},self.view,self.raw)),patch('live_paper.read_book',return_value=result):
   for _ in range(2):
    record_contract_quote(self.db,3000,"Up",self.raw,result,can_sell=True)
   self.assertEqual(self.agent.ledger.cash,97)
   self.assertEqual(training_rows(self.db),[])
   sale=manual_paper_exit(self.path,3000)
   self.assertEqual(float(sale["pnl"]),.0006)
   with self.assertRaisesRegex(DataError,"cerrada"):
    manual_paper_exit(self.path,3000)
  self.assertAlmostEqual(float(self.agent.ledger.cash),100.0006)
  self.brain.decide.assert_called_once()
  state=snapshot(self.path)
  self.assertEqual(len(state["portfolio"]["early_sales"]),1)
  self.assertTrue(state["bet_attempts"][0]["exit_manual"])
  self.assertTrue(state["portfolio"]["orders"][0]["exit_manual"])
  with patch('live_paper.time.time',return_value=3400),patch('live_paper.market_for',return_value=({},None,None)),patch('live_paper.normalize_resolved',return_value={'outcome':'Down'}):self.agent.resolve(3400)
  self.assertAlmostEqual(float(self.agent.ledger.cash),100.0006)
  self.assertTrue(audit.export(self.path,3000)["receipts_verified"])
  self.assertEqual(snapshot(self.path)["portfolio"]["early_sales"][0]["winner"],"Down")
  samples=training_rows(self.db)
  self.assertEqual([s["kind"] for s in samples],["exit_opportunity","early_sale"])
  self.assertEqual([s["held_won"] for s in samples],[0,0])
  self.assertEqual(samples[-1]["hold_net"],-3)
  self.assertAlmostEqual(samples[-1]["sale_net"],.0006)

 def test_positive_mark_alone_keeps_position_until_official_resolution(self):
  self.decide()
  result=(dict(self.book,bids=[dict(price=".62",size="20")]),dict(best_bid=.62,best_ask=.63),3060,3060)
  with patch("live_paper.time.time",return_value=3060):
   record_contract_quote(self.db,3000,"Up",self.raw,result,can_sell=True)
   self.assertEqual(self.agent.ledger.cash,97)
   self.assertTrue(snapshot(self.path)["portfolio"]["orders"][0]["sale_pnl"]>0)
  with patch("live_paper.time.time",return_value=3400),patch("live_paper.market_for",return_value=({},None,None)),patch("live_paper.normalize_resolved",return_value={"outcome":"Up"}):
   self.agent.resolve(3400)
  self.assertEqual(self.agent.ledger.cash,103)
  self.assertEqual(snapshot(self.path)["portfolio"]["early_sales"],[])
  samples=training_rows(self.db)
  self.assertEqual(len(samples),1)
  self.assertEqual(samples[0]["kind"],"exit_opportunity")
  self.assertEqual(samples[0]["hold_net"],3)

 def test_manual_sale_rechecks_fees_freshness_depth_and_market_status(self):
  self.decide()
  with patch("live_paper.time.time",return_value=3060),patch("live_paper.market_for") as market,patch("live_paper.read_book") as read:
   for price,size,ts,fees,message in (
       (".501","6",3060,True,"ya no deja ganancia"),
       (".50","6",3060,False,"ya no deja ganancia"),
       (".60","2",3060,False,"venta completa"),
       (".60","6",3040,False,"vencida"),
       (".60","6",3061,False,"vencida")):
    raw=dict(self.raw,feesEnabled=fees,feeSchedule=dict(exponent=1,takerOnly=True,rate=".05"))
    market.return_value=({},self.view,raw)
    read.return_value=(dict(self.book,bids=[dict(price=price,size=size)]),{},3060,ts)
    with self.assertRaisesRegex(DataError,message):
     manual_paper_exit(self.path,3000)
   market.return_value=({},dict(self.view,accepting_orders=False),self.raw)
   with self.assertRaisesRegex(DataError,"no acepta"):
    manual_paper_exit(self.path,3000)
  self.assertEqual(self.agent.ledger.cash,97)
  self.assertEqual(self.db.execute("SELECT settled_at FROM orders").fetchone(),(None,))
  self.assertEqual(snapshot(self.path)["portfolio"]["early_sales"],[])

 def test_paper_exit_http_requires_local_origin_and_rejects_repeated_click(self):
  from functools import partial
  from http.server import ThreadingHTTPServer
  from threading import Thread
  from urllib.error import HTTPError
  from urllib.request import Request,urlopen
  from live_paper import Panel
  self.decide()
  server=ThreadingHTTPServer(('127.0.0.1',0),partial(Panel,db_path=self.path))
  worker=Thread(target=server.serve_forever);worker.start()
  base=f'http://127.0.0.1:{server.server_port}'
  def request(origin,payload):
   return urlopen(Request(base+'/api/paper-exit',data=payload,
     headers={'Content-Type':'application/json','Origin':origin},method='POST'),timeout=5)
  try:
   with patch("live_paper.time.time",return_value=3060),patch("live_paper.market_for",return_value=({},self.view,self.raw)) as market,patch("live_paper.read_book",return_value=(dict(self.book,bids=[dict(price=".52",size="6")]),{},3060,3060)):
    for origin,payload,status in (('https://elsewhere.invalid',b'{"start":3000}',403),(base,b'{"start":true}',400)):
     with self.assertRaises(HTTPError) as rejected:
      request(origin,payload)
     rejected.exception.close()
     self.assertEqual(rejected.exception.code,status)
    market.assert_not_called()
    with request(base,b'{"start":3000}') as response:
     self.assertAlmostEqual(float(json.load(response)["pnl"]),.12)
    with self.assertRaises(HTTPError) as repeated:
     request(base,b'{"start":3000}')
    with repeated.exception as response:
     self.assertEqual(response.code,409)
     self.assertIn("cerrada",json.load(response)["error"])
  finally:
   server.shutdown();server.server_close();worker.join()
  self.assertAlmostEqual(float(self.agent.ledger.cash),100.12)
 def test_exploration_can_sample_a_weak_forecast_at_observed_price(self):
  self.agent.exploration=True
  self.brain.decide.return_value=dict(action="Up",p_up=.50,reason="Empate",refs=["E0"])
  self.decide()
  self.assertEqual(self.agent.ledger.cash,97)
  self.assertEqual(self.brain.decide.call_args.args[0]["modo"],"exploracion_paper")
  self.assertTrue(audit.export(self.path,3000)["receipts_verified"])

 def test_expanded_opening_advises_qwen_in_one_call_and_archives_the_filter(self):
  self.agent.exploration=True
  with patch('opening_study.arm',return_value='ampliada'):
   self.decide()
  self.brain.decide.assert_called_once()
  request=self.brain.decide.call_args.args[0]
  messages={item['ref']:item['hecho'] for item in request['mensajes']}
  self.assertIn("retorno 5 min",messages["E6"])
  self.assertIn("Calibración previa",messages["E7"])
  state=snapshot(self.path,3000)
  self.assertEqual(state['brain']['study']['arm'],'ampliada')
  self.assertEqual(state['brain']['value_shadow']['decision'],'sin_muestra')
  self.assertEqual(state['brain']['attempt']['status'],'filled_paper')
  self.assertTrue(audit.export(self.path,3000)['chain_verified'])

 def test_control_archives_the_same_features_without_sending_them(self):
  self.agent.exploration=True
  with patch('opening_study.arm',return_value='base'):
   self.decide()
  payload=self.brain.decide.call_args.args[0]
  self.assertFalse({'E6','E7'} & {item['ref'] for item in payload['mensajes']})
  self.assertEqual(snapshot(self.path,3000)['brain']['study']['arm'],'base')
 def test_quote_uses_held_side_depth_after_cost_and_expires(self):
  from live_paper import record_contract_quote
  self.decide()
  book=dict(self.book,bids=[dict(price=".49",size="2"),dict(price=".46",size="4")])
  with patch("live_paper.time.time",return_value=3050):
   record_contract_quote(self.db,3000,"Up",self.raw,(book,dict(best_bid=.49,best_ask=.51),3050,3050))
   order=snapshot(self.path,3000)["portfolio"]["orders"][0]
   self.assertAlmostEqual(order["sale_pnl"],-.18)
   self.assertEqual(order["bid"],.49)
   book["bids"].pop()
   record_contract_quote(self.db,3000,"Up",self.raw,(book,dict(best_bid=.49,best_ask=None),3050,3050))
   self.assertNotIn("sale_pnl",snapshot(self.path,3000)["portfolio"]["orders"][0])
  with patch("live_paper.time.time",return_value=3065):
   self.assertNotIn("bid",snapshot(self.path,3000)["portfolio"]["orders"][0])
 def test_minimum_can_increase_three_percent(self):
  self.raw['orderMinSize']=10
  self.decide()
  self.assertEqual(snapshot(self.path)['bet_attempts'][0]['status'],'filled_paper')
  self.assertEqual(self.agent.ledger.cash,95)
  self.assertRegex(snapshot(self.path)['bet_attempts'][0]['reason'],r'(?i)mínimo válido aplicado:? 5')
 def test_hash_chain_detects_evidence_and_event_edits(self):
  self.decide()
  with self.db:self.db.execute("UPDATE brain_decisions SET evidence='{}'")
  self.assertFalse(audit.export(self.path,3000)['decision_hashes_verified'])
  with self.db:self.db.execute("UPDATE audit_events SET payload='{}' WHERE id=1")
  self.assertFalse(audit.verify(self.db))
  self.assertFalse(audit.export(self.path,3000)['chain_verified'])
 def test_web_twap_reference_goes_into_frozen_evidence(self):
  with self.db:
   self.db.execute("UPDATE btc_targets SET source=? WHERE start=3000",(btc.WEB_TWAP_SOURCE,))
  self.decide()
  self.assertEqual(snapshot(self.path)["bet_attempts"][0]["status"],"filled_paper")
  request=self.brain.decide.call_args.args[0]
  self.assertEqual(request["price_to_beat"]["source"],btc.WEB_TWAP_SOURCE)
  self.assertEqual(request["price_to_beat"]["price"],60000)
  self.assertFalse(request["price_to_beat"]["gamma_confirmed"])

 def test_late_response_is_rejected(self):
  def slow(evidence,timeout):
   self.clock.return_value=3016
   return dict(action='Down',p_up=.1,reason='E1 indica descenso',refs=['E1'])
  self.brain.decide.side_effect=slow
  with patch('live_paper.time.time',return_value=3002) as self.clock:self.agent.decide(3000)
  self.assertEqual(snapshot(self.path)['bet_attempts'][0]['status'],'rejected')
  self.assertEqual(self.agent.ledger.cash,100)

 def test_exploration_accepts_a_valid_answer_at_second_22_and_reads_a_fresh_book(self):
  self.agent.exploration=True
  def respond(evidence,timeout):
   self.assertEqual(timeout,24)
   self.clock.return_value=3022
   return dict(action="Up",p_up=.8,reason="E0 favorece Up",refs=["E0"])
  self.brain.decide.side_effect=respond
  with patch('live_paper.time.time',return_value=3006) as self.clock, \
       patch('live_paper.market_for',return_value=({},self.view,self.raw)), \
       patch('live_paper.orderbook',return_value=(self.book,{'best_bid':.49,'best_ask':.50},3022,3021)):
   self.agent.decide(3000)
   self.agent.decide(3000)
  self.brain.decide.assert_called_once()
  state=snapshot(self.path,3000)
  self.assertEqual(state['brain']['attempt']['status'],'filled_paper')
  self.assertEqual(state['brain']['decision']['entry_window_seconds'],30)
  self.assertEqual(state['evaluation']['overall']['coverage']['valid_on_time'],0)
  self.assertEqual(state['evaluation']['overall']['coverage']['valid_in_extra_time'],1)
  report=audit.export(self.path,3000)
  self.assertTrue(report['chain_verified'] and report['decision_hashes_verified'] and report['receipts_verified'])
  request=next(e for e in report['events'] if e['kind']=='brain_request')
  self.assertEqual(request['payload']['entry_window_seconds'],30)
  self.assertIn('/entrada30s',request['payload']['prompt_version'])

 def test_exploration_rejects_a_late_request_or_a_book_read_past_the_deadline(self):
  self.agent.exploration=True
  with patch('live_paper.time.time',return_value=3016):
   self.agent.decide(3000)
  self.brain.decide.assert_not_called()
  self.assertEqual(self.db.execute('SELECT status FROM bet_attempts').fetchone(),('rejected',))
  with self.db:
   for table in ('bet_attempts','forecasts','audit_events'):self.db.execute('DELETE FROM '+table)
  def late_book(*unused):
   self.clock.return_value=3031
   return self.book,{'best_bid':.49,'best_ask':.50},3031,3030
  with patch('live_paper.time.time',return_value=3006) as self.clock, \
       patch('live_paper.market_for',return_value=({},self.view,self.raw)), \
       patch('live_paper.orderbook',side_effect=late_book):
   self.agent.decide(3000)
  self.assertEqual(self.db.execute('SELECT count(*) FROM orders').fetchone()[0],0)
  status,reason=self.db.execute('SELECT status,reason FROM bet_attempts').fetchone()
  self.assertEqual(status,'rejected')
  self.assertIn('ventana de entrada',reason)

 def test_timeout_closes_the_attempt_and_keeps_its_real_timestamp(self):
  def time_out(evidence,timeout):
   self.assertEqual(timeout,13)
   self.clock.return_value=3015
   raise RemoteModelTimeout("La API de inferencia agotó el plazo de 13.00 s")
  self.brain.decide.side_effect=time_out
  with patch('live_paper.time.time',return_value=3002) as self.clock:
   self.agent.decide(3000)
   self.agent.decide(3000)
   state=snapshot(self.path,3000)
  self.brain.decide.assert_called_once()
  decision=state['brain']['decision']
  self.assertEqual((decision['status'],decision['requested_at'],decision['completed_at']),('timeout',3002,3015))
  self.assertIsNone(decision['ready'])
  self.assertIsNone(decision['action'])
  self.assertEqual(state['brain']['attempt']['status'],'rejected')
  self.assertIn('plazo',state['brain']['attempt']['reason'])
  self.assertEqual(state['summary']['orders'],0)
  self.assertTrue(any(event['message']=='Se agotó el tiempo del LLM' for event in state['trace']))
  self.assertTrue(audit.export(self.path,3000)['receipts_verified'])
 def test_unpublished_target_waits_then_rejects(self):
  with self.db:self.db.execute('DELETE FROM btc_targets')
  with patch('live_paper.time.time',return_value=3002):self.agent.decide(3000)
  self.assertEqual(self.db.execute('SELECT count(*) FROM bet_attempts').fetchone()[0],0)
  with patch('live_paper.time.time',return_value=3013):self.agent.decide(3000)
  self.assertEqual(snapshot(self.path)['bet_attempts'][0]['status'],'rejected')

 def test_crash_recovery_does_not_repeat_remote_decision_or_purchase(self):
  self.decide()
  with self.db:self.db.execute("UPDATE bet_attempts SET status='pending'")
  self.agent.ledger.close()
  self.agent=RemoteAgent(self.path,self.brain);self.db=self.agent.db
  # The original cleanup closes the previous connection; register the reopened one.
  self.addCleanup(self.agent.ledger.close)
  self.agent.decide(3000)
  self.brain.decide.assert_called_once()
  self.assertEqual(self.agent.ledger.cash,97)
  self.assertEqual(snapshot(self.path)['bet_attempts'][0]['status'],'filled_paper')

 def test_audit_endpoint_returns_receipt_json(self):
  from functools import partial
  from http.server import ThreadingHTTPServer
  from threading import Thread
  from urllib.request import urlopen
  from live_paper import Panel
  self.decide()
  server=ThreadingHTTPServer(('127.0.0.1',0),partial(Panel,db_path=self.path))
  worker=Thread(target=server.serve_forever);worker.start()
  try:
   with urlopen(f'http://127.0.0.1:{server.server_port}/api/audit?start=3000') as response:
    data=json.load(response)
   self.assertTrue(data['chain_verified'] and data['receipts_verified'])
   self.assertEqual(data['orders'][0]['cost'],'3.00000000')
   self.assertEqual(data['mode'],'paper')
   from urllib.request import Request
   from urllib.error import HTTPError
   base=f'http://127.0.0.1:{server.server_port}'
   for enabled in (False,True):
    request=Request(base+'/api/controls',data=json.dumps(dict(daily_loss_enabled=enabled)).encode(),
                    headers={'Content-Type':'application/json','Origin':base},method='POST')
    with urlopen(request) as response:self.assertEqual(response.status,204)
    self.assertEqual(snapshot(self.path)['portfolio']['daily_loss_enabled'],enabled)
   with self.assertRaises(HTTPError) as caught:
    urlopen(Request(base+'/api/controls',data=b'{"daily_loss_enabled":false}',
                    headers={'Content-Type':'application/json','Origin':'https://external.invalid'},method='POST'))
   self.assertEqual(caught.exception.code,403)
   self.assertTrue(audit.export(self.path)['chain_verified'])
  finally:server.shutdown();server.server_close();worker.join()

 def test_reference_correction_during_llm_call_rejects_without_rewriting_evidence(self):
  def changed(evidence,timeout):
   with self.db:self.db.execute('UPDATE btc_targets SET price=60002 WHERE start=3000')
   return dict(action='Up',p_up=.8,reason='E1 sustenta Up',refs=['E1'])
  self.brain.decide.side_effect=changed
  self.decide()
  data=snapshot(self.path)
  self.assertEqual(data['bet_attempts'][0]['status'],'rejected')
  self.assertEqual(self.agent.ledger.cash,100)
  record=audit.export(self.path,3000)['decisions'][0]
  self.assertEqual(record['evidence']['price_to_beat']['price'],60000)
  self.assertIn('Coinbase',record['evidence']['btc_spot']['source'])
  self.assertEqual(record['evidence']['btc_spot']['price'],60001)
  self.assertTrue(record['prompt_version'].startswith('llm-paper-v4:'))
  self.assertEqual(record['completed_at']-record['requested_at'],0)
