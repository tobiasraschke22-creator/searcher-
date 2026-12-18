package de.bildsucher

import android.app.Application
import android.content.Context
import android.os.Environment
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

fun hasAllFiles(): Boolean = runCatching { Environment.isExternalStorageManager() }.getOrDefault(false)

enum class Strenge(val label: String, val min: Float) { ALLE("Alle", -1f), LOCKER("Locker", 0.18f), NORMAL("Normal", 0.21f), STRENG("Streng", 0.24f) }

class AppVm(app: Application) : AndroidViewModel(app) {
    private val prefs = app.getSharedPreferences("bildsucher", Context.MODE_PRIVATE)
    val lib = Library(app)

    var permission by mutableStateOf(hasAllFiles())
    var drives by mutableStateOf(listOf<Drive>())
    var drive by mutableStateOf<Drive?>(null)
    var indexFiles by mutableStateOf(listOf<IndexFile>())
    var searchingIndex by mutableStateOf(false)
    var opened by mutableStateOf(false)
    var busy by mutableStateOf<String?>(null)          // Ladeanzeige (Text)
    var message by mutableStateOf<String?>(null)        // kurze Meldung
    var error by mutableStateOf<String?>(null)

    var query by mutableStateOf("")
    var strenge by mutableStateOf(Strenge.LOCKER)
    var folder by mutableStateOf<String?>(null)
    var folders by mutableStateOf(listOf<Pair<String, Int>>())
    var results by mutableStateOf(listOf<Hit>())
    var resultTitle by mutableStateOf("")
    val selected = mutableStateListOf<String>()
    var detail by mutableStateOf<Int?>(null)
    var showSetup by mutableStateOf(false)

    var analysis by mutableStateOf<Library.Progress?>(null)
    private var analysisJob: Job? = null
    @Volatile private var stopFlag = false

    init { refreshDrives(auto = true) }

    fun refreshPermission() { permission = hasAllFiles(); if (permission && drives.isEmpty()) refreshDrives(auto = true) }

    fun refreshDrives(auto: Boolean = false) {
        if (!hasAllFiles()) return
        drives = lib.drives()
        val saved = prefs.getString("drive", null)
        val pick = drives.firstOrNull { it.dir.path == saved } ?: drive?.let { d -> drives.firstOrNull { it.dir == d.dir } }
            ?: drives.firstOrNull { it.removable } ?: drives.firstOrNull()
        selectDrive(pick, auto)
    }

    fun selectDrive(d: Drive?, auto: Boolean = false) {
        drive = d
        indexFiles = emptyList()
        if (d == null) return
        searchingIndex = true
        viewModelScope.launch {
            val found = withContext(Dispatchers.IO) { runCatching { lib.findIndexFiles(d) }.getOrDefault(emptyList()) }
            indexFiles = found
            searchingIndex = false
            val savedIdx = prefs.getString("index", null)?.let(::File)
            if (auto && !opened && prefs.getString("drive", null) == d.dir.path && savedIdx != null && savedIdx.exists()) open(savedIdx)
        }
    }

    // ---------- index.db selbst wählen ----------
    /** Ordner im Datei-Browser; null = Browser zu. */
    var browseDir by mutableStateOf<File?>(null)
    val browseRoots: List<Drive> get() = drives.ifEmpty { lib.drives() }

    fun browse(start: File? = null) {
        browseDir = start ?: drive?.dir ?: browseRoots.firstOrNull()?.dir ?: File("/storage")
    }

    /** Vom Benutzer gewählte Datei öffnen. Liegt sie auf einer USB-Festplatte, wird diese ausgewählt;
     *  liegt sie im Handy-Speicher (z. B. Download), bleibt die gewählte Festplatte für die Fotos. */
    fun pickFile(f: File) {
        browseDir = null
        if (!f.isFile) { error = "Datei nicht gefunden: ${f.path}"; return }
        if (!f.name.lowercase().endsWith(".db")) { error = "Das ist keine Index-Datei (.db): ${f.name}"; return }
        val d = lib.driveOf(f)
        if (d != null && (d.removable || drive == null)) drive = d
        if (indexFiles.none { it.file == f }) indexFiles = indexFiles + IndexFile(f, f.length() / 1048576.0)
        open(f)
    }

    /** Ergebnis der Android-Dateiauswahl: Pfad aus der Dokument-ID ermitteln. */
    fun pickUri(uri: android.net.Uri?) {
        uri ?: return
        val f = uriToFile(uri)
        if (f == null) { error = "Diese Datei kann die App nicht direkt öffnen. Bitte über „Ordner durchblättern“ wählen."; return }
        pickFile(f)
    }

