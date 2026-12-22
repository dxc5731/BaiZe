"""P1 进阶工作流扩展契约（WF4 惊喜关怀 / WF5 每日灵签 / WF6 双风格报告）。

说明：本文件独立于已冻结的 ``contracts.py``（``contract-v1`` 零改动），
严格遵循“字段只增不改”和 ``extra="ignore"`` 约定，供后续 A 侧与 C 侧按需接入。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from app.workflows.contracts import (
    ConstitutionKey,
    ContractBase,
    DeviceContext,
    EmotionType,
    ExpressionType,
    FourSymbol,
    RecentStarSummary,
    RiskLevel,
    StarColor,
    UserConfigSnapshot,
    WF3Portrait,
    WorkflowErrorCode,
    WorkflowStatus,
    utcnow,
)

# 推荐超时阈值（秒）
WF4_TIMEOUT_SECONDS = 20
WF5_TIMEOUT_SECONDS = 15
WF6_TIMEOUT_SECONDS = 35

CareLevelType = Literal["quiet", "medium", "warm"]
ReportStyleType = Literal["medical_reference", "guofeng_scroll"]
ReportDataGap = Literal[
    "no_stars",
    "no_portrait",
    "no_nine_dimensions",
    "no_biometrics",
    "no_breathing_records",
]


# ============================================================================
# WF4：“惊喜式”自主智能关怀规划（后台低频调度·克制原则）
# ============================================================================


class WF4Input(ContractBase):
    request_id: str
    user_id: str
    care_level: CareLevelType = "medium"
    recent_stars_48h: list[RecentStarSummary] = Field(default_factory=list)
    recent_star_summaries: list[str] = Field(default_factory=list)
    portrait: WF3Portrait | None = None
    config: UserConfigSnapshot | None = None
    device_context: DeviceContext | None = None
    recent_care_count_72h: int = Field(default=0, ge=0)
    client_time: datetime | None = None


class WF4CarePlanResult(ContractBase):
    status: WorkflowStatus = "ok"
    should_schedule: bool
    scheduled_at: datetime | None = None
    message: str | None = Field(default=None, max_length=64)
    expression: ExpressionType = "calm"
    reason: str
    error_code: WorkflowErrorCode | None = None


# ============================================================================
# WF5：“每日白泽灵签”（双端同日同签·离线签库兜底）
# ============================================================================


class WF5Input(ContractBase):
    request_id: str
    user_id: str
    fortune_date: date
    primary_tendency: ConstitutionKey | None = None
    yesterday_color: StarColor | None = None
    ignore_foods: list[str] = Field(default_factory=list)
    client_time: datetime | None = None


class WF5FortuneResult(ContractBase):
    """直接对齐后端 ``daily_fortunes`` 表与 ``FortuneOut`` 字段。"""

    status: WorkflowStatus = "ok"
    sign_no: str = Field(min_length=1, max_length=16)
    sign_title: str = Field(min_length=1, max_length=64)
    sign_poem: str = Field(min_length=1)
    yi: str = Field(min_length=1, max_length=255)
    ji: str = Field(min_length=1, max_length=255)
    detail: str = Field(min_length=1)
    source: Literal["wf5", "fallback"] = "wf5"
    solar_term: str | None = None
    error_code: WorkflowErrorCode | None = None


# ============================================================================
# WF6：双风格身心健康报告（严谨医学参考版 + 国风意象典藏版）
# ============================================================================


class WF6StarRecord(ContractBase):
    star_id: str
    title: str
    summary: str
    four_symbol: FourSymbol | None = None
    star_host: str | None = None
    color: StarColor | None = None
    emotion_type: EmotionType | None = None
    tags: list[str] = Field(default_factory=list)
    star_time: datetime | None = None


class WF6BiometricSummary(ContractBase):
    resting_hr_min_bpm: int | None = None
    resting_hr_max_bpm: int | None = None
    avg_spo2_pct: float | None = None
    breathing_sessions_count: int = Field(default=0, ge=0)
    avg_hr_drop_after_breathing_bpm: float | None = None
    avg_temperature_c: float | None = None
    avg_humidity_pct: float | None = None


class WF6Input(ContractBase):
    request_id: str
    user_id: str
    style: ReportStyleType = "medical_reference"
    period_start: date
    period_end: date
    stars: list[WF6StarRecord] = Field(default_factory=list)
    portrait: WF3Portrait | None = None
    nine_dimensions_summary: dict[str, Any] | None = None
    late_night_sessions: int = Field(default=0, ge=0)
    total_sessions: int = Field(default=0, ge=0)
    biometrics: WF6BiometricSummary | None = None
    config: UserConfigSnapshot | None = None
    client_time: datetime | None = None


class WF6RiskAssessment(ContractBase):
    overall_risk_level: RiskLevel = "low"
    self_harm_risk_note: str
    professional_evaluation_recommended: bool = False
    risk_reasoning: str


class WF6EvidenceRef(ContractBase):
    ref: str
    summary: str


class WF6MedicalReportData(ContractBase):
    """分支一：严谨医学/心理参考版结构化数据。"""

    report_title: str = "阶段性身心状态与日常养生倾向客观评估参考"
    period_overview: dict[str, Any] = Field(default_factory=dict)
    chief_concerns: list[str] = Field(default_factory=list)
    constitution_summary: str
    emotion_stress_assessment: str
    physiological_record: str
    risk_assessment: WF6RiskAssessment
    care_and_followup_suggestions: list[str] = Field(default_factory=list)
    evidence_summary: list[WF6EvidenceRef] = Field(default_factory=list)
    disclaimer: str = (
        "本报告基于日常交互文本与非医疗级传感记录自动生成，仅用于个人健康管理与就医沟通参考，"
        "不构成任何临床医学或精神科诊断依据。如出现持续严重不适或安全风险，请及时前往正规医疗机构面诊。"
    )


class WF6SeasonalTeaCard(ContractBase):
    name: str
    ingredients: str
    note: str


class WF6GuardianAcupointCard(ContractBase):
    name: str
    location_brief: str
    method_brief: str


class WF6GuofengReportData(ContractBase):
    """分支二：国风意象典藏版结构化长卷数据（供 WebView 渲染 PDF/长图）。"""

    scroll_title: str
    seal_phrase: str
    solar_term: str
    starfield_poetry: str
    chart_data: dict[str, Any] = Field(default_factory=dict)
    seasonal_tea_card: WF6SeasonalTeaCard
    guardian_acupoint_card: WF6GuardianAcupointCard
    baize_letter: str
    disclaimer: str = "本手札基于日常倾谈与起居记录织就，仅作日常养生文化与心境回顾参考，不作为临床医疗诊断依据。"


class WF6ValidationMeta(ContractBase):
    passed: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class WF6ReportResult(ContractBase):
    status: WorkflowStatus = "ok"
    style: ReportStyleType
    period_start: date
    period_end: date
    medical_data: WF6MedicalReportData | None = None
    guofeng_data: WF6GuofengReportData | None = None
    markdown_report: str
    validation: WF6ValidationMeta
    # 显式列出当前周期缺失的数据源（如 no_biometrics / no_stars / no_portrait），严禁造假数据
    data_gaps: list[ReportDataGap] = Field(default_factory=list)
    data_sources: dict[str, Any] = Field(default_factory=dict)
    error_code: WorkflowErrorCode | None = None
    generated_at: datetime = Field(default_factory=utcnow)
