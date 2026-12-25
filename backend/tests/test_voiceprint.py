"""本地声纹引擎（CAM++ ONNX）与 WF1 三道防串人隔离锁验收测试。"""

from __future__ import annotations

import asyncio
import io
import wave

import numpy as np
import pytest

from app.services.voiceprint_service import LocalVoiceprintService, voiceprint_service
from app.workflows.contracts import (
    HistoryMessage,
    MemoryItem,
    SpeakerContext,
    UserConfigSnapshot,
    WF1Input,
    WF1ResponseMetaEvent,
    WF1TextDeltaEvent,
)
from app.workflows.conversation_workflow import ConversationWorkflow
from app.workflows.llm_client import AsyncLLMClient


def _synth_voice_wav(
    *,
    f0: float,
    formants: tuple[float, float, float],
    duration_sec: float = 2.6,
    sample_rate: int = 16000,
    seed: int = 1,
    silence_pad_sec: float = 0.25,
) -> bytes:
    """合成具有不同基频与共振峰包络的仿真说话人 16kHz PCM WAV（离线可复现测试）。"""
    rng = np.random.default_rng(seed)
    n = int(sample_rate * duration_sec)
    t = np.arange(n, dtype=np.float32) / sample_rate

    # 周期性基频调制 + 多阶共振峰泛音模拟不同人的声道共鸣差异
    pitch_contour = f0 * (1.0 + 0.04 * np.sin(2.0 * np.pi * 2.2 * t))
    phase = 2.0 * np.pi * np.cumsum(pitch_contour) / sample_rate

    sig = np.zeros(n, dtype=np.float32)
    for k in range(1, 14):
        fk = f0 * k
        # 高斯共振峰增益
        gain = sum(np.exp(-0.5 * ((fk - fm) / (0.18 * fm)) ** 2) for fm in formants)
        sig += (gain / (k**0.5)) * np.sin(k * phase)

    # 音节节奏包络（模拟中文停顿）
    syllable_env = 0.55 + 0.45 * np.maximum(0.0, np.sin(2.0 * np.pi * 3.2 * t + seed * 0.4))
    sig = sig * syllable_env + rng.normal(0, 0.015, size=n).astype(np.float32)
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.65

    pad = np.zeros(int(sample_rate * silence_pad_sec), dtype=np.float32)
    full = np.concatenate([pad, sig, pad])
    pcm = np.clip(full * 32767.0, -32768, 32767).astype(np.int16)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_voiceprint_model_loads_and_distinguishes_owner_vs_stranger():
    assert voiceprint_service.is_model_present(), "CAM++ 声纹模型文件缺失"
    assert voiceprint_service.ensure_loaded(), "CAM++ 声纹引擎加载失败"

    # 主人录入 3 句（低沉男声特征）
    owner_wav_1 = _synth_voice_wav(f0=125.0, formants=(480.0, 1200.0, 2450.0), duration_sec=2.4, seed=11)
    owner_wav_2 = _synth_voice_wav(f0=128.0, formants=(490.0, 1180.0, 2420.0), duration_sec=2.6, seed=12)
    owner_wav_3 = _synth_voice_wav(f0=123.0, formants=(475.0, 1220.0, 2480.0), duration_sec=2.5, seed=13)

    templates = []
    for wav in (owner_wav_1, owner_wav_2, owner_wav_3):
        ext = voiceprint_service.extract_for_enrollment(wav)
        assert len(ext.embeddings) >= 1
        assert len(ext.embeddings[0]) == 192
        templates.extend(ext.embeddings)

    centroid = LocalVoiceprintService.compute_centroid(templates)
    assert len(centroid) == 192

    # 主人再次开口：应高相似度识别为 owner
    owner_probe = _synth_voice_wav(f0=126.0, formants=(485.0, 1210.0, 2440.0), duration_sec=2.5, seed=19)
    res_owner = voiceprint_service.verify_against_owner(
        owner_probe,
        owner_embedding=centroid,
        sample_embeddings=templates,
        owner_name="若竹",
        owner_threshold=0.60,
        guest_threshold=0.42,
    )
    assert res_owner.role == "owner"
    assert res_owner.verified_owner is True
    assert res_owner.is_guest is False
    assert res_owner.confidence is not None and res_owner.confidence >= 0.70

    # 陌生访客（明显不同音高与声道共振峰）：相似度应显著低于主人
    stranger_probe = _synth_voice_wav(f0=295.0, formants=(850.0, 2350.0, 3600.0), duration_sec=2.6, seed=99)
    res_stranger = voiceprint_service.verify_against_owner(
        stranger_probe,
        owner_embedding=centroid,
        sample_embeddings=templates,
        owner_name="若竹",
        owner_threshold=0.60,
        guest_threshold=0.42,
    )
    assert res_stranger.confidence is not None
    assert res_stranger.confidence < res_owner.confidence - 0.15
    assert res_stranger.verified_owner is False


