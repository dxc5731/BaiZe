package com.baize.app.feature.diary

import android.graphics.Bitmap
import android.graphics.Canvas as PaperCanvas
import android.graphics.Color as Ink
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.util.LruCache
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.PagerState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.min
import kotlin.math.sin

internal class BookPage(source: Bitmap, photo: Boolean = false) {
    private val pageWidth = if (photo) 1200 else source.width
    private val pageHeight = if (photo) 900 else source.height
    val aspect = pageWidth.toFloat() / pageHeight
    val left: Bitmap
    val right: Bitmap

    init {
        val paper = Bitmap.createBitmap(pageWidth, pageHeight, Bitmap.Config.ARGB_8888)
        val canvas = PaperCanvas(paper)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        val radius = pageHeight * 0.079f
        val bounds = RectF(0f, 0f, pageWidth.toFloat(), pageHeight.toFloat())
        canvas.clipPath(Path().apply { addRoundRect(bounds, radius, radius, Path.Direction.CW) })
        canvas.drawColor(Ink.WHITE)
        // EXIF rotation is applied by AlbumPhotos before fitting the photograph to the paper.
        val scale = min(bounds.width() / source.width, bounds.height() / source.height)
        bounds.inset((pageWidth - source.width * scale) / 2, (pageHeight - source.height * scale) / 2)
        canvas.drawBitmap(source, null, bounds, paint)
        val middle = paper.width / 2
        left = Bitmap.createBitmap(paper, 0, 0, middle, paper.height)
        right = Bitmap.createBitmap(paper, middle, 0, paper.width - middle, paper.height)
    }
}

internal class MonthPreviews {
    private val pages = LruCache<Int, BookPage>(3)

    fun cached(month: Int): BookPage? = pages.get(month)

    fun prepare(sheet: MonthSheet, store: AlbumPhotos): BookPage {
        cached(sheet.pageIndex)?.let { return it }
        val page = BookPage(sheet.render(store, 1080))
        pages.put(sheet.pageIndex, page)
        return page
    }
}

private class BookRenderer {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val sections = 24
    private val mesh = FloatArray((sections + 1) * 4)
    private val colors = IntArray((sections + 1) * 2)
    var width = 0f
    var height = 0f

    fun draw(canvas: PaperCanvas, availableWidth: Float, availableHeight: Float, pages: Map<Int, BookPage>, position: Float) {
        val index = floor(position).toInt()
        val progress = position - index
        val current = pages[index]
        val next = pages[index + 1]
        val first = current ?: next ?: return
        val aspect = first.aspect + ((next?.aspect ?: first.aspect) - first.aspect) * progress
        width = min(availableWidth * 0.838f, availableHeight * 0.89f * aspect)
        height = width / aspect
        canvas.save()
        canvas.translate(availableWidth / 2f, availableHeight / 2f)
        paint.color = 0x160F2029
        for (step in 1..12) {
            val spread = width * 0.0027f * step
            paint.alpha = 7 - step / 2
            canvas.drawRoundRect(-width / 2 - spread, -height * 0.47f - spread,
                width / 2 + spread, height * 0.51f + spread, height * 0.09f, height * 0.09f, paint)
        }
        paint.color = Ink.WHITE
        for (depth in 3 downTo 1) {
            pages[index - depth]?.let { edge(canvas, it, -1, depth - 1 + progress) }
            pages[index + depth]?.let { edge(canvas, it, 1, depth - 1 - progress) }
        }
        if (progress < 0.001f || current == null || next == null) {
            leaf(canvas, first.left, -1, 1f, 0f)
            leaf(canvas, first.right, 1, 1f, 0f)
        } else {
            val lift = sin(progress * PI).toFloat()
            val reach = cos(progress * PI).toFloat()
            leaf(canvas, current.left, -1, 1f, 0f, if (reach < 0) lift else 0f)
            leaf(canvas, next.right, 1, 1f, 0f, if (reach > 0) lift else 0f)
            if (abs(reach) > 0.006f) {
                if (reach > 0) leaf(canvas, current.right, 1, reach, lift)
                else leaf(canvas, next.left, -1, -reach, lift)
            }
        }
        canvas.restore()
    }

    private fun edge(canvas: PaperCanvas, page: BookPage, side: Int, depth: Float) {
        canvas.save()
        canvas.translate(side * width * (0.077f + depth * 0.048f), 0f)
        val scale = 0.929f - depth * 0.056f
        canvas.scale(scale, scale)
        leaf(canvas, if (side < 0) page.left else page.right, side, 1f, 0f, 0.16f + depth * 0.17f)
        canvas.restore()
    }

