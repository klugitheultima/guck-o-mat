# Guck-O-Mat

![Guck-O-Mat: Guckt überall rein, weniger App, mehr Durchblick](data/marke/readme.png)

Endoskop am Computer, ganz ohne App. Entwickelt für das KS Tools 550.7560.
Livebild, Fotos und Videos ohne Handy-App. Keine Werbung, keine Telemetrie, kein Internetzugriff.

*[English summary below](#english)*

## Was es kann

![Livebild mit geöffnetem Feld „Bild“](docs/bilder/livebild.png)

**Verbinden und zusehen**
- Wechselt in das WLAN des Endoskops und stellt danach das vorherige WLAN wieder her
- Großes Livebild, drehen, spiegeln, Vollbild, Zoom mit dem Mausrad
- Vorgaben für dunkle Stellen und mehr Schärfe, auf Wunsch mit Feineinstellung
- Zeigt die WLAN-Stärke und sagt Bescheid, wenn das Bild stockt

**Fotos und Videos**
- Fotos im Original der Kamera, dazu auf Wunsch ein „Bestes Foto“, errechnet aus mehreren Bildern
- Videos als MP4 (H.264), immer mit dem unveränderten Kamerabild
- Galerie mit Vorschau, Videos laufen direkt im Programm, Löschen über den Papierkorb

**Nachbearbeiten**, das Original bleibt immer erhalten
- Videos kürzen, aufhellen, in Schwarz-Weiß umwandeln und glätten
- Fotos und Videos mit bis zu 10 beschrifteten Markierungen versehen; im Video folgen sie der Stelle,
  solange sie gut zu erkennen ist

![Markierungen in einem Video](docs/bilder/markieren.png)
![Video kürzen und Farben anpassen](docs/bilder/video-bearbeiten.png)

Die Bilder zeigen künstlich erzeugte Szenen. Hilfe gibt es im Programm mit F1.

## Herunterladen und installieren

Fertige Pakete stehen auf der Seite **Releases** dieses Projekts. Sie bringen alles Nötige mit.

| System | Datei | Stand |
|---|---|---|
| Linux Mint, Ubuntu, Debian | `.deb` (Doppelklick) | Programm unter Linux Mint entwickelt |
| Andere Linux-Systeme | `AppImage` (ausführbar machen, starten) | nicht auf anderen Systemen getestet |
| Windows | Installer oder ZIP | **noch nicht auf echter Hardware getestet** |
| macOS | App | **noch nicht auf echter Hardware getestet** |

macOS ab Version 15. Unter macOS wird das WLAN des Endoskops von Hand in den Systemeinstellungen ausgewählt.

### Aus dem Quelltext starten

Benötigt Python 3.12.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m endoskop
```

Unter Windows heißt der Pfad `.venv\Scripts\python` statt `.venv/bin/python`.

## Bedienung

1. Endoskop einschalten.
2. **Verbinden** drücken. Während der Verbindung hat der Computer über WLAN kein Internet.
3. **Foto** (Leertaste) oder **Video** (Taste R, nochmal drücken zum Beenden).
4. **Trennen** drücken oder das Fenster schließen. Das vorherige WLAN kommt zurück.

War der Computer schon vor dem Start im WLAN des Endoskops, bleibt er auch danach dort.

Klappt das Verbinden nicht, das WLAN des Endoskops von Hand auswählen (beim KS Tools beginnt der
Name mit `KSTOOLS CAM`, Passwort `12345678`) und im Programm **Ich habe das WLAN von Hand verbunden** drücken.
Für andere Modelle gibt es **Anderes WLAN wählen**.

Vollbild: F11, beenden mit Esc. Gespeichert wird im Ordner `Endoskop` unter Bilder und Videos.
Setzt das Bild während einer Aufnahme aus, bleibt im Video das letzte Bild stehen. Nach 30 Sekunden
ohne Bild wird die Aufnahme beendet und gespeichert.

Weitere Startoptionen:

| Option | Zweck |
|---|---|
| `--test` | Testbild statt Kamera, das WLAN bleibt unverändert |
| `--ip ADRESSE` | Adresse der Kamera vorgeben |
| `--protokoll NAME` | Kameraprotokoll vorgeben |
| `--diagnose` | Bericht über eine unbekannte Kamera |
| `--selbsttest` | prüft Bild, Foto, Video, Bearbeiten und Markieren ohne Kamera |

## Geräte

| Gerät | Stand |
|---|---|
| KS Tools 550.7560 | Bilddaten an einem echten Gerät bestätigt: 640x480, etwa 16 Bilder/s. Höhere Auflösungen werden bisher nicht unterstützt. |
| Andere WLAN-Endoskope mit gleichen Protokollen (z. B. aus der inskam-Familie) | könnten funktionieren, nicht getestet |

## Unbekannte Kamera melden

Computer mit dem WLAN der Kamera verbinden und das Programm mit `--diagnose` starten, zum Beispiel:

```sh
guck-o-mat --diagnose          # .deb
python3 -m endoskop --diagnose      # Quelltext
```

Den Textbericht zusammen mit Hersteller und Modell als Issue einstellen. Vorher durchlesen und
entfernen, was nicht öffentlich werden soll, etwa WLAN-Namen.

## Dank

Diese Projekte haben die Protokolle solcher Kameras dokumentiert:

- [haxko/NE3-Scope](https://github.com/haxko/NE3-Scope)
- [n8henrie](https://n8henrie.com/2019/02/reverse-engineering-my-wifi-endoscope-part-1/)
- [ErikAndren/inskam-ypc99](https://github.com/ErikAndren/inskam-ypc99)
- [brettgil/ypc-wifi-endoscope-mac-viewer](https://github.com/brettgil/ypc-wifi-endoscope-mac-viewer)
- [finkspace/earscope-app](https://github.com/finkspace/earscope-app)
- [raunak51299/Endoscope-Hacking](https://github.com/raunak51299/Endoscope-Hacking)

## Rechtliches

[MIT-Lizenz](LICENSE). Das Schriimo-Logo (`data/schriimo.svg`) und das Guck-O-Mat-Logo
(`data/marke/`) sind davon ausgenommen und dürfen ohne Erlaubnis
nicht für andere Projekte verwendet werden. Die Schrift Barlow steht unter der [SIL Open Font License](data/schrift/OFL.txt).

Dieses Projekt steht in keiner Verbindung zu KS Tools oder inskam.
Marken gehören ihren Inhabern.

## English

Simple desktop viewer for WiFi endoscopes, built for the KS Tools 550.7560: live picture with enhancement
and zoom, photos, MP4 recording, a gallery with built-in player, video trimming, and labelled markings that
follow the spot in a video. The user interface is in German. No ads, no telemetry.

- **Download:** `.deb`, AppImage, Windows installer/ZIP and macOS app on the Releases page.
  Windows and macOS have **not been tested on real hardware yet**. On macOS (15 or later), join the camera WiFi manually.
- **From source:** Python 3.12, `pip install -r requirements.txt`, then `python3 -m endoskop`.
- **Devices:** the KS Tools 550.7560 picture stream was confirmed on a real device at 640x480, about 16 fps.
  Higher resolutions are not supported so far. Other scopes using the same protocols may work, but are untested.
- **Unknown camera:** join its WiFi, start the program with `--diagnose` and open an issue with the report.
  Remove anything private first.

MIT license, except for the Schriimo logo (`data/schriimo.svg`) and the Guck-O-Mat logo (`data/marke/`). Barlow font: SIL Open Font License. Not affiliated with KS Tools or inskam. Protocol credits are listed above.
