package com.baize.app.ui.components

import android.graphics.BlurMaskFilter
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.imageResource
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.baize.app.R
import com.baize.app.core.auth.TokenManager
import com.baize.app.ui.theme.BaizeColors
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * 玻璃体系五种枚举：
 * - Default (.glass)：40%白 + 72%白边 + 顶部内高光
 * - Teal (.glass-teal)：碧青 14%底 + 34%边
 * - Jade (.glass-jade)：石青 17%底 + 42%边
 * - Pink (.glass-pink)：十样锦 20%底 + 52%边
 * - Strong (.glass-strong)：76%白 + 80%白边（弹窗/下拉菜单）
 */
enum class GlassStyle {
    Default, Teal, Jade, Pink, Strong
}

data class BackdropGlassSpec(
    val rootWidthPx: Int = 0,
    val rootHeightPx: Int = 0,
    val blurredSaturatedBitmap: ImageBitmap? = null
)

val LocalBackdropGlass = compositionLocalOf { BackdropGlassSpec() }

/**
 * 全屏铺底：严格按原版算法去字、轻度虚化、上下延展的「碧青 -> 石青 -> 十样锦」水彩宣纸底图。
 * 不叠加任何额外灰白遮罩，并向子组件提供对齐视口坐标的 blur(18px) + saturate(1.25) 底图采样源。
 */
@Composable
fun LingjingWatercolorBackground(
    modifier: Modifier = Modifier,
    content: @Composable BoxScope.() -> Unit
) {
    var rootSize by remember { mutableStateOf(IntSize.Zero) }
    val blurredBitmap = ImageBitmap.imageResource(id = R.drawable.bg_lingjing_glass)

    CompositionLocalProvider(
        LocalBackdropGlass provides BackdropGlassSpec(
            rootWidthPx = rootSize.width,
            rootHeightPx = rootSize.height,
            blurredSaturatedBitmap = blurredBitmap
        ),
        LocalContentColor provides BaizeColors.InkPrimary
    ) {
        Box(
            modifier = modifier
                .fillMaxSize()
                .background(BaizeColors.BgFallback)
                .onGloballyPositioned { rootSize = it.size }
        ) {
            Image(
                painter = painterResource(id = R.drawable.bg_lingjing),
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize()
            )
            content()
        }
    }
}

/**
 * 核心毛玻璃绘制修饰符：
 * 1. 外投极淡冷蓝灰阴影 rgb(54, 94, 120 / 0.08 或 0.16)
 * 2. 实时按屏幕坐标对齐绘制 blur(18px) + saturate(1.25) 的水彩底图切片（渗出鲜润水彩底色）
 * 3. 铺设 40% 薄白或 14%~20% 染色层
 * 4. 绘制 1px 边缘反光细边 + 顶部 1px 内侧高光
 */