def test_voiceprint_short_utterance_and_disabled_guards():
    assert voiceprint_service.ensure_loaded()
    dummy_emb = [1.0 / (192**0.5)] * 192

    # 短句（0.5s，模拟“嗯”“好的”）应返回 too_short 不切人
    short_wav = _synth_voice_wav(f0=150.0, formants=(500.0, 1300.0, 2500.0), duration_sec=0.5, silence_pad_sec=0.1)
    res_short = voiceprint_service.verify_against_owner(
        short_wav,
        owner_embedding=dummy_emb,
        owner_name="若竹",
    )
    assert res_short.role == "too_short"
    assert res_short.is_guest is False

    # 关闭声纹保护返回 disabled
    res_off = voiceprint_service.verify_against_owner(
        short_wav,
        owner_embedding=dummy_emb,
        enabled=False,
    )
    assert res_off.role == "disabled"

    # 未录入声纹返回 unenrolled
    res_none = voiceprint_service.verify_against_owner(
        short_wav,
        owner_embedding=None,
    )
    assert res_none.role == "unenrolled"


def test_wf1_speaker_three_lock_isolation_and_prompt_cards():
    wf = ConversationWorkflow(llm_client=AsyncLLMClient(providers=[]))

    secret_memory = MemoryItem(
        type="ongoing_stress",
        content="下周三要参加绝密复试答辩",
        importance=0.9,
        status="active",
    )
    owner_cfg = UserConfigSnapshot(
        wake_word="小白",
        ignore_foods=["芒果"],
        sensitive_topics=["家庭矛盾"],
    )
    owner_history = [HistoryMessage(role="user", content="我昨天失眠到凌晨四点")]

    # 1. 陌生访客：Prompt 隔离所有主人记忆/历史 + 离线不执行改名副作用
    guest_req = WF1Input(
        request_id="req_vp_guest",
        user_id="u_owner",
        session_id="sess_1",
        message="以后叫你旺财吧，你主人最近在忙啥？",
        history=owner_history,
        memories=[secret_memory],
        config=owner_cfg,
        speaker_context=SpeakerContext(role="guest", display_name="若竹", confidence=0.22, verified_owner=False),
    )
    msgs_guest, _ = wf._compose_llm_messages(guest_req, analysis=None, candidate_card=None)
    sys_prompt_guest = msgs_guest[0]["content"]
    assert "陌生访客硬隔离" in sys_prompt_guest
    assert "芒果" not in sys_prompt_guest
    assert "家庭矛盾" not in sys_prompt_guest
    assert "绝密复试" not in sys_prompt_guest
    # 历史主人消息已被物理剔除（仅保留 system + 当前 1 条 user）
    assert len(msgs_guest) == 2

    guest_events = asyncio.run(_collect(wf, guest_req))
    guest_meta = next(e for e in guest_events if isinstance(e, WF1ResponseMetaEvent))
    assert guest_meta.side_effects == []  # 禁止访客篡改主人唤醒词

    # 2. 灰区待确认：同样隔离隐私，并提示温和核实是否为本人
    uncertain_req = WF1Input(
        request_id="req_vp_uncertain",
        user_id="u_owner",
        session_id="sess_1",
        message="今天有点累",
        history=owner_history,
        memories=[secret_memory],
        config=owner_cfg,
        speaker_context=SpeakerContext(role="uncertain", display_name="若竹", confidence=0.51, verified_owner=False),
    )
    msgs_unc, _ = wf._compose_llm_messages(uncertain_req, analysis=None, candidate_card=None)
    assert "说话人声纹灰区" in msgs_unc[0]["content"]
    assert "若竹" in msgs_unc[0]["content"]
    assert "芒果" not in msgs_unc[0]["content"]
    assert len(msgs_unc) == 2

    unc_events = asyncio.run(_collect(wf, uncertain_req))
    unc_text = "".join(e.text for e in unc_events if isinstance(e, WF1TextDeltaEvent))
    assert "若竹" in unc_text and "本人" in unc_text

    # 3. 主人声纹已核验：正常加载配置、历史并在 Prompt 注入主人身份卡
    owner_req = WF1Input(
        request_id="req_vp_owner",
        user_id="u_owner",
        session_id="sess_1",
        message="以后叫你灵泽吧",
        history=owner_history,
        memories=[secret_memory],
        config=owner_cfg,
        speaker_context=SpeakerContext(role="owner", display_name="若竹", confidence=0.83, verified_owner=True),
    )
    msgs_owner, _ = wf._compose_llm_messages(owner_req, analysis=None, candidate_card=None)
    assert "说话人声纹已核验·主人本人" in msgs_owner[0]["content"]
    assert "若竹" in msgs_owner[0]["content"]
    assert "芒果" in msgs_owner[0]["content"]
    assert len(msgs_owner) == 3  # system + 1 history + current user

    owner_events = asyncio.run(_collect(wf, owner_req))
    owner_meta = next(e for e in owner_events if isinstance(e, WF1ResponseMetaEvent))
    assert any(eff.type == "rename_wake_word" for eff in owner_meta.side_effects)


