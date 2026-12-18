package de.bildsucher

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.graphics.BitmapFactory
import android.os.Environment
import android.os.storage.StorageManager
import android.util.Log
import de.bildsucher.core.Embedder
import de.bildsucher.core.Encoder
import de.bildsucher.core.Paths
import de.bildsucher.core.Preprocess
import de.bildsucher.core.VectorIndex
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.nio.channels.FileChannel

private const val TAG = "Bildsucher"

/** Ein Laufwerk (USB-Festplatte oder interner Speicher). */
data class Drive(val name: String, val dir: File, val removable: Boolean)

/** Eine mögliche Index-Datei. */
data class IndexFile(val file: File, val sizeMb: Double)

data class Hit(val path: String, val file: File, val score: Float, val index: Int)

data class Meta(val date: String?, val src: String?, val cam: String?, val title: String?, val w: Int?, val h: Int?)

/**
 * Alles rund um Festplatte, Index (index.db der Windows-Version) und KI-Suche.
 * Der Index bleibt im Windows-Format ("E:\Ordner\Bild.jpg"), damit PC und Handy dieselbe Datei nutzen.
 */
class Library(private val ctx: Context, encoder: (() -> Encoder)? = null) {
    val embedder: Encoder by lazy {
        encoder?.invoke() ?: Embedder(
            vocab = { ctx.assets.open("modelle/vocab.txt").bufferedReader(Charsets.UTF_8).readLines() },
            open = { env, name, opts ->
                // Modell direkt aus der APK einblenden (unkomprimiert gespeichert) – keine zweite Kopie nötig
                val fd = ctx.assets.openFd("modelle/$name")
                FileInputStream(fd.fileDescriptor).channel.use { ch ->
                    val buf = ch.map(FileChannel.MapMode.READ_ONLY, fd.startOffset, fd.declaredLength)
                    env.createSession(buf, opts)
                }
            },
            threads = Runtime.getRuntime().availableProcessors().coerceIn(2, 6),
        )
    }
    private val blank: Array<FloatArray> by lazy { VectorIndex.readBlank(ctx.assets.open("modelle/blank.bin").readBytes()) }

    var drive: Drive? = null; private set
    var indexFile: File? = null; private set
    private var db: SQLiteDatabase? = null
    var vectors: VectorIndex? = null; private set
    /** Laufwerksbuchstabe der Festplatte im Index (z. B. 'E') */
    var letter: Char = 'E'; private set
    private var known: HashMap<String, Pair<Long, Double>> = HashMap()
    /** Pfade im Index, die nicht auf dieser Festplatte liegen (z. B. C:\…) */
    var otherDrive = 0; private set
    /** Festplatte am Handy schreibgeschützt (z. B. NTFS bei Samsung): es wird mit einer Kopie auf dem Gerät gearbeitet */
    var readOnly = false; private set
    /** nur für Tests: Schreibschutz der Festplatte vortäuschen */
    internal var simulateReadOnly = false

    // ---------- Laufwerke und Index-Dateien finden ----------
    fun drives(): List<Drive> {
        val sm = ctx.getSystemService(StorageManager::class.java)
        return sm.storageVolumes.mapNotNull { v ->
            val dir = v.directory ?: return@mapNotNull null
            if (v.state != Environment.MEDIA_MOUNTED && v.state != Environment.MEDIA_MOUNTED_READ_ONLY) return@mapNotNull null
            Drive(v.getDescription(ctx) ?: dir.name, dir, v.isRemovable)
        }.sortedByDescending { it.removable }
    }

    /** Sucht index.db auf der Festplatte und in Download/Dokumente. Breitensuche, Ordner mit
     *  „bildsucher“/„daten“ im Namen zuerst – so wird der Index gefunden, bevor die Suche sich in
     *  tausenden Foto-Ordnern verliert. */
    fun findIndexFiles(d: Drive?): List<IndexFile> {
        val out = LinkedHashSet<File>()
        fun prio(f: File) = f.name.lowercase().let { n -> "bildsucher" in n || n == "daten" || "index" in n }
        fun scan(root: File, maxDepth: Int, budget: Int) {
            var left = budget
            val queue = ArrayDeque<Pair<File, Int>>().apply { add(root to 0) }
            while (queue.isNotEmpty() && left-- > 0) {
                val (dir, depth) = queue.removeFirst()
                val list = dir.listFiles() ?: continue
                for (f in list) {
                    if (f.isFile && isIndexName(f.name)) out.add(f)
                    else if (depth < maxDepth && f.isDirectory && !Paths.isJunkDir(f.name) && !f.name.startsWith(".") && !f.name.startsWith("\$"))
                        if (prio(f)) queue.addFirst(f to depth + 1) else queue.addLast(f to depth + 1)   // vielversprechende Ordner sofort
                }
            }
        }
        d?.let { scan(it.dir, 5, 6000) }
        val ext = Environment.getExternalStorageDirectory()
        for (sub in listOf(Environment.DIRECTORY_DOWNLOADS, Environment.DIRECTORY_DOCUMENTS)) scan(File(ext, sub), 3, 500)
        return out.map { IndexFile(it, it.length() / 1048576.0) }
    }

