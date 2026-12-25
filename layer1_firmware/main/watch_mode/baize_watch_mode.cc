#include "baize_watch_mode.h"
#include "watch_intervention.h"
#include "watch_perf.h"
#include "screen_input.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <memory>

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <sys/stat.h>
#include "baize_sdcard.h"
#include "settings.h"

namespace baize_watch {
namespace {
constexpr char kTag[] = "BaizeWatch";
constexpr unsigned kPsram = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
constexpr unsigned kDma = MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL;
constexpr size_t kDmaFloor = 34 * 1024, kCanvasBytes = kWidth * kHeight * 2, kReplyBytes = 16384;
constexpr size_t kBakedDialBytes = static_cast<size_t>(kDialSize) * kDialSize * sizeof(uint16_t); // 111,392 B
constexpr int kVoiceFrameIntervalMs = 90;
extern const uint8_t pack_start[] asm("_binary_baize_watch_pack_bin_start");

int64_t Millis() { return esp_timer_get_time() / 1000; }
const cJSON* Field(const cJSON* object, const char* key) { return cJSON_GetObjectItemCaseSensitive(object, key); }
std::string_view Text(const cJSON* object, const char* key) {
    const char* value = cJSON_GetStringValue(Field(object, key));
    return value ? std::string_view(value) : std::string_view{};
}
bool Flag(const cJSON* object, const char* key) { return cJSON_IsTrue(Field(object, key)); }
int64_t Number(const cJSON* object, const char* key) {
    const auto* field = Field(object, key);
    if (!cJSON_IsNumber(field) || !std::isfinite(field->valuedouble) || std::abs(field->valuedouble) > 9e15) return 0;
    return static_cast<int64_t>(field->valuedouble);
}
uint16_t U16(const uint8_t* p) { return p[0] | (p[1] << 8); }

bool Expand(const uint8_t* input, size_t input_size, uint8_t* output, size_t output_size) {
    size_t cursor = 4;
    size_t written = 0;
    auto extend = [&](size_t& length) {
        if (length != 15) return true;
        while (cursor < input_size) {
            const uint8_t extra = input[cursor++];
            length += extra;
            if (length > output_size) return false;
            if (extra != 255) return true;
        }
        return false;
    };
    while (cursor < input_size) {
        const uint8_t token = input[cursor++];
        size_t literals = token >> 4;
        if (!extend(literals) || literals > output_size - written || literals > input_size - cursor) return false;
        std::memcpy(output + written, input + cursor, literals);
        cursor += literals;
        written += literals;
        if (cursor == input_size) return written == output_size;
        if (input_size - cursor < 2) return false;
        const size_t distance = U16(input + cursor);
        cursor += 2;
        size_t match = token & 15;
        if (!distance || distance > written || !extend(match) || match + 4 > output_size - written) return false;
        const size_t source = written - distance;
        for (size_t i = 0; i < match + 4; ++i) output[written + i] = output[source + i];
        written += match + 4;
    }
    return false;
}

bool ReadAsset(const uint8_t* buf, unsigned length, const EmbeddedAsset& input, ImageAsset& out) {
    if (length < 12 || buf[0] != 0x19 || (buf[1] != 0x12 && buf[1] != 0x14) || U16(buf + 2) != 0 ||
        U16(buf + 4) != input.width || U16(buf + 6) != input.height || U16(buf + 8) != input.width * 2) return false;
    const unsigned area = input.width * input.height;
    const bool with_alpha = buf[1] == 0x14;
    if (length != 12 + area * (with_alpha ? 3 : 2)) return false;
    out = {buf + 12, with_alpha ? buf + 12 + area * 2 : nullptr, int(input.width), int(input.height)};
    return true;
}

Todo ParseTodo(const cJSON* data) {
    Todo item;
    item.id = Text(data, "item_id");
    item.source_id = Text(data, "source_id");
    item.source = Text(data, "source");
    item.category = Painter::Clean(Text(data, "category"));
    item.title = Painter::Clean(Text(data, "title"));
    item.summary = Painter::Clean(Text(data, "summary"));
    item.detail = Painter::Clean(Text(data, "detail"));
    item.status = Text(data, "status");
    item.trigger_time = Text(data, "trigger_time");
    item.trigger_date = Text(data, "trigger_date");
    item.trigger_clock = Text(data, "trigger_clock");
    item.updated_clock = Text(data, "updated_clock");
    item.trigger_epoch = Number(data, "trigger_epoch");
    item.expire_epoch = Number(data, "expire_epoch");
    item.carousel = Flag(data, "carousel");
    const cJSON* action;
    cJSON_ArrayForEach(action, Field(data, "actions")) {
        const char* name = cJSON_GetStringValue(action);
        if (!name) continue;
        if (std::strcmp(name, "ack") == 0) item.actions |= 1;
        if (std::strcmp(name, "snooze") == 0) item.actions |= 2;
        if (std::strcmp(name, "cancel") == 0) item.actions |= 4;
    }
    return item;
}

Face ClampFacePref(int pref) {
    return static_cast<Face>(std::clamp(pref, 0, kFaceCount - 1));
}
}  // namespace

BaizeWatchMode& BaizeWatchMode::Get() {
    static BaizeWatchMode watch;
    return watch;
}

void BaizeWatchMode::AttachLocked(lv_obj_t* parent, std::function<void()> z_order) {
    std::lock_guard<std::mutex> lock(mutex_);
    parent_ = parent;
    z_order_ = std::move(z_order);
    if (timer_) return;
    image_ = lv_image_create(parent_);
    lv_obj_add_flag(image_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(image_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(image_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(image_, 0, 0);
    lv_obj_set_size(image_, kWidth, kHeight);
    lv_obj_add_event_cb(image_, [](lv_event_t* e) {
        auto* obj = static_cast<lv_obj_t*>(lv_event_get_current_target(e));
        const lv_area_t* area = lv_event_get_cover_area(e);
        if (!area || lv_image_get_src(obj) == nullptr) return;
        if (area->x1 >= 0 && area->y1 >= 0 && area->x2 < kWidth && area->y2 < kHeight) {
            lv_event_set_cover_res(e, LV_COVER_RES_COVER);
            lv_event_stop_processing(e);
        }
    }, static_cast<lv_event_code_t>(LV_EVENT_COVER_CHECK | LV_EVENT_PREPROCESS), nullptr);
    auto* display = lv_obj_get_display(parent_);
    WatchPerf::Get().AttachDisplay(display);
    lv_display_add_event_cb(display, [](lv_event_t* event) {
        auto* target = static_cast<lv_display_t*>(lv_event_get_current_target(event));
        if (lv_display_flush_is_last(target)) {
            static_cast<BaizeWatchMode*>(lv_event_get_user_data(event))->OnDisplayFlush();
        }
    }, LV_EVENT_FLUSH_START, this);
    timer_ = lv_timer_create([](lv_timer_t* timer) {
        auto* watch = static_cast<BaizeWatchMode*>(lv_timer_get_user_data(timer));
        if (watch->TickLocked()) lv_refr_now(lv_obj_get_display(watch->parent_));
    }, 8, this);
}

void BaizeWatchMode::ReleaseMemory() {
    heap_caps_free(canvas_);
    heap_caps_free(baked_dial_base_);
    heap_caps_free(pool_);
    heap_caps_free(reply_);
    heap_caps_free(buf_curr_);
    heap_caps_free(buf_next_);
    FreeStars();
    buf_curr_ = buf_next_ = nullptr;
    baked_dial_base_ = nullptr;
    baked_state_ = {};
    canvas_ = nullptr;
    canvas_dsc_ = {};
    canvas_corners_masked_ = false;
    InvalidateDialCaches();
    pool_ = nullptr;
    reply_ = nullptr;
}

void BaizeWatchMode::DetachLocked() {
    std::lock_guard<std::mutex> lock(mutex_);
    active_.store(false);
    wants_gravity_.store(false);
    if (timer_) lv_timer_delete(timer_);
    if (image_) lv_obj_delete(image_);
    timer_ = nullptr;
    image_ = parent_ = nullptr;
    z_order_ = {};
    ReleaseMemory();
}

void BaizeWatchMode::RaiseLocked() {
    if (image_ && !lv_obj_has_flag(image_, LV_OBJ_FLAG_HIDDEN)) lv_obj_move_foreground(image_);
}

bool BaizeWatchMode::PrepareAssetsLocked() {
    if (pool_) return true;
    const uint32_t count = uint32_t(U16(pack_start)) | (uint32_t(U16(pack_start + 2)) << 16);
    if (!count || count > 2 * 1024 * 1024) return false;
    constexpr size_t scratch_capacity = kCanvasBytes + 4096;
    pool_ = static_cast<uint8_t*>(heap_caps_malloc(count, kPsram));
    canvas_ = static_cast<uint16_t*>(heap_caps_aligned_alloc(64, scratch_capacity, kPsram));
    baked_dial_base_ = static_cast<uint16_t*>(heap_caps_aligned_alloc(64, kBakedDialBytes, kPsram));
    reply_ = static_cast<char*>(heap_caps_malloc(kReplyBytes, kPsram));
    if (!canvas_ || !baked_dial_base_ || !pool_ || !reply_) {
        ESP_LOGW(kTag, "Watch PSRAM allocation failed: image=%d canvas=%d baked=%d reply=%d largest=%u",
                 pool_ != nullptr, canvas_ != nullptr, baked_dial_base_ != nullptr, reply_ != nullptr,
                 unsigned(heap_caps_get_largest_free_block(kPsram)));
        ReleaseMemory();
        return false;
    }
    if (!Expand(pack_start, kPackedImageBytes, pool_, count)) {
        ESP_LOGW(kTag, "Watch image decode failed: compressed=%u expected=%u", kPackedImageBytes, unsigned(count));
        ReleaseMemory();
        return false;
    }
    struct stat watch_dir_st{};
    const bool check_sd_overrides = BaizeSdCard::GetInstance().IsLiveVfsMounted() &&
                                    stat("/sdcard/baize/watch", &watch_dir_st) == 0;
    for (size_t i = 0; i < std::size(kEmbeddedAssets); ++i) {
        const auto& asset = kEmbeddedAssets[i];
        auto* destination = pool_ + asset.offset;
        if (asset.offset + asset.size > count || !ReadAsset(destination, asset.size, asset, assets_[i])) {
            ReleaseMemory();
            return false;
        }
        if (check_sd_overrides) {
            char path[96];
            std::snprintf(path, sizeof(path), "/sdcard/baize/watch/%s", asset.file);
            if (auto* file = std::fopen(path, "rb")) {
                uint8_t* scratch = reinterpret_cast<uint8_t*>(canvas_);
                const size_t request = std::min<size_t>(scratch_capacity, asset.size);
                const auto n = std::fread(scratch, 1, request, file);
                const bool exact = std::fgetc(file) == EOF && !std::ferror(file);
                std::fclose(file);
                ImageAsset override_asset;
                if (n == asset.size && exact && ReadAsset(scratch, asset.size, asset, override_asset)) {
                    std::memcpy(destination, scratch, asset.size);
                    ReadAsset(destination, asset.size, asset, assets_[i]);
                }
            }
        }
    }
    EnsureDefaultStarsLocked();
    canvas_corners_masked_ = false;
    InvalidateDialCaches();
    ESP_LOGI(kTag, "Watch PSRAM assets=%u canvas=%u baked=%u reply=%u, internal DMA free=%u, PSRAM free=%u",
             unsigned(count), unsigned(scratch_capacity), unsigned(kBakedDialBytes), unsigned(kReplyBytes),
             unsigned(heap_caps_get_free_size(kDma)), unsigned(heap_caps_get_free_size(kPsram)));
    return true;
}

bool BaizeWatchMode::Preload() {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!parent_ || !PrepareAssetsLocked()) return false;
    Settings prefs("baize", false);
    orientation_ = prefs.GetInt("watch_axis", 1) & 7;
    face_ = ClampFacePref(prefs.GetInt("watch_face", 0));
    return true;
}

bool BaizeWatchMode::CanEnterLocked() const {
    return image_ && pool_ && canvas_ && heap_caps_get_free_size(kDma) >= kDmaFloor;
}

bool BaizeWatchMode::SetActive(bool active) {
    std::lock_guard<std::mutex> lock(mutex_);
    waiting_mode_ = false;
    ResetSwipe();
    if (active == Active()) return true;
    if (active && (!image_ || !PrepareAssetsLocked() || !CanEnterLocked())) {
        ESP_LOGW(kTag, "Watch entry unavailable: canvas=%d DMA SRAM free=%u (floor=%u)",
                 image_ && canvas_, unsigned(heap_caps_get_free_size(kDma)), unsigned(kDmaFloor));
        return false;
    }
    active_.store(active);
    if (active) {
        Settings settings("baize", false);
        orientation_ = settings.GetInt("watch_axis", 1) & 7;
        ChangeFace(ClampFacePref(settings.GetInt("watch_face", 0)));
        ChangePage(Page::Face);
    } else {
        wants_gravity_.store(false);
        orb_.Freeze();
        SetPrivacyLocked(true, locked_, true);
        request_.clear();
        // Return 307.2 KB offscreen swipe buffers to PSRAM pool while in Desktop mode!
        heap_caps_free(buf_curr_);
        heap_caps_free(buf_next_);
        buf_curr_ = buf_next_ = nullptr;
    }
    InvalidateDialCaches();
    dirty_ = true;
    return true;
}

int BaizeWatchMode::FacePreference() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return static_cast<int>(face_);
}

void BaizeWatchMode::FeedGravity(float ax, float ay, float az) {
    if (!WantsGravity()) return;
    const float length = std::sqrt(ax * ax + ay * ay + az * az);
    if (!std::isfinite(length) || length < 0.3f || length > 2.2f) return;
    std::lock_guard<std::mutex> lock(mutex_);
    if (!WantsGravity()) return;
    const auto screen = baize_input::ProjectWatchGravity(ax, ay, orientation_);
    gravity_ = {screen.x, screen.y};
    gravity_valid_ = true;
}

void BaizeWatchMode::SetOrientation(int orientation) {
    std::lock_guard<std::mutex> lock(mutex_);
    orientation_ = orientation & 7;
    gravity_ = {};
    orb_.ResetMotion();
    gravity_valid_ = false;
}

bool BaizeWatchMode::TakeReminderWake() {
    std::lock_guard<std::mutex> lock(mutex_);
    const bool wake = wake_for_reminder_;
    wake_for_reminder_ = false;
    return wake;
}

void BaizeWatchMode::SetAmbient(bool asleep, bool quiet) {
    std::lock_guard<std::mutex> lock(mutex_);
    quiet_ = quiet;
    if (asleep_ == asleep) return;
    drawn_avatar_ = displayed_avatar_ = {};
    if (asleep_ && !asleep && face_ == Face::Pink && page_ == Page::Face) {
        morph_ = morph_target_ = 1;
        slide_at_ = 0;
    }
    asleep_ = asleep;
    if (asleep) {
        ResetSwipe();
        wants_gravity_.store(false);
        gravity_valid_ = false;
        orb_.Freeze();
    }
    InvalidateDialCaches();
    dirty_ = true;
}

void BaizeWatchMode::SetReadings(int bpm, float temp, float humidity, bool hr_valid, bool env_valid) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (bpm_ == bpm && temp_ == temp && humidity_ == humidity && hr_valid_ == hr_valid && env_valid_ == env_valid) return;
    bpm_ = bpm;
    temp_ = temp;
    humidity_ = humidity;
    hr_valid_ = hr_valid;
    env_valid_ = env_valid;
    dirty_ = true;
}

void BaizeWatchMode::SetAudioMeters(std::function<uint32_t()> mic, std::function<uint32_t()> speaker) {
    std::lock_guard<std::mutex> lock(mutex_);
    mic_ = std::move(mic);
    speaker_ = std::move(speaker);
}

void BaizeWatchMode::SetConnected(bool connected) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!connected) {
        online_ = false;
        incoming_.clear();
        ClearStarTitles();
        revision_ = turn_ = reply_seq_ = 0;
        asr_started_ = asr_final_ = false;
        if (page_ == Page::Wake) ChangePage(ReturnPage(Page::Wake));
        if (phase_ != Phase::Idle || page_ == Page::Dialogue) {
            reply_status_ = "连接已断开";
            voice_notice_until_ = Millis() + 2600;
        }
        if (!pending_request_.empty()) action_failed_ = true;
        pending_request_.clear();
        InvalidateDialCaches();
    }
    dirty_ = true;
}

