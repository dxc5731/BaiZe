package com.baize.app.feature.diary

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import java.util.Calendar
import java.util.GregorianCalendar
import java.util.Locale
import kotlin.math.max

internal val monthTitles = listOf("一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月")
private val monthInks = listOf("#EC5369", "#DB960E", "#29A777", "#ED6683", "#478BDB", "#09AA9B",
    "#9271E5", "#F07A39", "#CB8735", "#E96257", "#5889D9", "#119E89").map(Color::parseColor)

internal fun monthKey(index: Int) = String.format(Locale.ROOT, "%04d-%02d", index / 12, index % 12 + 1)
internal fun monthIndex(day: String) = day.take(4).toInt() * 12 + day.substring(5, 7).toInt() - 1

// Each year starts with its cover followed by the twelve monthly spreads.
internal fun calendarPage(month: Int) = month / 12 * 13 + month % 12 + 1

internal class MonthSheet(val pageIndex: Int, val photos: Map<String, AlbumPhoto>, val notes: Set<String>) {
    val year = pageIndex / 13
    val isCover = pageIndex % 13 == 0
    val month = year * 12 + (pageIndex % 13 - 1).coerceAtLeast(0)
    private val first = GregorianCalendar(month / 12, month % 12, 1)
    private val offset = (first.get(Calendar.DAY_OF_WEEK) + 5) % 7
    private val days = first.getActualMaximum(Calendar.DAY_OF_MONTH)
    private val rows = max(5, (days + offset + 6) / 7)
    private val ink = monthInks[month % 12]
    private val margin = 0.043f
    private val gridTop = 0.287f
    private val cellWidth = (1f - 2 * margin) / 7
    private val cellHeight = (0.968f - gridTop) / rows
    private fun date(day: Int) = "${monthKey(month)}-${day.toString().padStart(2, '0')}"

    fun dayAt(horizontal: Float, vertical: Float): String? {
        if (isCover || horizontal !in margin..(1f - margin) || vertical !in gridTop..0.968f) return null
        val column = ((horizontal - margin) / cellWidth).toInt().coerceAtMost(6)
        val row = ((vertical - gridTop) / cellHeight).toInt().coerceAtMost(rows - 1)
        val day = row * 7 + column - offset + 1
        return if (day in 1..days) date(day) else null
    }

    fun render(store: AlbumPhotos, width: Int, printing: Boolean = false): Bitmap {
        val page = Bitmap.createBitmap(width, (width * 0.68f).toInt(), Bitmap.Config.ARGB_8888)
        val canvas = Canvas(page)
        val height = page.height.toFloat()
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        canvas.drawColor(Color.WHITE)
        if (isCover) {
            canvas.drawColor(Color.rgb(195, 243, 104))
            paint.typeface = store.numerals
            paint.color = Color.rgb(21, 73, 65)
            paint.textSize = width * 0.345f
            paint.textAlign = Paint.Align.CENTER
            canvas.drawText(year.toString(), width / 2f, height * 0.67f, paint)
            return page
        }
        paint.color = ink
        paint.typeface = Typeface.DEFAULT_BOLD
        paint.isFakeBoldText = true
        val title = monthTitles[month % 12]
        paint.textSize = width * if (title.length == 2) 0.074f else 0.06f
        canvas.drawText(title, width * margin, height * 0.183f, paint)
        val titleEnd = width * margin + paint.measureText(title) + width * 0.012f
        paint.isFakeBoldText = false
        paint.typeface = store.numerals
        paint.textSize = width * 0.069f
        paint.textAlign = Paint.Align.RIGHT
        canvas.drawText(monthKey(month).takeLast(2), width * (1 - margin), height * 0.182f, paint)
        paint.textAlign = Paint.Align.LEFT
        paint.typeface = Typeface.DEFAULT
        paint.textSize = width * 0.027f
        paint.alpha = 175
        canvas.drawText((month / 12).toString(), titleEnd, height * 0.18f, paint)
        paint.textAlign = Paint.Align.CENTER
        paint.textSize = width * 0.014f
        monthTitles.forEachIndexed { index, label ->
            paint.color = if (index == month % 12) ink else 0xFF929997.toInt()
            canvas.drawText(label, width * (0.363f + 0.04f * index + if (index >= 10) 0.01f * (index - 9) else 0f), height * 0.151f, paint)
        }
        paint.typeface = Typeface.DEFAULT_BOLD
        for ((column, label) in "一二三四五六日".withIndex()) {
            val left = (margin + column * cellWidth) * width
            paint.color = ink
            paint.alpha = 26
            canvas.drawRoundRect(left + width * 0.002f, height * 0.228f, left + cellWidth * width - width * 0.002f, height * 0.278f,
                width * 0.009f, width * 0.009f, paint)
            paint.alpha = 255
            paint.textSize = width * 0.024f
            canvas.drawText(label.toString(), left + cellWidth * width / 2, height * 0.266f, paint)
        }
        val numberSize = width * 0.029f
        paint.textAlign = Paint.Align.RIGHT
        paint.textSize = numberSize
        paint.typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        for (slot in 0 until rows * 7) {
            val left = (margin + (slot % 7) * cellWidth) * width
            val top = (gridTop + (slot / 7) * cellHeight) * height
            val cell = RectF(left, top, left + cellWidth * width, top + cellHeight * height)
            val day = slot - offset + 1
            val key = if (day in 1..days) date(day) else ""
            val photo = photos[key]
            val image = photo?.let { store.load(it, if (printing) 640 else 300) }
            if (printing && photo != null && image == null) error("照片未能读取")
            if (image != null) {
                canvas.drawPhoto(image, cell, paint)
                paint.shader = LinearGradient(left, top, left, top + cell.height() * 0.55f,
                    0x77000000, Color.TRANSPARENT, Shader.TileMode.CLAMP)
                canvas.drawRect(cell, paint)
                paint.shader = null
            } else {
                paint.color = 0xFFE6E2DB.toInt()
                paint.style = Paint.Style.STROKE
                paint.strokeWidth = width * 0.00125f
                canvas.drawRect(cell, paint)
                paint.style = Paint.Style.FILL
                if (key in notes) {
                    paint.color = ink
                    canvas.drawCircle(cell.centerX(), cell.centerY() + numberSize * 0.3f, width * 0.007f, paint)
                }
            }
            if (day !in 1..days) continue
            paint.color = when {
                image != null -> Color.WHITE
                slot % 7 > 4 -> ink
                else -> 0xFF6C6862.toInt()
            }
            canvas.drawText(day.toString(), cell.right - width * 0.008f, top + numberSize * 1.05f, paint)
        }
        return page
    }
}

internal fun Canvas.drawPhoto(image: Bitmap, bounds: RectF, paint: Paint) {
    val scale = max(bounds.width() / image.width, bounds.height() / image.height)
    val halfWidth = image.width * scale / 2
    val halfHeight = image.height * scale / 2
    val target = RectF(bounds.centerX() - halfWidth, bounds.centerY() - halfHeight,
        bounds.centerX() + halfWidth, bounds.centerY() + halfHeight)
    save()
    clipRect(bounds)
    paint.alpha = 255
    drawBitmap(image, null, target, paint)
    restore()
}
