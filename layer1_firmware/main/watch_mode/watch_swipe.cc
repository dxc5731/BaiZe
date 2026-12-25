#include "baize_watch_mode.h"
#include "watch_intervention.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <utility>
#include <esp_heap_caps.h>
#include <esp_timer.h>
#include <src/others/snapshot/lv_snapshot.h>

namespace baize_watch {
namespace {
constexpr unsigned kPsram = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
constexpr size_t kBytes = kWidth * kHeight * sizeof(uint16_t);
constexpr float kResistance = 0.32f;
constexpr float kCommitFraction = 0.28f;
constexpr float kFlick = 0.42f;
constexpr int kEdge = 78;

int64_t Now() { return esp_timer_get_time() / 1000; }

float EaseOut(float t) {
    const float left = 1 - t;
    return 1 - left * left * left;
}

float Rebound(float t) {
    if (t >= 1) return 1;
    const float left = 1 - t;
    return 1 - left * left * left * std::cos(4.3f * t);
}

inline void DarkenSpanFast(uint16_t* dst, int count, int dist) {
    if (count <= 0 || dist >= 3) return;
    int i = 0;
    if ((reinterpret_cast<uintptr_t>(dst) & 2u) && i < count) {
        const uint32_t p = dst[i];
        const uint32_t h2 = (p & 0xF7DEu) >> 1;
        const uint32_t h4 = (p & 0xE79Cu) >> 2;
        const uint32_t h8 = (p & 0xC718u) >> 3;
        dst[i] = static_cast<uint16_t>(dist == 0 ? (h2 + h4) : (dist == 1 ? (h2 + h4 + (h8 >> 1)) : (h2 + h4 + h8)));
        ++i;
    }
    uint32_t* d32 = reinterpret_cast<uint32_t*>(dst + i);
    const int pairs = (count - i) >> 1;
    if (dist == 0) {
        for (int k = 0; k < pairs; ++k) {
            const uint32_t p = d32[k];
            d32[k] = ((p & 0xF7DEF7DEu) >> 1) + ((p & 0xE79CE79Cu) >> 2);
        }
    } else if (dist == 1) {
        for (int k = 0; k < pairs; ++k) {
            const uint32_t p = d32[k];
            d32[k] = ((p & 0xF7DEF7DEu) >> 1) + ((p & 0xE79CE79Cu) >> 2) + ((p & 0x86108610u) >> 4);
        }
    } else {
        for (int k = 0; k < pairs; ++k) {
            const uint32_t p = d32[k];
            d32[k] = ((p & 0xF7DEF7DEu) >> 1) + ((p & 0xE79CE79Cu) >> 2) + ((p & 0xC718C718u) >> 3);
        }
    }
    i += pairs * 2;
    if (i < count) {
        const uint32_t p = dst[i];
        const uint32_t h2 = (p & 0xF7DEu) >> 1;
        const uint32_t h4 = (p & 0xE79Cu) >> 2;
        const uint32_t h8 = (p & 0xC718u) >> 3;
        dst[i] = static_cast<uint16_t>(dist == 0 ? (h2 + h4) : (dist == 1 ? (h2 + h4 + (h8 >> 1)) : (h2 + h4 + h8)));
    }
}
}  // namespace

void BaizeWatchMode::SetNavigationCallback(std::function<void(GestureResult)> callback) {
    std::lock_guard<std::mutex> lock(mutex_);
    navigation_ = std::move(callback);
}

void BaizeWatchMode::SetUnconsumedReleaseCallback(UnconsumedReleaseFn callback) {
    std::lock_guard<std::mutex> lock(mutex_);
    unconsumed_release_ = std::move(callback);
}

bool BaizeWatchMode::PrepareSwipeBuffers() {
    if (buf_curr_ && buf_next_) return true;
    buf_curr_ = static_cast<uint16_t*>(heap_caps_aligned_alloc(64, kBytes, kPsram));
    buf_next_ = static_cast<uint16_t*>(heap_caps_aligned_alloc(64, kBytes, kPsram));
    if (buf_curr_ && buf_next_) return true;
    heap_caps_free(buf_curr_);
    heap_caps_free(buf_next_);
    buf_curr_ = buf_next_ = nullptr;
    return false;
}

void BaizeWatchMode::ResetSwipe() {
    if (swipe_frames_ > 1 && swipe_last_frame_ > swipe_first_frame_) {
        swipe_fps_ = (swipe_frames_ - 1) * 1000.f / (swipe_last_frame_ - swipe_first_frame_);
    }
    if (swipe_frames_) swipe_frames_last_ = swipe_frames_;
    swipe_frames_ = 0;
    swipe_canvas_synced_ = false;
    swipe_curr_captured_ = false;
    swipe_next_valid_ = false;
    if (swipe_.touched && Active()) suppress_pointer_up_ = true;
    if (swipe_.axis != Axis::None) {
        face_need_full_redraw_ = true;
        if (swipe_.target.kind != SwipeKind::Scroll && swipe_.target.kind != SwipeKind::Cards) {
            cards_drag_cached_ = false;
            cards_bg_flushed_ = false;
            dialog_bg_flushed_ = false;
            list_bg_flushed_ = false;
        }
    }
    swipe_ = {};
    dirty_ = true;
}

bool BaizeWatchMode::BeginModeMotion(bool enter) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (enter == Active() || (phase_ != Phase::Idle && enter)) return false;
    if (waiting_mode_ || swipe_.began) return true;
    if ((enter && !CanEnterLocked()) || !canvas_ || !pool_ || !PrepareSwipeBuffers()) return false;
    StartPageMotion({enter ? SwipeKind::Enter : SwipeKind::Exit, enter ? -1 : 1}, Axis::Vertical, 220);
    return true;
}