@Composable
fun Modifier.baizeGlass(
    style: GlassStyle = GlassStyle.Default,
    cornerRadius: Dp = 16.dp
): Modifier {
    val spec = LocalBackdropGlass.current
    val density = LocalDensity.current
    var posInRoot by remember { mutableStateOf(Offset.Zero) }

    val (fillColor, borderColor, hasTopInnerHighlight, shadowAlpha, shadowBlurDp, shadowOffsetYDp) = when (style) {
        GlassStyle.Default -> GlassTokens(
            BaizeColors.GlassFill, BaizeColors.GlassBorder, true, 0.08f, 18.dp, 6.dp
        )
        GlassStyle.Teal -> GlassTokens(
            BaizeColors.GlassTealFill, BaizeColors.GlassTealBorder, false, 0.06f, 14.dp, 4.dp
        )
        GlassStyle.Jade -> GlassTokens(
            BaizeColors.GlassJadeFill, BaizeColors.GlassJadeBorder, false, 0.06f, 14.dp, 4.dp
        )
        GlassStyle.Pink -> GlassTokens(
            BaizeColors.GlassPinkFill, BaizeColors.GlassPinkBorder, false, 0.06f, 14.dp, 4.dp
        )
        GlassStyle.Strong -> GlassTokens(
            BaizeColors.GlassStrongFill, BaizeColors.GlassStrongBorder, true, 0.16f, 26.dp, 10.dp
        )
    }

    val radiusPx = with(density) { cornerRadius.toPx() }
    val strokePx = with(density) { 1.dp.toPx() }
    val blurPx = with(density) { shadowBlurDp.toPx() }
    val offsetYPx = with(density) { shadowOffsetYDp.toPx() }
    val shape = RoundedCornerShape(cornerRadius)

    return this
        .onGloballyPositioned { posInRoot = it.positionInRoot() }
        .drawBehind {
            if (shadowAlpha > 0f && size.width > 2f && size.height > 2f) {
                drawIntoCanvas { canvas ->
                    val paint = Paint().also { p ->
                        val fw = p.asFrameworkPaint()
                        fw.isAntiAlias = true
                        fw.color = android.graphics.Color.argb(
                            (shadowAlpha * 255).roundToInt(),
                            54, 94, 120
                        )
                        if (blurPx > 0.5f) {
                            fw.maskFilter = BlurMaskFilter(blurPx, BlurMaskFilter.Blur.NORMAL)
                        }
                    }
                    canvas.drawRoundRect(
                        left = 0f,
                        top = offsetYPx,
                        right = size.width,
                        bottom = size.height + offsetYPx,
                        radiusX = radiusPx,
                        radiusY = radiusPx,
                        paint = paint
                    )
                }
            }
        }
        .clip(shape)
        .drawWithContent {
            // 1. 采样对齐视口的 blur(18px) + saturate(1.25) 水彩底图
            val bmp = spec.blurredSaturatedBitmap
            if (bmp != null && spec.rootWidthPx > 0 && spec.rootHeightPx > 0) {
                val scale = max(
                    spec.rootWidthPx.toFloat() / bmp.width.toFloat(),
                    spec.rootHeightPx.toFloat() / bmp.height.toFloat()
                )
                val scaledW = bmp.width * scale
                val scaledH = bmp.height * scale
                val cropLeft = (scaledW - spec.rootWidthPx) * 0.5f
                val cropTop = (scaledH - spec.rootHeightPx) * 0.5f

                val srcX = ((posInRoot.x + cropLeft) / scale).roundToInt().coerceIn(0, bmp.width - 1)
                val srcY = ((posInRoot.y + cropTop) / scale).roundToInt().coerceIn(0, bmp.height - 1)
                val srcW = (size.width / scale).roundToInt().coerceAtLeast(1).coerceAtMost(bmp.width - srcX)
                val srcH = (size.height / scale).roundToInt().coerceAtLeast(1).coerceAtMost(bmp.height - srcY)

                drawImage(
                    image = bmp,
                    srcOffset = IntOffset(srcX, srcY),
                    srcSize = IntSize(srcW, srcH),
                    dstOffset = IntOffset.Zero,
                    dstSize = IntSize(size.width.roundToInt(), size.height.roundToInt())
                )
            }

            // 2. 铺薄玻璃底色（40% 白 或 14%~20% 三色染色）
            drawRect(color = fillColor)

            // 3. 顶部 1px 白色内侧高光（inset 0 1px 0 rgba(255,255,255,0.70)）
            if (hasTopInnerHighlight) {
                drawLine(
                    color = BaizeColors.GlassTopHighlight,
                    start = Offset(radiusPx * 0.55f, strokePx * 1.1f),
                    end = Offset(size.width - radiusPx * 0.55f, strokePx * 1.1f),
                    strokeWidth = strokePx
                )
            }

            // 4. 绘制内部文字与图标
            drawContent()

            // 5. 1px 玻璃边缘反光描边
            drawRoundRect(
                color = borderColor,
                topLeft = Offset(strokePx * 0.5f, strokePx * 0.5f),
                size = Size(
                    (size.width - strokePx).coerceAtLeast(0f),
                    (size.height - strokePx).coerceAtLeast(0f)
                ),
                cornerRadius = CornerRadius(radiusPx, radiusPx),
                style = Stroke(width = strokePx)
            )
        }
}

