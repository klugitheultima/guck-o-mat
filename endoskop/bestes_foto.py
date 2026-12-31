"""Bestes Foto aus mehreren Bildern rund um den Auslöser.

Das schärfste Bild gibt Ausschnitt und Inhalt vor. Die übrigen werden darauf ausgerichtet und nur dort
eingerechnet, wo sie dasselbe zeigen: weniger Rauschen, aber keine erfundenen Einzelheiten.
"""
import io
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

import cv2
import numpy as np
from PIL import Image

from .bildverbesserung import KLEINSTE, Einstellungen, Verbesserer, _sigma, als_bild, ebenen, pruefe_abbruch

MINDESTSCHAERFE = 0.7     # gegenüber dem schärfsten Bild, sonst bleibt ein Bild draußen
MINDESTAEHNLICHKEIT = 0.6


class FotoFehler(Exception):
    """Verständliche deutsche Meldung für den Benutzer."""


@dataclass(frozen=True)
class Ergebnis:
    bild: Image.Image
    schaerfster_index: int    # Stelle in der übergebenen Liste
    verwendet: int            # zusammengerechnete Bilder, 1 = nur das schärfste
    hinweis: str


def _oeffnen(jpeg):
    try:
        return ebenen(Image.open(io.BytesIO(jpeg)))
    except Exception:     # beschädigtes Kamerabild
        return None


