"""Seitenfeld „Bild“: Vorgaben, Feineinstellung und Zoom für das Livebild."""
import json
from dataclasses import asdict, replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QVBoxLayout, QWidget

from . import stil
from .bausteine import Regler, Schalter, knopf, text
from .bildverbesserung import VORGABEN, Einstellungen
from .markierungen import zurueckrechnen
from .werkbank import rollfeld

REGLER = (("helligkeit", "Helligkeit"), ("kontrast", "Kontrast"), ("farbe", "Farbe"), ("schaerfe", "Schärfe"),
          ("rauschen", "Rauschen mindern"), ("details", "Schatten aufhellen"))
NEUTRAL = Einstellungen()
HOECHSTER_ZOOM = 4.0


class Bildfeld(QWidget):
    """einstellungen gilt für Anzeige und verbessertes Foto; anzeige zeigt beim Halten von „Original“ das Rohbild."""
    geaendert = Signal()

    def __init__(self, gespeichert=""):
        super().__init__()
        self.einstellungen = NEUTRAL
        self.anzeige = NEUTRAL         # wird vom Bild-Thread gelesen, nur als Ganzes ersetzen
        self._stellt = False

        innen = QWidget()
        innen.setObjectName("feld")
        innen.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        aufbau = QVBoxLayout(innen)
        aufbau.setContentsMargins(12, 14, 12, 12)
        aufbau.setSpacing(8)
        gitter = QGridLayout()
        gitter.setSpacing(8)
        gruppe = QButtonGroup(self)
        gruppe.setExclusive(False)
        self.vorgaben = {}
        for nummer, name in enumerate(VORGABEN):
            neu = knopf(name, lambda n=name: self.waehle(n), "vorgabe")
            neu.setCheckable(True)
            self.vorgaben[name] = neu
            gitter.addWidget(neu, nummer // 2, nummer % 2)
        aufbau.addLayout(gitter)
        self.k_original = knopf("Original zeigen (halten)", lambda: None, "umriss")
        self.k_original.pressed.connect(self._anzeige_setzen)
        self.k_original.released.connect(self._anzeige_setzen)
        aufbau.addWidget(self.k_original)
        self.zoom = Regler("Zoom", 0)
        self.zoom.setToolTip("Geht auch mit dem Mausrad im Bild. Zum Verschieben das Bild ziehen.")
        self.zoom.geaendert.connect(self._zoom_geregelt)
        aufbau.addWidget(self.zoom)
        self.k_fein = knopf("Feineinstellung", self._fein_umschalten, "schiene", "nach")
        aufbau.addWidget(self.k_fein)
        self.fein = QWidget()
        self.fein.setObjectName("durchsichtig")
        fein = QVBoxLayout(self.fein)
        fein.setContentsMargins(0, 0, 0, 0)
        fein.setSpacing(4)
        self.regler = {}
        for name, wort in REGLER:
            self.regler[name] = Regler(wort, getattr(NEUTRAL, name))
            self.regler[name].geaendert.connect(self._geregelt)
            fein.addWidget(self.regler[name])
        self.weiss = Schalter("Farbstich entfernen", lambda _: self._geregelt())
        fein.addWidget(self.weiss)
        self.fein.hide()
        aufbau.addWidget(self.fein)
        aufbau.addStretch(1)
        hinweis = text("Videos zeigen immer das unveränderte Kamerabild. Beim Foto wird das Original "
                       "zusätzlich gespeichert.", "matt")
        aufbau.addWidget(hinweis)
        ganz = QVBoxLayout(self)
        ganz.setContentsMargins(0, 0, 0, 0)
        ganz.addWidget(rollfeld(innen))
        self._laden(gespeichert)

    def _laden(self, gespeichert):
        try:
            werte = json.loads(gespeichert)
            neu = Einstellungen(**{name: min(100, max(0, int(werte[name]))) for name, _ in REGLER},
                                weissabgleich=bool(werte["weissabgleich"]))
        except (ValueError, TypeError, KeyError):
            neu = NEUTRAL
        self._uebernehmen(neu)

    def speichertext(self):
        werte = asdict(self.einstellungen)
        return json.dumps({name: werte[name] for name in [n for n, _ in REGLER] + ["weissabgleich"]})

    @property
    def name(self):
        """Gewählte Vorgabe, „Eigene Einstellung“ oder leer beim Original."""
        ohne_zoom = replace(self.einstellungen, zoom=1.0, x=0.5, y=0.5)
        if ohne_zoom == NEUTRAL:
            return ""
        return next((name for name, vorgabe in VORGABEN.items() if vorgabe == ohne_zoom), "Eigene Einstellung")

    def waehle(self, name):
        self._uebernehmen(replace(VORGABEN[name], zoom=self.einstellungen.zoom,
                                  x=self.einstellungen.x, y=self.einstellungen.y))

    def _uebernehmen(self, neu):
        self._stellt = True            # die Regler folgen, melden aber nichts zurück
        self.einstellungen = neu
        for name, regler in self.regler.items():
            regler.setze(getattr(neu, name))
        self.weiss.setChecked(neu.weissabgleich)
        self.zoom.setze(round((neu.zoom - 1) / (HOECHSTER_ZOOM - 1) * 100))
        self._stellt = False
        aktuell = self.name or "Original"
        for name, neuer in self.vorgaben.items():
            neuer.setChecked(name == aktuell)
        self._anzeige_setzen()

    def _anzeige_setzen(self):
        e = self.einstellungen
        self.anzeige = replace(NEUTRAL, zoom=e.zoom, x=e.x, y=e.y) if self.k_original.isDown() else e
        self.geaendert.emit()

    def _geregelt(self):
        if not self._stellt:
            self._uebernehmen(replace(self.einstellungen, weissabgleich=self.weiss.isChecked(),
                                      **{name: regler.wert for name, regler in self.regler.items()}))

    def _fein_umschalten(self):
        self.fein.setVisible(self.fein.isHidden())
        self.k_fein.setIcon(stil.symbol("nach" if self.fein.isHidden() else "unten"))

    # --- Zoom; x und y gelten im ungedrehten Kamerabild ---

    def _zoom_geregelt(self):
        if not self._stellt:
            self._zoom_setzen(1 + self.zoom.wert / 100 * (HOECHSTER_ZOOM - 1), 0.0, 0.0)

    def _zoom_setzen(self, zoom, dx, dy):
        """Das Bild unter dem Punkt (dx, dy), von der Mitte aus gemessen, bleibt stehen."""
        e = self.einstellungen
        zoom = min(HOECHSTER_ZOOM, max(1.0, zoom))
        self._mitte_setzen(zoom, e.x + dx / e.zoom - dx / zoom, e.y + dy / e.zoom - dy / zoom)

    def _mitte_setzen(self, zoom, x, y):
        rand = 0.5 / zoom
        self._uebernehmen(replace(self.einstellungen, zoom=zoom, x=min(1 - rand, max(rand, x)),
                                  y=min(1 - rand, max(rand, y))))

    def rollen(self, stufen, punkt, ausrichtung):
        x, y = zurueckrechnen([punkt], ausrichtung)[0]
        zoom = self.einstellungen.zoom * 1.2 ** stufen
        self._zoom_setzen(1.0 if zoom < 1.05 else zoom, float(x) - 0.5, float(y) - 0.5)

    def ziehen(self, weg, ausrichtung):
        dx, dy = zurueckrechnen([(weg[0] + 0.5, weg[1] + 0.5)], ausrichtung)[0] - 0.5
        e = self.einstellungen
        self._mitte_setzen(e.zoom, e.x - float(dx) / e.zoom, e.y - float(dy) / e.zoom)

    def zoom_zurueck(self):
        self._mitte_setzen(1.0, 0.5, 0.5)
