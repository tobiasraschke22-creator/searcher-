package de.bildsucher

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.WindowManager
import android.webkit.MimeTypeMap
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import coil.compose.AsyncImage
import coil.request.ImageRequest
import java.io.File

class MainActivity : ComponentActivity() {
    private val vm: AppVm by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val dark = isSystemInDarkTheme()
            MaterialTheme(colorScheme = if (dark) darkColorScheme(primary = Color(0xFF0A84FF)) else lightColorScheme(primary = Color(0xFF007AFF))) {
                // Bildschirm anlassen, solange analysiert wird
                LaunchedEffect(vm.analysis != null) {
                    if (vm.analysis != null) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
                App(vm)
            }
        }
    }

    override fun onResume() { super.onResume(); vm.refreshPermission() }
}

// ---------- Hilfen: Teilen / Öffnen ----------
private fun uriOf(ctx: android.content.Context, f: File): Uri = FileProvider.getUriForFile(ctx, "de.bildsucher.dateien", f)
private fun mimeOf(f: File) = MimeTypeMap.getSingleton().getMimeTypeFromExtension(f.extension.lowercase()) ?: "image/*"

fun share(ctx: android.content.Context, files: List<File>) {
    val list = files.take(100)
    val uris = ArrayList(list.map { uriOf(ctx, it) })
    val i = if (uris.size == 1) Intent(Intent.ACTION_SEND).apply { type = mimeOf(list[0]); putExtra(Intent.EXTRA_STREAM, uris[0]) }
    else Intent(Intent.ACTION_SEND_MULTIPLE).apply { type = "image/*"; putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris) }
    i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    ctx.startActivity(Intent.createChooser(i, "Teilen"))
}

fun openExternal(ctx: android.content.Context, f: File) {
    val i = Intent(Intent.ACTION_VIEW).setDataAndType(uriOf(ctx, f), mimeOf(f)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    ctx.startActivity(Intent.createChooser(i, "Öffnen mit"))
}

private fun nf(n: Int) = "%,d".format(n).replace(',', '.')

// ---------- Oberfläche ----------
@Composable
fun App(vm: AppVm) {
    val snack = remember { SnackbarHostState() }
    LaunchedEffect(vm.message) { vm.message?.let { snack.showSnackbar(it); vm.message = null } }
    LaunchedEffect(vm.error) { vm.error?.let { snack.showSnackbar(it, duration = SnackbarDuration.Long); vm.error = null } }

    Scaffold(snackbarHost = { SnackbarHost(snack) }) { pad ->
        Box(Modifier.fillMaxSize().padding(pad)) {
            when {
                !vm.permission -> PermissionScreen()
                !vm.opened || vm.showSetup -> SetupScreen(vm)
                else -> SearchScreen(vm)
            }
            vm.detail?.let { DetailScreen(vm, it) }
            vm.analysis?.let { AnalysisDialog(vm, it) }
            vm.busy?.let { b ->
                if (vm.analysis == null) Box(Modifier.fillMaxSize().background(Color(0x66000000)).clickable(enabled = false) {}, contentAlignment = Alignment.Center) {
                    Card { Row(Modifier.padding(20.dp), verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(28.dp)); Spacer(Modifier.width(16.dp)); Text(b)
                    } }
                }
            }
        }
    }
}

@Composable
fun PermissionScreen() {
    val ctx = LocalContext.current
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text("Bildsucher", fontSize = 28.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(12.dp))
        Text("Damit Bildsucher die Fotos auf deiner USB-Festplatte durchsuchen und den Index der PC-Version lesen kann, " +
            "braucht die App den Zugriff auf alle Dateien.")
        Spacer(Modifier.height(8.dp))
        Text("Es werden keine Daten ins Internet geschickt – die KI läuft komplett auf dem Handy.", color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(20.dp))
        Button(onClick = {
            val i = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + ctx.packageName))
            runCatching { ctx.startActivity(i) }.onFailure { ctx.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION)) }
        }) { Text("Zugriff erlauben") }
    }
}

