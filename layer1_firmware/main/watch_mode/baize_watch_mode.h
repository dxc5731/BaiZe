#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <ctime>
#include <deque>
#include <functional>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>

#include <cJSON.h>
#include <lvgl.h>
#include "generated/watch_assets_index.h"
#include "watch_orb_physics.h"

struct BaizeWatchStarSpec;

namespace baize_watch {

struct StarChart;
struct LockFreeTouchEvent;

inline constexpr int kTapSlop = 8, kTapLimitMs = 640;
inline constexpr int kDialSize = 2 * kRadius; // 236
inline constexpr int kDialLeft = (kWidth - kDialSize) / 2;  // 42
inline constexpr int kDialTop  = (kHeight - kDialSize) / 2; // 2
inline constexpr Point kDate{kDateX, kDateY}, kBigButterfly{105, 165}, kButterfly{126, 178};

struct CircleRowSpan {
    int16_t x0 = 160;    // inclusive start col inside D=236 circle
    int16_t x1 = 159;    // inclusive end col inside D=236 circle (x0 > x1 => outside circle)
    uint8_t edge_a = 0;  // 0..255 rim anti-aliasing weight
};

const CircleRowSpan* GetCircleRowLut();

struct WatchRect {
    int16_t x1 = 0, y1 = 0, x2 = -1, y2 = -1; // inclusive
    constexpr bool Valid() const { return x1 <= x2 && y1 <= y2; }
    constexpr int Area() const { return Valid() ? int(x2 - x1 + 1) * int(y2 - y1 + 1) : 0; }
};

inline constexpr bool RectIntersects(const WatchRect& a, const WatchRect& b) {
    return a.Valid() && b.Valid() && !(a.x2 < b.x1 || b.x2 < a.x1 || a.y2 < b.y1 || b.y2 < a.y1);
}

inline WatchRect RectUnion(const WatchRect& a, const WatchRect& b) {
    if (!a.Valid()) return b;
    if (!b.Valid()) return a;
    return {
        a.x1 < b.x1 ? a.x1 : b.x1,
        a.y1 < b.y1 ? a.y1 : b.y1,
        a.x2 > b.x2 ? a.x2 : b.x2,
        a.y2 > b.y2 ? a.y2 : b.y2,
    };
}

inline WatchRect RectClamp(const WatchRect& r, int min_x, int min_y, int max_x, int max_y) {
    if (!r.Valid()) return {};
    WatchRect c{
        static_cast<int16_t>(r.x1 < min_x ? min_x : r.x1),
        static_cast<int16_t>(r.y1 < min_y ? min_y : r.y1),
        static_cast<int16_t>(r.x2 > max_x ? max_x : r.x2),
        static_cast<int16_t>(r.y2 > max_y ? max_y : r.y2),
    };
    return c.Valid() ? c : WatchRect{};
}

// Simultaneous 32-bit R+B and G fixed-point alpha blend (64-step exact for 5/6-bit RGB565, zero division, zero float, always inlined!)
inline __attribute__((always_inline)) uint16_t BlendRgb565Fast(uint16_t bg, uint16_t fg, unsigned alpha255) {
    if (alpha255 == 0) return bg;
    if (alpha255 >= 254) return fg;
    const uint32_t a = (alpha255 + 2u) >> 2; // 0..64
    const uint32_t inv = 64u - a;
    const uint32_t rb = ((((fg & 0xF81Fu) * a) + ((bg & 0xF81Fu) * inv) + 0x00010020u) >> 6) & 0xF81Fu;
    const uint32_t g  = ((((fg & 0x07E0u) * a) + ((bg & 0x07E0u) * inv) + 0x00000400u) >> 6) & 0x07E0u;
    return static_cast<uint16_t>(rb | g);
}

struct Todo {
    std::string id, source, source_id, category, title, summary, detail;
    std::string trigger_time, trigger_date, trigger_clock, updated_clock, status;
    int64_t trigger_epoch = 0, expire_epoch = 0;
    bool carousel = false;
    unsigned actions = 0;
};

struct ImageAsset {
    const uint8_t* rgb = nullptr;
    const uint8_t* alpha = nullptr;
    int width = 0, height = 0;
};

class Painter {
public:
    explicit Painter(uint16_t* pixels, const ImageAsset* assets,
                     int buf_w = kWidth, int buf_h = kHeight, uint8_t* alpha_plane = nullptr)
        : clip_x0_(0), clip_y0_(0), clip_x1_(buf_w), clip_y1_(buf_h),
          buf_w_(buf_w), buf_h_(buf_h), pixels_(pixels), alpha_plane_(alpha_plane), assets_(assets) {}