bool BaizeWatchMode::IsLocked() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return locked_;
}

std::string BaizeWatchMode::DebugStateJson() const {
    std::lock_guard<std::mutex> lock(mutex_);
    static constexpr const char* pages[] = {"face", "cards", "list", "detail", "reminder", "wake", "dialogue"};
    static constexpr const char* faces[] = {"pink", "digital", "stars"};
    static constexpr const char* phases[] = {"idle", "listening", "thinking", "speaking"};
    char motion[280];
    std::snprintf(motion, sizeof(motion),
                  ",\"drag\":%d,\"swipe_frames\":%u,\"swipe_fps\":%.1f,\"lcd_fps\":%.1f,\"orb_x\":%.1f,\"orb_y\":%.1f,\"rotation\":%.1f,\"morph\":%.3f,\"morph_target\":%.1f",
                  int(std::lround(swipe_.offset)), swipe_frames_last_, swipe_fps_, lcd_fps_,
                  orb_.position.x, orb_.position.y, orb_.rotation, morph_, morph_target_);
    return std::string("{\"active\":") + (Active() ? "true" : "false") +
        ",\"gravity_sampling\":" + (WantsGravity() ? "true" : "false") +
        ",\"quiet\":" + (quiet_ ? "true" : "false") + ",\"asleep\":" + (asleep_ ? "true" : "false") +
        ",\"page\":\"" + pages[static_cast<unsigned>(page_)] + "\",\"face\":\"" +
        faces[static_cast<unsigned>(face_)] + "\",\"phase\":\"" +
        phases[static_cast<unsigned>(phase_)] + "\",\"wake_from\":\"" +
        pages[static_cast<unsigned>(wake_from_)] + "\",\"card_index\":" + std::to_string(cards_index_) +
        ",\"list_scroll\":" + std::to_string(list_scroll_) +
        ",\"intervention\":" + WatchInterventionManager::Get().DebugJson() + motion + "}";
}

