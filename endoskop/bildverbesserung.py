"""Bildverbesserung in Echtzeit für dunkle, verrauschte Endoskopbilder (OpenCV).

Es wird nur gezeigt, was die Kamera geliefert hat: keine Zwischenbilder, keine erfundenen Einzelheiten.
Ablauf: Blockkanten glätten, zeitlich und räumlich entrauschen, Tonwerte, Schatten, Schärfe, Farbe, Zoom.
"""
import io
import time
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Einstellungen:
    """Die Vorgabewerte sind neutral. Werte außerhalb des Bereichs werden begrenzt."""
    helligkeit: int = 50       # 50 = unverändert, 0 dunkler, 100 heller
    kontrast: int = 50         # 50 = unverändert, darunter flacher, darüber mehr Umfang (folgt dem Bildinhalt)
    farbe: int = 50            # 50 = unverändert, 0 = grau, 100 = doppelte Sättigung
    schaerfe: int = 0          # 0 = aus
    rauschen: int = 0          # 0 = aus, sonst Stärke der Rauschminderung
    details: int = 0           # 0 = aus, sonst Schatten aufhellen und örtlichen Kontrast anheben
    weissabgleich: bool = False  # begrenzter Ausgleich eines Farbstichs
    zoom: float = 1.0          # 1..4, Ausgabegröße bleibt gleich
    x: float = 0.5             # Mitte des Ausschnitts, 0..1; am Rand wird der Ausschnitt verschoben
    y: float = 0.5


VORGABEN: dict[str, Einstellungen] = {
    "Original": Einstellungen(),
    "Automatisch": Einstellungen(kontrast=80, farbe=54, schaerfe=35, rauschen=60, details=50, weissabgleich=True),
    "Dunkle Stellen": Einstellungen(helligkeit=56, kontrast=80, farbe=50, schaerfe=25, rauschen=80, details=95,
                                    weissabgleich=True),
    "Scharf": Einstellungen(kontrast=80, farbe=54, schaerfe=80, rauschen=50, details=50, weissabgleich=True),
}

# Mehr Kerne bringen bei so kleinen Bildern nichts, stören aber die Oberfläche.
cv2.setNumThreads(min(4, cv2.getNumberOfCPUs()))

KLEINSTE = 16      # schmalere Bilder bleiben unbearbeitet
_SPARPAUSE = 200   # Bilder, bis nach einer Überlastung wieder die volle Güte versucht wird


def _grenze(wert, unten, oben):
    wert = float(wert)
    return min(max(wert, unten), oben) if wert == wert else unten


def _kasten(a, r):
    """Mittelwert über (2r+1)², Rand fortgesetzt."""
    return cv2.blur(a, (2 * r + 1, 2 * r + 1), borderType=cv2.BORDER_REPLICATE)


def _groesse(a, breite, hoehe):
    if a.shape == (hoehe, breite):
        return a
    kleiner = breite < a.shape[1]
    return cv2.resize(a, (breite, hoehe), interpolation=cv2.INTER_AREA if kleiner else cv2.INTER_LINEAR)


