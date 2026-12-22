package com.baize.app.feature.diary

import android.Manifest
import android.app.Activity
import android.content.pm.ActivityInfo
import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.util.MediaCaptureHelper
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.ui.components.BaizeModal
import com.baize.app.ui.components.BaizeToast
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val ink = Color(0xFF202D30)
private val muted = Color(0xFF627275)
private val jade = Color(0xFF07816A)
private val deskPaper = Brush.verticalGradient(listOf(Color(0xFFEEF8F5), Color(0xFFFCFDFC), Color(0xFFF0F5F7)))
private val sectionType = TextStyle(fontSize = 20.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.SansSerif)

@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun DiaryAlbum(
    diaries: List<DiaryEntryDto>,
    focusDate: String?,
    scroll: ScrollState,
    onFocusDate: (String) -> Unit,
    calendarMode: Boolean,
    onCalendarMode: (Boolean) -> Unit,
    bottomBar: @Composable () -> Unit,
    onTimeline: () -> Unit,
    onFilms: () -> Unit,
    onWrite: (DiaryEntryDto?) -> Unit
) {
    val context = LocalContext.current
    val activity = context as? Activity
    val view = LocalView.current
    val scope = rememberCoroutineScope()
    val store = remember { AlbumPhotos(context.applicationContext) }
    val today = remember { SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date()) }
    var revision by remember { mutableIntStateOf(0) }
    var photos by remember { mutableStateOf<List<AlbumPhoto>?>(null) }
    var selected by rememberSaveable { mutableStateOf<String?>(null) }
    var pendingDay by rememberSaveable { mutableStateOf(today) }
    var replacing by rememberSaveable { mutableStateOf(false) }
    var showSources by rememberSaveable { mutableStateOf(false) }
    var capturePath by rememberSaveable { mutableStateOf<String?>(null) }
    var edit by remember { mutableStateOf<AlbumPhoto?>(null) }
    var settings by remember { mutableStateOf(false) }
    var chosenDate by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var expanded by rememberSaveable { mutableStateOf(false) }
    var automatic by remember { mutableStateOf(store.automatic) }
    var deskEnabled by remember { mutableStateOf(store.desk) }
    val originalOrientation = remember { activity?.requestedOrientation }
    DisposableEffect(view) {
        val controller = activity?.let { WindowCompat.getInsetsController(it.window, view) }
        val original = controller?.isAppearanceLightStatusBars
        controller?.isAppearanceLightStatusBars = true
        onDispose {
            if (original != null) controller.isAppearanceLightStatusBars = original
            if (originalOrientation != null) activity?.requestedOrientation = originalOrientation
        }
    }
    fun closeViewer() {
        if (originalOrientation != null) activity?.requestedOrientation = originalOrientation
        expanded = false
    }
    BackHandler(expanded) { closeViewer() }
    LaunchedEffect(revision, diaries) {
        photos = withContext(Dispatchers.IO) { store.collect(diaries) }
    }
    LaunchedEffect(diaries, deskEnabled) {
        withContext(Dispatchers.IO) { runCatching { store.refreshArchives(diaries) } }
        revision++
    }
    LaunchedEffect(Unit) {
        BaizeRealtimeClient.albumUpdatedEvents.collect {
            withContext(Dispatchers.IO) { runCatching { store.refreshArchives(diaries) } }
            revision++
        }
    }
    fun importPhoto(uri: Uri, temporary: File? = null) {
        scope.launch {
            busy = true
            val photo = try {
                withContext(Dispatchers.IO) { runCatching { store.import(uri, pendingDay, replacing) }.getOrNull() }
            } finally {
                temporary?.delete()
                busy = false
            }
            if (photo == null) BaizeToast.show("照片读取失败，请重新选择") else {
                selected = photo.uri
                onFocusDate(photo.day)
                onCalendarMode(false)
                revision++
                scroll.scrollTo(0)
            }
        }
    }
    val pickPhoto = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) importPhoto(uri)
    }
    val takePhoto = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { success ->
        val file = capturePath?.let(::File)
        capturePath = null
        if (success && file != null) importPhoto(Uri.fromFile(file), file) else file?.delete()
    }
    val cameraPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            runCatching {
                val (file, uri) = MediaCaptureHelper.createTempMediaUri(context, "album", "jpg")
                capturePath = file.absolutePath
                takePhoto.launch(uri)
            }.onFailure {
                capturePath?.let { File(it).delete() }
                capturePath = null
                BaizeToast.show("无法打开相机，请从相册选择")
            }
        } else BaizeToast.show("未获得相机权限，可从相册选择")
    }
    fun choose(day: String, replace: Boolean = false) {
        if (busy) return
        pendingDay = day
        replacing = replace
        showSources = true
    }
    val collection = photos ?: run {
        Box(Modifier.fillMaxSize().background(deskPaper), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = jade)
        }
        return
    }
    val covers = remember(collection) { collection.asReversed().associateBy { it.day } }
    val notes = remember(diaries) { diaries.map { it.createdAt.take(10) }.toSet() }
    val previews = remember(covers.mapValues { it.value.uri }, notes) { MonthPreviews() }
    val firstYear = minOf(today, notes.minOrNull() ?: today, collection.firstOrNull()?.day ?: today).take(4).toInt()
    val lastYear = maxOf(today, notes.maxOrNull() ?: today, collection.lastOrNull()?.day ?: today).take(4).toInt()
    val start = firstYear * 13
    val active = focusDate ?: collection.lastOrNull()?.day ?: today
    val keys = remember(collection) { collection.map { it.day to it.uri } }
    val pictures = key(keys) {
        val initial = keys.indexOf(active to selected).takeIf { it >= 0 }
            ?: collection.indexOfFirst { it.day == active }.takeIf { it >= 0 } ?: collection.lastIndex
        rememberPagerState(initialPage = initial.coerceAtLeast(0)) { collection.size }
    }
    val months = key(start, lastYear) {
        rememberPagerState(initialPage = (calendarPage(monthIndex(active)) - start)
            .coerceIn(0, (lastYear - firstYear + 1) * 13 - 1)) { (lastYear - firstYear + 1) * 13 }
    }
    val current = collection.getOrNull(pictures.settledPage)
    val sheet = remember(months.settledPage, start, covers, notes) { MonthSheet(start + months.settledPage, covers, notes) }
    LaunchedEffect(current?.day, current?.uri, start) {
        if (current != null) {
            selected = current.uri
            onFocusDate(current.day)
            months.scrollToPage(calendarPage(monthIndex(current.day)) - start)
        }
    }
    LaunchedEffect(automatic, current) {
        if (automatic && current != null && current.caption.isBlank()) {
            delay(500)
            val text = withContext(Dispatchers.IO) { runCatching { store.suggest(current) }.getOrNull() }
            if (text != null && store.suggestIfEmpty(current, text)) revision++
        }
    }
    fun showPhoto(day: String) {
        val index = collection.indexOfFirst { it.day == day }
        if (index < 0) chosenDate = day else scope.launch {
            pictures.scrollToPage(index)
            onCalendarMode(false)
            scroll.animateScrollTo(0)
        }
    }
    fun upload(photo: AlbumPhoto) {
        if (busy) return
        scope.launch {
            busy = true
            val uploaded = runCatching { store.upload(photo) }.getOrDefault(false)
            busy = false
            if (uploaded) revision++
            BaizeToast.show(if (uploaded) "照片已上传" else "上传失败，照片保留在本机")
        }
    }
    val export = rememberAlbumExport(store, current, sheet)
    val date = current?.day?.let { "${it.take(4)} 年 ${it.substring(5, 7).toInt()} 月 ${it.takeLast(2).toInt()} 日" }
    val photoBook: @Composable (Modifier) -> Unit = { modifier ->
        if (current == null) {
            Box(modifier.clickable { choose(today) }, contentAlignment = Alignment.Center) {
                Icon(Icons.Outlined.AddPhotoAlternate, "添加照片", Modifier.size(48.dp), tint = jade)
            }
        } else AlbumBook(pictures, store, collection, null, covers, notes, previews, modifier) {
            if (expanded) edit = current else {
                onCalendarMode(false)
                expanded = true
            }
        }
    }
    val calendarBook: @Composable (Modifier) -> Unit = { modifier ->
        AlbumBook(months, store, collection, start, covers, notes, previews, modifier) { day ->
            if (day != null) showPhoto(day) else scope.launch { months.animateScrollToPage(months.currentPage + 1) }
        }
    }
    CompositionLocalProvider(LocalContentColor provides ink) {
        Column(Modifier.fillMaxSize().background(deskPaper).displayCutoutPadding()) {
            if (expanded) {
                AlbumViewer(calendarMode, onCalendarMode, date, current?.caption, photoBook, calendarBook,
                    onClose = ::closeViewer, onRotate = { landscape ->
                        activity?.requestedOrientation = if (landscape) ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
                            else ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                    }, cover = sheet.isCover, export = export)
            } else {
                Column(Modifier.weight(1f).fillMaxWidth().statusBarsPadding().verticalScroll(scroll),
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    Column(Modifier.widthIn(max = 600.dp).fillMaxWidth()) {
                        Row(Modifier.fillMaxWidth().padding(start = 21.dp, end = 8.dp, top = 6.dp),
                            verticalAlignment = Alignment.CenterVertically) {
                            Text("执笔随记", Modifier.weight(1f), style = sectionType, fontSize = 23.sp, maxLines = 1,
                                overflow = TextOverflow.Ellipsis)
                            AlbumButton(Icons.Outlined.AddPhotoAlternate, "添加今日照片") { choose(today) }
                            AlbumButton(Icons.Outlined.Tune, "收录与配文") { settings = true }
                            AlbumButton(Icons.Outlined.EditNote, "写随记", jade) { onWrite(null) }
                        }
                        photoBook(Modifier.fillMaxWidth().aspectRatio(1.42f))
                        if (current != null) {
                            Row(Modifier.fillMaxWidth().padding(start = 24.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f).clickable { edit = current }.padding(vertical = 6.dp)) {
                                    Text(date.orEmpty(), fontWeight = FontWeight.SemiBold, fontSize = 15.sp, fontFamily = FontFamily.SansSerif)
                                    Text(current.caption.ifBlank { "写下这一刻…" }, Modifier.padding(top = 3.dp),
                                        color = muted, fontSize = 14.sp, lineHeight = 20.sp, fontFamily = FontFamily.SansSerif,
                                        maxLines = 3, overflow = TextOverflow.Ellipsis)
                                }
                                AlbumButton(Icons.Outlined.Fullscreen, "全屏照片") {
                                    onCalendarMode(false)
                                    expanded = true
                                }
                                PhotoActions(current, diaries, onWrite, onEdit = { edit = current },
                                    onAdd = { choose(current.day) }, onReplace = { choose(current.day, true) },
                                    onUpload = { upload(current) }, onCover = {
                                        store.cover(current)
                                        revision++
                                        BaizeToast.show("已设为当天月历照片")
                                    }, onHide = { store.hide(current); revision++ }, onSave = { export(AlbumFormat.PHOTO, false) },
                                    onShare = { export(AlbumFormat.PHOTO, true) })
                            }
                        }
                        SectionRule()
                        Row(Modifier.fillMaxWidth().padding(start = 21.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text("月历", style = sectionType)
                            Text("${sheet.year}", Modifier.clickable { scope.launch { months.scrollToPage(sheet.year * 13 - start) } }
                                .padding(12.dp), color = muted, fontSize = 15.sp)
                            Spacer(Modifier.weight(1f))
                            AlbumButton(Icons.Outlined.AutoStories, "年度封面") { scope.launch { months.scrollToPage(sheet.year * 13 - start) } }
                            AlbumButton(Icons.Outlined.Fullscreen, "全屏月历") {
                                onCalendarMode(true)
                                expanded = true
                            }
                            ExportMenu(true, sheet.isCover, export)
                        }
                        calendarBook(Modifier.fillMaxWidth().aspectRatio(1.52f))
                        SectionRule()
                        FilmCard(diaries, collection, onFilms)
                        JournalShelf(diaries, store, onTimeline, onWrite)
                        Spacer(Modifier.height(18.dp))
                    }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth(), color = jade)
                bottomBar()
            }
        }
    }
    if (showSources) BaizeModal(onDismissRequest = { showSources = false }) {
        Surface(shape = RoundedCornerShape(24.dp), color = Color.White, contentColor = ink) {
            Column(Modifier.padding(vertical = 8.dp)) {
                DropdownMenuItem(text = { Text("拍照") }, leadingIcon = {
                    Icon(Icons.Outlined.PhotoCamera, null, tint = jade)
                }, onClick = {
                    showSources = false
                    cameraPermission.launch(Manifest.permission.CAMERA)
                })
                DropdownMenuItem(text = { Text("从相册选择") }, leadingIcon = {
                    Icon(Icons.Outlined.PhotoLibrary, null, tint = jade)
                }, onClick = {
                    showSources = false
                    pickPhoto.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                })
            }
        }
    }
    chosenDate?.let { day ->
        val entry = diaries.firstOrNull { it.createdAt.startsWith(day) }
        AlbumDialog(day, onDismissRequest = { chosenDate = null },
            text = { entry?.let { Text(it.title, maxLines = 3, overflow = TextOverflow.Ellipsis) } },
            confirmButton = { TextButton(onClick = { chosenDate = null; choose(day) }) { Text("添加照片") } },
            dismissButton = { TextButton(onClick = {
                chosenDate = null
                if (entry != null) onWrite(entry)
            }) { Text(if (entry == null) "取消" else "查看随记") } })
    }
    edit?.let { photo ->
        var draft by remember(photo) { mutableStateOf(photo.caption) }
        AlbumDialog("照片配文", onDismissRequest = { edit = null },
            text = {
                Column {
                    OutlinedTextField(draft, { draft = it.take(160) }, Modifier.fillMaxWidth(), minLines = 2, maxLines = 5)
                    if (photo.source == "随记" || photo.source == "桌搭归档") TextButton(onClick = {
                        store.resetCaption(photo)
                        revision++
                        edit = null
                    }) { Text("恢复原文", color = jade) }
                }
            },
            confirmButton = { TextButton(onClick = {
                store.caption(photo, draft.trim())
                revision++
                edit = null
            }) { Text("保存") } },
            dismissButton = { TextButton(onClick = { edit = null }) { Text("取消") } })
    }
    if (settings) AlbumSettings(store, onDismiss = { settings = false }, onSave = {
        automatic = store.automatic
        deskEnabled = store.desk
        revision++
        settings = false
    })
}