    /** Laufwerk, auf dem eine Datei liegt (für selbst gewählte Dateien). */
    fun driveOf(f: File): Drive? = drives().filter { f.path.startsWith(it.dir.path + "/") }.maxByOrNull { it.dir.path.length }

    companion object {
        fun isIndexName(name: String) = name.lowercase().let { it == "index.db" || (it.startsWith("index") && it.endsWith(".db")) }
    }

    // ---------- Index öffnen ----------
    /** Öffnet die Index-Datei und lädt alle Bildvektoren in den Speicher. */
    fun open(d: Drive, file: File, progress: (String) -> Unit) {
        close()
        progress("Öffne Index …")
        val db = openWritable(file) ?: run {
            if (!file.isFile) throw IllegalStateException("Die Festplatte ist am Handy schreibgeschützt – hier kann kein neuer Index angelegt werden.")
            readOnly = true
            SQLiteDatabase.openDatabase(localCopy(file, progress).path, null, SQLiteDatabase.OPEN_READWRITE)
        }
        // gleiche Tabellen wie die Windows-Version
        db.execSQL("CREATE TABLE IF NOT EXISTS img(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
        db.execSQL("CREATE TABLE IF NOT EXISTS face2(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
        db.execSQL("CREATE TABLE IF NOT EXISTS meta2(path TEXT PRIMARY KEY, size INT, mtime REAL, v BLOB)")
        db.execSQL("CREATE TABLE IF NOT EXISTS person_names(name TEXT, path TEXT, idx INT, PRIMARY KEY(path, idx))")
        db.execSQL("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")
        this.db = db; this.drive = d; this.indexFile = file
        val home = setting("home_drive")
        val n = db.compileStatement("SELECT COUNT(*) FROM img WHERE length(v)>0").simpleQueryForLong().toInt()
        progress("Lade $n Bildvektoren …")
        val paths = ArrayList<String>(n)
        known = HashMap(n * 2)
        // Buchstabe der Festplatte bestimmen
        val sample = ArrayList<String>()
        db.rawQuery("SELECT path FROM img LIMIT 2000", null).use { c -> while (c.moveToNext()) sample.add(c.getString(0)) }
        letter = Paths.mainDrive(sample, home) ?: 'E'   // neuer Index: E (der PC passt den Buchstaben beim Start an)
        val data = FloatArray(n * 512)
        var i = 0; var other = 0
        db.rawQuery("SELECT path, size, mtime, v FROM img", null).use { c ->
            while (c.moveToNext()) {
                val p = c.getString(0)
                known[p] = c.getLong(1) to c.getDouble(2)
                val blob = c.getBlob(3) ?: continue
                if (blob.size != 2048 || i >= n) continue
                if (Paths.driveOf(p) != letter) { other++; continue }
                VectorIndex.fromBlob(blob, data, i * 512)
                paths.add(p); i++
                if (i % 5000 == 0) progress("Lade Bildvektoren … $i / $n")
            }
        }
        otherDrive = other
        val vi = VectorIndex(paths.toTypedArray(), if (i == n) data else data.copyOf(i * 512))
        progress("Prüfe auf leere Grafiken …")
        vi.markJunk(blank)
        vectors = vi
        if (home == null) setSetting("home_drive", "$letter:")
        Log.i(TAG, "Index ${file.path}: $i Vektoren, Laufwerk $letter:, andere Laufwerke $other, ausgeblendet ${vi.junkCount()}")
    }

    fun close() { db?.close(); db = null; vectors = null; known = HashMap(); readOnly = false }

    /** Öffnet die Datei zum Schreiben und prüft, ob wirklich geschrieben werden kann; sonst null. */
    private fun openWritable(file: File): SQLiteDatabase? {
        if (simulateReadOnly) return null
        var db: SQLiteDatabase? = null
        return try {
            if (!file.exists()) file.parentFile?.mkdirs()
            db = SQLiteDatabase.openDatabase(file.path, null, SQLiteDatabase.OPEN_READWRITE or SQLiteDatabase.CREATE_IF_NECESSARY)
            db.beginTransaction()   // Probe: Schreiben braucht eine Journal-Datei neben dem Index
            try { db.execSQL("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)") } finally { db.endTransaction() }
            db
        } catch (e: Exception) {
            Log.w(TAG, "Index nicht beschreibbar (${e.message}) – arbeite mit Kopie")
            runCatching { db?.close() }
            null
        }
    }

    /** Kopie des Index im App-Speicher; wird wiederverwendet, solange sich das Original nicht ändert. */
    private fun localCopy(src: File, progress: (String) -> Unit): File {
        val dir = File(ctx.filesDir, "index-kopie").apply { mkdirs() }
        val key = Integer.toHexString(src.path.hashCode())
        val copy = File(dir, "$key.db"); val stamp = File(dir, "$key.stand")
        val want = "${src.length()}|${src.lastModified()}"
        if (copy.isFile && stamp.isFile && stamp.readText() == want) return copy
        dir.listFiles()?.forEach { it.delete() }   // alte Kopien weg (Platz)
        val total = src.length(); var done = 0L; var last = 0L
        val tmp = File(dir, "$key.tmp")
        src.inputStream().use { inp -> tmp.outputStream().use { out ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                val n = inp.read(buf); if (n < 0) break
                out.write(buf, 0, n); done += n
                if (done - last > 8 shl 20) { last = done; progress("Festplatte schreibgeschützt – kopiere Index aufs Gerät … ${done shr 20} / ${total shr 20} MB") }
            }
        } }
        if (!tmp.renameTo(copy)) throw IllegalStateException("Kopie des Index fehlgeschlagen")
        stamp.writeText(want)
        return copy
    }

    fun setting(k: String): String? = db?.rawQuery("SELECT v FROM settings WHERE k=?", arrayOf(k))?.use { c ->
        if (c.moveToFirst()) c.getString(0)?.let { runCatching { JSONObject("{\"x\":$it}").optString("x") }.getOrNull() } else null
    }

    private fun setSetting(k: String, v: String) {
        db?.execSQL("INSERT OR REPLACE INTO settings VALUES(?,?)", arrayOf(k, JSONObject.quote(v)))
    }

    fun fileOf(indexPath: String): File = File(drive!!.dir, Paths.relOf(indexPath))

    /** Ordner der obersten Ebene mit Anzahl Bilder (für die Bereichsauswahl). */
    fun topFolders(): List<Pair<String, Int>> {
        val v = vectors ?: return emptyList()
        val m = HashMap<String, Int>()
        for (p in v.paths) {
            val rel = Paths.relOf(p)
            val top = rel.substringBefore('/', "")
            if (top.isNotEmpty()) m[top] = (m[top] ?: 0) + 1
        }
        return m.entries.sortedByDescending { it.value }.map { it.key to it.value }
    }

    // ---------- Suchen ----------
    private fun include(folder: String?): (Int) -> Boolean {
        if (folder == null) return { true }
        val v = vectors!!
        val pre = "$letter:\\$folder\\".lowercase()
        return { v.paths[it].lowercase().startsWith(pre) }
    }

    fun searchText(q: String, minScore: Float, folder: String?): List<Hit> {
        val v = vectors ?: return emptyList()
        val qv = embedder.query(q)
        return v.search(qv, minScore, 3000, include(folder)).map { Hit(v.paths[it.i], fileOf(v.paths[it.i]), it.score, it.i) }
    }

    fun searchSimilar(index: Int, folder: String?): List<Hit> {
        val v = vectors ?: return emptyList()
        return v.search(v.vector(index), 0.6f, 500, include(folder)).map { Hit(v.paths[it.i], fileOf(v.paths[it.i]), it.score, it.i) }
    }

    fun meta(indexPath: String): Meta? = db?.rawQuery("SELECT v FROM meta2 WHERE path=?", arrayOf(indexPath))?.use { c ->
        if (!c.moveToFirst()) return@use null
        val b = c.getBlob(0) ?: return@use null
        if (b.isEmpty()) return@use null
        runCatching {
            val o = JSONObject(String(b, Charsets.UTF_8))
            Meta(o.optString("date").ifEmpty { null }, o.optString("src").ifEmpty { null }, o.optString("cam").ifEmpty { null },
                o.optString("title").ifEmpty { null }, o.optInt("w").takeIf { it > 0 }, o.optInt("h").takeIf { it > 0 })
        }.getOrNull()
    }

    // ---------- Neue Bilder analysieren ----------
    data class Progress(val phase: String, val done: Int, val total: Int, val found: Int, val skipped: Int)

    /**
     * Sucht Bilder auf der Festplatte (optional nur in einem Ordner), die noch nicht im Index sind, und
     * analysiert sie mit dem Bildmodell. Neue Einträge werden im Windows-Format gespeichert.
     */
    fun analyze(folder: String?, stop: () -> Boolean, progress: (Progress) -> Unit): Int {
        val d = drive ?: return 0
        val db = db ?: return 0
        val root = if (folder == null) d.dir else File(d.dir, folder)
        val todo = ArrayList<File>()
        var found = 0
        fun walk(dir: File) {
            if (stop()) return
            val list = dir.listFiles() ?: return
            for (f in list) {
                if (f.isDirectory) { if (!Paths.isJunkDir(f.name)) walk(f) }
                else if (Paths.isImage(f.name)) {
                    found++
                    val ip = Paths.toIndexPath(letter, f.path.removePrefix(d.dir.path))
                    val k = known[ip]
                    if (k == null || !Paths.sameFile(k.first, k.second, f.length(), f.lastModified() / 1000.0)) todo.add(f)
                    if (found % 500 == 0) progress(Progress("Suche Bilder …", 0, 0, found, 0))
                }
            }
        }
        progress(Progress("Suche Bilder …", 0, 0, 0, 0))
        walk(root)
        if (stop()) return 0
        progress(Progress("Analysiere neue Bilder", 0, todo.size, found, 0))
        var done = 0; var skipped = 0
        val batch = 8
        for (start in todo.indices step batch) {
            if (stop()) break
            val chunk = todo.subList(start, minOf(start + batch, todo.size))
            val inputs = ArrayList<FloatArray>(); val okFiles = ArrayList<File>()
            val rows = ArrayList<Array<Any?>>()
            for (f in chunk) {
                val ip = Paths.toIndexPath(letter, f.path.removePrefix(d.dir.path))
                val im = runCatching { decode(f) }.onFailure { Log.w(TAG, "nicht lesbar: $f", it) }.getOrNull()
                if (im == null) { skipped++; rows.add(arrayOf(ip, f.length(), f.lastModified() / 1000.0, ByteArray(0))); continue }
                inputs.add(Preprocess.clipInput(im)); okFiles.add(f)
            }
            if (inputs.isNotEmpty()) {
                val vs = embedder.images(inputs)
                okFiles.forEachIndexed { k, f ->
                    rows.add(arrayOf(Paths.toIndexPath(letter, f.path.removePrefix(d.dir.path)), f.length(), f.lastModified() / 1000.0, VectorIndex.toBlob(vs[k])))
                }
            }
            db.beginTransaction()
            try {
                for (r in rows) db.execSQL("INSERT OR REPLACE INTO img VALUES(?,?,?,?)", r)
                db.setTransactionSuccessful()
            } finally { db.endTransaction() }
            for (r in rows) known[r[0] as String] = (r[1] as Long) to (r[2] as Double)
            done += chunk.size
            progress(Progress("Analysiere neue Bilder", done, todo.size, found, skipped))
        }
        embedder.closeImage()
        return done
    }

    /** Bild laden wie die Windows-Version: JPEG grob verkleinert (draft), ohne EXIF-Drehung, Alpha weg. */
    private fun decode(f: File): Preprocess.Rgb? {
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(f.path, o)
        if (o.outWidth <= 0 || o.outHeight <= 0) return null
        if (minOf(o.outWidth, o.outHeight) < 32) return null          // Icon/Linie
        val jpeg = o.outMimeType == "image/jpeg"
        var sample = if (jpeg) Preprocess.draftScale(o.outWidth, o.outHeight) else 1
        while (!jpeg && o.outWidth / sample * (o.outHeight / sample) > 30_000_000) sample *= 2   // Riesen-PNG
        val bmp = BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return null
        val px = IntArray(bmp.width * bmp.height)
        bmp.getPixels(px, 0, bmp.width, 0, 0, bmp.width, bmp.height)
        val w = bmp.width; val h = bmp.height
        bmp.recycle()
        for (i in px.indices) px[i] = px[i] and 0xFFFFFF
        val th = Preprocess.thumbnail(Preprocess.Rgb(w, h, px))
        if (Preprocess.isBlank(th)) return null
        return th
    }

    /** Neue Bildvektoren in die Suche übernehmen (nach einer Analyse). */
    fun reload(progress: (String) -> Unit) {
        val d = drive ?: return; val f = indexFile ?: return
        open(d, f, progress)
    }

    // ---------- Kopieren ----------
    fun copyToPhone(files: List<File>, progress: (Int) -> Unit): File {
        val dest = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES), "Bildsucher")
        dest.mkdirs()
        val made = ArrayList<String>()
        files.forEachIndexed { i, f ->
            var t = File(dest, f.name); var n = 2
            while (t.exists()) { t = File(dest, f.nameWithoutExtension + " ($n)." + f.extension); n++ }
            f.copyTo(t)
            t.setLastModified(f.lastModified())
            made.add(t.path)
            progress(i + 1)
        }
        android.media.MediaScannerConnection.scanFile(ctx, made.toTypedArray(), null, null)
        return dest
    }
}
