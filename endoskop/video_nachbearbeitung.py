"""Fertige Videos nachbearbeiten: schneiden, Farbe, drehen, Bewegung beruhigen. Ohne Qt.

Es entsteht immer eine neue Datei, das Original bleibt unberührt. ffmpeg liest und schreibt nur, gerechnet
wird hier; darum sehen Vorschau und Ergebnis gleich aus. Kein Bild wird verworfen, ersetzt oder erfunden.
Die Kamera liefert keinen Ton; Ton in fremden Videos wird nicht übernommen.
"""
import inspect
import io
import math
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from .aufnahme import OHNE_FENSTER, ffmpeg_pfad, umformen
from .bildverbesserung import Abgebrochen, Einstellungen, Verbesserer, pruefe_abbruch

__all__ = ["STUFEN", "Abgebrochen", "Bearbeitung", "VideoFehler", "bild_anwenden", "ruhiger_teil", "streifen",
           "video_bearbeiten", "video_glaetten"]


class VideoFehler(Exception):
    """Verständliche deutsche Meldung für den Benutzer."""


@dataclass(frozen=True)
class _Stufe:
    dauer: float      # so träge folgt das Bild der Kamera, in Sekunden
    zoom: float       # höchstens so viel Rand darf wegfallen
    rauschen: int
    schaerfe: int


STUFEN = {
    "leicht": _Stufe(0.25, 1.06, 25, 15),
    "mittel": _Stufe(0.6, 1.10, 45, 20),
    "stark": _Stufe(1.2, 1.18, 65, 25),
}


@dataclass(frozen=True)
class Bearbeitung:
    """Die Vorgabewerte lassen das Video unverändert."""
    anfang: float = 0.0            # Sekunden im Original
    ende: float | None = None      # None = bis zum Schluss
    schwarzweiss: bool = False     # dann wirken farbe und waerme nicht
    helligkeit: int = 50           # 0..100, 50 = unverändert, gilt für alle vier
    kontrast: int = 50
    farbe: int = 50
    waerme: int = 50               # darunter kühler, darüber wärmer
    glaetten: str | None = None    # Schlüssel aus STUFEN
    drehen: int = 0                # 0, 90, 180, 270 im Uhrzeigersinn
    spiegeln: bool = False         # nach dem Drehen links/rechts


# --- Farbe ---

def _regler(wert):
    return min(max(float(wert), 0), 100) / 50 - 1


@lru_cache(maxsize=8)
def _kurve(helligkeit, kontrast):
    x = np.linspace(0, 1, 256) ** (2 ** (-1.2 * helligkeit))
    if kontrast > 0:
        g = 2 ** (1.2 * kontrast)
        x = np.where(x < 0.5, 0.5 * (2 * x) ** g, 1 - 0.5 * (2 - 2 * x) ** g)
    else:
        x = 0.5 + (x - 0.5) * (1 + 0.8 * kontrast)
    return np.clip(x * 255 + 0.5, 0, 255).astype(np.uint8)


