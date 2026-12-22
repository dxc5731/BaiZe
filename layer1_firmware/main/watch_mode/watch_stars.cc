#include "baize_watch_mode.h"
#include "watch_pentagram_physics.h"
#include "display/display.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <new>

#include <esp_heap_caps.h>
#include <esp_timer.h>

namespace baize_watch {
namespace {
constexpr float kDegPerRad = 57.2957795f;
constexpr float kTierRadii[3] = {15.0f, 16.5f, 18.0f}; // 30px / 33px / 36px circumscribed outer diameter

inline AssetId StarSpriteAsset(uint8_t color_idx, int angle_slot) {
    const unsigned c = static_cast<unsigned>(color_idx % 6);
    const unsigned a = static_cast<unsigned>((angle_slot % kStarAngleSteps + kStarAngleSteps) % kStarAngleSteps);
    return static_cast<AssetId>(static_cast<unsigned>(AssetId::star_c0_a0) + c * kStarAngleSteps + a);
}

inline int AngleToMod72Slot(float theta_rad) {
    if (!std::isfinite(theta_rad)) return 0;
    float deg = std::fmod(theta_rad * kDegPerRad, 72.0f);
    if (deg < 0.0f) deg += 72.0f;
    const int slot = static_cast<int>(deg * (1.0f / 3.0f) + 0.5f);
    return (slot >= kStarAngleSteps || slot < 0) ? 0 : slot;
}

inline int SafeRoundCoord(float v, int fallback) {
    if (!std::isfinite(v)) return fallback;
    const float clamped = std::clamp(v, -512.0f, 512.0f);
    return static_cast<int>(std::lround(clamped));
}

inline WatchRect StarScreenBounds(int ix, int iy, float r_ext) {
    const int half = static_cast<int>(std::ceil(r_ext + 2.5f));
    return RectClamp({
        static_cast<int16_t>(ix - half),
        static_cast<int16_t>(iy - half),
        static_cast<int16_t>(ix + half),
        static_cast<int16_t>(iy + half),
    }, kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
}

void PushAndMergeStarRect(WatchRect* list, int& count, int cap, const WatchRect& raw) {
    const WatchRect r = RectClamp(raw, kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
    if (!r.Valid()) return;
    for (int i = 0; i < count; ++i) {
        const WatchRect u = RectUnion(list[i], r);
        if (RectIntersects(list[i], r) || u.Area() <= list[i].Area() + r.Area() + 420) {
            list[i] = u;
            bool merged = true;
            while (merged) {
                merged = false;
                for (int a = 0; a < count && !merged; ++a) {
                    for (int b = a + 1; b < count; ++b) {
                        const WatchRect ub = RectUnion(list[a], list[b]);
                        if (RectIntersects(list[a], list[b]) || ub.Area() <= list[a].Area() + list[b].Area() + 420) {
                            list[a] = ub;
                            list[b] = list[--count];
                            merged = true;
                            break;
                        }
                    }
                }
            }
            return;
        }
    }
    if (count < cap) {
        list[count++] = r;
    } else {
        int best_i = 0, best_extra = INT32_MAX;
        for (int i = 0; i < count; ++i) {
            const int extra = RectUnion(list[i], r).Area() - list[i].Area();
            if (extra < best_extra) {
                best_extra = extra;
                best_i = i;
            }
        }
        list[best_i] = RectUnion(list[best_i], r);
    }
}
}  // namespace

struct StarChart {
    WatchPentagramPhysics physics;
    Point filtered{}, last_impulse{};
    int64_t last_kick = 0;
    bool filter_inited = false;
};

void BaizeWatchMode::FreeStars() {
    if (!stars_) return;
    stars_->~StarChart();
    heap_caps_free(stars_);
    stars_ = nullptr;
}

void BaizeWatchMode::ClearStarTitles() {
    // Dial 3 is pure crystal pentagram immersion (zero popup titles or text boxes)
}

void BaizeWatchMode::EnsureDefaultStarsLocked() {
    if (!stars_) {
        void* memory = heap_caps_malloc(sizeof(StarChart), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!memory) return;
        stars_ = new (memory) StarChart;
    }
    if (stars_->physics.count >= WatchPentagramPhysics::kMinStars) return;

    static constexpr uint8_t kPresetColors[8] = {0, 1, 3, 2, 4, 5, 2, 1};
    static constexpr uint8_t kPresetTiers[8]  = {2, 1, 2, 0, 1, 2, 0, 1};
    stars_->physics.Clear();
    for (int i = 0; i < WatchPentagramPhysics::kDefaultPadStars; ++i) {
        const uint8_t tier = kPresetTiers[i];
        stars_->physics.Add(kTierRadii[tier], kPresetColors[i], tier);
    }
    stars_->physics.ScatterAndPreSettle(true);
    prev_star_count_ = 0;
}

void BaizeWatchMode::SetStars(const std::vector<BaizeWatchStarSpec>& specs, bool /*titles_verified*/) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!stars_) {
        void* memory = heap_caps_malloc(sizeof(StarChart), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!memory) return;
        stars_ = new (memory) StarChart;
    }