    void Clear();
    void FillCircle(uint32_t color);
    void Background(AssetId id);
    void CopyFrame(const uint16_t* pixels);
    void Stamp(AssetId id, Point center, float scale = 1, float degrees = 0, float opacity = 1);
    void StampBilinear(AssetId id, Point center, float scale = 2.0f, float opacity = 1.0f);
    void BlitRawSprite(const uint16_t* rgb, const uint8_t* alpha, int sw, int sh,
                       Point center, float scale, float opacity);
    void Panel(int x, int y, int w, int h, int radius, uint32_t color, int alpha = 255);
    void GlassPanel(int x, int y, int w, int h, int radius,
                    uint32_t top_color, uint32_t bot_color, int alpha = 244,
                    int top_sheen_alpha = 42, bool top_gleam = false);
    void ArcBar(Point center, float radius, float thickness, float deg_start, float deg_end,
                uint32_t color, int alpha = 220);
    void Segment(Point start, Point end, float width, uint32_t color);
    void Tint(uint32_t color, int alpha);
    void Ring(Point center, float radius, float width, uint32_t color);
    void Mask();
    void Text(std::string_view text, int x, int y, uint32_t color, FontId font = FontId::Body,
              bool centered = true, int radius = 0);
    void IvText(std::string_view text, int x, int y, uint32_t color, IvFontId font,
                bool centered = true);
    void GradientText(std::string_view text, int x, int y, uint32_t first, uint32_t last,
                      FontId font = FontId::Body, bool centered = true);
    static int TextWidth(std::string_view text, FontId font = FontId::Body);
    static int IvTextWidth(std::string_view text, IvFontId font);
    uint16_t* RawPixels() { return pixels_; }
    int BufWidth() const { return buf_w_; }
    int BufHeight() const { return buf_h_; }
    void SetClip(int x0, int y0, int x1_excl, int y1_excl) {
        clip_x0_ = x0 < 0 ? 0 : x0;
        clip_y0_ = y0 < 0 ? 0 : y0;
        clip_x1_ = x1_excl > buf_w_ ? buf_w_ : x1_excl;
        clip_y1_ = y1_excl > buf_h_ ? buf_h_ : y1_excl;
    }
    void CutRows(int top, int bottom) { SetClip(0, top, buf_w_, bottom); }
    void Sword(Point center, float angle, float length, float tail, float half_width);
    static WatchRect SwordBounds(Point center, float angle, float length, float tail, float half_width);
    void Disc(int x, int y, int radius, uint32_t color, unsigned opacity = 255);
    static int Chord(int y, int line_height = 16, int padding = 10);
    static std::string_view NextLine(std::string_view& text, int width, FontId font);
    static std::vector<std::string_view> Wrap(std::string_view text, int width, FontId font = FontId::Body);
    static std::string Clean(std::string_view text);
private:
    void Pixel(int x, int y, uint16_t rgb, unsigned alpha);
    int clip_x0_ = 0, clip_y0_ = 0, clip_x1_ = kWidth, clip_y1_ = kHeight;
    int buf_w_ = kWidth, buf_h_ = kHeight;
    uint16_t* pixels_;
    uint8_t* alpha_plane_ = nullptr;
    const ImageAsset* assets_;
};

inline void DrawWatchBackChevron(Painter& p, int cx, int cy) {
    // 22x22 translucent dark frosted circle + anti-aliased '<' chevron inside D=236 circular viewport
    p.GlassPanel(cx - 11, cy - 11, 22, 22, 11, 0x26273e, 0x1b1c2e, 232, 46, false);
    p.Segment({static_cast<float>(cx + 3), static_cast<float>(cy - 5)},
              {static_cast<float>(cx - 3), static_cast<float>(cy)}, 2.1f, 0xF5F7FF);
    p.Segment({static_cast<float>(cx - 3), static_cast<float>(cy)},
              {static_cast<float>(cx + 3), static_cast<float>(cy + 5)}, 2.1f, 0xF5F7FF);
}

class BaizeWatchMode {
public:
    enum class Phase { Idle, Listening, Thinking, Speaking };
    enum class GestureResult { None, FaceChanged, Desktop, Speak, StopListening, Refresh, Action, EnterMode, ExitMode };
    using UnconsumedReleaseFn = std::function<void(uint16_t sx, uint16_t sy, uint16_t ex, uint16_t ey,
                                                   int dx, int max_abs_dx, int max_dist, int dur_ms,
                                                   int dy, int max_abs_dy)>;
    static BaizeWatchMode& Get();