private data class GlassTokens(
    val fill: Color,
    val border: Color,
    val topHighlight: Boolean,
    val shadowAlpha: Float,
    val shadowBlur: Dp,
    val shadowOffsetY: Dp
)

/**
 * 清透毛玻璃卡片容器（默认圆角 16dp，禁止内部再叠实心白块）。
 */
@Composable
fun FrostedJadeCard(
    modifier: Modifier = Modifier,
    cornerRadius: Dp = 16.dp,
    style: GlassStyle = GlassStyle.Default,
    containerColor: Color = Color.Unspecified,
    onClick: (() -> Unit)? = null,
    contentPadding: PaddingValues = PaddingValues(16.dp),
    content: @Composable ColumnScope.() -> Unit
) {
    // 兼容按颜色自动推断染色玻璃类型
    val resolvedStyle = when {
        style != GlassStyle.Default -> style
        containerColor == BaizeColors.GlassTealFill -> GlassStyle.Teal
        containerColor == BaizeColors.GlassJadeFill -> GlassStyle.Jade
        containerColor == BaizeColors.GlassPinkFill -> GlassStyle.Pink
        containerColor == BaizeColors.GlassStrongFill -> GlassStyle.Strong
        else -> GlassStyle.Default
    }
    val clickMod = if (onClick != null) {
        Modifier.clickable(
            interactionSource = remember { MutableInteractionSource() },
            indication = null,
            onClick = onClick
        )
    } else Modifier

    Column(
        modifier = modifier
            .baizeGlass(style = resolvedStyle, cornerRadius = cornerRadius)
            .then(clickMod)
            .padding(contentPadding),
        content = content
    )
}

/**
 * 右上角清透玻璃朱砂小方印（40×40dp，圆角 10dp，#EBA1AE 细边，#D80835 宋刻字）。
 */
@Composable
fun CinnabarSealStamp(
    char: String = "灵",
    onClick: (() -> Unit)? = null
) {
    val shape = RoundedCornerShape(10.dp)
    Box(
        modifier = Modifier
            .size(38.dp)
            .baizeGlass(style = GlassStyle.Default, cornerRadius = 10.dp)
            .border(1.dp, BaizeColors.SealBorder, shape)
            .let { if (onClick != null) it.clickable { onClick() } else it },
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = char,
            color = BaizeColors.CinnabarSeal,
            fontFamily = FontFamily.Serif,
            fontWeight = FontWeight.Normal,
            fontSize = 15.sp
        )
    }
}

/**
 * 灵兽舞台后方柔和十样锦-碧青径向光晕（直径 216dp，#F4ACAC48 -> #5CB5CE1F -> transparent）。
 */
@Composable
fun BaizeStageAura(
    modifier: Modifier = Modifier,
    content: @Composable BoxScope.() -> Unit
) {
    Box(modifier = modifier, contentAlignment = Alignment.Center) {
        Canvas(modifier = Modifier.size(220.dp)) {
            drawCircle(
                brush = Brush.radialGradient(
                    0.0f to Color(0x48F4ACAC),
                    0.48f to Color(0x1F5CB5CE),
                    0.74f to Color.Transparent
                ),
                radius = size.minDimension * 0.5f
            )
        }
        content()
    }
}

/**
 * 2D 平面灵兽白泽统一形象组件（全程保持唯一纯净造型：固定灵眸、全程无嘴，取消其余差分造型）。
 */
