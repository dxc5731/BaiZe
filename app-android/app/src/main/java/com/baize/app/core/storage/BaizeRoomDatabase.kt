package com.baize.app.core.storage

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase

@Entity(tableName = "draft_messages")
data class DraftMessageEntity(
    @PrimaryKey val id: String,
    val sessionId: String,
    val role: String,
    val content: String,
    val createdAt: String,
    val expression: String = "calm",
    val actionCardJson: String? = null,
    val feedbackState: String? = null,
    val imageUrisJson: String = "[]",
    val isSafetyAlert: Boolean = false,
    val sendStatus: String = "sent", // sending | sent | failed_offline
    val sortOrder: Int = 0
)

@Entity(tableName = "stars")
data class StarEntity(
    @PrimaryKey val id: String,
    val payloadJson: String,
    val createdAt: String,
    val isFavorite: Boolean = false,
    val isArchivedToSea: Boolean = false
)

@Entity(tableName = "star_reviews")
data class StarReviewEntity(
    @PrimaryKey val id: String,
    val starId: String,
    val newColor: String?,
    val newEmotionType: String?,
    val newNote: String?,
    val reviewedAt: String
)

@Entity(tableName = "memories")
data class MemoryEntity(
    @PrimaryKey val id: String,
    val userId: String,
    val type: String,
    val content: String,
    val importance: Float,
    val status: String,
    val createdAt: String
)

@Entity(tableName = "action_cards")
data class ActionCardEntity(
    @PrimaryKey val id: String,
    val code: String,
    val payloadJson: String
)

@Entity(tableName = "reminders")
data class ReminderEntity(
    @PrimaryKey val id: String,
    val type: String,
    val triggerTime: String,
    val text: String,
    val status: String
)

@Entity(tableName = "devices")
data class DeviceEntity(
    @PrimaryKey val id: String,
    val deviceId: String,
    val name: String?,
    val onlineStatus: String,
    val defaultUserId: String?,
    val firmwareVersion: String?
)

@Entity(tableName = "chat_sessions")
data class ChatSessionEntity(
    @PrimaryKey val id: String,
    val remoteSessionId: String? = null,
    val title: String,
    val preview: String = "",
    val createdAt: String,
    val updatedAt: String,
    val isCondensed: Boolean = false,
    val starId: String? = null,
    val starHost: String? = null
)

@Dao
interface ChatSessionDao {
    @Query("SELECT * FROM chat_sessions ORDER BY updatedAt DESC")
    fun getAllSync(): List<ChatSessionEntity>

    @Query("SELECT * FROM chat_sessions WHERE id = :id LIMIT 1")
    fun getByIdSync(id: String): ChatSessionEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertSync(entity: ChatSessionEntity)

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertAllSync(items: List<ChatSessionEntity>)

    @Query("DELETE FROM chat_sessions WHERE id = :id")
    fun deleteByIdSync(id: String)

    @Query("DELETE FROM chat_sessions")
    fun clearAllSync()
}

@Dao
interface DraftMessageDao {
    @Query("SELECT * FROM draft_messages ORDER BY sortOrder ASC")
    fun getAllSync(): List<DraftMessageEntity>

    @Query("SELECT * FROM draft_messages WHERE sessionId = :sessionId ORDER BY sortOrder ASC")
    fun getBySessionSync(sessionId: String): List<DraftMessageEntity>

    @Query("SELECT * FROM draft_messages WHERE sendStatus = 'failed_offline' ORDER BY sortOrder ASC")
    fun getFailedOfflineSync(): List<DraftMessageEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun insertAllSync(items: List<DraftMessageEntity>)

    @Query("DELETE FROM draft_messages WHERE sessionId = :sessionId")
    fun deleteBySessionSync(sessionId: String)

    @Query("DELETE FROM draft_messages")
    fun clearAllSync()
}

@Dao
interface StarDao {
    @Query("SELECT * FROM stars ORDER BY createdAt DESC")
    fun getAllSync(): List<StarEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertAllSync(items: List<StarEntity>)

    @Query("DELETE FROM stars WHERE id = :id")
    fun deleteByIdSync(id: String)

    @Query("DELETE FROM stars")
    fun clearAllSync()
}

@Dao
interface StarReviewDao {
    @Query("SELECT * FROM star_reviews WHERE starId = :starId ORDER BY reviewedAt DESC")
    fun getForStarSync(starId: String): List<StarReviewEntity>

    @Query("SELECT * FROM star_reviews ORDER BY reviewedAt DESC")
    fun getAllSync(): List<StarReviewEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun insertSync(review: StarReviewEntity)

    @Query("DELETE FROM star_reviews")
    fun clearAllSync()
}

@Dao
interface MemoryDao {
    @Query("SELECT * FROM memories ORDER BY importance DESC, createdAt DESC")
    fun getAllSync(): List<MemoryEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertAllSync(items: List<MemoryEntity>)

    @Query("DELETE FROM memories")
    fun clearAllSync()
}

@Dao
interface ActionCardDao {
    @Query("SELECT * FROM action_cards ORDER BY code ASC")
    fun getAllSync(): List<ActionCardEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertAllSync(items: List<ActionCardEntity>)

    @Query("DELETE FROM action_cards")
    fun clearAllSync()
}

@Dao
interface ReminderDao {
    @Query("SELECT * FROM reminders ORDER BY triggerTime ASC")
    fun getAllSync(): List<ReminderEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertAllSync(items: List<ReminderEntity>)

    @Query("DELETE FROM reminders")
    fun clearAllSync()
}

@Dao
interface DeviceDao {
    @Query("SELECT * FROM devices")
    fun getAllSync(): List<DeviceEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    fun upsertAllSync(items: List<DeviceEntity>)

    @Query("DELETE FROM devices")
    fun clearAllSync()
}

@Database(
    entities = [
        ChatSessionEntity::class,
        DraftMessageEntity::class,
        StarEntity::class,
        StarReviewEntity::class,
        MemoryEntity::class,
        ActionCardEntity::class,
        ReminderEntity::class,
        DeviceEntity::class
    ],
    version = 2,
    exportSchema = false
)
abstract class BaizeRoomDatabase : RoomDatabase() {
    abstract fun chatSessionDao(): ChatSessionDao
    abstract fun draftMessageDao(): DraftMessageDao
    abstract fun starDao(): StarDao
    abstract fun starReviewDao(): StarReviewDao
    abstract fun memoryDao(): MemoryDao
    abstract fun actionCardDao(): ActionCardDao
    abstract fun reminderDao(): ReminderDao
    abstract fun deviceDao(): DeviceDao

    companion object {
        @Volatile
        private var instance: BaizeRoomDatabase? = null

        fun getInstance(context: Context): BaizeRoomDatabase {
            return instance ?: synchronized(this) {
                instance ?: Room.databaseBuilder(
                    context.applicationContext,
                    BaizeRoomDatabase::class.java,
                    "baize_local_room.db"
                )
                    .allowMainThreadQueries()
                    .fallbackToDestructiveMigration()
                    .build()
                    .also { instance = it }
            }
        }
    }
}
