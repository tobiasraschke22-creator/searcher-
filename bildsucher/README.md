# Bildsucher

Durchsucht eine externe Festplatte nach **Bildinhalten** ("rote Katze") und listet **alle Videodateien** auf.
Treffer einzeln oder alle markieren und in einen anderen Ordner **kopieren** (Originale bleiben unverändert).

## Windows ohne Installation (empfohlen)
1. Auf GitHub unter **Releases** die neueste `Bildsucher-Windows.zip` herunterladen.
2. Entpacken (Desktop, USB-Stick oder direkt auf die externe Festplatte).
3. Im Ordner `Bildsucher` Doppelklick auf **Bildsucher.exe**: Ein schwarzes Fenster öffnet sich, dazu der Browser mit der App. Zum Beenden das schwarze Fenster schließen.
- Python wird nicht benötigt. Alles (Index, KI-Modelle ~1 GB) liegt im Unterordner `daten` neben der exe. Zum Entfernen den Ordner löschen.
- Beim ersten Bild-Scan einmalig Internet nötig (Modell-Download).
- Windows SmartScreen kann warnen („unbekannter Herausgeber“): *Weitere Informationen → Trotzdem ausführen*.

## Start mit Python (Alternative)
- Windows: Doppelklick auf `Start.bat`  · Mac/Linux: `./start.sh`
- Beim ersten Start werden die Pakete installiert und beim ersten Bild-Index die KI-Modelle (~600 MB) geladen (einmalig, Internet nötig). Danach läuft alles offline.
- Voraussetzung: Python 3.9+.

## Benutzung
1. **Ordner/Festplatte wählen**: Ein oder mehrere Ordner anhaken (jeweils mit allen Unterordnern). Die Auswahl wird gespeichert, einzelne Ordner lassen sich über das × wieder entfernen. Reiter *Bilder*: Die Festplatte wird einmal analysiert (bei vielen Fotos Stunden; auf einer GPU viel schneller). Der Index wird in `~/.bildsucher` gespeichert, spätere Läufe analysieren nur Neues.
2. Suchbegriff eingeben (Deutsch oder Englisch), Enter. Zahl im Bild = Ähnlichkeit. Doppelklick = große Ansicht.
3. Markieren (Klick), *Alle markieren*, dann *Markierte kopieren …* und Zielordner wählen.
4. **Mit Referenzbild suchen**: Foto hochladen (oder in der Großansicht „Als Referenzbild verwenden“), mit der Maus einen Rahmen um das Gesuchte ziehen und *Objekt / Motiv* oder *Gesicht / Person* wählen.
   - Objekt: findet ähnlich aussehende Motive (nutzt den vorhandenen Bild-Index).
   - Gesicht: findet dieselbe Person. Beim ersten Mal werden alle Bilder einmalig nach Gesichtern analysiert. Sehr kleine, verdeckte oder seitliche Gesichter werden oft nicht erkannt.
5. **Nach Datum sortieren / filtern**: *Alle Bilder auflisten* zeigt alle Bilder ohne KI-Suche. Gelesen werden Aufnahmedatum, Kamera und Titel/Beschreibung aus den EXIF-Daten. Fehlt das Datum, kommt es aus dem Dateinamen (z. B. `IMG_20190612_…`) oder vom Änderungsdatum, markiert mit *. Darunter gibt es Filter für Name/Titel/Kamera, Datum von/bis und die Sortierung. Das gilt auch für KI-Suchergebnisse.
6. Reiter *Videos*: *Videos auflisten* zeigt alle Videodateien (optional nach Dateiname filtern), markieren und kopieren wie oben. Angezeigt werden Aufnahmedatum und Dauer (aus MP4/MOV, sonst Dateiname/Änderungsdatum). Der Inhalt der Videos wird nicht analysiert.

**Bei Problemen:** oben rechts auf **🧾 Protokoll** klicken. Dort steht live, was das Programm tut. Mit *Alles kopieren* landet es samt Systeminfos in der Zwischenablage, zum Einfügen in eine Fehlermeldung. Dasselbe steht auch in `daten\bildsucher.log` neben der exe.

Hinweis: Die Suche ist ein Ähnlichkeitsmodell (CLIP), kein Garant – "Genauigkeit" regelt, wie streng gefiltert wird.
Tests: `python test_app.py`.