void BaizeWatchMode::StartPageMotion(SwipeTarget target, Axis axis, int duration) {
    ResetSwipe();
    swipe_.target = target;
    swipe_.axis = axis;
    swipe_.commit = true;
    swipe_.began = Now();
    swipe_.duration = duration;
    swipe_.to = target.direction * Span();
    wants_gravity_.store(false, std::memory_order_relaxed);
}

void BaizeWatchMode::PointerDown(int x, int y, int64_t now, bool desktop_eligible) {
    std::lock_guard<std::mutex> lock(mutex_);
    PointerDownLocked(x, y, now, desktop_eligible);
}

void BaizeWatchMode::PointerDownLocked(int x, int y, int64_t now, bool desktop_eligible) {
    if (!Active() && !desktop_eligible) return;
    if (waiting_mode_ || swipe_.began || butterfly_tap_) {
        suppress_pointer_up_ = true;
        return;
    }
    ResetSwipe();
    suppress_pointer_up_ = false;
    swipe_.touched = true;
    swipe_.x = x;
    swipe_.y = y;
    swipe_.pressed_at = swipe_.sample = now;
    swipe_.scroll_start = ScrollPosition();
    if (Active() && page_ == Page::Face && !asleep_) {
        swipe_.face_target = HitFace(x, y);
        if (swipe_.face_target == FaceTarget::Avatar) {
            orb_.Freeze();
            wants_gravity_.store(false, std::memory_order_relaxed);
        }
    }
}

void BaizeWatchMode::PointerMove(int x, int y, int64_t now) {
    std::lock_guard<std::mutex> lock(mutex_);
    PointerMoveLocked(x, y, now);
}

void BaizeWatchMode::PointerMoveLocked(int x, int y, int64_t now) {
    if (!swipe_.touched || swipe_.blocked) return;
    auto& iv = WatchInterventionManager::Get();
    if (Active() && iv.HasOverlay()) {
        if (iv.GetState() != IvState::IDLE_WATCHFACE) {
            swipe_.blocked = true;
            return;
        }
        const int pdx = x - swipe_.x, pdy = y - swipe_.y;
        if (pdx * pdx + pdy * pdy > kTapSlop * kTapSlop && page_ == Page::Face) {
            iv.SetStandbyDialEnabled(false);
            InvalidateDialCaches();
        }
    }
    const int dx = x - swipe_.x, dy = y - swipe_.y;
    if (swipe_.axis == Axis::None) {
        if (dx * dx + dy * dy <= kTapSlop * kTapSlop) return;
        swipe_.face_target = FaceTarget::None;
        swipe_.axis = std::abs(dx) >= std::abs(dy) ? Axis::Horizontal : Axis::Vertical;
        if (!Active() && (swipe_.axis == Axis::Horizontal || dy > 0 || !CanEnterLocked())) {
            swipe_.blocked = true;
            return;
        }
    }
    const int movement = swipe_.axis == Axis::Horizontal ? dx : dy;
    const auto interval = now - swipe_.sample;
    if (interval > 0 && (movement != swipe_.last || interval > 40)) {
        const float speed = float(movement - swipe_.last) / interval;
        swipe_.velocity = interval > 80 ? 0 : 0.62f * speed + 0.38f * swipe_.velocity;
        swipe_.sample = now;
        swipe_.last = movement;
    }
    const int direction = movement > 0 ? 1 : movement < 0 ? -1 : swipe_.target.direction;
    const auto next = Destination(direction);
    if (next.kind != swipe_.target.kind || next.direction != swipe_.target.direction ||
        next.face != swipe_.target.face || next.card != swipe_.target.card || next.page != swipe_.target.page) {
        swipe_.target = next;
        swipe_.prepared = false;
        cards_drag_cached_ = false;
    }
    if (next.kind == SwipeKind::Scroll) {
        ApplyScroll(swipe_.scroll_start - movement);
    } else {
        const int limit = next.kind == SwipeKind::Enter ? 0 : Span();
        swipe_.offset = std::clamp(float(movement), float(-Span()), float(limit));
        if (next.kind == SwipeKind::Boundary) swipe_.offset *= kResistance;
    }
    wants_gravity_.store(false, std::memory_order_relaxed);
    dirty_ = true;
}

