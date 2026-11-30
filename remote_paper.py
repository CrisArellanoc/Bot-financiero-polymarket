"""Decisión remota a la apertura y ejecución exclusivamente simulada."""
from dataclasses import replace
import json
import time

import live_paper as live
import paper_audit as audit
from paper_stake import capital_and_stake, size_for_budget
from autonomy import number
import opening_memory
import opening_study
import service_status
import btc_reference
import coinbase_feed
from remote_brain import PROMPT_VERSION, exploration_version, PROBABILITY_VERSION
from remote_models import RemoteModelError, RemoteModelTimeout


def spot_changes(history, timestamp, price):
    """Cambios del spot de Coinbase en puntos básicos, anclados a la última muestra de apertura."""
    history = sorted(history,reverse=True)
    changes = {}
    for seconds in (15,60):
        cutoff = timestamp-seconds
        previous = next((value for ts,value in history if cutoff-3 <= ts <= cutoff),None)
        changes[seconds] = round((price/previous-1)*10000,3) if previous and previous>0 else None
    return changes


def opening_spot_changes(db, timestamp, price, as_of):
    history = db.execute("""SELECT ts,price FROM btc_spot_quotes
        WHERE second BETWEEN ? AND ? AND ts<=? AND seen<=?""",(int(timestamp)-63,int(timestamp),timestamp,as_of))
    return spot_changes(history,timestamp,price)


def opening_messages(start,x,target_price,quote_ts,quote_price,changes):
    mid_up,spread,imbalance,momentum,_ = x
    if mid_up == .5:
        favored = "empate"
    else:
        favored = "Up" if mid_up > .5 else "Down"
    change_text = ", ".join(f"{seconds} s: {value:+.3f} pb" if value is not None
                            else f"{seconds} s: sin muestra" for seconds,value in changes.items())
    book = (f"Antes de abrir, mid Up {mid_up:.3f}; complemento implícito Down {1-mid_up:.3f}. "
            f"Lado favorecido por precio: {favored}. Spread Up {spread:.3f}; cambio del mid Up "
            f"{momentum:+.3f}; desequilibrio de tamaño (bid-ask)/(bid+ask) del contrato Up {imbalance:+.3f}.")
    reference = (f"Coinbase BTC/USD spot a la apertura: {quote_price} USD. Referencia del contrato en Polymarket: {target_price} USD. "
                 f"Diferencia orientativa entre fuentes {quote_price-target_price:+.4f} USD, muestra de hace {start-quote_ts:.1f} s.")
    trend = f"Variaciones del spot BTC/USD de Coinbase hasta la última muestra de apertura: {change_text}. 1 pb equivale a 0.01 %."
    return dict(ref="E0",hecho=book),dict(ref="E1",hecho=reference),dict(ref="E4",hecho=trend)


