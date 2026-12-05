"""WF1 中医建议结构化抽取器（动作 / 茶饮 / 知识 + 逐字原句）。

设计目标（对齐初审清单 P1 · 中医建议）：
1. 0ms 确定性抽取，不增加任何额外大模型延迟；
2. 每条建议的 ``quote`` 严格取自白泽本次实际回复原文，回复未提及时返回 ``[]``；
3. 安全拦截（``safety_intercepted=True``）时硬保证返回 ``[]``；
4. 同类允许多项，完整处理并列多项、否定/禁忌延续、用户原话复述、泡脚食材误判与 ``ignore_foods`` 忌口过滤；
5. 自动关联标准 12 张中医动作卡种子编码（``action_card_code``）。
"""

from __future__ import annotations

import re

from app.workflows.contracts import TcmGuidanceItem

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")
_CLAUSE_SPLIT_RE = re.compile(
    r"[，,：:]|(?=(?:但(?:是)?|不过|而是|但要|不如|改(?:喝|饮|用|做)|换(?:成|喝|用)))"
)
_LIST_MARKER_RE = re.compile(r"^(?:[0-9]+[.、)）]|[-*•]+)\s*")

_RECOUNTING_RE = re.compile(
    r"^(?:(?:刚才|刚刚|之前|上次|这几天|昨晚)?你(?:刚才|刚刚|之前|上次|这几天|昨晚)?(?:说|提到|问到|喝了|吃了|按了|试了)|"
    r"听你说|我听到|既然你(?:刚才|刚刚|昨晚)?(?:喝了|吃了|试了))"
)
_REJECTION_RE = re.compile(
    r"不建议|不推荐|不用|不要|不必|不宜|不能|不可|不适合|不合适|没必要|避免|慎饮|慎用|忌食|忌饮|忌喝|"
    r"少喝|少吃|少碰|别(?:再|做|喝|饮|吃|练|按|揉|用|泡|拉|热敷|温敷|散步)|先别|^别|暂停|禁忌|禁止|切勿|勿按|勿饮"
)
_AFFIRMATIVE_RE = re.compile(
    r"可以|也可|建议|推荐|不妨|试试|试着|适合|不如|的话就|换成|换喝|换一?杯|改喝|改饮|改用|喝一?杯|喝点|泡一?杯|就好|就行|也行|也好|可选|来一?杯"
)

_MASSAGE = r"按揉|按摩|轻揉|轻按|揉按|点按|点揉|按压|缓揉|顶按|揉一揉|按一按"
_MASSAGE_RE = re.compile(f"^(?:{_MASSAGE})$")

_ACTION_RE = re.compile(
    r"(?:四七八|4[-－–]7[-－–]8)[ -]?(?:正念)?(?:慢)?呼吸(?:练习)?|腹式呼吸|慢呼吸|深呼吸|呼吸练习|慢慢呼气|"
    r"(?:双手|两手)托天理三焦|左右开弓似射雕|摇头摆尾去心火|八段锦|六字诀|太极拳?|五禽戏|易筋经|"
    r"(?:肩颈|肩背|颈部)?拉伸|伸展|舒展(?:身体|筋骨|肩颈)?|伸(?:一?下)?懒腰|"
    r"散散步|散步|走一走|走几分钟|热敷|温敷|温水泡脚|泡(?:一?下)?脚|足浴|晒(?:一?下)?(?:太阳|背)|"
    r"按摩穴位|搓热(?:双手|手掌|掌心|足底)|摩腹|揉腹|拍打经络|刮痧|艾灸|拔罐|"
    r"手机(?:屏幕)?调暗|灯光调暗|调暗(?:灯光|屏幕)|"
    + _MASSAGE
)

_POINTS = (
    "神门|内关|太冲|涌泉|风池|合谷|三阴交|足三里|百会|印堂|劳宫|迎香|天突|云门|膻中|期门|"
    "中脘|天枢|气海|关元|尺泽|血海|阴陵泉|风府|大椎|肩井|天宗|肺俞|心俞|膈俞|肝俞|脾俞|肾俞|"
    "命门|八髎|曲池|外关|环跳|委中|承山|昆仑|列缺|攒竹|鱼腰|四白|太溪|照海|丰隆|阳陵泉|支沟"
)
_POINT_RE = re.compile(rf"(?:{_POINTS})(?:穴)?|(?:太阳|人中)穴")
_POINT_CONTEXT_RE = re.compile(r"穴位|经络|点穴|取穴|按摩|按|揉|推拿|艾灸")
_POINT_LEAD_RE = re.compile(
    r"^(?:一下|一会儿|双侧|两侧)?(?:自己的?|手腕的?|足底的?|前臂的?|后颈的?|脚背的?|两侧的?)?$"
)
_POINT_BAD_SUFFIX_RE = re.compile(r"^[灯门窗节]")

