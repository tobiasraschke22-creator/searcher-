package de.bildsucher.core

import java.text.Normalizer

/**
 * WordPiece-Tokenizer wie BertTokenizer (distilbert-base-multilingual-cased) der Windows-Version:
 * Groß/Klein bleibt erhalten, Akzente bleiben erhalten, Satzzeichen und CJK-Zeichen werden einzeln getrennt.
 */
class Tokenizer(vocabLines: List<String>, private val maxLen: Int = 128) {
    private val vocab = HashMap<String, Int>(vocabLines.size * 2)
    init { vocabLines.forEachIndexed { i, t -> if (t.isNotEmpty()) vocab.putIfAbsent(t, i) } }
    private val cls = vocab.getValue("[CLS]")
    private val sep = vocab.getValue("[SEP]")
    private val unk = vocab.getValue("[UNK]")
    val pad: Int = vocab["[PAD]"] ?: 0

    fun encode(text: String): IntArray {
        val ids = ArrayList<Int>()
        ids.add(cls)
        for (word in basicTokens(text)) {
            for (id in wordPiece(word)) {
                if (ids.size >= maxLen - 1) break
                ids.add(id)
            }
        }
        ids.add(sep)
        return ids.toIntArray()
    }

    private fun wordPiece(word: String): List<Int> {
        if (word.codePointCount(0, word.length) > 100) return listOf(unk)
        val out = ArrayList<Int>()
        var start = 0
        while (start < word.length) {
            var end = word.length
            var found: Int? = null
            while (start < end) {
                val sub = (if (start > 0) "##" else "") + word.substring(start, end)
                val id = vocab[sub]
                if (id != null) { found = id; break }
                end = word.offsetByCodePoints(end, -1)
            }
            if (found == null) return listOf(unk)
            out.add(found)
            start = end
        }
        return out
    }

    /** Leerzeichen-Trennung, Satzzeichen und CJK-Zeichen als eigene Wörter (BasicTokenizer). */
    private fun basicTokens(text0: String): List<String> {
        val text = Normalizer.normalize(text0, Normalizer.Form.NFC)
        val sb = StringBuilder()
        var i = 0
        while (i < text.length) {
            val cp = text.codePointAt(i)
            i += Character.charCount(cp)
            if (cp == 0 || cp == 0xFFFD || isControl(cp)) continue
            when {
                isWhitespace(cp) -> sb.append(' ')
                isCjk(cp) -> sb.append(' ').appendCodePoint(cp).append(' ')
                else -> sb.appendCodePoint(cp)
            }
        }
        val out = ArrayList<String>()
        for (tok in sb.split(' ')) {
            if (tok.isEmpty()) continue
            val cur = StringBuilder()
            var j = 0
            while (j < tok.length) {
                val cp = tok.codePointAt(j)
                j += Character.charCount(cp)
                if (isPunct(cp)) {
                    if (cur.isNotEmpty()) { out.add(cur.toString()); cur.setLength(0) }
                    out.add(String(Character.toChars(cp)))
                } else cur.appendCodePoint(cp)
            }
            if (cur.isNotEmpty()) out.add(cur.toString())
        }
        return out
    }

    private fun isWhitespace(cp: Int): Boolean =
        cp == ' '.code || cp == '\t'.code || cp == '\n'.code || cp == '\r'.code ||
            Character.getType(cp) == Character.SPACE_SEPARATOR.toInt()

    private fun isControl(cp: Int): Boolean {
        if (cp == '\t'.code || cp == '\n'.code || cp == '\r'.code) return false
        val t = Character.getType(cp)
        return t == Character.CONTROL.toInt() || t == Character.FORMAT.toInt() ||
            t == Character.PRIVATE_USE.toInt() || t == Character.SURROGATE.toInt() || t == Character.UNASSIGNED.toInt()
    }

    private fun isPunct(cp: Int): Boolean {
        if (cp in 33..47 || cp in 58..64 || cp in 91..96 || cp in 123..126) return true
        return when (Character.getType(cp)) {
            Character.CONNECTOR_PUNCTUATION.toInt(), Character.DASH_PUNCTUATION.toInt(),
            Character.START_PUNCTUATION.toInt(), Character.END_PUNCTUATION.toInt(),
            Character.INITIAL_QUOTE_PUNCTUATION.toInt(), Character.FINAL_QUOTE_PUNCTUATION.toInt(),
            Character.OTHER_PUNCTUATION.toInt() -> true
            else -> false
        }
    }

    private fun isCjk(cp: Int): Boolean =
        cp in 0x4E00..0x9FFF || cp in 0x3400..0x4DBF || cp in 0x20000..0x2A6DF || cp in 0x2A700..0x2B73F ||
            cp in 0x2B740..0x2B81F || cp in 0x2B820..0x2CEAF || cp in 0xF900..0xFAFF || cp in 0x2F800..0x2FA1F
}
