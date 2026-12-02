package com.baize.app.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp

/**
 * 严格对齐「水彩宣纸底图 + 清透毛玻璃」全局视觉规范：
 * 全站偏冷青黛色系，禁用纯黑、米色边框与褐色文字；唯一实心色块为 #2F7F96 主按钮。
 */
object BaizeColors {
    // 水彩三主色
    val BiQing = Color(0xFF5CB5CE)       // 碧青 RGB(92, 181, 206)
    val ShiQing = Color(0xFF7BCFA6)      // 石青 RGB(123, 207, 166)
    val ShiYangJin = Color(0xFFF4ACAC)   // 十样锦 RGB(244, 172, 172)
    val BgFallback = Color(0xFFF4F7F5)   // 浅底防露白

    // 文字与图标层级（全站不用纯黑）
    val InkPrimary = Color(0xFF45465E)   // 青黛：标题、主问候、正文
    val InkSecondary = Color(0xFF4E5870) // 次级正文段落
    val InkMuted = Color(0xFF5F6D82)     // 菘蓝灰：说明文字、免责、未选中导航
    val NavSelected = Color(0xFF34364B)  // 仅用于底部栏选中态

    // 强调色与功能色（去深绿、去亮红，统一收敛为清雅雾蓝灰与浅绛灰）
    val AccentText = Color(0xFF3E5970)   // 雾蓝黛：可点击文字、状态文案
    val AccentIcon = Color(0xFF58748C)   // 清雅线性图标色
    val TealAction = Color(0xFF4A657D)   // 低饱和雾蓝灰操作色（替代原深绿）
    val RoseTag = Color(0xFF8A6A74)      // 低饱和灰粉标签
    val CinnabarSeal = Color(0xFF8A656E) // 低饱和绛灰印（彻底去除刺眼亮红）
    val SealBorder = Color(0xFFD8C2C8)   // 柔和细边
    val GoldAccent = Color(0xFF4A657D)   // 统一收敛至雾蓝灰操作色

    // 分隔线与冷蓝灰阴影基色
    val HairlineDivider = Color(0x224A657D)
    val ShadowCoolBlue = Color(0xFF365068)
    val SwitchOffDot = Color(0xFFB8C2CC)

    // 毛玻璃填充与极弱描边（大幅弱化白框感，保持通透干净）
    val GlassFill = Color(0x6EFFFFFF)
    val GlassBorder = Color(0x52FFFFFF)
    val GlassTopHighlight = Color(0x66FFFFFF)

    val GlassStrongFill = Color(0xCCFFFFFF)
    val GlassStrongBorder = Color(0x66FFFFFF)

    val GlassTealFill = Color(0x2278A8C8)
    val GlassTealBorder = Color(0x2E78A8C8)

    val GlassJadeFill = Color(0x248CC4B8)
    val GlassJadeBorder = Color(0x2E8CC4B8)

    val GlassPinkFill = Color(0x28E8B8C0)
    val GlassPinkBorder = Color(0x36E8B8C0)

    // 兼容旧引用别名
    val FrostedCard = GlassFill
    val FrostedCardPure = GlassFill
    val FrostedBorder = GlassBorder
    val FrostedJadeTint = GlassJadeFill
    val FrostedLotusTint = GlassPinkFill
    val XuanZhiWarm = BgFallback

    // 五志化六色标准枚举色（星野与情绪标签专用）
    val ColorDanzhu = Color(0xFFE05A54)     // 喜 · 丹朱色
    val ColorHupo = Color(0xFFE5A93B)       // 思 · 琥珀黄
    val ColorShuangyue = Color(0xFFDCE6F2)  // 忧 · 霜月白
    val ColorCangdai = Color(0xFF4CA89B)    // 怒 · 苍黛青
    val ColorXuanming = Color(0xFF4A6FA5)   // 恐 · 玄冥蓝
    val ColorWenyu = Color(0xFF7AD3B0)      // 和 · 温玉莹
}

private val LightColors = lightColorScheme(
    primary = BaizeColors.TealAction,
    onPrimary = Color.White,
    primaryContainer = BaizeColors.GlassTealFill,
    onPrimaryContainer = BaizeColors.InkPrimary,
    secondary = BaizeColors.ShiQing,
    onSecondary = BaizeColors.InkPrimary,
    tertiary = BaizeColors.RoseTag,
    background = BaizeColors.BgFallback,
    onBackground = BaizeColors.InkPrimary,
    surface = Color(0xC2FFFFFF),
    onSurface = BaizeColors.InkPrimary,
    onSurfaceVariant = BaizeColors.InkMuted,
    outline = BaizeColors.GlassBorder
)

/**
 * 全站统一使用衬线体（宋刻书卷气）：
 * 仅标题与选中项使用 SemiBold(600)，其余均使用 Normal(400)；标题拉开字距，正文靠宽行高舒展。
 */
val BaizeTypography = Typography(
    headlineLarge = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 24.sp,
        lineHeight = 32.sp,
        letterSpacing = 0.10.em
    ),
    headlineMedium = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 18.sp,
        lineHeight = 28.sp,
        letterSpacing = 0.12.em
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.Normal,
        fontSize = 18.sp,
        lineHeight = 28.sp,
        letterSpacing = 0.05.em
    ),
    bodyLarge = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.Normal,
        fontSize = 15.sp,
        lineHeight = 28.sp
    ),
    bodyMedium = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 25.sp
    ),
    labelLarge = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 20.sp
    ),
    labelSmall = TextStyle(
        fontFamily = FontFamily.Serif,
        fontWeight = FontWeight.Normal,
        fontSize = 12.sp,
        lineHeight = 18.sp
    )
)

@Composable
fun BaiZeTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = LightColors,
        typography = BaizeTypography,
        content = content
    )
}