@Composable
fun BaizeAvatar2D(
    expression: String = "calm",
    modifier: Modifier = Modifier
) {
    val resId = when (expression) {
        "happy" -> R.drawable.baize_happy
        "empathetic" -> R.drawable.baize_empathetic
        "proud" -> R.drawable.baize_proud
        "giggle" -> R.drawable.baize_giggle
        "surprised" -> R.drawable.baize_surprised
        else -> R.drawable.baize_calm
    }
    Image(
        painter = painterResource(id = resId),
        contentDescription = "灵兽白泽",
        contentScale = ContentScale.Fit,
        modifier = modifier
    )
}

/**
 * 零第三方依赖本地/相册/相机图片安全解码渲染组件（自动按 800px 采样防 OOM）。
 */
@Composable
fun UriBitmapImage(
    uriString: String,
    contentDescription: String? = null,
    contentScale: ContentScale = ContentScale.Crop,
    modifier: Modifier = Modifier
) {
    val context = androidx.compose.ui.platform.LocalContext.current
    var imageBitmap by remember(uriString) { mutableStateOf<ImageBitmap?>(null) }

    LaunchedEffect(uriString) {
        imageBitmap = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            runCatching {
                val trimmed = uriString.trim()
                if (trimmed.startsWith("http://", ignoreCase = true) ||
                    trimmed.startsWith("https://", ignoreCase = true) ||
                    trimmed.startsWith("/static/", ignoreCase = true)
                ) {
                    val remoteUrl = com.baize.app.core.network.BaizeRealtimeClient.resolveServerMediaUrl(trimmed)
                        ?: return@runCatching null
                    val req = okhttp3.Request.Builder().url(remoteUrl).build()
                    com.baize.app.core.network.ApiClient.okHttpClient.newCall(req).execute().use { resp ->
                        if (!resp.isSuccessful) return@use null
                        val bytes = resp.body?.bytes() ?: return@use null
                        val opts = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
                        android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
                        var sample = 1
                        while (opts.outWidth / sample > 900 || opts.outHeight / sample > 900) {
                            sample *= 2
                        }
                        val decodeOpts = android.graphics.BitmapFactory.Options().apply { inSampleSize = sample }
                        android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size, decodeOpts)?.asImageBitmap()
                    }
                } else {
                    val uri = android.net.Uri.parse(trimmed)
                    val opts = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    context.contentResolver.openInputStream(uri)?.use {
                        android.graphics.BitmapFactory.decodeStream(it, null, opts)
                    }
                    var sample = 1
                    while (opts.outWidth / sample > 900 || opts.outHeight / sample > 900) {
                        sample *= 2
                    }
                    val decodeOpts = android.graphics.BitmapFactory.Options().apply { inSampleSize = sample }
                    context.contentResolver.openInputStream(uri)?.use {
                        android.graphics.BitmapFactory.decodeStream(it, null, decodeOpts)?.asImageBitmap()
                    }
                }
            }.getOrNull()
        }
    }

    val bmp = imageBitmap
    if (bmp != null) {
        Image(
            bitmap = bmp,
            contentDescription = contentDescription,
            contentScale = contentScale,
            modifier = modifier
        )
    } else {
        Box(
            modifier = modifier.background(Color(0x265CB5CE)),
            contentAlignment = Alignment.Center
        ) {
            BaizeAvatar2D(expression = "calm", modifier = Modifier.fillMaxSize(0.75f))
        }
    }
}

/**
 * 全圆角染色毛玻璃胶囊标签（默认 glass-pink 十样锦，最小高度 40dp，字号 12sp 青黛 #45465E）。
 */