_TEA_INGREDIENT = (
    "陈皮|玫瑰花?|红枣|枸杞|桂圆|百合|莲子|菊花|桑叶|桑葚|麦冬|大麦|炒麦芽|麦芽|山楂|生姜|姜枣|姜|"
    "蜂蜜|柠檬|桂花|茉莉|薄荷|洛神花|金银花|决明子|荷叶|薏米|酸枣仁|乌梅|梨|"
    "黄芪|甘草|紫苏|蒲公英|酸梅|银耳|山药|红豆|黑豆|小米"
)
_DRINK_RE = re.compile(
    r"(?:温热的?|温的?|热的?)?(?:白开水|温白开|开水|温水|白水|牛奶|鲜奶|豆浆|小米粥|热粥)|"
    rf"(?:{_TEA_INGREDIENT})(?:(?:[、和与配加]|搭配)?(?:{_TEA_INGREDIENT})){{0,3}}"
    r"(?:(?:煮|泡|冲|沏)(?:成|的)?)?(?:温|热|清)?(?:花茶|温饮|茶饮|饮品|豆浆|茶|饮|水|汤|粥)|"
    r"清茶|淡茶|花草茶|花茶|白茶|绿茶|红茶|乌龙茶|普洱茶|无咖啡因茶|代用茶"
)
_OTHER_TEA_RE = re.compile(
    r"(?:喝|抿|泡|煮|沏|冲)(?:上|了)?一?(?:点|些|杯|壶|碗)?(?:温热的?|热的?|温的?)?"
    r"((?:(?!以及|搭配|[和与或再])[\u3400-\u9FFF]){1,7}?(?:花茶|温饮|茶饮|清饮|茶))"
)
_DRINK_USED_AS_BATH_RE = re.compile(r"^(?:来|用来)?(?:泡(?:一?下|泡)?脚|足浴|热敷|温敷|洗脚|冲洗)")

_LORE_RE = re.compile(
    r"起居有常|顺时养生|顺应(?:节气|四时)|四时养生|药食同源|子午流注|春生夏长|秋收冬藏|"
    r"五音(?:调神|养生|伴眠|疗法|情志)|养生资讯|春捂秋冻|食养|五志六色|五志过极|五脏六腑|经络理论|"
    r"冬藏(?:养生)?|春养阳|秋冬养阴|调息养神|动静结合|恬淡虚无|饮食有节"
)
_TCM_SOURCE_RE = re.compile(
    r"《[^》]{0,12}(?:黄帝内经|灵枢|素问|遵生八笺|老老恒言|养性延命录|本草纲目|伤寒论|金匮要略|千金方)[^》]{0,15}》|"
    r"黄帝内经|本草纲目|遵生八笺"
)

# 标题关键词 -> 标准 12 张动作卡种子编码映射
_TITLE_TO_ACTION_CODE: tuple[tuple[tuple[str, ...], str], ...] = (
    (("四七八", "4-7-8", "4－7－8", "4–7–8"), "AC-BREATHE-478"),
    (("内关",), "AC-ACU-NEIGUAN"),
    (("神门",), "AC-ACU-SHENMEN"),
    (("太冲",), "AC-ACU-TAICHONG"),
    (("足三里",), "AC-ACU-ZUSANLI"),
    (("太阳穴",), "AC-ACU-TAIYANG"),
    (("八段锦", "双手托天", "两手托天"), "AC-EX-BADUANJIN-SHUANGSHOU"),
    (("泡脚", "足浴"), "AC-EX-FOOTBATH-EVENING"),
    (("陈皮",), "AC-FOOD-CHENPI-WARM"),
    (("小米粥", "热粥"), "AC-FOOD-PORRIDGE-ROUTINE"),
    (("五音",), "AC-MUSIC-WUYIN-JUE"),
    (("艾灸", "温灸"), "AC-MOXA-INFO-BASICS"),
)


def _resolve_action_card_code(title: str, fallback_code: str | None = None) -> str | None:
    for keywords, code in _TITLE_TO_ACTION_CODE:
        if any(kw in title for kw in keywords):
            return code
    if fallback_code and fallback_code == "AC-BREATHE-478" and "呼吸" in title:
        return fallback_code
    return None


def _eligible_clauses(clauses: list[str]) -> list[str]:
    """过滤否定/禁忌与用户复述子句，并列片段承接排除态，直到白泽提出正向建议。"""
    kept: list[str] = []
    carries_exclusion = False
    for clause in clauses:
        if _REJECTION_RE.search(clause) or _RECOUNTING_RE.search(clause):
            carries_exclusion = True
        elif _AFFIRMATIVE_RE.search(clause) or _TCM_SOURCE_RE.search(clause) or _LORE_RE.search(clause):
            carries_exclusion = False
        if not carries_exclusion:
            kept.append(clause)
    return kept