@Composable
fun SetupScreen(vm: AppVm) {
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { vm.pickUri(it) }
    vm.browseDir?.let { FileBrowser(vm, it) }
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), contentPadding = PaddingValues(vertical = 16.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Festplatte & Index", fontSize = 24.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                if (vm.opened) TextButton(onClick = { vm.showSetup = false }) { Text("Zurück") }
            }
            Spacer(Modifier.height(4.dp))
            Text("1. Festplatte per USB-C anschließen und hier auswählen.", color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(8.dp))
        }
        items(vm.drives) { d ->
            Card(Modifier.fillMaxWidth().padding(vertical = 4.dp).clickable { vm.selectDrive(d) },
                colors = CardDefaults.cardColors(containerColor = if (vm.drive?.dir == d.dir) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant)) {
                Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = vm.drive?.dir == d.dir, onClick = { vm.selectDrive(d) })
                    Column { Text(d.name, fontWeight = FontWeight.SemiBold); Text(if (d.removable) "USB / extern · ${d.dir.path}" else "Interner Speicher", fontSize = 12.sp) }
                }
            }
        }
        item {
            if (vm.drives.none { it.removable }) Text("Keine USB-Festplatte gefunden. Anschließen (ggf. Benachrichtigung „USB-Speicher“ antippen) und dann aktualisieren. " +
                "Hinweis: Viele Handys können NTFS-formatierte Platten nicht lesen, nur exFAT/FAT32.",
                color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(vertical = 8.dp))
            OutlinedButton(onClick = { vm.refreshDrives() }) { Icon(Icons.Default.Refresh, null); Spacer(Modifier.width(6.dp)); Text("Laufwerke aktualisieren") }
            Spacer(Modifier.height(20.dp))
            Text("2. Index wählen", fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
            Text("Die index.db der PC-Version liegt im Ordner „daten“ neben der Bildsucher.exe. Gefunden wird sie auf der Festplatte und in „Download“/„Dokumente“ des Handys.",
                color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 13.sp)
            Spacer(Modifier.height(8.dp))
            if (vm.searchingIndex) Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Suche index.db …") }
        }
        items(vm.indexFiles) { f ->
            Card(Modifier.fillMaxWidth().padding(vertical = 4.dp).clickable { vm.open(f.file) }) {
                Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Default.Search, null, tint = MaterialTheme.colorScheme.primary)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(f.file.path.substringAfter("/storage/").substringAfter('/'), fontWeight = FontWeight.SemiBold)
                        Text("%.1f MB · antippen zum Öffnen".format(f.sizeMb), fontSize = 12.sp)
                    }
                }
            }
        }
        item {
            if (!vm.searchingIndex && vm.indexFiles.isEmpty() && vm.drive != null)
                Text("Keine index.db automatisch gefunden – bitte selbst auswählen:", modifier = Modifier.padding(vertical = 6.dp))
            Spacer(Modifier.height(4.dp))
            Button(onClick = { vm.browse() }, modifier = Modifier.fillMaxWidth()) {
                Icon(Icons.Default.Search, null); Spacer(Modifier.width(8.dp)); Text("index.db selbst suchen (Ordner durchblättern)")
            }
            OutlinedButton(onClick = { runCatching { picker.launch(arrayOf("*/*")) }.onFailure { vm.error = "Dateiauswahl nicht verfügbar" } },
                modifier = Modifier.fillMaxWidth()) { Text("Android-Dateiauswahl öffnen") }
            Spacer(Modifier.height(12.dp))
            vm.drive?.let { d ->
                Spacer(Modifier.height(8.dp))
                OutlinedButton(onClick = { vm.open(vm.newIndexFile(d)) }) { Text("Neuen Index auf der Festplatte anlegen") }
                Text("Dann werden alle Bilder auf dem Handy analysiert (dauert lange). Besser: index.db vom PC benutzen.",
                    fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

/** Einfacher Datei-Browser: Ordner und .db-Dateien, Laufwerke als Einstieg. */
@Composable
fun FileBrowser(vm: AppVm, dir: File) {
    val roots = remember { vm.browseRoots }
    val atRoot = dir.path == "/storage"
    val entries = remember(dir) {
        if (atRoot) roots.map { it.dir }
        else (dir.listFiles() ?: emptyArray()).filter { (it.isDirectory && !it.name.startsWith(".")) || it.name.lowercase().endsWith(".db") }
            .sortedWith(compareBy<File>({ !(it.isFile && Library.isIndexName(it.name)) }, { it.isFile }, { !it.name.lowercase().contains("bildsucher") }, { it.name.lowercase() }))
    }
    val rootOf = roots.firstOrNull { dir.path == it.dir.path }
    BackHandler { vm.browseDir = if (atRoot) null else if (rootOf != null) File("/storage") else dir.parentFile }
    androidx.compose.ui.window.Dialog(onDismissRequest = { vm.browseDir = null },
        properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize()) {
            Column {
                Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = { vm.browseDir = null }) { Icon(Icons.Default.Close, "Schließen") }
                    Column(Modifier.weight(1f)) {
                        Text("index.db auswählen", fontWeight = FontWeight.Bold, fontSize = 18.sp)
                        Text(if (atRoot) "Speicherort wählen" else dir.path, fontSize = 12.sp, maxLines = 2,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                HorizontalDivider()
                LazyColumn(Modifier.weight(1f)) {
                    if (!atRoot) item {
                        BrowserRow("⬆️", if (rootOf != null) "Speicherorte" else "Übergeordneter Ordner", null) {
                            vm.browseDir = if (rootOf != null) File("/storage") else dir.parentFile
                        }
                    }
                    items(entries, key = { it.path }) { f ->
                        val drv = if (atRoot) roots.firstOrNull { it.dir == f } else null
                        when {
                            drv != null -> BrowserRow(if (drv.removable) "💽" else "📱", drv.name, f.path) { vm.browseDir = f }
                            f.isDirectory -> BrowserRow("📁", f.name, null) { vm.browseDir = f }
                            else -> BrowserRow("🗂️", f.name, "%.1f MB · antippen zum Öffnen".format(f.length() / 1048576.0), highlight = true) { vm.pickFile(f) }
                        }
                    }
                    if (entries.isEmpty()) item {
                        Text(if (atRoot) "Kein Speicher gefunden." else "Leer (keine Ordner oder .db-Dateien).", Modifier.padding(16.dp),
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                Text("Die index.db der PC-Version liegt im Ordner „daten“ neben der Bildsucher.exe.", Modifier.padding(12.dp),
                    fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun BrowserRow(icon: String, title: String, sub: String?, highlight: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(icon, fontSize = 22.sp)
        Spacer(Modifier.width(14.dp))
        Column {
            Text(title, fontWeight = if (highlight) FontWeight.Bold else FontWeight.Normal,
                color = if (highlight) MaterialTheme.colorScheme.primary else Color.Unspecified)
            sub?.let { Text(it, fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalFoundationApi::class)
@Composable
fun SearchScreen(vm: AppVm) {
    val ctx = LocalContext.current
    val focus = LocalFocusManager.current
    var menu by remember { mutableStateOf(false) }
    var folderMenu by remember { mutableStateOf(false) }
    BackHandler(enabled = vm.selected.isNotEmpty()) { vm.selected.clear() }

    Column(Modifier.fillMaxSize()) {
        TopAppBar(
            title = {
                Column {
                    Text("Bildsucher", fontWeight = FontWeight.Bold)
                    val v = vm.lib.vectors
                    Text("${nf(v?.size ?: 0)} Bilder · ${vm.lib.drive?.name ?: ""}", fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            },
            actions = {
                IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, "Menü") }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text("Neue Bilder analysieren" + (vm.folder?.let { " (in $it)" } ?: "")) },
                        leadingIcon = { Icon(Icons.Default.Refresh, null) }, onClick = { menu = false; vm.startAnalysis() })
                    DropdownMenuItem(text = { Text("Festplatte / Index wechseln") }, leadingIcon = { Icon(Icons.Default.Settings, null) },
                        onClick = { menu = false; vm.showSetup = true; vm.refreshDrives() })
                    DropdownMenuItem(text = { Text("Info zum Index") }, leadingIcon = { Icon(Icons.Default.Info, null) }, onClick = {
                        menu = false
                        val v = vm.lib.vectors
                        vm.message = "Index: ${vm.lib.indexFile?.path} · ${nf(v?.size ?: 0)} Bilder auf ${vm.lib.letter}: · " +
                            "${nf(v?.junkCount() ?: 0)} leere Grafiken ausgeblendet" + (if (vm.lib.otherDrive > 0) " · ${nf(vm.lib.otherDrive)} auf anderen Laufwerken" else "")
                    })
                }
            })
        OutlinedTextField(
            value = vm.query, onValueChange = { vm.query = it },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp),
            placeholder = { Text("Was suchst du? z. B. Katze, Strand, Geburtstagstorte") },
            leadingIcon = { Icon(Icons.Default.Search, null) },
            trailingIcon = { if (vm.query.isNotEmpty()) IconButton(onClick = { vm.query = "" }) { Icon(Icons.Default.Close, "Leeren") } },
            singleLine = true, shape = RoundedCornerShape(14.dp),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { focus.clearFocus(); vm.search() }))
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Box {
                FilterChip(selected = vm.folder != null, onClick = { folderMenu = true },
                    label = { Text(vm.folder ?: "Ganze Festplatte", maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    leadingIcon = { Icon(Icons.Default.Home, null, Modifier.size(16.dp)) })
                DropdownMenu(expanded = folderMenu, onDismissRequest = { folderMenu = false }) {
                    DropdownMenuItem(text = { Text("Ganze Festplatte") }, onClick = { folderMenu = false; vm.folder = null; if (vm.query.isNotBlank()) vm.search() })
                    vm.folders.take(60).forEach { (f, n) ->
                        DropdownMenuItem(text = { Text("$f  (${nf(n)})") }, onClick = { folderMenu = false; vm.folder = f; if (vm.query.isNotBlank()) vm.search() })
                    }
                }
            }
            Spacer(Modifier.width(8.dp))
            Strenge.entries.forEach { s ->
                FilterChip(selected = vm.strenge == s, onClick = { vm.strenge = s; if (vm.query.isNotBlank()) vm.search() }, label = { Text(s.label) })
                Spacer(Modifier.width(6.dp))
            }
        }
        if (vm.resultTitle.isNotEmpty()) Text(vm.resultTitle, Modifier.padding(horizontal = 14.dp, vertical = 2.dp), fontSize = 13.sp,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        Box(Modifier.weight(1f)) {
            if (vm.results.isEmpty()) {
                Column(Modifier.fillMaxSize().padding(32.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(Icons.Default.Search, null, Modifier.size(48.dp), tint = MaterialTheme.colorScheme.primary)
                    Spacer(Modifier.height(10.dp))
                    Text(if (vm.resultTitle.isEmpty()) "Beschreibe, was auf dem Bild sein soll" else "Nichts gefunden – „Strenge“ auf „Locker“ oder „Alle“ stellen",
                        fontWeight = FontWeight.SemiBold)
                    Text("Die KI läuft komplett auf dem Handy, ohne Internet.", fontSize = 13.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            } else {
                LazyVerticalGrid(columns = GridCells.Adaptive(108.dp), contentPadding = PaddingValues(6.dp, 6.dp, 6.dp, 90.dp)) {
                    itemsIndexed(vm.results, key = { _, h -> h.path }) { i, h ->
                        val sel = h.path in vm.selected
                        Box(Modifier.padding(3.dp).aspectRatio(1f).clip(RoundedCornerShape(10.dp))
                            .background(MaterialTheme.colorScheme.surfaceVariant)
                            .then(if (sel) Modifier.border(3.dp, MaterialTheme.colorScheme.primary, RoundedCornerShape(10.dp)) else Modifier)
                            .combinedClickable(onClick = { if (vm.selected.isNotEmpty()) vm.toggle(h) else vm.detail = i }, onLongClick = { vm.toggle(h) })) {
                            AsyncImage(model = ImageRequest.Builder(ctx).data(h.file).size(320).crossfade(true).build(),
                                contentDescription = h.file.name, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                            Text("${(h.score * 100).toInt()}", color = Color.White, fontSize = 10.sp,
                                modifier = Modifier.align(Alignment.TopEnd).padding(4.dp).background(Color(0x99000000), RoundedCornerShape(6.dp)).padding(horizontal = 4.dp))
                            if (sel) Box(Modifier.align(Alignment.TopStart).padding(5.dp).size(22.dp).background(MaterialTheme.colorScheme.primary, CircleShape), contentAlignment = Alignment.Center) {
                                Icon(Icons.Default.Check, null, tint = Color.White, modifier = Modifier.size(16.dp))
                            }
                        }
                    }
                }
            }
            if (vm.selected.isNotEmpty()) {
                Card(Modifier.align(Alignment.BottomCenter).padding(12.dp).fillMaxWidth(), elevation = CardDefaults.cardElevation(8.dp)) {
                    Row(Modifier.padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("${vm.selected.size} ausgewählt", Modifier.weight(1f).padding(start = 8.dp), fontWeight = FontWeight.SemiBold)
                        TextButton(onClick = { vm.selectAll() }) { Text("Alle") }
                        IconButton(onClick = { share(ctx, vm.results.filter { it.path in vm.selected }.map { it.file }) }) { Icon(Icons.Default.Share, "Teilen") }
                        TextButton(onClick = { vm.copySelected() }) { Text("Aufs Handy") }
                        IconButton(onClick = { vm.selected.clear() }) { Icon(Icons.Default.Close, "Auswahl aufheben") }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailScreen(vm: AppVm, start: Int) {
    val ctx = LocalContext.current
    val list = vm.results
    if (list.isEmpty()) { vm.detail = null; return }
    val pager = rememberPagerState(initialPage = start.coerceIn(0, list.size - 1)) { list.size }
    BackHandler { vm.detail = null }
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        HorizontalPager(state = pager, modifier = Modifier.fillMaxSize()) { p ->
            AsyncImage(model = ImageRequest.Builder(ctx).data(list[p].file).size(2048).build(), contentDescription = null,
                contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
        }
        val h = list[pager.currentPage]
        val meta by produceState<Meta?>(null, h.path) { value = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { vm.lib.meta(h.path) } }
        Row(Modifier.fillMaxWidth().background(Color(0x88000000)).padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { vm.detail = null }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Zurück", tint = Color.White) }
            Text(h.file.name, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text("${pager.currentPage + 1} / ${list.size}", color = Color.White, fontSize = 12.sp, modifier = Modifier.padding(end = 10.dp))
        }
        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Color(0xAA000000)).padding(12.dp)) {
            val m = meta
            val info = listOfNotNull(
                m?.date?.let { d -> d.take(10).split('-').reversed().joinToString(".") + (d.drop(11).take(5).takeIf { it.isNotBlank() && it != "00:00" }?.let { " · $it" } ?: "") },
                m?.cam, m?.w?.let { "${m.w} × ${m.h}" }, "Ähnlichkeit ${(h.score * 100).toInt()} %")
            Text(info.joinToString("  ·  "), color = Color.White, fontSize = 13.sp)
            m?.title?.let { Text(it, color = Color.White, fontSize = 13.sp) }
            Text(h.file.path.substringAfter("/storage/").substringAfter('/'), color = Color(0xFFBBBBBB), fontSize = 11.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(6.dp))
            Row(horizontalArrangement = Arrangement.SpaceEvenly, modifier = Modifier.fillMaxWidth()) {
                DetailButton(Icons.Default.Share, "Teilen") { share(ctx, listOf(h.file)) }
                DetailButton(Icons.Default.PlayArrow, "Öffnen") { openExternal(ctx, h.file) }
                DetailButton(Icons.Default.Search, "Ähnliche") { vm.similar(h) }
                DetailButton(if (h.path in vm.selected) Icons.Default.Check else Icons.Default.Add, if (h.path in vm.selected) "Markiert" else "Markieren") { vm.toggle(h) }
            }
        }
    }
}

@Composable
private fun DetailButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.clip(RoundedCornerShape(8.dp)).clickable(onClick = onClick).padding(8.dp)) {
        Icon(icon, label, tint = Color.White)
        Text(label, color = Color.White, fontSize = 11.sp)
    }
}

@Composable
fun AnalysisDialog(vm: AppVm, p: Library.Progress) {
    AlertDialog(
        onDismissRequest = {},
        title = { Text("Neue Bilder analysieren") },
        text = {
            Column {
                Text(p.phase + if (p.total > 0) " ${nf(p.done)} / ${nf(p.total)}" else "")
                Spacer(Modifier.height(10.dp))
                if (p.total > 0) LinearProgressIndicator(progress = { p.done.toFloat() / p.total }, modifier = Modifier.fillMaxWidth())
                else LinearProgressIndicator(Modifier.fillMaxWidth())
                Spacer(Modifier.height(10.dp))
                Text("${nf(p.found)} Bilder gefunden" + (if (p.total > 0) " · ${nf(p.found - p.total)} schon im Index" else "") +
                    (if (p.skipped > 0) " · ${nf(p.skipped)} übersprungen (leer/defekt)" else ""), fontSize = 13.sp)
                Spacer(Modifier.height(6.dp))
                Text("Der Bildschirm bleibt an. Neue Ergebnisse landen in der index.db – auch der PC kann sie dann nutzen.",
                    fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        confirmButton = { TextButton(onClick = { vm.stopAnalysis() }) { Text("Stoppen") } })
}