@Composable
fun GuofengPillChip(
    text: String,
    style: GlassStyle = GlassStyle.Pink,
    textColor: Color = BaizeColors.InkPrimary,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    Box(
        modifier = modifier
            .defaultMinSize(minHeight = 38.dp)
            .baizeGlass(style = style, cornerRadius = 999.dp)
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = text,
            color = textColor,
            fontFamily = FontFamily.Serif,
            fontSize = 12.sp,
            fontWeight = FontWeight.Normal,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

/**
 * 卡片内清透碧青分隔细线（1dp rgba(92, 181, 206, 0.20)）。
 */
@Composable
fun BiQingHairline(modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .fillMaxWidth()
            .height(1.dp)
            .background(BaizeColors.HairlineDivider)
    )
}

/**
 * 清透玻璃输入框底板（52%白底 + 80%白边 + 12dp圆角）。
 */
@Composable
fun GlassInputBox(
    modifier: Modifier = Modifier,
    cornerRadius: Dp = 12.dp,
    focused: Boolean = false,
    content: @Composable BoxScope.() -> Unit
) {
    val shape = RoundedCornerShape(cornerRadius)
    val borderColor = if (focused) BaizeColors.BiQing else Color(0xCCFFFFFF)
    val borderWidth = if (focused) 1.8.dp else 1.dp
    Box(
        modifier = modifier
            .clip(shape)
            .background(Color(0x88FFFFFF))
            .border(borderWidth, borderColor, shape),
        content = content
    )
}

/**
 * 全局二级页面统一自适应极简色板（绑定 TokenManager.chatBgModeFlow："pure_white" 纯净白底 vs "subtle_watercolor" 柔雾水彩）。
 * 彻底去边框、去红绿刺眼色、去 AI 廉价套娃感，两套底色下均保持留白通透与优雅高可读性。
 */
data class SubPagePalette(
    val isPureWhite: Boolean,
    val pageBg: Color,
    val cardBg: Color,
    val elevatedBg: Color,
    val chipBg: Color,
    val chipSelectedBg: Color,
    val divider: Color,
    val inkPrimary: Color,
    val inkSecondary: Color,
    val inkMuted: Color,
    val accent: Color,
    val accentSoftBg: Color
)

@Composable
fun rememberSubPagePalette(): SubPagePalette {
    val bgMode by TokenManager.chatBgModeFlow.collectAsState()
    val isWhite = bgMode != "subtle_watercolor"
    return remember(isWhite) {
        if (isWhite) {
            SubPagePalette(
                isPureWhite = true,
                pageBg = Color(0xFFFFFFFF),
                cardBg = Color(0xFFF6F8FA),
                elevatedBg = Color(0xFFFFFFFF),
                chipBg = Color(0xFFF1F5F9),
                chipSelectedBg = Color(0xFFE9EFF5),
                divider = Color(0xFFF1F5F9),
                inkPrimary = Color(0xFF1E293B),
                inkSecondary = Color(0xFF475569),
                inkMuted = Color(0xFF94A3B8),
                accent = Color(0xFF47637C),
                accentSoftBg = Color(0xFFECF1F6)
            )
        } else {
            SubPagePalette(
                isPureWhite = false,
                pageBg = Color(0xF0FAFCFD),
                cardBg = Color(0xCCFFFFFF),
                elevatedBg = Color(0xEBFFFFFF),
                chipBg = Color(0x9EFFFFFF),
                chipSelectedBg = Color(0xD9E4EDF5),
                divider = Color(0x2447637C),
                inkPrimary = Color(0xFF1E293B),
                inkSecondary = Color(0xFF475569),
                inkMuted = Color(0xFF7B8E9D),
                accent = Color(0xFF47637C),
                accentSoftBg = Color(0xB8E6EFF6)
            )
        }
    }
}

/**
 * 全局二级页面统一容器：默认纯白极简，若用户在【洞天 -> 界面外观】选择「柔雾水彩」则铺入极浅柔雾水彩底，全局联动一致。
 */
@Composable
fun SubPageThemeContainer(
    modifier: Modifier = Modifier,
    palette: SubPagePalette = rememberSubPagePalette(),
    content: @Composable BoxScope.(SubPagePalette) -> Unit
) {
    Box(
        modifier = modifier
            .fillMaxSize()
            .background(if (palette.isPureWhite) Color.White else BaizeColors.BgFallback)
    ) {
        if (!palette.isPureWhite) {
            Image(
                painter = painterResource(id = R.drawable.bg_lingjing),
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize()
            )
            // 叠加柔和雾白薄纱，让二级页无论在纯白还是水彩模式下都清爽不花哨
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0xCCFFFFFF))
            )
        }
        content(palette)
    }
}

