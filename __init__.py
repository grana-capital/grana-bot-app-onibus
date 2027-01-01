"""Bus app: the bot's tools and what the page reads. Nothing here acts outside the machine."""
import os
from typing import Annotated

import grana_kit
from hermes_sdk import Plugin
from pydantic import Field

from .bus_api import API, Api
from .bus_app import TILES, Bus

plugin = Plugin()
app = grana_kit.app(__file__, plugin)
BUS = Bus(app.data, Api(app.data / "cache", os.environ.get("ONIBUS_API", API)), tiles=os.environ.get("ONIBUS_TILES", TILES), say=app.say, log=app.log)
app.on_start(BUS.follow.resume)      # alerts that were on when the engine restarted or reloaded the plugin

LINE = "código da linha"
PLACE = "nome salvo (casa), nome do ponto, stop_id, rua com número ou lat,lng"
TO = "sentido, como aparece no letreiro; só se a pessoa disse"


@plugin.tool(emoji="🚏")
@app.answers(rules=True)
def bus_status() -> dict:
    """Pontos salvos, avisos ligados e as regras do app de ônibus. Chame primeiro e siga as regras."""
    return {"saved_stops": [{k: v[k] for k in ("name", "line", "to", "stop")} for v in BUS.saved.read().values()], "alerts": BUS.alert_list()}


@plugin.tool(emoji="🚌")
@app.answers
def bus_arrivals(
        place: Annotated[str, Field(description=PLACE, min_length=1)],
        line: Annotated[str, Field(description="código da linha, ex.: 583; vazio só com nome salvo")] = "",
        to: Annotated[str, Field(description=TO)] = "",
) -> dict:
    """Próximos ônibus de uma linha num ponto do Rio: ao vivo ou, sem ônibus ao vivo, o horário programado."""
    return BUS.arrivals(line, place, to)


@plugin.tool(emoji="🔎")
@app.answers
def bus_lines(text: Annotated[str, Field(description="ex.: 583 ou Leblon", min_length=1)]) -> dict:
    """Achar linhas pelo código ou pelo nome dos terminais."""
    return BUS.lines(str(text))


@plugin.tool(emoji="📍")
@app.answers
def bus_stops(line: Annotated[str, Field(description=LINE, min_length=1)], to: Annotated[str, Field(description=TO)] = "") -> dict:
    """Pontos de uma linha, na ordem, por sentido."""
    return BUS.stops(line, to)


@plugin.tool(emoji="⏰")
@app.answers
def bus_alert(
        place: Annotated[str, Field(description=PLACE, min_length=1)],
        minutes: Annotated[int, Field(description="1 a 60")],
        line: Annotated[str, Field(description="código da linha; vazio só com nome salvo")] = "",
        to: Annotated[str, Field(description=TO)] = "",
) -> dict:
    """Avisar a pessoa quando o ônibus estiver a N minutos do ponto. Vale uma vez, por até 2 horas."""
    return BUS.alert(line, place, minutes, to)


@plugin.tool(emoji="🔕")
@app.answers
def bus_cancel_alert(alert_id: Annotated[str, Field(description="o que bus_alert ou bus_status mostrou")] = "") -> dict:
    """Desligar um aviso; sem alert_id, desliga todos."""
    return BUS.cancel_alert(alert_id)


@plugin.tool(emoji="📌")
@app.answers
def bus_save_stop(
        name: Annotated[str, Field(description="ex.: casa", min_length=1)],
        line: Annotated[str, Field(description=LINE, min_length=1)],
        place: Annotated[str, Field(description=PLACE, min_length=1)],
        to: Annotated[str, Field(description=TO)] = "",
) -> dict:
    """Salvar um ponto com a linha e o sentido, para a página e para perguntar pelo nome. Só quando a pessoa pedir."""
    return BUS.save(name, line, place, to)


@plugin.tool(emoji="🗑️")
@app.answers
def bus_forget_stop(
        name: Annotated[str, Field(description="nome salvo", min_length=1)],
        line: Annotated[str, Field(description="só esta linha; vazio apaga todas com o nome")] = "",
) -> dict:
    """Apagar um ponto salvo."""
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