def _farben(rgb, b):
    helligkeit, kontrast, farbe, waerme = (_regler(w) for w in (b.helligkeit, b.kontrast, b.farbe, b.waerme))
    if not (b.schwarzweiss or helligkeit or kontrast or farbe or waerme):
        return rgb
    a = np.asarray(rgb.convert("RGB"))
    if b.schwarzweiss:
        a = cv2.cvtColor(cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    elif farbe or waerme:
        grau = np.array([0.299, 0.587, 0.114])
        m = np.eye(3) * (1 + farbe) - farbe * grau      # Sättigung um die Helligkeit herum
        licht = np.array([1 + 0.25 * waerme, 1, 1 - 0.25 * waerme])
        m = np.diag(licht / (licht @ grau)) @ m         # Grau bleibt dabei gleich hell
        a = cv2.transform(a, m.astype(np.float32))
    if helligkeit or kontrast:
        a = cv2.LUT(a, _kurve(helligkeit, kontrast))
    return Image.fromarray(a)


def bild_anwenden(rgb: Image.Image, b: Bearbeitung) -> Image.Image:
    """Farbe und Ausrichtung eines Bildes, für die Vorschau. Das fertige Video nutzt dieselbe Rechnung."""
    return umformen(_farben(rgb, b), b.drehen, b.spiegeln)


# --- ffmpeg ---

def _ffmpeg():
    pfad = ffmpeg_pfad()
    if not pfad:
        raise VideoFehler("Zum Bearbeiten von Videos fehlt das Programm ffmpeg.")
    return pfad


def _meldung(text):
    klein = text.lower()
    for muster, deutsch in (
            ("no space left", "Der Speicherplatz ist voll."),
            ("not enough space", "Der Speicherplatz ist voll."),
            ("permission denied", "Auf die Datei oder den Ordner darf nicht zugegriffen werden."),
            ("no such file", "Die Datei oder der Ordner wurde nicht gefunden."),
            ("moov atom not found", "Das Video ist unvollständig oder beschädigt."),
            ("invalid data found", "Das Video ist beschädigt oder hat ein unbekanntes Format."),
            ("does not contain any stream", "Die Datei enthält kein Video."),
            ("matches no streams", "Die Datei enthält kein Video.")):
        if muster in klein:
            return deutsch
    zeilen = [z for z in text.strip().splitlines() if z.strip()]
    return "Meldung von ffmpeg: " + zeilen[-1].strip() if zeilen else "ffmpeg wurde unerwartet beendet."


@dataclass(frozen=True)
class _Info:
    dauer: float | None
    rate: str
    fps: float


def _info(quelle):
    if not os.path.isfile(quelle):
        raise VideoFehler("Das Video wurde nicht gefunden.")
    try:
        text = subprocess.run([_ffmpeg(), "-hide_banner", "-i", "file:" + quelle], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
                              creationflags=OHNE_FENSTER).stderr.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as fehler:
        raise VideoFehler(f"ffmpeg konnte nicht gestartet werden: {fehler}") from fehler
    zeile = re.search(r"Stream #\S+.*Video:.*", text)
    if not zeile:
        raise VideoFehler("Das Video kann nicht gelesen werden. " + (
            "Die Datei enthält kein Video." if "Duration" in text else _meldung(text)))
    dauer = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    dauer = int(dauer[1]) * 3600 + int(dauer[2]) * 60 + float(dauer[3]) if dauer else None
    werte = [float(z) * (1000 if k else 1) for z, k in re.findall(r"([\d.]+)(k?) (?:tbr|fps)", zeile[0])]
    fps = max([w for w in werte if 1 <= w <= 120], default=30.0)
    # ffmpeg rundet in der Anzeige: 29.97 steht für 30000/1001
    for nenner in (1, 1001):
        ganz = round(fps * nenner / 1000) * 1000 if nenner == 1001 else round(fps)
        if abs(ganz / nenner - fps) < 0.006:
            return _Info(dauer, f"{ganz}/{nenner}", ganz / nenner)
    return _Info(dauer, f"{fps:.6g}", fps)


class _Leser:
    """Liefert die Bilder eines Abschnitts mit fester Rate als RGB-Feld."""

    def __init__(self, quelle, info, erstes=0, anzahl=None, filter_=""):
        self._fehler = tempfile.TemporaryFile()
        # Ein halbes Bild früher ansetzen: so entscheidet kein Rundungsfehler über das erste Bild.
        sprung = ["-ss", f"{(erstes - 0.5) / info.fps:.6f}"] if erstes > 0 else []
        grenze = ["-frames:v", str(anzahl)] if anzahl is not None else []
        kette = f"setpts=PTS-STARTPTS,fps={info.rate}{filter_},scale=flags=bicubic+accurate_rnd+full_chroma_int"
        try:
            self._prozess = subprocess.Popen(
                [_ffmpeg(), "-hide_banner", "-loglevel", "error", *sprung, "-i", "file:" + quelle, "-map", "0:v:0",
                 "-an", "-vf", kette, *grenze, "-pix_fmt", "rgb24", "-f", "image2pipe", "-c:v", "ppm", "-"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._fehler, creationflags=OHNE_FENSTER)
        except OSError as fehler:
            self._fehler.close()
            raise VideoFehler(f"ffmpeg konnte nicht gestartet werden: {fehler}") from fehler

    def __iter__(self):
        strom = self._prozess.stdout
        while kopf := strom.readline():
            masse = strom.readline().split()
            strom.readline()
            if kopf != b"P6\n" or len(masse) != 2:
                raise VideoFehler("Das Video kann nicht gelesen werden.")
            breite, hoehe = map(int, masse)
            roh = strom.read(breite * hoehe * 3)
            if len(roh) < breite * hoehe * 3:
                break
            yield np.frombuffer(roh, np.uint8).reshape(hoehe, breite, 3)
        if self._prozess.wait() != 0:
            self._fehler.seek(0)
            raise VideoFehler("Das Video kann nicht gelesen werden. "
                              + _meldung(self._fehler.read().decode("utf-8", "replace")))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        _beenden(self._prozess)
        self._prozess.stdout.close()
        self._fehler.close()


class _Schreiber:
    def __init__(self, pfad, rate):
        self._pfad, self._rate = pfad, rate
        self._prozess = self._groesse = None
        self._fehler = tempfile.TemporaryFile()

    def bild(self, a):
        a = a[:a.shape[0] // 2 * 2, :a.shape[1] // 2 * 2]    # H.264 braucht gerade Maße
        try:
            if self._prozess is None:
                self._groesse = a.shape
                self._prozess = subprocess.Popen(
                    [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                     "-s", f"{a.shape[1]}x{a.shape[0]}", "-framerate", self._rate, "-i", "-", "-an",
                     "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_inp,"
                            "format=yuv420p",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-g", "60",
                     "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                     "-movflags", "+faststart", "-f", "mp4", "file:" + self._pfad],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._fehler,
                    creationflags=OHNE_FENSTER)
            if a.shape != self._groesse:
                raise VideoFehler("Die Bildgröße wechselt mitten im Video.")
            self._prozess.stdin.write(np.ascontiguousarray(a))
        except OSError as fehler:
            self._melden(fehler)

    def _melden(self, fehler=None):
        if self._prozess:
            try:
                self._prozess.wait(10)
            except subprocess.TimeoutExpired:
                pass
        self._fehler.seek(0)
        text = self._fehler.read().decode("utf-8", "replace") or str(fehler or "")
        raise VideoFehler("Das Video konnte nicht gespeichert werden. " + _meldung(text)) from fehler

    def fertig(self):
        try:
            self._prozess.stdin.close()
        except OSError as fehler:
            self._melden(fehler)
        if self._prozess.wait() != 0:
            self._melden()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self._prozess:
            _beenden(self._prozess)
            try:
                self._prozess.stdin.close()
            except OSError:
                pass
        self._fehler.close()


def _beenden(prozess):
    if prozess.poll() is None:
        prozess.kill()
    prozess.wait()


# --- Kamerabewegung ---

def _grau(rgb):
    """Rauscharm, ohne die Lichtverteilung der LEDs, die an der Kamera hängt."""
    g = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 1.5)
    grob = cv2.blur(g, (61, 61))
    return cv2.convertScaleAbs(cv2.max((g - grob) / (grob + 16) * 220 + 128, 0))


def _verfolgen(alt, neu, punkte):
    """Grobe Bewegung aus einzelnen Punkten, auch bei großen Sprüngen; 2x3-Matrix oder None"""
    if punkte is None or len(punkte) < 12:
        return None
    art = dict(winSize=(21, 21), maxLevel=4)
    p, ok, _ = cv2.calcOpticalFlowPyrLK(alt, neu, punkte, None, **art)
    if p is None:
        return None
    zurueck, ok2, _ = cv2.calcOpticalFlowPyrLK(neu, alt, p, None, **art)
    gut = (ok.ravel() == 1) & (ok2.ravel() == 1) & (np.abs(zurueck - punkte).reshape(-1, 2).max(1) < 0.7)
    if gut.sum() < 10:
        return None
    m, treffer = cv2.estimateAffinePartial2D(punkte[gut], p[gut], method=cv2.RANSAC, ransacReprojThreshold=1.0)
    return m if m is not None and treffer.sum() >= max(10, 0.4 * len(gut)) else None


def _schritt(alt, neu, punkte):
    """-> 3x3-Matrix (Punkt in neu -> Punkt in alt) oder None, wenn nicht sicher bestimmbar"""
    still = float(np.corrcoef(alt.ravel()[::3], neu.ravel()[::3])[0, 1]) if alt.std() and neu.std() else 0.0
    if still > 0.9995:      # wiederholtes Bild
        return np.eye(3)
    grob = _verfolgen(alt, neu, punkte)
    # Punkte zittern bei kontrastarmen Bildern; der Abgleich der ganzen Fläche ist viel genauer.
    genau = None
    if min(alt.shape) >= 32:
        ende = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 25, 1e-5)
        for start in ([grob] if grob is not None else []) + [np.eye(2, 3)]:
            try:
                guete, m = cv2.findTransformECC(alt, neu, start.astype(np.float32), cv2.MOTION_AFFINE, ende, None, 5)
            except cv2.error:
                continue
            if guete > 0.6:
                # Erklärt Stillstand das Bild fast genauso gut, ist die gemessene Bewegung nur Rauschen.
                # Geglättet wie in findTransformECC, sonst zählt schon die Interpolation als Verbesserung.
                a, n = (cv2.GaussianBlur(k, (5, 5), 0)[8:-8, 8:-8].ravel() for k in (alt, neu))
                still = float(np.corrcoef(a, n)[0, 1])
                ecken = np.float64([[0, 0, 1], [alt.shape[1], 0, 1], [0, alt.shape[0], 1], [*alt.shape[::-1], 1]]).T
                weg = np.hypot(*(m @ ecken - ecken[:2])).mean()
                if 1 - still < 1.15 * (1 - guete) or (guete < 0.98 and weg < 0.4):
                    return np.eye(3)
                genau = m
                break
    m = genau if genau is not None else grob
    if m is None:
        return None
    # auf Drehung, Maßstab und Verschiebung beschränken, bezogen auf die Bildmitte
    mitte = np.array([(alt.shape[1] - 1) / 2, (alt.shape[0] - 1) / 2])
    ziel = m[:, :2] @ mitte + m[:, 2]
    a, b = (m[0, 0] + m[1, 1]) / 2, (m[1, 0] - m[0, 1]) / 2
    if not 0.8 < math.hypot(a, b) < 1.25:
        return None
    dreh = np.array([[a, -b], [b, a]])
    return np.linalg.inv(np.vstack([np.column_stack([dreh, ziel - dreh @ mitte]), [0, 0, 1]]))


def _analysieren(bilder, breite_max=320):
    """-> (Schritte je Bild gegenüber dem Vorbild in Originalpixeln oder None, (Höhe, Breite))

    Ist ein Bild zu unscharf, wird vom letzten brauchbaren aus weitergemessen und der Weg dazwischen aufgeteilt.
    """
    schritte, form = [], None
    alt = punkte = None
    offen = 0
    for rgb in bilder:
        form = rgb.shape[:2]
        faktor = min(1.0, breite_max / form[1])
        klein = cv2.resize(rgb, None, fx=faktor, fy=faktor, interpolation=cv2.INTER_AREA) if faktor < 1 else rgb
        neu = _grau(klein)
        if alt is None:
            schritte.append(np.eye(3))
        else:
            m = _schritt(alt, neu, punkte)
            if m is None and offen < 8:
                schritte.append(None)
                offen += 1
                continue
            if m is not None:
                m[:2, 2] /= faktor
                teil = _anteil(m, 1 / (offen + 1))
                for k in range(offen):
                    schritte[-1 - k] = teil
                schritte.append(teil)
            else:
                schritte.append(None)
        offen = 0
        alt = neu
        punkte = cv2.goodFeaturesToTrack(neu, 250, 0.02, 8)
    return schritte, form


def _anteil(m, t):
    """Den t-ten Teil einer Ähnlichkeitsabbildung, mehrfach angewendet ergibt er wieder das Ganze."""
    if t == 1:
        return m
    a, b = complex(m[0, 0], m[1, 0]), complex(m[0, 2], m[1, 2])
    n = a ** t
    v = b * t if abs(a - 1) < 1e-9 else b * (n - 1) / (a - 1)
    return np.array([[n.real, -n.imag, v.real], [n.imag, n.real, v.imag], [0, 0, 1]])


def _gauss(werte, sigma):
    r = min(int(3 * sigma) + 1, 400)
    kern = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    # am Rand punktgespiegelt fortsetzen, sonst ruckt das Bild an Anfang und Ende
    n = len(werte)
    i = np.arange(-r, n + r)
    if n == 1:
        return werte.copy()
    periode = 2 * (n - 1)
    j = np.mod(i, periode)
    j = np.where(j >= n, periode - j, j)
    gespiegelt = werte[j]
    gespiegelt = np.where(i < 0, 2 * werte[0] - gespiegelt, gespiegelt)
    gespiegelt = np.where(i >= n, 2 * werte[-1] - gespiegelt, gespiegelt)
    return np.convolve(gespiegelt, kern / kern.sum(), "valid")


def _ausgleich(schritte, form, stufe, fps):
    """-> je Bild eine 3x3-Matrix (Punkt im Bild -> Punkt im beruhigten Bild) samt Zoom"""
    hoehe, breite = form
    mitte = np.array([[1, 0, (breite - 1) / 2], [0, 1, (hoehe - 1) / 2], [0, 0, 1]])
    zurueck = np.linalg.inv(mitte)
    weg, ort = [], np.eye(3)
    for s in schritte:
        if s is not None:
            ort = ort @ (zurueck @ s @ mitte)
        weg.append(ort)
    weg = np.array(weg)
    bahn = np.stack([weg[:, 0, 2], weg[:, 1, 2], np.unwrap(np.arctan2(weg[:, 1, 0], weg[:, 0, 0])),
                     np.log(np.hypot(weg[:, 0, 0], weg[:, 1, 0]))], 1)
    glatt = np.stack([_gauss(k, stufe.dauer * fps) for k in bahn.T], 1)
    # Abweichung vom ruhigen Weg, ausgedrückt im ruhigen Bild
    c, s = np.cos(-glatt[:, 2]), np.sin(-glatt[:, 2])
    dx, dy = (bahn[:, :2] - glatt[:, :2]).T
    masstab = np.exp(-glatt[:, 3])
    abweichung = np.stack([masstab * (c * dx - s * dy), masstab * (s * dx + c * dy),
                           bahn[:, 2] - glatt[:, 2], bahn[:, 3] - glatt[:, 3]], 1)

    def matrix(a, zoom):
        k = zoom * math.exp(a[3])
        c, s = k * math.cos(a[2]), k * math.sin(a[2])
        return np.array([[c, -s, zoom * a[0]], [s, c, zoom * a[1]], [0, 0, 1]])

    ecken = np.array([[-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]]) * [breite / 2, hoehe / 2, 1]
    halb = np.array([breite, hoehe]) / 2 + 0.01

    def anteil(a, zoom):
        """Wie viel vom Ausgleich möglich ist, ohne dass ein schwarzer Rand ins Bild kommt."""
        unten, oben = 0.0, 1.0
        for versuch in (1.0, *[None] * 7):
            t = versuch if versuch is not None else (unten + oben) / 2
            q = np.linalg.solve(matrix(a * t, zoom), ecken.T)[:2].T
            if (np.abs(q) <= halb).all():
                unten = t
                if t == 1:
                    break
            else:
                oben = t
        return unten

    for zoom in np.linspace(1 + (stufe.zoom - 1) / 4, stufe.zoom, 4):
        teile = np.array([anteil(a, zoom) for a in abweichung])
        if (teile >= 1).mean() > 0.97:
            break
    # Grenzen weich einblenden; das Minimum der Umgebung hält dabei jeden Einzelwert ein.
    r = max(1, round(0.25 * fps))
    p = np.pad(teile, 2 * r, mode="edge")
    p = np.lib.stride_tricks.sliding_window_view(p, 2 * r + 1).min(1)
    teile = np.lib.stride_tricks.sliding_window_view(p, 2 * r + 1).mean(1)
    return [mitte @ matrix(a * t, zoom) @ zurueck for a, t in zip(abweichung, teile)]


def _drehmatrix(breite, hoehe, drehen, spiegeln):
    """Bildpunkt vor -> nach umformen()"""
    m = {90: [[0, -1, hoehe - 1], [1, 0, 0], [0, 0, 1]], 180: [[-1, 0, breite - 1], [0, -1, hoehe - 1], [0, 0, 1]],
         270: [[0, 1, 0], [-1, 0, breite - 1], [0, 0, 1]]}.get(drehen % 360, np.eye(3))
    m = np.array(m, float)
    if spiegeln:
        neue_breite = hoehe if drehen % 180 else breite
        m = np.array([[-1, 0, neue_breite - 1], [0, 1, 0], [0, 0, 1.0]]) @ m
    return m


# --- Bearbeiten ---

def _abschnitt(b, info):
    """-> (erstes Bild, Anzahl oder None)"""
    if not math.isfinite(b.anfang) or b.anfang < 0 or (b.ende is not None and not math.isfinite(b.ende)):
        raise VideoFehler("Anfang oder Ende des Ausschnitts ist ungültig.")
    if b.ende is not None and b.ende <= b.anfang:
        raise VideoFehler("Das Ende muss nach dem Anfang liegen.")
    if info.dauer is not None and b.anfang >= info.dauer:
        raise VideoFehler("Der Anfang liegt hinter dem Ende des Videos.")
    erstes = round(b.anfang * info.fps)
    gesamt = max(1, round(info.dauer * info.fps)) if info.dauer is not None else None
    if gesamt is not None:
        erstes = min(erstes, gesamt - 1)
    if b.ende is None or (info.dauer is not None and b.ende >= info.dauer):
        return erstes, None, gesamt - erstes if gesamt is not None else None
    anzahl = max(1, round(b.ende * info.fps) - erstes)
    return erstes, anzahl, anzahl


def _nimmt_ausrichtung(funktion):
    try:
        werte = inspect.signature(funktion).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "ausrichtung" or p.kind is p.VAR_KEYWORD for p in werte)


def video_bearbeiten(quelle, ziel, b: Bearbeitung, fortschritt=None, abbruch=None, ueberlagerung=None):
    """Schreibt das bearbeitete Video nach ziel. Blockiert, für einen eigenen Thread.

    fortschritt(0..1); abbruch: Event oder Funktion, löst Abgebrochen aus. Sonst VideoFehler.
    ueberlagerung(bild, quellzeit) -> bild zeichnet Markierungen nach der Farbkorrektur in das Bild. Ist gedreht
    oder gespiegelt und nimmt die Funktion ausrichtung=(drehen, spiegeln) an, bekommt sie das fertig ausgerichtete
    Bild, damit Schrift lesbar bleibt. Beim Glätten wandern die Markierungen mit dem Bildinhalt.
    ziel darf fehlen oder leer sein (Platzhalter); eine Datei mit Inhalt wird nie überschrieben.
    """
    quelle, ziel = os.path.abspath(quelle), os.path.abspath(ziel)
    if b.glaetten is not None and b.glaetten not in STUFEN:
        raise VideoFehler(f"Unbekannte Stufe zum Glätten: {b.glaetten}")
    if b.drehen % 90:
        raise VideoFehler("Drehen geht nur in Schritten von 90 Grad.")
    if os.path.exists(ziel):
        if os.path.samefile(quelle, ziel) if os.path.exists(quelle) else False:
            raise VideoFehler("Das Original wird nicht überschrieben. Bitte einen anderen Namen wählen.")
        if os.path.getsize(ziel):
            raise VideoFehler("Unter diesem Namen gibt es schon eine Datei.")
    teil = None
    fertig = False
    try:
        info = _info(quelle)
        abschnitt = _abschnitt(b, info)
        pruefe_abbruch(abbruch)
        try:
            griff, teil = tempfile.mkstemp(".mp4.teil", ".endoskop_", os.path.dirname(ziel))
            os.close(griff)
        except OSError as fehler:
            raise VideoFehler(f"Im Zielordner kann nicht gespeichert werden: {fehler.strerror}") from fehler
        _rechnen(quelle, teil, b, info, abschnitt, fortschritt or (lambda _: None), abbruch, ueberlagerung)
        pruefe_abbruch(abbruch)
        try:
            maske = os.umask(0)
            os.umask(maske)
            os.chmod(teil, 0o666 & ~maske)    # mkstemp vergibt nur Rechte für den Besitzer
            os.replace(teil, ziel)
        except OSError as fehler:
            raise VideoFehler(f"Das Video konnte nicht gespeichert werden: {fehler.strerror}") from fehler
        fertig = True
    finally:
        if not fertig:
            for pfad in (teil, ziel):
                try:
                    if pfad and (pfad == teil or os.path.getsize(pfad) == 0):
                        os.unlink(pfad)
                except OSError:
                    pass
    if fortschritt:
        fortschritt(1.0)


def _rechnen(quelle, teil, b, info, abschnitt, fortschritt, abbruch, ueberlagerung):
    erstes, anzahl, erwartet = abschnitt
    stufe = STUFEN.get(b.glaetten)
    messanteil = 0.25 if stufe else 0.0

    def melden(i, von, bis):
        pruefe_abbruch(abbruch)
        if erwartet and i % 5 == 0:
            fortschritt(von + (bis - von) * min(i / erwartet, 1) * 0.99)

    def begleitet(leser, von, bis):
        for i, a in enumerate(leser):
            melden(i, von, bis)
            yield a

    ausgleich = None
    if stufe:
        # Nur der Ausschnitt zählt: das Gewackel davor und danach soll den Weg nicht verziehen.
        with _Leser(quelle, info, erstes, anzahl) as leser:
            schritte, form = _analysieren(begleitet(leser, 0, messanteil))
        if schritte:
            ausgleich = _ausgleich(schritte, form, stufe, info.fps)
        verbesserer = Verbesserer(None)
        verbesserung = Einstellungen(rauschen=stufe.rauschen, schaerfe=stufe.schaerfe)

    gewendet = bool(b.drehen % 360 or b.spiegeln)
    danach = gewendet and ueberlagerung and _nimmt_ausrichtung(ueberlagerung)
    zahl = 0
    with _Leser(quelle, info, erstes, anzahl) as leser, _Schreiber(teil, info.rate) as schreiber:
        for i, a in enumerate(begleitet(leser, messanteil, 1)):
            hoehe, breite = a.shape[:2]
            bild = Image.fromarray(a)
            if stufe:
                bild = verbesserer.verarbeite_folge(bild, verbesserung)
            bild = _farben(bild, b)
            zeit = (erstes + i) / info.fps
            if ueberlagerung and not danach:
                bild = ueberlagerung(bild, zeit)
            bild = umformen(bild, b.drehen, b.spiegeln)
            if danach:
                bild = ueberlagerung(bild, zeit, ausrichtung=(b.drehen, b.spiegeln))
            a = np.asarray(bild.convert("RGB"))
            if ausgleich:
                m = ausgleich[min(i, len(ausgleich) - 1)]
                if gewendet:
                    w = _drehmatrix(breite, hoehe, b.drehen, b.spiegeln)
                    m = w @ m @ np.linalg.inv(w)
                a = cv2.warpAffine(a, m[:2], (a.shape[1], a.shape[0]), flags=cv2.INTER_CUBIC,
                                   borderMode=cv2.BORDER_REPLICATE)
            schreiber.bild(a)
            zahl += 1
        if not zahl:
            raise VideoFehler("In diesem Ausschnitt ist kein Bild.")
        schreiber.fertig()


def video_glaetten(quelle, ziel, stufe="mittel", fortschritt=None, abbruch=None):
    """Bewegung beruhigen, mäßig entrauschen und schärfen. Dauer und Bildzahl bleiben gleich."""
    video_bearbeiten(quelle, ziel, Bearbeitung(glaetten=stufe), fortschritt, abbruch)


# --- Zeitleiste ---

def streifen(quelle, anzahl, hoehe) -> list[Image.Image]:
    """Gleichmäßig verteilte kleine Bilder für die Zeitleiste; weniger als anzahl nur bei defekten Videos."""
    info = _info(quelle)
    ffmpeg = _ffmpeg()
    dauer = info.dauer or 0

    def eines(i):
        zeit = max(0.0, min(dauer * (i + 0.5) / anzahl, dauer - 1.5 / info.fps))
        lauf = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "2", "-ss", f"{zeit:.3f}",
             "-i", "file:" + quelle, "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale=-2:{max(2, int(hoehe))}",
             "-pix_fmt", "rgb24", "-f", "image2pipe", "-c:v", "ppm", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
            creationflags=OHNE_FENSTER)
        try:
            return Image.open(io.BytesIO(lauf.stdout)).convert("RGB")
        except OSError:
            return None

    if anzahl < 1:
        return []
    with ThreadPoolExecutor(4) as helfer:
        try:
            return [b for b in helfer.map(eines, range(anzahl)) if b]
        except (OSError, subprocess.SubprocessError) as fehler:
            raise VideoFehler("Die Vorschaubilder konnten nicht gelesen werden.") from fehler


