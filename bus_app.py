"""Bus app: next arrivals, saved stops, "tell me when it is N minutes away" and the map. Read only outside the machine."""
from __future__ import annotations

import base64
import math
import re
import secrets
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import eta, geo
from .bus_api import AGENT, Api, BusError
from grana_kit import Store, write_private

NEAR_M = 800                 # farther than this is not "the stop near you"
MAX_SAVED, MAX_ALERTS = 12, 5
ALERT_FOR = 2 * 3600
HEARTBEAT = 20
TILES = "https://tile.openstreetmap.org"
TILE_TTL = 30 * 86_400
RIO = timezone(timedelta(hours=-3))


def minutes(secs: float) -> int:
    return max(0, round(secs / 60))


def when(secs: float) -> str:
    m = minutes(secs)
    return "chegando" if m < 1 else f"cerca de {m} min"


def clock(t: float) -> str:
    """Rio time, whatever the machine is set to."""
    return datetime.fromtimestamp(t, RIO).strftime("%H:%M")


def words(t: str) -> list:
    return re.findall(r"[a-z0-9]+", geo.plain(t))


class Bus:
    POLL = 25                # seconds; the tests shorten it

    def __init__(self, base: Path, api: Api, *, say, wake, log=lambda **k: None, search=geo.search, tiles: str = TILES):
        """say(text, cid="", whatsapp=False) -> {id}. wake() keeps the machine up for a minute."""
        self.base, self.api, self.say, self.wake, self.log, self.search, self.tiles = Path(base), api, say, wake, log, search, tiles
        self.saved, self.alerts, self.owner = Store(self.base / "saved.json"), Store(self.base / "alerts.json"), Store(self.base / "owner.json")
        self._watch_lock = threading.Lock()

    # -- finding the stop -----------------------------------------------------------------------------
    @staticmethod
    def _way(route: dict, stop_id: str, to: str = "") -> tuple[dict, int] | None:
        ways = [w for w in route["ways"] if not to or w["to"] == to] or route["ways"]
        for w in ways:
            hits = [i for i, s in enumerate(w["stops"]) if s["id"] == stop_id]
            if hits:
                return w, hits[-1]          # a circular line repeats its terminal: what matters is the arrival
        return None

    def _ways_to(self, route: dict, to: str) -> list:
        if not to:
            return route["ways"]
        t = geo.plain(to)
        hits = [w for w in route["ways"] if t in geo.plain(w["to"]) or geo.plain(w["to"]) in t]
        if not hits:
            raise BusError("way_not_found", f"A linha {route['line']} não tem esse sentido. Pergunte qual.", ways=[w["to"] for w in route["ways"]])
        return hits

    def find(self, line: str, place: str, to: str = "") -> list:
        """[(way, index, meters or None)], one stop for each way. In doubt, asks."""
        return [(w, max(j for j, s in enumerate(w["stops"]) if s["id"] == w["stops"][i]["id"]), d) for w, i, d in self._find(line, place, to)]

    def _find(self, line: str, place: str, to: str) -> list:
        route = self.api.route(line)
        ways, place = self._ways_to(route, to), " ".join(str(place or "").split())
        if not place:
            raise BusError("missing", "Falta o ponto: nome do ponto, rua com número ou a localização.")
        point = None
        if m := re.fullmatch(r"(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)\s*(?:\|.*)?", place):
            point = {"lat": float(m[1]), "lng": float(m[2])}
        else:
            byid = [(w, i, None) for w in ways for i, s in enumerate(w["stops"]) if s["id"] == place]
            if byid:
                return byid[:1]
            ask, out, many = words(place), [], []
            for w in ways:
                hits = [i for i, s in enumerate(w["stops"]) if ask and set(ask) <= set(words(s["name"]))]
                exact = [i for i in hits if words(w["stops"][i]["name"]) == ask]
                hits = exact[:1] or hits
                if len({w["stops"][i]["id"] for i in hits}) > 1:
                    many += [{"stop": w["stops"][i]["name"], "stop_id": w["stops"][i]["id"], "to": w["to"]} for i in hits]
                elif hits:
                    out.append((w, hits[0], None))
            if many:
                raise BusError("stop_ambiguous", f"A linha {route['line']} tem mais de um ponto com esse nome. Pergunte qual e repita com o stop_id.",
                               choices=many[:8])
            if out:
                return out
            try:
                found = [c for c in self.search(place) if c["exact"]]
            except OSError:
                raise BusError("search_failed", "A busca de endereços não respondeu agora. Tente de novo em instantes.") from None
            if not found:
                raise BusError("place_vague", f"Não achei “{place}”. Peça o nome do ponto, a rua com número ou a localização.")
            if any(geo.meters(c, found[0]) > geo.SAME_M for c in found[1:]):
                spots = []
                for c in found:
                    if all(geo.meters(c, p) > geo.SAME_M for p in spots):
                        spots.append(c)
                raise BusError("place_ambiguous", f"Há mais de um lugar para “{place}”. Pergunte qual e repita com o point.",
                               choices=[{"name": p["name"], "point": f"{p['lat']:.6f},{p['lng']:.6f}"} for p in spots[:4]])
            point = found[0]
        out = []
        for w in ways:
            i = min(range(len(w["stops"])), key=lambda i: geo.meters(point, w["stops"][i]))
            d = geo.meters(point, w["stops"][i])
            if d <= NEAR_M:
                out.append((w, i, round(d)))
        if not out:
            raise BusError("no_stop_near", f"A linha {route['line']} não tem ponto a menos de {NEAR_M} m daí.")
        return out

    # -- arrivals -------------------------------------------------------------------------------------
    def _arrivals(self, line: str, way: dict, i: int) -> dict:
        """Live when there is a bus on its way; the timetable otherwise. Always says which of the two."""
        stop, now = way["stops"][i], time.time()
        out = {"line": line, "to": way["to"], "stop": stop["name"], "stop_id": stop["id"], "source": "none", "next": []}
        try:
            buses = eta.live(way, i, self.api.gps([line]), line, now)
        except BusError:
            buses, out["live_failed"] = [], True
        moving = [b for b in buses if not b["at_start"]]
        if moving:
            out.update(source="live", next=[{"eta": when(b["secs"]), "min": minutes(b["secs"]), "stops_away": b["stops"], "meters": b["meters"],
                                             "vehicle": b["vehicle"], "position_age_s": b["age"]} for b in moving[:3]])
        elif buses:
            out["waiting_at_terminal"] = len(buses)
        if not moving:
            try:
                rows = [r for r in self.api.timetable(stop["id"], [line]) if r["line"] == line]
            except BusError:
                rows, out["timetable_failed"] = [], True
            rows = [r for r in rows if geo.plain(r["to"]) == geo.plain(way["to"])] or (rows if len(rows) == 1 else [])
            at = sorted(t for r in rows for t in r["at"] if t >= now - 30)
            if at:
                out.update(source="timetable", next=[{"time": clock(t), "min": minutes(t - now)} for t in at[:3]])
                if rows[0]["every_min"]:
                    out["every_min"] = rows[0]["every_min"]
        out["text"] = self._text(out)
        return out

    @staticmethod
    def _text(a: dict) -> str:
        if a["source"] == "live":
            n = a["next"][0]
            return f"Ao vivo: {n['eta']}, a {n['stops_away']} ponto{'s' if n['stops_away'] != 1 else ''} daqui."
        if a["source"] == "timetable":
            why = "não consegui ler a posição dos ônibus" if a.get("live_failed") else "nenhum ônibus ao vivo a caminho"
            return f"Horário programado: {a['next'][0]['time']} ({why})."
        if a.get("live_failed") or a.get("timetable_failed"):
            return "O serviço dos ônibus não respondeu agora."
        return "Nenhum ônibus ao vivo a caminho e nenhum horário programado para as próximas horas."

    def arrivals(self, line: str, place: str, to: str = "") -> dict:
        key = geo.plain(" ".join(str(place or "").split()))
        mine = [v for v in self.saved.read().values() if geo.plain(v["name"]) == key and (not str(line).strip() or v["line"] == str(line).strip().upper())]
        if mine:
            return {"arrivals": [self._saved_arrivals(v) for v in mine]}
        found = self.find(line, place, to)
        code = str(line).strip().upper()
        return {"arrivals": [{**self._arrivals(code, w, i), **({"walk_m": d} if d is not None else {})} for w, i, d in found]}

    def _saved_arrivals(self, v: dict) -> dict:
        head = {"name": v["name"], "line": v["line"], "to": v["to"], "stop": v["stop"], "stop_id": v["stop_id"]}
        try:
            hit = self._way(self.api.route(v["line"]), v["stop_id"], v["to"])
            if not hit:
                return {**head, "source": "none", "next": [], "text": "Este ponto saiu do trajeto da linha. Salve de novo."}
            return {**self._arrivals(v["line"], *hit), **head}
        except BusError as e:
            return {**head, "source": "none", "next": [], "text": e.message}

    def lines(self, text: str) -> dict:
        ask, L = words(text), self.api.lines()
        exact = [x for x in L if geo.plain(x["line"]) == geo.plain(text).strip()]
        hits = exact or [x for x in L if ask and set(ask) <= set(words(f"{x['line']} {x['from']} {x['to']}"))]
        return {"lines": hits[:20], "total": len(hits)}

    def stops(self, line: str, to: str = "") -> dict:
        r = self.api.route(line)
        return {"line": r["line"], "name": r["name"], "ways": [{"to": w["to"], "stops": [{"stop": s["name"], "stop_id": s["id"]} for s in w["stops"]]}
                                                               for w in self._ways_to(r, to)]}

    # -- saved stops ----------------------------------------------------------------------------------
    def save(self, name: str, line: str, place: str, to: str = "") -> dict:
        name = " ".join(str(name or "").split())[:40]
        if not name:
            raise BusError("missing", "Falta o nome, por exemplo “casa”.")
        found = self.find(line, place, to)
        if len(found) > 1:
            raise BusError("way_needed", "Essa linha passa nos dois sentidos perto daí. Pergunte para onde a pessoa vai.",
                           ways=[{"to": w["to"], "stop": w["stops"][i]["name"]} for w, i, _ in found])
        w, i, _ = found[0]
        s, code = w["stops"][i], str(line).strip().upper()
        item = {"name": name, "line": code, "to": w["to"], "stop": s["name"], "stop_id": s["id"], "lat": s["lat"], "lng": s["lng"], "ts": time.time()}
        key = f"{geo.plain(name)}|{code}"

        def fn(d):
            if key not in d and len(d) >= MAX_SAVED:
                return False
            d[key] = item
            return True
        if not self.saved.update(fn):
            raise BusError("too_many", f"Já há {MAX_SAVED} pontos salvos. Apague um antes.")
        return {"saved": {k: item[k] for k in ("name", "line", "to", "stop")}}

    def forget(self, name: str, line: str = "") -> dict:
        n, code = geo.plain(" ".join(str(name).split())), str(line or "").strip().upper()

        def fn(d):
            gone = [k for k, v in d.items() if geo.plain(v["name"]) == n and (not code or v["line"] == code)]
            for k in gone:
                del d[k]
            return len(gone)
        return {"removed": self.saved.update(fn)}

    # -- alerts ---------------------------------------------------------------------------------------
    def alert(self, line: str, place: str, mins, to: str = "") -> dict:
        try:
            m = int(str(mins).strip())
        except ValueError:
            m = 0
        if not 1 <= m <= 60:
            raise BusError("minutes", "Escolha de 1 a 60 minutos de antecedência.")
        key = geo.plain(" ".join(str(place or "").split()))
        mine = [v for v in self.saved.read().values() if geo.plain(v["name"]) == key and (not str(line).strip() or v["line"] == str(line).strip().upper())]
        if len(mine) > 1:
            raise BusError("line_needed", "Há mais de uma linha salva com esse nome. Pergunte qual.", lines=[v["line"] for v in mine])
        if mine:
            code, stop_id, way_to = mine[0]["line"], mine[0]["stop_id"], mine[0]["to"]
        else:
            found = self.find(line, place, to)
            if len(found) > 1:
                raise BusError("way_needed", "Essa linha passa nos dois sentidos perto daí. Pergunte para onde a pessoa vai.",
                               ways=[{"to": w["to"], "stop": w["stops"][i]["name"]} for w, i, _ in found])
            w, i, _ = found[0]
            code, stop_id, way_to = str(line).strip().upper(), w["stops"][i]["id"], w["to"]
        hit = self._way(self.api.route(code), stop_id, way_to)
        if not hit:
            raise BusError("stop_not_found", "Este ponto saiu do trajeto da linha. Procure o ponto de novo.")
        w, i = hit
        # a bus already closer than asked is told now; the alert is about the next one
        near = [b for b in eta.live(w, i, self.api.gps([code]), code) if not b["at_start"] and b["secs"] <= m * 60]
        a = {"line": code, "to": way_to, "stop": w["stops"][i]["name"], "stop_id": stop_id, "min": m, "created": time.time(),
             "until": time.time() + ALERT_FOR, "skip": [b["vehicle"] for b in near]}
        aid = secrets.token_hex(4)

        def fn(d):
            if len(d) >= MAX_ALERTS:
                return False
            d[aid] = a
            return True
        if not self.alerts.update(fn):
            raise BusError("too_many", f"Já há {MAX_ALERTS} avisos ligados. Cancele um antes.")
        self.watch()
        return {"alert_id": aid, "line": code, "to": way_to, "stop": a["stop"], "minutes": m, "until": clock(a["until"]),
                **({"already_near": [when(b["secs"]) for b in near], "notice": "Este já está mais perto que o pedido; o aviso vale para o próximo."} if near else {})}

    def cancel_alert(self, alert_id: str = "") -> dict:
        def fn(d):
            gone = [k for k in d if not alert_id or k == alert_id]
            for k in gone:
                del d[k]
            return len(gone)
        return {"cancelled": self.alerts.update(fn)}

    def alert_list(self) -> list:
        return [{"alert_id": k, **{x: a[x] for x in ("line", "to", "stop")}, "minutes": a["min"], "until": clock(a["until"])}
                for k, a in self.alerts.read().items()]

    def watch(self) -> bool:
        """One thread follows every alert. A new copy of the plugin takes over; the old one sees another owner and leaves."""
        with self._watch_lock:
            if not self.alerts.read():
                return False
            me = secrets.token_hex(6)
            self.owner.update(lambda d: d.update(id=me))
            threading.Thread(target=self._run, args=(me,), daemon=True, name="bus-alerts").start()
            return True

    def _run(self, me: str) -> None:
        beat = 0.0
        while True:
            try:
                if self.owner.read().get("id") != me or not self.alerts.read():
                    return
                if time.time() - beat >= HEARTBEAT:
                    self.wake()
                    beat = time.time()
                self._check(me)
            except Exception as e:           # one bad reading must not silence the alerts
                self.log(event="bus_alert_error", reason=type(e).__name__)
            end = time.time() + self.POLL
            while time.time() < end:
                time.sleep(min(HEARTBEAT, self.POLL, max(0.0, end - time.time())))
                if time.time() - beat >= HEARTBEAT:
                    try:
                        self.wake()
                    except OSError:
                        pass
                    beat = time.time()

    def _check(self, me: str) -> None:
        alerts = self.alerts.read()
        try:
            gps = self.api.gps({a["line"] for a in alerts.values()})
        except BusError:
            gps = None
        for k, a in alerts.items():
            if time.time() > a["until"] + 600:       # could not be sent: do not hold the machine on forever
                self.alerts.pop(k)
                self.log(event="bus_alert_dropped")
                continue
            text = a.get("ready") or ""
            if not text and gps is not None:
                try:
                    hit = self._way(self.api.route(a["line"]), a["stop_id"], a["to"])
                except BusError:
                    hit = None
                buses = [b for b in eta.live(*hit, gps, a["line"]) if not b["at_start"] and b["vehicle"] not in a["skip"]] if hit else []
                if buses and buses[0]["secs"] <= a["min"] * 60:
                    b = buses[0]
                    text = f"O {a['line']} para {a['to']} está a {when(b['secs'])} do ponto {a['stop']}." if minutes(b["secs"]) else \
                        f"O {a['line']} para {a['to']} está chegando ao ponto {a['stop']}."
            if not text and time.time() > a["until"]:
                text = f"Parei de vigiar o {a['line']} no ponto {a['stop']}: em 2 horas não vi ônibus ao vivo a até {a['min']} min de lá."
            if not text or self.owner.read().get("id") != me:
                continue
            # kept until it is sent; cancelled meanwhile means nothing to send
            if not self.alerts.update(lambda d: d[k].update(ready=text) or True if k in d else False):
                continue
            self.say(text, whatsapp=True)
            self.alerts.pop(k)

    # -- page -----------------------------------------------------------------------------------------
    def summary(self) -> dict:
        return {"saved": [self._saved_arrivals(v) for v in sorted(self.saved.read().values(), key=lambda v: v["ts"])], "alerts": self.alert_list(),
                "now": clock(time.time())}

    def map(self, line: str, stop_id: str, to: str = "", width=640) -> dict:
        """Route near the stop, the buses coming and the map images. The page has no network: everything goes in the answer."""
        code = str(line).strip().upper()
        hit = self._way(self.api.route(code), stop_id, to)
        if not hit:
            raise BusError("stop_not_found", "Este ponto saiu do trajeto da linha.")
        w, i = hit
        stop = w["stops"][i]
        buses = [b for b in eta.live(w, i, self.api.gps([code]), code) if isinstance(b["lat"], (int, float)) and isinstance(b["lng"], (int, float))][:4]
        spots = [(stop["lat"], stop["lng"])] + [(b["lat"], b["lng"]) for b in buses[:2]]
        try:
            wide = max(280, min(960, int(width)))       # the real width on screen, so that labels are not scaled down
        except (TypeError, ValueError):
            wide = 640
        high = 300 if wide < 500 else 360
        z = next((z for z in range(16, 10, -1) if self._fits(spots, z, wide - 90, high - 90)), 11)
        xs, ys = zip(*(pixel(*p, z) for p in spots))
        left, top = (min(xs) + max(xs)) / 2 - wide / 2, (min(ys) + max(ys)) / 2 - high / 2
        at = lambda lat, lng: [round(pixel(lat, lng, z)[0] - left, 1), round(pixel(lat, lng, z)[1] - top, 1)]  # noqa: E731
        tiles, failed = [], 0
        for tx in range(int(left // 256), int((left + wide) // 256) + 1):
            for ty in range(int(top // 256), int((top + high) // 256) + 1):
                try:
                    tiles.append({"x": round(tx * 256 - left, 1), "y": round(ty * 256 - top, 1), "src": self._tile(z, tx, ty)})
                except (OSError, ValueError):
                    failed += 1
        return {"width": wide, "height": high, "tiles": tiles, "map_failed": bool(failed), "stop": {"name": stop["name"], "at": at(stop["lat"], stop["lng"])},
                "path": [at(*p) for p in decode(w["path"])], "to": w["to"], "line": code,
                "buses": [{"at": at(b["lat"], b["lng"]), "eta": "no terminal" if b["at_start"] else when(b["secs"])} for b in buses]}

    @staticmethod
    def _fits(spots, z, wide, high) -> bool:
        xs, ys = zip(*(pixel(*p, z) for p in spots))
        return max(xs) - min(xs) <= wide and max(ys) - min(ys) <= high

    def _tile(self, z: int, x: int, y: int) -> str:
        """Kept for 30 days, as the OpenStreetMap tile policy asks: identified, cached, only what is on screen."""
        f = self.base / "cache" / "tiles" / f"{z}-{x}-{y}.png"
        try:
            if time.time() - f.stat().st_mtime < TILE_TTL:
                return "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode()
        except OSError:
            pass
        with urllib.request.urlopen(urllib.request.Request(f"{self.tiles}/{z}/{x}/{y}.png", headers={"User-Agent": AGENT}), timeout=8) as r:
            b = r.read()
        if not b.startswith(b"\x89PNG"):
            raise ValueError("tile")
        write_private(f, b)
        old = sorted(f.parent.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for p in old[:-400]:
            p.unlink(missing_ok=True)
        return "data:image/png;base64," + base64.b64encode(b).decode()


def pixel(lat: float, lng: float, z: int) -> tuple[float, float]:
    n = 256 * 2 ** z
    s = math.sin(math.radians(max(-85.0, min(85.0, lat))))
    return (lng + 180) / 360 * n, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n


def decode(line: str) -> list:
    """Google encoded polyline -> [(lat, lng)]. A cut line gives what could be read."""
    out, i, at = [], 0, [0, 0]
    try:
        while i < len(line):
            for k in (0, 1):
                shift = value = 0
                while True:
                    b = ord(line[i]) - 63
                    i += 1
                    value |= (b & 31) << shift
                    shift += 5
                    if b < 32:
                        break
                at[k] += ~(value >> 1) if value & 1 else value >> 1
            out.append((at[0] / 1e5, at[1] / 1e5))
    except IndexError:
        pass
    return out