void BaizeWatchMode::RequestFullRedraw() {
    std::lock_guard<std::mutex> lock(mutex_);
    InvalidateDialCaches();
    dirty_ = true;
}

void BaizeWatchMode::SetPrivacyLocked(bool guest, bool locked, bool reset) {
    if (reset || guest_ != guest || locked_ != locked) {
        ResetSwipe();
        wake_background_ready_ = false;
        ClearStarTitles();
        last_sync_epoch_ = 0;
        voice_notice_until_ = 0;
        butterfly_tap_ = 0;
        revision_ = 0;
        todos_.clear();
        incoming_.clear();
        list_hits_.clear();
        due_id_.clear();
        due_queue_.clear();
        detail_id_.clear();
        pending_request_.clear();
        pending_reminder_.clear();
        cards_index_ = list_scroll_ = 0;
        asr_.clear();
        user_.clear();
        reply_status_.clear();
        reply_length_ = 0;
        asr_final_ = false;
        hide_reply_ = true;
        wake_for_reminder_ = false;
        if (page_ == Page::Detail || page_ == Page::Reminder) ChangePage(Page::Cards);
        if (page_ == Page::Wake && (wake_from_ == Page::Detail || wake_from_ == Page::Reminder)) wake_from_ = Page::Cards;
        InvalidateDialCaches();
    }
    guest_ = guest;
    locked_ = locked;
    dirty_ = true;
}