/**
 * 清新可爱的扁平团子风多情绪小图标（替代丑陋的系统黄脸 Emoji，圆润治愈且无刺眼大红大绿）。
 */
@Composable
fun CuteMoodOrbIcon(
    moodKey: String,
    size: Dp = 26.dp,
    modifier: Modifier = Modifier
) {
    Canvas(modifier = modifier.size(size)) {
        val w = this.size.width
        val h = this.size.height
        val r = w * 0.48f
        val center = Offset(w * 0.5f, h * 0.5f)
        val strokeW = (w * 0.068f).coerceAtLeast(1.8f)
        val faceInk = Color(0xFF3E4C59)

        val bgTint = when (moodKey) {
            "xi", "happy" -> Color(0xFFFFE9D6)    // 暖杏蜜桃（开心，不用大红）
            "si", "focus" -> Color(0xFFFFF3CC)    // 奶酪柔黄（专注）
            "he", "calm" -> Color(0xFFDFF4EC)     // 薄荷青玉（平静）
            "you", "sad" -> Color(0xFFE2ECF9)     // 晴雾浅蓝（低落）
            "nu", "anxious" -> Color(0xFFEBE6FA)  // 薰衣草紫（烦闷）
            else -> Color(0xFFE6EEF4)             // 云雾蓝灰（疲惫/紧绷）
        }

        // 圆润小团子主体与顶部微光点
        drawCircle(color = bgTint, radius = r, center = center)
        drawCircle(
            color = Color.White.copy(alpha = 0.55f),
            radius = r * 0.22f,
            center = Offset(w * 0.34f, h * 0.28f)
        )

        // 柔和粉杏小腮红
        val cheekColor = Color(0x55F09CA8)
        drawCircle(cheekColor, radius = r * 0.15f, center = Offset(w * 0.27f, h * 0.57f))
        drawCircle(cheekColor, radius = r * 0.15f, center = Offset(w * 0.73f, h * 0.57f))

        val stroke = Stroke(width = strokeW, cap = StrokeCap.Round, join = StrokeJoin.Round)

        when (moodKey) {
            "xi", "happy" -> {
                // 弯弯笑眼 + 小弧线笑嘴
                drawArc(faceInk, 200f, 140f, false, Offset(w * 0.27f, h * 0.38f), Size(w * 0.16f, h * 0.14f), style = stroke)
                drawArc(faceInk, 200f, 140f, false, Offset(w * 0.57f, h * 0.38f), Size(w * 0.16f, h * 0.14f), style = stroke)
                drawArc(faceInk, 20f, 140f, false, Offset(w * 0.38f, h * 0.50f), Size(w * 0.24f, h * 0.18f), style = stroke)
            }
            "he", "calm" -> {
                // 舒展圆点灵眸 + 浅浅微笑
                drawCircle(faceInk, radius = strokeW * 0.82f, center = Offset(w * 0.36f, h * 0.44f))
                drawCircle(faceInk, radius = strokeW * 0.82f, center = Offset(w * 0.64f, h * 0.44f))
                drawArc(faceInk, 25f, 130f, false, Offset(w * 0.41f, h * 0.52f), Size(w * 0.18f, h * 0.13f), style = stroke)
            }
            "si", "focus" -> {
                // 专注闪亮圆眼 + 小巧一字认真嘴 + 右上微星芒
                drawCircle(faceInk, radius = strokeW * 0.92f, center = Offset(w * 0.36f, h * 0.45f))
                drawCircle(faceInk, radius = strokeW * 0.92f, center = Offset(w * 0.64f, h * 0.45f))
                drawCircle(Color.White, radius = strokeW * 0.34f, center = Offset(w * 0.34f, h * 0.43f))
                drawCircle(Color.White, radius = strokeW * 0.34f, center = Offset(w * 0.62f, h * 0.43f))
                drawLine(faceInk, Offset(w * 0.44f, h * 0.61f), Offset(w * 0.56f, h * 0.61f), strokeW, StrokeCap.Round)
            }
            "you", "sad" -> {
                // 轻垂无辜眉眼 + 委屈小下弧嘴
                drawCircle(faceInk, radius = strokeW * 0.78f, center = Offset(w * 0.36f, h * 0.47f))
                drawCircle(faceInk, radius = strokeW * 0.78f, center = Offset(w * 0.64f, h * 0.47f))
                drawLine(faceInk.copy(alpha = 0.7f), Offset(w * 0.29f, h * 0.38f), Offset(w * 0.40f, h * 0.35f), strokeW * 0.8f, StrokeCap.Round)
                drawLine(faceInk.copy(alpha = 0.7f), Offset(w * 0.71f, h * 0.38f), Offset(w * 0.60f, h * 0.35f), strokeW * 0.8f, StrokeCap.Round)
                drawArc(faceInk, 205f, 130f, false, Offset(w * 0.41f, h * 0.60f), Size(w * 0.18f, h * 0.12f), style = stroke)
            }
            "nu", "anxious" -> {
                // 鼓鼓小眉头 + 波浪小嘟嘴
                drawCircle(faceInk, radius = strokeW * 0.8f, center = Offset(w * 0.36f, h * 0.46f))
                drawCircle(faceInk, radius = strokeW * 0.8f, center = Offset(w * 0.64f, h * 0.46f))
                drawLine(faceInk, Offset(w * 0.30f, h * 0.35f), Offset(w * 0.41f, h * 0.39f), strokeW * 0.82f, StrokeCap.Round)
                drawLine(faceInk, Offset(w * 0.70f, h * 0.35f), Offset(w * 0.59f, h * 0.39f), strokeW * 0.82f, StrokeCap.Round)
                val p = Path().apply {
                    moveTo(w * 0.39f, h * 0.62f)
                    quadraticBezierTo(w * 0.45f, h * 0.57f, w * 0.50f, h * 0.62f)
                    quadraticBezierTo(w * 0.55f, h * 0.67f, w * 0.61f, h * 0.62f)
                }
                drawPath(p, faceInk, style = stroke)
            }
            else -> {
                // 困倦轻阖眼 + 小圆呼气嘴
                drawArc(faceInk, 20f, 140f, false, Offset(w * 0.28f, h * 0.41f), Size(w * 0.15f, h * 0.10f), style = stroke)
                drawArc(faceInk, 20f, 140f, false, Offset(w * 0.57f, h * 0.41f), Size(w * 0.15f, h * 0.10f), style = stroke)
                drawCircle(faceInk, radius = strokeW * 0.85f, center = Offset(w * 0.50f, h * 0.62f), style = stroke)
            }
        }
    }
}

/**
 * 白泽圆形纯小脑袋头像：彻底去除身体与四肢，仅保留圆润可爱小脑袋居中呈现。
 */
@Composable
fun BaizeHeadAvatar(
    expression: String = "calm",
    size: Dp = 36.dp,
    borderColor: Color = Color(0xFFE5EAF0),
    backgroundColor: Color = Color(0xFFF6F8FB),
    modifier: Modifier = Modifier
) {
    Box(
        modifier = modifier
            .size(size)
            .clip(CircleShape)
            .background(backgroundColor)
            .border(0.7.dp, borderColor, CircleShape),
        contentAlignment = Alignment.Center
    ) {
        Image(
            painter = painterResource(id = R.drawable.baize_head_avatar),
            contentDescription = "白泽",
            contentScale = ContentScale.Fit,
            modifier = Modifier.size(size * 0.88f)
        )
    }
}
