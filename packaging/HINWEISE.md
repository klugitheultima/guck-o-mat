Endoskop am Computer, ganz ohne App: Livebild, Fotos, Videos, Nachbearbeitung und Markierungen.
Entwickelt für das KS Tools 550.7560.

**Stand der Tests:** Unter Linux Mint mit echter Kamera im Einsatz. Die Pakete für Windows und macOS
bestehen die automatischen Prüfungen, wurden aber noch nicht mit einer echten Kamera getestet.
Rückmeldungen gern als Issue.

## Hinweise zum ersten Start

Die Windows- und macOS-Pakete sind nicht signiert, weil Zertifikate jährlich Geld kosten. Beide Systeme
warnen deshalb beim ersten Start. Bitte nur Dateien von der Releases-Seite dieses Projekts verwenden;
mit `SHA256SUMS` lässt sich prüfen, ob ein Download unverändert ist.

**Windows** (ab Windows 10, 64 Bit): Bei „Der Computer wurde durch Windows geschützt“ auf
**Weitere Informationen** und dann auf **Trotzdem ausführen** klicken. Der Installer braucht keine
Administratorrechte. Das portable ZIP zuerst vollständig entpacken, dann `Guck-O-Mat.exe` starten.

**macOS** (ab Version 15; `arm64` für Apple Silicon, `x86_64` für Intel): ZIP entpacken, `Guck-O-Mat.app` in
„Programme“ ziehen und einmal öffnen. Nach der Warnung unter **Systemeinstellungen → Datenschutz &
Sicherheit** auf **Dennoch öffnen** klicken. Fragt macOS nach dem Zugriff auf Geräte im lokalen
Netzwerk, bitte erlauben, sonst kommt kein Bild. Das WLAN der Kamera von Hand verbinden.

**Linux Mint, Ubuntu, Debian** (ab Mint 21, Ubuntu 22.04, Debian 12): `.deb` doppelklicken oder
`sudo apt install ./guck-o-mat_*_amd64.deb`.

**Andere Linux-Systeme** (ab glibc 2.35): AppImage ausführbar machen und starten. Meldet es fehlendes FUSE,
hilft der Aufruf mit `--appimage-extract-and-run`.
