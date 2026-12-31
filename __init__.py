"""Bus app: the bot's tools, and RPC, which Grana Bot calls for the page. Nothing here acts outside the machine."""
import json
import logging
import os
from pathlib import Path

from .bus_api import API, Api, BusError
from .bus_app import TILES, Bus
import grana_kit

logger = logging.getLogger(__name__)
HERE = Path(__file__).parent
APP = grana_kit.app(__file__)
DATA = APP.data
BUS = Bus(DATA, Api(DATA / "cache", os.environ.get("ONIBUS_API", API)),
          tiles=os.environ.get("ONIBUS_TILES", TILES), say=APP.say, log=lambda **k: logger.info("%s", json.dumps(k, ensure_ascii=False, default=str)))


def _safe(fn):
    """BusError becomes an answer that says what to do."""
    try:
        return fn()
    except BusError as e:
        return {"error": e.view()}


RPC = {
    "grana.leave_warning": lambda p: {"text": BUS.leave_warning()},
    "summary": lambda p: _safe(BUS.summary),
    "map": lambda p: _safe(lambda: BUS.map(str(p.get("line") or ""), str(p.get("stop_id") or ""), str(p.get("to") or ""), p.get("width"))),
}


def _status(a):
    rules = (HERE / "skills" / "onibus" / "SKILL.md").read_text("utf-8").split("---", 2)[-1].strip()
    return {"saved_stops": [{k: v[k] for k in ("name", "line", "to", "stop")} for v in BUS.saved.read().values()], "alerts": BUS.alert_list(), "rules": rules}


def _params(required=(), **props):
    return {"type": "object", "properties": {k: {"type": "string", "description": v} for k, v in props.items()},
            **({"required": list(required)} if required else {})}


_PLACE = "nome salvo (casa), nome do ponto, stop_id, rua com número ou lat,lng"
_TO = "sentido, como aparece no letreiro; só se a pessoa disse"
_TOOLS = [
    ("bus_status", "Pontos salvos, avisos ligados e as regras do app de ônibus. Chame primeiro e siga as regras.", _params(), _status, "🚏"),
    ("bus_arrivals", "Próximos ônibus de uma linha num ponto do Rio: ao vivo ou, sem ônibus ao vivo, o horário programado.",
     _params(("place",), line="código da linha, ex.: 583; vazio só com nome salvo", place=_PLACE, to=_TO),
     lambda a: BUS.arrivals(a.get("line") or "", a.get("place") or "", a.get("to") or ""), "🚌"),
    ("bus_lines", "Achar linhas pelo código ou pelo nome dos terminais.", _params(("text",), text="ex.: 583 ou Leblon"),
     lambda a: BUS.lines(a.get("text") or ""), "🔎"),
    ("bus_stops", "Pontos de uma linha, na ordem, por sentido.", _params(("line",), line="código da linha", to=_TO),
     lambda a: BUS.stops(a.get("line") or "", a.get("to") or ""), "📍"),
    ("bus_alert", "Avisar a pessoa quando o ônibus estiver a N minutos do ponto. Vale uma vez, por até 2 horas.",
     _params(("place", "minutes"), line="código da linha; vazio só com nome salvo", place=_PLACE, minutes="1 a 60", to=_TO),
     lambda a: BUS.alert(a.get("line") or "", a.get("place") or "", a.get("minutes") or "", a.get("to") or ""), "⏰"),
    ("bus_cancel_alert", "Desligar um aviso; sem alert_id, desliga todos.", _params(alert_id="o que bus_alert ou bus_status mostrou"),
     lambda a: BUS.cancel_alert(a.get("alert_id") or ""), "🔕"),
    ("bus_save_stop", "Salvar um ponto com a linha e o sentido, para a página e para perguntar pelo nome. Só quando a pessoa pedir.",
     _params(("name", "line", "place"), name="ex.: casa", line="código da linha", place=_PLACE, to=_TO),
     lambda a: BUS.save(a.get("name") or "", a.get("line") or "", a.get("place") or "", a.get("to") or ""), "📌"),
    ("bus_forget_stop", "Apagar um ponto salvo.", _params(("name",), name="nome salvo", line="só esta linha; vazio apaga todas com o nome"),
     lambda a: BUS.forget(a.get("name") or "", a.get("line") or ""), "🗑️"),
]


def register(ctx):
    for name, fn in RPC.items():
        ctx.register_rpc(name, lambda p, _fn=fn, **kw: _fn(p))
    ctx.register_skill("onibus", HERE / "skills" / "onibus" / "SKILL.md",
                       "Use quando o usuário fala de ônibus, BRT, linha, ponto ou quando o ônibus passa, no Rio.")
    for name, desc, params, fn, emoji in _TOOLS:
        ctx.register_tool(name=name, toolset="onibus", schema={"name": name, "description": desc, "parameters": params},
                          handler=lambda args, _fn=fn, **kw: json.dumps(_safe(lambda: _fn(args or {})), ensure_ascii=False), emoji=emoji)
    if grana_kit.in_gateway():   # other processes load plugins too, and exit soon
        BUS.follow.resume()      # alerts that were on when the engine restarted or reloaded the plugin
