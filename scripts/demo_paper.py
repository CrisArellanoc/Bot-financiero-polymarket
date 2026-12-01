"""Demostración local con datos sintéticos y el motor de ejecución paper."""
import argparse
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit

import btc_reference
import live_paper
import paper_audit
from autonomy import number
from remote_brain import validate_decision
from remote_paper import RemoteAgent


class DemoBrain:
    name = "Demo sintética (respuesta fija)"

    def decide(self, evidence, timeout=None):
        answer = {
            "action": "Up",
            "p_up": .80,
            "reason": "Respuesta ficticia para demostrar el recorrido del libro a la cartera.",
            "refs": ["E0"],
        }
        return validate_decision(answer, {message["ref"] for message in evidence["mensajes"]})


class DemoPanel(live_paper.Panel):
    def __init__(self, *args, demo_start, **kwargs):
        self.demo_start = demo_start
        super().__init__(*args, **kwargs)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/api/state":
            params = dict(parse_qsl(url.query))
            params.setdefault("start", self.demo_start)
            self.path = "/api/state?" + urlencode(params)
        super().do_GET()

    def page_html(self):
        notice = (
            '<div role="status" style="padding:10px 18px;background:#234054;color:#fff">'
            'Demostración local · Datos y respuesta de IA sintéticos · Cartera temporal de solo lectura'
            '</div>'
        ).encode()
        return super().page_html().replace(b"<body>", b"<body>" + notice, 1)

    def do_POST(self):
        self.send_error(405, "Esta demostracion solo permite lectura")


def build_example(path, start):
    with patch.object(time, "time", return_value=start + 2):
        agent = RemoteAgent(path, DemoBrain())
        try:
            with agent.db:
                agent.db.executemany("INSERT INTO ticks VALUES(?,?,?,?,?,?,?)", [
                    (start, start - 20, start - 21, .46, .48, 25, 20),
                    (start, start - 4, start - 5, .48, .50, 30, 20),
                ])
                agent.db.execute("INSERT INTO btc_targets VALUES(?,?,?,?)",
                                 (start, start + 1, 60000, btc_reference.GAMMA_SOURCE))
                agent.db.executemany("INSERT INTO btc_spot_quotes VALUES(?,?,?,?)", [
                    (start + offset, start + offset, start + offset, price)
                    for offset, price in [(-61, 59990), (-16, 59994), (-1, 60001)]
                ])
            view = {"active": True, "closed": False, "accepting_orders": True}
            raw = {"orderMinSize": 5, "feesEnabled": True,
                   "feeSchedule": {"exponent": 1, "takerOnly": True, "rate": ".04"}}
            book = {"min_order_size": "5", "asks": [{"price": ".50", "size": "50"}]}
            top = {"best_bid": .49, "best_ask": .50}
            with patch.object(live_paper, "market_for", return_value=({}, view, raw)), \
                 patch.object(live_paper, "orderbook", return_value=(book, top, start + 2, start + 1)):
                agent.decide(start)
        finally:
            agent.ledger.close()
    with patch.object(time, "time", return_value=start + 301):
        agent = RemoteAgent(path, DemoBrain())
        try:
            with patch.object(live_paper, "market_for", return_value=({}, None, None)), \
                 patch.object(live_paper, "normalize_resolved", return_value={"outcome": "Up"}):
                agent.resolve(start + 301)
        finally:
            agent.ledger.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verifica el recorrido sin abrir el panel")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    start = int(time.time()) // 300 * 300 - 600
    with TemporaryDirectory() as directory:
        path = Path(directory) / "demo.sqlite"
        build_example(path, start)
        data = live_paper.snapshot(path, start)
        report = paper_audit.export(path, start)
        orders = data["portfolio"]["orders"]
        if (len(orders) != 1 or orders[0]["outcome"] != "Up" or number(orders[0]["pnl"]) <= 0
                or not all(report[key] for key in ("chain_verified", "decision_hashes_verified", "receipts_verified"))):
            raise RuntimeError("La demo no produjo una compra liquidada con recibo válido")
        order = orders[0]
        print(f'DEMO SINTÉTICA | {order["market_id"]} | costo USD {order["cost"]} | neto USD {order["pnl"]}')
        if args.check:
            return
        with ThreadingHTTPServer(("127.0.0.1", args.port), partial(DemoPanel, db_path=path, demo_start=start)) as server:
            print(f"Panel http://127.0.0.1:{server.server_port}/", flush=True)
            print(f"Auditoría http://127.0.0.1:{server.server_port}/api/audit?start={start}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
