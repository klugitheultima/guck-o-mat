# Lizenzen der mitgelieferten Software

Das Programm Endoskop selbst steht unter der MIT-Lizenz (MIT-Endoskop.txt).
Die Pakete enthalten außerdem folgende, unveränderte Software:

| Software | Lizenz | Text | Quelltext |
|---|---|---|---|
| Qt 6 und PySide6/Shiboken6 | LGPL Version 3 | LGPL-3.0.txt, GPL-3.0.txt | https://download.qt.io/official_releases/qt/ und https://download.qt.io/official_releases/QtForPython/ |
| FFmpeg | GPL Version 3 | GPL-3.0.txt, FFmpeg-Quellen.txt | siehe FFmpeg-Quellen.txt |
| Pillow | MIT-CMU | pillow-LICENSE.txt | https://github.com/python-pillow/Pillow |
| imageio-ffmpeg | BSD-2-Clause | imageio-ffmpeg-LICENSE.txt | https://github.com/imageio/imageio-ffmpeg |
| Python | PSF-Lizenz | Python-LICENSE.txt | https://www.python.org/downloads/source/ |
| PyInstaller (Startprogramm) | GPL Version 2 mit Ausnahme für gebaute Programme | pyinstaller-COPYING.txt | https://github.com/pyinstaller/pyinstaller |

Linux-Pakete enthalten zusätzlich einige Systembibliotheken aus Ubuntu. Ihre Lizenztexte liegen im
Ordner `systembibliotheken`, die Quelltexte unter https://packages.ubuntu.com.

## Qt austauschen (LGPL)

Qt und PySide6 liegen als eigene, dynamisch gebundene Bibliotheken im Ordner `_internal/PySide6` und
dürfen durch eine eigene, kompatible Fassung ersetzt werden. Unter macOS liegen sie in
`Endoskop.app/Contents/Frameworks/PySide6`; danach neu signieren:
`codesign --force --deep --sign - Endoskop.app`. Ein AppImage lässt sich mit `--appimage-extract`
entpacken. Rückentwicklung zur Fehlersuche an solchen Änderungen ist erlaubt.

FFmpeg ist ein getrenntes Programm, das nur als Unterprozess gestartet wird. Es steht nicht unter der
MIT-Lizenz.
