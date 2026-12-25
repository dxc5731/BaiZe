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
    fun healthCalibration_preservesNullConfidenceAndWilsonInterval() {
        val gson = com.google.gson.Gson()
        val type = com.baize.app.data.model.HealthResponseDto::class.java
        val empty = gson.fromJson("""{"confidence_pct":null,"coverage_pct":40.0,"assessment":null}""", type)
        assertNull(empty.confidencePct)
        assertNull(empty.assessment)
        assertEquals(40.0, empty.coveragePct!!, 0.001)
        val measured = gson.fromJson("""{"confidence_pct":94,"confidence_interval_pct":[87.52,97.22],"delta_task":4,"confidence_status":"calibrated"}""", type)
        assertEquals(listOf(87.52, 97.22), measured.confidenceIntervalPct)
        assertEquals(94.0, measured.confidencePct!!, 0.001)
    }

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
    fun profileWeight_doesNotCreateWearableMeasurements() {
        TokenManager.updateWeightFromScale(63.8f)
        assertEquals("63.8", TokenManager.weightKgFlow.value)
        val snap = LocalCacheStore.loadWearableSnapshot()
        assertNull(snap.weightKg)
        assertNull(snap.bmi)
        assertNull(snap.musclePct)
        val demo = com.baize.app.data.model.DemoSnapshotFactory.createSandboxDemo()
        assertTrue(demo.isDemo)
        assertEquals(74, demo.currentHr)
    }
    @Test
    fun serverMetadata_recognizesFrozenSafetyFlagAndActionCode() {
        val event = com.baize.app.core.network.SseFrameAccumulator.parseEvent(
            "response_meta", """{"action_card_id":null,"action_card_code":"AC-1","safety_intercepted":true}"""
        ) as com.baize.app.core.network.ParsedSseEvent.ResponseMeta
        assertTrue(event.isSafetyAlert)
        assertEquals("AC-1", event.actionCardId)
    }

    @Test
    fun wf3Profile_acceptsCompleteNestedFieldsAndDoesNotInventMissingValues() {
        val gson = com.google.gson.Gson()
        val type = com.baize.app.data.model.RemoteProfileDto::class.java
        val profile = gson.fromJson(
            """
            {
              "portrait": {
                "constitution": {
                  "scores": {"pinghe":71,"qixu":62,"yangxu":44,"yinxu":58,"tanshi":34,"shire":31,"xueyu":39,"qiyu":68,"tebing":26},
                  "primary_tendency": "pinghe",
                  "secondary_tendencies": ["qiyu", "qixu"],
                  "summary_text": "整体呈平和兼气郁日常倾向参考。"
                },
                "emotion_weather": "近期思虑略有起伏，晚间放慢节奏更安稳。",
                "stress_wordcloud": [
                  {"word": "作息节律", "weight": 65, "four_symbol": "xuanwu"},
                  {"word": "期末复习", "weight": 88, "four_symbol": "baihu"}
                ],
                "rhythm": {
                  "score": 82,
                  "comment": "近一周存在少量晚睡波动。",
                  "breathing_effect_note": "正念呼吸后心率平均平复约 11.0 BPM"
                },
                "care_notes": {
                  "tea": "陈皮温水慢饮",
                  "diet": "三餐温热规律",
                  "acupoint": "内关穴轻揉 2 分钟",
                  "routine": "晚间 23:00 前放松"
                },
                "disclaimer": "仅作日常养生倾向参考，不作为临床医疗诊断依据。"
              },
              "config_suggestions": [
                {"field": "ignore_foods", "action": "append", "value": ["牛奶", 12]},
                {"field": "ignore_foods", "action": "append", "value": "生冷冰饮"},
                {"field": "sensitive_topics", "action": "append", "value": "考试"}
              ],
              "evidence": [
                {"source": "quiz", "ref": "req-quiz-1"},
                {"source": "star", "ref": "star-1"}
              ],
              "updated_at": "2026-12-09T15:00:00Z"
            }
            """.trimIndent(),
            type
        )
        assertTrue(profile.hasPortrait)
        assertEquals(71, profile.nineTendencies?.pinghe)
        assertEquals("整体呈平和兼气郁日常倾向参考。", profile.constitutionSummary)
        assertEquals("近期思虑略有起伏，晚间放慢节奏更安稳。", profile.emotionWeather)
        assertEquals(82, profile.rhythmScore)
        assertEquals("近一周存在少量晚睡波动。", profile.rhythmComment)
        assertEquals("正念呼吸后心率平均平复约 11.0 BPM", profile.breathingEffectNote)
        assertEquals(listOf("期末复习", "作息节律"), profile.stressWords.map { it.word })
        assertEquals("陈皮温水慢饮", profile.careNotes?.tea)
        assertEquals("晚间 23:00 前放松", profile.careNotes?.routine)
        assertEquals(listOf("牛奶", "生冷冰饮"), profile.pendingFoodTaboos)
        assertEquals(2, profile.evidence?.size)
        assertEquals("2026-12-09T15:00:00Z", profile.updatedAt)

        val emptyProfile = gson.fromJson("""{"portrait":null,"config_suggestions":[],"evidence":[]}""", type)
        assertFalse(emptyProfile.hasPortrait)
        assertNull(emptyProfile.nineTendencies)
        assertNull(emptyProfile.emotionWeather)
        assertNull(emptyProfile.rhythmScore)

        assertNull(gson.fromJson("""{"portrait":{"constitution":{"scores":{"pinghe":71}}}}""", type).nineTendencies)
    }

    @Test
    fun wf3TriggerRequest_serializesOnboardingQuizAndStarArchivedPayloadsMatchingBackendSchema() {
        val gson = com.google.gson.Gson()
        val quizMap = ConversationRepository.buildQuizPayloadForWf3(
            choices = listOf(1, 2, 1, 1, 1, 2, 0, 1, 2, 1),
            finalFoods = listOf("牛奶乳制品", "生冷冰饮")
        )
        assertEquals("cold_limbs", quizMap["q1_temp_feeling"])
        assertEquals("tense_sigh", quizMap["q2_energy"])
        assertEquals("hard_to_fall", quizMap["q3_sleep"])
        assertEquals("cold_sensitive", quizMap["q4_digestion"])
        assertEquals("stiff_ache", quizMap["q5_sensitivity"])
        assertEquals("empathy_first", quizMap["q6_comfort_style"])
        assertEquals("gentle", quizMap["q7_persona"])
        assertEquals(listOf("牛奶乳制品", "生冷冰饮"), quizMap["ignore_foods"])

        val req = com.baize.app.data.model.ProfileTriggerRequest(
            trigger = "onboarding_quiz",
            quiz = quizMap,
            rhythmStats = com.baize.app.data.model.RhythmStatsInputDto(
                lateNightSessions7d = 2,
                avgHrDropAfterBreathing = 10.5f
            )
        )
        val json = gson.toJsonTree(req).asJsonObject
        assertEquals("onboarding_quiz", json.get("trigger").asString)
        assertEquals("cold_limbs", json.getAsJsonObject("quiz").get("q1_temp_feeling").asString)
        assertEquals(2, json.getAsJsonObject("rhythm_stats").get("late_night_sessions_7d").asInt)

        val star = StarDto(
            id = "star-real-1",
            title = "期末高数压力",
            summary = "复习微积分感到紧绷",
            emotionType = "you",
            tags = listOf("高数复习", "深夜晚睡", "伴聊凝星"),
            createdAt = "2026-12-09T23:30:00+08:00"
        )
        val clues = ConversationRepository.buildCluesFromStar(star)
        assertNotNull(clues)
        assertTrue("高数复习" in clues!!.stressKeywords)
        assertFalse("伴聊凝星" in clues.stressKeywords)
    }

    @Test
    fun wf6ReportAndDevicePrimaryContracts_alignWithBackendSnakeCaseFields() {
        val gson = com.google.gson.Gson()
        val reportReqJson = gson.toJsonTree(
            com.baize.app.data.model.ReportCreateRequestDto(
                style = "guofeng_scroll",
                periodStart = "2026-12-03",
                periodEnd = "2026-12-09"
            )
        ).asJsonObject
        assertEquals("guofeng_scroll", reportReqJson.get("style").asString)
        assertEquals("2026-12-03", reportReqJson.get("period_start").asString)
        assertEquals("2026-12-09", reportReqJson.get("period_end").asString)

        val detail = gson.fromJson(
            """{"device":{"device_id":"BAIZE-REAL-01","online_status":"online"},"online":true,"bound_users":[],"default_user_id":"u-2","is_primary":false}""",
            com.baize.app.data.model.DeviceDetailDto::class.java
        )
        assertEquals("u-2", detail.effectiveDefaultUserId)
        assertFalse(detail.isPrimary)
    }

    @Test
    fun legacyBreathingHeartRate_isNotTreatedAsMeasurement() {
        val gson = com.google.gson.Gson()
        val type = com.baize.app.data.model.BreathingRecordDto::class.java
        val record = """{"id":"br-old","dateLabel":"12/02","preHr":94,"postHr":75,"durationSec":38}"""
        assertFalse(gson.fromJson(record, type).hasMeasuredHeartRate)
        assertTrue(gson.fromJson(record.dropLast(1) + """, "measurementSource":"desk_sensor"}""", type).hasMeasuredHeartRate)
    }
}
