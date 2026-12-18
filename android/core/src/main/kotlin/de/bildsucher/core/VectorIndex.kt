package de.bildsucher.core

import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Alle Bildvektoren im Speicher (n x 512, float32) mit Suche wie in der Windows-Version:
 * Skalarprodukt, leere/einfarbige Grafiken und Programmordner ausblenden, Schwelle, beste zuerst.
 */
class VectorIndex(val paths: Array<String>, val data: FloatArray, val dim: Int = 512) {
    val size get() = paths.size
    private var junk: BooleanArray? = null

    data class Hit(val i: Int, val score: Float)

    fun vector(i: Int): FloatArray = data.copyOfRange(i * dim, (i + 1) * dim)

    /** blank: Vektoren einfarbiger Flächen (Asset blank.bin). Schwelle 0.88 wie Windows-Version. */
    fun markJunk(blank: Array<FloatArray>, threshold: Float = 0.88f) {
        val j = BooleanArray(size)
        for (i in 0 until size) {
            if (Paths.isJunkPath(paths[i])) { j[i] = true; continue }
            val o = i * dim
            for (b in blank) {
                var s = 0f
                for (k in 0 until dim) s += data[o + k] * b[k]
                if (s > threshold) { j[i] = true; break }
            }
        }
        junk = j
    }

    fun junkCount() = junk?.count { it } ?: 0

    fun search(q: FloatArray, minScore: Float, limit: Int, include: (Int) -> Boolean = { true }, skipJunk: Boolean = true): List<Hit> {
        val j = junk
        val scores = FloatArray(size)
        val idx = ArrayList<Int>()
        for (i in 0 until size) {
            if (skipJunk && j != null && j[i]) continue
            if (!include(i)) continue
            val o = i * dim
            var s = 0f
            for (k in 0 until dim) s += data[o + k] * q[k]
            if (s >= minScore) { scores[i] = s; idx.add(i) }
        }
        idx.sortByDescending { scores[it] }
        return idx.take(limit).map { Hit(it, scores[it]) }
    }

    companion object {
        /** Vektor aus der Datenbank (Python: float32.tobytes(), little endian). */
        fun fromBlob(b: ByteArray, dst: FloatArray, offset: Int) {
            ByteBuffer.wrap(b).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(dst, offset, b.size / 4)
        }

        fun toBlob(v: FloatArray): ByteArray {
            val bb = ByteBuffer.allocate(v.size * 4).order(ByteOrder.LITTLE_ENDIAN)
            bb.asFloatBuffer().put(v)
            return bb.array()
        }

        /** blank.bin: int32 n, int32 dim, dann n*dim float32 (little endian). */
        fun readBlank(bytes: ByteArray): Array<FloatArray> {
            val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            val n = bb.int; val d = bb.int
            return Array(n) { FloatArray(d) { bb.float } }
        }
    }
}