@Composable
private fun SectionRule() {
    Divider(Modifier.padding(horizontal = 22.dp, vertical = 9.dp), color = Color(0x1F426C65), thickness = 0.7.dp)
}

@Composable
private fun AlbumButton(icon: ImageVector, label: String, tint: Color = ink, action: () -> Unit) {
    IconButton(onClick = action) { Icon(icon, label, tint = tint, modifier = Modifier.size(23.dp)) }
}

@Composable
private fun AlbumViewer(
    calendar: Boolean, switchMode: (Boolean) -> Unit, date: String?, caption: String?,
    photoBook: @Composable (Modifier) -> Unit, calendarBook: @Composable (Modifier) -> Unit,
    onClose: () -> Unit, onRotate: (Boolean) -> Unit, cover: Boolean, export: (AlbumFormat, Boolean) -> Unit
) {
    BoxWithConstraints(Modifier.fillMaxSize().systemBarsPadding()) {
        val landscape = maxWidth > maxHeight
        val book = if (calendar) calendarBook else photoBook
        val actions: @Composable () -> Unit = {
            AlbumButton(if (calendar) Icons.Outlined.Photo else Icons.Outlined.CalendarMonth,
                if (calendar) "单张" else "月历") { switchMode(!calendar) }
            AlbumButton(Icons.Outlined.ScreenRotation, "旋转屏幕") { onRotate(landscape) }
            if (calendar || date != null) ExportMenu(calendar, cover, export)
        }
        if (landscape) {
            book(Modifier.fillMaxSize().padding(horizontal = 52.dp))
            Box(Modifier.align(Alignment.TopStart)) { AlbumButton(Icons.Outlined.Close, "关闭", action = onClose) }
            Column(Modifier.align(Alignment.CenterEnd)) { actions() }
        } else {
            Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp)) {
                    AlbumButton(Icons.Outlined.Close, "关闭", action = onClose)
                    Spacer(Modifier.weight(1f))
                    actions()
                }
                Spacer(Modifier.weight(0.2f))
                if (!calendar && date != null) Text(date, fontSize = 19.sp, fontWeight = FontWeight.Bold)
                book(Modifier.fillMaxWidth().weight(1f))
                if (!calendar && !caption.isNullOrBlank()) Text(caption, Modifier.padding(horizontal = 28.dp),
                    maxLines = 4, overflow = TextOverflow.Ellipsis, color = muted)
                Spacer(Modifier.weight(0.28f))
            }
        }
    }
}

