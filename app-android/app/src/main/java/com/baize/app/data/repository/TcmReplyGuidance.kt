package com.baize.app.data.repository

import com.baize.app.core.network.RedFlagDetector
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.TcmGuidanceItemDto

internal object TcmReplyGuidance {
    private val sentenceEnd = Regex("(?<=[。！？!?；;\n])")
    private val clauseEnd = Regex("[，,：:]|(?=(?:但(?:是)?|不过|而是|但要|改(?:喝|用)|换(?:成|喝)))")
    private val listMarker = Regex("^(?:[0-9]+[.、)）]|[-*•]+)\\s*")
    private val recounting = Regex("^(?:你(?:刚才|刚刚|之前|上次)?(?:说|提到|问到|什么时候)|我听到)")
    private val rejection = Regex("不建议|不推荐|不用|不要|不必|不宜|不能|不可|不适合|没必要|避免|别(?:再|做|喝|饮|吃|练|按|揉|用|泡|拉|热敷|温敷|散步)|先别|^别|暂停|禁忌|禁止|才怪")
    private val affirmative = Regex("可以|也可|建议|推荐|不妨|试试|试着|适合|的话就|换成|换喝|改喝|改用|就好|就行|也行|也好|可选")
    private const val massage = "按揉|按摩|轻揉|轻按|揉按|点按|点揉|按压|缓揉|顶按|揉一揉|按一按"
    private val actionMention = Regex(
        "(?:四七八|4[-－–]7[-－–]8)[ -]?(?:慢)?呼吸(?:练习)?|腹式呼吸|慢呼吸|深呼吸|呼吸练习|慢慢呼气|" +
            "两手托天理三焦|左右开弓似射雕|摇头摆尾去心火|八段锦|六字诀|太极拳?|五禽戏|易筋经|" +
            "(?:肩颈|肩背|颈部)?拉伸|伸展|舒展(?:身体|筋骨|肩颈)?|伸(?:一?下)?懒腰|" +
            "散散步|散步|走一走|走几分钟|热敷|温敷|泡(?:一?下)?脚|足浴|晒(?:一?下)?太阳|" +
            "按摩穴位|搓热(?:双手|手掌|掌心|足底)|摩腹|揉腹|拍打经络|刮痧|艾灸|拔罐|" +
            "手机(?:屏幕)?调暗|灯光调暗|调暗(?:灯光|屏幕)|$massage"
    )
    private const val points =
        "神门|内关|太冲|涌泉|风池|合谷|三阴交|足三里|百会|印堂|劳宫|迎香|天突|云门|膻中|期门|" +
            "中脘|天枢|气海|关元|尺泽|血海|阴陵泉|风府|大椎|肩井|天宗|肺俞|心俞|膈俞|肝俞|脾俞|肾俞|" +
            "命门|八髎|曲池|外关|环跳|委中|承山|昆仑|列缺|攒竹|鱼腰|四白|太溪|照海|丰隆|阳陵泉|支沟"
    private val pointMention = Regex("(?:$points)(?:穴)?|(?:太阳|人中)穴")
    private val massageTerm = Regex(massage)
    private val pointContext = Regex("穴位|经络|点穴|取穴|按摩|按|揉|推拿|艾灸")
    private val pointLead = Regex("(?:一下|一会儿)?(?:自己的?|手腕的?|足底的?|前臂的?|后颈的?|脚背的?|两侧的?)?")
    private const val teaIngredient =
        "陈皮|玫瑰花?|红枣|枸杞|桂圆|百合|莲子|菊花|桑叶|桑葚|麦冬|大麦|山楂|生姜|姜枣|姜|" +
            "蜂蜜|柠檬|桂花|茉莉|薄荷|洛神花|金银花|决明子|荷叶|薏米|酸枣仁|乌梅|梨|" +
            "黄芪|甘草|紫苏|蒲公英|酸梅|银耳|山药|红豆|黑豆"
    private val drinkMention = Regex(
        "(?:温热的?|温的?|热的?)?(?:白开水|温白开|开水|温水|白水|牛奶|鲜奶|豆浆)|" +
            "(?:$teaIngredient)(?:(?:[、和与配加]|搭配)?(?:$teaIngredient)){0,3}" +
            "(?:(?:煮|泡|冲|沏)(?:成|的)?)?(?:温|热)?(?:花茶|温饮|茶饮|饮品|豆浆|茶|饮|水|汤)|" +
            "清茶|淡茶|花草茶|花茶|白茶|绿茶|红茶|乌龙茶|普洱茶|无咖啡因茶|代用茶"
    )
    private val otherTea = Regex(
        "(?:喝|抿|泡|煮|沏|冲)(?:上|了)?一?(?:点|些|杯|壶)?(?:温热的?|热的?|温的?)?" +
            "((?:(?!以及|搭配|[和与或再])[\\u3400-\\u9FFF]){1,7}?(?:花茶|温饮|茶饮|茶))"
    )
    private val pointWordSuffix = Regex("^[灯门窗节]")
    private val drinkUsedAsIngredient = Regex("^(?:来|用来)?(?:泡(?:一?下)?脚|足浴|热敷|温敷|洗脚|冲洗)")
    private val loreMention = Regex(
        "起居有常|顺时养生|顺应(?:节气|四时)|四时养生|药食同源|子午流注|春生夏长|秋收冬藏|" +
            "五音(?:调神|养生|伴眠|疗法)|养生资讯|春捂秋冻|食养|五志六色|五脏六腑|经络理论|" +
            "冬藏(?:养生)?|春养阳|秋冬养阴|调息养神|动静结合"
    )
    private val tcmSource = Regex(
        "《[^》]{0,12}(?:黄帝内经|灵枢|素问|遵生八笺|老老恒言|养性延命录|本草纲目|伤寒论|金匮要略|千金方)[^》]{0,15}》|" +
            "黄帝内经|本草纲目|遵生八笺|中医(?:的|里|养生|讲|说|认为|常说|提到|角度|理论)"
    )
    private val categories = listOf("action", "drink", "lore")

