"""Observaciones auditables para contrastar la venta anticipada con el vencimiento."""
import json
import math
import time

import btc_reference
from autonomy import number
from coinbase_feed import MAX_AGE

POLICY = "manual_net_profit_v1"
FEATURES = ("seconds_remaining","up_side","net_per_share","profit_per_share",
            "spot_gap_bps","spot_change_15s_bps","entry_p_win")


def observation(db, start, side, shares, cost, fill, book_time, observed):
    shares, cost = number(shares), number(cost)
    payout = fill["net"]
    feature = dict(seconds_remaining=start+300-observed,up_side=int(side=="Up"),
                   net_per_share=float(payout/shares),profit_per_share=float((payout-cost)/shares),
                   spot_gap_bps=None,spot_change_15s_bps=None,entry_p_win=None)
    target = db.execute("""SELECT price FROM btc_targets WHERE start=? AND seen<=?
        AND source IN (?,?,?,?)""",(start,observed,*btc_reference.TARGET_SOURCES)).fetchone()
    spot = db.execute("""SELECT ts,price FROM btc_spot_quotes
        WHERE second BETWEEN ? AND ? AND ts BETWEEN ? AND ? AND seen<=?
        ORDER BY second DESC LIMIT 1""",
        (int(observed)-MAX_AGE,int(observed),observed-MAX_AGE,observed,observed)).fetchone()
    if spot:
        ts, price = spot
        if target:
            feature["spot_gap_bps"] = (price/target[0]-1)*10000
        prior = db.execute("""SELECT price FROM btc_spot_quotes
            WHERE second BETWEEN ? AND ? AND ts BETWEEN ? AND ? AND seen<=?
            ORDER BY second DESC LIMIT 1""",(int(ts)-18,int(ts)-15,ts-18,ts-15,observed)).fetchone()
        if prior:
            feature["spot_change_15s_bps"] = (price/prior[0]-1)*10000
    score = db.execute("""SELECT p_up FROM brain_decisions WHERE start=? AND ready<=?
        AND response_valid=1 AND p_up BETWEEN 0 AND 1""",(start,observed)).fetchone()
    if score:
        feature["entry_p_win"] = score[0] if side=="Up" else 1-score[0]
    return dict(policy=POLICY,observed_at=observed,book_time=book_time,side=side,shares=str(shares),
                cost=str(cost),gross=str(fill["gross"]),sale_fee=str(fill["fees"]),
                fee_rate=str(fill["fee_rate"]),payout=str(payout),
                pnl=str(payout-cost),bid_fills=fill["fills"],features=feature)


def training_rows(db):
    """Solo resultados oficiales. Agrupar por `start` al dividir entrenamiento y prueba."""
    rows = []
    for start, kind, raw, winner, labeled in db.execute("""SELECT a.start,a.kind,a.payload,f.winner,f.labeled
        FROM audit_events a JOIN forecasts f USING(start)
        WHERE a.kind IN ('exit_opportunity','early_sale') AND json_valid(a.payload)
          AND json_extract(a.payload,'$.policy')=? AND f.winner IN ('Up','Down')
          AND f.labeled BETWEEN a.start+300 AND ? ORDER BY a.start,a.id""",(POLICY,time.time())):
        sample = json.loads(raw)
        observed = sample["observed_at"]
        if not start <= sample["book_time"] <= observed < start+300:
            continue
        held = sample["side"]==winner
        cost, sale_payout, shares = map(number,(sample["cost"],sample["payout"],sample["shares"]))
        hold_payout = shares if held else number(0)
        features = [sample["features"].get(key) for key in FEATURES]
        if not all(v is None or (type(v) in (int,float) and math.isfinite(v)) for v in features):
            continue
        rows.append(dict(start=start,labeled=labeled,observed_at=observed,kind=kind,x=features,
                         held_won=int(held),sale_net=float(sale_payout-cost),hold_net=float(hold_payout-cost),
                         sale_per_share=float(sale_payout/shares)))
    return rows