@Composable
private fun AlbumDialog(
    title: String, onDismissRequest: () -> Unit, text: @Composable () -> Unit,
    dismissButton: @Composable () -> Unit = {}, confirmButton: (@Composable () -> Unit)? = null
) {
    BaizeModal(onDismissRequest) {
        Surface(shape = RoundedCornerShape(24.dp), color = Color.White, contentColor = ink,
            shadowElevation = 12.dp, border = BorderStroke(1.dp, Color(0x1F24443D))) {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(22.dp)) {
                Text(title, style = sectionType)
                Spacer(Modifier.height(16.dp))
                text()
                if (confirmButton != null) {
                    Spacer(Modifier.height(14.dp))
                    Divider(color = Color(0x1A24443D))
                    Row(Modifier.fillMaxWidth().padding(top = 8.dp),
                        horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.weight(1f)) { dismissButton() }
                        confirmButton()
                    }
                }
            }
        }
    }
}

@Composable
private fun AlbumSettings(store: AlbumPhotos, onDismiss: () -> Unit, onSave: () -> Unit) {
    var chat by remember { mutableStateOf(store.chat) }
    var desk by remember { mutableStateOf(store.desk) }
    var automatic by remember { mutableStateOf(store.automatic) }
    AlbumDialog("收录与配文", onDismissRequest = onDismiss, text = {
            AlbumSwitch("自动配文", automatic) { automatic = it }
            AlbumSwitch("桌搭归档照片", desk) { desk = it }
            AlbumSwitch("伴聊已发送图片", chat) { chat = it }
        }, dismissButton = {
            TextButton(onClick = { store.restoreHidden(); onSave() }) { Text("恢复隐藏照片", color = muted) }
        }, confirmButton = { TextButton(onClick = {
            store.automatic = automatic
            store.chat = chat
            store.desk = desk
            onSave()
        }) { Text("完成", color = jade, fontWeight = FontWeight.Bold) } })
}

