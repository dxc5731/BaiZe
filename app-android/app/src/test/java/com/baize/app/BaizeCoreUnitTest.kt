package com.baize.app

import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.network.ParsedSseEvent
import com.baize.app.core.network.RedFlagDetector
import com.baize.app.core.network.SseFrameAccumulator
import com.baize.app.core.util.SolarTermCalculator
import com.baize.app.data.model.ActionCardDto
import com.baize.app.data.model.NineTendencyScoresDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.feature.spirit.BaizeMotionState
import com.baize.app.feature.spirit.resolveBaizeMotion
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Calendar

class BaizeCoreUnitTest {

    @Test
    fun sseAccumulator_parsesFullConversationStream() {
        val acc = SseFrameAccumulator()
        val lines = listOf(
            ": keep-alive",
            "event: message_start",
            """data: {"assistant_message_id":"msg-101"}""",
            "",
            "event: text_delta",
            """data: {"text":"我在听，"}""",
            "",
            "event: text_delta",
            """data: {"text":"慢慢说。"}""",
            "",
            "event: response_meta",
            """data: {"expression":"empathetic","action_card_id":"card-uuid-1","is_safety_alert":false,"five_tone_code":"yu"}""",
            "",
            "event: message_end",
            """data: {"assistant_message_id":"msg-101"}""",
            ""
        )

        val events = lines.mapNotNull { acc.feedLine(it) }
        assertEquals(5, events.size)

        val start = events[0] as ParsedSseEvent.MessageStart
        assertEquals("msg-101", start.messageId)

        val d1 = events[1] as ParsedSseEvent.TextDelta
        val d2 = events[2] as ParsedSseEvent.TextDelta
        assertEquals("我在听，慢慢说。", d1.text + d2.text)

        val meta = events[3] as ParsedSseEvent.ResponseMeta
        assertEquals("empathetic", meta.expression)
        assertEquals("card-uuid-1", meta.actionCardId)
        assertFalse(meta.isSafetyAlert)
        assertEquals("yu", meta.fiveToneCode)

        val end = events[4] as ParsedSseEvent.MessageEnd
        assertEquals("msg-101", end.assistantMessageId)
    }

    @Test
    fun sseAccumulator_parsesSafetyAndErrorEvents() {
        val meta = SseFrameAccumulator.parseEvent(
            "response_meta",
            """{"expression":"empathetic","action_card_id":null,"is_safety_alert":true}"""
        ) as ParsedSseEvent.ResponseMeta
        assertTrue(meta.isSafetyAlert)
        assertNull(meta.actionCardId)

        val err = SseFrameAccumulator.parseEvent(
            "error",
            """{"code":"llm_failed","message":"模型暂时开小差了"}"""
        ) as ParsedSseEvent.Error
        assertEquals("llm_failed", err.code)
        assertEquals("模型暂时开小差了", err.message)

        val hint = SseFrameAccumulator.parseEvent(
            "expression_hint",
            """{"expression":"encourage","emotion_tag":"need_encourage"}"""
        ) as ParsedSseEvent.ExpressionHint
        assertEquals("encourage", hint.expression)
        assertEquals("need_encourage", hint.emotionTag)

        assertEquals(BaizeMotionState.HAPPY, resolveBaizeMotion("happy"))
        assertEquals(BaizeMotionState.SAD, resolveBaizeMotion("sad"))
        assertEquals(BaizeMotionState.SAD, resolveBaizeMotion("empathetic"))
        assertEquals(BaizeMotionState.ENCOURAGE, resolveBaizeMotion("encourage"))
        assertEquals(BaizeMotionState.ENCOURAGE, resolveBaizeMotion("proud"))
        assertEquals(BaizeMotionState.LISTEN, resolveBaizeMotion("calm", isListening = true))
        assertEquals(BaizeMotionState.IDLE, resolveBaizeMotion("calm"))
    }

    @Test
    fun redFlagDetector_catchesCrisisAndIgnoresNormalStress() {
        assertTrue(RedFlagDetector.isRedFlag("最近压力太大，真的不想活了"))
        assertTrue(RedFlagDetector.isRedFlag("突然胸痛冷汗而且呼吸困难"))
        assertFalse(RedFlagDetector.isRedFlag("今天敲了一天代码有点累，肩颈发酸"))
        assertFalse(RedFlagDetector.isRedFlag("晚上十一点多有点睡不着，想听听曲子"))
    }