bool BaizeWatchMode::PointerUp(int x, int y, int64_t now) {
    std::lock_guard<std::mutex> lock(mutex_);
    return PointerUpLocked(x, y, now);
}

bool BaizeWatchMode::PointerUpLocked(int x, int y, int64_t now) {
    if (!swipe_.touched) {
        return std::exchange(suppress_pointer_up_, false) || waiting_mode_ || swipe_.began || butterfly_tap_;
    }
    PointerMoveLocked(x, y, now);
    swipe_.touched = false;
    if (swipe_.blocked || swipe_.axis == Axis::None) {
        const auto target = swipe_.face_target;
        const bool tap_face = !swipe_.blocked && target != FaceTarget::None &&
            now - swipe_.pressed_at < kTapLimitMs && Active() && page_ == Page::Face && !asleep_;
        ResetSwipe();
        if (tap_face) TapFace(target);
        return tap_face;
    }
    if (!pool_ || !canvas_) {
        ResetSwipe();
        return false;
    }
    const float velocity = now - swipe_.sample < 85 ? swipe_.velocity : 0;
    swipe_.began = now;
    if (swipe_.target.kind == SwipeKind::Scroll) {
        const float position = swipe_.scroll_position;
        swipe_.from = position;
        const float clamped = std::clamp(position, 0.f, float(ScrollLimit()));
        const bool overscrolled = clamped != position;
        swipe_.to = overscrolled ? clamped : std::clamp(position - velocity * 116, 0.f, float(ScrollLimit()));
        swipe_.duration = overscrolled ? 180 : 245;
    } else {
        const float distance = std::abs(swipe_.offset);
        const int direction = swipe_.target.direction;
        const bool going_back = velocity * direction < -0.14f;
        swipe_.commit = swipe_.target.kind != SwipeKind::Boundary && !going_back &&
            (distance >= kCommitFraction * Span() || (distance >= kTapSlop && velocity * direction >= kFlick));
        swipe_.from = swipe_.offset;
        swipe_.to = swipe_.commit ? direction * Span() : 0.f;
        swipe_.duration = swipe_.commit ? std::clamp(int(210 - std::abs(velocity) * 50), 160, 210) : 180;
    }
    return true;
}

void BaizeWatchMode::CancelPointer() {
    std::lock_guard<std::mutex> lock(mutex_);
    if (swipe_.touched) ResetSwipe();
}