@Composable
private fun AlbumSwitch(title: String, checked: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.heightIn(min = 54.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), color = ink, fontFamily = FontFamily.SansSerif, fontSize = 16.sp)
        Switch(checked, change, colors = SwitchDefaults.colors(checkedTrackColor = jade,
            uncheckedTrackColor = Color(0xFFDDE7E5), uncheckedBorderColor = Color.Transparent,
            uncheckedThumbColor = Color.White))
    }
}

@Composable
private fun PhotoActions(
    current: AlbumPhoto, diaries: List<DiaryEntryDto>, onWrite: (DiaryEntryDto?) -> Unit,
    onEdit: () -> Unit, onAdd: () -> Unit, onReplace: () -> Unit, onUpload: () -> Unit,
    onCover: () -> Unit, onHide: () -> Unit, onSave: () -> Unit, onShare: () -> Unit
) {
    val diary = diaries.firstOrNull { it.id == current.diaryId }
    AlbumMenu(Icons.Outlined.MoreHoriz, "照片选项") {
        if (diary != null) add("查看原文" to { onWrite(diary) })
        add("编辑配文" to onEdit)
        add("当天添加照片" to onAdd)
        add("替换当天月历照片" to onReplace)
        add("设为当天月历照片" to onCover)
        if (current.source == "相册" && current.fallback == null) add("上传照片" to onUpload)
        add("保存照片" to onSave)
        add("分享照片" to onShare)
        add("从相册隐藏" to onHide)
    }
}

