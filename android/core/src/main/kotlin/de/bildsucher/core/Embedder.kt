package de.bildsucher.core

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.io.File
import java.nio.FloatBuffer
import java.nio.LongBuffer
import kotlin.math.sqrt

/** Was die App von den KI-Modellen braucht (austauschbar für Tests). */
interface Encoder {
    fun query(q: String): FloatArray
    fun images(inputs: List<FloatArray>): Array<FloatArray>
    fun closeImage() {}
}

/** KI-Modelle (ONNX) wie in der Windows-Version: Text und Bild -> normierter 512er Vektor. */
class Embedder(
    vocab: () -> List<String>,
    /** öffnet "text.onnx" bzw. "bild.onnx" (Datei oder auf Android direkt aus der APK eingeblendet) */
    private val open: (OrtEnvironment, String, OrtSession.SessionOptions) -> OrtSession,
    private val threads: Int = 4,
) : Encoder, AutoCloseable {
    constructor(dir: File, threads: Int = 4) : this(
        { File(dir, "vocab.txt").readLines(Charsets.UTF_8) },
        { env, name, o -> env.createSession(File(dir, name).path, o) }, threads)

    private val env = OrtEnvironment.getEnvironment()
    val tokenizer by lazy { Tokenizer(vocab()) }
    private var text: OrtSession? = null
    private var image: OrtSession? = null

    private fun opts() = OrtSession.SessionOptions().apply {
        setIntraOpNumThreads(threads)
        setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
    }

    @Synchronized private fun textSession() = text ?: open(env, "text.onnx", opts()).also { text = it }
    @Synchronized private fun imageSession() = image ?: open(env, "bild.onnx", opts()).also { image = it }

    /** Bildmodell freigeben (spart Speicher, wenn gerade nicht analysiert wird). */
    @Synchronized override fun closeImage() { image?.close(); image = null }

    fun texts(qs: List<String>): Array<FloatArray> {
        val enc = qs.map { tokenizer.encode(it) }
        val len = enc.maxOf { it.size }
        val ids = LongArray(qs.size * len) { tokenizer.pad.toLong() }
        val mask = LongArray(qs.size * len)
        enc.forEachIndexed { r, e -> e.forEachIndexed { c, v -> ids[r * len + c] = v.toLong(); mask[r * len + c] = 1 } }
        val shape = longArrayOf(qs.size.toLong(), len.toLong())
        OnnxTensor.createTensor(env, LongBuffer.wrap(ids), shape).use { ti ->
            OnnxTensor.createTensor(env, LongBuffer.wrap(mask), shape).use { tm ->
                textSession().run(mapOf("input_ids" to ti, "attention_mask" to tm)).use { res ->
                    @Suppress("UNCHECKED_CAST")
                    return (res[0].value as Array<FloatArray>)
                }
            }
        }
    }

    /** Suchtext wie Windows-Version: Wortanfänge groß + Mittel mit "ein Foto von …". */
    override fun query(q: String): FloatArray {
        val c = q.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
            .joinToString(" ") { it.substring(0, it.offsetByCodePoints(0, 1)).uppercase() + it.substring(it.offsetByCodePoints(0, 1)) }
        val v = texts(listOf(c, "ein Foto von $c"))
        return normalize(FloatArray(v[0].size) { (v[0][it] + v[1][it]) / 2f })
    }

    /** Bilder (je [3*224*224] aus Preprocess.clipInput) -> Vektoren. */
    override fun images(inputs: List<FloatArray>): Array<FloatArray> {
        val n = inputs.size
        val buf = FloatBuffer.allocate(n * 3 * Preprocess.SIZE * Preprocess.SIZE)
        inputs.forEach { buf.put(it) }
        buf.rewind()
        OnnxTensor.createTensor(env, buf, longArrayOf(n.toLong(), 3, Preprocess.SIZE.toLong(), Preprocess.SIZE.toLong())).use { t ->
            imageSession().run(mapOf("pixel_values" to t)).use { res ->
                @Suppress("UNCHECKED_CAST")
                return (res[0].value as Array<FloatArray>).map { normalize(it) }.toTypedArray()
            }
        }
    }

    override fun close() { text?.close(); image?.close(); text = null; image = null }

    companion object {
        fun normalize(v: FloatArray): FloatArray {
            var s = 0.0; for (x in v) s += x * x
            val n = sqrt(s).toFloat().takeIf { it > 0 } ?: 1f
            return FloatArray(v.size) { v[it] / n }
        }
    }
}
