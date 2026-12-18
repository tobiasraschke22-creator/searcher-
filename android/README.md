# Bildsucher für Android

Sucht Fotos auf der per USB-C angeschlossenen Festplatte – mit derselben KI wie die Windows-Version,
komplett auf dem Handy, ohne Internet. Die `index.db` der Windows-Version wird weiterbenutzt
(kein erneutes Analysieren nötig).

## Installation
1. Unter *Releases* die neueste `Bildsucher.apk` (android-v…) auf dem Handy herunterladen und öffnen.
   Android fragt einmalig, ob der Browser/Dateimanager Apps installieren darf → erlauben.
2. App öffnen → **Zugriff erlauben** → „Zugriff auf alle Dateien“ einschalten.
3. Festplatte per USB-C anschließen, in der App auswählen und die gefundene `index.db` antippen.
   Gesucht wird auf der Festplatte (z. B. `Bildsucher\daten\index.db` neben der exe) sowie in
   „Download“ und „Dokumente“ des Handys.

## Funktionen
- Textsuche („rote Katze“), Strenge Alle/Locker/Normal/Streng, Ordner-Filter
- Ähnliche Bilder zu einem Treffer, Großansicht mit Datum/Kamera aus der index.db
- Mehrfachauswahl (lange drücken): teilen oder aufs Handy kopieren (Bilder/Bildsucher)
- Neue Bilder auf der Festplatte analysieren – die Ergebnisse landen in derselben index.db,
  der PC kann sie also auch nutzen
- Leere Programmgrafiken werden wie am PC ausgeblendet

Voraussetzung: Android 11 oder neuer, 64-Bit-Handy empfohlen. Die App ist ~400 MB groß, weil die
KI-Modelle enthalten sind.

## Entwicklung
- `tools/export_models.py <ordner>` erzeugt `bild.onnx`, `text.onnx`, `vocab.txt` aus den Modellen der
  Windows-Version; `tools/make_fixtures.py` die Prüfdaten der Tests.
- `BILDSUCHER_MODELLE=<ordner> ./gradlew :core:test :app:testDebugUnitTest :app:assembleRelease`
- Bildschirmfotos der Oberfläche (Robolectric): `app/build/screenshots`
- Signiert wird im Workflow mit einem gleichbleibenden Schlüssel (Repository-Secret `SIGN_KEYSTORE_B64` +
  `SIGN_PASSWORD`, sonst ein im Actions-Cache aufbewahrter Schlüssel), damit Updates sich über die
  installierte Version installieren lassen. Lokal ohne `SIGN_KEYSTORE` wird mit dem Debug-Schlüssel signiert.