def _kleiner(a, faktor):
    hoehe, breite = a.shape
    return _groesse(a, -(-breite // faktor), -(-hoehe // faktor))


def _sigma(y):
    """Rauschen des Sensors nach JPEG, an echten Bildern gemessen: wächst mit der Helligkeit."""
    return 1.3 + 0.024 * y


def _bloecke_glaetten(y):
    """Kleine Stufen an den 8x8-Grenzen des JPEG abflachen; echte Kanten sind größer und bleiben."""
    for a in (y, y.T):
        if a.shape[1] < 16:
            continue
        ende = a.shape[1] - 2
        p1, p0 = a[:, 6:ende:8], a[:, 7:ende:8]
        q0, q1 = a[:, 8:ende + 1:8], a[:, 9:ende + 2:8]
        n = min(p1.shape[1], p0.shape[1], q0.shape[1], q1.shape[1])
        p1, p0, q0, q1 = p1[:, :n], p0[:, :n], q0[:, :n], q1[:, :n]
        stufe = q0 - p0
        d = np.clip((4 * stufe + p1 - q1) * 0.125, -3, 3)
        d *= np.clip(2 - np.abs(stufe) * (1 / 8), 0, 1)
        p0 += d
        q0 -= d


class Abgebrochen(Exception):
    """Der Benutzer hat die laufende Arbeit abgebrochen."""


def pruefe_abbruch(abbruch):
    """abbruch: None, threading.Event oder eine Funktion, die True liefert."""
    if abbruch is not None and (abbruch.is_set() if hasattr(abbruch, "is_set") else abbruch()):
        raise Abgebrochen("Abgebrochen.")


def ebenen(bild):
    """-> (Y 0..255, Cb und Cr um 0) als float32, ohne Umweg über RGB, wenn es ein JPEG ist."""
    if hasattr(bild, "draft"):
        bild.draft("YCbCr", None)
    if bild.mode != "YCbCr":
        bild = bild.convert("RGB").convert("YCbCr")
    y, cb, cr = (k.astype(np.float32) for k in cv2.split(np.asarray(bild)))
    cb -= 128
    cr -= 128
    return y, cb, cr


def als_bild(y, cb, cr):
    """Gegenstück zu ebenen()."""
    kanaele = [cv2.convertScaleAbs(np.maximum(a, 0)) for a in (y, cr + 128, cb + 128)]
    return Image.fromarray(cv2.cvtColor(cv2.merge(kanaele), cv2.COLOR_YCrCb2RGB))


class Verbesserer:
    """Verarbeitet die Bilder eines Videostroms der Reihe nach.

    Nicht threadsicher: ein Objekt je Strom, nur aus einem Thread benutzen. Für Einzelbilder ein eigenes nehmen.
    Dauert ein Bild länger als zeitgrenze_ms, entfallen vorübergehend die teuren Schritte (None = nie).
    Defekte JPEGs lösen wie bei Pillow OSError aus.
    """

    def __init__(self, zeitgrenze_ms: float | None = 40):
        self.zeitgrenze_ms = zeitgrenze_ms
        self.sparstufe = 0      # 0 volle Güte, 1 ohne räumliches Entrauschen, 2 auch ohne zeitliches und Schärfe
        self._dauer = 0.0
        self._pause = _SPARPAUSE
        self._warten = 0
        self.zuruecksetzen()

    def zuruecksetzen(self):
        """Gedächtnis löschen, etwa nach einem Verbindungsabriss."""
        self._mittel = None     # (Y, Cb, Cr) zeitlich gemittelt, Farbe in halber Auflösung
        self._anzahl = None     # wie viele Bilder je Bildpunkt gemittelt sind
        self._werte = None      # geglättete Bildstatistik gegen Helligkeitspumpen
        self._letztes = None

    def verarbeite(self, jpeg: bytes, e: Einstellungen) -> Image.Image:
        bild = Image.open(io.BytesIO(jpeg))
        werte = (e.helligkeit, e.kontrast, e.farbe, e.schaerfe, e.rauschen, e.details)
        if (werte == (50, 50, 50, 0, 0, 0) and not e.weissabgleich) or min(bild.size) < KLEINSTE:
            self.zuruecksetzen()
            return self._zoom(bild.convert("RGB"), e)
        beginn = time.perf_counter()
        ergebnis = self._zoom(self._rechnen(*ebenen(bild), jpeg, e), e)
        self._zeit_pruefen((time.perf_counter() - beginn) * 1000)
        return ergebnis

    def verarbeite_folge(self, bild: Image.Image, e: Einstellungen) -> Image.Image:
        """Wie verarbeite(), aber für fertige Bilder eines Videos; ohne Zeitgrenze."""
        self.sparstufe = 0
        if min(bild.size) < KLEINSTE:
            return self._zoom(bild.convert("RGB"), e)
        return self._zoom(self._rechnen(*ebenen(bild), None, e), e)

    def verarbeite_ebenen(self, y, cb, cr, e: Einstellungen) -> Image.Image:
        """Wie verarbeite(), aber für ein schon zusammengerechnetes Einzelbild (siehe ebenen())."""
        self.zuruecksetzen()
        return self._zoom(self._rechnen(y.copy(), cb, cr, None, e), e)

    def _zeit_pruefen(self, ms):
        if self.zeitgrenze_ms is None:
            self.sparstufe = 0
            return
        self._dauer = ms if not self._dauer else 0.8 * self._dauer + 0.2 * min(ms, 4 * self.zeitgrenze_ms)
        self._warten += 1
        if self._dauer > self.zeitgrenze_ms and self._warten >= 8 and self.sparstufe < 2:
            self.sparstufe += 1
            self._dauer, self._warten = 0.0, 0
            self._pause = min(self._pause * 2, 20000)   # immer seltener neu versuchen, sonst flackert die Güte
        elif self.sparstufe and self._warten >= self._pause and self._dauer < 0.6 * self.zeitgrenze_ms:
            self.sparstufe -= 1
            self._dauer, self._warten = 0.0, 0

    def _rechnen(self, y, cb, cr, jpeg, e):
        helligkeit = _grenze(e.helligkeit, 0, 100) / 50 - 1
        kontrast = _grenze(e.kontrast, 0, 100) / 50 - 1
        farbe = _grenze(e.farbe, 0, 100) / 50
        schaerfe = _grenze(e.schaerfe, 0, 100) / 100
        rauschen = _grenze(e.rauschen, 0, 100) / 100
        details = _grenze(e.details, 0, 100) / 100
        hoehe, breite = y.shape

        if self._mittel is not None and self._mittel[0].shape != y.shape:
            self.zuruecksetzen()
        neu = jpeg is None or jpeg != self._letztes     # Standbild: dasselbe Bild nicht mehrfach mitteln
        self._letztes = jpeg
        anzahl = None
        if rauschen:
            if self.sparstufe < 1:
                _bloecke_glaetten(y)
            cb, cr = _kleiner(cb, 2), _kleiner(cr, 2)
            if self.sparstufe < 2:
                y, cb, cr, anzahl = self._zeitlich(y, cb, cr, rauschen, neu)
            else:
                self._mittel = None
            if self.sparstufe < 1:
                y, cb, cr = self._raeumlich(y, cb, cr, rauschen, anzahl)
        else:
            self._mittel = None

        signal = None
        if details or kontrast > 0:
            y, cb, cr, signal = self._beruhigen(y, cb, cr)
        y_alt = y
        y = self._tonwerte(y, cb, cr, helligkeit, kontrast, details, neu, signal)
        if schaerfe and self.sparstufe < 2:
            y = self._schaerfen(y, schaerfe)

        # Farbe im selben Verhältnis wie die Helligkeit verstärken, so bleiben Farbton und Sättigung gleich.
        ch, cbr = cb.shape
        vorher, nachher = _groesse(y_alt, cbr, ch), _groesse(y, cbr, ch)
        if e.weissabgleich:
            licht = np.maximum(vorher - self._werte["schwarz"], 0)
            cb = cb - self._werte["stich_b"] * licht
            cr = cr - self._werte["stich_r"] * licht
        faktor = np.clip(nachher, 0, 255) / np.maximum(vorher, 8)
        np.minimum(faktor, 2.5, out=faktor)   # sonst wird Farbrauschen in Schatten bunt
        faktor *= farbe
        if signal is not None:
            faktor *= 0.3 + 0.7 * _groesse(signal, cbr, ch)     # Farbe im Schwarzen ist nur Rauschen
        cb, cr = (_groesse(c * faktor, breite, hoehe) for c in (cb, cr))
        return als_bild(y, cb, cr)

    def _zeitlich(self, y, cb, cr, staerke, neu):
        """Ruhige Bildpunkte über mehrere Bilder mitteln; wo sich etwas bewegt, gilt sofort das neue Bild."""
        if self._mittel is None:
            self._mittel = (y, cb, cr)
            self._anzahl = np.ones_like(y)
            return y, cb, cr, self._anzahl
        if not neu:
            return *self._mittel, self._anzahl
        my, mb, mr = self._mittel
        dy = y - my
        # Über 5x5 gemittelt verschwindet das Rauschen, eine Bewegung bleibt.
        maß = np.abs(_kasten(dy, 2))
        maß /= _sigma(np.minimum(y, my))
        fern = np.abs(cb - mb) + np.abs(cr - mr)
        maß += np.maximum(_groesse(_kasten(fern, 1), y.shape[1], y.shape[0]) - 4, 0) * 0.25
        ruhe = np.clip(2.0 - maß * 2.0, 0, 1)   # unter 0,5 Sigma ruhig, ab 1 Sigma Bewegung
        if ruhe.mean() < 0.25:                  # Szenenwechsel
            self.zuruecksetzen()
            self._mittel = (y, cb, cr)
            self._anzahl = np.ones_like(y)
            return y, cb, cr, self._anzahl
        anzahl = np.minimum(self._anzahl * ruhe, 1 + 11 * staerke) + 1
        neu_anteil = 1 / anzahl
        my = my + dy * neu_anteil
        klein = _groesse(neu_anteil, cb.shape[1], cb.shape[0])
        self._mittel = (my, mb + (cb - mb) * klein, mr + (cr - mr) * klein)
        self._anzahl = anzahl
        return *self._mittel, anzahl

    @staticmethod
    def _raeumlich(y, cb, cr, staerke, anzahl):
        """Kantenerhaltender Filter (Guided Filter), stärker, wo wenig zeitlich gemittelt wurde."""
        mittel = _kasten(y, 2)
        streuung = _kasten(y * y, 2)
        streuung -= mittel * mittel
        grenze = _sigma(mittel)
        grenze *= grenze
        grenze *= 3.0 * staerke
        grenze /= cv2.sqrt(anzahl)
        a = cv2.max(streuung, 0)
        grenze += a
        grenze += 1e-3
        a /= grenze
        mittel -= cv2.multiply(mittel, a)
        y = cv2.multiply(_kasten(a, 1), y)
        y += _kasten(mittel, 1)
        farbe = []
        for c in (cb, cr):
            m = _kasten(c, 2)
            v = np.maximum(_kasten(c * c, 2) - m * m, 0)
            a = v / (v + 12 * staerke + 1e-3)
            farbe.append(_kasten(a, 1) * (c - m) + m)
        return y, *farbe

    @staticmethod
    def _beruhigen(y, cb, cr):
        """Fast schwarze Flächen vor dem Aufhellen glätten.

        Dort besteht das Bild nur noch aus wenigen Helligkeitsstufen, die JPEG in Blöcken verteilt. Abweichungen
        in der Größe dieser Stufen verschwinden, echte Kanten sind größer und bleiben.
        -> (y, cb, cr, Signal 0..1 in kleiner Auflösung); alles ändert sich stetig, damit nichts umschaltet.
        """
        hoehe, breite = y.shape
        klein = _kleiner(y, max(1, min(4, hoehe, breite)))
        grob = _kasten(_kasten(klein, 4), 4)
        signal = np.clip((grob - 8) / 14, 0, 1)
        signal = signal * signal * (3 - 2 * signal)
        if grob.min() < 26:
            stufe = 4 * np.clip((26 - grob) / 14, 0, 1)
            stufe = _groesse(stufe * stufe, breite, hoehe)
            grund = _groesse(grob, breite, hoehe)
            d = y - grund
            q = d * d
            d *= q
            q += stufe
            q += 1e-6
            d /= q
            d += grund
            y = d
            weich = _groesse(np.clip((26 - grob) / 14, 0, 1), cb.shape[1], cb.shape[0])
            cb, cr = (c + (_kasten(_kasten(c, 6), 6) - c) * weich for c in (cb, cr))
        return y, cb, cr, signal

    def _statistik(self, y, cb, cr, neu):
        """Schwarz, Weiß, Mitte und Farbstich des ganzen Bildes, zeitlich geglättet."""
        faktor = max(1, min(4, *y.shape))
        klein = _kleiner(y, faktor)
        schwarz, mitte, weiss = (float(v) for v in np.percentile(klein, (1, 50, 99.9)))
        b, r = (_groesse(c, klein.shape[1], klein.shape[0]) for c in (cb, cr))
        # Nur fast graue, nicht überstrahlte Flächen verraten den Farbstich des Lichts.
        gewicht = np.clip(1.5 - (np.abs(b) + np.abs(r)) / (0.12 * klein + 4), 0, 1)
        gewicht *= (klein > 24) & (klein < 225)
        licht = np.maximum(klein - schwarz, 0)
        summe = float((gewicht * licht).sum()) + 40.0 * klein.size
        werte = {"schwarz": schwarz, "mitte": mitte, "weiss": weiss,
                 "stich_b": _grenze((gewicht * b).sum() / summe, -0.08, 0.08),
                 "stich_r": _grenze((gewicht * r).sum() / summe, -0.08, 0.08)}
        if self._werte is None:
            self._werte = werte
        elif neu:
            self._werte = {k: v + 0.12 * (werte[k] - v) for k, v in self._werte.items()}

    def _tonwerte(self, y, cb, cr, helligkeit, kontrast, details, neu, signal):
        self._statistik(y, cb, cr, neu)
        w = self._werte
        roh = y
        if kontrast > 0:
            # Umfang spreizen, aber höchstens 2,2-fach: ein leeres, dunkles Bild soll dunkel bleiben.
            spanne = max(w["weiss"] - w["schwarz"], 1)
            steil = 1 + kontrast * (min(max(245 / spanne, 1.15), 2.2) - 1)
            schwarz = kontrast * max(w["schwarz"] - 2, 0)
            y = (y - schwarz) * steil
            mitte = (w["mitte"] - schwarz) * steil
        else:
            y = 128 + (y - 128) * (1 + 0.7 * kontrast) if kontrast else y
            mitte = 128 + (w["mitte"] - 128) * (1 + 0.7 * kontrast)
        if details:
            y = self._schatten(y, mitte, details)
        if signal is not None:
            # Verstärkt wird nur, wo auch Signal ist; sonst würden Rauschen und JPEG-Stufen sichtbar.
            ruhig = roh * (1 + 0.6 * details)
            y -= ruhig
            y *= _groesse(signal, y.shape[1], y.shape[0])
            y += ruhig
        if helligkeit:
            x = np.clip(y, 0, 255) * (1 / 255)
            y = 255 * cv2.pow(x, 2 ** (-1.3 * helligkeit))
        return y

    @staticmethod
    def _schatten(y, mitte, details):
        """Grobe Helligkeit angleichen, Feinheiten erhalten; die kantentreue Grundlage vermeidet Lichthöfe."""
        hoehe, breite = y.shape
        x = np.clip(y, 0, 400) * (1 / 255)
        faktor = max(1, min(4, hoehe, breite))
        klein = _kleiner(x, faktor)
        m = _kasten(_kasten(klein, 4), 4)
        v = np.maximum(_kasten(_kasten(klein * klein, 4), 4) - m * m, 0)
        a = v / (v + 0.004)
        b = m * (1 - a)
        a, b = (_groesse(_kasten(k, 3), breite, hoehe) for k in (a, b))
        grund = np.clip(a * x + b, 0, 1)
        # Kurve g(1+L)/(1+Lg): hebt Schatten, lässt Schwarz und Weiß stehen.
        m = _grenze(mitte / 255, 0.02, 1)
        ziel = 0.28 + 0.24 * details
        hebung = _grenze((ziel - m) / (m * (1 - ziel)), 0.0, 4.5)
        verstaerkung = (1 + hebung) / (1 + hebung * grund)
        # x*v hält das Verhältnis zur Umgebung, der Zusatz betont Feinheiten.
        zusatz = np.subtract(x, grund, out=grund)
        zusatz *= 0.4 * details
        x += zusatz
        x *= verstaerkung
        # Spitzen weich auslaufen lassen statt hart abschneiden.
        hoch = cv2.max(x, 0.75)
        hoch = cv2.divide(-0.0625, hoch - 0.5) + 1      # 0,75 + 0,25*h/(0,25+h) mit h = x - 0,75
        x = np.where(x < 0.75, cv2.max(x, 0), hoch)
        x *= 255
        return x

    @staticmethod
    def _schaerfen(y, staerke):
        """Unscharf maskieren, ohne Rauschen zu verstärken und ohne Säume an harten Kanten."""
        fein = y - _kasten(_kasten(y, 1), 1)
        # weiche Schwelle: um 0,6 + 0,008*y zur Null hin schieben
        schwelle = cv2.addWeighted(y, 0.008, y, 0, 0.6)
        fein -= cv2.max(cv2.min(fein, schwelle), cv2.subtract(0, schwelle))
        fein *= 2.2 * staerke
        # Überschwingen über die Nachbarn hinaus eng begrenzen.
        kern = np.ones((3, 3), np.uint8)
        oben, unten = cv2.dilate(y, kern), cv2.erode(y, kern)
        rand = 1 + 5 * staerke
        fein += y
        oben += rand
        unten -= rand
        return cv2.max(cv2.min(fein, oben), unten)

    @staticmethod
    def _zoom(bild, e):
        zoom = _grenze(e.zoom, 1, 4)
        if zoom == 1:
            return bild
        breite, hoehe = bild.size
        b, h = breite / zoom, hoehe / zoom
        links = _grenze(_grenze(e.x, 0, 1) * breite - b / 2, 0, breite - b)
        oben = _grenze(_grenze(e.y, 0, 1) * hoehe - h / 2, 0, hoehe - h)
        return bild.resize((breite, hoehe), Image.Resampling.LANCZOS, box=(links, oben, links + b, oben + h))