void BaizeWatchMode::SetPrivacy(bool guest, bool locked, bool reset) {
    std::lock_guard<std::mutex> lock(mutex_);
    SetPrivacyLocked(guest, locked, reset);
}

bool BaizeWatchMode::IsProtocolType(std::string_view type) {
    return type == "baize.watch_sync" || type == "baize.watch_privacy" || type == "baize.watch_asr_partial" ||
           type == "baize.watch_asr_final" || type == "baize.watch_reply_delta" ||
           type == "baize.watch_todo_result" || type == "baize.watch_reminder_due";
}

void BaizeWatchMode::Handle(const cJSON* root) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!Active()) return;
    const auto type = Text(root, "type");
    if (type == "baize.watch_sync") {
        const bool has_clock = cJSON_IsNumber(Field(root, "epoch_ms"));
        if (has_clock) {
            sync_epoch_ms_ = Number(root, "epoch_ms");
            sync_monotonic_ms_ = Millis();
            offset_minutes_ = std::clamp<int>(Number(root, "tz_offset_min"), -720, 840);
        }
        online_ = Flag(root, "online");
        if (online_) {
            SetPrivacyLocked(Flag(root, "is_guest"), Flag(root, "locked"), false);
            const auto rev = static_cast<unsigned>(Number(root, "revision"));
            const auto offset = Number(root, "offset");
            if (offset == 0 && rev != 0) {
                incoming_.clear();
                revision_ = rev;
            }
            if (rev != revision_ || offset != static_cast<int64_t>(incoming_.size())) return;
            const cJSON* raw;
            cJSON_ArrayForEach(raw, Field(root, "items")) {
                if (!guest_ && !locked_) incoming_.push_back(ParseTodo(raw));
            }
            if (Flag(root, "complete")) {
                const size_t prev_count = todos_.size();
                const auto* old = Card();
                const auto selected = old ? old->id : std::string{};
                todos_.swap(incoming_);
                incoming_.clear();
                last_sync_epoch_ = UtcNow();
                int index = 0;
                for (const auto& item : todos_) {
                    if (!item.carousel) continue;
                    if (item.id == selected) { cards_index_ = index; break; }
                    ++index;
                }
                cards_index_ = std::clamp(cards_index_, 0, std::max(0, int(CarouselCount()) - 1));
                if (page_ == Page::Reminder) {
                    const auto* due = Find(due_id_);
                    if (!due || due->trigger_epoch > UtcNow()) Back();
                }
                if (page_ == Page::Detail && !Find(detail_id_)) Back();
                InvalidateDialCaches();
                cards_bg_valid_ = false;
                cards_drag_cached_ = false;
                cards_bg_flushed_ = false;
                list_cache_valid_ = false;
                list_bg_flushed_ = false;
                dirty_ = true;
                if (todos_.size() != prev_count || rev <= 2) {
                    ESP_LOGI(kTag, "[WATCH-SYNC] Committed rev=%u items=%u carousel=%u guest=%d locked=%d",
                             rev, unsigned(todos_.size()), unsigned(CarouselCount()), int(guest_), int(locked_));
                }
            }
        }
    } else if (type == "baize.watch_privacy") {
        SetPrivacyLocked(Flag(root, "is_guest"), Flag(root, "locked"), Flag(root, "reset"));
    } else if (type == "baize.watch_reminder_due") {
        const auto id = Text(Field(root, "item"), "item_id");
        const auto* item = Find(id);
        if (item && !locked_ && !guest_ && !((asleep_ || quiet_) && item->category != "约定提醒")) {
            const auto occurrence = item->id + ":" + item->trigger_time;
            if (std::find(seen_reminders_.begin(), seen_reminders_.end(), occurrence) == seen_reminders_.end()) {
                seen_reminders_[next_reminder_slot_] = occurrence;
                next_reminder_slot_ = (next_reminder_slot_ + 1) % seen_reminders_.size();
                due_queue_.push_back(item->id);
                wake_for_reminder_ = item->category == "约定提醒";
                ShowPendingReminder();
            }
        }
    } else if (type == "baize.watch_todo_result") {
        if (Text(root, "request_id") != pending_request_) return;
        const bool ok = Flag(root, "ok");
        if (ok) {
            const auto* result = Field(root, "result");
            std::string_view status = Text(result, "status");
            if (status == "acknowledged" || status == "cancelled") {
                const auto id = pending_reminder_;
                todos_.erase(std::remove_if(todos_.begin(), todos_.end(), [&](const Todo& t) { return t.source_id == id; }), todos_.end());
            }
            if (page_ == Page::Reminder || page_ == Page::Detail) {
                const auto* displayed = Find(page_ == Page::Reminder ? due_id_ : detail_id_);
                if (!displayed || displayed->source_id == pending_reminder_) Back();
            }
        }
        pending_request_.clear();
        pending_reminder_.clear();
        action_failed_ = !ok;
        cards_bg_valid_ = false;
        cards_drag_cached_ = false;
        cards_bg_flushed_ = false;
        list_cache_valid_ = false;
        list_bg_flushed_ = false;
    } else if (type == "baize.watch_asr_partial" || type == "baize.watch_asr_final" || type == "baize.watch_reply_delta") {
        const auto turn = static_cast<unsigned>(Number(root, "turn_id"));
        if (!turn || turn < turn_ || locked_ || voice_cancelled_) return;
        if (type == "baize.watch_asr_partial" && turn > turn_ &&
            (phase_ == Phase::Listening || phase_ == Phase::Thinking)) {
            asr_started_ = true;
            turn_ = turn;
            asr_final_ = false;
            asr_.clear();
            hide_reply_ = false;
            reply_seq_ = 0;
            reply_gap_ = false;
        }
        if (!asr_started_ || turn_ != turn) return;
        if (type == "baize.watch_asr_partial" && !asr_final_) {
            asr_ = Painter::Clean(Text(root, "text"));
        } else if (type == "baize.watch_asr_final" && !asr_final_) {
            asr_final_ = true;
            hide_reply_ = false;
            user_ = Painter::Clean(Text(root, "text"));
            reply_status_ = Flag(root, "retry") ? "没听清，请再说一次" : "正在思考";
            reply_length_ = 0;
            follow_tail_ = true;
            dialogue_scroll_ = 0;
            if (page_ == Page::Wake) ChangePage(Page::Dialogue);
        } else if (type == "baize.watch_reply_delta" && asr_final_ && turn_ == turn && !hide_reply_) {
            const auto seq = static_cast<unsigned>(Number(root, "seq"));
            if (seq <= reply_seq_) return;
            if (seq != reply_seq_ + 1) {
                reply_gap_ = true;
                reply_status_ = "部分文字未送达";
            }
            reply_seq_ = seq;
            const auto clean = Painter::Clean(Text(root, "text"));
            if (reply_ && reply_length_ + clean.size() < kReplyBytes) {
                std::memcpy(reply_ + reply_length_, clean.data(), clean.size());
                reply_length_ += clean.size();
            } else if (!clean.empty()) {
                reply_status_ = "回复过长";
            }
            const auto status = Text(root, "status");
            if (status == "offline") reply_status_ = "连接中断，点按重试";
            else if (!reply_gap_ && (reply_status_ == "正在思考" ||
                     (status == "end" && reply_status_ != "回复过长"))) reply_status_.clear();
        }
    }
    dirty_ = true;
}

