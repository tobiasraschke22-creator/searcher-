package de.bildsucher

import android.app.Application
import android.graphics.Bitmap
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.test.core.app.ApplicationProvider
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.nio.file.Files

/** Bildschirmfotos der Oberfläche (zur Kontrolle), abgelegt unter build/screenshots. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-xxhdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ScreenshotTest {
    @get:Rule val rule = androidx.compose.ui.test.junit4.createAndroidComposeRule<androidx.activity.ComponentActivity>()
    private val out = File("build/screenshots").apply { mkdirs() }
    private val fx = File("../core/src/test/resources/fixtures")

    private fun shot(name: String) {
        repeat(4) { rule.mainClock.advanceTimeBy(400); rule.waitForIdle(); Thread.sleep(100) }
        val wmg = Class.forName("android.view.WindowManagerGlobal")
        val inst = wmg.getMethod("getInstance").invoke(null)
        val f = wmg.getDeclaredField("mViews").apply { isAccessible = true }
        @Suppress("UNCHECKED_CAST") val views = (f.get(inst) as List<android.view.View>).toList()
        val main = rule.activity.window.decorView
        val bmp = Bitmap.createBitmap(main.width, main.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread {
            val c = android.graphics.Canvas(bmp); c.drawColor(android.graphics.Color.WHITE)
            for (v in views) {
                if (v.width == 0) continue
                if (v !== main) c.drawColor(0x66000000)
                c.save(); c.translate((main.width - v.width) / 2f * (if (v === main) 0 else 1), (main.height - v.height) / 2f * (if (v === main) 0 else 1))
                v.draw(c); c.restore()
            }
        }
        File(out, "$name.png").outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun vm(): AppVm {
        val app = ApplicationProvider.getApplicationContext<Application>()
        val d = Files.createTempDirectory("platte").toFile()
        File(d, "Fotos").mkdirs()
        for (f in File(fx, "bilder").listFiles()!!) f.copyTo(File(d, "Fotos/" + f.name))
        val db = File(d, "Bildsucher/daten/index.db"); File(fx, "pc_index.db").copyTo(db)
        val vm = AppVm(app)
        val drv = Drive("USB-Festplatte", d, true)
        vm.drives = listOf(drv, Drive("Interner Speicher", File("/sdcard"), false)); vm.drive = drv
        vm.indexFiles = listOf(IndexFile(db, 71.3))
        vm.lib.open(drv, db) {}
        vm.opened = true
        return vm
    }

    @Test fun bildschirme() {
        val vm = vm()
        rule.mainClock.autoAdvance = false
        var mode by androidx.compose.runtime.mutableStateOf(0)
        rule.setContent {
            MaterialTheme(colorScheme = lightColorScheme(primary = Color(0xFF007AFF))) {
                when (mode) {
                    0 -> PermissionScreen()
                    1 -> SetupScreen(vm)
                    2 -> SearchScreen(vm)
                    3 -> DetailScreen(vm, 0)
                    5 -> SetupScreen(vm)
                    4 -> { SearchScreen(vm); AnalysisDialog(vm, Library.Progress("Analysiere neue Bilder", 120, 480, 71713, 3)) }
                }
            }
        }
        shot("1_zugriff")
        mode = 1; shot("2_einrichten")
        mode = 2; shot("3_suche_leer")
        val v = vm.lib.vectors!!
        vm.query = "Katze"
        vm.results = (0 until v.size).filter { !v.paths[it].contains(".app") && !v.paths[it].contains("leer") }
            .map { Hit(v.paths[it], vm.lib.fileOf(v.paths[it]), 0.27f - it * 0.01f, it) }
        vm.resultTitle = "${vm.results.size} Treffer für „Katze“"
        shot("4_treffer")
        vm.selected.addAll(vm.results.take(2).map { it.path }); shot("5_auswahl"); vm.selected.clear()
        vm.results = vm.results.sortedByDescending { it.path.endsWith("mittel.jpg") }
        mode = 3; shot("6_grossansicht")
        mode = 4; shot("7_analyse")
        File(vm.drive!!.dir, "Bildsucher/daten/thumbs").mkdirs(); File(vm.drive!!.dir, "Urlaub 2019").mkdirs()
        vm.browseDir = File("/storage"); mode = 5; shot("8_browser_start")
        vm.browseDir = File(vm.drive!!.dir, "Bildsucher/daten"); shot("9_browser_daten")
    }
}