    // Collect real L3 archived stars first (up to 9), pad with 6 preset emotion colors to 8 if < 7!
    uint8_t chosen_colors[WatchPentagramPhysics::kMaxStars]{};
    uint8_t chosen_tiers[WatchPentagramPhysics::kMaxStars]{};
    int target_count = 0;

    for (const auto& s : specs) {
        if (s.demo) continue;
        if (target_count >= WatchPentagramPhysics::kMaxStars) break;
        chosen_colors[target_count] = static_cast<uint8_t>(s.color_idx % 6);
        // Map radius weight (5/6/7) + index variety onto 30px / 33px / 36px tiers
        uint8_t tier = (s.radius >= 7) ? 2 : (s.radius == 6 ? 1 : 0);
        if (specs.size() >= 3 && (target_count % 3 == 0) && tier == 1) tier = 2;
        chosen_tiers[target_count] = tier;
        ++target_count;
    }

    // If no non-demo flag distinguished, also accept incoming stars up to 9
    if (target_count == 0) {
        for (const auto& s : specs) {
            if (target_count >= WatchPentagramPhysics::kDefaultPadStars) break;
            chosen_colors[target_count] = static_cast<uint8_t>(s.color_idx % 6);
            chosen_tiers[target_count] = static_cast<uint8_t>((target_count + s.radius) % 3);
            ++target_count;
        }
    }

    static constexpr uint8_t kPadColors[8] = {0, 1, 3, 2, 4, 5, 2, 1};
    static constexpr uint8_t kPadTiers[8]  = {2, 1, 2, 0, 1, 2, 0, 1};
    if (target_count < 7) {
        while (target_count < WatchPentagramPhysics::kDefaultPadStars) {
            chosen_colors[target_count] = kPadColors[target_count % 8];
            chosen_tiers[target_count] = kPadTiers[target_count % 8];
            ++target_count;
        }
    }

