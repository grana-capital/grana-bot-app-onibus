"""Example data to see the app in a browser. Each function is a scenario."""
import os

import fake

F = fake.Fake()
os.environ["ONIBUS_API"] = os.environ["ONIBUS_TILES"] = F.api


def start(plugin):
    import sys
    sys.modules[plugin.__name__ + ".bus_api"].GPS_TTL = 0
    F.times["200"] = [("Circular", 20, [900, 2100])]
    plugin.BUS.save("Casa", "100", "Rua Beta", "Sul")
    plugin.BUS.save("Trabalho", "200", "Rua Beta")
    plugin.BUS.alert("100", "Praça Gama", 5, "Sul")
    globals()["BUS"] = plugin.BUS
    live()


def live():
    F.bus("A1", "100", 1, 500)
    F.bus("A2", "100", 1, 100)


def closer():
    F.bus("A1", "100", 1, 1500)


def empty():
    BUS.saved.clear()  # noqa: F821
    BUS.cancel_alert()  # noqa: F821
