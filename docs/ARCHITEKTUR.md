# Architektur

Einfaches Linux-Programm (Ziel: Linux Mint, Python 3.12) für WLAN-Endoskope der inskam-Familie, zuerst
KS Tools 550.7560 (WLAN `KSTOOLS CAM`, Passwort `12345678`, laut Handbuch bis 1600x1200, 30 fps).
Lizenz MIT. Keine Werbung, keine Telemetrie, kein Internetzugriff.

Plattformen: Linux und Windows sind Pflicht, macOS nach Möglichkeit. Ein gemeinsamer Code.
Abhängigkeiten: PySide6 (Qt), Pillow, ffmpeg über `imageio-ffmpeg`. Backend nur Standardbibliothek + Pillow.
Start mit `python3 -m endoskop`. Auslieferung mit PyInstaller: .deb, AppImage, Windows-Installer und ZIP, macOS-App.
Fertige Pakete bringen alles mit, der Nutzer installiert nichts nach.

WLAN: Linux `nmcli`, Windows `netsh wlan`, macOS von Hand verbinden (Hinweis in der Oberfläche).
`wlan.py` wählt die Umsetzung nach `sys.platform`. Kann eine Plattform nicht selbst verbinden, kommt WlanFehler mit Anleitung.
Unterprozesse unter Windows immer ohne Konsolenfenster (CREATE_NO_WINDOW).
Ist die Kamera schon erreichbar (TCP 192.168.31.1:8080), wird das WLAN nicht angefasst.

## Module
- `endoskop/protokolle.py`: Kamerafamilien, reine Parser/Assembler getrennt von den Sockets
- `endoskop/kamera.py`: Thread, Erkennung, Verbindungsüberwachung
- `endoskop/wlan.py`: WLAN je Betriebssystem
- `endoskop/griff.py`: Tasten am Griff, Akku, Modell (UDP 20000)
- `endoskop/diagnose.py`: `python3 -m endoskop.diagnose`, Textbericht für unbekannte Kameras
- `endoskop/aufnahme.py`: Fotos und Videos
- `endoskop/app.py`, `endoskop/__main__.py`: Qt-Oberfläche
- `packaging/`, `.github/workflows/`: Pakete für alle Systeme
- `tests/`: unittest, `python3 -m unittest discover -s tests`

## Schnittstelle Backend -> Oberfläche
```python
# kamera.py
class Kamera:
    def __init__(self, on_frame, on_status, ip=None, protokoll=None, interface=None): ...
        # on_frame(jpeg: bytes, zeit: float)  vollständiges JPEG, zeit = time.monotonic()
        # on_status(zustand: str, text: str)  zustand: "suche" | "verbunden" | "getrennt" | "fehler"
        # Beide laufen im Kamera-Thread; die Oberfläche nutzt Qt-Signale (QueuedConnection).
        # ip=None: Gateway des WLAN-Interface, danach bekannte Adressen
    def start(self): ...
    def stop(self): ...            # kehrt in < 3 s zurück, mehrfach aufrufbar
    # verbindet nach Abriss (3 s kein Bild) selbst neu
class Testkamera:                  # gleiche Schnittstelle, erzeugt bewegtes Testbild 640x480 mit PIL

# wlan.py  (alles blockierend, die Oberfläche ruft es in einem Thread auf)
STANDARD_SSID = "KSTOOLS CAM"; STANDARD_PASSWORT = "12345678"
class WlanFehler(Exception): ...   # deutsche, verständliche Meldung
def interface() -> str | None
def aktive_verbindung() -> str | None        # UUID der aktiven WLAN-Verbindung
def netze() -> list[tuple[str, int]]         # (ssid, signal), stärkstes zuerst, ohne Dubletten
def verbinden(ssid, passwort) -> str         # gibt Interface zurück
def trennen(vorherige_uuid=None)             # trennt Kamera, stellt vorheriges WLAN wieder her
```

## WLAN halten (0.2)
```python
# wlan.py
def internet_ueber_kabel() -> bool | None     # Standardroute über Kabel? None = unbekannt, keine Anfrage ins Internet
class Waechter:                               # hält das Kamera-WLAN, solange das Programm verbunden ist
    def __init__(self, ssid, passwort, on_status): ...   # on_status(zustand, text): "ok" | "verloren" | "wiederverbunden" | "aufgegeben"
    def start(self): ...
    def stop(self): ...                       # vor trennen() aufrufen, danach greift er nie mehr ein
def aufraeumen()                              # Programmstart: Reste nach einem Absturz beseitigen
def signalstaerke(interface=None) -> int | None  # 0..100 des verbundenen WLANs, None = unbekannt; löst keine Suche aus
```
Fremde WLAN-Profile werden nie verändert, nur das eigene Kameraprofil.

## Tasten am Griff
Nur bei der Familie Roh-JPEG, nach dem Status "verbunden" starten. Gesendet wird ausschließlich die Informationsabfrage
`JHCMD 20 00`; andere Befehle können die Kamera verstellen und sind verboten.
```python
# griff.py
class Griff:                                  # Rückrufe laufen im eigenen Thread
    def __init__(self, on_taste, on_akku=None, on_modell=None, ip="192.168.31.1", interface=None): ...
        # on_taste("foto" | "video")          einmal je Druck, auch wenn die Taste gehalten wird
        # on_akku(art, wert)                  art "stufe" (0..15) oder "wert" (0..255), Skala unbekannt
        # on_modell(name)                     z. B. "YPC130A"
    def start(self): ...                      # Port 20000 belegt: still, neuer Versuch alle 5 s
    def stop(self): ...
```