void BaizeWatchMode::SetVoicePhase(Phase phase) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (phase_ == phase) return;
    const Phase before = phase_;
    phase_ = phase;
    last_voice_frame_ = 0;
    if (phase == Phase::Listening) {
        waiting_mode_ = false;
        voice_cancelled_ = false;
        ResetSwipe();
    }
    if (!Active()) return;
    if (phase == Phase::Listening) {
        butterfly_tap_ = 0;
        asr_.clear();
        asr_started_ = false;
        asr_final_ = false;
        voice_cancelled_ = false;
        voice_notice_until_ = 0;
        if (page_ != Page::Wake && page_ != Page::Dialogue) {
            wake_from_ = page_;
            wake_at_ = Millis();
            ChangePage(Page::Wake);
        }
        orb_.Freeze();
    } else if (phase == Phase::Idle && page_ == Page::Wake && before != Phase::Idle && !asr_final_) {
        asr_started_ = false;
        ChangePage(ReturnPage(Page::Wake));
    } else if (phase == Phase::Idle) {
        ShowPendingReminder();
    }
    InvalidateDialCaches();
    dirty_ = true;
}

void BaizeWatchMode::CancelVoice() {
    std::lock_guard<std::mutex> lock(mutex_);
    CancelVoiceLocked();
}

void BaizeWatchMode::ClearVoiceCancel() {
    std::lock_guard<std::mutex> lock(mutex_);
    voice_cancelled_ = false;
}

bool BaizeWatchMode::VoiceWasCancelled() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return Active() && voice_cancelled_;
}

void BaizeWatchMode::CancelVoiceLocked() {
    voice_cancelled_ = true;
    asr_.clear();
    asr_started_ = asr_final_ = false;
    if (page_ == Page::Wake) ChangePage(ReturnPage(Page::Wake));
    dirty_ = true;
}

void BaizeWatchMode::ShowVoiceUnavailable(const char* message) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!Active()) return;
    reply_status_ = message;
    voice_notice_until_ = Millis() + 2600;
    InvalidateDialCaches();
    dirty_ = true;
}

int64_t BaizeWatchMode::UtcNow() const {
    return sync_epoch_ms_ ? (sync_epoch_ms_ + Millis() - sync_monotonic_ms_) / 1000 : std::time(nullptr);
}

tm BaizeWatchMode::LocalTime(int64_t epoch) const {
    time_t stamp = (epoch ? epoch : UtcNow()) + offset_minutes_ * 60;
    tm local{};
    gmtime_r(&stamp, &local);
    return local;
}

std::string BaizeWatchMode::DateLabel() const {
    const char* day[] = {"日", "一", "二", "三", "四", "五", "六"};
    const auto local = LocalTime();
    char value[32];
    std::snprintf(value, sizeof(value), "%d月%d日 周%s", local.tm_mon + 1, local.tm_mday, day[local.tm_wday]);
    return value;
}

void BaizeWatchMode::ChangeFace(Face face) {
    face_ = face;
    face_paused_at_ = 0;
    last_clock_ = -1;
    drawn_avatar_ = displayed_avatar_ = {};
    butterfly_enter_ = (face == Face::Pink) ? Millis() : 0;
    butterfly_tap_ = 0;
    last_butterfly_frame_ = -1;
    slide_at_ = 0;
    if (face == Face::Stars) {
        EnsureDefaultStarsLocked();
        orb_.Freeze();
    } else {
        orb_.Reset(face == Face::Pink ? kPinkStart : kDigitalSeat);
        morph_ = (face == Face::Pink) ? 0.f : 1.f;
        morph_target_ = 1.f - morph_;
    }
    blink_until_ = 0;
    next_blink_ = Millis() + 2800;
    prev_star_count_ = 0;
    InvalidateDialCaches();
    dirty_ = true;
}