def ruhiger_teil(quelle, abbruch=None) -> tuple[float, float] | None:
    """Vorschlag für die Schnittmarken: der längste ruhige Teil (Sekunden) oder None, wenn keiner klar hervorsticht."""
    info = _info(quelle)

    def alle(leser):
        for a in leser:
            pruefe_abbruch(abbruch)
            yield a

    with _Leser(quelle, info, filter_=",scale=320:-2") as leser:
        schritte, form = _analysieren(alle(leser))
    if len(schritte) < 3 * info.fps:
        return None
    hoehe, breite = form
    ecken = np.array([[0, 0, 1], [breite, 0, 1], [0, hoehe, 1], [breite, hoehe, 1]], float).T
    # Weg der Bildecken in Bilddiagonalen je Sekunde; nicht messbar heißt: starke Bewegung
    tempo = np.array([0.5 if s is None else min(0.5, np.hypot(*((s @ ecken - ecken)[:2])).mean()
                                                / math.hypot(breite, hoehe) * info.fps) for s in schritte])
    r = max(1, round(0.4 * info.fps))
    glatt = np.convolve(np.pad(tempo, r, mode="edge"), np.ones(2 * r + 1) / (2 * r + 1), "valid")
    ruhig = np.concatenate([[False], glatt < 0.05, [False]]).astype(int)
    wechsel = np.flatnonzero(np.diff(ruhig)).reshape(-1, 2)
    if not len(wechsel):
        return None
    a, e = max(wechsel, key=lambda w: w[1] - w[0])
    rest = np.concatenate([tempo[:a], tempo[e:]])
    if e - a < 2 * info.fps or len(rest) < info.fps or rest.mean() < 3 * max(tempo[a:e].mean(), 0.01):
        return None
    return a / info.fps, e / info.fps
