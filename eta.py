"""When the next buses reach a stop. Pure functions: route and positions in, seconds out."""
from __future__ import annotations

import time
from datetime import datetime

OLD_S = 300          # an older position says nothing about where the bus is now
SPEED = 4.5          # m/s, for a stretch the API gives no time for
AT_START_M = 80


def stamp(v: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(v.get("U") or v.get("D")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def stretch(way: dict, i: int) -> float:
    """Seconds from stop i-1 to stop i."""
    s = way["stops"]
    return s[i]["secs"] if s[i]["secs"] else max(0, s[i]["dist"] - s[i - 1]["dist"]) / SPEED


def left(way: dict, dist: float, target: int) -> float | None:
    """Seconds from `dist` meters to stop number `target`; None when the bus is already past it."""
    s = way["stops"]
    if dist > s[target]["dist"]:
        return None
    if target == 0:
        return 0.0
    p = max((i for i in range(target) if s[i]["dist"] <= dist), default=0)
    gap = s[p + 1]["dist"] - s[p]["dist"]
    part = min(1.0, max(0.0, (s[p + 1]["dist"] - dist) / gap)) if gap > 0 else 0.0
    return stretch(way, p + 1) * part + sum(stretch(way, i) for i in range(p + 2, target + 1))


def live(way: dict, target: int, vehicles: list, line: str, now: float | None = None) -> list:
    """Buses on their way to the stop, nearest first: [{vehicle, secs, meters, stops, age, at_start}]."""
    now = now or time.time()
    out = []
    for v in vehicles:
        at = stamp(v)
        if str(v.get("l")) != line or v.get("sl") != way["id"] or not isinstance(v.get("dist"), (int, float)) or at is None:
            continue
        age = now - at
        if age > OLD_S:
            continue
        secs = left(way, v["dist"], target)
        if secs is None:
            continue
        age = max(0, age)
        out.append({"vehicle": str(v.get("c") or ""), "secs": max(0, secs - age), "meters": round(way["stops"][target]["dist"] - v["dist"]),
                    "stops": sum(v["dist"] < s["dist"] for s in way["stops"][:target + 1]), "age": round(age),
                    # parked at the terminal: nobody knows when it leaves, so the time is a minimum
                    "at_start": target > 0 and v["dist"] <= AT_START_M and not v.get("v"), "lat": v.get("A"), "lng": v.get("F")})
    return sorted(out, key=lambda x: (x["at_start"], x["secs"]))