void BaizeWatchMode::ChangePage(Page page) {
    if (page_ != page) {
        const auto now = Millis();
        last_voice_frame_ = 0;
        wake_background_ready_ = false;
        if (page_ == Page::Face) face_paused_at_ = now;
        if (page == Page::Face && face_paused_at_) {
            const auto paused = now - face_paused_at_;
            if (slide_at_) slide_at_ += paused;
            if (butterfly_enter_) butterfly_enter_ += paused;
            if (blink_until_) blink_until_ += paused;
            next_blink_ += paused;
            face_paused_at_ = 0;
        }
        ResetSwipe();
        drawn_avatar_ = displayed_avatar_ = {};
        InvalidateDialCaches();
    }
    page_ = page;
    if (page != Page::Face) {
        orb_.Freeze();
        wants_gravity_.store(false);
        gravity_valid_ = false;
    }
    dirty_ = true;
}

void BaizeWatchMode::ToggleMorph() {
    if (face_ == Face::Stars) return;
    orb_.Freeze();
    morph_target_ = morph_target_ < 0.5f ? 1.f : 0.f;
    if (morph_target_ == 0.f) {
        slide_from_ = orb_.position;
        slide_to_ = (face_ == Face::Digital) ? kDigitalSeat : OrbPhysics::SafeSeat(slide_from_);
        if (std::hypot(slide_to_.x - slide_from_.x, slide_to_.y - slide_from_.y) > 2.f) slide_at_ = Millis();
    } else {
        slide_at_ = 0;
    }
    wants_gravity_.store(false);
    dirty_ = true;
}

void BaizeWatchMode::UpdateVisualState(int64_t now, float dt) {
    const auto epoch = UtcNow();
    const int64_t key = (page_ == Page::Face && face_ == Face::Pink) ? epoch : (epoch / 60);
    if (page_ == Page::Face && key != last_clock_) {
        dirty_ = true;
        last_clock_ = key;
    }
    if (voice_notice_until_ && now >= voice_notice_until_) {
        voice_notice_until_ = 0;
        dirty_ = true;
    }
    if ((page_ == Page::Cards || page_ == Page::List) && epoch != last_card_check_) {
        last_card_check_ = epoch;
        cards_index_ = std::clamp(cards_index_, 0, std::max(0, int(CarouselCount()) - 1));
        dirty_ = true;
    }
    if (page_ == Page::Face && face_ == Face::Stars) {
        UpdateStars(now, dt);
        return;
    }
    if (!pending_request_.empty() && now - action_started_ > 5500) {
        pending_request_.clear();
        action_failed_ = dirty_ = true;
        cards_bg_valid_ = false;
        cards_drag_cached_ = false;
        cards_bg_flushed_ = false;
    }
    if (page_ == Page::Wake || page_ == Page::Dialogue) {
        const auto& meter = (phase_ == Phase::Speaking) ? speaker_ : mic_;
        if (phase_ != Phase::Idle || energy_ > 0.005f) {
            const float e = meter && (phase_ == Phase::Listening || phase_ == Phase::Speaking)
                ? std::clamp(std::log1p(float(meter()) / 450.f) / 2.f, 0.f, 1.f) : 0.f;
            energy_ += (e - energy_) * std::min(1.f, dt / 0.100f);
            if (std::abs(energy_ - last_drawn_energy_) >= 0.055f ||
                (page_ == Page::Dialogue && phase_ == Phase::Thinking)) dirty_ = true;
        }
    }
    if (butterfly_tap_ && now - butterfly_tap_ >= 230) {
        butterfly_tap_ = 0;
        StartPageMotion({SwipeKind::Page, -1, Page::Cards}, Axis::Vertical, 190);
    }
    const bool animate = (page_ == Page::Face && !asleep_);
    if (animate && face_ == Face::Pink) {
        const bool fly = now - butterfly_enter_ < 900 || butterfly_tap_;
        const bool near = morph_ >= 0.999f &&
            (std::hypot(orb_.position.x - kButterfly.x, orb_.position.y - kButterfly.y) < 26 ||
             std::hypot(orb_.position.x - kBigButterfly.x, orb_.position.y - kBigButterfly.y) < 26);
        const bool idle_flap = now % 3100 < 555 || (now + 1100) % 3470 < 520;
        const auto frame = fly || near || idle_flap ? now / (fly || near ? 38 : 98) : -1;
        if (frame != last_butterfly_frame_) { last_butterfly_frame_ = frame; dirty_ = true; }
    }
    const bool avatar_pressed = swipe_.touched && swipe_.face_target == FaceTarget::Avatar;
    const bool rolling = animate && !avatar_pressed && !butterfly_tap_ && morph_ >= 0.999f && morph_target_ >= 0.999f && !slide_at_;
    wants_gravity_.store(rolling);
    if (!animate) return;
    if (slide_at_) {
        const float a = std::clamp(float(now - slide_at_) / 115.f, 0.f, 1.f);
        const float ease = a * a * (3 - 2 * a);
        orb_.position = {slide_from_.x + (slide_to_.x - slide_from_.x) * ease,
                         slide_from_.y + (slide_to_.y - slide_from_.y) * ease};
        if (a >= 1.f) slide_at_ = 0;
        dirty_ = true;
    } else if (morph_ != morph_target_) {
        const float duration = morph_target_ > morph_ ? 0.850f : 0.450f;
        if (morph_target_ > morph_) morph_ = std::min(morph_target_, morph_ + dt / duration);
        else morph_ = std::max(morph_target_, morph_ - dt / duration);
        dirty_ = true;
    } else if (rolling && gravity_valid_) {
        dirty_ = orb_.Step(gravity_, dt, face_) || dirty_;
    } else if (face_ == Face::Digital && morph_ == 0.f && now >= next_blink_) {
        blink_until_ = now + 105;
        next_blink_ = now + 4900;
        dirty_ = true;
    }
    if (blink_until_ && now >= blink_until_) { blink_until_ = 0; dirty_ = true; }
}

