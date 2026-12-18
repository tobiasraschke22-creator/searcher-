package de.bildsucher.core

import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min

/**
 * Bildaufbereitung wie in der Windows-Version (Pillow + CLIPImageProcessor), damit die Bildvektoren zum
 * vorhandenen Index passen:
 *  1. JPEG-"draft": grob verkleinern um 1/2, 1/4 oder 1/8 (Android: BitmapFactory inSampleSize)
 *  2. thumbnail(448x448) mit reducing_gap=2 (ganzzahlig mitteln, dann bikubisch)
 *  3. kürzeste Seite auf 224 (bikubisch), Mitte 224x224 ausschneiden, normalisieren (CLIP-Mittelwerte)
 * Bilder werden als RGB-IntArray (0xRRGGBB) übergeben, so läuft derselbe Code auf Android und im Test.
 */
object Preprocess {
    const val SIZE = 224
    private val MEAN = floatArrayOf(0.48145466f, 0.4578275f, 0.40821073f)
    private val STD = floatArrayOf(0.26862954f, 0.26130258f, 0.27577711f)

    class Rgb(val w: Int, val h: Int, val px: IntArray)

    /** Verkleinerungsfaktor des JPEG-Decoders (Pillow draft auf 448x448). */
    fun draftScale(w: Int, h: Int, target: Int = 448): Int {
        val scale = min(w / target, h / target)
        for (sc in intArrayOf(8, 4, 2, 1)) if (scale >= sc) return sc
        return 1
    }

    /** Pillow: ganzzahliges Verkleinern mit Mittelwert (Ränder: Teilblöcke). */
    fun reduce(im: Rgb, fx: Int, fy: Int): Rgb {
        if (fx <= 1 && fy <= 1) return im
        val w = (im.w + fx - 1) / fx; val h = (im.h + fy - 1) / fy
        val out = IntArray(w * h)
        for (y in 0 until h) for (x in 0 until w) {
            var r = 0; var g = 0; var b = 0; var n = 0
            val y1 = min((y + 1) * fy, im.h); val x1 = min((x + 1) * fx, im.w)
            for (yy in y * fy until y1) for (xx in x * fx until x1) {
                val p = im.px[yy * im.w + xx]
                r += (p shr 16) and 255; g += (p shr 8) and 255; b += p and 255; n++
            }
            out[y * w + x] = (((r + n / 2) / n) shl 16) or (((g + n / 2) / n) shl 8) or ((b + n / 2) / n)
        }
        return Rgb(w, h, out)
    }

    private fun bicubic(x0: Double): Double {
        val a = -0.5; val x = abs(x0)
        return when {
            x < 1.0 -> ((a + 2.0) * x - (a + 3.0)) * x * x + 1.0
            x < 2.0 -> (((x - 5.0) * x + 8.0) * x - 4.0) * a
            else -> 0.0
        }
    }

    private class Coeffs(val start: IntArray, val len: IntArray, val k: Array<DoubleArray>)

    private fun coeffs(inSize: Int, outSize: Int, box0: Double = 0.0, box1: Double = inSize.toDouble()): Coeffs {
        val scale = (box1 - box0) / outSize
        val fscale = max(scale, 1.0)
        val support = 2.0 * fscale
        val start = IntArray(outSize); val len = IntArray(outSize)
        val k = Array(outSize) { DoubleArray(0) }
        for (xx in 0 until outSize) {
            val center = box0 + (xx + 0.5) * scale
            val ss = 1.0 / fscale
            val xmin = max((center - support + 0.5).toInt(), 0)
            val xmax = min((center + support + 0.5).toInt(), inSize) - xmin
            val w = DoubleArray(max(xmax, 0))
            var ww = 0.0
            for (x in 0 until xmax) { val v = bicubic((x + xmin - center + 0.5) * ss); w[x] = v; ww += v }
            if (ww != 0.0) for (x in w.indices) w[x] /= ww
            start[xx] = xmin; len[xx] = xmax; k[xx] = w
        }
        return Coeffs(start, len, k)
    }

    private fun clip8(v: Double): Int { val r = floor(v + 0.5).toInt(); return if (r < 0) 0 else if (r > 255) 255 else r }

