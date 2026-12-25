"""BaiZe Layer 2 Vision Pipeline: Chunk Reassembly, Blur Rejection, Static Dedup, Temporal Collage & HD Re-Capture Loop.

职责（严格对应 Round 4 任务三第 1 项与契约定案 1/2）：
1. 接收板端异步分片（``baize.vision_meta`` + ``BinaryProtocol2(type=2)``）或单帧 JPEG（``T0 / T1 / T2 / T3 / hd``），
   实时落盘最新帧至 ``debug_vision/last_{t0,t1,t2,t3,hd}.jpg`` 供画质/朝向核验与免 App 一键主人样本注册；
2. ``T0`` 到达瞬间立即回调后台人脸特征预提取；``listen:stop`` 到达后若 ``T2`` 未齐最多非阻塞等待 ``150ms`` 即结算；
3. 拉普拉斯方差筛除严重运动模糊废片 + ``T0 / T1 / T2`` 帧间变化度计算：
   - 端坐静止（无显著变化）：仅优选最清晰的 1 张代表帧上传 L3 ``POST /api/v1/uploads``；
   - 明显动作或神态演变（喝水/擦泪/展示物品）：横向拼接为带时间锚点角标（``[1.Before] -> [2.Speaking] -> [3.End]``）
     的紧凑时序组合图上传 L3；同时缓存 ``T3`` 共情反馈帧；
4. 高清望诊自动闭环：当 L3 ``response_meta`` 请求 ``request_hd_capture``（或用户明确提出看舌苔/药盒小字/穴位等精细视觉需求且灵眸开启）时，
   在本轮引导语音 ``tts:stop`` 播完后自动下发 ``baize.capture_hd``（留出 ~1.2s 对准稳定窗口），收到 ``640x480`` ``hd`` 帧后自动上传并以
   ``trigger_source="hd_capture"`` 续接 ``qwen4-max`` 流式播报观察结论。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import time
from typing import Any, Callable

import cv2
import numpy as np

from app.config import BASE_DIR

logger = logging.getLogger("baize.l2.vision")

DEBUG_VISION_DIR = BASE_DIR / "debug_vision"

ANCHOR_CODE_TO_CANONICAL: dict[int, str] = {
    0: "T0",
    1: "T1",
    2: "T2",
    3: "T3",
    4: "touch",
    5: "hd",
    6: "proactive",
    7: "silent",
}

ANCHOR_NAME_TO_CANONICAL: dict[str, str] = {
    "t0": "T0",
    "t0_init": "T0",
    "t1": "T1",
    "t1_peak": "T1",
    "t2": "T2",
    "t2_end": "T2",
    "t3": "T3",
    "t3_empathy": "T3",
    "touch": "touch",
    "touch_comfort": "touch",
    "silent": "silent",
    "silent_comfort": "silent",
    "hd": "hd",
    "hd_diagnosis": "hd",
    "proactive": "proactive",
    "proactive_check": "proactive",
}

ANCHOR_BADGE_LABELS: dict[str, str] = {
    "T0": "[1.Before]",
    "T1": "[2.Speaking]",
    "T2": "[3.End]",
}

# 精细视觉请求关键词与回复引导线索（作为 L3 未显式吐出 request_hd_capture side_effect 时的鲁棒性兜底）
_HD_USER_INTENT_KEYWORDS: tuple[str, ...] = (
    "看舌苔",
    "看看舌苔",
    "看下舌苔",
    "看舌头",
    "看看舌头",
    "舌象",
    "药盒",
    "说明书",
    "小字",
    "写的是什么",
    "写的什么",
    "上面写着什么",
    "看不清字",
    "穴位位置",
    "位置对吗",
    "找对了吗",
    "按对了吗",
    "取穴对吗",
)

_HD_ASSISTANT_GUIDE_CUES: tuple[str, ...] = (
    "凑近",
    "靠近",
    "镜头",
    "对准",
    "定格",
    "看清",
    "拍一张",
    "伸出",
    "举稳",
    "保持",
    "仔细看",
    "帮您看",
    "帮你看",
    "看看",
    "瞧瞧",
)

# 陪伴拍照 / 收入手机相册口头意图关键词（触发 640x480 高清定格并以 photo_role="album_moment" 直通 App 相册）
_COMPANION_PHOTO_KEYWORDS: tuple[str, ...] = (
    "拍张照",
    "拍个照",
    "拍一张照",
    "拍一张",
    "帮我拍照",
    "给我拍照",
    "我在拍照",
    "拍照片",
    "拍照留念",
    "合影",
    "留个影",
    "留影",
    "存进相册",
    "记进相册",
    "放进相册",
    "发到相册",
    "同步到相册",
    "拍下来",
)


def normalize_anchor_name(raw_anchor: str | int | None, fallback_code: int | None = None) -> str:
    if isinstance(raw_anchor, int):
        return ANCHOR_CODE_TO_CANONICAL.get(raw_anchor, "T0")
    if isinstance(raw_anchor, str) and raw_anchor.strip():
        key = raw_anchor.strip().lower()
        if key in ANCHOR_NAME_TO_CANONICAL:
            return ANCHOR_NAME_TO_CANONICAL[key]
    if fallback_code is not None:
        return ANCHOR_CODE_TO_CANONICAL.get(fallback_code, "T0")
    return "T0"


def decode_jpeg_bgr(jpeg_bytes: bytes) -> np.ndarray | None:
    if not jpeg_bytes or len(jpeg_bytes) < 64:
        return None
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.ndim != 3 or img.shape[0] < 32 or img.shape[1] < 32:
        return None
    return img


def encode_jpeg_bgr(bgr_img: np.ndarray, quality: int = 85) -> bytes:
    q = max(40, min(95, int(quality)))
    ok, buf = cv2.imencode(".jpg", bgr_img, [int(cv2.IMWRITE_JPEG_QUALITY), q])
    if not ok:
        raise ValueError("Failed to encode BGR image to JPEG")
    return buf.tobytes()


def compute_laplacian_sharpness(bgr_img: np.ndarray) -> float:
    """用拉普拉斯方差衡量画面清晰度（数值越高边缘越锐利，严重运动模糊通常 < 25）。"""
    gray = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def is_corrupted_green_or_blank_frame(bgr_img: np.ndarray) -> bool:
    """检测 DVP DMA 错位绿帧或纯黑死帧。"""
    mean_b, mean_g, mean_r = [float(x) for x in bgr_img.mean(axis=(0, 1))]
    std_all = float(bgr_img.std())
    if std_all < 2.0 and max(mean_b, mean_g, mean_r) < 5.0:
        return True
    # 典型绿屏花帧：G 通道极高而 R/B 极低
    if mean_g > 150.0 and mean_r < 20.0 and mean_b < 20.0:
        return True
    return False


def compute_frame_change_score(img_a: np.ndarray, img_b: np.ndarray) -> float:
    """计算两帧画面动作/神态变化度（高斯平滑抑制 CMOS 噪点，融合全局 MAD 与显著变化面积占比）。"""
    ga = cv2.cvtColor(img_a, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(img_b, cv2.COLOR_BGR2GRAY)
    ga = cv2.resize(ga, (160, 120), interpolation=cv2.INTER_AREA)
    gb = cv2.resize(gb, (160, 120), interpolation=cv2.INTER_AREA)
    ga = cv2.GaussianBlur(ga, (5, 5), 0)
    gb = cv2.GaussianBlur(gb, (5, 5), 0)

    diff = cv2.absdiff(ga, gb).astype(np.float32)
    mad = float(diff.mean() / 255.0)
    changed_area = float((diff > 22.0).mean())
    return round(0.55 * mad + 0.45 * changed_area, 4)


_VISUAL_REFERENT_KEYWORDS: tuple[str, ...] = (
    "看",
    "瞧",
    "瞅",
    "手里",
    "桌上",
    "这",
    "啥",
    "穿",
    "脸色",
    "气色",
    "舌苔",
    "舌头",
    "药",
    "字",
    "好看",
    "干杯",
    "猜",
    "拿着",
    "照片",
    "镜头",
    "画面",
)


def compute_vision_gray_thumb(jpeg_or_bgr: bytes | np.ndarray | None) -> np.ndarray | None:
    """将当轮代表帧极速（<0.5ms）下采样为 32x24 归一化灰度缩略基准（shape=(24, 32), float32 in [0, 1]）。"""
    if jpeg_or_bgr is None:
        return None
    img = decode_jpeg_bgr(jpeg_or_bgr) if isinstance(jpeg_or_bgr, (bytes, bytearray)) else jpeg_or_bgr
    if img is None or img.ndim < 2:
        return None
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    thumb = cv2.resize(gray, (32, 24), interpolation=cv2.INTER_AREA)
    return (thumb.astype(np.float32) / 255.0).copy()


def compute_cross_turn_thumb_diff(
    prev_thumb: np.ndarray | None,
    curr_thumb: np.ndarray | None,
) -> tuple[float, float]:
    """<0.1ms 计算跨轮 32x24 灰度基准的全局归一化 MAE 与 4x3(8x8) 分块最大结构差异。"""
    if prev_thumb is None or curr_thumb is None or prev_thumb.shape != (24, 32) or curr_thumb.shape != (24, 32):
        return 1.0, 1.0
    diff = np.abs(curr_thumb.astype(np.float32) - prev_thumb.astype(np.float32))
    global_mae = float(diff.mean())
    block_maes = diff.reshape(3, 8, 4, 8).mean(axis=(1, 3))
    max_block_mae = float(block_maes.max())
    return round(global_mae, 4), round(max_block_mae, 4)


def has_significant_face_box_shift(
    prev_box: tuple[float, float, float, float] | None,
    curr_box: tuple[float, float, float, float] | None,
    *,
    frame_w: float = 320.0,
    frame_h: float = 240.0,
) -> bool:
    """检测跨轮人脸出现/消失或人脸中心位置/尺寸发生显著变化（>=18%）。"""
    if (prev_box is None) != (curr_box is None):
        return True
    if prev_box is None or curr_box is None:
        return False
    px1, py1, px2, py2 = prev_box
    cx1, cy1, cx2, cy2 = curr_box
    pcx, pcy = 0.5 * (px1 + px2), 0.5 * (py1 + py2)
    ccx, ccy = 0.5 * (cx1 + cx2), 0.5 * (cy1 + cy2)
    pw, ph = max(1.0, px2 - px1), max(1.0, py2 - py1)
    cw, ch = max(1.0, cx2 - cx1), max(1.0, cy2 - cy1)
    shift_x = abs(ccx - pcx) / max(1.0, frame_w)
    shift_y = abs(ccy - pcy) / max(1.0, frame_h)
    scale_ratio = abs(cw * ch - pw * ph) / max(1.0, pw * ph)
    return shift_x >= 0.16 or shift_y >= 0.16 or scale_ratio >= 0.38


def has_visual_referent_intent(user_text: str) -> str | None:
    clean = (user_text or "").strip()
    if not clean:
        return None
    for kw in _VISUAL_REFERENT_KEYWORDS:
        if kw in clean:
            return kw
    return None


def has_companion_photo_intent(user_text: str) -> str | None:
    clean = (user_text or "").strip()
    if not clean:
        return None
    for kw in _COMPANION_PHOTO_KEYWORDS:
        idx = clean.find(kw)
        if idx >= 0:
            prefix = clean[max(0, idx - 6) : idx]
            if _NEGATION_PREFIX_RE.search(prefix):
                continue
            return kw
    # 单独说“拍照”且不含否定前缀
    idx_short = clean.find("拍照")
    if idx_short >= 0 and "不拍照" not in clean:
        prefix = clean[max(0, idx_short - 6) : idx_short]
        if not _NEGATION_PREFIX_RE.search(prefix):
            return "拍照"
    return None


def should_send_vision_to_llm(
    *,
    send_mode: str,
    settlement: "VisionSettlement",
    turn_in_session: int,
    text_only_turns_since_last_vision: int,
    prev_gray_thumb: np.ndarray | None,
    paralinguistic_emotion: str = "normal",
    speech_pace: str = "normal",
    user_text: str = "",
    is_hd_capture: bool = False,
    prev_face_box: tuple[float, float, float, float] | None = None,
    curr_face_box: tuple[float, float, float, float] | None = None,
    mae_threshold: float = 0.042,
    block_mae_threshold: float = 0.085,
) -> tuple[bool, str, np.ndarray | None]:
    """跨轮画面变化智能传图判定（BAIZE_VISION_SEND_MODE=smart_diff，兼容 always）。

    返回 ``(should_send, reason, curr_gray_thumb)``。
    """
    if not settlement.jpeg_bytes:
        return False, "no_frame", None

    curr_thumb = compute_vision_gray_thumb(settlement.jpeg_bytes)
    mode_norm = (send_mode or "smart_diff").strip().lower()
    if mode_norm == "always":
        return True, "mode_always", curr_thumb

    if is_hd_capture or settlement.mode == "hd_capture":
        return True, "hd_capture", curr_thumb

    # 1) 新会话首轮破冰（turn_in_session == 1 或尚无基准帧）
    if turn_in_session <= 1 or prev_gray_thumb is None:
        return True, "session_first_turn", curr_thumb

    # 3) 句内大幅动作：生成了 temporal_collage 动态时序拼图
    if settlement.mode == "temporal_collage":
        return True, "temporal_collage", curr_thumb

    # 2) 跨轮画面显著变化（<1ms 32x24 灰度 MAE + 4x3 分块结构差异 + 人脸位置/尺寸变化）
    g_mae, b_mae = compute_cross_turn_thumb_diff(prev_gray_thumb, curr_thumb)
    if g_mae >= mae_threshold or b_mae >= block_mae_threshold:
        return True, f"cross_turn_diff(mae={g_mae:.3f},blk={b_mae:.3f})", curr_thumb
    if has_significant_face_box_shift(prev_face_box, curr_face_box):
        return True, "cross_turn_face_shift", curr_thumb

    # 4) 副语言情绪信号（sigh/sob/laugh）或异常语速
    if paralinguistic_emotion in {"sigh", "sob", "laugh"}:
        return True, f"paralinguistic:{paralinguistic_emotion}", curr_thumb
    if speech_pace in {"slow", "fast"}:
        return True, f"abnormal_pace:{speech_pace}", curr_thumb

    # 5) 陪伴拍照意图、显式视觉指代关键词 或 距上次传图已满 6 轮纯文本对话
    photo_kw = has_companion_photo_intent(user_text)
    if photo_kw is not None:
        return True, f"companion_photo:{photo_kw}", curr_thumb
    hit_kw = has_visual_referent_intent(user_text)
    if hit_kw is not None:
        return True, f"visual_keyword:{hit_kw}", curr_thumb
    if text_only_turns_since_last_vision >= 6:
        return True, "periodic_6turn_refresh", curr_thumb

    return False, f"static_skip(mae={g_mae:.3f},blk={b_mae:.3f})", None


@dataclass
class CapturedVisionFrame:
    frame_id: int
    turn_seq: int
    anchor: str  # "T0" | "T1" | "T2" | "T3" | "hd"
    width: int
    height: int
    ts_ms: int
    jpeg_bytes: bytes
    received_at: float = field(default_factory=time.monotonic)


@dataclass
class VisionSettlement:
    mode: str  # "none" | "single_best" | "temporal_collage" | "hd_capture"
    jpeg_bytes: bytes | None = None
    clean_best_jpeg: bytes | None = None
    anchors_used: list[str] = field(default_factory=list)
    rejected_blur_anchors: list[str] = field(default_factory=list)
    sharpness_scores: dict[str, float] = field(default_factory=dict)
    max_change_score: float = 0.0
    width: int = 0
    height: int = 0
    clean_width: int = 0
    clean_height: int = 0


def build_temporal_collage_bgr(
    panels: list[tuple[str, np.ndarray]],
    *,
    panel_width: int = 320,
    panel_height: int = 240,
) -> np.ndarray:
    """将 2~3 张显著变化帧横向拼接为带时间锚点角标（[1.Before] -> [2.Speaking] -> [3.End]）的紧凑组合图。"""
    if not panels:
        raise ValueError("panels cannot be empty")

    gap = 12
    pad = 8
    header_h = 30
    n = len(panels)
    canvas_w = pad * 2 + n * panel_width + (n - 1) * gap
    canvas_h = pad * 2 + header_h + panel_height

    canvas = np.full((canvas_h, canvas_w, 3), (22, 30, 38), dtype=np.uint8)

    # 顶栏总时序标题条
    sequence_title = " -> ".join(
        ANCHOR_BADGE_LABELS.get(anchor, f"[{idx + 1}.{anchor}]")
        for idx, (anchor, _) in enumerate(panels)
    )
    cv2.putText(
        canvas,
        f"BaiZe Temporal Sequence: {sequence_title}",
        (pad + 4, pad + 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        (220, 235, 248),
        1,
        cv2.LINE_AA,
    )

    y0 = pad + header_h
    for idx, (anchor, img) in enumerate(panels):
        resized = cv2.resize(img, (panel_width, panel_height), interpolation=cv2.INTER_AREA)
        x0 = pad + idx * (panel_width + gap)
        canvas[y0 : y0 + panel_height, x0 : x0 + panel_width] = resized

        # 绘制左上角半透明角标底板 + 清晰文字
        label = ANCHOR_BADGE_LABELS.get(anchor, f"[{idx + 1}.{anchor}]")
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.54, 1)
        bx1, by1 = x0 + 6, y0 + 6
        bx2, by2 = min(x0 + panel_width - 4, bx1 + tw + 14), by1 + th + 12
        roi = canvas[by1:by2, bx1:bx2]
        dark = np.full_like(roi, (12, 20, 28))
        cv2.addWeighted(dark, 0.72, roi, 0.28, 0, dst=roi)
        cv2.rectangle(canvas, (bx1, by1), (bx2, by2), (90, 200, 250), 1)
        cv2.putText(
            canvas,
            label,
            (bx1 + 7, by2 - 6),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.54,
            (255, 248, 220),
            1,
            cv2.LINE_AA,
        )
        cv2.rectangle(
            canvas,
            (x0, y0),
            (x0 + panel_width - 1, y0 + panel_height - 1),
            (62, 88, 110),
            1,
        )

        # 绘制帧间指向箭头 "->"
        if idx < n - 1:
            ax_mid = x0 + panel_width + gap // 2
            ay_mid = y0 + panel_height // 2
            cv2.arrowedLine(
                canvas,
                (ax_mid - 4, ay_mid),
                (ax_mid + 4, ay_mid),
                (125, 211, 252),
                2,
                tipLength=0.5,
            )

    return canvas


def select_or_collage_turn_frames(
    frames_by_anchor: dict[str, CapturedVisionFrame],
    *,
    min_sharpness: float = 28.0,
    min_usable_fallback_sharpness: float = 6.0,
    change_threshold: float = 0.042,
    collage_jpeg_quality: int = 85,
) -> VisionSettlement:
    """对单轮收齐的 T0 / T1 / T2 执行糊片剔除、静止去重与动态时序拼图决策。"""
    ordered_anchors = [a for a in ("T0", "T1", "T2") if a in frames_by_anchor]
    if not ordered_anchors:
        return VisionSettlement(mode="none")

    decoded_all: list[tuple[str, CapturedVisionFrame, np.ndarray, float]] = []
    sharpness_scores: dict[str, float] = {}
    rejected_blur: list[str] = []

    for anchor in ordered_anchors:
        frame = frames_by_anchor[anchor]
        img = decode_jpeg_bgr(frame.jpeg_bytes)
        if img is None or is_corrupted_green_or_blank_frame(img):
            rejected_blur.append(anchor)
            continue
        sharp = round(compute_laplacian_sharpness(img), 2)
        sharpness_scores[anchor] = sharp
        decoded_all.append((anchor, frame, img, sharp))

    if not decoded_all:
        return VisionSettlement(
            mode="none",
            rejected_blur_anchors=rejected_blur,
            sharpness_scores=sharpness_scores,
        )

    clear_candidates = [item for item in decoded_all if item[3] >= min_sharpness]
    for anchor, _f, _img, sharp in decoded_all:
        if sharp < min_sharpness:
            rejected_blur.append(anchor)

    # 柔性降级保护：若室内弱光导致全部帧均略低于 min_sharpness 但未完全模糊死黑，保留最清晰的 1 帧
    if not clear_candidates:
        best_soft = max(decoded_all, key=lambda x: x[3])
        if best_soft[3] < min_usable_fallback_sharpness:
            return VisionSettlement(
                mode="none",
                rejected_blur_anchors=rejected_blur,
                sharpness_scores=sharpness_scores,
            )
        h, w = best_soft[2].shape[:2]
        return VisionSettlement(
            mode="single_best",
            jpeg_bytes=best_soft[1].jpeg_bytes,
            clean_best_jpeg=best_soft[1].jpeg_bytes,
            anchors_used=[best_soft[0]],
            rejected_blur_anchors=[a for a in rejected_blur if a != best_soft[0]],
            sharpness_scores=sharpness_scores,
            max_change_score=0.0,
            width=w,
            height=h,
            clean_width=w,
            clean_height=h,
        )

    if len(clear_candidates) == 1:
        only = clear_candidates[0]
        h, w = only[2].shape[:2]
        return VisionSettlement(
            mode="single_best",
            jpeg_bytes=only[1].jpeg_bytes,
            clean_best_jpeg=only[1].jpeg_bytes,
            anchors_used=[only[0]],
            rejected_blur_anchors=rejected_blur,
            sharpness_scores=sharpness_scores,
            max_change_score=0.0,
            width=w,
            height=h,
            clean_width=w,
            clean_height=h,
        )

    # 按 T0 -> T1 -> T2 时序递进筛选真正发生动作/神态变化的帧
    distinct_panels: list[tuple[str, CapturedVisionFrame, np.ndarray, float]] = [clear_candidates[0]]
    max_change = 0.0
    for idx in range(1, len(clear_candidates)):
        cand = clear_candidates[idx]
        # 同时对比上一保留帧与首帧，确保渐进动作（如缓慢抬杯）也不会漏检
        c_prev = compute_frame_change_score(distinct_panels[-1][2], cand[2])
        c_first = compute_frame_change_score(clear_candidates[0][2], cand[2])
        step_change = max(c_prev, c_first * 0.9)
        if step_change > max_change:
            max_change = step_change
        if c_prev >= change_threshold or (len(distinct_panels) == 1 and c_first >= change_threshold):
            distinct_panels.append(cand)

    # 若用户端坐未动（无显著变化），仅优选最清晰的 1 张代表帧上传（省带宽 & 省云端视觉 Token）
    if len(distinct_panels) <= 1:
        best = max(clear_candidates, key=lambda x: x[3])
        h, w = best[2].shape[:2]
        return VisionSettlement(
            mode="single_best",
            jpeg_bytes=best[1].jpeg_bytes,
            clean_best_jpeg=best[1].jpeg_bytes,
            anchors_used=[best[0]],
            rejected_blur_anchors=rejected_blur,
            sharpness_scores=sharpness_scores,
            max_change_score=round(max_change, 4),
            width=w,
            height=h,
            clean_width=w,
            clean_height=h,
        )

    # 动态场景下同时保留无任何调试字符覆盖的最清晰原始帧 clean_best_jpeg（供落库与 App 相册/星野展示）
    best_clean = max(
        distinct_panels,
        key=lambda item: (item[3], 2 if item[0] == "T2" else (1 if item[0] == "T1" else 0)),
    )
    clean_h, clean_w = best_clean[2].shape[:2]

    collage_bgr = build_temporal_collage_bgr([(item[0], item[2]) for item in distinct_panels])
    collage_jpeg = encode_jpeg_bgr(collage_bgr, quality=collage_jpeg_quality)
    ch, cw = collage_bgr.shape[:2]
    return VisionSettlement(
        mode="temporal_collage",
        jpeg_bytes=collage_jpeg,
        clean_best_jpeg=best_clean[1].jpeg_bytes,
        anchors_used=[item[0] for item in distinct_panels],
        rejected_blur_anchors=rejected_blur,
        sharpness_scores=sharpness_scores,
        max_change_score=round(max_change, 4),
        width=cw,
        height=ch,
        clean_width=clean_w,
        clean_height=clean_h,
    )


def should_trigger_hd_capture(
    *,
    vision_privacy: bool,
    current_trigger_source: str,
    response_meta: dict[str, Any] | None,
    user_text: str,
    assistant_text: str,
) -> tuple[bool, str]:
    """判定本轮 TTS 播报完毕后是否应自动向板端下发 640x480 高清望诊重拍（baize.capture_hd）。"""
    if not vision_privacy:
        return False, ""
    if current_trigger_source in {"hd_capture", "hd_capture_followup"}:
        return False, ""

    meta = response_meta or {}
    req_hd = meta.get("request_hd_capture")
    if isinstance(req_hd, dict):
        return True, str(req_hd.get("reason") or "L3 response_meta.request_hd_capture")
    if req_hd is True:
        return True, "L3 response_meta.request_hd_capture=True"

    for fx in meta.get("side_effects") or []:
        if isinstance(fx, dict) and fx.get("type") == "request_hd_capture":
            return True, str(fx.get("reason") or "L3 side_effects.request_hd_capture")

    # 陪伴留影意图：用户明确说“帮我拍张照/拍照留念/存进相册”等，自动在播完回应后定格 640x480 高清原图直通相册
    u_clean = (user_text or "").strip()
    a_clean = (assistant_text or "").strip()
    photo_kw = has_companion_photo_intent(u_clean)
    if photo_kw is not None:
        return True, f"companion_photo_moment:{photo_kw}"

    # 鲁棒性兜底：用户明确请求看舌苔/药盒小字/穴位位置，且白泽本轮回复了引导查看话术
    matched_kw = next((kw for kw in _HD_USER_INTENT_KEYWORDS if kw in u_clean), None)
    if matched_kw:
        if not a_clean or any(cue in a_clean for cue in _HD_ASSISTANT_GUIDE_CUES):
            return True, f"fine_visual_intent:{matched_kw}"

    return False, ""


_NEGATION_PREFIX_RE = re.compile(r"(?:不要|别|不用|甭|无需|没让你|先别|千万别).{0,4}$")

_VISION_CLOSE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:闭上|合上|关掉|关闭|关上|遮住).{0,3}(?:眼睛|眼|灵眸|摄像头|镜头|视觉)"),
    re.compile(r"(?:眼睛|眼|灵眸|摄像头|镜头|视觉).{0,4}(?:闭上|合上|关掉|关闭|关了|关上|歇一歇)"),
    re.compile(r"(?:先|请|快)?(?:闭眼|合眼)(?:吧|啦|休息|歇)?"),
    re.compile(r"(?:别|不要|不许|停止)(?:再)?(?:看我|拍我|抓拍|拍照)"),
)

_VISION_OPEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:睁开|张开|打开|开启|恢复).{0,3}(?:眼睛|眼|灵眸|摄像头|镜头|视觉)"),
    re.compile(r"(?:眼睛|眼|灵眸|摄像头|镜头|视觉).{0,4}(?:睁开|张开|打开|开启|开开)"),
    re.compile(r"(?:可以|现在|快)?(?:睁眼|开眼)(?:吧|啦|了|看)?"),
)

_ASSISTANT_CLOSE_CONFIRM_CUES: tuple[str, ...] = (
    "把眼睛轻轻合上",
    "把眼睛合上",
    "把眼睛闭上",
    "已经闭上眼",
    "闭上眼睛啦",
    "合上眼睛啦",
    "灵眸已关闭",
    "关掉摄像头啦",
)

_ASSISTANT_OPEN_CONFIRM_CUES: tuple[str, ...] = (
    "把眼睛睁开",
    "睁开眼睛啦",
    "灵眸已开启",
    "打开摄像头啦",
)


def detect_oral_vision_privacy_intent(
    user_text: str,
    assistant_text: str = "",
) -> bool | None:
    """确定性口头“灵眸开合”意图识别（兜底云端 LLM 仅口头答应“把眼睛合上啦”却漏发 side_effects 的情况）。

    返回值：
    - ``False``：明确要求闭上眼睛 / 关闭灵眸 / 关掉摄像头（进入驱动级视觉隐私切断态）
    - ``True`` ：明确要求睁开眼睛 / 打开灵眸 / 开启摄像头
    - ``None`` ：无灵眸开关意图（或包含“别闭眼/不要关摄像头”等否定前缀）
    """
    u_clean = (user_text or "").strip()
    if u_clean:
        for pat in _VISION_CLOSE_PATTERNS:
            m = pat.search(u_clean)
            if m and not _NEGATION_PREFIX_RE.search(u_clean[: m.start()]):
                return False
        for pat in _VISION_OPEN_PATTERNS:
            m = pat.search(u_clean)
            if m and not _NEGATION_PREFIX_RE.search(u_clean[: m.start()]):
                return True

    a_clean = (assistant_text or "").strip()
    if a_clean and u_clean and any(k in u_clean for k in ("眼", "灵眸", "摄像头", "镜头", "别看")):
        if any(cue in a_clean for cue in _ASSISTANT_CLOSE_CONFIRM_CUES):
            return False
        if any(cue in a_clean for cue in _ASSISTANT_OPEN_CONFIRM_CUES):
            return True

    return None


@dataclass
class _InFlightVisionReassembly:
    frame_id: int
    turn_seq: int
    anchor: str
    width: int
    height: int
    expected_bytes: int
    expected_chunks: int
    ts_ms: int
    buf: bytearray = field(default_factory=bytearray)
    received_chunks: int = 0
    started_at: float = field(default_factory=time.monotonic)


class DeviceVisionTracker:
    """单台在线 ESP32-S3 设备的分片图像重组、按轮次四锚点缓存、debug_vision 落盘与异步事件协调器。"""

    def __init__(
        self,
        device_id: str,
        *,
        debug_dir: Path | None = None,
        debug_capture_enabled: bool = True,
        on_t0_frame: Callable[[CapturedVisionFrame], None] | None = None,
        on_hd_frame: Callable[[CapturedVisionFrame], None] | None = None,
    ) -> None:
        self.device_id = device_id
        self.debug_dir = debug_dir if debug_dir is not None else DEBUG_VISION_DIR
        self.debug_capture_enabled = debug_capture_enabled
        if debug_capture_enabled:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
        self._on_t0_frame = on_t0_frame
        self._on_hd_frame = on_hd_frame

        self._inflight: dict[int, _InFlightVisionReassembly] = {}
        self._turn_frames: dict[int, dict[str, CapturedVisionFrame]] = {}
        self._t2_events: dict[int, asyncio.Event] = {}
        self._silent_events: dict[int, asyncio.Event] = {}
        self._turn_saw_activity: set[int] = set()

        self.last_frames_by_anchor: dict[str, CapturedVisionFrame] = {}
        self.last_any_frame: CapturedVisionFrame | None = None
        self.last_t3_frame: CapturedVisionFrame | None = None
        self.last_silent_frame: CapturedVisionFrame | None = None
        self.total_frames_received: int = 0
        self._any_frame_event: asyncio.Event = asyncio.Event()

    def start_new_turn(self, turn_seq: int) -> None:
        self._turn_frames.setdefault(turn_seq, {})
        self._t2_events[turn_seq] = asyncio.Event()
        # 仅保留最近 4 轮缓存，防止长跑内存堆积
        stale_turns = [t for t in self._turn_frames if t < turn_seq - 3]
        for t in stale_turns:
            self._turn_frames.pop(t, None)
            self._t2_events.pop(t, None)
            self._turn_saw_activity.discard(t)

    def handle_vision_meta(self, data: dict[str, Any], default_turn_seq: int) -> CapturedVisionFrame | None:
        op = str(data.get("op") or "start").lower()
        frame_id = int(data.get("frame_id") or 0)
        turn_seq = int(data.get("turn_seq") or default_turn_seq or 0)
        anchor = normalize_anchor_name(data.get("anchor"))
        ts_ms = int(data.get("ts_ms") or 0)

        if turn_seq > 0:
            self._turn_saw_activity.add(turn_seq)

        if op == "start":
            width = int(data.get("width") or (640 if anchor == "hd" else 320))
            height = int(data.get("height") or (480 if anchor == "hd" else 240))
            expected_bytes = int(data.get("jpeg_bytes") or 0)
            expected_chunks = int(data.get("chunks") or 0)
            self._inflight[frame_id] = _InFlightVisionReassembly(
                frame_id=frame_id,
                turn_seq=turn_seq,
                anchor=anchor,
                width=width,
                height=height,
                expected_bytes=expected_bytes,
                expected_chunks=expected_chunks,
                ts_ms=ts_ms,
            )
            # 清理超过 10 秒未收完的残缺包
            now = time.monotonic()
            expired = [fid for fid, st in self._inflight.items() if (now - st.started_at) > 10.0]
            for fid in expired:
                self._inflight.pop(fid, None)
            return None

        if op == "end":
            inflight = self._inflight.pop(frame_id, None)
            if inflight is not None and len(inflight.buf) > 0:
                return self._finalize_frame(
                    frame_id=inflight.frame_id,
                    turn_seq=inflight.turn_seq,
                    anchor=inflight.anchor,
                    width=inflight.width,
                    height=inflight.height,
                    ts_ms=inflight.ts_ms,
                    jpeg_bytes=bytes(inflight.buf),
                )
        return None

    def handle_vision_binary_chunk(
        self,
        *,
        reserved: int,
        timestamp_ms: int,
        payload: bytes,
        default_turn_seq: int,
    ) -> CapturedVisionFrame | None:
        if not payload:
            return None
        frame_id = (reserved >> 16) & 0xFFFF
        anchor_code = reserved & 0xFF
        anchor = normalize_anchor_name(None, fallback_code=anchor_code)

        inflight = self._inflight.get(frame_id)
        if inflight is not None:
            inflight.buf.extend(payload)
            inflight.received_chunks += 1
            if inflight.turn_seq > 0:
                self._turn_saw_activity.add(inflight.turn_seq)
            if inflight.expected_bytes > 0 and len(inflight.buf) >= inflight.expected_bytes:
                self._inflight.pop(frame_id, None)
                return self._finalize_frame(
                    frame_id=inflight.frame_id,
                    turn_seq=inflight.turn_seq,
                    anchor=inflight.anchor,
                    width=inflight.width,
                    height=inflight.height,
                    ts_ms=inflight.ts_ms or timestamp_ms,
                    jpeg_bytes=bytes(inflight.buf[: inflight.expected_bytes]),
                )
            return None

        # 兼容未发送 baize.vision_meta 的单包完整 JPEG BinaryProtocol2(type=2)
        if payload.startswith(b"\xff\xd8"):
            width = 640 if anchor == "hd" else 320
            height = 480 if anchor == "hd" else 240
            if default_turn_seq > 0:
                self._turn_saw_activity.add(default_turn_seq)
            return self._finalize_frame(
                frame_id=frame_id,
                turn_seq=default_turn_seq,
                anchor=anchor,
                width=width,
                height=height,
                ts_ms=timestamp_ms,
                jpeg_bytes=payload,
            )
        return None

    def _finalize_frame(
        self,
        *,
        frame_id: int,
        turn_seq: int,
        anchor: str,
        width: int,
        height: int,
        ts_ms: int,
        jpeg_bytes: bytes,
    ) -> CapturedVisionFrame:
        frame = CapturedVisionFrame(
            frame_id=frame_id,
            turn_seq=turn_seq,
            anchor=anchor,
            width=width,
            height=height,
            ts_ms=ts_ms,
            jpeg_bytes=jpeg_bytes,
        )
        self.total_frames_received += 1
        self.last_any_frame = frame
        self.last_frames_by_anchor[anchor] = frame
        self._any_frame_event.set()
        if anchor == "T3":
            self.last_t3_frame = frame
        elif anchor == "silent":
            self.last_silent_frame = frame

        turn_bucket = self._turn_frames.setdefault(turn_seq, {})
        turn_bucket[anchor] = frame

        # 将调试帧保存至 debug_vision/last_{t0,t1,t2,t3,hd,silent}.jpg
        if self.debug_capture_enabled:
            try:
                debug_name = f"last_{anchor.lower()}.jpg"
                (self.debug_dir / debug_name).write_bytes(jpeg_bytes)
            except Exception as exc:
                logger.warning("[%s] Write debug_vision/%s failed: %s", self.device_id, anchor, exc)

        if anchor == "T2":
            ev = self._t2_events.setdefault(turn_seq, asyncio.Event())
            ev.set()
        elif anchor == "silent":
            sev = self._silent_events.setdefault(frame_id, asyncio.Event())
            sev.set()
            if len(self._silent_events) > 16:
                oldest = sorted(self._silent_events.keys())[:-12]
                for k in oldest:
                    self._silent_events.pop(k, None)
        elif anchor == "T0" and self._on_t0_frame is not None:
            try:
                self._on_t0_frame(frame)
            except Exception as exc:
                logger.warning("[%s] on_t0_frame callback error: %s", self.device_id, exc)
        elif anchor == "hd" and self._on_hd_frame is not None:
            try:
                self._on_hd_frame(frame)
            except Exception as exc:
                logger.warning("[%s] on_hd_frame callback error: %s", self.device_id, exc)

        logger.info(
            "[%s] Vision frame ready: id=%d turn=%d anchor=%s (%dx%d, %d B)",
            self.device_id,
            frame_id,
            turn_seq,
            anchor,
            width,
            height,
            len(jpeg_bytes),
        )
        return frame

    async def wait_for_fresh_frame(
        self,
        *,
        baseline_count: int,
        timeout_sec: float = 3.2,
    ) -> CapturedVisionFrame | None:
        """等待 baseline_count 之后新送达的任意一帧实拍 JPEG（供 App 灵境远程刷新实景快照复用）。"""
        deadline = time.monotonic() + max(0.2, timeout_sec)
        while time.monotonic() < deadline:
            if self.total_frames_received > baseline_count and self.last_any_frame is not None:
                return self.last_any_frame
            self._any_frame_event.clear()
            if self.total_frames_received > baseline_count and self.last_any_frame is not None:
                return self.last_any_frame
            remain = deadline - time.monotonic()
            if remain <= 0:
                break
            try:
                await asyncio.wait_for(self._any_frame_event.wait(), timeout=remain)
            except asyncio.TimeoutError:
                break
        if self.total_frames_received > baseline_count:
            return self.last_any_frame
        return None

    async def get_silent_frame(
        self,
        *,
        frame_id: int | None = None,
        max_wait_ms: int = 800,
        max_age_sec: float = 10.0,
    ) -> CapturedVisionFrame | None:
        """获取 Round 6 无声求安慰静默抓拍的 ``anchor='silent'`` (320x240) 帧（若分片仍在飞行中则非阻塞等待收齐）。"""
        fid = int(frame_id or 0)
        if fid > 0:
            if self.last_silent_frame is not None and self.last_silent_frame.frame_id == fid:
                return self.last_silent_frame
            if fid in self._inflight or max_wait_ms > 0:
                sev = self._silent_events.setdefault(fid, asyncio.Event())
                if not sev.is_set() and max_wait_ms > 0:
                    try:
                        await asyncio.wait_for(sev.wait(), timeout=max_wait_ms / 1000.0)
                    except asyncio.TimeoutError:
                        pass
            if self.last_silent_frame is not None and self.last_silent_frame.frame_id == fid:
                return self.last_silent_frame

        cand = self.last_silent_frame or self.last_frames_by_anchor.get("silent")
        if cand is not None and (time.monotonic() - cand.received_at) <= max_age_sec:
            return cand
        return None

    def get_turn_frames(self, turn_seq: int) -> dict[str, CapturedVisionFrame]:
        return dict(self._turn_frames.get(turn_seq) or {})

    async def settle_turn_vision(
        self,
        turn_seq: int,
        *,
        vision_privacy: bool = True,
        max_wait_ms: int = 150,
    ) -> VisionSettlement:
        """在 listen:stop 后结算本轮视觉代表帧或动态时序拼图（若 T2 未到最多非阻塞等待 150ms）。"""
        if not vision_privacy:
            return VisionSettlement(mode="none")

        bucket = self._turn_frames.get(turn_seq) or {}
        has_inflight_for_turn = any(st.turn_seq == turn_seq for st in self._inflight.values())
        saw_turn_vision = (turn_seq in self._turn_saw_activity) or bool(bucket) or has_inflight_for_turn

        if saw_turn_vision and "T2" not in bucket and max_wait_ms > 0:
            ev = self._t2_events.setdefault(turn_seq, asyncio.Event())
            try:
                await asyncio.wait_for(ev.wait(), timeout=max_wait_ms / 1000.0)
            except asyncio.TimeoutError:
                pass
            bucket = self._turn_frames.get(turn_seq) or {}

        if not bucket:
            return VisionSettlement(mode="none")

        settlement = select_or_collage_turn_frames(bucket)
        if self.debug_capture_enabled and settlement.jpeg_bytes:
            try:
                (self.debug_dir / "last_turn_upload.jpg").write_bytes(settlement.jpeg_bytes)
            except Exception as exc:
                logger.warning("[%s] Save last_turn_upload.jpg skipped: %s", self.device_id, exc)
        return settlement
