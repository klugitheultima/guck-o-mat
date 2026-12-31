"""Prüft ein fertiges Paket ohne Kamera: Testbild, Foto, Video und Abspielen über die echte Oberfläche."""
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback


def _warte(app, bedingung, sekunden, was):
    ende = time.monotonic() + sekunden
    while not bedingung():
        if time.monotonic() > ende:
            raise RuntimeError(f"Zeit abgelaufen: {was}")
        app.processEvents()
        time.sleep(0.01)


def _pruefen(ordner):
    from PIL import Image
    from .app import Fenster, programm
    from .aufnahme import OHNE_FENSTER, ffmpeg_pfad
    from .markierungen import Markierung

    app = programm()
    fotos, videos = os.path.join(ordner, "Fotos"), os.path.join(ordner, "Videos")
    fenster = Fenster(test=True, foto_ordner=fotos, video_ordner=videos,
                      einstellungen=os.path.join(ordner, "einstellungen.ini"))
    # Dialoge würden ohne Benutzer ewig warten.
    meldungen = []
    fenster._fehler = lambda titel, text: meldungen.append(f"{titel}: {text}")
    fenster.show()
    try:
        fenster.verbinden()
        _warte(app, lambda: fenster.bild_da, 15, "Testbild")
        print("Testbild: in Ordnung")

        fenster.foto()
        _warte(app, lambda: meldungen or "Foto gespeichert" in fenster.kurz_text, 10, "Foto")
        if meldungen:
            raise RuntimeError(meldungen[0])
        foto = next(os.path.join(fotos, n) for n in sorted(os.listdir(fotos), key=len))
        with Image.open(foto) as bild:
            bild.load()
            print(f"Foto: in Ordnung ({bild.width}x{bild.height})")

        fenster.bildfeld.waehle("Dunkle Stellen")
        time.sleep(1.1)                # neuer Zeitstempel im Dateinamen
        fenster.foto()
        _warte(app, lambda: any("_bestes-foto" in n for n in os.listdir(fotos))
               and not any(f.is_alive() for f in fenster.bote.faeden), 20, "Bestes Foto")
        fenster.bildfeld.waehle("Original")
        print("Bild verbessern und Bestes Foto: in Ordnung")

        fenster.aufnahme_umschalten()
        aufnahme = fenster.aufnahme
        if aufnahme is None:
            raise RuntimeError(meldungen[0] if meldungen else "Aufnahme startet nicht")
        _warte(app, lambda: aufnahme.dauer >= 3 or aufnahme.fehler, 20, "Aufnahme")
        fenster.aufnahme_umschalten()
        _warte(app, lambda: aufnahme not in fenster.aufnahmen_offen, 40, "Video speichern")
        if aufnahme.fehler:
            raise RuntimeError(aufnahme.fehler)
        ergebnis = subprocess.run([ffmpeg_pfad(), "-hide_banner", "-i", aufnahme.pfad, "-f", "null", "-"],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=60,
                                  creationflags=OHNE_FENSTER)
        laenge = re.search(r"Duration: (\d+):(\d+):([\d.]+)", ergebnis.stderr)
        if ergebnis.returncode or not laenge:
            raise RuntimeError("Video nicht lesbar:\n" + ergebnis.stderr[-1000:])
        sekunden = int(laenge[1]) * 3600 + int(laenge[2]) * 60 + float(laenge[3])
        if abs(sekunden - aufnahme.dauer) > 0.3:
            raise RuntimeError(f"Video {sekunden:.2f} s statt {aufnahme.dauer:.2f} s")
        print(f"Video: in Ordnung ({sekunden:.2f} s, echte Zeit {aufnahme.dauer:.2f} s)")

        fenster.zeige_galerie()
        betrachter = fenster.galerie.betrachter
        fenster.galerie.filtern("video")
        fenster.galerie.raster.setCurrentRow(0)
        fenster.galerie.oeffne_auswahl()
        _warte(app, lambda: betrachter.bilder_gezeigt or betrachter.k_extern.isVisible(), 15, "Video abspielen")
        if not betrachter.bilder_gezeigt:
            raise RuntimeError("Abspielen: " + betrachter.flaeche.text)
        print("Abspielen im Programm: in Ordnung")

        betrachter.k_bearbeiten.click()
        bank = fenster.galerie.werkbank
        _warte(app, lambda: bank.streifen.dauer and bank.roh is not None, 15, "Video zum Bearbeiten öffnen")
        bank.streifen.setze_griff("anfang", 1.0)
        bank.streifen.setze_griff("ende", 2.0)
        # Ohne Verfolgen speichern: das Programm muss es dann selbst nachholen.
        stelle = Markierung.neu("kreis", [(0.5, 0.9), (0.6, 0.9)], "Test")
        bank.marken.marken = [stelle]
        bank.marken._gesichert()
        bank.speichern()
        _warte(app, lambda: bank.abbruch is None, 60, "Bearbeitetes Video speichern")
        neu = betrachter.pfad or ""
        _warte(app, lambda: betrachter.bilder_gezeigt, 15, "Bearbeitetes Video abspielen")
        if "_bearbeitet" not in neu or abs(betrachter.player.dauer - 1) > 0.1:
            raise RuntimeError(f"Bearbeitetes Video stimmt nicht: {betrachter.player.dauer:.2f} s statt 1 s")
        if not bank.marken.marken:
            raise RuntimeError("Die Markierung ist verloren gegangen")
        print("Video kürzen, markieren und verfolgen: in Ordnung")
    finally:
        fenster.close()
        _warte(app, lambda: fenster.fertig, 40, "Beenden")


def selbsttest():
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY")
                                                 or os.environ.get("WAYLAND_DISPLAY")):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as ordner:
            _pruefen(ordner)
    except Exception:
        traceback.print_exc()
        print("Selbsttest FEHLGESCHLAGEN")
        return 1
    print("Selbsttest bestanden")
    return 0
