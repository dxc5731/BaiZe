package com.baize.app.feature.diary

import android.content.Context
import android.content.Intent
import android.graphics.*
import android.graphics.pdf.PdfDocument
import android.net.Uri
import androidx.core.content.FileProvider
import java.io.File
import java.io.OutputStream

internal enum class AlbumFormat { PHOTO, PAGE, THREE_MONTHS, PRINT }

internal data class AlbumExport(val format: AlbumFormat, val photo: AlbumPhoto?, val sheet: MonthSheet) {
    val filename: String get() = when (format) {
        AlbumFormat.PHOTO -> "${photo?.day}.png"
        AlbumFormat.PAGE -> if (sheet.isCover) "${sheet.year}.png" else "${monthKey(sheet.month)}.png"
        AlbumFormat.PRINT -> "${monthKey(sheet.month)}.pdf"
        AlbumFormat.THREE_MONTHS -> "${monthKey(sheet.month - 2)}_${monthKey(sheet.month)}.png"
    }

    fun save(context: Context, uri: Uri, store: AlbumPhotos) {
        requireNotNull(context.contentResolver.openOutputStream(uri)).use { write(it, store) }
    }

    fun share(context: Context, store: AlbumPhotos): Intent {
        val folder = File(context.cacheDir, "album-share").apply { mkdirs() }
        val file = File.createTempFile("album-", ".png", folder)
        file.outputStream().use { write(it, store) }
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        val send = Intent(Intent.ACTION_SEND).apply {
            type = "image/png"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        return Intent.createChooser(send, "分享")
    }

    private fun write(output: OutputStream, store: AlbumPhotos) {
        val bitmap = when (format) {
            AlbumFormat.PHOTO -> requireNotNull(store.load(requireNotNull(photo), 2800))
            AlbumFormat.THREE_MONTHS -> poster(store)
            else -> sheet.render(store, 3000, printing = true)
        }
        if (format == AlbumFormat.PRINT) {
            val document = PdfDocument()
            try {
                val page = document.startPage(PdfDocument.PageInfo.Builder(842, 595, 1).create())
                page.canvas.drawBitmap(bitmap, null, RectF(21f, 25f, 821f, 569f), Paint(Paint.FILTER_BITMAP_FLAG))
                document.finishPage(page)
                document.writeTo(output)
            } finally {
                document.close()
            }
        } else check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, output))
    }

    private fun poster(store: AlbumPhotos): Bitmap {
        val width = 1500
        val height = (width * 0.68f).toInt()
        val margin = 22
        val result = Bitmap.createBitmap(width + margin * 2, (height + margin * 2) * 3, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(result)
        canvas.drawColor(Color.WHITE)
        val border = Paint().apply {
            color = Color.rgb(223, 227, 225)
            strokeWidth = 2f
            style = Paint.Style.STROKE
        }
        for (row in 0..2) {
            val top = (margin + row * (height + margin * 2)).toFloat()
            val month = MonthSheet(calendarPage(sheet.month - 2 + row), sheet.photos, sheet.notes)
            val page = month.render(store, width, printing = true)
            canvas.drawBitmap(page, margin.toFloat(), top, null)
            canvas.drawRect(margin.toFloat(), top, (margin + width).toFloat(), top + height, border)
            page.recycle()
        }
        return result
    }
}