    @Test
    fun tokenManager_normalizesServerBaseUrlsAndBmi() {
        assertEquals("http://10.0.2.2:8000/api/v1/", TokenManager.normalizeBaseUrl(""))
        assertEquals("http://192.168.1.20:8000/api/v1/", TokenManager.normalizeBaseUrl("192.168.1.20:8000"))
        assertEquals("https://baize.example.com/api/v1/", TokenManager.normalizeBaseUrl("https://baize.example.com"))
        assertEquals("https://baize.example.com/api/v1/", TokenManager.normalizeBaseUrl("https://baize.example.com/api/v1/"))
        org.junit.Assert.assertNull(TokenManager.computedBmi())
        assertEquals("loli", TokenManager.normalizeVoiceId("warm_jade"))
        assertEquals("shota", TokenManager.normalizeVoiceId("shota"))
        assertEquals("soft_loli", TokenManager.normalizeVoiceId("soft_loli"))
        val defaultCfg = com.baize.app.data.model.UserConfigDto()
        assertTrue(defaultCfg.ignoreFoods.isEmpty())
        assertTrue(defaultCfg.sensitiveTopics.isEmpty())
        assertEquals("loli", defaultCfg.voiceId)
    }

    @Test
    fun solarTermCalculator_computesValidSolarTermAndNineTendencies() {
        val cal = Calendar.getInstance().apply {
            set(2026, Calendar.DECEMBER, 1)
        }
        val info = SolarTermCalculator.computeToday(cal)
        assertEquals("小雪", info.solarTerm)
        assertTrue(info.pentad.isNotBlank())

        val lot = SolarTermCalculator.generateDailyLot("demo", info)
        assertTrue(lot.poem.isNotBlank())

        val nine = NineTendencyScoresDto()
        assertEquals(9, nine.asOrderedList().size)
    }

    @Test
    fun repositoryHelpers_alignUploadKindsAndThreeHorizons() {
        assertEquals("voice", ConversationRepository.normalizeUploadKind("audio"))
        assertEquals("voice", ConversationRepository.normalizeUploadKind("voiceprint"))
        assertEquals("report", ConversationRepository.normalizeUploadKind("pdf"))
        assertEquals("image", ConversationRepository.normalizeUploadKind("image"))

        val acupointCard = ActionCardDto(
            id = "c1", code = "shenmen", stateLabel = "难眠", timing = "此刻片刻", duration = "2分钟",
            method = "轻揉神门", contraindication = null, sourceRef = "GB/T 12346", category = "acupoint"
        )
        val teaCard = ActionCardDto(
            id = "c2", code = "chenpi", stateLabel = "久坐", timing = "午后温饮", duration = "5分钟",
            method = "陈皮泡水", contraindication = null, sourceRef = "药食同源", category = "food"
        )
        assertTrue(ConversationRepository.matchesActionHorizon(acupointCard, "now"))
        assertTrue(ConversationRepository.matchesActionHorizon(teaCard, "today"))
    }

    @Test
    fun realtimeClient_acceptsTelemetryForTheVerifiedDeskAndClearsOnDisconnect() {
        try {
            BaizeRealtimeClient.syncFromDeviceRecord(online = true, deviceId = "demo-desk-001")
            assertFalse(BaizeRealtimeClient.deviceTelemetry.value.online)
            BaizeRealtimeClient.syncFromDeviceRecord(online = true, deviceId = "DESK-01")
            BaizeRealtimeClient.handleIncomingMessage(
                """{"type":"device_status","payload":{"device_id":"OTHER-DESK","online":true,"humidity":90}}"""
            )
            assertNull(BaizeRealtimeClient.deviceTelemetry.value.humidityPct)
            BaizeRealtimeClient.handleIncomingMessage(
                """{"type":"device_status","payload":{"device_id":"DESK-01","online":true,"temperature":23.5,"humidity":52,"occurred_at":"2026-12-01T19:00:00+08:00"}}"""
            )
            assertTrue(BaizeRealtimeClient.deviceTelemetry.value.online)
            assertTrue(BaizeRealtimeClient.deviceTelemetry.value.isLiveFromHardware)
            assertEquals(52, BaizeRealtimeClient.deviceTelemetry.value.humidityPct)
            BaizeRealtimeClient.handleIncomingMessage(
                """{"type":"device_status","payload":{"device_id":"DESK-01","online":false}}"""
            )
            assertFalse(BaizeRealtimeClient.deviceTelemetry.value.online)
            assertNull(BaizeRealtimeClient.deviceTelemetry.value.humidityPct)
        } finally {
            BaizeRealtimeClient.syncFromDeviceRecord(online = false)
        }
    }
}
