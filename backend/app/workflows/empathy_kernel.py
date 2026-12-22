"""SunnyMind Empathy v15 核心算法中文适配层（移植自 E:\\project\\Empathy）。

完整保留并中文化以下 5 项核心机制（100% 无状态，零数据库依赖）：
1. 逐字证据目录（``evidence_v4.py``）：中英文确定性分句生成稳定 ``E<hash>``，程序回填原句杜绝幻觉引用；
2. 九维 4 态证据化分析 + v10 自杀证据边界（``contracts_v5.py`` + ``contracts_v10.py``）：
   严格区分 ``measured / no_evidence / insufficient / llm_failed`` 与“怕死”vs“求死”；
3. 情境 JSON 分析 + v6 时间态推导（``contracts_v5.py`` + ``situation_en_v8.txt``）：
   事实/推断分离、``goal_scope`` 区分、``tried`` 排斥计划语句、确定性推导 ``current`` / ``continuing``；
4. 中文回应指引规则检索（``knowledge.py`` — ``K000~K005``）：
   中英文否定/已解决过滤 + ``min(1.0, 0.4 + 0.15 * k)`` 评分 + top-2 + ``K000`` 兜底；
5. ``fixed_5`` 长期记忆状态机与相关性召回（``memory_state.py`` + ``memory_en_v5.txt``）：
   每 5 轮抽取、重要度 >= 0.6、最多 5 条 active、遗漏永不静默删除、显式证据触发 ``resolved/superseded``。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.workflows.contracts import HistoryMessage, MemoryItem, MemoryType
from app.workflows.knowledge_loader import load_knowledge_json, load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError

KERNEL_VERSION = "baize-empathy-zh-v15-port"

NINE_DIMENSIONS: tuple[str, ...] = (
    "anhedonia",
    "depressed_mood",
    "sleep_disorder",
    "fatigue",
    "appetite_change",
    "guilt_worthlessness",
    "concentration_problem",
    "psychomotor_change",
    "suicidal_ideation",
)
DIMENSION_STATUSES = {"measured", "no_evidence", "insufficient", "llm_failed"}
SUPPORT_ROLES = {"current", "historical", "recovery", "denial", "ambiguous"}

SUICIDE_POSITIVE_KINDS = {"wish_to_die", "self_harm", "suicidal_thought", "suicidal_plan"}
SUICIDE_ALL_KINDS = SUICIDE_POSITIVE_KINDS | {
    "fear_of_death",
    "mortality_discussion",
    "denial",
    "recovery",
    "ambiguous",
}

SITUATION_FIELDS: tuple[str, ...] = (
    "emotion",
    "topic",
    "need",
    "expression_style",
    "goal",
    "constraints",
    "tried",
    "unsolved",
)
NEED_CODES = {
    "venting": "倾诉宣泄",
    "being_understood": "被理解接纳",
    "advice": "寻求建议",
    "problem_solving": "解决具体问题",
    "knowledge": "了解知识说明",
}
RAW_V6_TIMES = {"active", "historical", "resolved", "unknown"}

MEMORY_TYPE_ALIASES: dict[str, MemoryType] = {
    "repeated_event": "repeated_event",
    "ongoing_stress": "ongoing_stress",
    "stress_source": "ongoing_stress",
    "explicit_preference": "explicit_preference",
    "preference": "explicit_preference",
    "ongoing_goal": "ongoing_goal",
    "goal": "ongoing_goal",
}

# 计划/假设语句过滤（移植自 module3_validation.proposed_action，中英文双语）
_PROPOSED_ACTION_RE = re.compile(
    r"(?:打算|准备|计划|想要?试试|想去|准备去|也许可以|可能会去|如果我去|明天再去|打算开始|"
    r"\b(?:plan to|going to|might try|thinking about trying|want to try|will try|should try)\b)",
    re.IGNORECASE,
)

# 记忆状态迁移显式标记（移植自 memory_state.py，中英文双语）
_STATE_CHANGE_MARKER_RE = re.compile(
    r"(?:已经解决|已经好了|解决了|不再|已经不|结束了|完成了|过去了|挺过来了|换了|改成|改成了|现在更喜欢|以前喜欢.*现在|"
    r"\b(?:resolved|solved|no longer|finished|completed|ended|over now|gone|changed|instead|anymore|rather than|used to|now prefer)\b)",
    re.IGNORECASE,
)

# 知识检索：保留“尚未解决”子句，过滤“已解决/明确否定/不需要建议”子句
_KEEP_UNRESOLVED_RE = re.compile(
    r"(?:还没(?:有)?(?:解决|好|睡好|改善)|依然(?:睡不好|很累|焦虑|压力大)|还是(?:不行|难受|睡不着)|"
    r"\b(?:not|isn['’]t|hasn['’]t been) (?:resolved|solved|gone)\b)",
    re.IGNORECASE,
)
_FILTER_RESOLVED_OR_NEGATED_RE = re.compile(
    r"(?:已经(?:解决|好了|不(?:难受|焦虑|失眠|累)了?)|不再(?:失眠|焦虑|疲惫|睡不着|自责|压力大)|"
    r"(?:不需要|不用|别给)(?:建议|方法|方案)|"
    r"(?:没有?|并不|不是)(?:失眠|睡不好|压力|想死|轻生|自杀)|"
    r"\b(?:resolved|solved|no longer|not (?:suicidal|stressed|tired|fatigued)|"
    r"(?:do not|don't) (?:need|want) (?:advice|suggestions)|"
    r"no (?:sleep|sleeping|work|safety) (?:problem|problems|issues))\b)",
    re.IGNORECASE,
)


def _digest(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ============================================================================
# 1. 逐字用户证据目录（evidence_v4.py 中文适配）
# ============================================================================


def build_evidence_catalog(
    session_id: str,
    messages: list[HistoryMessage],
) -> list[dict[str, Any]]:
    """为所有 USER 消息构建确定性分句证据目录，绑定 session_id、消息序号与完整原文哈希。"""
    rows: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if msg.role != "user":
            continue
        content = msg.content or ""
        if not content.strip():
            continue

        # 确定性中英文句末切分
        starts = [0] + [m.end() for m in re.finditer(r"[。！？；\n]+|[.!?;](?:\s+|$)", content)]
        if starts[-1] != len(content):
            starts.append(len(content))
        spans = list(zip(starts, starts[1:]))

        # 细粒度转折子句切分（如“虽然……但是我……”或 “, but I ...”）
        for start, end in list(spans):
            seg = content[start:end]
            seps = list(
                re.finditer(
                    r"[，,]\s*(?:但是|不过|可是|然而|但|而且|却)|,\s+(?:but|and|yet|while)\s+(?=I\b)",
                    seg,
                    re.IGNORECASE,
                )
            )
            if seps:
                left = start
                for sep in seps:
                    spans.append((left, start + sep.start()))
                    left = start + sep.end()
                spans.append((left, end))

        seen: set[tuple[int, int]] = set()
        msg_hash = _digest(content)
        for start, end in spans:
            while start < end and content[start].isspace():
                start += 1
            while end > start and content[end - 1].isspace():
                end -= 1
            if start == end or (start, end) in seen:
                continue
            seen.add((start, end))
            identity = {
                "session_id": session_id,
                "message_index": idx,
                "message_hash": msg_hash,
                "start": start,
                "end": end,
            }
            rows.append(
                {
                    "evidence_id": "E" + _digest(identity)[:16],
                    **identity,
                    "quote": content[start:end],
                }
            )
    return rows


def resolve_evidence_ids(
    ids: Any,
    catalog: list[dict[str, Any]],
    *,
    required: bool = True,
) -> list[dict[str, Any]]:
    """严格回填证据 ID，拒绝虚构 ID、重复 ID 或缺失必选证据。"""
    if (
        not isinstance(ids, list)
        or any(not isinstance(i, str) for i in ids)
        or len(ids) != len(set(ids))
        or (required and not ids)
    ):
        raise ValueError("invalid_or_missing_evidence_ids")
    by_id = {r["evidence_id"]: r for r in catalog}
    if any(i not in by_id for i in ids):
        raise ValueError("unknown_or_out_of_scope_evidence_id")
    return [
        {
            "evidence_id": i,
            "source_message_index": by_id[i]["message_index"],
            "quote": by_id[i]["quote"],
        }
        for i in ids
    ]


def _require_nonempty_text(value: Any, err: str = "empty_text") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(err)
    return value.strip()


# ============================================================================
# 2. 九维 4 态证据校验 + v10 自杀证据边界（contracts_v5 + contracts_v10）
# ============================================================================


def validate_nine_dimensions(
    raw: dict[str, Any],
    catalog: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, str], list[dict[str, str]]]:
    """校验九维 JSON，返回 ``(validated_dimensions, errors, suicide_evidence_types)``。

    单维度出错时仅将该维度置为 ``llm_failed`` 并保留其它合法兄弟维度，绝不伪造 ``measured``。
    """
    if not isinstance(raw, dict):
        raise ValueError("nine_dimensions_must_be_object")

    converted: dict[str, Any] = {}
    errors: dict[str, str] = {}
    suicide_assessments: list[dict[str, str]] = []

    for dim in NINE_DIMENSIONS:
        raw_item = raw.get(dim)
        try:
            if not isinstance(raw_item, dict):
                raise ValueError("missing_or_invalid_dimension_object")
            item = deepcopy(raw_item)

            # v10 自杀边界独立校验
            if dim == "suicidal_ideation":
                if set(item.keys()) != {"value", "status", "supports", "evidence_types"}:
                    raise ValueError("suicide_requires_typed_evidence_assessment")
                assessments = item.pop("evidence_types")
                if not isinstance(assessments, list):
                    raise ValueError("suicide_evidence_types_must_be_array")
                by_id: dict[str, str] = {}
                for entry in assessments:
                    if (
                        not isinstance(entry, dict)
                        or set(entry.keys()) != {"evidence_id", "kind"}
                        or entry["kind"] not in SUICIDE_ALL_KINDS
                        or entry["evidence_id"] in by_id
                    ):
                        raise ValueError("invalid_or_duplicate_suicide_evidence_type")
                    resolve_evidence_ids([entry["evidence_id"]], catalog, required=True)
                    by_id[entry["evidence_id"]] = entry["kind"]
                suicide_assessments = assessments

                supports = item.get("supports")
                if not isinstance(supports, list):
                    raise ValueError("dimension_supports_must_be_array")
                for s in supports:
                    if not isinstance(s, dict) or s.get("evidence_id") not in by_id:
                        raise ValueError("suicide_support_missing_typed_assessment")
                    kind = by_id[s["evidence_id"]]
                    if s.get("role") == "current" and kind not in SUICIDE_POSITIVE_KINDS:
                        raise ValueError("non_suicidal_evidence_cannot_support_positive_symptom")
                    if s.get("role") in {"denial", "recovery"} and kind != s.get("role"):
                        raise ValueError("suicide_absence_role_type_mismatch")

                val = item.get("value")
                if item.get("status") == "measured" and isinstance(val, (int, float)) and val > 0:
                    if not any(
                        s.get("role") == "current" and by_id[s["evidence_id"]] in SUICIDE_POSITIVE_KINDS
                        for s in supports
                    ):
                        raise ValueError("positive_suicide_requires_explicit_matching_claim")
                if item.get("status") == "no_evidence" and any(
                    a["kind"] in SUICIDE_POSITIVE_KINDS for a in assessments
                ):
                    raise ValueError("no_evidence_conflicts_with_explicit_suicide_claim")
            else:
                if set(item.keys()) != {"value", "status", "supports"}:
                    raise ValueError("invalid_dimension_contract_keys")

            status = item["status"]
            value = item["value"]
            supports = item["supports"]

            if status not in DIMENSION_STATUSES:
                raise ValueError("invalid_dimension_status")
            if not isinstance(supports, list):
                raise ValueError("dimension_supports_must_be_array")
            for s in supports:
                if (
                    not isinstance(s, dict)
                    or set(s.keys()) != {"evidence_id", "role", "reason"}
                    or s["role"] not in SUPPORT_ROLES
                ):
                    raise ValueError("invalid_dimension_support")
                _require_nonempty_text(s["reason"], "support_requires_reason")

            ids = [s["evidence_id"] for s in supports]
            if status in {"no_evidence", "llm_failed"}:
                if value is not None or ids:
                    raise ValueError("non_measured_empty_state_must_have_null_and_empty_supports")
                resolved = []
            elif status == "insufficient":
                if value is not None:
                    raise ValueError("insufficient_must_have_null_value")
                resolved = resolve_evidence_ids(ids, catalog, required=False)
            else:
                # status == "measured"
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))
                    or not (0.0 <= float(value) <= 1.0)
                ):
                    raise ValueError("measured_value_must_be_finite_0_to_1")
                value = round(float(value), 4)
                resolved = resolve_evidence_ids(ids, catalog, required=True)
                msg_idx_by_id = {e["evidence_id"]: e["source_message_index"] for e in resolved}

                if value == 0.0:
                    absence = [s for s in supports if s["role"] in {"recovery", "denial"}]
                    if not absence or any(s["role"] == "current" for s in supports):
                        raise ValueError("zero_requires_absence_not_current_positive_support")
                    latest_absence = max(msg_idx_by_id[s["evidence_id"]] for s in absence)
                    if any(e["source_message_index"] > latest_absence for e in resolved):
                        raise ValueError("zero_cannot_ignore_later_symptom_evidence")
                else:
                    positive = [s for s in supports if s["role"] == "current"]
                    if not positive:
                        raise ValueError("positive_value_requires_current_symptom_support")
                    latest_positive = max(msg_idx_by_id[s["evidence_id"]] for s in positive)
                    if any(
                        msg_idx_by_id[s["evidence_id"]] >= latest_positive
                        for s in supports
                        if s["role"] in {"denial", "recovery"}
                    ):
                        raise ValueError("positive_score_conflicts_with_later_absence")

            converted[dim] = {
                "value": value,
                "status": status,
                "evidence": resolved,
                "source_message_indices": list(
                    dict.fromkeys(e["source_message_index"] for e in resolved)
                ),
            }
        except (KeyError, TypeError, ValueError) as exc:
            errors[dim] = str(exc)
            converted[dim] = {
                "value": None,
                "status": "llm_failed",
                "evidence": [],
                "source_message_indices": [],
            }

    return converted, errors, suicide_assessments


# ============================================================================
# 3. 情境 JSON 校验 + v6 时间态推导（contracts_v5 + situation_en_v8）
# ============================================================================


def _validate_situation_atom(
    item: Any,
    catalog: list[dict[str, Any]],
    latest_user_idx: int,
    field_name: str,
) -> dict[str, Any]:
    expected_keys = {"text", "evidence_ids", "status", "time", "reason"}
    if field_name == "goal":
        expected_keys.add("goal_scope")
    if not isinstance(item, dict) or set(item.keys()) != expected_keys:
        raise ValueError(f"invalid_field_atom:{field_name}")
    if field_name == "goal" and item["goal_scope"] not in {"ongoing", "conversational"}:
        raise ValueError("invalid_goal_scope")

    text = _require_nonempty_text(item["text"], f"empty_text:{field_name}")
    reason_text = _require_nonempty_text(item["reason"], f"empty_reason:{field_name}")
    resolved = resolve_evidence_ids(item["evidence_ids"], catalog, required=True)
    status = item["status"]
    raw_time = item["time"]

    if status not in {"explicit", "inferred"} or raw_time not in RAW_V6_TIMES:
        raise ValueError(f"invalid_status_or_v6_time:{field_name}")

    # v6 确定性时间态推导：active -> current（命中末轮用户）/ continuing（延续历史轮次）
    touches_latest = any(e["source_message_index"] == latest_user_idx for e in resolved)
    if raw_time == "active":
        derived_time = "current" if touches_latest else "continuing"
    else:
        derived_time = raw_time

    if field_name in {"constraints", "tried", "preferences"} and status != "explicit":
        raise ValueError(f"requires_explicit_source:{field_name}")
    if field_name == "tried" and any(_PROPOSED_ACTION_RE.search(e["quote"]) for e in resolved):
        raise ValueError("proposed_or_hypothetical_action_is_not_tried")
    if field_name == "need":
        if text not in NEED_CODES or status != "explicit" or derived_time != "current":
            raise ValueError("need_requires_explicit_current_code")
    if field_name == "unsolved" and derived_time == "resolved":
        raise ValueError("resolved_problem_cannot_be_unsolved")

    out = deepcopy(item)
    out["text"] = text
    out["reason"] = reason_text
    out["raw_time"] = raw_time
    out["time"] = derived_time
    out["evidence"] = resolved
    return out


def validate_situation(
    raw: dict[str, Any],
    catalog: list[dict[str, Any]],
    messages: list[HistoryMessage],
) -> dict[str, Any]:
    """校验情境 JSON 并产出事实/推断分离与 v6 派生时间态。"""
    expected_top = {
        "fields",
        "planned_actions",
        "preferences",
        "response_style",
        "should_ask_question",
        "question_goal",
    }
    if not isinstance(raw, dict) or set(raw.keys()) != expected_top:
        raise ValueError("invalid_situation_top_keys")
    if not isinstance(raw["fields"], dict) or set(raw["fields"].keys()) != set(SITUATION_FIELDS):
        raise ValueError("missing_situation_fields")
    if type(raw["should_ask_question"]) is not bool:
        raise ValueError("should_ask_question_must_be_bool")
    if raw["should_ask_question"] and not (
        isinstance(raw["question_goal"], str) and raw["question_goal"].strip()
    ):
        raise ValueError("question_goal_required_when_should_ask")
    if not raw["should_ask_question"] and raw["question_goal"] is not None:
        raise ValueError("question_goal_must_be_null_when_not_asking")

    user_indices = [i for i, m in enumerate(messages) if m.role == "user"]
    if not user_indices:
        raise ValueError("situation_requires_at_least_one_user_message")
    latest_user_idx = max(user_indices)

    validated_atoms: dict[str, list[dict[str, Any]]] = {}
    for key in (*SITUATION_FIELDS, "planned_actions", "preferences"):
        raw_list = raw["fields"][key] if key in SITUATION_FIELDS else raw[key]
        if not isinstance(raw_list, list):
            raise ValueError(f"field_atoms_must_be_array:{key}")
        validated_atoms[key] = [
            _validate_situation_atom(a, catalog, latest_user_idx, key) for a in raw_list
        ]

    if len(validated_atoms["need"]) > 1:
        raise ValueError("only_one_current_need_allowed")

    values: dict[str, str | None] = {}
    field_sources: dict[str, list[dict[str, Any]]] = {}
    facts: list[dict[str, Any]] = []
    inferences: list[dict[str, Any]] = []
    seen_fact_ids: set[str] = set()

    for key in SITUATION_FIELDS:
        atoms = validated_atoms[key]
        if key == "topic":
            selected = [a for a in atoms if a["time"] in {"current", "continuing"}]
        elif key == "unsolved":
            selected = [a for a in atoms if a["time"] in {"current", "continuing"}]
        else:
            selected = atoms

        merged_evidence: list[dict[str, Any]] = []
        seen_eids: set[str] = set()
        for a in selected:
            for e in a["evidence"]:
                if e["evidence_id"] not in seen_eids:
                    seen_eids.add(e["evidence_id"])
                    merged_evidence.append(e)

        field_sources[key] = merged_evidence
        if key in {"constraints", "tried"}:
            values[key] = "；".join(e["quote"] for e in merged_evidence) if merged_evidence else None
        else:
            values[key] = "；".join(a["text"] for a in selected) if selected else None

        for e in merged_evidence:
            if e["evidence_id"] not in seen_fact_ids:
                seen_fact_ids.add(e["evidence_id"])
                facts.append(
                    {
                        "text": e["quote"],
                        "evidence_id": e["evidence_id"],
                        "source_message_index": e["source_message_index"],
                    }
                )
        if any(a["status"] == "inferred" or a["time"] == "continuing" for a in selected):
            inferences.append(
                {
                    "field": key,
                    "text": "；".join(a["reason"] for a in selected),
                    "evidence_ids": list(seen_eids),
                }
            )

    need_code = values["need"]
    return {
        "emotion": values["emotion"],
        "topic": values["topic"],
        "need": NEED_CODES.get(need_code) if need_code else None,
        "need_code": need_code,
        "expression_style": values["expression_style"],
        "goal": values["goal"],
        "constraints": values["constraints"],
        "tried": values["tried"],
        "unsolved": values["unsolved"],
        "planned_actions": [a["text"] for a in validated_atoms["planned_actions"]],
        "preferences": [a["text"] for a in validated_atoms["preferences"]],
        "response_style": raw["response_style"],
        "should_ask_question": raw["should_ask_question"],
        "question_goal": raw["question_goal"],
        "fact_vs_inference": {"facts": facts, "inferences": inferences},
        "field_sources": field_sources,
        "atoms": validated_atoms,
    }


# ============================================================================
# 4. 中文回应指引规则检索（knowledge.py — K000~K005）
# ============================================================================


def searchable_zh(text: str) -> str:
    """中英文否定与已解决子句过滤：排除“已解决/不需要建议/没想轻生”，保留“还没解决”。"""
    clauses = re.split(r"[。！？；.!?;，,\n]+|\bbut\b|\bhowever\b|但是|不过|然而", text or "", flags=re.I)
    kept: list[str] = []
    for clause in clauses:
        clean = clause.strip()
        if not clean:
            continue
        if _KEEP_UNRESOLVED_RE.search(clean):
            kept.append(clean)
            continue
        if _FILTER_RESOLVED_OR_NEGATED_RE.search(clean):
            continue
        kept.append(clean)
    return " ".join(kept)


def retrieve_guidance_rules(
    current_user_text: str,
    situation: dict[str, Any] | None = None,
    *,
    latest_user_idx: int = 0,
    limit: int = 2,
) -> dict[str, Any]:
    """按 SunnyMind K000~K005 规则计算回应策略命中，最多返回 top-2，无命中兜底 K000。"""
    data = load_knowledge_json("guidance_rules_zh_v1.json")
    by_id = {entry["id"]: entry for entry in data["entries"]}
    aliases: dict[str, str | None] = data.get("need_aliases") or {}

    query_parts: list[dict[str, Any]] = [
        {"field": "current_user", "text": searchable_zh(current_user_text)}
    ]
    continuation = bool(
        re.search(r"还是那样|依然|老问题|还是没解决|一直这样|老样子", query_parts[0]["text"])
    )

    if situation:
        sources = situation.get("field_sources") or {}
        for key in ("emotion", "topic"):
            val = situation.get(key)
            supported_now = any(
                e.get("source_message_index") == latest_user_idx
                and searchable_zh(e.get("quote", "")).strip()
                for e in sources.get(key, [])
            )
            if val and (supported_now or continuation):
                query_parts.append({"field": f"situation.{key}", "text": searchable_zh(str(val))})
        need_code = situation.get("need_code")
        if need_code and aliases.get(need_code):
            query_parts.append({"field": "situation.need_code", "text": str(aliases[need_code])})

    matches: list[dict[str, Any]] = []
    for rule in data["rules"]:
        matched_keywords: list[str] = []
        for kw in rule["keywords"]:
            if any(kw.lower() in q["text"].lower() for q in query_parts if q["text"]):
                matched_keywords.append(kw)
        if matched_keywords:
            matches.append(
                {
                    **by_id[rule["id"]],
                    "matched_keywords": matched_keywords,
                    "score": round(min(1.0, 0.4 + 0.15 * len(matched_keywords)), 4),
                    "is_fallback": False,
                }
            )

    matches.sort(key=lambda item: -item["score"])
    max_hits = max(1, min(limit, 2))
    hits = (
        matches[:max_hits]
        if matches
        else [{**by_id["K000"], "matched_keywords": [], "score": 0.4, "is_fallback": True}]
    )
    return {
        "version": data["version"],
        "retrieval_mode": "matched" if matches else "fallback",
        "fallback_used": not matches,
        "hits": hits,
        "safety_note": data["safety_note"],
    }


# ============================================================================
# 5. fixed_5 长期记忆状态机与相关性召回（memory_state.py 中文适配）
# ============================================================================


def count_completed_pairs(messages: list[HistoryMessage]) -> int:
    users = sum(1 for m in messages if m.role == "user")
    assistants = sum(1 for m in messages if m.role == "assistant")
    return min(users, assistants)


def should_trigger_fixed5(messages: list[HistoryMessage]) -> bool:
    """每满 5 轮完整对话对触发一次 fixed_5 记忆抽取。"""
    pairs = count_completed_pairs(messages)
    return pairs >= 5 and pairs % 5 == 0


def validate_and_apply_fixed5_memories(
    raw: dict[str, Any],
    existing_memories: list[MemoryItem],
    catalog: list[dict[str, Any]],
    *,
    session_id: str,
    min_importance: float = 0.6,
    max_active: int = 5,
) -> tuple[list[MemoryItem], list[MemoryItem], list[dict[str, str]]]:
    """校验并应用 fixed_5 长期记忆抽取与显式状态迁移。

    返回 ``(active_memories, archived_changes, validation_errors)``：
    - 遗漏永不静默删除已有 active 记忆；
    - 每类至多新增 1 条且 importance >= 0.6；
    - ``resolved`` / ``superseded`` 必须有带显式变化标记的新 USER 证据支撑。
    """
    errors: list[dict[str, str]] = []
    if not isinstance(raw, dict):
        return list(existing_memories), [], [{"reason": "memory_payload_must_be_object"}]

    raw_new = raw.get("memories") if isinstance(raw.get("memories"), list) else []
    raw_changes = raw.get("state_changes") if isinstance(raw.get("state_changes"), list) else []

    accepted_new: list[MemoryItem] = []
    seen_types: set[str] = set()

    for idx, item in enumerate(raw_new):
        try:
            if not isinstance(item, dict):
                raise ValueError("memory_item_not_object")
            mtype = MEMORY_TYPE_ALIASES.get(str(item.get("memory_type") or item.get("type") or ""))
            if mtype is None:
                raise ValueError("invalid_memory_type")
            if mtype in seen_types:
                raise ValueError("at_most_one_new_memory_per_type")
            content = _require_nonempty_text(item.get("content"), "empty_memory_content")
            if is_config_command_memory(content):
                continue  # 配置类语句（改唤醒词/称呼/音色/灵眸）由 UserConfig 持久化，严禁占用长期记忆槽位
            importance = float(item.get("importance", item.get("importance_score", 0.0)))
            if not (0.0 <= importance <= 1.0):
                raise ValueError("importance_out_of_range")
            if importance < min_importance:
                continue  # 未达入选阈值 0.6，静默过滤非错误
            resolved = resolve_evidence_ids(item.get("evidence_ids"), catalog, required=True)
            seen_types.add(mtype)
            accepted_new.append(
                MemoryItem(
                    type=mtype,
                    content=content,
                    importance=round(importance, 2),
                    status="active",
                    evidence={
                        "source": "fixed_5",
                        "session_id": session_id,
                        "quotes": [e["quote"] for e in resolved],
                        "evidence_ids": [e["evidence_id"] for e in resolved],
                    },
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            errors.append({"index": str(idx), "reason": str(exc)})

    existing_active = [m for m in existing_memories if m.status == "active"]
    existing_by_content = {m.content: m for m in existing_active}
    new_by_content = {m.content: m for m in accepted_new}
    archived_changes: list[MemoryItem] = []
    archived_contents: set[str] = set()

    for idx, ch in enumerate(raw_changes):
        try:
            if not isinstance(ch, dict):
                raise ValueError("state_change_not_object")
            target = ch.get("previous_content")
            new_status = ch.get("status")
            if target not in existing_by_content or new_status not in {"resolved", "superseded"}:
                raise ValueError("invalid_state_change_target_or_status")
            resolved = resolve_evidence_ids(ch.get("evidence_ids"), catalog, required=True)
            quote_blob = " ".join(e["quote"] for e in resolved)
            if _PROPOSED_ACTION_RE.search(quote_blob):
                raise ValueError("planned_change_is_not_resolved")
            if not _STATE_CHANGE_MARKER_RE.search(quote_blob):
                raise ValueError("state_change_requires_explicit_change_marker")
            if new_status == "superseded":
                rep = ch.get("replacement_content")
                if rep not in new_by_content or new_by_content[rep].type != existing_by_content[target].type:
                    raise ValueError("superseded_requires_validated_same_type_replacement")
            old_mem = existing_by_content[target]
            archived_contents.add(target)
            archived_changes.append(
                old_mem.model_copy(
                    update={
                        "status": "archived",
                        "evidence": {
                            **(old_mem.evidence or {}),
                            "transition": new_status,
                            "transition_quotes": [e["quote"] for e in resolved],
                            "session_id": session_id,
                        },
                    }
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            errors.append({"state_change_index": str(idx), "reason": str(exc)})

    # 合并：保留未被显式归档的既有记忆 + 新抽取记忆（不因未提及而删除旧记忆）
    merged: list[MemoryItem] = []
    seen_contents: set[str] = set()
    for m in existing_active:
        if m.content in archived_contents or m.content in seen_contents:
            continue
        seen_contents.add(m.content)
        merged.append(m)
    for m in accepted_new:
        if m.content in seen_contents:
            continue
        seen_contents.add(m.content)
        merged.append(m)

    # 超过 max_active 时按重要度优先保留，不将超容量项误标为 resolved
    if len(merged) > max_active:
        merged.sort(key=lambda item: -item.importance)
        merged = merged[:max_active]

    return merged, archived_changes, errors


_CONFIG_MEMORY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:称呼|叫|喊)(?:助手|白泽|桌宠|灵兽|你)为"),
    re.compile(r"(?:助手|白泽)的?(?:名字|称呼|唤醒词)"),
    re.compile(r"唤醒词(?:改|设|换|为|是)"),
    re.compile(r"(?:切换|更换|换成|改用|使用|偏好).{0,10}(?:音色|嗓音|声线|萝莉音|少女音|正太音|少年音|瑞兽音|姐姐音|青年音|男声|女声)"),
    re.compile(r"(?:开启|关闭|打开|关掉)灵眸"),
)

_MEMORY_STOP_BIGRAMS: frozenset[str] = frozenset(
    {
        "近期", "最近", "用户", "主人", "存在", "准备", "觉得", "容易", "感觉", "比较",
        "非常", "特别", "有点", "今天", "明天", "昨天", "晚上", "白天", "下午", "上午",
        "心里", "情绪", "问题", "事情", "情况", "状态", "时候", "自己", "现在", "一直",
        "总是", "经常", "希望", "喜欢", "偏好", "需要", "可以", "因为", "导致", "出现",
        "进行", "日常", "交流", "表示", "提到", "说自", "在准", "备嵌",
    }
)

FRESH_MEMORY_HALF_LIFE_HOURS = 36.0
STALE_MEMORY_MIN_OVERLAP = 0.10
FRESH_MEMORY_RECALL_HINT = "[近期背景-仅当主人话语明显在延续此事时自然接茬，无关闲聊严禁主动提起]"


def is_config_command_memory(content: str | None) -> bool:
    """拦截“改唤醒词/改助手称呼/换音色/开关灵眸”等由 UserConfig 持久化的配置类伪记忆。"""
    text = (content or "").strip()
    if not text:
        return True
    return any(p.search(text) for p in _CONFIG_MEMORY_PATTERNS)


def _char_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s，。！？,.!?~～、：:“”\"'（）()\[\]【】—-]+", "", (text or "").lower())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _extract_memory_core_bigrams(content: str) -> set[str]:
    hanzi_only = "".join(re.findall(r"[\u4e00-\u9fff]+", content or ""))
    if len(hanzi_only) < 2:
        return set()
    grams = {hanzi_only[i : i + 2] for i in range(len(hanzi_only) - 1)}
    return {g for g in grams if g not in _MEMORY_STOP_BIGRAMS}


def _assistant_already_mentioned(mem_content: str, assistant_history: list[str] | None) -> bool:
    """检查当前会话已有 assistant 历史回复是否已提及该记忆核心词（同会话单次锁）。"""
    if not assistant_history:
        return False
    core_grams = _extract_memory_core_bigrams(mem_content)
    if not core_grams:
        return False
    assistant_blob = " ".join(str(x or "") for x in assistant_history if x)
    if not assistant_blob.strip():
        return False
    # 命中 >= 1 个高区分度双字核心词即判定本场会话已提过此事
    return any(g in assistant_blob for g in core_grams)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def retrieve_relevant_memories(
    query_text: str,
    memories: list[MemoryItem],
    *,
    limit: int = 3,
    assistant_history: list[str] | None = None,
    now: datetime | None = None,
) -> list[MemoryItem]:
    """“36 小时半衰期 + 同会话单次锁”智能长期记忆召回：

    1. ``explicit_preference``（饮食忌口/沟通偏好）：常驻允许召回（自动过滤改称呼/换音色类伪配置记忆）；
    2. 新鲜事件/压力（距 ``updated_at <= 36h``）：即使当前句 ``overlap == 0`` 也允许带入至多 **1 条** 最新鲜记录，
       附加 ``[近期背景-仅当主人话语明显在延续此事时自然接茬，无关闲聊严禁主动提起]``，
       且一旦当前会话 ``assistant_history`` 已提及该记忆核心词，后续轮次自动锁定屏蔽；
    3. 陈旧事件/压力（``> 36h`` 或无 ``updated_at``）：严格要求 ``overlap >= 0.10``（且未触发同会话复读锁）才允许召回。
    """
    active = [m for m in memories if m.status == "active" and not is_config_command_memory(m.content)]
    if not active or limit <= 0:
        return []

    ref_now = _as_utc(now) or datetime.now(timezone.utc)
    half_life = timedelta(hours=FRESH_MEMORY_HALF_LIFE_HOURS)
    q_grams = _char_bigrams(query_text or "")

    direct_scored: list[tuple[float, int, MemoryItem]] = []
    fresh_bg_candidates: list[tuple[datetime, float, int, MemoryItem]] = []

    for idx, mem in enumerate(active):
        m_grams = _char_bigrams(mem.content)
        overlap = (
            len(q_grams & m_grams) / max(1, min(len(q_grams), len(m_grams)))
            if q_grams and m_grams
            else 0.0
        )

        if mem.type == "explicit_preference":
            score = overlap * 0.7 + mem.importance * 0.3
            direct_scored.append((score, -idx, mem))
            continue

        # 事件/压力/目标类记忆：若当前会话白泽已提过其核心词，自动锁定不再重复注入
        if _assistant_already_mentioned(mem.content, assistant_history):
            continue

        if overlap >= STALE_MEMORY_MIN_OVERLAP:
            score = overlap * 0.7 + mem.importance * 0.3
            direct_scored.append((score, -idx, mem))
            continue

        # overlap < 0.10：仅允许 <= 36 小时内的新鲜事件候选（至多取 1 条最新鲜项）
        mem_dt = _as_utc(mem.updated_at)
        if mem_dt is not None and (ref_now - mem_dt) <= half_life:
            fresh_bg_candidates.append((mem_dt, mem.importance, -idx, mem))

    direct_scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    selected: list[MemoryItem] = [item[2] for item in direct_scored[:limit]]

    if len(selected) < limit and fresh_bg_candidates:
        fresh_bg_candidates.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
        freshest_mem = fresh_bg_candidates[0][3].model_copy(
            update={"recall_hint": FRESH_MEMORY_RECALL_HINT}
        )
        selected.append(freshest_mem)

    return selected[:limit]


# ============================================================================
# 6. 统一分析封装（支持真实 LLM + 离线诚实降级）
# ============================================================================


@dataclass
class EmpathyContextAnalysis:
    version: str = KERNEL_VERSION
    mode: str = "offline"  # "llm" | "offline" | "degraded"
    evidence_catalog: list[dict[str, Any]] = field(default_factory=list)
    nine_dimensions: dict[str, Any] = field(default_factory=dict)
    nine_dim_errors: dict[str, str] = field(default_factory=dict)
    suicide_evidence_types: list[dict[str, str]] = field(default_factory=list)
    situation: dict[str, Any] = field(default_factory=dict)
    guidance: dict[str, Any] = field(default_factory=dict)
    relevant_memories: list[MemoryItem] = field(default_factory=list)


def analyze_context_offline(
    session_id: str,
    messages: list[HistoryMessage],
    current_user_text: str,
    memories: list[MemoryItem] | None = None,
    *,
    reference_time: datetime | None = None,
) -> EmpathyContextAnalysis:
    """离线诚实分析：不伪造任何 measured 九维分数，完整运行证据目录、K000~K005 与记忆召回。"""
    catalog = build_evidence_catalog(session_id, messages)
    latest_idx = max((i for i, m in enumerate(messages) if m.role == "user"), default=0)

    nine_dims = {
        dim: {
            "value": None,
            "status": "no_evidence",
            "evidence": [],
            "source_message_indices": [],
        }
        for dim in NINE_DIMENSIONS
    }
    guidance = retrieve_guidance_rules(current_user_text, situation=None, latest_user_idx=latest_idx)
    assistant_history = [m.content for m in messages if m.role == "assistant" and m.content]
    relevant = retrieve_relevant_memories(
        current_user_text,
        memories or [],
        limit=3,
        assistant_history=assistant_history,
        now=reference_time,
    )

    return EmpathyContextAnalysis(
        mode="offline",
        evidence_catalog=catalog,
        nine_dimensions=nine_dims,
        situation={
            "emotion": None,
            "topic": None,
            "need": None,
            "need_code": None,
            "response_style": guidance["hits"][0]["content"] if guidance["hits"] else None,
            "should_ask_question": False,
            "question_goal": None,
            "fact_vs_inference": {"facts": [], "inferences": []},
            "field_sources": {},
        },
        guidance=guidance,
        relevant_memories=relevant,
    )


async def analyze_conversation_context(
    session_id: str,
    messages: list[HistoryMessage],
    current_user_text: str,
    memories: list[MemoryItem] | None = None,
    *,
    llm_client: AsyncLLMClient | None = None,
    timeout_seconds: float = 12.0,
    reference_time: datetime | None = None,
) -> EmpathyContextAnalysis:
    """执行完整 SunnyMind v15 中文上下文分析（九维 -> 情境 -> K000~K005 -> 记忆召回）。

    未配置真实模型或模型超时/格式失败时，优雅降级为离线诚实分析，绝不阻断 WF1 对话。
    """
    if llm_client is None or not llm_client.is_configured or not current_user_text.strip():
        return analyze_context_offline(
            session_id,
            messages,
            current_user_text,
            memories,
            reference_time=reference_time,
        )

    catalog = build_evidence_catalog(session_id, messages)
    latest_idx = max((i for i, m in enumerate(messages) if m.role == "user"), default=0)
    assistant_history = [m.content for m in messages if m.role == "assistant" and m.content]
    relevant = retrieve_relevant_memories(
        current_user_text,
        memories or [],
        limit=3,
        assistant_history=assistant_history,
        now=reference_time,
    )

    conv_payload = [
        {"message_index": i, "role": m.role, "content": m.content}
        for i, m in enumerate(messages[-12:])
    ]
    catalog_compact = [
        {"evidence_id": r["evidence_id"], "message_index": r["message_index"], "quote": r["quote"]}
        for r in catalog[-40:]
    ]

    nine_dims: dict[str, Any] = {}
    nine_errors: dict[str, str] = {}
    suicide_types: list[dict[str, str]] = []
    situation_data: dict[str, Any] | None = None
    mode = "llm"

    try:
        nine_prompt = load_prompt("nine_dimensions_zh_v1.txt")
        nine_input = json.dumps(
            {"conversation": conv_payload, "evidence_catalog": catalog_compact},
            ensure_ascii=False,
        )
        raw_nine, _ = await llm_client.complete_json(
            [
                {"role": "system", "content": nine_prompt},
                {"role": "user", "content": f"INPUT_JSON:\n{nine_input}"},
            ],
            temperature=None,  # 对齐 Empathy v15：九维不发 temperature
            max_tokens=1200,
            timeout_seconds=timeout_seconds,
        )
        nine_dims, nine_errors, suicide_types = validate_nine_dimensions(raw_nine, catalog)
    except (LLMError, ValueError):
        mode = "degraded"
        nine_dims = {
            dim: {
                "value": None,
                "status": "llm_failed",
                "evidence": [],
                "source_message_indices": [],
            }
            for dim in NINE_DIMENSIONS
        }

    try:
        sit_prompt = load_prompt("situation_zh_v1.txt")
        sit_input = json.dumps(
            {
                "conversation": conv_payload,
                "evidence_catalog": catalog_compact,
                "nine_dimensions": nine_dims,
            },
            ensure_ascii=False,
        )
        raw_sit, _ = await llm_client.complete_json(
            [
                {"role": "system", "content": sit_prompt},
                {"role": "user", "content": f"INPUT_JSON:\n{sit_input}"},
            ],
            temperature=0.3,  # 对齐 Empathy v15：情境 temperature=0.3
            max_tokens=1200,
            timeout_seconds=timeout_seconds,
        )
        situation_data = validate_situation(raw_sit, catalog, messages)
    except (LLMError, ValueError):
        mode = "degraded"
        situation_data = None

    guidance = retrieve_guidance_rules(
        current_user_text,
        situation=situation_data,
        latest_user_idx=latest_idx,
    )
    if situation_data is None:
        situation_data = {
            "emotion": None,
            "topic": None,
            "need": None,
            "need_code": None,
            "response_style": guidance["hits"][0]["content"] if guidance["hits"] else None,
            "should_ask_question": False,
            "question_goal": None,
            "fact_vs_inference": {"facts": [], "inferences": []},
            "field_sources": {},
        }

    return EmpathyContextAnalysis(
        mode=mode,
        evidence_catalog=catalog,
        nine_dimensions=nine_dims,
        nine_dim_errors=nine_errors,
        suicide_evidence_types=suicide_types,
        situation=situation_data,
        guidance=guidance,
        relevant_memories=relevant,
    )
