# Oberfläche 0.2

Für Leute, die gerade an etwas arbeiten: eine Hand am Endoskop, eine an der Maus, vielleicht Handschuhe.
Das Kamerabild ist die Hauptsache, alles andere bleibt ruhig.

## Farben
| Name | Wert | Verwendung |
|---|---|---|
| Bambus tief | `#16260D` | Fensterfläche, Schrift auf Bambus |
| Bambus dunkel | `#24401A` | Bedienspalte, Flächen |
| Bambus mittel | `#3F6B2A` | Hover, Linien, inaktive LEDs |
| Kreide | `#F3F7EA` | Schrift, Symbole, Figurenkörper |
| Bambus | `#8FC13A` | Hauptaktion (Hover `#9DCC4A`, gedrückt `#7CAB2E`) |
| Bambus hell | `#A6D63C` | Akzent der Figuren |
| Prüflicht | `#FFD166` | nur leuchtende LEDs |
| Aufnahme | `#E5484D` | nur laufende Aufnahme und Löschen |

Das Kamerabild selbst steht auf Schwarz. Schrift: Barlow (OFL, mitgeliefert), 15 px Grundgröße, Titel 24 bis 30 px.

## Aufbau
```
+--------------------------------------------+-----------+
| Status: Verbunden, 640x480                 | Galerie   |
|                                            | Drehen    |
|                                            | Spiegeln  |
|              Kamerabild                    | Vollbild  |
|                                            |           |
|                                            |  ( Foto ) |
|                                            |  (Video)  |
|  00:12 (nur bei Aufnahme)                  | Trennen   |
|                                            | Hilfe     |
|                                            | Schriimo  |
+--------------------------------------------+-----------+
```
Merkmal: Der runde Fotoknopf trägt einen Ring aus LED-Punkten wie die Spitze des Endoskops. Beim Verbinden
laufen die LEDs um, verbunden leuchten alle, getrennt sind sie dunkel. Sonst keine Zieranimation.
Jeder Knopf hat Symbol und Wort. Symbole als eigene SVG. Tastatur-Fokus sichtbar, Mindesthöhe 48 px.

## Start (nicht verbunden)
Statt schwarzer Fläche die Anleitung in drei echten Schritten, daneben der große Knopf „Verbinden“:
1. Endoskop einschalten, die WLAN-Anzeige am Griff leuchtet.
2. Verbinden drücken. Das Programm wechselt in das WLAN des Endoskops.
3. Arbeiten. Mit Trennen kommt das vorherige WLAN zurück.

Darunter der Internet-Hinweis, passend zum Rechner (`wlan.internet_ueber_kabel()`):
- Kabel: „Das Internet läuft über dein Netzwerkkabel weiter.“
- nur WLAN: „Solange das Endoskop verbunden ist, hat dieser Computer kein Internet. Tipp: Mit einem Netzwerkkabel (LAN) läuft es weiter.“ Beim ersten Mal vor dem
  Verbinden bestätigen lassen, mit „Nicht mehr anzeigen“.
- unbekannt: „Solange das Endoskop verbunden ist, hast du über WLAN kein Internet. Mit einem Netzwerkkabel (LAN) läuft es weiter.“

## Hilfe
Eigene Seite: Verbinden, WLAN von Hand (Name, Passwort), Internet, „Das WLAN springt zurück“ (je System),
nur eine App gleichzeitig (Handy-App schließen), Tasten, Speicherorte, Diagnose starten, Über (Version, GitHub, Schriimo).

## Galerie
Filter Alle / Fotos / Videos. Videos haben ein Abspielzeichen mitten auf der Vorschau und die Dauer in der Ecke, Fotos nicht.
Datum lesbar („31.12.2026, 13:16“). Klick auf ein Foto zeigt es groß, Klick auf ein Video spielt es im Programm ab:
Abspielen/Pause (Leertaste), Zeitleiste mit Springen, Zeit, Vor/Zurück, Löschen. „In anderem Programm öffnen“ nur im Zusatzmenü.

## Sprache
Durchgehend „du“, kurze Sätze, keine Großbuchstaben-Etiketten. Fehler sagen, was los ist und was zu tun ist.
Logo `data/schriimo.svg` klein und gedämpft in Kreide am Fuß der Bedienspalte, größer nur unter „Über“.
