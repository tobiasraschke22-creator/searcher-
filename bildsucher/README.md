# Bildsucher

Durchsucht eine externe Festplatte nach **Bildinhalten** ("rote Katze") und listet **alle Videodateien** auf.
Treffer einzeln oder alle markieren und in einen anderen Ordner **kopieren** (Originale bleiben unverändert).

## Windows ohne Installation (empfohlen)
1. Auf GitHub unter **Releases** die neueste `Bildsucher-Windows.zip` herunterladen.
2. Am besten **direkt auf die externe Festplatte** entpacken (z. B. `E:\Bildsucher`).
3. Im Ordner `Bildsucher` Doppelklick auf **Bildsucher.exe**.
- Python wird nicht benötigt, Internet auch nicht (KI-Modelle sind dabei). Alles (Index, Modelle, Ordnerauswahl, gespeicherte Suchen) liegt im Unterordner `daten` neben der exe. Zum Entfernen den Ordner löschen.
- **An jedem Windows-PC nutzbar:** Festplatte einstecken, `Bildsucher.exe` starten, fertig. Bekommt die Festplatte dort einen anderen Laufwerksbuchstaben (F: statt E:), passt das Programm Index und Ordner automatisch an – nichts muss neu analysiert werden.
- **Automatisch starten beim Einstecken:** ⚙︎ Einstellungen → Häkchen setzen. Gilt pro PC (einmal je PC einschalten). Windows startet Programme von USB-Laufwerken nicht von selbst, deshalb wird ein kleiner Laufwerks-Wächter eingerichtet (ohne Administratorrechte, `%APPDATA%\Bildsucher`). Abschalten entfernt ihn wieder. Auf Firmen-PCs kann die IT das sperren.
- **Update auf eine neue Version:** neue ZIP entpacken und die Datei `daten\index.db` aus dem alten Ordner in den neuen `daten`-Ordner kopieren (vorher das alte Programm schließen).
- Windows SmartScreen kann warnen („unbekannter Herausgeber“): *Weitere Informationen → Trotzdem ausführen*.

## Start mit Python (Alternative)
- Windows: Doppelklick auf `Start.bat`  · Mac/Linux: `./start.sh`
- Beim ersten Start werden die Pakete installiert und beim ersten Bild-Index die KI-Modelle (~600 MB) geladen (einmalig, Internet nötig). Danach läuft alles offline.
- Voraussetzung: Python 3.9+.

## Benutzung
Das Programm öffnet sich in einem eigenen Fenster (Edge/Chrome ohne Adressleiste). Wird das Fenster geschlossen, beendet sich das Programm nach etwa 3 Minuten von selbst, sofern keine Analyse mehr läuft.

- **Ordner** (Seitenleiste, ＋): einen oder mehrere Ordner anhaken, jeweils mit Unterordnern. Die Auswahl wird gespeichert.
- **KI-Suche**: Beschreibung eintippen („rote Katze“) oder **Referenzbild** (Objekt oder Gesicht markieren). Beim ersten Mal werden die Bilder analysiert.
- **Alle Bilder**: alle Fotos mit Aufnahmedatum (EXIF, sonst Dateiname/Änderungsdatum, markiert mit *), Kamera und Titel.
- **Zeitleiste**: Bei Sortierung nach Datum werden die Fotos nach Monaten gruppiert.
- **Kategorien**: Die KI sortiert die Fotos automatisch in Themen (Katzen, Strand, Berge, Essen, Autos …). Klick öffnet die Kategorie.
- **Videos**: Vorschaubild, Datum, Dauer und Auflösung; als Raster oder Liste.
- **Personen**: Gesichter werden automatisch zu Personen gruppiert, Namen per Rechtsklick.
- **Karte**: alle Fotos mit GPS-Daten (Kartenkacheln brauchen Internet).
- **Duplikate**: exakt gleiche Dateien (auch Videos) oder sehr ähnliche Fotos. Das beste Exemplar ist als „Original“ markiert.
- **Filter und Sortierung** (Name/Titel/Kamera, Datum von–bis) und ein Zoom-Regler für die Vorschaugröße.
- **Markieren**: Klick auf den Kreis, Strg+Klick, Shift+Klick für einen Bereich, Strg+A für alles. Danach in der Leiste unten: **Kopieren / Verschieben** (optional sortiert nach Jahr/Monat/Tag und umbenannt nach Datum; iPhone-Fotos HEIC/AVIF auf Wunsch als JPG), **CSV-Export**, **▶ Diashow** (Vollbild, Tempo einstellbar, Zufall), **Papierkorb** (wiederherstellbar).
- **Klick auf ein Bild** öffnet die Großansicht (← → blättern, Leertaste markiert). **Rechtsklick**: Öffnen, Im Explorer zeigen, Ähnliche Bilder suchen.
- **Gespeicherte Suchen**: aktuelle Ansicht in der Seitenleiste unter ＋ merken.

**Bei Problemen:** oben rechts auf **🧾 Protokoll** klicken. Dort steht live, was das Programm tut. Mit *Alles kopieren* landet es samt Systeminfos in der Zwischenablage, zum Einfügen in eine Fehlermeldung. Dasselbe steht auch in `daten\bildsucher.log` neben der exe.

Hinweis: Die Suche ist ein Ähnlichkeitsmodell (CLIP), kein Garant – "Genauigkeit" regelt, wie streng gefiltert wird.
Tests: `python test_app.py`.