BaizeWatchMode::SwipeTarget BaizeWatchMode::Destination(int direction) const {
    SwipeTarget target{SwipeKind::Boundary, direction};
    if (!direction) return target;
    if (!Active()) {
        if (swipe_.axis == Axis::Vertical) return {SwipeKind::Enter, -1};
        return target;
    }
    if (swipe_.axis == Axis::Horizontal) {
        if (page_ == Page::Face) {
            // 3 peer main dials: [0: Pink] <-> [1: Digital] <-> [2: Stars]
            // Drag left (direction < 0) advances to index + 1; drag right (direction > 0) returns to index - 1.
            // Both outer ends (left of Pink, right of Stars) keep SwipeKind::Boundary for rubber-band rebound!
            const int next_idx = static_cast<int>(face_) - direction;
            if (next_idx >= 0 && next_idx < kFaceCount) {
                target.kind = SwipeKind::Face;
                target.face = static_cast<Face>(next_idx);
            }
        } else if (direction > 0 && swipe_.x < kEdge) {
            target.kind = SwipeKind::Back;
            target.page = ReturnPage(page_);
        } else if (page_ == Page::Cards && swipe_.y >= 61 && swipe_.y <= 192 && !guest_ && !locked_) {
            const int count = CarouselCount();
            if (count > 1) {
                target.kind = SwipeKind::Cards;
                target.card = (cards_index_ + (direction < 0 ? 1 : count - 1)) % count;
            }
        }
        return target;
    }
    if (page_ == Page::Face) {
        // Vertical swipe works identically on ALL 3 main dials: down -> Desktop, up -> Global Todo Cards!
        if (direction > 0) target.kind = SwipeKind::Exit;
        else { target.kind = SwipeKind::Page; target.page = Page::Cards; }
    } else if (page_ == Page::Cards) {
        if (direction > 0 && swipe_.y < 76) { target.kind = SwipeKind::Page; target.page = Page::Face; }
        else if (direction < 0 && swipe_.y >= 62 && !guest_ && !locked_) { target.kind = SwipeKind::Page; target.page = Page::List; }
    } else if (page_ == Page::List || page_ == Page::Dialogue || page_ == Page::Detail) {
        if (direction > 0 && page_ == Page::List && list_scroll_ <= 0 && swipe_.y < 72) {
            target.kind = SwipeKind::Page;
            target.page = Page::Cards;
        } else {
            target.kind = SwipeKind::Scroll;
        }
    }
    return target;
}

int BaizeWatchMode::Span() const {
    if (swipe_.target.kind == SwipeKind::Enter || swipe_.target.kind == SwipeKind::Exit) return kHeight;
    if (swipe_.target.kind == SwipeKind::Cards) return 176;
    return 2 * kRadius;
}

int& BaizeWatchMode::ScrollPosition() {
    if (page_ == Page::Dialogue) return dialogue_scroll_;
    if (page_ == Page::Detail) return detail_scroll_;
    return list_scroll_;
}

int BaizeWatchMode::ScrollLimit() const {
    if (page_ == Page::Dialogue) return dialogue_max_;
    if (page_ == Page::Detail) return detail_max_;
    return list_max_;
}

void BaizeWatchMode::ApplyScroll(float position) {
    swipe_.scroll_position = position;
    const float clamped = std::clamp(position, 0.f, float(ScrollLimit()));
    ScrollPosition() = std::lround(clamped);
    swipe_.offset = (position - clamped) * kResistance;
    if (page_ == Page::Dialogue) follow_tail_ = position >= dialogue_max_;
}

void BaizeWatchMode::CompleteMotion(SwipeTarget target) {
    switch (target.kind) {
        case SwipeKind::Face:
            ChangeFace(target.face);
            if (navigation_) navigation_(GestureResult::FaceChanged);
            break;
        case SwipeKind::Enter:
        case SwipeKind::Exit:
            waiting_mode_ = true;
            if (navigation_) navigation_(target.kind == SwipeKind::Enter ? GestureResult::EnterMode : GestureResult::ExitMode);
            break;
        case SwipeKind::Cards:
            cards_index_ = target.card;
            cards_drag_cached_ = false;
            break;
        case SwipeKind::Back:
            if (page_ == Page::Wake) {
                CancelVoiceLocked();
                if (navigation_) navigation_(GestureResult::StopListening);
            } else if (page_ == Page::Dialogue) {
                const auto res = LeaveDialogueToOriginLocked();
                if (res == GestureResult::StopListening && navigation_) {
                    navigation_(GestureResult::StopListening);
                }
            } else Back();
            break;
        case SwipeKind::Page:
            if (target.page == Page::Cards) {
                OpenCards();
                if (navigation_) navigation_(GestureResult::Refresh);
            } else ChangePage(target.page);
            break;
        default: break;
    }
}

