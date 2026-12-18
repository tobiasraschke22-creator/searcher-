package de.bildsucher.core

import kotlin.math.abs

/**
 * Pfade der Windows-Version ("E:\alte Dropbox\a.jpg") <-> Pfade auf dem Handy ("/storage/1A2B-3C4D/alte Dropbox/a.jpg").
 * Der Index bleibt im Windows-Format, damit der PC ihn unverändert weiter benutzen kann.
 */
object Paths {
    private val DRIVE = Regex("^([A-Za-z]):[\\\\/]")

    /** Laufwerksbuchstabe eines Index-Pfads ("E") oder null. */
    fun driveOf(indexPath: String): Char? = DRIVE.find(indexPath)?.groupValues?.get(1)?.get(0)?.uppercaseChar()

    /** "E:\alte Dropbox\a.jpg" -> "alte Dropbox/a.jpg" */
    fun relOf(indexPath: String): String = indexPath.replace(DRIVE, "").replace('\\', '/')

    /** Relativer Pfad -> Index-Pfad im Windows-Format. */
    fun toIndexPath(drive: Char, rel: String): String = "${drive.uppercaseChar()}:\\" + rel.trimStart('/').replace('/', '\\')

    /** Häufigster Laufwerksbuchstabe (die Festplatte, auf der Bildsucher meistens lief). */
    fun mainDrive(paths: Iterable<String>, preferred: String? = null): Char? {
        preferred?.let { p -> if (p.length >= 1 && p[0].isLetter()) return p[0].uppercaseChar() }
        val counts = HashMap<Char, Int>()
        for (p in paths) driveOf(p)?.let { counts[it] = (counts[it] ?: 0) + 1 }
        return counts.maxByOrNull { it.value }?.key
    }

    /** Ordner mit Programm-Grafiken statt Fotos (wie Windows-Version). */
    private val JUNK_SUFFIX = listOf(".app", ".framework", ".bundle", ".xcassets", ".lproj", ".plugin", ".appex", ".kext", ".imageset")
    private val JUNK_DIRS = setOf("node_modules", "site-packages", ".git", "__pycache__", ".cache", "program files",
        "program files (x86)", "programdata", "\$windows.~bt", "\$windows.~ws", "windows.old",
        "\$recycle.bin", "system volume information", ".trashes", ".spotlight-v100", ".fseventsd", ".trash",
        "lost+found", "__macosx", "android", ".thumbnails")

    fun isJunkDir(name: String): Boolean {
        val n = name.lowercase()
        return n in JUNK_DIRS || JUNK_SUFFIX.any { n.endsWith(it) }
    }

    fun isJunkPath(path: String): Boolean {
        val parts = path.replace('\\', '/').split('/')
        return parts.dropLast(1).any { it.isNotEmpty() && isJunkDir(it) }
    }

    val IMAGE_EXT = setOf("jpg", "jpeg", "jpe", "png", "gif", "bmp", "tif", "tiff", "webp", "heic", "heif", "avif",
        "ico", "jfif", "ppm", "pgm", "tga", "dib")

    fun isImage(name: String): Boolean = !name.startsWith("._") && name.substringAfterLast('.', "").lowercase() in IMAGE_EXT

    /**
     * Unverändert? Windows speichert die Änderungszeit genauer, und FAT/exFAT-Zeiten können je nach Gerät um
     * Zeitzonen (ganze/halbe Stunden) verschoben erscheinen. Gleiche Größe + Zeit bis auf 2 s oder ein
     * Vielfaches von 30 min (bis 15 h) gilt als unverändert.
     */
    fun sameFile(size1: Long, mtime1: Double, size2: Long, mtime2: Double): Boolean {
        if (size1 != size2) return false
        val d = abs(mtime1 - mtime2)
        if (d <= 2.0) return true
        if (d > 15 * 3600 + 2) return false
        val r = d % 1800.0
        return r <= 2.0 || r >= 1798.0
    }
}
