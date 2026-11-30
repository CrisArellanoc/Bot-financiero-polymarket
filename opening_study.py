"""Señales causales y filtro de valor para el experimento de apertura."""
import hashlib
import json
from decimal import Decimal

from autonomy import number

EXPERIMENT = "coinbase-multihorizonte-v2"
SIGNALS = ("return_2m_bps", "return_5m_bps", "range_5m_bps", "relative_volume_1m")
CAL_MIN = 20
CAL_MAX = 576
BOOK_MIN = 20
FEEDBACK_MIN = 10


def arm(start):
    """Una apertura por variante en cada pareja, asignada antes de observar el mercado."""
    pair, slot = divmod(start//300, 2)
    first = hashlib.sha256(f"{EXPERIMENT}/{pair}".encode()).digest()[0] % 2
    return "ampliada" if slot == first else "base"


def indicators(db, start, quote):
    timestamp, receipt, price = quote
    values = dict.fromkeys(SIGNALS)
    result = dict(cutoff=start, spot_timestamp=timestamp, spot_received=receipt,
                  returns_observed={}, bars_through=None, bars_known_at=None, values=values)
    if max(timestamp, receipt) > start:
        return result
    for key, seconds in zip(SIGNALS[:2], (120, 300), strict=True):
        cutoff = timestamp - seconds
        row = db.execute("""SELECT ts,seen,price FROM btc_spot_quotes
            WHERE second BETWEEN ? AND ? AND ts BETWEEN ? AND ? AND seen<=? ORDER BY second DESC LIMIT 1""",
            (int(cutoff)-5,int(cutoff),cutoff-5,cutoff,start)).fetchone()
        if row:
            ts, seen, past_price = row
            values[key] = round((price/past_price-1)*10000,3)
            result["returns_observed"][key] = dict(timestamp=ts,received=seen)
    bars = db.execute("""SELECT minute,known_at,high,low,volume_btc FROM btc_trade_minutes
        WHERE minute BETWEEN ? AND ? AND known_at<=? ORDER BY minute DESC""",
        (start-1260,start-60,start)).fetchall()
    if not bars or bars[0][0] < start-120:
        return result
    newest = bars[0][0]
    continuous = []
    for i, bar in enumerate(bars):
        if bar[0] != newest-60*i:
            break
        continuous.append(bar)
    if len(continuous) >= 5:
        hi = max(bar[2] for bar in continuous[:5])
        lo = min(bar[3] for bar in continuous[:5])
        values["range_5m_bps"] = round((hi-lo)/price*10000,3)
    if len(continuous) >= 6:
        previous = sum(bar[4] for bar in continuous[1:6])/5
        if previous > 0:
            values["relative_volume_1m"] = round(continuous[0][4]/previous,3)
    if len(continuous) >= 20:
        high = max(bar[2] for bar in continuous[:20])
        low = min(bar[3] for bar in continuous[:20])
        if high > low:
            values["range_position_20m"] = round((price-low)/(high-low), 4)
    closes = []
    for minute in range(start-600, start+1, 60):
        row = db.execute("""SELECT price FROM btc_spot_quotes WHERE second BETWEEN ? AND ?
            AND ts<=? AND seen<=? ORDER BY second DESC LIMIT 1""",
            (minute-5, minute, minute, start)).fetchone()
        if row is None:
            break
        closes.append(row[0])
    if len(closes) == 11:
        values["rising_fraction_10m"] = sum(b>a for a,b in zip(closes, closes[1:])) / 10
    result.update(bars_through=newest+60,bars_known_at=max(bar[1] for bar in continuous[:6]))
    return result


FEATURES = (*SIGNALS, "range_position_20m", "rising_fraction_10m")


def neural_opinion(db, start, signals):
    current = [signals["values"].get(key) for key in FEATURES]
    result = dict(side=None, sample=0)
    if None in current:
        return result
    rows = db.execute("""SELECT a.payload, f.winner, a.start, f.labeled FROM audit_events a JOIN forecasts f USING(start)
        WHERE a.kind='opening_study' AND a.start<? AND a.at<=? AND f.labeled BETWEEN a.start+300 AND ?
        AND f.winner IN ('Up','Down') ORDER BY a.start DESC LIMIT ?""", (start,start,start,CAL_MAX))
    inputs, labels, times, resolved = [], [], [], []
    for payload,winner,opening,labeled in rows:
        values = json.loads(payload)["signals"]["values"]
        vector = [values.get(key) for key in FEATURES]
        if None not in vector:
            times.append(opening)
            resolved.append(labeled)
            inputs.append(vector)
            labels.append(winner=="Up")
    result["sample"] = len(labels)
    if min(labels.count(True), labels.count(False)) < 20:
        return result
    from sklearn.neural_network import MLPClassifier
    from sklearn.preprocessing import StandardScaler
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.metrics import brier_score_loss
    validation = max(10, len(labels)//5)
    past = [i for i in range(validation,len(labels)) if resolved[i] <= times[validation-1]]
    if len({labels[i] for i in past}) < 2:
        return result
    candidates = {
        "logistica": LogisticRegression(),
        "MLP-10": MLPClassifier(hidden_layer_sizes=(10,), random_state=17, max_iter=100),
        "MLP-12-6": MLPClassifier(hidden_layer_sizes=(12,6), random_state=17, max_iter=100),
    }
    scores = {}
    for name, estimator in candidates.items():
        pipeline = make_pipeline(StandardScaler(), estimator)
        pipeline.fit([inputs[i] for i in past], [labels[i] for i in past])
        probabilities = pipeline.predict_proba(inputs[:validation])[:,1]
        scores[name] = float(brier_score_loss(labels[:validation],probabilities, pos_label=True))
    best = min(scores,key=scores.get)
    model = make_pipeline(StandardScaler(), candidates[best]).fit(inputs,labels)
    result.update(model=best, validation=validation, brier=scores,
                  side="Up" if model.predict([current])[0] else "Down")
    return result


def describe(snapshot):
    names = ("retorno 2 min", "retorno 5 min", "rango 5 min", "volumen 1 min / media 5 min anteriores")
    values = snapshot["values"]
    parts = [f"{name} {values[key]} {unit}" if values[key] is not None else f"{name} sin muestra"
             for name,key,unit in zip(names,SIGNALS,("pb","pb","pb","veces"),strict=True)]
    for key, label in (("range_position_20m","posición en rango 20 min"), ("rising_fraction_10m","fracción alcista 10 min")):
        parts.append(f"{label}: {values.get(key, 'sin muestra')}")
    if snapshot["bars_through"] is not None:
        lag = snapshot["cutoff"]-snapshot["bars_through"]
        parts.append(f"minutos de volumen/rango cerrados hasta {lag} s antes de abrir")
    return dict(ref="E6", hecho="Coinbase antes de abrir (1 pb = 0.01 %). " + " · ".join(parts) + ".")


def prior_advice(db, start, mid, spread, minimum_edge, market_prefix="btc-updown-5m-"):
    """Referencia preconsulta usando la banda del libro, sin necesitar la respuesta de Qwen."""
    band = min(9, int(mid*10))
    low, high = band/10, (band+1)/10
    rows = db.execute("""SELECT winner FROM (
        SELECT winner, CASE WHEN json_valid(x) THEN json_extract(x,'$[0]') END AS mid FROM forecasts
        WHERE start<? AND seen<=start AND labeled BETWEEN start+300 AND ?
        AND winner IN ('Up','Down') AND x IS NOT NULL ORDER BY start DESC LIMIT ?
        ) WHERE mid>=? AND (mid<? OR ?=1)""",(start,start,CAL_MAX,low,high,high))
    labels = [winner == "Up" for winner, in rows]
    up = sum(labels)
    up_ask, down_implied = mid+spread/2, 1-(mid-spread/2)
    advice = dict(sample=len(labels),up=up,book_band=[low,high],
                  p_up=None,up_ask=round(up_ask,4),down_implied_ask=round(down_implied,4),signal=None)
    if len(labels) >= BOOK_MIN:
        p = (up+1)/(len(labels)+2)
        edge = float(minimum_edge)
        advice.update(p_up=round(p,4),signal="Up" if p-up_ask>=edge else
                      "Down" if 1-p-down_implied>=edge else "sin ventaja indicativa")
        feedback = db.execute("""SELECT
            json_extract(a.payload,'$.value_shadow.decision'), o.outcome=f.winner
            FROM forecasts f JOIN audit_events a ON a.start=f.start AND a.kind='paper_proposal'
            JOIN orders o ON o.market_id=(?||f.start)
            WHERE f.start<? AND a.at<=? AND f.seen<=f.start AND f.labeled BETWEEN f.start+300 AND ?
              AND f.winner IN ('Up','Down')
              AND json_extract(a.payload,'$.value_shadow.policy')='valor-calibrado-v1'
              AND json_extract(a.payload,'$.value_shadow.decision') IN ('compraría','omitiría')
              AND CASE WHEN json_valid(f.x) THEN json_extract(f.x,'$[0]') END >=?
              AND (CASE WHEN json_valid(f.x) THEN json_extract(f.x,'$[0]') END <? OR ?=1)
            ORDER BY f.start DESC LIMIT ?""",(market_prefix,start,start,start,low,high,high,CAL_MAX)).fetchall()
        if len(feedback) >= FEEDBACK_MIN:
            approved = [won for decision,won in feedback if decision == "compraría"]
            skipped = [won for decision,won in feedback if decision == "omitiría"]
            advice["filter_history"] = dict(approved=len(approved),approved_correct=sum(approved),
                                           skipped=len(skipped),skipped_correct=sum(skipped))
    return advice


def describe_advice(advice):
    if advice["p_up"] is None:
        fact = f"Calibración previa del libro con {advice['sample']} casos resueltos de la banda. Muestra insuficiente."
    else:
        fact = (f"Calibración previa del libro con {advice['up']} Up de {advice['sample']} resueltos antes de abrir. "
                f"Frecuencia Up suavizada {advice['p_up']:.1%}. Vendedor Up previo {advice['up_ask']:.3f}, "
                f"Down implícito {advice['down_implied_ask']:.3f}. Señal orientativa antes de costos {advice['signal']}. "
                "La referencia es histórica. El costo ejecutable se valida después.")
        results = advice.get("filter_history")
        if results:
            fact += (f" En esa banda, el filtro anterior habría comprado {results['approved']} casos "
                     f"({results['approved_correct']} direcciones correctas al vencer) y omitido "
                     f"{results['skipped']} ({results['skipped_correct']} direcciones correctas).")
    return dict(ref="E7",hecho=fact)


def value_filter(db, start, model, version_prefix, p_up, side, fill, minimum_edge):
    """Calibración por bandas predefinidas, con etiquetas publicadas antes de abrir."""
    score = number(p_up)
    bottom, top = next((Decimal(a), Decimal(b)) for a,b in (("0",".4"),(".4",".5"),(".5",".6"),(".6","1"))
                       if score < Decimal(b) or b == "1")
    rows = db.execute("""SELECT b.p_up,f.winner FROM brain_decisions b JOIN forecasts f USING(start)
        WHERE b.start<? AND f.labeled BETWEEN b.start+300 AND ? AND f.winner IN ('Up','Down')
          AND b.model=? AND (b.prompt_version=? OR substr(b.prompt_version,1,length(?)+1) = ? || '/')
          AND b.response_valid=1 AND b.requested_at BETWEEN b.start AND b.start+15
          AND b.ready BETWEEN b.requested_at AND b.start+b.entry_window_seconds
          AND b.p_up BETWEEN 0 AND 1 ORDER BY b.start DESC LIMIT ?""",
        (start,start,model,version_prefix,version_prefix,version_prefix,CAL_MAX))
    labels = [winner == "Up" for p,winner in rows
              if bottom <= number(p) and (number(p) < top or top == 1)]
    total = len(labels)
    cost = number(fill["total_cost"])/number(fill["shares"])
    margin = number(minimum_edge)
    result = dict(policy="valor-calibrado-v1",sample=total,minimum_sample=CAL_MIN,
                  band=[str(bottom),str(top)],cost_per_share=str(cost),minimum_edge=str(margin),
                  decision="sin_muestra",p_win=None,edge=None)
    if total >= CAL_MIN:
        p_cal_up = Decimal(sum(labels)+1)/Decimal(total+2)
        p_cal_side = p_cal_up if side == "Up" else 1-p_cal_up
        edge = p_cal_side-cost
        result.update(p_win=str(p_cal_side),edge=str(edge),
                      decision="compraría" if edge>=margin else "omitiría")
    return result
