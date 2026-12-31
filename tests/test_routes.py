"""End to end, no network: the real router <-> the real plugin, with the fake bus service."""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

AQUI = os.path.dirname(os.path.abspath(__file__))
BOT = os.environ.get("GRANA_BOT", "")   # pasta do código do Grana Bot: este teste usa o roteador de verdade
if not os.path.isfile(os.path.join(BOT, "router", "router.py")):
    sys.exit("defina GRANA_BOT=<pasta do grana-bot> para rodar este teste")
sys.path[:0] = [AQUI, os.path.join(BOT, "router")]
CASA = tempfile.mkdtemp(prefix="onibus-rotas-")
os.environ["HERMES_HOME"] = CASA
import fake as FK  # noqa: E402

F = FK.Fake()
os.environ["ONIBUS_API"] = os.environ["ONIBUS_TILES"] = F.api
import router as R  # noqa: E402

os.mkdir(CASA + "/catalog")                          # the catalog of this test is this repository, not the published commit
os.symlink(os.path.dirname(AQUI), CASA + "/catalog/onibus")
with open(CASA + "/catalog.json", "w") as f:
    json.dump({"apps": [{"id": "onibus", "repo": "grana-capital/grana-bot-app-onibus", "commit": "0" * 40}]}, f)
R.APPS.pasta, R.APPS.lista = CASA + "/catalog", CASA + "/catalog.json"
import load  # noqa: E402

P = load.plugin()

BOM, FALHAS = 0, []


def ok(nome, cond, extra=""):
    global BOM
    BOM += bool(cond)
    if not cond:
        FALHAS.append(nome)
    print(("  ok   " if cond else "  FALHA ") + nome + (f"   ({extra})" if extra and not cond else ""))


EST = {"pessoa": {"apps": {"onibus": {"versao": "0.1.0", "em": 1}}}}
R._llm_segredo = lambda: b"segredo-teste"
R.maq_token = lambda u: "maq-" + u + "-tok"
R.maq_user_do_token = lambda t: t[4:-4] if t.startswith("maq-") and t.endswith("-tok") else None
R._apps_ler = R.APPS._ler = lambda u: EST.get(u) or {}
R.conv_ler = lambda u, c: R.CONV.get((u, c))
R.conv_salvar = lambda u, c: None
R.conv_indice = lambda u: {"conv1": {"atualizada": 1}}
WA = []
R.wa_do_user = lambda u: "wa"
R.wa_proxy_enviar = lambda u, c: WA.append(c["text"]["body"]) or (200, b'{"messages": [{"id": "wamid.1"}]}')
R.avisos_canal = lambda u: "whatsapp"
R.CONV[("pessoa", "conv1")] = {"sid": None, "msgs": []}
R.na_fly = lambda u: True
R.fly_get = lambda *a, **k: 200
R.pag_indice = lambda u: {"outra0000001": {}}
R._bucket_json = lambda *a, **k: {}
LOGADO = {"v": "pessoa"}
R.H._app_user = lambda self: LOGADO["v"]


class Maquina(BaseHTTPRequestHandler):
    """O que o canal grana-web faz com POST /servico."""

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        fn = Ctx.rpc.get(d["nome"]) if d["app"] == "onibus" else None
        b = json.dumps(fn(d["params"], session_id=None) if fn else {}).encode()
        self.send_response(200 if fn else 404)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


def sobe(h):
    s = R.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"


B, M = sobe(R.H), sobe(Maquina)
R._conv_req = lambda u, rota, d: urllib.request.Request(f"{M}/{rota}", method="POST", data=json.dumps(d).encode())
P.grana_kit.ROUTER, P.grana_kit.TOKEN_FILE = B, CASA + "/token"
open(CASA + "/token", "w").write(R.maq_token("pessoa"))
P.app.data.mkdir(parents=True, exist_ok=True)


B = P.BUS
B.POLL = .05
B.api.__class__._get.__globals__["GPS_TTL"] = 0


def wait(cond, s=8):
    end = time.time() + s
    while time.time() < end:
        if cond():
            return True
        time.sleep(.05)
    return False


class Ctx:
    rpc = {}
    t = {}

    def register_tool(self, name, handler, **k):
        self.t[name] = handler

    def register_skill(self, *a):
        pass

    def register_rpc(self, name, fn):
        self.rpc[name] = fn


P.register(Ctx())
tool = lambda n, **a: json.loads(Ctx.t[n](a, task_id="x"))  # noqa: E731
page = lambda **p: R.pag_dados("pessoa", "app.onibus", "servico", p)  # noqa: E731
msgs = lambda: [m["t"] for m in R.CONV[("pessoa", "conv1")]["msgs"] if m.get("t")]  # noqa: E731

F.bus("A1", "100", 1, 500)
ok("salva pela ferramenta", tool("bus_save_stop", name="casa", line="100", place="Rua Beta", to="Sul").get("saved"))
s, d = page(nome="summary")
ok("a página lê os pontos", s == 200 and d["dados"]["saved"][0]["source"] == "live", str(d)[:300])
v = d["dados"]["saved"][0]
s, d = page(nome="map", line=v["line"], stop_id=v["stop_id"], to=v["to"])
ok("a página lê o mapa", s == 200 and d["dados"]["tiles"] and d["dados"]["buses"], str(d)[:300])
ok("a página só alcança o que é leitura", page(nome="card")[0] == 404)
tool("bus_alert", place="casa", minutes="4", line="")
time.sleep(.3)
ok("longe: nada na conversa", not msgs() and not WA)
F.bus("A1", "100", 1, 1200)
ok("aviso chega à conversa e ao WhatsApp", wait(lambda: msgs() and WA) and "Rua Beta" in msgs()[0] and WA == msgs(), str([msgs(), WA]))
time.sleep(.4)
ok("uma vez só", len(WA) == 1)

print(f"\n{BOM} ok, {len(FALHAS)} falhas", flush=True)
os._exit(1 if FALHAS else 0)
