"""Offline test of the bus app against a fake service on localhost.

Usage: python3 tests/test_bus.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="bus-home-")
os.environ["ONIBUS_API"] = os.environ["ONIBUS_TILES"] = "http://127.0.0.1:9"      # the plugin's own instance never leaves the machine

import load  # noqa: E402

P = load.plugin()
BA, API, ETA = (sys.modules["app_onibus." + m] for m in ("bus_app", "bus_api", "eta"))
import fake as FK  # noqa: E402

API.GPS_TTL = 0
KIT = P.grana_kit
KIT.Follow.RETRY = KIT.Follow.BEAT = .05
F, FAILED, PASSED, SAID, LOG, WAKES = FK.Fake(), [], 0, [], [], []
SPOTS = {"Rua X, 10": [{"name": "Rua X, 10", "lat": -22.9201, "lng": -43.2, "exact": True}],
         "Longe": [{"name": "Longe", "lat": -22.5, "lng": -43.2, "exact": True}], "Vago": [{"name": "Vago", "lat": -22.92, "lng": -43.2, "exact": False}],
         "Dois": [{"name": "Dois A", "lat": -22.92, "lng": -43.2, "exact": True}, {"name": "Dois B", "lat": -22.95, "lng": -43.2, "exact": True}]}


def ok(name, cond, extra=""):
    global PASSED
    PASSED += bool(cond)
    if not cond:
        FAILED.append(name)
    print(("  ok    " if cond else "  FALHA ") + name + (f"   ({str(extra)[:400]})" if extra != "" and not cond else ""))


class Fast(BA.Bus):
    POLL = .05


def say(text, *, cid="", notify=False):
    if BUSY["on"]:
        raise RuntimeError("conversa 409")
    SAID.append((text, notify))
    return {"id": "c"}


BUSY = {"on": False}
KIT.say, KIT.keep_awake = say, lambda: WAKES.append(1)


def make(base=None):
    if base is None:
        base = Path(tempfile.mkdtemp(prefix="bus-"))
        F.reset()
        SAID.clear()
        BUSY["on"] = False
    return Fast(base, API.Api(base / "cache", F.api), log=lambda **k: LOG.append(k),
                search=lambda q: [dict(c) for c in SPOTS.get(q, [])], tiles=F.api)


def wait(cond, s=5):
    end = time.time() + s
    while time.time() < end:
        if cond():
            return True
        time.sleep(.02)
    return False


def err(fn):
    try:
        fn()
    except BA.AppError as e:
        return e.code
    return ""


print("1) previsão")
b = make()
F.bus("A1", "100", 1, 500)
one = lambda *a: b.arrivals(*a)["arrivals"][0]  # noqa: E731
r = one("100", "Rua Beta", "Sul")
ok("ao vivo: metade de um trecho mais um inteiro, 300 s", r["source"] == "live" and r["next"][0]["min"] == 5 and r["next"][0]["stops_away"] == 2, r)
ok("o texto diz que é ao vivo", r["text"] == "Ao vivo: cerca de 5 min, a 2 pontos daqui.", r["text"])
F.bus("A1", "100", 1, 500, age=120)
ok("desconta a idade da posição", one("100", "Rua Beta", "Sul")["next"][0]["min"] == 3)
F.bus("A1", "100", 1, 500, age=301)
r = one("100", "Rua Beta", "Sul")
ok("posição de mais de 5 min não vale: horário programado, e diz isso", r["source"] == "timetable" and "programado" in r["text"] and r["next"][0]["min"] == 10 and r["every_min"] == 10, r)
F.bus("A1", "100", 1, 2500)
ok("ônibus que já passou não conta", one("100", "Rua Beta", "Sul")["source"] == "timetable")
F.bus("A1", "100", 2, 500)
ok("ônibus do outro sentido não conta", one("100", "Rua Beta", "Sul")["source"] == "timetable")
F.bus("A1", "100", None, None)
ok("sem trajeto não conta", one("100", "Rua Beta", "Sul")["source"] == "timetable")
F.bus("A1", "100", 1, 0, v=0)
r = one("100", "Rua Beta", "Sul")
ok("parado no terminal não vira previsão", r["source"] == "timetable" and r["waiting_at_terminal"] == 1, r)
F.bus("A2", "100", 1, 1500)
F.bus("A3", "100", 1, 900)
r = one("100", "Rua Beta", "Sul")
ok("ordena do mais perto ao mais longe", [n["vehicle"] for n in r["next"]] == ["A2", "A3"], r["next"])
F.bus("C1", "300", 4, 0, v=30)
ok("ponto sem tempo na API: estima pela distância", one("300", "Rua Alfa")["next"][0]["min"] == round(1000 / ETA.SPEED / 60), one("300", "Rua Alfa"))
F.bus("B1", "200", 3, 2500)
r = one("200", "Terminal Norte")
ok("linha circular: vale a chegada ao terminal, não a saída", r["source"] == "live" and r["next"][0]["min"] == 5, r)
F.times = {}
F.buses = []
b.api._mem.clear()
ok("nada a mostrar: diz isso", one("100", "Rua Beta", "Sul")["source"] == "none")
F.down = {"gps"}
F.times = {"100": [("Sul", 10, [600])]}
b = make(b.base)
b.api._mem.clear()
r = one("100", "Rua Beta", "Sul")
ok("GPS fora: programado, dizendo que não leu a posição", r["source"] == "timetable" and "não consegui ler" in r["text"], r)
F.down = {"gps", "times"}
b.api._mem.clear()
ok("tudo fora: não diz que não há ônibus", "não respondeu" in one("100", "Rua Beta", "Sul")["text"])

print("2) achar o ponto")
b = make()
ok("sem sentido: mostra os dois", [x["to"] for x in b.arrivals("100", "Rua Beta")["arrivals"]] == ["Sul", "Norte"])
ok("endereço: ponto mais perto, com a distância", b.arrivals("100", "Rua X, 10", "Sul")["arrivals"][0]["stop"] == "Rua Beta" and b.arrivals("100", "Rua X, 10", "Sul")["arrivals"][0]["walk_m"] < 50)
ok("coordenada", b.arrivals("100", "-22.9301,-43.2", "Sul")["arrivals"][0]["stop"] == "Praça Gama")
ok("id do ponto", b.arrivals("100", "V2")["arrivals"][0]["to"] == "Norte")
for place, code in (("Longe", "no_stop_near"), ("Vago", "place_vague"), ("Dois", "place_ambiguous"), ("Terminal", "stop_ambiguous"), ("", "missing"), ("Nada", "place_vague")):
    ok(f"{place or 'vazio'}: {code}", err(lambda: b.arrivals("100", place, "Sul")) == code, err(lambda: b.arrivals("100", place, "Sul")))
ok("linha e sentido que não existem", err(lambda: b.arrivals("999", "Rua Beta")) == "line_not_found" and err(lambda: b.arrivals("../x", "Rua Beta")) == "line_not_found"
   and err(lambda: b.arrivals("100", "Rua Beta", "Leste")) == "way_not_found")
ok("códigos de veículo e garagem não são linha", {x["line"] for x in b.api.lines()} == set(FK.ROUTES) and b.lines("A5")["total"] == 0)
ok("acha linha por terminal", b.lines("sul")["total"] == 3)

print("3) cache e resposta estranha")
n = len(F.calls)
b.api.route("100")
ok("trajeto não é baixado de novo", len(F.calls) == n)
b2 = make(b.base)
F.down = {"route"}
ok("nem depois de reiniciar", b2.api.route("100")["line"] == "100")
API.ROUTE_TTL = -1
ok("serviço fora: usa o trajeto guardado", b2.api.route("100")["line"] == "100")
b3 = make()
F.down = {"route"}
ok("sem trajeto guardado: avisa", err(lambda: b3.api.route("100")) == "unreachable")
API.ROUTE_TTL = 6 * 3600
b = make()
F.garbage = True
ok("resposta que não é JSON não vira lista vazia", err(b.api.lines) == "unreachable" and err(lambda: b.api.gps(["100"])) == "unreachable")

print("4) salvos e página")
b = make()
ok("dois sentidos: pergunta", err(lambda: b.save("casa", "100", "Rua Beta")) == "way_needed")
b.save("Casa", "100", "Rua Beta", "Sul")
b.save("casa", "200", "Rua Beta")
F.bus("A1", "100", 1, 500)
ok("pergunta pelo nome", [x["line"] for x in b.arrivals("", "CASA")["arrivals"]] == ["100", "200"])
ok("pelo nome e a linha", [x["line"] for x in b.arrivals("200", "casa")["arrivals"]] == ["200"])
s = b.summary()
ok("resumo", [x["name"] for x in s["saved"]] == ["Casa", "casa"] and s["saved"][0]["source"] == "live", s)
m = b.map("100", "S2", "Sul")
ok("mapa: ponto e ônibus dentro da imagem", all(0 <= p[0] <= 640 and 0 <= p[1] <= 400 for p in [m["stop"]["at"], m["buses"][0]["at"]]) and len(m["tiles"]) >= 6 and not m["map_failed"], m["stop"])
for w, want in ((358, 358), (5000, 960), ("x", 640), (None, 640)):
    m = b.map("100", "S2", "Sul", w)
    ok(f"mapa na largura {w}", m["width"] == want and all(0 <= p[0] <= m["width"] and 0 <= p[1] <= m["height"] for p in [m["stop"]["at"], m["buses"][0]["at"]]))
n = len(F.calls)
b.map("100", "S2", "Sul")
ok("imagem do mapa vem do cache", not [c for c in F.calls[n:] if c.endswith(".png")])
F.tiles_down = True
m = make(b.base).map("100", "S4", "Sul")
ok("mapa fora: continua com ponto e trajeto, e avisa", m["map_failed"] and m["path"] and m["stop"])
ok("ponto inexistente no mapa", err(lambda: b.map("100", "nada")) == "stop_not_found")
ok("apaga um, e depois o resto", b.forget("casa", "200") == {"removed": 1} and b.forget("casa") == {"removed": 1} and not b.summary()["saved"])
for i in range(BA.MAX_SAVED):
    b.save(f"p{i}", "100", "Rua Beta", "Sul")
ok("limite de salvos", err(lambda: b.save("mais", "100", "Rua Beta", "Sul")) == "too_many")

print("5) avisos")
b = make()
ok("minutos conferidos", err(lambda: b.alert("100", "Rua Beta", "0", "Sul")) == "minutes" and err(lambda: b.alert("100", "Rua Beta", "x", "Sul")) == "minutes")
F.bus("A1", "100", 1, 0, v=30)
b.alert("100", "Rua Beta", 4, "Sul")
time.sleep(.3)
ok("longe: não avisa", not SAID)
F.bus("A1", "100", 1, 1100)
ok("chegou a 4 min: avisa na conversa e no WhatsApp", wait(lambda: SAID) and SAID[0][1] is True and "cerca de 3 min" in SAID[0][0] and "Rua Beta" in SAID[0][0], SAID)
time.sleep(.3)
ok("uma vez só, e desliga", len(SAID) == 1 and not b.alert_list())
r = b.alert("100", "Rua Beta", 4, "Sul")
time.sleep(.3)
ok("ônibus que já estava perto: conta e espera o próximo", r["already_near"] == ["cerca de 3 min"] and len(SAID) == 1, r)
F.bus("A2", "100", 1, 1900)
ok("o próximo avisa", wait(lambda: len(SAID) == 2) and "chegando" in SAID[1][0], SAID)
n = len(WAKES)
b.alert("100", "Praça Gama", 1, "Sul")
ok("mantém a máquina acordada enquanto vigia", wait(lambda: len(WAKES) > n))
new = make(b.base)
new.follow.resume()
F.bus("A3", "100", 1, 2900)
ok("reinício ou recarga: um aviso só, de um dono só", wait(lambda: len(SAID) == 3) and not time.sleep(.4) and len(SAID) == 3, SAID)
F.down = {"gps"}
new.alert_list()
F.down = set()
new.alert("100", "Rua Alfa", 1, "Sul")
ok("cancelar", new.cancel_alert()["cancelled"] == 1 and not time.sleep(.3) and len(SAID) == 3)
F.buses = []
new.alert("100", "Rua Beta", 5, "Sul")
F.down = {"gps"}
time.sleep(.3)
ok("serviço fora no meio: não desiste nem avisa errado", len(new.alert_list()) == 1 and len(SAID) == 3)
F.down = set()
BUSY["on"] = True
F.bus("A5", "100", 1, 1900)
time.sleep(.3)
ok("conversa ocupada: guarda o aviso", [len(j["notices"]) for j in new.follow.store.read().values()] == [1])
F.buses = []
BUSY["on"] = False
ok("e manda depois, mesmo que o ônibus já tenha passado", wait(lambda: len(SAID) == 4), SAID)
new.alert("100", "Rua Beta", 5, "Sul")
[new.follow.update(k, until=time.time() - 1) for k in new.follow.jobs()]
ok("2 horas sem ônibus: diz que parou", wait(lambda: len(SAID) == 5) and "Parei de vigiar" in SAID[4][0], SAID)
BUSY["on"] = True
new.alert("100", "Rua Beta", 5, "Sul")
[new.follow.update(k, until=time.time() - 1) for k in new.follow.jobs()]
wait(lambda: any(j.get("over") for j in new.follow.store.read().values()))
new.follow.store.update(lambda d: [j.update(over=time.time() - 700) for j in d.values()])
ok("não prende a máquina para sempre se não consegue mandar", wait(lambda: not new.follow.store.read()))
n = len(WAKES)
time.sleep(.3)
ok("sem aviso ligado, para de acordar a máquina", len(WAKES) == n)
BUSY["on"] = False
for i in range(BA.MAX_ALERTS):
    new.alert("100", "Rua Beta", 5, "Sul")
ok("remover com avisos ligados avisa", f"{BA.MAX_ALERTS} avisos" in new.leave_warning())
ok("limite de avisos", err(lambda: new.alert("100", "Rua Beta", 5, "Sul")) == "too_many")
new.cancel_alert()


class Ctx:
    rpc = {}
    tools = {}

    def register_tool(self, name, handler, **k):
        self.tools[name] = handler

    def register_skill(self, *a):
        pass

    def register_rpc(self, name, fn):
        self.rpc[name] = fn


print("6) ferramentas")
P.register(Ctx())
ok("oito ferramentas, e o estado traz as regras", len(Ctx.tools) == 8 and "ao vivo ou horário programado" in json.loads(Ctx.tools["bus_status"]({}, task_id="x"))["rules"])
ok("erro vira resposta", json.loads(Ctx.tools["bus_arrivals"]({"line": "100", "place": "x"}))["error"]["code"] == "unreachable")
ok("a página lê o resumo vazio", P.app.services["summary"]()["saved"] == [])

print(f"\n{PASSED} ok, {len(FAILED)} falhas", FAILED or "", flush=True)
os._exit(1 if FAILED else 0)