    void AttachLocked(lv_obj_t* parent, std::function<void()> z_order);
    void DetachLocked();
    void RaiseLocked();
    bool SetActive(bool active);
    bool Active() const { return active_.load(std::memory_order_relaxed); }
    int FacePreference() const;
    bool Preload();
    bool BeginModeMotion(bool enter);
    void SetNavigationCallback(std::function<void(GestureResult)> callback);
    void SetUnconsumedReleaseCallback(UnconsumedReleaseFn callback);
    void PointerDown(int x, int y, int64_t now, bool desktop_eligible);
    void PointerMove(int x, int y, int64_t now);
    bool PointerUp(int x, int y, int64_t now);
    void CancelPointer();
    bool WantsGravity() const { return wants_gravity_.load(std::memory_order_relaxed); }
    void FeedGravity(float ax, float ay, float az);
    void SetAmbient(bool asleep, bool quiet);
    void SetOrientation(int orientation);
    bool TakeReminderWake();
    void SetReadings(int bpm, float temp, float humidity, bool hr_valid, bool env_valid);
    void SetVoicePhase(Phase phase);
    void CancelVoice();
    void ClearVoiceCancel();
    bool VoiceWasCancelled() const;
    void ShowVoiceUnavailable(const char* message);
    void SetStars(const std::vector<BaizeWatchStarSpec>& stars, bool titles_verified);
    void SetAudioMeters(std::function<uint32_t()> microphone, std::function<uint32_t()> speaker);
    void SetConnected(bool online);
    void SetPrivacy(bool guest, bool locked, bool reset = false);
    bool IsLocked() const;
    void RequestFullRedraw();
    std::string DebugStateJson() const;
    void Handle(const cJSON* root);
    GestureResult Gesture(int x, int y, int dx, int dy, int max_distance, int ms);
    std::string TakeRequest();
    static bool IsProtocolType(std::string_view type);
private:
    enum class Page { Face, Cards, List, Detail, Reminder, Wake, Dialogue };
    enum class Scroll { List, Dialogue, Detail };
    enum class SwipeKind { Boundary, Enter, Exit, Face, Page, Back, Cards, Scroll };
    enum class Axis { None, Horizontal, Vertical };
    enum class FaceTarget { None, Avatar, Todo };
    struct AvatarHitArea {
        Point center;
        float radius = 0;
    };
    struct SwipeTarget {
        SwipeKind kind = SwipeKind::Boundary;
        int direction = 0;
        Page page = Page::Face;
        Face face = Face::Pink;
        int card = 0;
    };
    struct Swipe {
        Axis axis = Axis::None;
        SwipeTarget target;
        bool touched = false, blocked = false, commit = false, prepared = false;
        int x = 0, y = 0, last = 0, scroll_start = 0;
        int64_t pressed_at = 0, sample = 0, began = 0;
        FaceTarget face_target = FaceTarget::None;
        int duration = 0;
        float scroll_position = 0;
        float velocity = 0, offset = 0, from = 0, to = 0;
    };