    auto& phys = stars_->physics;
    bool same = (phys.count == target_count);
    for (int i = 0; same && i < target_count; ++i) {
        if (phys.b[i].color_idx != chosen_colors[i] || phys.b[i].tier_idx != chosen_tiers[i]) {
            same = false;
        }
    }
    if (!same) {
        phys.Clear();
        for (int i = 0; i < target_count; ++i) {
            const uint8_t tier = chosen_tiers[i] % 3;
            phys.Add(kTierRadii[tier], chosen_colors[i], tier);
        }
        // Start slightly airborne when actively viewing Dial 3 so user sees crisp free-fall meshing!
        const bool live_on_stars = Active() && page_ == Page::Face && face_ == Face::Stars;
        phys.ScatterAndPreSettle(!live_on_stars);
        prev_star_count_ = 0;
        face_need_full_redraw_ = true;
        if (page_ == Page::Face && face_ == Face::Stars) dirty_ = true;
    }
}

void BaizeWatchMode::PaintStarsDynamic(Painter& p, const WatchRect* clip_rect) {
    if (!stars_) return;
    const auto& phys = stars_->physics;
    for (int i = 0; i < phys.count; ++i) {
        const auto& s = phys.b[i];
        const int ix = SafeRoundCoord(kCenter.x + s.x, static_cast<int>(kCenter.x));
        const int iy = SafeRoundCoord(kCenter.y + s.y, static_cast<int>(kCenter.y));
        if (clip_rect) {
            const WatchRect sb = StarScreenBounds(ix, iy, s.r_ext);
            if (!RectIntersects(*clip_rect, sb)) continue;
        }
        const int slot = AngleToMod72Slot(s.theta);
        const float scale = s.r_ext / kStarMasterRext;
        p.Stamp(StarSpriteAsset(s.color_idx, slot), {static_cast<float>(ix), static_cast<float>(iy)}, scale);
    }
}

bool BaizeWatchMode::RenderStarsDirtyRects(int64_t now, const tm& local,
                                           lv_area_t* out_areas, int& out_count, int max_areas) {
    out_count = 0;
    if (!baked_dial_base_ || !canvas_) return false;
    EnsureDefaultStarsLocked();
    if (!stars_) return false;

    const bool voice_toast = (voice_notice_until_ != 0 && now < voice_notice_until_);
    if (voice_toast != prev_voice_notice_active_) {
        prev_voice_notice_active_ = voice_toast;
        face_need_full_redraw_ = true;
    }

    EnsureBakedDialBase(local, {}, false);
    EnsureCanvasCornersMasked();

    const auto& phys = stars_->physics;
    const int count = std::min<int>(phys.count, 9);
    if (count != prev_star_count_) {
        face_need_full_redraw_ = true;
    }

    StarTrack curr[9]{};
    for (int i = 0; i < count; ++i) {
        const auto& s = phys.b[i];
        curr[i].ix = static_cast<int16_t>(SafeRoundCoord(kCenter.x + s.x, static_cast<int>(kCenter.x)));
        curr[i].iy = static_cast<int16_t>(SafeRoundCoord(kCenter.y + s.y, static_cast<int>(kCenter.y)));
        curr[i].slot = static_cast<int8_t>(AngleToMod72Slot(s.theta));
        curr[i].color = s.color_idx;
        curr[i].rect = StarScreenBounds(curr[i].ix, curr[i].iy, s.r_ext);
    }

    auto paint_rect = [&](Painter& p, const WatchRect& r) {
        p.SetClip(r.x1, r.y1, r.x2 + 1, r.y2 + 1);
        PaintStarsDynamic(p, &r);
        if (voice_toast) {
            p.GlassPanel(73, 93, 174, 33, 15, 0x1e1f32, 0x181929, 236, 38, false);
            p.Text(reply_status_, 160, 109, 0xffe9ee);
        }
        if (r.x1 < 77 || r.x2 > 242 || r.y1 < 37 || r.y2 > 202) {
            const auto* lut = GetCircleRowLut();
            for (int y = r.y1; y <= r.y2; ++y) {
                const auto span = lut[y];
                uint16_t* row = canvas_ + y * kWidth;
                if (r.x1 < span.x0) {
                    const int end = std::min<int>(r.x2 + 1, span.x0);
                    if (end > r.x1) std::memset(row + r.x1, 0, static_cast<size_t>(end - r.x1) * sizeof(uint16_t));
                }
                if (r.x2 > span.x1) {
                    const int beg = std::max<int>(r.x1, span.x1 + 1);
                    if (r.x2 >= beg) std::memset(row + beg, 0, static_cast<size_t>(r.x2 - beg + 1) * sizeof(uint16_t));
                }
            }
        }
    };

    Painter painter(canvas_, assets_);
    if (face_need_full_redraw_) {
        const WatchRect full_dial{kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1};
        RestoreDialRectFromBaked(full_dial);
        paint_rect(painter, full_dial);
        face_need_full_redraw_ = false;

        static constexpr lv_area_t kCircleBands[7] = {
            {83, 2, 236, 30}, {59, 31, 260, 58}, {47, 59, 272, 83}, {42, 84, 277, 155},
            {47, 156, 272, 180}, {59, 181, 260, 208}, {83, 209, 236, 237},
        };
        out_count = std::min(7, max_areas);
        for (int i = 0; i < out_count; ++i) out_areas[i] = kCircleBands[i];
    } else {
        WatchRect dirty_rects[8]{};
        int dirty_cnt = 0;
        for (int i = 0; i < count; ++i) {
            if (curr[i].ix != prev_stars_[i].ix ||
                curr[i].iy != prev_stars_[i].iy ||
                curr[i].slot != prev_stars_[i].slot ||
                curr[i].color != prev_stars_[i].color) {
                PushAndMergeStarRect(dirty_rects, dirty_cnt, 8, prev_stars_[i].rect);
                PushAndMergeStarRect(dirty_rects, dirty_cnt, 8, curr[i].rect);
            }
        }
        if (dirty_cnt == 0) {
            return false; // 0 pixels composed, 0 SPI bytes when crystal pentagrams are resting!
        }
        int total_dirty_area = 0;
        for (int i = 0; i < dirty_cnt; ++i) {
            total_dirty_area += dirty_rects[i].Area();
        }
        // Fast full-dial single-pass switch when violent shaking scatters stars across >52% of dial:
        // avoids redundant multi-rect overlapping blits and skips black corners outside the circle!
        if (total_dirty_area > 29000) {
            const WatchRect full_dial{kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1};
            RestoreDialRectFromBaked(full_dial);
            paint_rect(painter, full_dial);
            static constexpr lv_area_t kCircleBands[7] = {
                {83, 2, 236, 30}, {59, 31, 260, 58}, {47, 59, 272, 83}, {42, 84, 277, 155},
                {47, 156, 272, 180}, {59, 181, 260, 208}, {83, 209, 236, 237},
            };
            out_count = std::min(7, max_areas);
            for (int i = 0; i < out_count; ++i) out_areas[i] = kCircleBands[i];
        } else {
            for (int i = 0; i < dirty_cnt; ++i) {
                RestoreDialRectFromBaked(dirty_rects[i]);
                paint_rect(painter, dirty_rects[i]);
                if (out_count < max_areas) {
                    out_areas[out_count++] = {
                        dirty_rects[i].x1,
                        dirty_rects[i].y1,
                        dirty_rects[i].x2,
                        dirty_rects[i].y2,
                    };
                }
            }
        }
    }

    prev_star_count_ = count;
    for (int i = 0; i < count; ++i) {
        prev_stars_[i] = curr[i];
    }
    return out_count > 0;
}

void BaizeWatchMode::UpdateStars(int64_t now, float dt) {
    EnsureDefaultStarsLocked();
    const bool active_stars = stars_ && stars_->physics.count > 0 && !swipe_.touched && !asleep_;
    wants_gravity_.store(active_stars, std::memory_order_relaxed);
    if (!active_stars) return;

    auto& chart = *stars_;
    Point g = gravity_valid_ ? gravity_ : Point{0.0f, 1.0f};
    if (!std::isfinite(g.x) || !std::isfinite(g.y)) {
        g = {0.0f, 1.0f};
    }
    if (!chart.filter_inited || !std::isfinite(chart.filtered.x) || !std::isfinite(chart.filtered.y)) {
        chart.filtered = g;
        chart.last_impulse = g;
        chart.filter_inited = true;
    } else {
        const float blend = 1.0f - std::exp(-dt / 0.085f);
        chart.filtered.x += (g.x - chart.filtered.x) * blend;
        chart.filtered.y += (g.y - chart.filtered.y) * blend;
    }

    if (gravity_valid_) {
        const Point change{g.x - chart.last_impulse.x, g.y - chart.last_impulse.y};
        if (now - chart.last_kick >= 210 && std::hypot(change.x, change.y) >= 0.46f) {
            chart.physics.ApplyKick(change.x * 215.0f, change.y * 215.0f);
            chart.last_kick = now;
        }
        chart.last_impulse = g;
    }

    const int count = std::min<int>(chart.physics.count, 9);
    int16_t old_x[9]{}, old_y[9]{};
    int8_t old_slot[9]{};
    for (int i = 0; i < count; ++i) {
        old_x[i] = static_cast<int16_t>(SafeRoundCoord(chart.physics.b[i].x, 0));
        old_y[i] = static_cast<int16_t>(SafeRoundCoord(chart.physics.b[i].y, 0));
        old_slot[i] = static_cast<int8_t>(AngleToMod72Slot(chart.physics.b[i].theta));
    }

    const bool flat = gravity_valid_ && std::hypot(chart.filtered.x, chart.filtered.y) < 0.055f;
    if (!chart.physics.Step(dt, chart.filtered.x, chart.filtered.y, flat)) {
        return;
    }
    for (int i = 0; i < count; ++i) {
        const auto& star = chart.physics.b[i];
        if (static_cast<int16_t>(SafeRoundCoord(star.x, 0)) != old_x[i] ||
            static_cast<int16_t>(SafeRoundCoord(star.y, 0)) != old_y[i] ||
            static_cast<int8_t>(AngleToMod72Slot(star.theta)) != old_slot[i]) {
            dirty_ = true;
            break;
        }
    }
}

}  // namespace baize_watch