    fun extract(messages: List<MessageUi>, sessionId: String, ignoredFoods: List<String>): List<TcmGuidanceItemDto> {
        val reply = messages.lastOrNull()?.takeIf {
            it.sessionId == sessionId && it.role == "assistant" && it.sendStatus == "sent" &&
                !it.isSafetyAlert && !RedFlagDetector.isRedFlag(it.content)
        } ?: return emptyList()
        val userText = messages.dropLast(1).lastOrNull { it.role == "user" && it.sessionId == sessionId }
            ?.content?.trim().orEmpty()
        // 封板后端的固定开头照抄了用户原话。
        val content = if (userText.isNotBlank()) reply.content.removePrefix("我听到了：$userText。") else reply.content
        val taboos = ignoredFoods.map(String::trim).filter(String::isNotEmpty)
        val items = mutableListOf<TcmGuidanceItemDto>()
        val card = reply.actionCard

        fun add(category: String, topic: String, quote: String, actionCardId: String? = null) {
            items += TcmGuidanceItemDto(
                id = "tcm-" + reply.id + "-" + category + "-" + Integer.toHexString(topic.hashCode()),
                tabCategory = category,
                title = topic,
                tagText = "回复原句",
                body = quote,
                actionCardIdOrCode = actionCardId,
                hasFiveToneEntry = topic.startsWith("五音"),
                hasWellnessArticleEntry = topic == "养生资讯"
            )
        }

        for (rawSentence in content.split(sentenceEnd)) {
            val sentence = rawSentence.trim().replaceFirst(listMarker, "").trim()
            val clauses = sentence.split(clauseEnd).map(String::trim).filter(String::isNotEmpty)
            val mentions = eligibleClauses(clauses)
            for (clause in mentions) {
                val pointCandidates = pointMention.findAll(clause).filterNot { candidate ->
                    !candidate.value.endsWith("穴") &&
                        pointWordSuffix.containsMatchIn(clause.substring(candidate.range.last + 1))
                }.toList()
                val pointsInContext = pointCandidates.size > 1 || pointContext.containsMatchIn(clause)
                val points = pointCandidates.filter { it.value.endsWith("穴") || pointsInContext }
                val movements = actionMention.findAll(clause).filterNot { action ->
                    massageTerm.matches(action.value) && points.any { point ->
                        point.range.first > action.range.last &&
                            pointLead.matches(clause.substring(action.range.last + 1, point.range.first))
                    }
                }
                val actions = (points.asSequence() + movements).sortedBy { it.range.first }.toList()
                actions.forEach { action ->
                    val cardId = card?.takeIf { it.title.contains(action.value.removeSuffix("穴")) }?.id
                    add("action", action.value, clause, cardId)
                }
                if (card != null && card.title.isNotBlank() && card.title in clause &&
                    actions.none { it.value in card.title }
                ) {
                    add("action", card.title, clause, card.id)
                }

                drinkTopics(clause, taboos).forEach { drink -> add("drink", drink, clause) }
            }

            val loreTopics = mentions.flatMap { clause -> loreMention.findAll(clause).map { it.value to clause }.toList() }
            if (loreTopics.isNotEmpty()) {
                loreTopics.forEach { (topic, clause) ->
                    add("lore", topic, if (mentions.size == clauses.size) sentence else clause)
                }
            } else {
                mentions.forEach { clause ->
                    tcmSource.findAll(clause).forEach { source ->
                        add("lore", source.value, if (mentions.size == clauses.size) sentence else clause)
                    }
                }
            }
        }
        val uniqueItems = items.distinctBy { it.tabCategory to it.title }
        return categories.flatMap { category -> uniqueItems.filter { it.tabCategory == category } }
    }

    private fun drinkTopics(clause: String, taboos: List<String>): List<String> {
        val known = drinkMention.findAll(clause).mapNotNull { it.groups[0] }.toList()
        val contextual = otherTea.findAll(clause).mapNotNull { it.groups[1] }.filter { candidate ->
            val overlaps = known.filter { it.range.first <= candidate.range.last && candidate.range.first <= it.range.last }
            overlaps.isEmpty() || overlaps.size == 1 && candidate.range.first < overlaps.single().range.first &&
                candidate.range.last == overlaps.single().range.last
        }.toList()
        // 一杯茶只对应一个名称，同一位置优先保留原文中完整的名称。
        val remainingKnown = known.filterNot { item -> contextual.any { item.range.first in it.range } }
        return (remainingKnown + contextual).sortedBy { it.range.first }.filter { drink ->
            taboos.none { drink.value.contains(it, ignoreCase = true) } &&
                !drinkUsedAsIngredient.containsMatchIn(clause.substring(drink.range.last + 1).trimStart())
        }.map { it.value }
    }

    private fun eligibleClauses(clauses: List<String>): List<String> {
        var carriesExclusion = false
        return clauses.filter { clause ->
            // 并列片段承接上一分句的否定或复述，直到白泽提出自己的建议。
            if (rejection.containsMatchIn(clause) || recounting.containsMatchIn(clause)) {
                carriesExclusion = true
            } else if (affirmative.containsMatchIn(clause) || tcmSource.containsMatchIn(clause)) {
                carriesExclusion = false
            }
            !carriesExclusion
        }
    }
}
