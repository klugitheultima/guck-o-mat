"""Beurteilt WLAN-Stärke und Bildfluss, ohne Qt."""
import statistics
import threading
from collections import deque

GRENZEN = (30, 50, 75)
WORTE = {1: "schwach", 2: "mittel", 3: "gut", 4: "sehr gut"}


class Signalguete:
    """Geglätteter Wert mit träger Stufe, damit die Anzeige nicht flackert."""
    TRAEGHEIT = 5

    def __init__(self):
        self.wert = None
        self.stufe = 0                 # 0 unbekannt, 1 bis 4

    def neu(self, prozent):
        if prozent is None:
            self.wert, self.stufe = None, 0
            return
        prozent = min(100, max(0, prozent))
        if self.wert is None:
            self.wert = float(prozent)
            self.stufe = 1 + sum(self.wert >= grenze for grenze in GRENZEN)
            return
        self.wert += 0.4 * (prozent - self.wert)
        while self.stufe < 4 and self.wert >= GRENZEN[self.stufe - 1] + self.TRAEGHEIT:
            self.stufe += 1
        while self.stufe > 1 and self.wert < GRENZEN[self.stufe - 2] - (self.TRAEGHEIT if self.stufe > 2 else 0):
            self.stufe -= 1

    @property
    def text(self):
        return f"WLAN {WORTE[self.stufe]}, {round(self.wert)} %" if self.stufe else ""


class Bildtakt:
    """Vergleicht den Bildfluss mit dem Median dieser Sitzung."""
    FENSTER = 2.0
    MINDESTENS = 20

    def __init__(self):
        self._sperre = threading.Lock()
        self._abstaende = deque(maxlen=3000)
        self._zeiten = deque(maxlen=400)
        self._stockt = False

    def bild(self, zeit):
        with self._sperre:
            if self._zeiten:
                self._abstaende.append(zeit - self._zeiten[-1])
            self._zeiten.append(zeit)

    def stockt(self, jetzt):
        with self._sperre:
            if len(self._abstaende) < self.MINDESTENS:
                return False
            ueblich = statistics.median(self._abstaende)
            pause = jetzt - self._zeiten[-1]
            fenster = max(self.FENSTER, 6 * ueblich)
            if jetzt - self._zeiten[0] < fenster:
                anteil = 1.0
            else:
                anteil = sum(jetzt - z <= fenster for z in self._zeiten) * ueblich / fenster
        # Einmal gemeldet, muss der Fluss deutlich besser werden.
        self._stockt = pause > max(1.0, 3 * ueblich) or anteil < (0.75 if self._stockt else 0.55)
        return self._stockt