@Composable
private fun ExportMenu(calendar: Boolean, cover: Boolean, export: (AlbumFormat, Boolean) -> Unit) {
    val format = if (calendar) AlbumFormat.PAGE else AlbumFormat.PHOTO
    AlbumMenu(Icons.Outlined.IosShare, "导出与分享") {
        add("保存图片" to { export(format, false) })
        add("分享图片" to { export(format, true) })
        if (calendar && !cover) {
            add("保存近三月长图" to { export(AlbumFormat.THREE_MONTHS, false) })
            add("分享近三月长图" to { export(AlbumFormat.THREE_MONTHS, true) })
            add("A4 月历 PDF" to { export(AlbumFormat.PRINT, false) })
        }
    }
}

@Composable
private fun AlbumMenu(icon: ImageVector, label: String, entries: MutableList<Pair<String, () -> Unit>>.() -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        AlbumButton(icon, label) { open = true }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, modifier = Modifier.background(Color.White)) {
            for ((title, action) in buildList(entries)) {
                DropdownMenuItem(text = { Text(title, color = ink) }, onClick = {
                    open = false
                    action()
                })
            }
        }
    }
}

@Composable
private fun rememberAlbumExport(store: AlbumPhotos, photo: AlbumPhoto?, sheet: MonthSheet): (AlbumFormat, Boolean) -> Unit {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var pending by remember { mutableStateOf<AlbumExport?>(null) }
    var exporting by remember { mutableStateOf(false) }
    val save: (android.net.Uri?) -> Unit = { uri ->
        val request = pending
        pending = null
        if (request != null && uri != null) scope.launch {
            exporting = true
            val result = withContext(Dispatchers.IO) { runCatching { request.save(context, uri, store) } }
            exporting = false
            BaizeToast.show(if (result.isSuccess) "已导出" else "导出失败，请检查照片和保存位置")
        }
    }
    val png = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("image/png"), save)
    val pdf = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/pdf"), save)
    var showProgress by remember(exporting) { mutableStateOf(exporting) }
    if (showProgress) AlbumDialog("正在导出", onDismissRequest = { showProgress = false },
        text = { LinearProgressIndicator(Modifier.fillMaxWidth(), color = jade) })
    return export@{ format, share ->
        if (exporting) {
            showProgress = true
            return@export
        }
        val request = AlbumExport(format, photo, sheet)
        if (share) scope.launch {
            exporting = true
            runCatching {
                val intent = withContext(Dispatchers.IO) { request.share(context, store) }
                context.startActivity(intent)
            }.onFailure { BaizeToast.show("分享失败，请检查照片") }
            exporting = false
        } else {
            pending = request
            if (format == AlbumFormat.PRINT) pdf.launch(request.filename) else png.launch(request.filename)
        }
    }
}