    private fun uriToFile(uri: android.net.Uri): File? = runCatching {
        val id = android.provider.DocumentsContract.getDocumentId(uri)
        when {
            id.startsWith("raw:") -> File(id.removePrefix("raw:"))
            id.startsWith("primary:") -> File(Environment.getExternalStorageDirectory(), id.removePrefix("primary:"))
            ':' in id && !id.startsWith("msf:") -> File("/storage/" + id.substringBefore(':'), id.substringAfter(':'))
            else -> { // z. B. Downloads-Anbieter: Dateiname im Download-Ordner suchen
                val name = getApplication<Application>().contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)
                    ?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
                name?.let { File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), it) }
            }
        }
    }.getOrNull()?.takeIf { it.isFile }

    fun newIndexFile(d: Drive) = File(d.dir, "Bildsucher-Handy/daten/index.db")

    fun open(file: File) {
        val d = drive ?: return
        busy = "Öffne Index …"; error = null
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { lib.open(d, file) { busy = it } }
                prefs.edit().putString("drive", d.dir.path).putString("index", file.path).apply()
                folders = lib.topFolders()
                opened = true; showSetup = false
                results = emptyList(); resultTitle = ""
                val v = lib.vectors!!
                message = "${"%,d".format(v.size).replace(',', '.')} analysierte Bilder geladen" +
                    (if (v.junkCount() > 0) " · ${v.junkCount()} leere Grafiken ausgeblendet" else "") +
                    (if (lib.readOnly) " · Festplatte ist schreibgeschützt: Suchen geht, neue Bilder bitte am PC analysieren" else "")
            } catch (e: Throwable) {
                Log.e("Bildsucher", "Index öffnen", e)
                error = "Index konnte nicht geöffnet werden: ${e.message}"
            } finally { busy = null }
        }
    }

    fun search() {
        val q = query.trim()
        if (q.isEmpty() || !opened) return
        busy = "Suche …"
        viewModelScope.launch {
            try {
                val r = withContext(Dispatchers.Default) { lib.searchText(q, strenge.min, folder) }
                results = r; selected.clear()
                resultTitle = "${r.size} Treffer für „$q“"
            } catch (e: Throwable) {
                Log.e("Bildsucher", "Suche", e); error = "Suche fehlgeschlagen: ${e.message}"
            } finally { busy = null }
        }
    }

    fun similar(h: Hit) {
        busy = "Suche ähnliche Bilder …"
        viewModelScope.launch {
            val r = withContext(Dispatchers.Default) { lib.searchSimilar(h.index, folder) }
            results = r; selected.clear(); detail = null
            resultTitle = "${r.size} ähnliche Bilder wie ${h.file.name}"
            busy = null
        }
    }

    fun toggle(h: Hit) { if (!selected.remove(h.path)) selected.add(h.path) }
    fun selectAll() { selected.clear(); selected.addAll(results.map { it.path }) }

    fun copySelected() {
        val files = results.filter { it.path in selected }.map { it.file }
        if (files.isEmpty()) return
        busy = "Kopiere 0 / ${files.size} …"
        viewModelScope.launch {
            try {
                val dest = withContext(Dispatchers.IO) { lib.copyToPhone(files) { busy = "Kopiere $it / ${files.size} …" } }
                message = "${files.size} Bilder kopiert nach ${dest.path.removePrefix(Environment.getExternalStorageDirectory().path + "/")}"
                selected.clear()
            } catch (e: Throwable) { error = "Kopieren fehlgeschlagen: ${e.message}" } finally { busy = null }
        }
    }

    fun startAnalysis() {
        if (analysisJob?.isActive == true) return
        if (lib.readOnly) {
            error = "Die Festplatte ist am Handy schreibgeschützt (oft bei NTFS-Platten), daher können hier keine neuen Bilder " +
                "in den Index geschrieben werden. Neue Bilder bitte am PC analysieren – Suchen funktioniert normal."
            return
        }
        stopFlag = false
        analysis = Library.Progress("Starte …", 0, 0, 0, 0)
        analysisJob = viewModelScope.launch {
            try {
                val n = withContext(Dispatchers.Default) { lib.analyze(folder, { stopFlag }) { p -> analysis = p } }
                if (n > 0) {
                    withContext(Dispatchers.IO) { lib.reload { busy = it } }
                    folders = lib.topFolders()
                }
                message = if (n > 0) "$n neue Bilder analysiert" else "Keine neuen Bilder gefunden – alles schon im Index"
            } catch (e: Throwable) {
                Log.e("Bildsucher", "Analyse", e); error = "Analyse fehlgeschlagen: ${e.message}"
            } finally { analysis = null; busy = null }
        }
    }

    fun stopAnalysis() { stopFlag = true }
}