    private fun paperHalf(distance: Float) = 0.485f + 0.019f * distance + 0.006f * sin(distance * PI).toFloat()

    fun paperY(horizontal: Float, offset: Float): Float =
        offset / (2f * height * paperHalf(abs(horizontal * 2f - 1f))) + 0.5f

    private fun leaf(canvas: PaperCanvas, texture: Bitmap, side: Int, reach: Float, lift: Float, shade: Float = 0f) {
        for (column in 0..sections) {
            val fraction = column.toFloat() / sections
            val distance = if (side > 0) fraction else 1f - fraction
            val curl = sin(distance * PI).toFloat() * lift
            val horizontal = side * width * 0.5f * distance * reach * (1f + 0.12f * lift)
            val half = height * (paperHalf(distance) + 0.052f * lift * distance + 0.024f * curl)
            val fold = (1f - distance) * (1f - distance)
            val light = 1f - 0.051f * fold * fold - 0.26f * shade - lift * 0.14f + curl * 0.14f
            val intensity = (255 * light).toInt().coerceIn(0, 255)
            val bottom = column + sections + 1
            mesh[column * 2] = horizontal
            mesh[column * 2 + 1] = -half
            mesh[bottom * 2] = horizontal
            mesh[bottom * 2 + 1] = half
            colors[column] = Ink.rgb(intensity, intensity, intensity)
            colors[bottom] = colors[column]
        }
        canvas.drawBitmapMesh(texture, sections, 1, mesh, 0, colors, 0, paint)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun AlbumBook(
    pager: PagerState,
    store: AlbumPhotos,
    photos: List<AlbumPhoto>,
    monthStart: Int?,
    covers: Map<String, AlbumPhoto>,
    notes: Set<String>,
    previews: MonthPreviews,
    modifier: Modifier,
    onTap: (String?) -> Unit
) {
    val renderer = remember { BookRenderer() }
    val pages = remember(photos.map { it.uri }, monthStart, previews) {
        mutableStateMapOf<Int, BookPage>().apply {
            if (monthStart != null) previews.cached(monthStart + pager.currentPage)?.let { put(pager.currentPage, it) }
        }
    }
    val unavailable = remember(pages) { mutableStateMapOf<Int, Boolean>() }
    val tap by rememberUpdatedState(onTap)
    Box(modifier) {
        HorizontalPager(
            state = pager,
            beyondBoundsPageCount = 2,
            modifier = Modifier.fillMaxSize()
        ) { index ->
            val sheet = remember(index, monthStart, covers, notes) {
                monthStart?.let { MonthSheet(it + index, covers, notes) }
            }
            LaunchedEffect(index, pages, sheet) {
                if (index in pages) return@LaunchedEffect
                if (index != pager.currentPage) delay(60L * abs(pager.currentPage - index))
                val page = withContext(Dispatchers.IO) {
                    if (sheet != null) previews.prepare(sheet, store)
                    else store.load(photos[index], 1280)?.let { BookPage(it, photo = true) }
                }
                if (page != null) pages[index] = page else unavailable[index] = true
            }
            DisposableEffect(index, pages) {
                onDispose {
                    pages.remove(index)
                    unavailable.remove(index)
                }
            }
            Box(Modifier.fillMaxSize().semantics {
                contentDescription = when {
                    sheet == null -> photos[index].day
                    sheet.isCover -> "${sheet.year} 年封面"
                    else -> monthKey(sheet.month)
                }
            }.pointerInput(index, sheet) {
                detectTapGestures { point ->
                    if (renderer.width <= 0 || renderer.height <= 0 || pager.isScrollInProgress) return@detectTapGestures
                    val horizontal = (point.x - size.width / 2f) / renderer.width + 0.5f
                    val vertical = renderer.paperY(horizontal, point.y - size.height / 2f)
                    if (horizontal !in 0f..1f || vertical !in 0f..1f) return@detectTapGestures
                    if (sheet == null || sheet.isCover) tap(null) else sheet.dayAt(horizontal, vertical)?.let { tap(it) }
                }
            })
        }
        if (!pager.isScrollInProgress && pages[pager.currentPage] == null) {
            if (unavailable[pager.currentPage] == true) {
                Text("照片暂时无法读取", Modifier.align(Alignment.Center), color = Color.DarkGray)
            } else {
                CircularProgressIndicator(Modifier.align(Alignment.Center).size(24.dp), color = Color(0xFF25947D))
            }
        } else {
            Canvas(Modifier.fillMaxSize()) {
                renderer.draw(drawContext.canvas.nativeCanvas, size.width, size.height, pages,
                    pager.currentPage + pager.currentPageOffsetFraction)
            }
        }
    }
}
