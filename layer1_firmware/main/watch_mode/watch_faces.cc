#include "baize_watch_mode.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <esp_timer.h>

namespace baize_watch {
namespace {
constexpr float kTau = 6.283185307f;
constexpr WatchRect kCenterCapBox{153, 112, 169, 129};
constexpr WatchRect kDigitalSummaryBox{86, 194, 234, 226};

AssetId Indexed(AssetId first, size_t index) {
    return static_cast<AssetId>(static_cast<unsigned>(first) + index);
}

void DrawCenterCap(Painter& p) {
    p.Disc(162, 122, 6, 0x754653, 105);
    p.Disc(160, 120, 6, 0xc38d81);
    p.Disc(160, 119, 4, 0xffeee3);
    p.Disc(160, 120, 2, 0xd5ac9b);
}

void Hands(Painter& p, const tm& local) {
    const float hours = local.tm_hour + local.tm_min / 60.f;
    const float minutes = local.tm_min + local.tm_sec / 60.f;
    p.Sword(kCenter, hours * kTau / 12, 56, 10, 4.3f);
    p.Sword(kCenter, minutes * kTau / 60, 76, 11, 3.3f);
    p.Sword(kCenter, local.tm_sec * kTau / 60, 82, 15, 1.1f);
    DrawCenterCap(p);
}

void TimeDigits(Painter& p, const tm& local) {
    constexpr Point positions[] = {{121, 44}, {144, 39}, {160, 38}, {176, 39}, {199, 44}};
    constexpr AssetId slots[] = {AssetId::digit_0_0, AssetId::digit_1_0, AssetId::digit_2_colon,
                                 AssetId::digit_3_0, AssetId::digit_4_0};
    const int indices[] = {local.tm_hour / 10, local.tm_hour % 10, 0, local.tm_min / 10, local.tm_min % 10};
    for (int i = 0; i < 5; ++i) p.Stamp(Indexed(slots[i], indices[i]), positions[i]);
}

void StarsTimeDigits(Painter& p, const tm& local) {
    constexpr Point positions[] = {{123, 58}, {144, 58}, {160, 57}, {176, 58}, {197, 58}};
    const AssetId glyphs[5] = {
        Indexed(AssetId::sdigit_0, local.tm_hour / 10),
        Indexed(AssetId::sdigit_0, local.tm_hour % 10),
        AssetId::sdigit_colon,
        Indexed(AssetId::sdigit_0, local.tm_min / 10),
        Indexed(AssetId::sdigit_0, local.tm_min % 10),
    };
    for (int i = 0; i < 5; ++i) p.Stamp(glyphs[i], positions[i]);
}

struct ButterflyEval {
    Point pxy{};
    int16_t ix = 0, iy = 0;
    int8_t frame = 0;
    int shadow_half = 0;
    uint8_t shadow_a = 0;
    WatchRect rect{};
};

ButterflyEval EvalButterfly(Point pt, int period, int lag, bool small,
                            int64_t now, int64_t butterfly_enter, int64_t butterfly_tap,
                            float morph, Point orb_pos) {
    ButterflyEval out{};
    const float t = std::clamp((now - butterfly_enter - lag) / float(900 - lag), 0.f, 1.f);
    const float curve = (1.f - t) * (1.f - t);
    Point pxy{pt.x + 126.f * curve, pt.y + 30.f * curve - 62.f * std::sin(t * 3.14159265f)};
    const float dx = orb_pos.x - pt.x, dy = orb_pos.y - pt.y;
    const bool surprised = morph > 0.97f && (dx * dx + dy * dy < 26.f * 26.f);
    const auto beat = (now + lag * 7) % period;
    static constexpr int8_t flap[] = {0, 1, 2, 3, 2, 1};
    int8_t frame = (t < 1.f || surprised) ? flap[(now / 48 + lag) % 6] : (beat < 540 ? flap[beat / 90] : 0);
    if (surprised) pxy.y -= 6.f;
    if (small && butterfly_tap) {
        const float fly = std::clamp((now - butterfly_tap) / 230.f, 0.f, 1.f);
        pxy = {pt.x + 95.f * fly, pt.y - 95.f * fly - 30.f * std::sin(fly * 3.14159265f)};
        frame = flap[(now / 31) % 6];
    }
    const int ix = static_cast<int>(std::lround(pxy.x));
    const int iy = static_cast<int>(std::lround(pxy.y));
    const int sh = (small ? 7 : 11) - frame;
    const int sa = static_cast<int>(std::lround((36.f + 48.f * t) * (surprised ? 0.55f : 1.0f)));
    const int hw = small ? 13 : 20;
    const int hh_top = small ? 11 : 17;
    const int hh_bot = small ? 13 : 17;
    out.pxy = pxy;
    out.ix = static_cast<int16_t>(ix);
    out.iy = static_cast<int16_t>(iy);
    out.frame = frame;
    out.shadow_half = sh;
    out.shadow_a = static_cast<uint8_t>(std::clamp(sa, 0, 255));
    out.rect = RectClamp({
        static_cast<int16_t>(std::min(ix - hw, ix - sh - 1)),
        static_cast<int16_t>(iy - hh_top),
        static_cast<int16_t>(std::max(ix + hw, ix + sh + 1)),
        static_cast<int16_t>(iy + hh_bot),
    }, kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
    return out;
}

void PaintButterfly(Painter& p, const ButterflyEval& b, AssetId first, bool small) {
    p.Panel(b.ix - b.shadow_half, b.iy + (small ? 7 : 11), 2 * b.shadow_half + 1, 5, 2, 0x906572, b.shadow_a);
    p.Stamp(Indexed(first, static_cast<size_t>(b.frame)), b.pxy);
}

void PushAndMergeRect(WatchRect* list, int& count, int cap, const WatchRect& raw) {
    const WatchRect r = RectClamp(raw, kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
    if (!r.Valid()) return;
    for (int i = 0; i < count; ++i) {
        const WatchRect u = RectUnion(list[i], r);
        if (RectIntersects(list[i], r) || u.Area() <= list[i].Area() + r.Area() + 360) {
            list[i] = u;
            bool merged = true;
            while (merged) {
                merged = false;
                for (int a = 0; a < count && !merged; ++a) {
                    for (int b = a + 1; b < count; ++b) {
                        const WatchRect ub = RectUnion(list[a], list[b]);
                        if (RectIntersects(list[a], list[b]) || ub.Area() <= list[a].Area() + list[b].Area() + 360) {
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
        int best_i = 0;
        int best_extra = INT32_MAX;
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

std::string BaizeWatchMode::FormatDigitalSummary() const {
    const auto* item = (guest_ || locked_) ? nullptr : Card();
    if (!item) return DateLabel();
    std::string short_title = item->title;
    if (short_title.find("同频呼吸") != std::string::npos) {
        short_title = "同频呼吸";
    }
    std::string raw = item->trigger_clock.empty()
        ? short_title
        : (item->trigger_clock + " · " + short_title);
    auto lines = Painter::Wrap(raw, 114, FontId::Label);
    if (lines.empty()) return DateLabel();
    std::string out(lines.front());
    while (!out.empty() && (out.back() == ' ' || out.back() == '-')) {
        out.pop_back();
    }
    if (out.size() >= 2 && out.ends_with("·")) {
        out.erase(out.size() - 2);
        while (!out.empty() && out.back() == ' ') out.pop_back();
    }
    return out.empty() ? DateLabel() : out;
}

void BaizeWatchMode::DrawOrb(Painter& p, Point point, float scale, float degrees, bool shadow) {
    const int ix = static_cast<int>(std::lround(point.x));
    const int iy = static_cast<int>(std::lround(point.y));
    if (shadow) {
        const uint32_t sh_color = (face_ == Face::Pink) ? 0x8e5c6c : 0x26111d;
        const int base_a = (face_ == Face::Pink) ? 18 : 34;
        for (int i = 0; i < 3; ++i) {
            p.Panel(ix - 9 + i * 2, iy + 13 + i, 24 - i * 4, 7 - i * 2, 3, sh_color, base_a + i * 11);
        }
    }
    constexpr float kStepDeg = 360.0f / static_cast<float>(kOrbRotSteps); // 22.5 deg
    const int frame = (static_cast<int>(std::lround(degrees / kStepDeg)) % kOrbRotSteps + kOrbRotSteps) % kOrbRotSteps;
    p.Stamp(Indexed(AssetId::core_0, static_cast<size_t>(frame)), point, scale);
    p.Stamp(AssetId::orb, point, scale);
}

void BaizeWatchMode::ButterflyOpen() {
    butterfly_tap_ = esp_timer_get_time() / 1000;
    orb_.Freeze();
    wants_gravity_.store(false, std::memory_order_relaxed);
    dirty_ = true;
}

BaizeWatchMode::AvatarHitArea BaizeWatchMode::CurrentAvatarHitArea() const {
    if (face_ == Face::Stars) return {};
    if (morph_ >= 0.80f) return {orb_.position, 28.f};
    if (face_ == Face::Pink) return {orb_.position, 43.f};
    if (morph_ <= 0.001f) return {kDigitalSeat, 73.f};
    return {orb_.position, 43.f + 30.f * (1.f - std::clamp(morph_ / 0.39f, 0.f, 1.f))};
}

BaizeWatchMode::FaceTarget BaizeWatchMode::HitFace(int x, int y) const {
    if (face_ == Face::Stars) return FaceTarget::None; // Pure immersive crystal pentagram dial (zero tap popups!)
    const auto distance_squared = [x, y](Point point) {
        const float dx = x - point.x, dy = y - point.y;
        return dx * dx + dy * dy;
    };
    if (distance_squared(kCenter) > kRadius * kRadius) return FaceTarget::None;
    const auto avatar = displayed_avatar_.radius > 0.f ? displayed_avatar_ : CurrentAvatarHitArea();
    const float avatar_distance = distance_squared(avatar.center);
    const bool hits_avatar = avatar.radius > 0.f && avatar_distance <= avatar.radius * avatar.radius;
    if (face_ == Face::Pink) {
        const float butterfly_distance = distance_squared(kButterfly);
        if (butterfly_distance <= 18 * 18 && (!hits_avatar || butterfly_distance < avatar_distance)) {
            return FaceTarget::Todo;
        }
    } else if (y >= 191 && y <= 225 && std::abs(x - 160) < 66 &&
               (!hits_avatar || avatar_distance > 20 * 20)) {
        return FaceTarget::Todo;
    }
    return hits_avatar ? FaceTarget::Avatar : FaceTarget::None;
}

void BaizeWatchMode::TapFace(FaceTarget target) {
    if (target == FaceTarget::Avatar) {
        ToggleMorph();
    } else if (target == FaceTarget::Todo) {
        if (face_ == Face::Pink) ButterflyOpen();
        else StartPageMotion({SwipeKind::Page, -1, Page::Cards}, Axis::Vertical, 190);
    }
}

void BaizeWatchMode::EnsureBakedDialBase(const tm& local, std::string_view digital_summary, bool calm_baked) {
    if (!baked_dial_base_ || !canvas_) return;
    const bool pink = (face_ == Face::Pink);
    const bool stars = (face_ == Face::Stars);
    const int bpm_shown = (pink && hr_valid_ && !guest_ && !locked_) ? bpm_ : -1;
    const bool env_shown = (pink && env_valid_);
    const int temp_rnd = env_shown ? static_cast<int>(std::lround(temp_)) : -999;

    if (baked_state_.valid && baked_state_.face == face_) {
        if (pink &&
            baked_state_.mday == local.tm_mday &&
            baked_state_.bpm_shown == bpm_shown &&
            baked_state_.env_shown == env_shown &&
            baked_state_.temp_rounded == temp_rnd) {
            return;
        }
        if (stars &&
            baked_state_.hour == local.tm_hour &&
            baked_state_.minute == local.tm_min) {
            return;
        }
        if (!pink && !stars &&
            baked_state_.mday == local.tm_mday &&
            baked_state_.hour == local.tm_hour &&
            baked_state_.minute == local.tm_min &&
            baked_state_.calm_baked == calm_baked &&
            baked_state_.summary == digital_summary) {
            return;
        }
    }

    Painter p(canvas_, assets_);
    if (pink) {
        p.Background(AssetId::pink);
        char value[24];
        std::snprintf(value, sizeof(value), "%d", local.tm_mday);
        p.Text(value, kDateX, kDateY, 0x6e434b, FontId::Date);
        if (bpm_shown >= 0) {
            std::snprintf(value, sizeof(value), "%d", bpm_shown);
            p.Disc(80, 94, 3, 0x8c5862);
            p.Disc(85, 94, 3, 0x8c5862);
            p.Panel(80, 95, 6, 4, 1, 0x8c5862);
            p.Panel(81, 98, 4, 2, 1, 0x8c5862);
            p.Text(value, 96, 95, 0x8c5862, FontId::Small);
        }
        if (env_shown) {
            std::snprintf(value, sizeof(value), "%.0f°", temp_);
            p.Text(value, 229, 94, 0x8c5862, FontId::Small);
        }
    } else if (stars) {
        p.Background(AssetId::stars_bg);
        StarsTimeDigits(p, local);
    } else {
        p.Background(AssetId::digital);
        if (calm_baked) {
            p.Stamp(AssetId::calm, kDigitalSeat);
        }
        TimeDigits(p, local);
        if (!digital_summary.empty()) {
            p.Text(digital_summary, 160, 205, 0xf5dce6, FontId::Label, true, 580);
        }
    }
    p.Mask();
    canvas_corners_masked_ = true;

    for (int ay = 0; ay < kDialSize; ++ay) {
        std::memcpy(baked_dial_base_ + ay * kDialSize,
                    canvas_ + (ay + kDialTop) * kWidth + kDialLeft,
                    static_cast<size_t>(kDialSize) * sizeof(uint16_t));
    }

    baked_state_.valid = true;
    baked_state_.face = face_;
    baked_state_.mday = local.tm_mday;
    baked_state_.hour = local.tm_hour;
    baked_state_.minute = local.tm_min;
    baked_state_.bpm_shown = bpm_shown;
    baked_state_.env_shown = env_shown;
    baked_state_.temp_rounded = temp_rnd;
    baked_state_.calm_baked = calm_baked;
    baked_state_.summary.assign(digital_summary.data(), digital_summary.size());
    face_need_full_redraw_ = true;
}

void BaizeWatchMode::RestoreDialRectFromBaked(const WatchRect& r) {
    if (!baked_dial_base_ || !r.Valid()) return;
    const auto* lut = GetCircleRowLut();
    const int y0 = std::max<int>(kDialTop, r.y1);
    const int y1 = std::min<int>(kDialTop + kDialSize - 1, r.y2);
    for (int y = y0; y <= y1; ++y) {
        const auto span = lut[y];
        const int x0 = std::max<int>(r.x1, span.x0);
        const int x1 = std::min<int>(r.x2, span.x1);
        if (x0 <= x1) {
            std::memcpy(canvas_ + y * kWidth + x0,
                        baked_dial_base_ + (y - kDialTop) * kDialSize + (x0 - kDialLeft),
                        static_cast<size_t>(x1 - x0 + 1) * sizeof(uint16_t));
        }
    }
}

bool BaizeWatchMode::RenderFaceDirtyRects(int64_t now, lv_area_t* out_areas, int& out_count, int max_areas) {
    out_count = 0;
    if (!baked_dial_base_ || !canvas_) return false;

    const auto local = LocalTime();
    if (face_ == Face::Stars) {
        return RenderStarsDirtyRects(now, local, out_areas, out_count, max_areas);
    }

    const bool pink = (face_ == Face::Pink);
    const bool voice_toast = (voice_notice_until_ != 0 && now < voice_notice_until_);
    if (voice_toast != prev_voice_notice_active_) {
        prev_voice_notice_active_ = voice_toast;
        face_need_full_redraw_ = true;
    }

    std::string summary_line;
    if (!pink) {
        summary_line = FormatDigitalSummary();
    }

    const bool calm_baked = (!pink && morph_ <= 0.001f);
    EnsureBakedDialBase(local, summary_line, calm_baked);
    EnsureCanvasCornersMasked();

    ButterflyEval bfly[2]{};
    if (pink) {
        bfly[0] = EvalButterfly(kBigButterfly, 3100, 0, false, now, butterfly_enter_, butterfly_tap_, morph_, orb_.position);
        bfly[1] = EvalButterfly(kButterfly, 3470, 155, true, now, butterfly_enter_, butterfly_tap_, morph_, orb_.position);
    }

    int8_t morph_mode = 1;
    int16_t orb_ix = static_cast<int16_t>(std::lround(orb_.position.x));
    int16_t orb_iy = static_cast<int16_t>(std::lround(orb_.position.y));
    int16_t orb_frame = 0;
    size_t morph_slot = 0;
    float morph_scale = 1.0f;
    bool blinking = false;
    WatchRect curr_orb_rect{};

    if (morph_ >= 0.999f) {
        morph_mode = 2;
        constexpr float kStepDeg = 360.0f / static_cast<float>(kOrbRotSteps);
        orb_frame = static_cast<int16_t>((static_cast<int>(std::lround(orb_.rotation / kStepDeg)) % kOrbRotSteps + kOrbRotSteps) % kOrbRotSteps);
        curr_orb_rect = RectClamp({
            static_cast<int16_t>(orb_ix - 18),
            static_cast<int16_t>(orb_iy - 18),
            static_cast<int16_t>(orb_ix + 18),
            static_cast<int16_t>(orb_iy + 22),
        }, kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
    } else if (!pink && morph_ <= 0.001f) {
        morph_mode = 0;
        blinking = (now < blink_until_);
        curr_orb_rect = {131, 115, 189, 133};
    } else {
        morph_mode = 1;
        const float time = 850.f * morph_;
        while (morph_slot + 1 < std::size(kMorphTimes) &&
               time >= (kMorphTimes[morph_slot] + kMorphTimes[morph_slot + 1]) * 0.5f) {
            ++morph_slot;
        }
        orb_frame = static_cast<int16_t>(morph_slot);
        const float logical_scale = pink ? 1.0f : 1.0f + (1.0f - std::clamp(morph_ / 0.39f, 0.f, 1.f)) * 0.82f;
        morph_scale = logical_scale * kMorphBaseScale;
        const int half_ext = static_cast<int>(std::ceil(40.f * logical_scale)) + 2;
        curr_orb_rect = RectClamp({
            static_cast<int16_t>(orb_ix - half_ext),
            static_cast<int16_t>(orb_iy - half_ext),
            static_cast<int16_t>(orb_ix + half_ext),
            static_cast<int16_t>(orb_iy + half_ext),
        }, kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
    }

    float hour_ang = 0.f, min_ang = 0.f, sec_ang = 0.f;
    WatchRect curr_hour_rect{}, curr_min_rect{}, curr_sec_rect{};
    int sec_key = -1;
    if (pink) {
        const float hours = local.tm_hour + local.tm_min / 60.f;
        const float minutes = local.tm_min + local.tm_sec / 60.f;
        hour_ang = hours * kTau / 12.f;
        min_ang  = minutes * kTau / 60.f;
        sec_ang  = local.tm_sec * kTau / 60.f;
        curr_hour_rect = RectClamp(Painter::SwordBounds(kCenter, hour_ang, 56, 10, 4.3f),
                                   kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
        curr_min_rect  = RectClamp(Painter::SwordBounds(kCenter, min_ang, 76, 11, 3.3f),
                                   kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
        curr_sec_rect  = RectClamp(Painter::SwordBounds(kCenter, sec_ang, 82, 15, 1.1f),
                                   kDialLeft, kDialTop, kDialLeft + kDialSize - 1, kDialTop + kDialSize - 1);
        sec_key = local.tm_hour * 3600 + local.tm_min * 60 + local.tm_sec;
    }

    auto paint_dynamic_in_rect = [&](Painter& p, const WatchRect& r) {
        p.SetClip(r.x1, r.y1, r.x2 + 1, r.y2 + 1);
        bool overdrew_under_hud = false;
        if (pink) {
            if (RectIntersects(r, bfly[0].rect)) {
                PaintButterfly(p, bfly[0], AssetId::flutter_big_0, false);
            }
            if (RectIntersects(r, bfly[1].rect)) {
                PaintButterfly(p, bfly[1], AssetId::flutter_small_0, true);
            }
        }
        if (morph_mode == 2) {
            if (RectIntersects(r, curr_orb_rect)) {
                DrawOrb(p, orb_.position, 1.0f, orb_.rotation, true);
                overdrew_under_hud = true;
            }
        } else if (morph_mode == 0) {
            if (blinking && RectIntersects(r, curr_orb_rect)) {
                p.Stamp(AssetId::blink, {160, 124});
            }
        } else {
            if (RectIntersects(r, curr_orb_rect)) {
                p.StampBilinear(Indexed(AssetId::morph_0, morph_slot), orb_.position, morph_scale);
                overdrew_under_hud = true;
            }
        }

        if (!pink && morph_mode != 0 && overdrew_under_hud && !summary_line.empty() &&
            RectIntersects(r, kDigitalSummaryBox)) {
            p.Text(summary_line, 160, 207, 0xf5dce6, FontId::Label, true, 580);
        }
        if (pink) {
            if (RectIntersects(r, curr_hour_rect)) p.Sword(kCenter, hour_ang, 56, 10, 4.3f);
            if (RectIntersects(r, curr_min_rect))  p.Sword(kCenter, min_ang, 76, 11, 3.3f);
            if (RectIntersects(r, curr_sec_rect))  p.Sword(kCenter, sec_ang, 82, 15, 1.1f);
            if (RectIntersects(r, kCenterCapBox))  DrawCenterCap(p);
        }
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
        paint_dynamic_in_rect(painter, full_dial);
        face_need_full_redraw_ = false;

        static constexpr lv_area_t kCircleBands[7] = {
            {83, 2, 236, 30}, {59, 31, 260, 58}, {47, 59, 272, 83}, {42, 84, 277, 155},
            {47, 156, 272, 180}, {59, 181, 260, 208}, {83, 209, 236, 237},
        };
        out_count = std::min(7, max_areas);
        for (int i = 0; i < out_count; ++i) out_areas[i] = kCircleBands[i];
    } else {
        WatchRect dirty_rects[6]{};
        int dirty_cnt = 0;

        if (pink) {
            for (int i = 0; i < 2; ++i) {
                if (bfly[i].ix != prev_bfly_[i].ix ||
                    bfly[i].iy != prev_bfly_[i].iy ||
                    bfly[i].frame != prev_bfly_[i].frame ||
                    bfly[i].shadow_a != prev_bfly_[i].shadow_a) {
                    PushAndMergeRect(dirty_rects, dirty_cnt, 6, prev_bfly_[i].rect);
                    PushAndMergeRect(dirty_rects, dirty_cnt, 6, bfly[i].rect);
                }
            }
        }

        const bool orb_changed = (morph_mode != prev_morph_mode_) ||
            (morph_mode == 0 ? (blinking != prev_blinking_)
                             : (orb_ix != prev_orb_ix_ || orb_iy != prev_orb_iy_ || orb_frame != prev_orb_frame_));
        if (orb_changed) {
            PushAndMergeRect(dirty_rects, dirty_cnt, 6, prev_orb_rect_);
            PushAndMergeRect(dirty_rects, dirty_cnt, 6, curr_orb_rect);
        }

        if (pink && sec_key != prev_hand_sec_key_) {
            PushAndMergeRect(dirty_rects, dirty_cnt, 6, prev_sec_rect_);
            PushAndMergeRect(dirty_rects, dirty_cnt, 6, curr_sec_rect);
            PushAndMergeRect(dirty_rects, dirty_cnt, 6, prev_min_rect_);
            PushAndMergeRect(dirty_rects, dirty_cnt, 6, curr_min_rect);
        }

        if (dirty_cnt == 0) {
            return false;
        }

        for (int i = 0; i < dirty_cnt; ++i) {
            RestoreDialRectFromBaked(dirty_rects[i]);
            paint_dynamic_in_rect(painter, dirty_rects[i]);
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

    if (pink) {
        for (int i = 0; i < 2; ++i) {
            prev_bfly_[i].ix = bfly[i].ix;
            prev_bfly_[i].iy = bfly[i].iy;
            prev_bfly_[i].frame = bfly[i].frame;
            prev_bfly_[i].shadow_a = bfly[i].shadow_a;
            prev_bfly_[i].rect = bfly[i].rect;
        }
        prev_hand_sec_key_ = sec_key;
        prev_hour_rect_ = curr_hour_rect;
        prev_min_rect_  = curr_min_rect;
        prev_sec_rect_  = curr_sec_rect;
    }
    prev_morph_mode_ = morph_mode;
    prev_orb_ix_ = orb_ix;
    prev_orb_iy_ = orb_iy;
    prev_orb_frame_ = orb_frame;
    prev_blinking_ = blinking;
    prev_orb_rect_ = curr_orb_rect;
    return out_count > 0;
}

void BaizeWatchMode::DrawFace(Painter& p, int64_t now) {
    const auto local = LocalTime();
    if (face_ == Face::Stars) {
        EnsureDefaultStarsLocked();
        p.Background(AssetId::stars_bg);
        StarsTimeDigits(p, local);
        PaintStarsDynamic(p, nullptr);
        return;
    }
    const bool pink = (face_ == Face::Pink);
    p.Background(pink ? AssetId::pink : AssetId::digital);
    if (pink) {
        char value[24];
        std::snprintf(value, sizeof(value), "%d", local.tm_mday);
        p.Text(value, kDateX, kDateY, 0x6e434b, FontId::Date);
        if (hr_valid_ && !guest_ && !locked_) {
            std::snprintf(value, sizeof(value), "%d", bpm_);
            p.Disc(80, 94, 3, 0x8c5862);
            p.Disc(85, 94, 3, 0x8c5862);
            p.Panel(80, 95, 6, 4, 1, 0x8c5862);
            p.Panel(81, 98, 4, 2, 1, 0x8c5862);
            p.Text(value, 96, 95, 0x8c5862, FontId::Small);
        }
        if (env_valid_) {
            std::snprintf(value, sizeof(value), "%.0f°", temp_);
            p.Text(value, 229, 94, 0x8c5862, FontId::Small);
        }
        const auto b0 = EvalButterfly(kBigButterfly, 3100, 0, false, now, butterfly_enter_, butterfly_tap_, morph_, orb_.position);
        const auto b1 = EvalButterfly(kButterfly, 3470, 155, true, now, butterfly_enter_, butterfly_tap_, morph_, orb_.position);
        PaintButterfly(p, b0, AssetId::flutter_big_0, false);
        PaintButterfly(p, b1, AssetId::flutter_small_0, true);
    }
    if (morph_ >= 0.999f) {
        DrawOrb(p, orb_.position, 1, orb_.rotation, true);
    } else if (!pink && morph_ <= 0.001f) {
        p.Stamp(AssetId::calm, kDigitalSeat);
        if (now < blink_until_) p.Stamp(AssetId::blink, {160, 124});
    } else {
        const float time = 850 * morph_;
        size_t slot = 0;
        while (slot + 1 < std::size(kMorphTimes) && time >= (kMorphTimes[slot] + kMorphTimes[slot + 1]) * 0.5f) ++slot;
        const float scale = (pink ? 1.f : 1 + (1 - std::clamp(morph_ / 0.39f, 0.f, 1.f)) * 0.82f) * kMorphBaseScale;
        p.StampBilinear(Indexed(AssetId::morph_0, slot), orb_.position, scale);
    }
    if (pink) {
        Hands(p, local);
    } else {
        TimeDigits(p, local);
        const auto summary = FormatDigitalSummary();
        if (!summary.empty()) p.Text(summary, 160, 207, 0xf5dce6, FontId::Label, true, 580);
    }
}

void BaizeWatchMode::DrawWake(Painter& p, int64_t now, bool interactive) {
    // 72% deep obsidian dimming (184/255 = 72.2%) thoroughly suppresses underlying text interference!
    const auto draw_background = [this, now](Painter& painter) {
        DrawPage(painter, ReturnPage(Page::Wake), wake_at_ ? wake_at_ : now, false);
        painter.Tint(0x04050b, 184);
    };
    if (interactive && buf_next_) {
        if (!wake_background_ready_) {
            cards_bg_valid_ = false;
            cards_drag_cached_ = false;
            dialog_cache_valid_ = false;
            list_cache_valid_ = false;
            Painter background(buf_next_, assets_);
            draw_background(background);
            wake_background_ready_ = true;
        }
        p.CopyFrame(buf_next_);
    } else {
        draw_background(p);
    }

    // Smooth bilinear-interpolated multi-color volumetric inner aurora (`控家` style, breathes with real-time mic volume)
    const float aura_opa = std::clamp(0.76f + 0.24f * energy_, 0.0f, 1.0f);
    p.StampBilinear(AssetId::wake_rim, kCenter, 2.0f, aura_opa);

    // Borderless dark frosted capsule (`#1E1F30`) floating at y ≈ 0.67D (y_center = 164), ZERO `取消收音` bare text!
    const std::string_view text = asr_.empty()
        ? (phase_ == Phase::Thinking ? "正在识别" : "我在听") : std::string_view(asr_);
    const auto rows = Painter::Wrap(text, 146, FontId::Body);
    const bool two_rows = rows.size() >= 2;
    int max_tw = 52;
    if (!rows.empty()) max_tw = std::max(max_tw, Painter::TextWidth(rows.back(), FontId::Body));
    if (two_rows) max_tw = std::max(max_tw, Painter::TextWidth(rows[rows.size() - 2], FontId::Body));
    const int pill_w = std::clamp(max_tw + 36, 98, 178);
    const int pill_h = two_rows ? 50 : 32;
    const int pill_cy = two_rows ? 162 : 164;
    p.GlassPanel(160 - pill_w / 2, pill_cy - pill_h / 2, pill_w, pill_h, pill_h / 2,
                 0x202133, 0x1a1b2b, 234, 38, false);
    if (two_rows) {
        p.Text(rows[rows.size() - 2], 160, pill_cy - 10, 0xffffff, FontId::Body);
        p.Text(rows.back(), 160, pill_cy + 11, 0xffffff, FontId::Body);
    } else if (!rows.empty()) {
        p.Text(rows.back(), 160, pill_cy, 0xffffff, FontId::Body);
    }
    DrawWatchBackChevron(p, 96, 38);
}

void BaizeWatchMode::RenderTopOrb(Painter& p, bool reactive) {
    // Dedicated native 1:1 28x28 calibrated Jade Tuanzi Orb (crisp antlers, dual heart brows, `︶ ︶` sleeping eyes!)
    const float value = reactive ? energy_ : 0.0f;
    const float scale = 1.0f + ((reactive && phase_ == Phase::Listening) ? 0.08f * value : 0.0f);
    const float sway_deg = (reactive && phase_ == Phase::Thinking)
        ? 15.0f * std::sin(static_cast<float>(last_tick_ % 6283) * 0.0055f)
        : 0.0f;
    p.Stamp(AssetId::orb28_core, {160.0f, 22.0f}, scale, sway_deg, 1.0f);
    p.Stamp(AssetId::orb28_lens, {160.0f, 22.0f}, scale, 0.0f, 1.0f);
    if (reactive && phase_ == Phase::Speaking && value > 0.08f) {
        p.Panel(152, 14, 9, 3, 2, 0xf6f5f4, static_cast<int>(165 * value));
    }
}

}  // namespace baize_watch