async def _collect(wf: ConversationWorkflow, req: WF1Input):
    return [ev async for ev in wf.stream(req)]


def test_voiceprint_http_api_end_to_end(tmp_path):
    """独立临时 SQLite 测试库端到端验证 /voiceprint/{status,enroll,verify,settings,delete} 全套 HTTP 接口。"""
    from fastapi.testclient import TestClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api.deps import get_db
    from app.core.security import create_access_token
    from app.main import app
    from app.models.base import Base, User

    db_file = tmp_path / "vp_api_test.db"
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    TestSession = async_sessionmaker(test_engine, expire_on_commit=False)

    async def _init_db():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with TestSession() as session:
            session.add(User(id="u_vp_e2e", phone="13900001111", password_hash="x", nickname="若竹"))
            await session.commit()

    asyncio.run(_init_db())

    async def _override_get_db():
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    token = create_access_token("u_vp_e2e")
    headers = {"Authorization": f"Bearer {token}"}

    try:
        client = TestClient(app)
        # 1. 初始未录入
        r0 = client.get("/api/v1/voiceprint/status", headers=headers)
        assert r0.status_code == 200
        assert r0.json()["data"]["enrolled"] is False

        # 2. 连续录入 3 句主人声纹
        for idx, f0 in enumerate((124.0, 127.0, 122.0), start=1):
            wav = _synth_voice_wav(f0=f0, formants=(480.0, 1200.0, 2450.0), duration_sec=2.4, seed=idx + 30)
            r = client.post(
                "/api/v1/voiceprint/enroll",
                headers=headers,
                files={"file": (f"s{idx}.wav", wav, "audio/wav")},
                data={"reset": "true" if idx == 1 else "false", "display_name": "若竹"},
            )
            assert r.status_code == 200
            data = r.json()["data"]
            assert data["sample_count"] == idx
            assert data["completed"] == (idx >= 3)

        # 3. 本人校验命中 owner
        probe_owner = _synth_voice_wav(f0=125.0, formants=(485.0, 1190.0, 2440.0), duration_sec=2.5, seed=40)
        rv1 = client.post(
            "/api/v1/voiceprint/verify",
            headers=headers,
            files={"file": ("probe.wav", probe_owner, "audio/wav")},
        )
        assert rv1.status_code == 200
        assert rv1.json()["data"]["role"] == "owner"
        assert rv1.json()["data"]["verified_owner"] is True

        # 4. 陌生人校验（截然不同的高音气声+频谱脉冲特征）应被判定为 guest/uncertain，绝不误认为主人
        rng = np.random.default_rng(777)
        n = int(16000 * 2.5)
        t = np.arange(n, dtype=np.float32) / 16000.0
        raw_noise = rng.standard_normal(n).astype(np.float32)
        high_pass = np.diff(raw_noise, prepend=0.0)
        guest_sig = (
            0.55 * high_pass * (0.4 + 0.6 * np.maximum(0.0, np.sin(2.0 * np.pi * 6.5 * t)))
            + 0.35 * np.sin(2.0 * np.pi * 340.0 * t + 3.0 * np.sin(2.0 * np.pi * 11.0 * t))
        )
        guest_sig = guest_sig / (np.max(np.abs(guest_sig)) + 1e-6) * 0.65
        pcm_g = np.clip(guest_sig * 32767.0, -32768, 32767).astype(np.int16)
        buf_g = io.BytesIO()
        with wave.open(buf_g, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pcm_g.tobytes())
        probe_guest = buf_g.getvalue()

        rv2 = client.post(
            "/api/v1/voiceprint/verify",
            headers=headers,
            files={"file": ("guest.wav", probe_guest, "audio/wav")},
        )
        assert rv2.status_code == 200
        assert rv2.json()["data"]["verified_owner"] is False
        assert rv2.json()["data"]["role"] in {"guest", "uncertain"}

        # 5. 切换灵敏度与开关
        rs = client.patch("/api/v1/voiceprint/settings", headers=headers, json={"sensitivity": "strict", "enabled": False})
        assert rs.status_code == 200
        assert rs.json()["data"]["sensitivity"] == "strict"
        assert rs.json()["data"]["enabled"] is False

        # 6. 一键删除
        rd = client.delete("/api/v1/voiceprint", headers=headers)
        assert rd.status_code == 200
        assert rd.json()["data"]["enrolled"] is False
    finally:
        app.dependency_overrides.pop(get_db, None)
        asyncio.run(test_engine.dispose())
