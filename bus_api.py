"""Bus data for Rio: lines, routes, live positions and timetables. Read only, no account and no key."""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from grana_kit import write_private

API = "https://api.lavemoonibus.com.br"
AGENT = "grana-bot-app-onibus (+https://github.com/grana-capital/grana-bot-app-onibus)"
REGION = "rj"
LINES_TTL, ROUTE_TTL, GPS_TTL = 86_400, 6 * 3600, 10


class BusError(Exception):
    """code for the log and the bot; message for the person; extra for the bot."""

    def __init__(self, code: str, message: str, **extra):
        super().__init__(code)
        self.code, self.message, self.extra = code, message, extra

    def view(self) -> dict:
        return {"error": self.code, "message": self.message, **self.extra}


class Api:
    def __init__(self, cache: Path, api: str = API):
        self.cache, self.api = Path(cache), api.rstrip("/")
        self._mem: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def _get(self, path: str):
        """The parsed answer, or None on 404. Anything unusable raises."""
        req = urllib.request.Request(self.api + path, headers={"Accept": "application/json", "User-Agent": AGENT})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise BusError("unreachable", "O serviço dos ônibus não respondeu agora. Tente de novo em instantes.") from None
        except (OSError, ValueError, http.client.HTTPException):
            raise BusError("unreachable", "O serviço dos ônibus não respondeu agora. Tente de novo em instantes.") from None

    def _cached(self, key: str, ttl: float, path: str, good, disk: bool = False):
        """Fresh from memory or disk; otherwise asks. When asking fails, what barely changes (disk) may be served old."""
        with self._lock:
            hit = self._mem.get(key)
        f = self.cache / (re.sub(r"[^A-Za-z0-9_-]", "_", key) + ".json")
        if hit is None and disk:
            try:
                hit = tuple(json.loads(f.read_text("utf-8")))
            except (OSError, ValueError):
                hit = None
        if hit and time.time() - hit[0] < ttl:
            with self._lock:
                self._mem[key] = hit
            return hit[1]
        try:
            v = self._get(path)
            if v is not None and not good(v):
                raise BusError("unreadable", "O serviço dos ônibus respondeu de um jeito que eu não entendi.")
        except BusError:
            if disk and hit:
                return hit[1]
            raise
        if v is None:
            return None
        hit = (time.time(), v)
        with self._lock:
            if len(self._mem) > 60:
                self._mem.clear()
            self._mem[key] = hit
        if disk:
            write_private(f, json.dumps(hit, ensure_ascii=False).encode())
        return v

    def lines(self) -> list:
        """[{line, from, to}]. The API mixes vehicle codes and depot entries into the list: only what has both ends is a line."""
        raw = self._cached("lines", LINES_TTL, f"/api/linhas/{REGION}", lambda v: isinstance(v, list) and len(v) > 50, disk=True) or []
        return [{"line": str(x["c"]), "from": str(x["i"]), "to": str(x["v"])} for x in raw if x.get("l") and x.get("i") and x.get("v")]

    def route(self, line: str) -> dict:
        """{line, name, ways: [{id, to, path, dists, stops: [{id, name, lat, lng, dist, secs}]}]}. secs: from the stop before; None if unknown."""
        code = str(line).strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9 .-]{0,14}", code):
            raise BusError("line_not_found", f"Não achei a linha {str(line)[:20]}.")
        r = self._cached("route-" + code, ROUTE_TTL, f"/api/v3/rota/{REGION}/{urllib.parse.quote(code)}",
                         lambda v: isinstance(v, dict) and isinstance((v.get("rota") or {}).get("shapes"), list), disk=True)
        if r is None or not r["rota"]["shapes"]:
            raise BusError("line_not_found", f"Não achei a linha {code} no Rio.")
        places = {s["stopId"]: s for b in r.get("stop") or [] for s in b.get("stops") or []}
        times = {t["shapeLineId"]: t.get("times") or [] for t in r.get("stopRealtime") or []}
        ways = []
        for s in r["rota"]["shapes"]:
            # by stop id, in order: the list of times may skip a stop, and a circular line repeats its terminal
            queue: dict[str, list] = {}
            for t in times.get(s["shapeLineId"], []):
                queue.setdefault(t["stopId"], []).append([x for x in t.get("tempos") or [] if isinstance(x, (int, float)) and x > 0])
            stops = []
            for x in s["stops"]:
                p = places.get(x["stopId"])
                q = queue.get(x["stopId"])
                v = q.pop(0) if q else []
                if p:
                    stops.append({"id": x["stopId"], "name": p["nome"], "lat": p["lat"], "lng": p["lon"], "dist": x["shapeDist"],
                                  "secs": sum(v) / len(v) if v else None})
            if len(stops) > 1:
                ways.append({"id": s["shapeLineId"], "to": s["headsign"], "path": s.get("line") or "", "dists": s.get("shapeDist") or [], "stops": stops})
        if not ways:
            raise BusError("unreadable", "O serviço dos ônibus não mandou o trajeto dessa linha.")
        return {"line": code, "name": r["rota"].get("longName") or "", "ways": ways}

    def gps(self, lines) -> list:
        codes = sorted({str(x) for x in lines})
        if not codes:
            return []
        q = ",".join(f"{REGION}:{urllib.parse.quote(c)}" for c in codes)
        v = self._cached("gps-" + q, GPS_TTL, "/api/v2/gps?query=" + q, lambda v: isinstance(v, list))
        return v or []

    def timetable(self, stop_id: str, lines) -> list:
        """[{line, to, every_min, at: [epoch seconds]}], in the API's window (from about now to the end of the day)."""
        q = ",".join(urllib.parse.quote(str(x)) for x in sorted({str(x) for x in lines}))
        v = self._cached(f"times-{stop_id}-{q}", 300, f"/api/timesheet/{REGION}/{urllib.parse.quote(stop_id)}?query={q}", lambda v: isinstance(v, dict))
        out = []
        for r in (v or {}).get("routes") or []:
            at = sorted(h["arrivalMs"] / 1000 for h in r.get("horarios") or [] if isinstance(h.get("arrivalMs"), (int, float)))
            out.append({"line": str(r.get("linha")), "to": str(r.get("destino") or ""), "every_min": r.get("frequenciaMin"), "at": at})
        return out
