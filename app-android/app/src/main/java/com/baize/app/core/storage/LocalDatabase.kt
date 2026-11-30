package com.baize.app.core.storage

/**
 * 本地暂存会话缓存骨架。
 *
 * 计划使用 Drift/SQLite；当前先提供内存实现，供对话页在未接入持久化前使用。
 * TODO: 接入 Drift 后，将 active_draft 会话与未凝星消息落本地，支持杀进程恢复。
 */
object LocalDatabase {
    private val draftMessages = mutableListOf<String>()

    fun saveDraftMessage(content: String) {
        draftMessages.add(content)
    }

    fun draftSize(): Int = draftMessages.size

    fun clearDraft() {
        draftMessages.clear()
    }
}