    /** Pillow resize(BICUBIC): erst horizontal, dann vertikal, jeweils auf 8 Bit gerundet. */
    fun resize(im: Rgb, w: Int, h: Int, box: DoubleArray? = null): Rgb {
        val bx0 = box?.get(0) ?: 0.0; val by0 = box?.get(1) ?: 0.0
        val bx1 = box?.get(2) ?: im.w.toDouble(); val by1 = box?.get(3) ?: im.h.toDouble()
        val ch = coeffs(im.w, w, bx0, bx1)
        val cv = coeffs(im.h, h, by0, by1)
        // nur die für die vertikale Richtung nötigen Zeilen horizontal rechnen
        val yFirst = cv.start.minOrNull() ?: 0
        val yLast = (0 until h).maxOfOrNull { cv.start[it] + cv.len[it] } ?: im.h
        val rows = yLast - yFirst
        val tmp = IntArray(w * rows)
        for (y in 0 until rows) {
            val src = (y + yFirst) * im.w
            for (x in 0 until w) {
                var r = 0.0; var g = 0.0; var b = 0.0
                val s = ch.start[x]; val kk = ch.k[x]
                for (i in 0 until ch.len[x]) {
                    val p = im.px[src + s + i]; val c = kk[i]
                    r += ((p shr 16) and 255) * c; g += ((p shr 8) and 255) * c; b += (p and 255) * c
                }
                tmp[y * w + x] = (clip8(r) shl 16) or (clip8(g) shl 8) or clip8(b)
            }
        }
        val out = IntArray(w * h)
        for (y in 0 until h) {
            val s = cv.start[y] - yFirst; val kk = cv.k[y]
            for (x in 0 until w) {
                var r = 0.0; var g = 0.0; var b = 0.0
                for (i in 0 until cv.len[y]) {
                    val p = tmp[(s + i) * w + x]; val c = kk[i]
                    r += ((p shr 16) and 255) * c; g += ((p shr 8) and 255) * c; b += (p and 255) * c
                }
                out[y * w + x] = (clip8(r) shl 16) or (clip8(g) shl 8) or clip8(b)
            }
        }
        return Rgb(w, h, out)
    }

    /** Pillow resize(size, BICUBIC, reducing_gap): bei starker Verkleinerung erst ganzzahlig mitteln. */
    fun resizeGap(im: Rgb, w: Int, h: Int, gap: Double = 2.0): Rgb {
        val fx = max((im.w.toDouble() / w / gap).toInt(), 1)
        val fy = max((im.h.toDouble() / h / gap).toInt(), 1)
        if (fx > 1 || fy > 1) {
            val red = reduce(im, fx, fy)
            val box = doubleArrayOf(0.0, 0.0, im.w.toDouble() / fx, im.h.toDouble() / fy)
            return resize(red, w, h, box)
        }
        return resize(im, w, h)
    }

    /** Pillow thumbnail((448,448)): Seitenverhältnis bleibt, nie vergrößern. */
    fun thumbnail(im: Rgb, max0: Int = 448): Rgb {
        if (max0 >= im.w && max0 >= im.h) return im
        val aspect = im.w.toDouble() / im.h
        var x = max0; var y = max0
        fun roundAspect(n: Double, key: (Int) -> Double): Int {
            val a = floor(n).toInt(); val b = ceil(n).toInt()
            return max(if (key(a) <= key(b)) a else b, 1)
        }
        if (x.toDouble() / y >= aspect) x = roundAspect(y * aspect) { abs(aspect - it.toDouble() / y) }
        else y = roundAspect(x / aspect) { if (it == 0) 0.0 else abs(aspect - x.toDouble() / it) }
        if (x == im.w && y == im.h) return im
        return resizeGap(im, x, y)
    }

    /** Wie load_for_embedding (ohne draft) + CLIPImageProcessor: liefert [3*224*224] (CHW). */
    fun clipInput(im0: Rgb): FloatArray {
        val im = thumbnail(im0)
        val short = min(im.w, im.h); val long = max(im.w, im.h)
        val nl = (SIZE.toLong() * long / short).toInt()
        val (nw, nh) = if (im.w <= im.h) SIZE to nl else nl to SIZE
        val r = if (nw == im.w && nh == im.h) im else resize(im, nw, nh)
        val top = (r.h - SIZE) / 2; val left = (r.w - SIZE) / 2
        val out = FloatArray(3 * SIZE * SIZE)
        val plane = SIZE * SIZE
        for (y in 0 until SIZE) for (x in 0 until SIZE) {
            val p = r.px[(y + top) * r.w + (x + left)]
            val i = y * SIZE + x
            out[i] = (((p shr 16) and 255) / 255f - MEAN[0]) / STD[0]
            out[plane + i] = (((p shr 8) and 255) / 255f - MEAN[1]) / STD[1]
            out[2 * plane + i] = ((p and 255) / 255f - MEAN[2]) / STD[2]
        }
        return out
    }

    /** Leere/einfarbige Fläche oder Mini-Grafik (wie Windows-Version: Seite < 32 px oder Streuung < 3). */
    fun isBlank(im: Rgb): Boolean {
        val n = im.px.size.toDouble()
        val sum = DoubleArray(3); val sq = DoubleArray(3)
        for (p in im.px) {
            val c = intArrayOf((p shr 16) and 255, (p shr 8) and 255, p and 255)
            for (k in 0..2) { sum[k] += c[k]; sq[k] += c[k].toDouble() * c[k] }
        }
        var maxStd = 0.0
        for (k in 0..2) { val m = sum[k] / n; maxStd = max(maxStd, kotlin.math.sqrt(max(sq[k] / n - m * m, 0.0))) }
        return maxStd < 3.0
    }
}