    struct BakedDialState {
        bool valid = false;
        Face face = Face::Pink;
        int mday = -1;
        int hour = -1;
        int minute = -1;
        int bpm_shown = -1;
        int temp_rounded = -999;
        bool env_shown = false;
        bool calm_baked = false;
        std::string summary;
    };

    struct ButterflyTrack {
        int16_t ix = -999, iy = -999;
        int8_t frame = -1;
        uint8_t shadow_a = 0;
        WatchRect rect{};
    };

    struct StarTrack {
        int16_t ix = -999, iy = -999;
        int8_t slot = -1;
        uint8_t color = 255;
        WatchRect rect{};
    };

    bool TickLocked();
    void DrainLockFreeInputsLocked();
    void OnDisplayFlush();
    void EnsureCanvasCornersMasked();
    void InvalidateDialCaches();
    void EnsureBakedDialBase(const tm& local, std::string_view digital_summary, bool calm_baked);
    void RestoreDialRectFromBaked(const WatchRect& r);
    bool RenderFaceDirtyRects(int64_t now, lv_area_t* out_areas, int& out_count, int max_areas);

    void RenderScene(uint16_t* buf, int64_t now);
    void DrawPage(Painter& painter, Page page, int64_t now, bool interactive);
    SwipeTarget Destination(int direction) const;
    int Span() const;
    void PointerDownLocked(int x, int y, int64_t now, bool desktop_eligible);
    void PointerMoveLocked(int x, int y, int64_t now);
    bool PointerUpLocked(int x, int y, int64_t now);
    void StartPageMotion(SwipeTarget target, Axis axis, int duration);
    bool RenderMotion(int64_t now, lv_area_t* out_areas, int& out_count, int max_areas, bool& use_dirty);
    void CompleteMotion(SwipeTarget target);
    void CaptureScene(uint16_t* dest, const SwipeTarget& target, bool next, int64_t now);
    void ComposeMotion(int offset, bool full_screen, bool front_moves, bool back_moves,
                       lv_area_t* out_areas, int& out_count, int max_areas, bool& use_dirty);
    int& ScrollPosition();
    int ScrollLimit() const;
    void ApplyScroll(float y);
    void ResetSwipe();
    bool PrepareSwipeBuffers();
    void PrepareCardsDragCache(int neighbor);
    void ComposeCardsDrag(float drag, int neighbor, lv_area_t* out_areas, int& out_count, int max_areas, bool& use_dirty);
    void DrawCards(Painter& p, float drag = 0, int neighbor = -1);
    bool ComposeDialogueFastScroll(bool interactive, lv_area_t* out_area, bool& full_circle);
    bool ComposeListFastScroll(bool interactive, lv_area_t* out_area, bool& full_circle);
    void ButterflyOpen();
    AvatarHitArea CurrentAvatarHitArea() const;
    FaceTarget HitFace(int x, int y) const;
    void TapFace(FaceTarget target);
    void DrawFace(Painter& p, int64_t now);
    void DrawTodo(Painter& p, Page page, bool interactive);
    void DrawDialogue(Painter& p, bool interactive);
    void EnsureDefaultStarsLocked();
    void PaintStarsDynamic(Painter& p, const WatchRect* clip_rect = nullptr);
    bool RenderStarsDirtyRects(int64_t now, const tm& local, lv_area_t* out_areas, int& out_count, int max_areas);
    void UpdateStars(int64_t now, float dt);
    void ClearStarTitles();
    void FreeStars();
    void DrawWake(Painter& p, int64_t now, bool interactive);
    void ChangeFace(Face face);
    void ChangePage(Page page);
    void UpdateVisualState(int64_t now, float dt);
    void SetPrivacyLocked(bool guest, bool locked, bool reset);
    void CancelVoiceLocked();
    void ScrollBy(Scroll screen, int dy);
    void ToggleMorph();
    void OpenCards();
    void OpenDetail(const Todo& item, Page from);
    void MakeAction(const Todo& item, const char* action);
    void RenderTopOrb(Painter& p, bool reactive);
    void DrawOrb(Painter& p, Point point, float scale, float degrees, bool shadow);
    Page ReturnPage(Page page) const;
    void FocusCarouselCard(std::string_view id);
    GestureResult LeaveDialogueToOriginLocked();
    void Back();
    void ShowPendingReminder();
    bool PrepareAssetsLocked();
    bool CanEnterLocked() const;
    void ReleaseMemory();
    const Todo* Find(std::string_view id) const;
    const Todo* Card() const;
    size_t CarouselCount() const;
    std::string FormatDigitalSummary() const;
    int64_t UtcNow() const;
    tm LocalTime(int64_t epoch = 0) const;
    std::string DateLabel() const;