void BaizeWatchMode::InvalidateDialCaches() {
    swipe_canvas_synced_ = false;
    swipe_curr_captured_ = false;
    swipe_next_valid_ = false;
    swipe_prev_seam_ = -1;
    face_need_full_redraw_ = true;
    cards_bg_valid_ = false;
    cards_drag_cached_ = false;
    cards_bg_flushed_ = false;
    dialog_cache_valid_ = false;
    dialog_bg_flushed_ = false;
    list_cache_valid_ = false;
    list_bg_flushed_ = false;
    wake_background_ready_ = false;
}

void BaizeWatchMode::EnsureCanvasCornersMasked() {
    if (canvas_corners_masked_ || !canvas_) return;
    const auto* lut = GetCircleRowLut();
    for (int y = 0; y < kHeight; ++y) {
        const auto span = lut[y];
        uint16_t* row = canvas_ + y * kWidth;
        if (span.x0 > span.x1) {
            std::memset(row, 0, kWidth * sizeof(uint16_t));
        } else {
            if (span.x0 > 0) std::memset(row, 0, static_cast<size_t>(span.x0) * sizeof(uint16_t));
            if (span.x1 + 1 < kWidth) {
                std::memset(row + span.x1 + 1, 0, static_cast<size_t>(kWidth - 1 - span.x1) * sizeof(uint16_t));
            }
        }
    }
    canvas_corners_masked_ = true;
}

void BaizeWatchMode::DrainLockFreeInputsLocked() {
    LockFreeTouchEvent events[12];
    const size_t n = WatchPerf::Get().DrainTouchEvents(events, 12);
    for (size_t i = 0; i < n; ++i) {
        const auto& ev = events[i];
        switch (ev.phase) {
            case LockFreeTouchPhase::Down:
                PointerDownLocked(ev.x, ev.y, ev.ts_ms, ev.desktop_eligible);
                break;
            case LockFreeTouchPhase::Move:
                PointerMoveLocked(ev.x, ev.y, ev.ts_ms);
                break;
            case LockFreeTouchPhase::Up:
                if (!PointerUpLocked(ev.x, ev.y, ev.ts_ms) && unconsumed_release_) {
                    const int dx = static_cast<int>(ev.x) - static_cast<int>(ev.start_x);
                    const int dy = static_cast<int>(ev.y) - static_cast<int>(ev.start_y);
                    unconsumed_release_(ev.start_x, ev.start_y, ev.x, ev.y,
                                        dx, ev.max_abs_dx, ev.max_dist, ev.dur_ms,
                                        dy, ev.max_abs_dy);
                }
                break;
            case LockFreeTouchPhase::Cancel:
                if (swipe_.touched) ResetSwipe();
                break;
        }
    }

    if (WantsGravity()) {
        LockFreeImuSample sample{};
        if (WatchPerf::Get().ReadLatestImuGravity(sample) && sample.seq != last_imu_seq_) {
            last_imu_seq_ = sample.seq;
            const float len2 = sample.ax_g * sample.ax_g + sample.ay_g * sample.ay_g + sample.az_g * sample.az_g;
            if (std::isfinite(len2) && len2 >= 0.09f && len2 <= 4.84f) {
                const auto screen = baize_input::ProjectWatchGravity(sample.ax_g, sample.ay_g, orientation_);
                gravity_ = {screen.x, screen.y};
                gravity_valid_ = true;
            }
        }
    }
}

void BaizeWatchMode::RenderScene(uint16_t* buf, int64_t now) {
    if (buf == canvas_) {
        swipe_canvas_synced_ = false;
        face_need_full_redraw_ = true;
        cards_bg_flushed_ = false;
        dialog_bg_flushed_ = false;
        list_bg_flushed_ = false;
    }
    Painter painter(buf, assets_);
    auto& iv = WatchInterventionManager::Get();
    if (iv.HasOverlay() && (iv.GetState() != IvState::IDLE_WATCHFACE || page_ == Page::Face)) {
        iv.DrawOverlay(painter, now);
        return;
    }
    DrawPage(painter, page_, now, true);
    if (page_ == Page::Face && WatchInterventionManager::Get().HasIdleJoggingDemoBanner()) {
        WatchInterventionManager::Get().DrawIdleJoggingBanner(painter);
    }
    if (voice_notice_until_ && page_ != Page::Dialogue && page_ != Page::Wake) {
        painter.GlassPanel(73, 93, 174, 33, 15, 0x1e1f32, 0x181929, 236, 38, false);
        painter.Text(reply_status_, 160, 109, 0xffe9ee);
    }
}

void BaizeWatchMode::DrawPage(Painter& painter, Page page, int64_t now, bool interactive) {
    switch (page) {
        case Page::Face: DrawFace(painter, now); break;
        case Page::Wake: DrawWake(painter, now, interactive); break;
        case Page::Dialogue: DrawDialogue(painter, interactive); break;
        default: DrawTodo(painter, page, interactive); break;
    }
}

void BaizeWatchMode::OnDisplayFlush() {
    std::lock_guard<std::mutex> lock(mutex_);
    displayed_avatar_ = drawn_avatar_;
    if (!motion_flush_pending_) return;
    motion_flush_pending_ = false;
    const int64_t now_us = esp_timer_get_time();
    if (now_us - lcd_last_us_ > 100000) lcd_frames_ = 0;
    if (!lcd_frames_++) lcd_first_us_ = now_us;
    else if (now_us > lcd_first_us_) lcd_fps_ = (lcd_frames_ - 1) * 1000000.f / (now_us - lcd_first_us_);
    lcd_last_us_ = now_us;
}

