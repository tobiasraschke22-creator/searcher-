package de.bildsucher

import android.graphics.Bitmap
import androidx.test.core.app.ApplicationProvider
import de.bildsucher.core.Encoder
import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.nio.file.Files

/** Prüft die App-Seite mit einer index.db, wie die Windows-Version sie schreibt (tools/make_fixtures.py). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class LibraryTest {
    private val fx = File("../core/src/test/resources/fixtures")
    private val vecs = JSONArray(File(fx, "bilder.json").readText()).let { a ->
        (0 until a.length()).associate { i -> a.getJSONObject(i).getString("datei") to a.getJSONObject(i).getJSONArray("v").let { v -> FloatArray(v.length()) { v.getDouble(it).toFloat() } } }
    }

    class Fake(val q: FloatArray) : Encoder {
        var analysed = 0
        override fun query(q: String) = this.q
        override fun images(inputs: List<FloatArray>): Array<FloatArray> {
            analysed += inputs.size
            return Array(inputs.size) { FloatArray(512).also { it[0] = 1f } }
        }
    }

    private fun drive(): File {
        val d = Files.createTempDirectory("platte").toFile()
        File(d, "Fotos").mkdirs()
        for (f in File(fx, "bilder").listFiles()!!) {
            val t = File(d, "Fotos/" + f.name); f.copyTo(t); t.setLastModified(1700000000000L)
        }
        File(fx, "pc_index.db").copyTo(File(d, "Bildsucher2-Windows/Bildsucher/daten/index.db"))
        return d
    }

    @Test fun pcIndexLesenSuchenAnalysieren() {
        val d = drive()
        val fake = Fake(vecs.getValue("mittel.jpg"))
        val lib = Library(ApplicationProvider.getApplicationContext(), encoder = { fake })
        val drv = Drive("Test", d, true)
        val found = lib.findIndexFiles(drv)
        assertTrue("index.db gefunden: $found", found.any { it.file.path.endsWith("Bildsucher2-Windows/Bildsucher/daten/index.db") })
        val dbFile = found.first { it.file.path.contains("Bildsucher2-Windows") }.file

        lib.open(drv, dbFile) {}
        val v = lib.vectors!!
        assertEquals('E', lib.letter)
        assertEquals(8, v.size)              // 6 Fotos + Programm-Grafik + leere Fläche (C:\ gehört nicht zur Platte)
        assertEquals(1, lib.otherDrive)
        assertEquals(2, v.junkCount())
        assertEquals("E:", lib.setting("home_drive"))

        val hits = lib.searchText("egal", -1f, null)
        assertEquals(6, hits.size)            // Grafiken ausgeblendet
        assertEquals("E:\\Fotos\\mittel.jpg", hits[0].path)
        assertEquals(File(d, "Fotos/mittel.jpg"), hits[0].file)
        assertTrue(hits[0].file.exists())
        assertTrue(hits[0].score > 0.999f)
        assertEquals(6, lib.searchText("egal", -1f, "Fotos").size)
        assertEquals(0, lib.searchText("egal", -1f, "Programme").size)
        assertEquals(listOf("Fotos" to 7, "Programme" to 1), lib.topFolders())

        val sim = lib.searchSimilar(hits[0].index, null)
        assertEquals("E:\\Fotos\\mittel.jpg", sim[0].path)

        val m = lib.meta("E:\\Fotos\\mittel.jpg")!!
        assertEquals("Google Pixel 3", m.cam); assertEquals("2019-08-17 20:51:07", m.date); assertEquals(801, m.w)

        // neue Dateien: ein Foto, eine einfarbige Fläche, ein Mini-Bild, ein Bild in einem Programmordner
        File(d, "Fotos/neu").mkdirs()
        File(fx, "bilder/mittel.jpg").copyTo(File(d, "Fotos/neu/neu.jpg"))
        fun png(f: File, w: Int, h: Int) { f.parentFile!!.mkdirs(); f.outputStream().use { Bitmap.createBitmap(IntArray(w * h) { 0xFF282830.toInt() }, w, h, Bitmap.Config.ARGB_8888).compress(Bitmap.CompressFormat.PNG, 100, it) } }
        png(File(d, "Fotos/flaeche.png"), 300, 300)
        png(File(d, "Fotos/mini.png"), 10, 10)
        png(File(d, "Werkzeug/X.app/Contents/a.png"), 300, 300)
        val n = lib.analyze(null, { false }) {}
        assertEquals(3, n)                    // neu.jpg, flaeche.png, mini.png (Programmordner übersprungen)
        assertEquals(1, fake.analysed)        // nur das echte Foto geht an die KI
        lib.reload {}
        assertEquals(9, lib.vectors!!.size)
        assertTrue(lib.vectors!!.paths.contains("E:\\Fotos\\neu\\neu.jpg"))
        assertEquals(0, lib.analyze(null, { false }) {})   // zweiter Lauf: nichts Neues
        lib.close()

        // Datenbank bleibt für den PC lesbar (gleiche Tabellen, Pfade im Windows-Format)
        val db = android.database.sqlite.SQLiteDatabase.openDatabase(dbFile.path, null, android.database.sqlite.SQLiteDatabase.OPEN_READONLY)
        db.rawQuery("SELECT size, length(v) FROM img WHERE path=?", arrayOf("E:\\Fotos\\neu\\neu.jpg")).use { c ->
            assertTrue(c.moveToFirst()); assertEquals(File(d, "Fotos/neu/neu.jpg").length(), c.getLong(0)); assertEquals(2048, c.getInt(1))
        }
        db.rawQuery("SELECT length(v) FROM img WHERE path=?", arrayOf("E:\\Fotos\\flaeche.png")).use { c -> assertTrue(c.moveToFirst()); assertEquals(0, c.getInt(0)) }
        db.close()
        d.deleteRecursively()
    }

    /** Index tief in einem großen Foto-Archiv: die alte Tiefensuche hat sich in den Foto-Ordnern verlaufen. */
    @Test fun indexInGrossemArchivFinden() {
        val d = Files.createTempDirectory("archiv").toFile()
        for (a in 0 until 40) for (b in 0 until 40) for (c in 0 until 5) File(d, "Fotos $a/Album $b/Teil $c").mkdirs()   // 8000+ Ordner
        File(d, "\$RECYCLE.BIN/x/index.db").apply { parentFile!!.mkdirs(); writeText("") }
        val idx = File(d, "Zubehoer/Bildsucher2-Windows/Bildsucher/daten/index.db").apply { parentFile!!.mkdirs(); writeText("") }
        val lib = Library(ApplicationProvider.getApplicationContext(), encoder = { Fake(FloatArray(512)) })
        val t = System.currentTimeMillis()
        val found = lib.findIndexFiles(Drive("Platte", d, true)).map { it.file }
        assertEquals(listOf(idx), found)
        assertTrue("zu langsam", System.currentTimeMillis() - t < 20000)
        assertTrue(Library.isIndexName("index.db") && Library.isIndexName("Index-alt.db") && !Library.isIndexName("index.db-wal"))
    }

    /** Schreibgeschützte Festplatte (z. B. NTFS am Samsung-Tablet): Index wird aufs Gerät kopiert, Suche geht. */
    @Test fun schreibgeschuetzteFestplatte() {
        val d = drive()
        val lib = Library(ApplicationProvider.getApplicationContext(), encoder = { Fake(vecs.getValue("mittel.jpg")) })
        lib.simulateReadOnly = true
        val drv = Drive("Test", d, true)
        val dbFile = lib.findIndexFiles(drv).first().file
        val before = dbFile.readBytes()
        val msgs = ArrayList<String>()
        lib.open(drv, dbFile) { msgs.add(it) }
        assertTrue(lib.readOnly)
        assertEquals(8, lib.vectors!!.size)
        assertEquals("mittel.jpg", lib.searchText("Katze", -1f, null).first().path.substringAfterLast('\\'))
        assertTrue("Original unverändert", before.contentEquals(dbFile.readBytes()))
        val copy = File(ApplicationProvider.getApplicationContext<android.app.Application>().filesDir, "index-kopie").listFiles()!!.first { it.name.endsWith(".db") }
        val t = copy.lastModified(); Thread.sleep(1100)
        lib.open(drv, dbFile) {}                 // zweites Öffnen: Kopie wird wiederverwendet
        assertEquals(t, copy.lastModified())
        lib.simulateReadOnly = false
        lib.open(drv, dbFile) {}                 // beschreibbar: wieder direkt auf der Festplatte
        assertTrue(!lib.readOnly)
        val nd = Files.createTempDirectory("leer").toFile()
        lib.simulateReadOnly = true
        val e = runCatching { lib.open(Drive("x", nd, true), File(nd, "neu/index.db")) {} }.exceptionOrNull()
        assertTrue("$e", e?.message?.contains("schreibgeschützt") == true)
    }

    @Test fun neuerIndex() {
        val d = Files.createTempDirectory("leer").toFile()
        val lib = Library(ApplicationProvider.getApplicationContext(), encoder = { Fake(FloatArray(512)) })
        val f = File(d, "Bildsucher-Handy/daten/index.db")
        lib.open(Drive("Leer", d, true), f) {}
        assertEquals(0, lib.vectors!!.size)
        assertEquals("E:", lib.setting("home_drive"))
        assertTrue(f.exists())
        lib.close(); d.deleteRecursively()
    }
}