def _extract_drinks(clause: str, taboos: list[str]) -> list[str]:
    known = list(_DRINK_RE.finditer(clause))
    contextual = []
    for match in _OTHER_TEA_RE.finditer(clause):
        span = match.span(1)
        overlaps = [k for k in known if k.start() <= span[1] and span[0] <= k.end()]
        if not overlaps or (
            len(overlaps) == 1 and span[0] < overlaps[0].start() and span[1] == overlaps[0].end()
        ):
            contextual.append((span[0], span[1], match.group(1)))

    remaining_known = [
        (k.start(), k.end(), k.group(0))
        for k in known
        if not any(c_start <= k.start() < c_end for c_start, c_end, _ in contextual)
    ]
    combined = sorted(remaining_known + contextual, key=lambda x: x[0])

    results: list[str] = []
    for _start, end, name in combined:
        if any(taboo.lower() in name.lower() for taboo in taboos):
            continue
        if _DRINK_USED_AS_BATH_RE.search(clause[end:].lstrip()):
            continue
        results.append(name)
    return results


def extract_tcm_guidance(
    reply_text: str,
    *,
    user_text: str = "",
    ignore_foods: list[str] | None = None,
    safety_intercepted: bool = False,
    recommended_action_card_code: str | None = None,
) -> list[TcmGuidanceItem]:
    """从白泽本次回复文本中抽取结构化中医建议（action / drink / lore）与逐字原句。"""
    if safety_intercepted:
        return []
    content = (reply_text or "").strip()
    if not content:
        return []

    clean_user = (user_text or "").strip()
    if clean_user and content.startswith(f"我听到了：{clean_user}。"):
        content = content[len(f"我听到了：{clean_user}。"):].strip()
    if not content:
        return []

    taboos = [t.strip() for t in (ignore_foods or []) if t and t.strip()]
    collected: list[TcmGuidanceItem] = []

    for raw_sentence in _SENTENCE_SPLIT_RE.split(content):
        sentence = _LIST_MARKER_RE.sub("", raw_sentence.strip()).strip()
        if not sentence:
            continue
        clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(sentence) if c.strip()]
        eligible = _eligible_clauses(clauses)
        if not eligible:
            continue

        for clause in eligible:
            # 1. 穴位候选（排除 太阳灯 等非穴位后缀，非“穴”字结尾须有上下文支撑）
            raw_points = [
                m
                for m in _POINT_RE.finditer(clause)
                if m.group(0).endswith("穴") or not _POINT_BAD_SUFFIX_RE.search(clause[m.end():])
            ]
            points_in_context = len(raw_points) > 1 or bool(_POINT_CONTEXT_RE.search(clause))
            points = [m for m in raw_points if m.group(0).endswith("穴") or points_in_context]

            # 2. 动作候选（若仅是紧邻穴位前的“按揉/轻揉”修饰动词则不重复单列）
            movements = []
            for m in _ACTION_RE.finditer(clause):
                if _MASSAGE_RE.match(m.group(0)) and any(
                    p.start() >= m.end() and _POINT_LEAD_RE.match(clause[m.end():p.start()].strip())
                    for p in points
                ):
                    continue
                movements.append(m)

            actions = sorted(points + movements, key=lambda m: m.start())
            for act in actions:
                title = act.group(0)
                code = _resolve_action_card_code(title, recommended_action_card_code)
                collected.append(
                    TcmGuidanceItem(
                        category="action",
                        title=title,
                        quote=clause,
                        action_card_code=code,
                    )
                )

            # 3. 茶饮与温饮（已排除忌口与泡脚食材）
            for drink in _extract_drinks(clause, taboos):
                code = _resolve_action_card_code(drink)
                collected.append(
                    TcmGuidanceItem(
                        category="drink",
                        title=drink,
                        quote=clause,
                        action_card_code=code,
                    )
                )

        # 4. 中医养生知识 / 典籍引用
        lore_hits: list[tuple[str, str]] = []
        for clause in eligible:
            for m in _LORE_RE.finditer(clause):
                lore_hits.append((m.group(0), clause))
        if lore_hits:
            for title, clause in lore_hits:
                quote = sentence if len(eligible) == len(clauses) else clause
                collected.append(
                    TcmGuidanceItem(
                        category="lore",
                        title=title,
                        quote=quote,
                        action_card_code=_resolve_action_card_code(title),
                    )
                )
        else:
            for clause in eligible:
                for m in _TCM_SOURCE_RE.finditer(clause):
                    quote = sentence if len(eligible) == len(clauses) else clause
                    collected.append(
                        TcmGuidanceItem(
                            category="lore",
                            title=m.group(0),
                            quote=quote,
                            action_card_code=None,
                        )
                    )

    # 按 (category, title) 去重并按 action -> drink -> lore 稳定输出
    seen: set[tuple[str, str]] = set()
    unique: list[TcmGuidanceItem] = []
    for item in collected:
        key = (item.category, item.title)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)

    order = {"action": 0, "drink": 1, "lore": 2}
    unique.sort(key=lambda item: order[item.category])
    return unique
