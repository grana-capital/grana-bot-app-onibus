"""Bus app: the bot's tools and what the page reads. Nothing here acts outside the machine."""
import os

import grana_kit

from .bus_api import API, Api
from .bus_app import TILES, Bus

app = grana_kit.app(__file__)
BUS = Bus(app.data, Api(app.data / "cache", os.environ.get("ONIBUS_API", API)), tiles=os.environ.get("ONIBUS_TILES", TILES), say=app.say, log=app.log)
app.on_start(BUS.follow.resume)      # alerts that were on when the engine restarted or reloaded the plugin

LINE = "código da linha"
PLACE = "nome salvo (casa), nome do ponto, stop_id, rua com número ou lat,lng"
TO = "sentido, como aparece no letreiro; só se a pessoa disse"


@app.tool("bus_status", "Pontos salvos, avisos ligados e as regras do app de ônibus. Chame primeiro e siga as regras.", emoji="🚏", rules=True)
def status():
    return {"saved_stops": [{k: v[k] for k in ("name", "line", "to", "stop")} for v in BUS.saved.read().values()], "alerts": BUS.alert_list()}


@app.tool("bus_arrivals", "Próximos ônibus de uma linha num ponto do Rio: ao vivo ou, sem ônibus ao vivo, o horário programado.", emoji="🚌",
          line="código da linha, ex.: 583; vazio só com nome salvo", place=PLACE, to=TO)
def arrivals(place, line="", to=""):
    return BUS.arrivals(line, place, to)


@app.tool("bus_lines", "Achar linhas pelo código ou pelo nome dos terminais.", emoji="🔎", text="ex.: 583 ou Leblon")
def lines(text):
    return BUS.lines(str(text))


@app.tool("bus_stops", "Pontos de uma linha, na ordem, por sentido.", emoji="📍", line=LINE, to=TO)
def stops(line, to=""):
    return BUS.stops(line, to)


@app.tool("bus_alert", "Avisar a pessoa quando o ônibus estiver a N minutos do ponto. Vale uma vez, por até 2 horas.", emoji="⏰",
          line="código da linha; vazio só com nome salvo", place=PLACE, minutes="1 a 60", to=TO)
def alert(place, minutes: int, line="", to=""):
    return BUS.alert(line, place, minutes, to)


@app.tool("bus_cancel_alert", "Desligar um aviso; sem alert_id, desliga todos.", emoji="🔕", alert_id="o que bus_alert ou bus_status mostrou")
def cancel_alert(alert_id=""):
    return BUS.cancel_alert(alert_id)


@app.tool("bus_save_stop", "Salvar um ponto com a linha e o sentido, para a página e para perguntar pelo nome. Só quando a pessoa pedir.", emoji="📌",
          name="ex.: casa", line=LINE, place=PLACE, to=TO)
def save_stop(name, line, place, to=""):
    return BUS.save(name, line, place, to)


@app.tool("bus_forget_stop", "Apagar um ponto salvo.", emoji="🗑️", name="nome salvo", line="só esta linha; vazio apaga todas com o nome")
def forget_stop(name, line=""):
    return BUS.forget(name, line)


@app.service("summary")
def summary():
    return BUS.summary()


@app.service("map")
def stop_map(line, stop_id, to="", width=640):
    return BUS.map(line, stop_id, to, width)


@app.service("grana.leave_warning")
def leave_warning():
    return {"text": BUS.leave_warning()}


register = app.register
