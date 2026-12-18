package de.bildsucher.core

import org.json.JSONArray
import java.io.File
import javax.imageio.ImageIO
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class CoreTest {
    private fun res(name: String) = File(javaClass.getResource("/fixtures/$name")!!.toURI())
    private val modelDir: File? = System.getProperty("modelle")?.takeIf { it.isNotBlank() }?.let(::File)?.takeIf { File(it, "text.onnx").exists() }

    private fun dot(a: FloatArray, b: FloatArray): Float { var s = 0f; for (i in a.indices) s += a[i] * b[i]; return s }
    private fun vec(a: JSONArray) = FloatArray(a.length()) { a.getDouble(it).toFloat() }

    @Test fun tokenizerWieWindows() {
        val vocab = modelDir?.let { File(it, "vocab.txt") }
        if (vocab == null) { println("übersprungen: keine Modelle"); return }
        val tok = Tokenizer(vocab.readLines(Charsets.UTF_8))
        val arr = JSONArray(res("tokens.json").readText())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val exp = o.getJSONArray("ids").let { a -> IntArray(a.length()) { a.getInt(it) } }
            assertContentEquals(exp, tok.encode(o.getString("text")), "Tokens für »${o.getString("text")}«")
        }
    }

    @Test fun suchvektorWieWindows() {
        val dir = modelDir ?: run { println("übersprungen: keine Modelle"); return }
        Embedder(dir).use { e ->
            val arr = JSONArray(res("queries.json").readText())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val c = dot(e.query(o.getString("q")), vec(o.getJSONArray("v")))
                println("Suchvektor »${o.getString("q")}«: Übereinstimmung $c")
                assertTrue(c > 0.999f, "Suchvektor »${o.getString("q")}« weicht ab: $c")
            }
        }
    }

    private fun load(f: File): Preprocess.Rgb {
        val bi = ImageIO.read(f)
        var im = Preprocess.Rgb(bi.width, bi.height, bi.getRGB(0, 0, bi.width, bi.height, null, 0, bi.width).map { it and 0xFFFFFF }.toIntArray())
        if (f.name.endsWith(".jpg")) {   // wie Pillow draft bzw. Android inSampleSize
            val sc = Preprocess.draftScale(im.w, im.h)
            im = Preprocess.reduce(im, sc, sc)
        }
        return im
    }

    @Test fun bildvektorWieWindows() {
        val dir = modelDir ?: run { println("übersprungen: keine Modelle"); return }
        Embedder(dir).use { e ->
            val arr = JSONArray(res("bilder.json").readText())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val im = load(res("bilder/" + o.getString("datei")))
                val v = e.images(listOf(Preprocess.clipInput(im)))[0]
                val c = dot(v, vec(o.getJSONArray("v")))
                println("Bildvektor ${o.getString("datei")}: Übereinstimmung $c")
                assertTrue(c > 0.99f, "Bildvektor ${o.getString("datei")} weicht ab: $c")
            }
        }
    }

    @Test fun pfade() {
        assertEquals('E', Paths.driveOf("E:\\alte Dropbox\\a.jpg"))
        assertEquals("alte Dropbox/x/a.jpg", Paths.relOf("E:\\alte Dropbox\\x\\a.jpg"))
        assertEquals("E:\\alte Dropbox\\x\\a.jpg", Paths.toIndexPath('e', "alte Dropbox/x/a.jpg"))
        assertEquals('E', Paths.mainDrive(listOf("E:\\a", "E:\\b", "C:\\c")))
        assertEquals('F', Paths.mainDrive(listOf("E:\\a"), "F:"))
        assertTrue(Paths.isJunkPath("E:\\x\\Luminar.app\\Contents\\Resources\\b.png"))
        assertFalse(Paths.isJunkPath("E:\\Fotos\\Apple\\b.png"))
        assertTrue(Paths.isImage("IMG_1.HEIC")); assertFalse(Paths.isImage("._IMG_1.jpg")); assertFalse(Paths.isImage("film.mp4"))
        assertTrue(Paths.sameFile(10, 1000.0, 10, 1001.5))
        assertTrue(Paths.sameFile(10, 1000.0, 10, 1000.0 + 3600))   // Zeitzone
        assertFalse(Paths.sameFile(10, 1000.0, 10, 1100.0))
        assertFalse(Paths.sameFile(10, 1000.0, 11, 1000.0))
    }

    @Test fun sucheUndLeereGrafiken() {
        val blank = VectorIndex.readBlank(res("blank.bin").readBytes())
        assertEquals(5, blank.size)
        val d = 512
        val foto = FloatArray(d) { if (it == 0) 1f else 0f }
        val data = FloatArray(4 * d)
        foto.copyInto(data, 0)                              // Foto
        blank[1].copyInto(data, d)                          // leere Grafik
        foto.copyInto(data, 2 * d)                          // Programmordner
        FloatArray(d) { if (it == 1) 1f else 0f }.copyInto(data, 3 * d)
        val idx = VectorIndex(arrayOf("E:\\F\\a.jpg", "E:\\F\\leer.png", "E:\\X.app\\b.png", "E:\\F\\c.jpg"), data)
        idx.markJunk(blank)
        assertEquals(2, idx.junkCount())
        val q = foto
        assertEquals(listOf(0), idx.search(q, 0.5f, 10).map { it.i })
        assertEquals(listOf(0, 3), idx.search(q, -1f, 10, include = { it != 2 }).map { it.i })
        val b = VectorIndex.toBlob(foto); val back = FloatArray(d); VectorIndex.fromBlob(b, back, 0)
        assertContentEquals(foto, back)
    }

    @Test fun leereFlaeche() {
        assertTrue(Preprocess.isBlank(Preprocess.Rgb(10, 10, IntArray(100) { 0x282830 })))
        assertFalse(Preprocess.isBlank(Preprocess.Rgb(10, 10, IntArray(100) { if (it % 2 == 0) 0 else 0xFFFFFF })))
    }
}
