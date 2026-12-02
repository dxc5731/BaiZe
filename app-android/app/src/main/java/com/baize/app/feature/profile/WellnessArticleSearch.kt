package com.baize.app.feature.profile

import java.text.Normalizer
import java.util.Locale

internal class WellnessArticleSearch(articles: List<WellnessCatalogArticle>) {
    private data class Entry(
        val article: WellnessCatalogArticle,
        val title: String,
        val topics: String,
        val body: String
    )

    private val words = Regex("[\\p{L}\\p{N}]+")
    private val aliases = listOf(
        setOf("睡眠", "助眠", "安寝", "失眠", "睡前"),
        setOf("按摩", "按揉", "点按", "按穴"),
        setOf("拉伸", "舒展", "伸展", "导引"),
        setOf("呼吸", "调息", "吐纳"),
        setOf("喝茶", "茶饮", "泡茶")
    )
    private val entries = articles.map { article ->
        Entry(
            article = article,
            title = searchable(article.title),
            topics = searchable(
                listOf(article.category, article.summary, article.sourceOrigin, article.authorInfo, article.videoTitle.orEmpty())
                    .plus(article.sections.map { it.heading }).joinToString(" ")
            ),
            body = searchable(article.sections.joinToString(" ") { it.body })
        )
    }

    fun find(query: String, category: String): List<WellnessCatalogArticle> {
        val terms = words.findAll(normalize(query)).map { it.value }.distinct().toList()
        val candidates = entries.filter { category == "全部" || it.article.category == category }
        if (terms.isEmpty()) return candidates.map { it.article }
        return candidates.mapNotNull { entry ->
            if (terms.joinToString("") in entry.title) return@mapNotNull entry.article to 12 * terms.size
            val scores = terms.map { term ->
                val synonyms = aliases.firstOrNull { term in it }.orEmpty()
                when {
                    term in entry.title -> 8
                    term in entry.topics -> 5
                    synonyms.any { it in entry.title } -> 4
                    synonyms.any { it in entry.topics } -> 3
                    term in entry.body -> 1
                    else -> 0
                }
            }
            if (scores.any { it == 0 }) null else entry.article to scores.sum()
        }.sortedByDescending { it.second }.map { it.first }
    }

    private fun searchable(value: String) = words.findAll(normalize(value)).joinToString("") { it.value }

    private fun normalize(value: String) = Normalizer.normalize(value, Normalizer.Form.NFKC).lowercase(Locale.ROOT)
}
