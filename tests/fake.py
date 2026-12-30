"""A fake bus service (and map tiles) on localhost. The scenario is set by the test, in memory."""
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PNG = b"\x89PNG\r\n\x1a\nfake"


def stop(i, name):
    return {"stopId": f"S{i}", "lat": -22.90 - i * .01, "lon": -43.20, "nome": name}


# 5 stops, 1000 m and 200 s apart; the way back uses other stops; 200 is circular
GO = [stop(0, "Terminal Norte"), stop(1, "Rua Alfa"), stop(2, "Rua Beta"), stop(3, "Praça Gama"), stop(4, "Terminal Sul")]
BACK = [{**s, "stopId": "V" + s["stopId"][1:]} for s in reversed(GO)]


def shape(sid, to, stops, line="_p~iF~ps|U_ulLnnqC"):
    return {"shapeLineId": sid, "shapeId": "x", "headsign": to, "line": line, "shapeDist": [0, 4000],
            "stops": [{"stopId": s["stopId"], "shapeDist": i * 1000} for i, s in enumerate(stops)]}


def times(sid, stops, skip=()):
    return {"shapeLineId": sid, "times": [{"stopId": s["stopId"], "tempos": [0] * 5 if i == 0 else [190, 210, 200, 0, 200]}
                                          for i, s in enumerate(stops) if i not in skip]}


def route(line, ways, skip=()):
    return {"pesquisas": [line], "rota": {"regiao": "rj", "shortName": line, "longName": "Norte - Sul", "shapes": [shape(*w) for w in ways]},
            "stopRealtime": [times(w[0], w[2], skip) for w in ways], "stop": [{"regiao": "rj", "stops": GO + BACK}]}


ROUTES = {"100": route("100", [(1, "Sul", GO), (2, "Norte", BACK)]), "200": route("200", [(3, "Circular", GO[:4] + GO[:1])]),
          "300": route("300", [(4, "Sul", GO)], skip=(1,))}


class Fake:
    def __init__(self):
        self.reset()
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.handle(self)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.api = f"http://127.0.0.1:{self.srv.server_port}"

    def reset(self):
        self.buses, self.down, self.garbage, self.calls, self.tiles_down = [], set(), False, [], False
        self.times = {"100": [("Sul", 10, [600, 1200]), ("Norte", 15, [900])]}      # line: [(to, every, [seconds from now])]

    def bus(self, code, line, way, dist, age=0, v=30):
        self.buses = [b for b in self.buses if b["c"] != code]
        at = datetime.fromtimestamp(time.time() - age, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.buses.append({"re": "rj", "l": line, "c": code, "U": at, "A": -22.90 - (dist or 0) / 1e5, "F": -43.20, "d": 0, "v": v, "sl": way, "dist": dist})

    def handle(self, h):
        path, _, query = h.path.partition("?")
        self.calls.append(path)

        def out(st, b, kind="application/json"):
            b = b if isinstance(b, bytes) else json.dumps(b).encode()
            h.send_response(st)
            h.send_header("Content-Type", kind)
            h.send_header("Content-Length", str(len(b)))
            h.end_headers()
            h.wfile.write(b)
        if path.endswith(".png"):
            return out(500, b"") if self.tiles_down else out(200, PNG, "image/png")
        kind = "gps" if "/gps" in path else "times" if "/timesheet" in path else "route" if "/rota" in path else "lines"
        if kind in self.down:
            return out(503, b"")
        if self.garbage:
            return out(200, b"<html>")
        if kind == "gps":
            return out(200, [b for b in self.buses if f"rj:{b['l']}" in query])
        if kind == "route":
            r = ROUTES.get(path.rsplit("/", 1)[1])
            return out(200, r) if r else out(404, b"")
        if kind == "times":
            L = query.split("=")[1].split(",")
            return out(200, {"stopId": "x", "routes": [{"linha": c, "destino": to, "via": "", "frequenciaMin": ev,
                       "horarios": [{"hora": "x", "arrivalMs": int((time.time() + s) * 1000)} for s in at]} for c in L for to, ev, at in self.times.get(c, [])]})
        real = [{"c": c, "l": c, "r": "rj", "i": "Norte", "v": "Sul"} for c in ROUTES]
        return out(200, real + [{"c": f"A{i}", "r": "rj"} for i in range(80)] + [{"c": "GARAGEM", "l": "GARAGEM", "r": "rj"}])