def schaerfe(y):
    """Schärfemaß; Rauschen wird abgezogen, überstrahlte Stellen und einzelne grelle Kanten zählen nicht."""
    grob = cv2.GaussianBlur(y, (0, 0), 6)
    band = cv2.GaussianBlur(y, (0, 0), 1.2) - cv2.GaussianBlur(y, (0, 0), 2.6)
    # Rauschanteil aus den allerfeinsten Strukturen (Verfahren nach Immerkær)
    kern = np.float32([[1, -2, 1], [-2, 4, -2], [1, -2, 1]]) / 6
    rauschen = float(np.median(np.abs(cv2.filter2D(y, -1, kern)))) / 0.6745
    kraft = (band * band - (0.17 * rauschen) ** 2) / (grob + 16) ** 2
    grell = cv2.dilate((y > 235).astype(np.uint8), np.ones((15, 15), np.uint8))
    kraft[grell > 0] = 0
    hoehe, breite = y.shape
    kacheln = cv2.resize(kraft, (max(1, breite // 32), max(1, hoehe // 32)), interpolation=cv2.INTER_AREA)
    return float(np.sqrt(max(np.minimum(kacheln, np.percentile(kacheln, 90)).mean(), 0)))


def _fuer_ausrichtung(y):
    """Rauscharm und unabhängig von der Beleuchtung, die mit der Kamera wandert."""
    y = cv2.GaussianBlur(y, (0, 0), 1.5)
    grob = cv2.GaussianBlur(y, (0, 0), 20)
    return (y - grob) / (grob + 16)


def _stufen(bild):
    klein = cv2.resize(bild, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    return cv2.resize(klein, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA), klein


def _ausrichten(ziel, bild):
    """-> 2x3-Matrix (Zielpunkt -> Bildpunkt) oder None"""
    hoehe, breite = ziel[0].shape
    fenster = cv2.createHanningWindow((breite, hoehe), cv2.CV_32F)
    (dx, dy), _ = cv2.phaseCorrelate(ziel[0], bild[0], fenster)
    bester = None
    for start in ((dx, dy), (0.0, 0.0)):
        matrix = np.float32([[1, 0, start[0]], [0, 1, start[1]]])
        try:
            # erst starr, dann frei: so läuft die Suche nicht in eine Verzerrung davon
            for art, runden in ((cv2.MOTION_EUCLIDEAN, 60), (cv2.MOTION_AFFINE, 30)):
                guete, matrix = cv2.findTransformECC(
                    ziel[0], bild[0], matrix, art, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, runden, 1e-5),
                    None, 3)
        except cv2.error:
            continue
        if bester is None or guete > bester[0]:
            bester = guete, matrix
        if guete > 0.85:
            break
    if bester is None:
        return None
    matrix = bester[1]
    matrix[:, 2] = matrix[:, 2] * 2 + 0.5 * (matrix[:, 0] + matrix[:, 1] - np.float32([1, 1]))
    try:
        guete, matrix = cv2.findTransformECC(
            ziel[1], bild[1], matrix, cv2.MOTION_AFFINE,
            (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 1e-6), None, 3)
    except cv2.error:
        return None
    groesse = np.linalg.svd(matrix[:, :2], compute_uv=False)
    mitte = np.float32([breite, hoehe, 1])
    weg = np.abs(matrix @ mitte - mitte[:2])
    if guete < MINDESTAEHNLICHKEIT or groesse.min() < 0.8 or groesse.max() > 1.25 \
            or weg[0] > 0.7 * breite or weg[1] > 0.7 * hoehe:
        return None
    matrix[:, 2] = matrix[:, 2] * 2 + 0.5 * (matrix[:, 0] + matrix[:, 1] - np.float32([1, 1]))
    return matrix


def _einpassen(ziel, bild, matrix):
    """-> (Ebenen, Gewicht je Bildpunkt); Gewicht 0, wo das Bild etwas anderes zeigt."""
    hoehe, breite = ziel[0].shape
    art = cv2.WARP_INVERSE_MAP
    y, cb, cr = (cv2.warpAffine(k, matrix, (breite, hoehe), flags=cv2.INTER_LANCZOS4 | art,
                                borderMode=cv2.BORDER_REPLICATE) for k in bild)
    gueltig = cv2.warpAffine(np.ones_like(y), matrix, (breite, hoehe), flags=cv2.INTER_LINEAR | art)
    gueltig = cv2.erode(gueltig, np.ones((7, 7), np.uint8), borderType=cv2.BORDER_REPLICATE)
    # Das Licht sitzt an der Kamera und wandert mit: grobe Helligkeit an das Zielbild angleichen.
    grob = (cv2.GaussianBlur(ziel[0], (0, 0), 24) + 4) / (cv2.GaussianBlur(y, (0, 0), 24) + 4)
    y *= np.clip(grob, 0.8, 1.25)
    sigma = _sigma(ziel[0])
    abstand = y - ziel[0]
    staerke = float(np.median(np.abs(abstand) / sigma)) / 0.6745 / 1.414
    sigma *= min(max(staerke, 0.5), 2.0)
    fremd = np.abs(cv2.blur(abstand, (5, 5))) / sigma
    farbe = np.abs(cv2.blur(cb - ziel[1], (5, 5))) + np.abs(cv2.blur(cr - ziel[2], (5, 5)))
    fremd += np.maximum(farbe - 4, 0) * 0.25
    # Auch die Nachbarschaft eines bewegten Teils aussparen.
    fremd = cv2.dilate(fremd, np.ones((3, 3), np.uint8))
    gewicht = np.clip(2.2 - 1.8 * fremd, 0, 1) * (gueltig > 0.99)
    return (y, cb, cr), gewicht


def bestes_foto(jpegs: list[bytes], einstellungen: Einstellungen | None = None, abbruch=None) -> Ergebnis:
    """Blockiert, für einen eigenen Thread. abbruch wie in bildverbesserung.pruefe_abbruch (löst Abgebrochen aus)."""
    pruefe_abbruch(abbruch)
    with ThreadPoolExecutor(4) as helfer:
        try:
            return _bestes_foto(jpegs, einstellungen, abbruch, helfer)
        finally:
            helfer.shutdown(cancel_futures=True)


def _bestes_foto(jpegs, einstellungen, abbruch, helfer):
    bilder = list(helfer.map(_oeffnen, jpegs))
    brauchbar = [i for i, b in enumerate(bilder) if b is not None]
    if not brauchbar:
        raise FotoFehler("Es gibt kein brauchbares Kamerabild für das Foto.")
    werte = dict(zip(brauchbar, helfer.map(lambda i: schaerfe(bilder[i][0]), brauchbar)))
    bester = max(brauchbar, key=werte.get)
    ziel = bilder[bester]
    pruefe_abbruch(abbruch)

    gleich_gross = [i for i in brauchbar if i != bester and bilder[i][0].shape == ziel[0].shape]
    andere = [i for i in gleich_gross if werte[i] >= MINDESTSCHAERFE * werte[bester]]
    summe, gewichte, verwendet = [k.copy() for k in ziel], np.ones_like(ziel[0]), 1
    if min(ziel[0].shape) >= 64:
        ziel_stufen = _stufen(_fuer_ausrichtung(ziel[0]))

        def rechnen(i):
            pruefe_abbruch(abbruch)
            matrix = _ausrichten(ziel_stufen, _stufen(_fuer_ausrichtung(bilder[i][0])))
            pruefe_abbruch(abbruch)
            return None if matrix is None else _einpassen(ziel, bilder[i], matrix)

        for i, teil in zip(andere, helfer.map(rechnen, andere)):
            pruefe_abbruch(abbruch)
            if teil is None or teil[1].mean() < 0.2:
                continue
            gewicht = teil[1] * min(1.0, werte[i] / max(werte[bester], 1e-9)) ** 2
            for s, k in zip(summe, teil[0]):
                s += k * gewicht
            gewichte += gewicht
            verwendet += 1
    ergebnis = [s / gewichte for s in summe]

    if verwendet > 1:
        hinweis = f"Aus {verwendet} Bildern zusammengerechnet."
    elif len(jpegs) == 1:
        hinweis = "Es lag nur ein Bild vor."
    elif not andere and gleich_gross:
        hinweis = "Die übrigen Bilder waren unscharf. Das schärfste Einzelbild wurde verwendet."
    else:
        hinweis = "Die Bilder ließen sich nicht zur Deckung bringen. Das schärfste Einzelbild wurde verwendet."
    if einstellungen is None or einstellungen == Einstellungen() or min(ziel[0].shape) < KLEINSTE:
        if verwendet == 1:
            bild = Image.open(io.BytesIO(jpegs[bester])).convert("RGB")
        else:
            bild = als_bild(*ergebnis)
    else:
        # Was schon gemittelt ist, muss kaum noch entrauscht werden.
        typisch = float(np.median(gewichte))
        einstellungen = replace(einstellungen, rauschen=round(einstellungen.rauschen / typisch ** 0.5))
        bild = Verbesserer(None).verarbeite_ebenen(*ergebnis, einstellungen)
    return Ergebnis(bild, bester, verwendet, hinweis)
