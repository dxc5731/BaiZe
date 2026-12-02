package com.baize.app

import com.baize.app.core.auth.TokenManager
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.model.ChatConversationMetaDto
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.NineTendencyScoresDto
import com.baize.app.data.model.UserConfigDto
import com.baize.app.data.model.WearableHealthSnapshotDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.feature.profile.WellnessAndAcupointCatalog
import com.baize.app.feature.profile.WellnessArticleSearch
import com.baize.app.data.model.StarDto
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.EncodeHintType
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FullFeatureAndContractVerificationTest {

    @Test
    fun zxingQrCode_encodesAndDecodesRealPersonalCardPayload() {
        val payload = "https://baize.health/card?uid=baize-user-01&nick=%E8%8B%A5%E7%AB%B9&v=1"
        val hints = mapOf(
            EncodeHintType.CHARACTER_SET to "UTF-8",
            EncodeHintType.ERROR_CORRECTION to ErrorCorrectionLevel.M,
            EncodeHintType.MARGIN to 2
        )
        val size = 256
        val matrix = QRCodeWriter().encode(payload, BarcodeFormat.QR_CODE, size, size, hints)
        val pixels = IntArray(size * size) { idx ->
            val x = idx % size
            val y = idx / size
            if (matrix.get(x, y)) 0xFF1F3A44.toInt() else 0xFFFFFFFF.toInt()
        }

        val source = RGBLuminanceSource(size, size, pixels)
        val bitmap = BinaryBitmap(HybridBinarizer(source))
        val decoded = QRCodeReader().decode(bitmap)
        assertEquals(payload, decoded.text)
    }

    @Test
    fun orthodoxAcupointAndWellnessCatalog_validates43PointsAnd14Articles() {
        val points = WellnessAndAcupointCatalog.AllOrthodoxAcupoints
        assertEquals(43, points.size)
        val frontCount = points.count { !it.isBack }
        val backCount = points.count { it.isBack }
        assertEquals(22, frontCount)
        assertEquals(21, backCount)

        points.forEach { pt ->
            assertTrue("xRatio out of range for ${pt.name}", pt.xRatio in 0.02f..0.98f)
            assertTrue("yRatio out of range for ${pt.name}", pt.yRatio in 0.02f..0.98f)
            assertFalse("No parens in name: ${pt.name}", pt.name.contains("(") || pt.name.contains("（"))
            assertFalse("No parens in benefit: ${pt.benefit}", pt.benefit.contains("(") || pt.benefit.contains("（"))
            assertTrue(pt.region in WellnessAndAcupointCatalog.AcupointRegions)
            assertTrue(pt.symptomTag in WellnessAndAcupointCatalog.AcupointSymptoms)
        }

        val lowSleepWearable = WearableHealthSnapshotDto(sleepHours = 5.6f, stressIndex = 42, steps = 8200)
        val articlesSleep = WellnessAndAcupointCatalog.buildRankedArticles(
            lowSleepWearable,
            NineTendencyScoresDto(),
            "大雪"
        )
        assertEquals(16, articlesSleep.size)
        // 首屏前 5 篇遵循「图片为主、穿插 1 条视频」编排：第 1、3、4、5 篇为纯图片，第 2 篇为精选实操视频
        assertNull(articlesSleep[0].videoRawResId)
        assertNotNull(articlesSleep[1].videoRawResId)
        assertNull(articlesSleep[2].videoRawResId)
        assertNull(articlesSleep[3].videoRawResId)
        assertNull(articlesSleep[4].videoRawResId)
        assertEquals("art-five-tone-sleep", articlesSleep[0].id)
        assertTrue(articlesSleep[1].id in setOf("art-sleep-acupoint", "art-meditation-breath", "art-baduanjin-desk", "art-chenpi-tea", "art-neck-acupoint"))

        val highStressWearable = WearableHealthSnapshotDto(sleepHours = 7.6f, stressIndex = 72, steps = 5100)
        val articlesStress = WellnessAndAcupointCatalog.buildRankedArticles(
            highStressWearable,
            NineTendencyScoresDto(qiyu = 76),
            "大雪"
        )
        assertNull(articlesStress[0].videoRawResId)
        assertNotNull(articlesStress[1].videoRawResId)
        assertTrue(articlesStress[0].id in setOf("art-soothe-mood", "art-neck-acupoint", "art-solar-term"))
        assertTrue(articlesStress[1].id in setOf("art-chenpi-tea", "art-meditation-breath", "art-neck-acupoint"))
    }

    @Test
    fun dynamicTcmGuidance_usesCompletedAssistantTurnAndRespectsFoodTaboos() {
        val repo = ConversationRepository()
        val user = MessageUi("m1", "s1", "user", "我睡不着。建议喝一杯温水。", "2026-12-02T00:20:00+08:00")
        val reply = MessageUi("m2", "s1", "assistant",
            "可以轻揉神门穴。再轻按内关穴。你可以喝一杯陈皮玫瑰茶。《黄帝内经》提到起居有常。",
            user.createdAt)
        val config = UserConfigDto()
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user), "s1", config).isEmpty())
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user, reply.copy(sendStatus = "sending")), "s1", config).isEmpty())
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user, reply.copy(sendStatus = "failed_stream")), "s1", config).isEmpty())
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user, reply.copy(isSafetyAlert = true)), "s1", config).isEmpty())
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user, reply), "s2", config).isEmpty())
        val items = repo.buildDynamicTcmGuidance(listOf(user, reply), "s1", config)
        assertEquals(listOf("action", "action", "drink", "lore"), items.map { it.tabCategory })
        assertTrue(items.first().body.contains("可以轻揉神门穴"))
        assertTrue(items.all { it.body in reply.content })
        assertFalse(repo.buildDynamicTcmGuidance(listOf(user, reply), "s1", config.copy(ignoreFoods = listOf("玫瑰")))
            .any { it.tabCategory == "drink" })
        val mirror = reply.copy(content = "我听到了：" + user.content + "。这些感觉很真实，你想再跟我说说看吗？")
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user, reply, user, mirror), "s1", config).isEmpty())
        val noSuggestion = reply.copy(content = "不建议喝玫瑰茶。我陪着你。你什么时候散步？")
        assertTrue(repo.buildDynamicTcmGuidance(listOf(user, noSuggestion), "s1", config).isEmpty())

        val mentions = reply.copy(content = "想让节奏慢下来时，有些人会选择腹式呼吸。桌上那杯温热的牛奶也算是一种选择。古人说起居有常。腹式呼吸也有别的节奏。")
        val mentionedItems = repo.buildDynamicTcmGuidance(listOf(user, mentions), "s1", config)
        assertEquals(listOf("腹式呼吸", "温热的牛奶", "起居有常"), mentionedItems.map { it.title })
        assertTrue(mentionedItems.all { it.body in mentions.content })
        val mixed = reply.copy(content = "不建议喝玫瑰茶，也可以看看泡脚和拉伸。今晚在屋内关灯就好。")
        assertEquals(listOf("泡脚", "拉伸"), repo.buildDynamicTcmGuidance(listOf(user, mixed), "s1", config).map { it.title })
    }

    @Test
    fun dynamicTcmGuidance_keepsEveryMentionWithItsOriginalQuote() {
        val repo = ConversationRepository()
        val config = UserConfigDto(ignoreFoods = listOf("玫瑰", "伯爵"))
        val reply = MessageUi(
            "m2", "s1", "assistant",
            "不要喝红茶，浓茶或绿茶。可以喝陈皮玫瑰茶或红枣桂圆茶，或者试试温牛奶和桑葚茶，再喝一杯凤凰单丛茶，也可以喝杯伯爵红茶。" +
                "用温水泡脚，然后试试热敷、腹式呼吸，或轻揉手腕的神门与内关穴。" +
                "《黄帝内经》讲起居有常和顺时养生，也可以听听五音伴眠。",
            "2026-12-02T00:20:00+08:00"
        )
        val items = repo.buildDynamicTcmGuidance(listOf(reply), "s1", config)
        assertEquals(listOf("泡脚", "热敷", "腹式呼吸", "神门", "内关穴"), items.filter { it.tabCategory == "action" }.map { it.title })
        assertEquals(listOf("红枣桂圆茶", "温牛奶", "桑葚茶", "凤凰单丛茶"), items.filter { it.tabCategory == "drink" }.map { it.title })
        assertEquals(listOf("起居有常", "顺时养生", "五音伴眠"), items.filter { it.tabCategory == "lore" }.map { it.title })
        assertTrue(items.all { it.body in reply.content && it.title in it.body })
        assertEquals("五音伴眠", items.single { it.hasFiveToneEntry }.title)
        assertEquals(items.size, items.map { it.id }.distinct().size)
    }

    @Test
    fun wellnessSearch_matchesFragmentsAndFiltersCategories() {
        val catalog = WellnessAndAcupointCatalog.buildRankedArticles(WearableHealthSnapshotDto(), NineTendencyScoresDto(), "大雪")
        val index = WellnessArticleSearch(catalog)
        assertEquals("art-meditation-breath", index.find("燕坐 调息", "全部").first().id)
        assertTrue(index.find("拉伸", "导引").all { it.category == "导引" })
        assertTrue(index.find("燕坐调息", "茶饮").isEmpty())
    }

    @Test
    fun starArchives_preserveServerAnalysisAndClearSealOffPlaceholder() {
        val shell = StarDto("server-id", title = "原对话", summary = "本次对话已结束，内容已保留。",
            fourSymbol = "xuanwu", starHost = "斗宿", color = "xuanming", emotionType = "he", createdAt = "")
        val pending = ConversationRepository.normalizeStar(shell)
        assertNull(pending.starHost)
        assertNull(pending.color)
        assertEquals("", pending.summary)
        val actual = shell.copy(summary = "忙完小组汇报后，你和队友散了散步。", fourSymbol = "zhuque",
            starHost = "柳宿", color = "wenyu")
        val normalized = ConversationRepository.normalizeStar(actual)
        assertEquals("柳宿", normalized.starHost)
        assertEquals(actual.summary, normalized.summary)
        assertEquals("wenyu", normalized.color)
    }

    @Test
    fun multiConversationStore_isolatesSessionsRenamesDeletesAndVotes() {
        val initial = LocalCacheStore.loadConversations()
        assertTrue(initial.size >= 3)

        val convA = ChatConversationMetaDto(
            id = "conv-test-alpha",
            remoteSessionId = "remote-alpha",
            title = "测试新对话A",
            preview = "第一句心里话",
            createdAt = "2026-12-02T12:00:00+08:00",
            updatedAt = "2026-12-02T12:00:00+08:00"
        )
        LocalCacheStore.upsertConversation(convA)
        LocalCacheStore.saveConversationMessages(
            convA.id,
            listOf(
                MessageUi(id = "u1", sessionId = convA.id, role = "user", content = "你好白泽", createdAt = "2026-12-02T12:00:00+08:00"),
                MessageUi(id = "a1", sessionId = convA.id, role = "assistant", content = "我在听。", createdAt = "2026-12-02T12:00:05+08:00")
            )
        )

        // 开启另一段新对话并清空其草稿，验证不会误删 convA 的历史消息
        LocalCacheStore.setActiveConversationId("conv-test-beta")
        LocalCacheStore.clearDraftMessages()
        val loadedA = LocalCacheStore.loadConversationMessages(convA.id)
        assertEquals(2, loadedA.size)

        // 重命名与删除历史会话
        LocalCacheStore.renameConversation(convA.id, "已重命名夜话")
        assertEquals("已重命名夜话", LocalCacheStore.loadConversations().first { it.id == convA.id }.title)

        LocalCacheStore.deleteConversation(convA.id)
        assertTrue(LocalCacheStore.loadConversations().none { it.id == convA.id })

        // 中医卡片点赞/点踩反馈状态持久化
        LocalCacheStore.setTcmFeedbackVote("tcm-act-shenmen", "up")
        assertEquals("up", LocalCacheStore.getTcmFeedbackVote("tcm-act-shenmen"))
        LocalCacheStore.setTcmFeedbackVote("tcm-act-shenmen", null)
        assertNull(LocalCacheStore.getTcmFeedbackVote("tcm-act-shenmen"))
    }

    @Test
    fun smartBodyFatScale_threeWayWeightAndBmiSync() {
        TokenManager.updateWeightFromScale(63.8f)
        assertEquals("63.8", TokenManager.weightKgFlow.value)
        val snap = LocalCacheStore.loadWearableSnapshot()
        assertEquals(63.8f, snap.weightKg, 0.05f)
        assertTrue(snap.bmi in 15.0f..35.0f)
        assertTrue(snap.musclePct in 20.0f..60.0f)
    }
}