    mutable std::mutex mutex_;
    std::atomic<bool> active_{false}, wants_gravity_{false};
    lv_obj_t* parent_ = nullptr;
    lv_obj_t* image_ = nullptr;
    lv_timer_t* timer_ = nullptr;
    std::function<void()> z_order_;
    lv_image_dsc_t canvas_dsc_{};
    uint16_t* canvas_ = nullptr;
    uint16_t* baked_dial_base_ = nullptr; // 236x236 RGB565 in PSRAM (111,392 B)
    uint16_t* buf_curr_ = nullptr;
    uint16_t* buf_next_ = nullptr;
    bool canvas_corners_masked_ = false;

    // Pre-baked dial & incremental dirty-rect state
    BakedDialState baked_state_{};
    bool face_need_full_redraw_ = true;
    bool prev_voice_notice_active_ = false;
    bool prev_iv_overlay_ = false;
    ButterflyTrack prev_bfly_[2]{};
    StarTrack prev_stars_[9]{};
    int prev_star_count_ = 0;
    int16_t prev_orb_ix_ = -999, prev_orb_iy_ = -999;
    int16_t prev_orb_frame_ = -1;
    int8_t prev_morph_mode_ = -1;
    bool prev_blinking_ = false;
    WatchRect prev_orb_rect_{};
    int prev_hand_sec_key_ = -1;
    WatchRect prev_hour_rect_{}, prev_min_rect_{}, prev_sec_rect_{};
    uint32_t last_imu_seq_ = 0;

    // Analytic sheet dirty-rect & Stacked Cards / Dialogue fast scroll cache state (PSRAM buf_curr_ & buf_next_)
    bool swipe_canvas_synced_ = false;
    bool swipe_curr_captured_ = false;
    bool swipe_next_valid_ = false;
    int16_t swipe_prev_seam_ = -1;
    SwipeTarget swipe_next_captured_{};

    bool cards_bg_valid_ = false;
    bool cards_drag_cached_ = false;
    bool cards_bg_flushed_ = false;
    int16_t cards_prev_x0_ = kDialLeft;
    int16_t cards_prev_x1_ = kDialLeft + kDialSize - 1;
    int cards_cached_idx_ = -1;
    int cards_cached_neighbor_ = -1;
    bool cards_has_incoming_ = false;

    bool dialog_cache_valid_ = false;
    bool dialog_bg_flushed_ = false;
    unsigned dialog_cached_turn_ = 0;
    size_t dialog_cached_reply_len_ = 0;
    int dialog_strip_y0_ = 0;
    int dialog_total_h_ = 0;
    std::string dialog_cached_user_;
    std::string dialog_cached_status_;