class RemoteAgent(live.Agent):
    def __init__(self,path,brain=None,exploration=False):
        super().__init__(path)
        self.exploration = exploration
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS paper_mode(id INTEGER PRIMARY KEY, exploration INTEGER NOT NULL)")
            if exploration and not self.db.execute("SELECT 1 FROM paper_mode").fetchone() and self.db.execute("SELECT 1 FROM bet_attempts LIMIT 1").fetchone():
                raise ValueError("La cartera ya contiene intentos de la estrategia habitual")
            self.db.execute("INSERT OR IGNORE INTO paper_mode VALUES(1,?)",(int(exploration),))
            if self.db.execute("SELECT exploration FROM paper_mode WHERE id=1").fetchone()[0] != exploration:
                raise ValueError("La cartera pertenece a otro modo de simulación")
        self.brain = brain
        self.next_model_discovery = 0
        self.status("waiting" if brain else "unconfigured",
                    "Esperando apertura" if brain else "Configura la API del profesor")
        # Un reinicio no repite una consulta ni una compra pendiente.
        for start, in self.db.execute("SELECT start FROM bet_attempts WHERE status='pending'").fetchall():
            order = self.db.execute("SELECT cost FROM orders WHERE market_id=?",(live.slug(start),)).fetchone()
            with self.db:
                if not order:
                    self.db.execute("UPDATE brain_decisions SET status='error',response_valid=0,detail='Consulta interrumpida por reinicio; duración desconocida' WHERE start=? AND status='pending'",(start,))
                    audit.append(self.db,start,"brain_interrupted",dict(reason="Reinicio sin respuesta; no se inventa tiempo de finalización"))
            self.finish(start,"filled_paper" if order else "rejected",
                        "Recibo recuperado tras reiniciar" if order else "Consulta interrumpida por reinicio; no se repite",
                        actual_cost=order[0] if order else None)

    def status(self,state,detail):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO brain_status VALUES(1,?,?,?,?)",
                            (time.time(),state,detail,self.brain.name if self.brain else "LLM sin configurar"))

    @property
    def entry_window_seconds(self):
        return live.EXPLORATION_ENTRY_SECONDS if self.exploration else live.LIMITS.entry_deadline_seconds

    def finish(self,start,status,reason,actual_cost=None,outcome=None):
        with self.db:
            hashed = audit.append(self.db,start,"bet_receipt",dict(status=status,reason=reason,
                                   actual_cost=actual_cost,outcome=outcome))
            self.db.execute("""UPDATE bet_attempts SET at=?,status=?,reason=?,actual_cost=?,
                outcome=coalesce(?,outcome),audit_hash=? WHERE start=?""",
                            (time.time(),status,reason,actual_cost,outcome,hashed,start))
            self.db.execute("UPDATE forecasts SET decision=? WHERE start=?",(reason,start))
            self.emit(start,"Riesgo","Cartera",reason,estado=status,costo=actual_cost,lado=outcome,recibo=hashed)

    def decide(self,start):
        if self.db.execute("SELECT 1 FROM bet_attempts WHERE start=?",(start,)).fetchone():
            return
        now = time.time()
        request_deadline = start+live.LIMITS.entry_deadline_seconds
        deadline = start+self.entry_window_seconds
        target_wait_until = request_deadline if self.exploration else request_deadline-3
        if start <= now < target_wait_until and self.brain:
            # La referencia se publica al abrir. Esperar su llegada evita rechazar
            # por una carrera entre el hilo de datos y el corte de apertura.
            target_ready = self.db.execute("SELECT 1 FROM btc_targets WHERE start=? AND seen<=? AND source IN (?,?,?,?)",(start,now,*btc_reference.TARGET_SOURCES)).fetchone()
            if not target_ready:
                self.status("waiting","Esperando el precio a superar oficial dentro de la ventana de apertura")
                return
        capital,stake = capital_and_stake(self.db)
        with self.db:
            self.db.execute("""INSERT INTO bet_attempts(start,at,status,reason,capital,stake,model)
                VALUES(?,?,'pending','Preparando evidencia de apertura',?,?,?)""",
                            (start,now,str(capital),str(stake),self.brain.name if self.brain else "Sin configurar"))
        try:
            if not start <= now <= request_deadline:
                raise ValueError("Apertura perdida; la consulta debe iniciarse en los primeros 15 segundos")
            if self.db.execute("SELECT 1 FROM forecasts WHERE start=?",(start,)).fetchone():
                raise ValueError("El intervalo ya fue procesado; no se sustituye su decisión")
            if not self.brain:
                raise ValueError("API del profesor no configurada; se abstiene sin usar modelos locales")
            ticks = self.db.execute("SELECT seen,ts,bid,ask,bid_size,ask_size FROM ticks WHERE start=?",(start,)).fetchall()
            x,available = live.ml.features(ticks,start)  # Indicadores deterministas; ninguna red local.
            target = self.db.execute("SELECT seen,price,source FROM btc_targets WHERE start=? AND seen<=? AND source IN (?,?,?,?)",(start,now,*btc_reference.TARGET_SOURCES)).fetchone()
            if target is None:
                raise ValueError("Polymarket aún no entregó una referencia válida para la apertura")
            quote = self.db.execute("""SELECT ts,seen,price FROM btc_spot_quotes
                WHERE second BETWEEN ? AND ? AND ts<=? AND seen<=? ORDER BY second DESC LIMIT 1""",
                (start-coinbase_feed.MAX_AGE,start,start,now)).fetchone()
            if quote is None or start-quote[0] > coinbase_feed.MAX_AGE:
                raise ValueError("Falta una cotización reciente de Coinbase para la apertura")
            history = [dict(start=t,winner=w) for t,w in self.db.execute("""
                SELECT start,winner FROM forecasts WHERE start+300<=labeled AND labeled<=?
                AND winner IN ('Up','Down') ORDER BY start DESC LIMIT 8""",(start,))]
            changes = opening_spot_changes(self.db,quote[0],quote[2],now)
            book_msg,reference_msg,trend_msg = opening_messages(start,x,target[1],quote[0],quote[2],changes)
            version = exploration_version(start) if self.exploration else PROMPT_VERSION
            evidence = dict(mercado=live.slug(start),start=start,end=start+300,as_of=now,modo="exploracion_paper" if self.exploration else "paper",prompt_version=version,
                            opening_features=dict(zip(live.ml.FEATURES,x)),inputs_available_at=available,
                            price_to_beat=dict(price=target[1],received=target[0],source=target[2],reference_ts=start,
                                               gamma_confirmed=target[2]==btc_reference.GAMMA_SOURCE),
                            btc_spot=dict(timestamp=quote[0],received=quote[1],price=quote[2],source=coinbase_feed.SOURCE),
                            cartera=dict(capital=str(capital),stake=str(stake),stake_fraction="0.03"),
                            resultados_oficiales_previos=history,
                            spot_change_bps=changes,
                            mensajes=[book_msg,reference_msg,
                                      dict(ref="E2",hecho=f"Capital contable {capital} USD; presupuesto incluido costos {stake} USD."),
                                      dict(ref="E3",hecho=f"Historial disponible: {len(history)} resultados oficiales previos."),
                                      trend_msg])
            if version == PROBABILITY_VERSION:
                evidence["forecast_method"] = "probability_first"
            study = None
            if self.exploration:
                evidence["prompt_version"] += f"/comparacion-v2/entrada{self.entry_window_seconds}s"
                variant = opening_study.arm(start)
                evidence["prompt_version"] += f"/{opening_study.EXPERIMENT}-{variant}"
                signals = opening_study.indicators(self.db,start,quote)
                advice = opening_study.prior_advice(self.db,start,x[0],x[1],live.LIMITS.minimum_net_edge)
                study = dict(experiment=opening_study.EXPERIMENT,arm=variant,signals=signals,book_prior=advice,
                             format=version)
                if variant == "ampliada":
                    evidence["mensajes"].extend((opening_study.describe(signals),opening_study.describe_advice(advice)))
            version_prefix = evidence["prompt_version"]
            version = opening_memory.add_context(self.db,start,x,evidence,paired=self.exploration)
            if study is not None:
                study["memory"] = version.removeprefix(version_prefix)
            hashed = audit.digest(evidence)
            requested_at=time.time()
            if requested_at > request_deadline:
                raise ValueError("Los datos se prepararon después del plazo de 15 segundos para consultar al LLM")
            with self.db:
                self.db.execute("INSERT INTO forecasts(start,x,seen,version,eligible) VALUES(?,?,?,'LLM pendiente',0)",
                                (start,live.dump(x),available))
                self.db.execute("""INSERT INTO brain_decisions(start,ready,action,model,status,detail,evidence,evidence_hash)
                    VALUES(?,NULL,NULL,?,'pending','Consultando API',?,?)""",
                                (start,self.brain.name,audit.canonical(evidence),hashed))
                self.db.execute("UPDATE bet_attempts SET evidence_hash=?,reason='Consultando API del profesor' WHERE start=?",
                                (hashed,start))
                self.db.execute("UPDATE brain_decisions SET requested_at=?,prompt_version=?,entry_window_seconds=? WHERE start=?",
                                (requested_at,version,self.entry_window_seconds,start))
                audit.append(self.db,start,"brain_request",dict(evidence=evidence,evidence_hash=hashed,
                             requested_at=requested_at,prompt_version=version,entry_window_seconds=self.entry_window_seconds))
                if study is not None:
                    audit.append(self.db,start,"opening_study",study)
                self.emit(start,"Libro","LLM","Evidencia de apertura enviada al servidor",evidence_hash=hashed,datos=evidence)
            self.status("busy","LLM remoto analizando la apertura")
            service_status.teacher(self.db,"brain","busy")
            if time.time()>request_deadline:
                raise ValueError("Se cerró el plazo de 15 segundos para enviar la consulta de apertura")
            remaining = deadline-time.time()
            if remaining <= 0:
                raise RemoteModelTimeout("Se agotó el plazo de decisión remota")
            answer = self.brain.decide(evidence,timeout=remaining)
            ready = time.time()
            response_hash = audit.digest(answer)
            with self.db:
                self.db.execute("""UPDATE brain_decisions SET ready=?,p_up=?,action=?,rationale=?,model=?,status='ok',
                    detail='Respuesta remota válida; puntuación no calibrada',response=?,decision_hash=? WHERE start=?""",
                                (ready,answer["p_up"],answer["action"],answer["reason"],self.brain.name,
                                 audit.canonical(answer),response_hash,start))
                self.db.execute("UPDATE bet_attempts SET model=?,decision_hash=? WHERE start=?",
                                (self.brain.name,response_hash,start))
                self.db.execute("UPDATE brain_decisions SET completed_at=?,response_valid=1 WHERE start=?",(ready,start))
                self.db.execute("UPDATE forecasts SET p=?,version=?,eligible=? WHERE start=?",
                                (answer["p_up"],"LLM · "+self.brain.name,int(answer["action"]!="abstain"),start))
                audit.append(self.db,start,"brain_response",dict(response=answer,decision_hash=response_hash,model=self.brain.name,
                             completed_at=ready,response_valid=True))
                self.emit(start,"LLM","Riesgo","Decisión remota recibida",accion=answer["action"],p_up=answer["p_up"],
                          justificacion=answer["reason"],refs=answer["refs"],decision_hash=response_hash)
            service_status.teacher(self.db,"brain","ok",True)
            self.status("ok","Respuesta del LLM recibida; se validan límites de simulación")
            if ready > deadline:
                raise ValueError(f"Respuesta del LLM después de los {self.entry_window_seconds} s permitidos para la entrada")
            if answer["action"] == "abstain":
                self.finish(start,"abstained","Abstención del LLM: "+answer["reason"])
                return
            side = answer["action"]
            current_target=self.db.execute("SELECT price FROM btc_targets WHERE start=? AND source IN (?,?,?,?)",
                (start,*btc_reference.TARGET_SOURCES)).fetchone()
            if current_target is None or abs(number(current_target[0])-number(target[1]))>number("0.000001"):
                raise ValueError("El precio a superar se corrigió durante la consulta; se rechaza para no apostar con una referencia anterior")
            probability = number(answer["p_up"]) if side == "Up" else 1-number(answer["p_up"])
            _,view,raw = live.market_for(start)
            live.must_be_open(view)
            book,top,_,ts = live.orderbook(view,side)
            # Recalcular después de la consulta: liquidaciones anteriores pueden haber cambiado el capital.
            capital,stake = capital_and_stake(self.db)
            limit = probability-number(live.LIMITS.minimum_net_edge)
            if self.exploration:
                limit = number(top['best_ask'])  # Únicamente liquidez al mejor precio observado.
            fill = size_for_budget(raw,book,limit,stake,allow_minimum=True)
            requested_stake = stake
            stake = number(fill['stake_budget'])
            value_shadow = opening_study.value_filter(
                self.db,start,self.brain.name,version_prefix,answer["p_up"],side,fill,live.LIMITS.minimum_net_edge
            ) if study is not None else None
            proposal = dict(now=time.time(),start=start,end=start+300,book_time=ts,inputs_available_at=available,
                shares=fill["shares"],p_win=str(probability),max_price=str(limit),total_costs_extra=fill["fees"],
                min_order_size=str(max(number(book["min_order_size"]),number(raw["orderMinSize"]))),
                model_version="LLM · "+self.brain.name,market_id=live.slug(start),outcome=side,
                best_bid=top["best_bid"],asks=[[v["price"],v["size"]] for v in book["asks"]],
                model_approved=True,costs_verified=True,rules_verified=True,market_open=True,
                entry_window_seconds=self.entry_window_seconds,
                stake_fraction="0.03",stake_budget=str(stake),capital_basis=str(capital),
                stake_policy="three_percent_or_minimum",fee_market={key:raw.get(key) for key in ("feesEnabled","feeSchedule","orderMinSize")})
            if value_shadow is not None:
                proposal["value_shadow"] = value_shadow
            with self.db:
                self.db.execute("UPDATE bet_attempts SET capital=?,stake=?,outcome=? WHERE start=?",
                                (str(capital),str(stake),side,start))
                audit.append(self.db,start,"paper_proposal",proposal)
                if value_shadow is not None:
                    self.emit(start,"Riesgo","Monitor","Evaluación paralela del costo neto",**value_shadow)
            limits = replace(live.LIMITS,entry_deadline_seconds=self.entry_window_seconds,
                             max_order_cost=str(stake),require_net_edge=not self.exploration)
            result = self.ledger.buy(proposal,limits)
            if result["status"] == "filled_paper":
                self.finish(start,"filled_paper",
                    f"Apuesta simulada ejecutada. Objetivo 3%: {requested_stake} USD; mínimo válido aplicado: {stake} USD."
                    if fill["minimum_adjusted"] else "Apuesta simulada ejecutada y registrada",result["total_cost"],side)
            else:
                self.finish(start,"rejected",result["reason"],outcome=side)
        except live.API_ERRORS as exc:
            reason = str(exc)
            state = "timeout" if isinstance(exc,TimeoutError | RemoteModelTimeout) else "error"
            with self.db:
                failed_at = time.time()
                failed_call = self.db.execute("""UPDATE brain_decisions
                    SET completed_at=?,response_valid=0,status=?,detail=?,model=?
                    WHERE start=? AND status='pending' AND requested_at IS NOT NULL""",
                    (failed_at,state,reason,self.brain.name if self.brain else None,start)).rowcount
                if failed_call:
                    audit.append(self.db,start,"brain_failure",dict(completed_at=failed_at,response_valid=False,reason=reason))
                    message = "Se agotó el tiempo del LLM" if state=="timeout" else "Falló la consulta al LLM"
                    self.emit(start,"LLM","Monitor",message,estado=state,motivo=reason)
                self.db.execute("INSERT OR IGNORE INTO forecasts(start,decision) VALUES(?,?)",(start,reason))
            if failed_call:
                self.status("error",reason)
                service_status.teacher(self.db,"brain","error")
            decision = self.db.execute("SELECT rationale FROM brain_decisions WHERE start=?",(start,)).fetchone()
            if decision and decision[0]:
                reason += " · Evaluación del modelo: "+decision[0]
            self.finish(start,"rejected",reason)

    def step(self):
        start = super().step()
        now = time.time()
        if (self.brain and not self.brain.endpoint.model and now >= self.next_model_discovery
                and start+live.LIMITS.entry_deadline_seconds < now < start+295):
            self.next_model_discovery = now+60
            try:
                self.brain.prepare_model(timeout=3)
            except RemoteModelError:
                # La consulta de apertura aún puede resolver el catálogo si la conexión vuelve.
                pass
            now = time.time()
        if self.brain and start+20 <= now < start+285 and now >= getattr(self,"next_review",0):
            position = self.db.execute("SELECT outcome,shares,cost FROM orders WHERE market_id=? AND settled_at IS NULL",(live.slug(start),)).fetchone()
            if position:
                self.next_review = now+30
                try:
                    self.review_position(start,*position)
                except live.API_ERRORS as exc:
                    with self.db:
                        audit.append(self.db,start,"position_review_error",dict(reason=str(exc)))
        return start

    def review_position(self,start,side,shares,cost):
        from paper_stake import sale_quote
        _,view,raw = live.market_for(start)
        live.must_be_open(view)
        book,_,_,_ = live.orderbook(view,side)
        indicative = sale_quote(raw,book,shares)
        target = self.db.execute("SELECT price FROM btc_targets WHERE start=? AND source IN (?,?,?,?)",
            (start,*btc_reference.TARGET_SOURCES)).fetchone()
        now = time.time()
        ticks = self.db.execute("""SELECT ts,price FROM btc_spot_quotes
            WHERE second BETWEEN ? AND ? AND ts<=? AND seen<=? ORDER BY second DESC""",
            (max(start,int(now)-59),int(now),now,now)).fetchall()
        if not target or not ticks or now-ticks[0][0]>coinbase_feed.MAX_AGE:
            raise ValueError("Revisión pendiente de referencia de Polymarket y cotizaciones recientes de Coinbase")
        evidence = dict(mercado=live.slug(start),modo="revision_paper",start=start,end=start+300,as_of=now,
            btc_spot_source=coinbase_feed.SOURCE,
            mensajes=[dict(ref="E0",hecho=f"Objetivo oficial de Polymarket {target[0]} USD; spot BTC/USD de Coinbase (segundo, USD) en orden temporal: {ticks[::-1]}"),
                      dict(ref="E1",hecho=f"Posición {side}, {shares} participaciones, costo {cost} USD, venta neta estimada {indicative} USD.")])
        answer = self.brain.decide(evidence,timeout=min(10,max(.1,start+300-time.time())))
        with self.db:
            audit.append(self.db,start,"position_review",dict(model=self.brain.name,evidence=evidence,response=answer))
            self.emit(start,"LLM","Riesgo","Reevaluación de posición",accion=answer["action"],motivo=answer["reason"])
        if answer["action"] in ("abstain",side) or time.time()>=start+300:
            return
        book,_,_,ts = live.orderbook(view,side)
        net = sale_quote(raw,book,shares)
        p = number(answer["p_up"])
        hold = number(shares)*(p if side=="Up" else 1-p)
        if net <= hold:
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            at = time.time()
            if at >= start+300 or at-ts > live.LIMITS.max_book_age_seconds:
                return
            pnl = str(net-number(cost))
            changed = self.db.execute("UPDATE orders SET settled_at=?,payout=?,pnl=? WHERE market_id=? AND settled_at IS NULL",
                (at,str(net),pnl,live.slug(start))).rowcount
            if changed:
                cash = number(self.db.execute("SELECT cash FROM account WHERE id=1").fetchone()[0])
                self.db.execute("UPDATE account SET cash=? WHERE id=1",(str(cash+net),))
                audit.append(self.db,start,"early_sale",dict(cost=cost,payout=str(net),pnl=pnl,settled_at=at,
                    shares=shares,side=side,bids=book["bids"],book_time=ts,hold_value=str(hold),reason=answer["reason"]))
                self.emit(start,"Riesgo","Cartera","Venta anticipada simulada",ingreso=str(net),pnl=pnl)

    def train(self,start):
        """El LLM se consulta en el servidor; este modo no entrena modelos."""
        return

    def resolve(self,now):
        super().resolve(now)
        # Registrar una sola vez la liquidación definitiva en la cadena auditable.
        rows = self.db.execute("""SELECT f.start,f.winner,o.cost,o.payout,o.pnl,o.settled_at FROM forecasts f
            JOIN orders o ON o.market_id=('btc-updown-5m-'||f.start)
            JOIN bet_attempts b ON b.start=f.start WHERE o.settled_at IS NOT NULL AND NOT EXISTS(
                SELECT 1 FROM audit_events a WHERE a.start=f.start AND a.kind IN ('settlement','early_sale'))""").fetchall()
        for start,winner,cost,payout,pnl,at in rows:
            with self.db:
                audit.append(self.db,start,"settlement",dict(winner=winner,cost=cost,payout=payout,pnl=pnl,settled_at=at))
                self.emit(start,"Resolución","LLM","Resultado oficial añadido al historial para próximas consultas",
                          ganador=winner,costo=cost,pago=payout,pnl=pnl)