bool BaizeWatchMode::TickLocked() {
    const int64_t t_enter_us = esp_timer_get_time();
    std::lock_guard<std::mutex> lock(mutex_);
    DrainLockFreeInputsLocked();
    const int64_t t_after_input_us = esp_timer_get_time();
    WatchPerf::Get().MaybeReport(t_after_input_us, Active() && !WatchInterventionManager::Get().HasOverlay());
    if (waiting_mode_) return false;
    const bool moving = swipe_.axis != Axis::None && !swipe_.blocked;
    const bool full_frame = swipe_.target.kind == SwipeKind::Enter || swipe_.target.kind == SwipeKind::Exit;
    if (!image_ || !canvas_) return false;
    const bool hidden = lv_obj_has_flag(image_, LV_OBJ_FLAG_HIDDEN);
    if (!Active() && !moving) {
        if (!hidden) lv_obj_add_flag(image_, LV_OBJ_FLAG_HIDDEN);
        last_tick_ = 0;
        return false;
    }
    if (asleep_) {
        last_tick_ = 0;
        return false;
    }
    if (!canvas_dsc_.data) {
        canvas_dsc_.header.magic = LV_IMAGE_HEADER_MAGIC;
        canvas_dsc_.header.cf = LV_COLOR_FORMAT_RGB565;
        canvas_dsc_.header.w = kWidth;
        canvas_dsc_.header.h = kHeight;
        canvas_dsc_.header.stride = kWidth * 2;
        canvas_dsc_.data = reinterpret_cast<const uint8_t*>(canvas_);
        canvas_dsc_.data_size = kCanvasBytes;
        lv_image_set_src(image_, &canvas_dsc_);
    }
    const int64_t now = Millis();
    const float dt = last_tick_ ? std::min(0.05f, (now - last_tick_) / 1000.f) : 0.014f;
    last_tick_ = now;
    auto& iv = WatchInterventionManager::Get();
    const auto iv_active_for_page = [&]() {
        return iv.HasOverlay() && (iv.GetState() != IvState::IDLE_WATCHFACE || page_ == Page::Face);
    };
    const bool iv_overlay = iv_active_for_page();
    if (iv_overlay != prev_iv_overlay_) {
        prev_iv_overlay_ = iv_overlay;
        InvalidateDialCaches();
        dirty_ = true;
    }
    if (Active() && iv.Tick(now)) {
        if (iv_active_for_page() != prev_iv_overlay_) {
            prev_iv_overlay_ = iv_active_for_page();
            InvalidateDialCaches();
        }
        dirty_ = true;
    }
    if (!moving && Active() && !iv_active_for_page()) UpdateVisualState(now, dt);
    if (!dirty_ && !swipe_.began) return false;

    const bool voice_frame = !moving &&
        (page_ == Page::Wake || (page_ == Page::Dialogue && (phase_ != Phase::Idle || energy_ > 0.005f)));
    if (voice_frame && last_voice_frame_ && now - last_voice_frame_ < kVoiceFrameIntervalMs) return false;
    if (voice_frame) {
        last_voice_frame_ = now;
        last_drawn_energy_ = energy_;
    }

    static constexpr lv_area_t kCircleBands[3] = {
        {59, 2, 260, 56}, {42, 57, 277, 182}, {59, 183, 260, 237},
    };
    lv_area_t dirty_areas[16]{};
    int dirty_cnt = 0;
    bool use_dirty_areas = false;

    drawn_avatar_ = {};
    const bool iv_custom_render = iv_active_for_page() || (page_ == Page::Face && iv.HasIdleJoggingDemoBanner());
    if (!RenderMotion(now, dirty_areas, dirty_cnt, 16, use_dirty_areas)) {
        if (!Active()) return false;
        if (iv_custom_render) {
            RenderScene(canvas_, now);
            Painter(canvas_, assets_).Mask();
            canvas_corners_masked_ = true;
        } else if (page_ == Page::Face) {
            if (!RenderFaceDirtyRects(now, dirty_areas, dirty_cnt, 16)) {
                dirty_ = false;
                drawn_avatar_ = CurrentAvatarHitArea();
                return false;
            }
            use_dirty_areas = true;
            drawn_avatar_ = CurrentAvatarHitArea();
        } else if (page_ == Page::Cards && !guest_ && !locked_ &&
                   !voice_notice_until_ && CarouselCount() > 0 && PrepareSwipeBuffers()) {
            ComposeCardsDrag(0.0f, -1, dirty_areas, dirty_cnt, 16, use_dirty_areas);
        } else if (page_ == Page::Dialogue && phase_ == Phase::Idle && energy_ <= 0.005f &&
                   !locked_ && !voice_notice_until_ && PrepareSwipeBuffers()) {
            bool full_circle = false;
            if (ComposeDialogueFastScroll(true, &dirty_areas[0], full_circle)) {
                if (!full_circle) {
                    dirty_cnt = 1;
                    use_dirty_areas = true;
                }
            } else {
                RenderScene(canvas_, now);
                Painter(canvas_, assets_).Mask();
                canvas_corners_masked_ = true;
            }
        } else if (page_ == Page::List && !guest_ && !locked_ &&
                   !voice_notice_until_ && PrepareSwipeBuffers()) {
            bool full_circle = false;
            if (ComposeListFastScroll(true, &dirty_areas[0], full_circle)) {
                if (!full_circle) {
                    dirty_cnt = 1;
                    use_dirty_areas = true;
                }
            } else {
                RenderScene(canvas_, now);
                Painter(canvas_, assets_).Mask();
                canvas_corners_masked_ = true;
            }
        } else {
            RenderScene(canvas_, now);
            Painter(canvas_, assets_).Mask();
            canvas_corners_masked_ = true;
        }
    }
    dirty_ = false;
    if (!hidden && use_dirty_areas && dirty_cnt == 0) {
        return false;
    }
    if (hidden) {
        lv_obj_remove_flag(image_, LV_OBJ_FLAG_HIDDEN);
        if (z_order_) z_order_();
        lv_obj_update_layout(parent_);
        lv_obj_invalidate(image_);
    } else if (use_dirty_areas) {
        for (int i = 0; i < dirty_cnt; ++i) {
            lv_obj_invalidate_area(image_, &dirty_areas[i]);
        }
    } else if (full_frame) {
        lv_obj_invalidate(image_);
    } else {
        for (const auto& area : kCircleBands) {
            lv_obj_invalidate_area(image_, &area);
        }
    }
    const int64_t t_done_us = esp_timer_get_time();
    WatchPerf::Get().RecordUiInputFetchUs(static_cast<uint32_t>(std::max<int64_t>(0, t_after_input_us - t_enter_us)));
    WatchPerf::Get().RecordCpuComposeUs(static_cast<uint32_t>(std::max<int64_t>(0, t_done_us - t_after_input_us)));
    motion_flush_pending_ = true;
    return true;
}

std::string BaizeWatchMode::TakeRequest() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::string request;
    request.swap(request_);
    return request;
}
}  // namespace baize_watch