    bool list_cache_valid_ = false;
    bool list_bg_flushed_ = false;
    size_t list_cached_count_ = 0;
    unsigned list_cached_rev_ = 0;
    int list_strip_y0_ = 0;
    int list_total_end_ = 0;

    Swipe swipe_;
    bool waiting_mode_ = false, suppress_pointer_up_ = false;
    std::function<void(GestureResult)> navigation_;
    UnconsumedReleaseFn unconsumed_release_;
    int64_t butterfly_enter_ = 0, butterfly_tap_ = 0;
    int64_t last_butterfly_frame_ = -1;
    unsigned swipe_frames_ = 0, swipe_frames_last_ = 0;
    int64_t swipe_first_frame_ = 0, swipe_last_frame_ = 0;
    float swipe_fps_ = 0;
    bool motion_flush_pending_ = false;
    unsigned lcd_frames_ = 0;
    int64_t lcd_first_us_ = 0, lcd_last_us_ = 0;
    float lcd_fps_ = 0;
    uint8_t* pool_ = nullptr;
    ImageAsset assets_[static_cast<size_t>(AssetId::Count)]{};
    Face face_ = Face::Pink;
    Page page_ = Page::Face, detail_from_ = Page::Cards, wake_from_ = Page::Face, reminder_from_ = Page::Face;
    Phase phase_ = Phase::Idle;
    bool dirty_ = true, quiet_ = false, asleep_ = false, online_ = false;
    bool guest_ = true, locked_ = false, hide_reply_ = false, wake_for_reminder_ = false;
    int64_t last_tick_ = 0, last_clock_ = -1, next_blink_ = 0, blink_until_ = 0;
    int64_t wake_at_ = 0, face_paused_at_ = 0, voice_notice_until_ = 0, last_card_check_ = -1;
    int64_t last_voice_frame_ = 0;
    bool wake_background_ready_ = false;
    int64_t sync_epoch_ms_ = 0, sync_monotonic_ms_ = 0, last_sync_epoch_ = 0;
    int offset_minutes_ = 480;
    OrbPhysics orb_;
    StarChart* stars_ = nullptr;
    AvatarHitArea drawn_avatar_, displayed_avatar_;
    Point gravity_{}, slide_from_{}, slide_to_{};
    int orientation_ = 0;
    int64_t slide_at_ = 0;
    float morph_ = 1, morph_target_ = 1, energy_ = 0, last_drawn_energy_ = 0;
    bool gravity_valid_ = false;
    std::function<uint32_t()> mic_, speaker_;
    std::vector<Todo> todos_, incoming_;
    std::deque<std::string> due_queue_;
    std::array<std::string, 32> seen_reminders_;
    size_t next_reminder_slot_ = 0;
    std::vector<std::pair<int, std::string>> list_hits_;
    std::string detail_id_, due_id_, request_, pending_request_, pending_reminder_;
    int64_t action_started_ = 0;
    bool action_failed_ = false;
    unsigned revision_ = 0, request_seq_ = 0, turn_ = 0, reply_seq_ = 0;
    bool asr_started_ = false, asr_final_ = false, follow_tail_ = true, reply_gap_ = false;
    bool voice_cancelled_ = false;
    char* reply_ = nullptr;
    size_t reply_length_ = 0;
    std::string asr_, user_, reply_status_;
    int cards_index_ = 0, list_scroll_ = 0, detail_scroll_ = 0, dialogue_scroll_ = 0;
    int list_max_ = 0, detail_max_ = 0, dialogue_max_ = 0;
    int bpm_ = 0;
    float temp_ = 0, humidity_ = 0;
    bool hr_valid_ = false, env_valid_ = false;
};

}  // namespace baize_watch