void BaizeWatchMode::CaptureScene(uint16_t* dest, const SwipeTarget& target, bool next, int64_t now) {
    wake_background_ready_ = false;
    cards_bg_valid_ = false;
    cards_drag_cached_ = false;
    cards_bg_flushed_ = false;
    dialog_cache_valid_ = false;
    dialog_bg_flushed_ = false;
    list_cache_valid_ = false;
    list_bg_flushed_ = false;

    const bool desktop = next ? target.kind == SwipeKind::Exit : target.kind == SwipeKind::Enter;
    if (desktop) {
        const bool visible = image_ && !lv_obj_has_flag(image_, LV_OBJ_FLAG_HIDDEN);
        if (visible) lv_obj_add_flag(image_, LV_OBJ_FLAG_HIDDEN);
        lv_draw_buf_t buffer{};
        lv_draw_buf_init(&buffer, kWidth, kHeight, LV_COLOR_FORMAT_RGB565, kWidth * 2, dest, kBytes);
        if (lv_snapshot_take_to_draw_buf(parent_, LV_COLOR_FORMAT_RGB565, &buffer) != LV_RESULT_OK) {
            std::fill_n(dest, kWidth * kHeight, 0xef5c);
        }
        if (visible) lv_obj_remove_flag(image_, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    auto rendered_page = page_;
    const auto original_face = face_;
    const auto original_morph = morph_;
    const auto original_position = orb_.position;
    const auto original_rotation = orb_.rotation;
    if ((target.kind == SwipeKind::Enter && next) || (target.kind == SwipeKind::Face && next)) {
        rendered_page = Page::Face;
        if (target.kind == SwipeKind::Face) face_ = target.face;
        if (face_ == Face::Stars) {
            EnsureDefaultStarsLocked();
        } else {
            morph_ = face_ == Face::Pink ? 1.0f : 0.0f;
            orb_.position = face_ == Face::Pink ? kPinkStart : kDigitalSeat;
            orb_.rotation = 0.0f;
        }
    } else if (next && (target.kind == SwipeKind::Page || target.kind == SwipeKind::Back)) {
        rendered_page = target.page;
    }
    Painter painter(dest, assets_);
    DrawPage(painter, rendered_page, now, false);
    painter.Mask();
    face_ = original_face;
    morph_ = original_morph;
    orb_.position = original_position;
    orb_.rotation = original_rotation;
}

void BaizeWatchMode::ComposeMotion(int offset, bool full, bool front_moves, bool back_moves,
                                   lv_area_t* out_areas, int& out_count, int max_areas, bool& use_dirty) {
    out_count = 0;
    use_dirty = false;
    const bool vertical = (swipe_.axis == Axis::Vertical);
    const int direction = swipe_.target.direction;
    const int span_px = Span();
    const int next_offset = offset - direction * span_px;
    const bool edge = (swipe_.target.kind == SwipeKind::Boundary);

    constexpr int kNumBands = 15;
    int16_t bx0[kNumBands], bx1[kNumBands], by0[kNumBands], by1[kNumBands];
    for (int i = 0; i < kNumBands; ++i) {
        bx0[i] = 32767;
        bx1[i] = -1;
        by0[i] = 32767;
        by1[i] = -1;
    }
    alignas(4) uint16_t line[kWidth];

    if (full) {
        canvas_corners_masked_ = false;
        const bool need_full_sync = !swipe_canvas_synced_;
        const int split = std::clamp(direction > 0 ? offset : next_offset, 0, kHeight);
        const uint16_t* top_buf = (direction > 0) ? buf_next_ : buf_curr_;
        const uint16_t* bot_buf = (direction > 0) ? buf_curr_ : buf_next_;

        for (int y = 0; y < kHeight; ++y) {
            if (edge) {
                const int sy = y - offset;
                if (sy >= 0 && sy < kHeight) {
                    std::memcpy(line, buf_curr_ + sy * kWidth, kWidth * sizeof(uint16_t));
                } else {
                    std::memset(line, 0, kWidth * sizeof(uint16_t));
                }
            } else {
                if (y < split) {
                    const int sy = (kHeight - split) + y;
                    std::memcpy(line, top_buf + sy * kWidth, kWidth * sizeof(uint16_t));
                } else {
                    const int sy = y - split;
                    std::memcpy(line, bot_buf + sy * kWidth, kWidth * sizeof(uint16_t));
                }
                if (split > 0 && split < kHeight && y >= split - 3 && y <= split + 2) {
                    DarkenSpanFast(line, kWidth, std::min(2, std::abs(y - split)));
                }
            }

            if (need_full_sync) {
                std::memcpy(canvas_ + y * kWidth, line, kWidth * sizeof(uint16_t));
            } else {
                uint32_t* d32 = reinterpret_cast<uint32_t*>(canvas_ + y * kWidth);
                const uint32_t* s32 = reinterpret_cast<const uint32_t*>(line);
                constexpr int kWords = kWidth / 2;
                int w0 = 0;
                while (w0 < kWords && d32[w0] == s32[w0]) ++w0;
                if (w0 < kWords) {
                    int w1 = kWords - 1;
                    while (w1 > w0 && d32[w1] == s32[w1]) --w1;
                    std::memcpy(d32 + w0, s32 + w0, static_cast<size_t>(w1 - w0 + 1) * sizeof(uint32_t));
                    const int b = y >> 4;
                    const int16_t rx0 = static_cast<int16_t>(w0 * 2);
                    const int16_t rx1 = static_cast<int16_t>(w1 * 2 + 1);
                    if (rx0 < bx0[b]) bx0[b] = rx0;
                    if (rx1 > bx1[b]) bx1[b] = rx1;
                    if (y < by0[b]) by0[b] = static_cast<int16_t>(y);
                    if (y > by1[b]) by1[b] = static_cast<int16_t>(y);
                }
            }
        }
        swipe_canvas_synced_ = true;
        use_dirty = true;
        if (need_full_sync) {
            out_areas[0] = {0, 0, kWidth - 1, kHeight - 1};
            out_count = 1;
        } else {
            for (int b = 0; b < kNumBands && out_count < max_areas; ++b) {
                if (bx0[b] <= bx1[b]) {
                    out_areas[out_count++] = {bx0[b], by0[b], bx1[b], by1[b]};
                }
            }
        }
        return;
    }

    const bool need_full_sync = !canvas_corners_masked_ || !swipe_canvas_synced_;
    EnsureCanvasCornersMasked();
    const auto* lut = GetCircleRowLut();
    const int seam = (vertical ? kDialTop : kDialLeft) + (direction > 0 ? offset : next_offset);

    for (int y = kDialTop; y < kDialTop + kDialSize; ++y) {
        const auto sp = lut[y];
        if (sp.x0 > sp.x1) continue;
        const int cx0 = sp.x0, cx1 = sp.x1;
        line[cx0 & ~1] = 0;
        line[cx1 | 1] = 0;

        if (!vertical) {
            const uint16_t* row_curr = buf_curr_ + y * kWidth;
            const uint16_t* row_next = buf_next_ + y * kWidth;
            auto blit_shifted = [&](const uint16_t* src_row, int dx) {
                const int b = std::max(cx0, kDialLeft + dx);
                const int e = std::min(cx1 + 1, kDialLeft + kDialSize + dx);
                if (b < e) {
                    std::memcpy(line + b, src_row + (b - dx), static_cast<size_t>(e - b) * sizeof(uint16_t));
                }
            };

            if (front_moves) {
                std::memcpy(line + cx0, row_next + cx0, static_cast<size_t>(cx1 - cx0 + 1) * sizeof(uint16_t));
                blit_shifted(row_curr, offset);
            } else if (back_moves) {
                std::memcpy(line + cx0, row_curr + cx0, static_cast<size_t>(cx1 - cx0 + 1) * sizeof(uint16_t));
                blit_shifted(row_next, next_offset);
            } else if (edge) {
                const int b = std::clamp(kDialLeft + offset, cx0, cx1 + 1);
                const int e = std::clamp(kDialLeft + kDialSize + offset, cx0, cx1 + 1);
                if (b > cx0) std::memset(line + cx0, 0, static_cast<size_t>(b - cx0) * sizeof(uint16_t));
                if (b < e) std::memcpy(line + b, row_curr + (b - offset), static_cast<size_t>(e - b) * sizeof(uint16_t));
                if (e <= cx1) {
                    const int z0 = std::max(cx0, e);
                    std::memset(line + z0, 0, static_cast<size_t>(cx1 + 1 - z0) * sizeof(uint16_t));
                }
            } else {
                const int c_b = std::max(cx0, kDialLeft + offset);
                const int c_e = std::min(cx1 + 1, kDialLeft + kDialSize + offset);
                const int n_b = std::max(cx0, kDialLeft + next_offset);
                const int n_e = std::min(cx1 + 1, kDialLeft + kDialSize + next_offset);
                if (n_b < n_e) {
                    std::memcpy(line + n_b, row_next + (n_b - next_offset), static_cast<size_t>(n_e - n_b) * sizeof(uint16_t));
                }
                if (c_b < c_e) {
                    std::memcpy(line + c_b, row_curr + (c_b - offset), static_cast<size_t>(c_e - c_b) * sizeof(uint16_t));
                }
            }

            if (!edge) {
                const int sb = std::max(cx0, seam - 3);
                const int se = std::min(cx1, seam + 2);
                for (int x = sb; x <= se; ++x) {
                    const uint32_t p = line[x];
                    const int d = std::min(2, std::abs(x - seam));
                    const uint32_t h2 = (p & 0xF7DEu) >> 1;
                    const uint32_t h4 = (p & 0xE79Cu) >> 2;
                    const uint32_t h8 = (p & 0xC718u) >> 3;
                    line[x] = static_cast<uint16_t>(d == 0 ? (h2 + h4) : (d == 1 ? (h2 + h4 + (h8 >> 1)) : (h2 + h4 + h8)));
                }
            }
        } else {
            const size_t nbytes = static_cast<size_t>(cx1 - cx0 + 1) * sizeof(uint16_t);
            const int sy_curr = y - offset;
            const bool curr_in = (sy_curr >= kDialTop && sy_curr < kDialTop + kDialSize);
            const int sy_next = y - next_offset;
            const bool next_in = (sy_next >= kDialTop && sy_next < kDialTop + kDialSize);

            if (front_moves) {
                const uint16_t* src = curr_in ? (buf_curr_ + sy_curr * kWidth) : (buf_next_ + y * kWidth);
                std::memcpy(line + cx0, src + cx0, nbytes);
            } else if (back_moves) {
                const uint16_t* src = next_in ? (buf_next_ + sy_next * kWidth) : (buf_curr_ + y * kWidth);
                std::memcpy(line + cx0, src + cx0, nbytes);
            } else if (edge) {
                if (curr_in) std::memcpy(line + cx0, buf_curr_ + sy_curr * kWidth + cx0, nbytes);
                else std::memset(line + cx0, 0, nbytes);
            } else {
                if (curr_in) std::memcpy(line + cx0, buf_curr_ + sy_curr * kWidth + cx0, nbytes);
                else if (next_in) std::memcpy(line + cx0, buf_next_ + sy_next * kWidth + cx0, nbytes);
                else std::memset(line + cx0, 0, nbytes);
            }

            if (!edge && y >= seam - 3 && y <= seam + 2) {
                DarkenSpanFast(line + cx0, cx1 - cx0 + 1, std::min(2, std::abs(y - seam)));
            }
        }

        if (need_full_sync) {
            std::memcpy(canvas_ + y * kWidth + cx0, line + cx0, static_cast<size_t>(cx1 - cx0 + 1) * sizeof(uint16_t));
        } else {
            uint32_t* d32 = reinterpret_cast<uint32_t*>(canvas_ + y * kWidth);
            const uint32_t* s32 = reinterpret_cast<const uint32_t*>(line);
            const int w_min = cx0 >> 1;
            const int w_max = cx1 >> 1;
            int w0 = w_min;
            while (w0 <= w_max && d32[w0] == s32[w0]) ++w0;
            if (w0 <= w_max) {
                int w1 = w_max;
                while (w1 > w0 && d32[w1] == s32[w1]) --w1;
                std::memcpy(d32 + w0, s32 + w0, static_cast<size_t>(w1 - w0 + 1) * sizeof(uint32_t));
                const int b = y >> 4;
                const int16_t rx0 = static_cast<int16_t>(std::max(cx0, w0 * 2));
                const int16_t rx1 = static_cast<int16_t>(std::min(cx1, w1 * 2 + 1));
                if (rx0 < bx0[b]) bx0[b] = rx0;
                if (rx1 > bx1[b]) bx1[b] = rx1;
                if (y < by0[b]) by0[b] = static_cast<int16_t>(y);
                if (y > by1[b]) by1[b] = static_cast<int16_t>(y);
            }
        }
    }

    swipe_canvas_synced_ = true;
    if (need_full_sync) {
        use_dirty = false;
    } else {
        use_dirty = true;
        for (int b = 0; b < kNumBands && out_count < max_areas; ++b) {
            if (bx0[b] <= bx1[b]) {
                out_areas[out_count++] = {bx0[b], by0[b], bx1[b], by1[b]};
            }
        }
    }
}

bool BaizeWatchMode::RenderMotion(int64_t now, lv_area_t* out_areas, int& out_count, int max_areas, bool& use_dirty) {
    out_count = 0;
    use_dirty = false;
    if (swipe_.axis == Axis::None || swipe_.blocked) return false;
    const auto target = swipe_.target;
    if (!swipe_.began && !dirty_) return true;
    if (swipe_.began) {
        const float t = std::clamp(float(now - swipe_.began) / swipe_.duration, 0.f, 1.f);
        const float easing = swipe_.commit || target.kind == SwipeKind::Scroll ? EaseOut(t) : Rebound(t);
        const float position = swipe_.from + (swipe_.to - swipe_.from) * easing;
        if (target.kind == SwipeKind::Scroll) ApplyScroll(position);
        else swipe_.offset = position;
        if (t >= 1 && target.kind != SwipeKind::Exit) {
            const bool commit = swipe_.commit;
            ResetSwipe();
            if (commit) CompleteMotion(target);
            return false;
        }
    }

    if (target.kind == SwipeKind::Scroll) {
        if (page_ == Page::Dialogue && phase_ == Phase::Idle && !locked_ && PrepareSwipeBuffers()) {
            lv_area_t sub{};
            bool full_circle = false;
            if (ComposeDialogueFastScroll(true, &sub, full_circle)) {
                if (!full_circle) {
                    out_areas[0] = sub;
                    out_count = 1;
                    use_dirty = true;
                }
            } else {
                RenderScene(canvas_, now);
                Painter(canvas_, assets_).Mask();
                canvas_corners_masked_ = true;
            }
        } else if (page_ == Page::List && !guest_ && !locked_ && PrepareSwipeBuffers()) {
            lv_area_t sub{};
            bool full_circle = false;
            if (ComposeListFastScroll(true, &sub, full_circle)) {
                if (!full_circle) {
                    out_areas[0] = sub;
                    out_count = 1;
                    use_dirty = true;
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
    } else if (target.kind == SwipeKind::Cards) {
        if (!guest_ && !locked_ && CarouselCount() > 0 && PrepareSwipeBuffers()) {
            ComposeCardsDrag(swipe_.offset, target.card, out_areas, out_count, max_areas, use_dirty);
        } else {
            Painter painter(canvas_, assets_);
            DrawCards(painter, swipe_.offset, target.card);
            painter.Mask();
            canvas_corners_masked_ = true;
        }
    } else {
        if (!PrepareSwipeBuffers()) {
            const bool commit = swipe_.commit;
            ResetSwipe();
            if (commit) CompleteMotion(target);
            return false;
        }
        if (!swipe_.prepared) {
            if (target.kind == SwipeKind::Enter && !CanEnterLocked()) {
                ResetSwipe();
                return false;
            }
            if (!swipe_curr_captured_) {
                CaptureScene(buf_curr_, target, false, now);
                swipe_curr_captured_ = true;
            }
            if (target.kind != SwipeKind::Boundary) {
                if (!swipe_next_valid_ ||
                    swipe_next_captured_.kind != target.kind ||
                    swipe_next_captured_.direction != target.direction ||
                    swipe_next_captured_.face != target.face ||
                    swipe_next_captured_.page != target.page ||
                    swipe_next_captured_.card != target.card) {
                    CaptureScene(buf_next_, target, true, now);
                    swipe_next_captured_ = target;
                    swipe_next_valid_ = true;
                }
            }
            swipe_.prepared = true;
        }
        const bool vertical_page = swipe_.axis == Axis::Vertical && target.kind == SwipeKind::Page;
        const bool show_face = vertical_page && page_ == Page::Cards && target.page == Page::Face;
        const bool cover_face = vertical_page && page_ == Page::Face && target.page == Page::Cards;
        ComposeMotion(std::lround(swipe_.offset), target.kind == SwipeKind::Enter || target.kind == SwipeKind::Exit,
                      target.kind == SwipeKind::Back || show_face, cover_face,
                      out_areas, out_count, max_areas, use_dirty);
    }

    if (swipe_frames_ && now - swipe_last_frame_ > 105) {
        swipe_frames_ = 0;
    }
    if (!swipe_frames_++) swipe_first_frame_ = now;
    swipe_last_frame_ = now;
    if (swipe_.began && now - swipe_.began >= swipe_.duration) {
        const bool commit = swipe_.commit;
        ResetSwipe();
        if (commit) CompleteMotion(target);
    }
    return true;
}
}  // namespace baize_watch
