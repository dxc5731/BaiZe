#include "baize_watch_mode.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <vector>

namespace baize_watch {
namespace {
constexpr int kTop = 53;
constexpr int kBottom = 180;
constexpr int kLineHeight = 22;
constexpr int kUserWidth = 158;
constexpr int kReplyWidthMax = 184;
constexpr int kTailPadding = 12;
constexpr int kBubbleWidth = 184;

// Electric Indigo (#3B49DF) -> Violet (#6D4AFF) borderless diagonal gradient user bubble
constexpr uint32_t kBubbleTopLeft  = 0x3b49df;
constexpr uint32_t kBubbleBotRight = 0x6d4aff;

struct ReplyLine {
    std::string_view text;
    int x;
    int y;
};

struct ReplyLayout {
    std::array<ReplyLine, 9> visible;
    size_t count = 0;
    int end = 0;
};

ReplyLayout LayoutReply(std::string_view text, int first_y, int scroll_width = 0) {
    ReplyLayout layout;
    int y = first_y;
    while (!text.empty()) {
        const auto center = std::clamp(y, kTop + kLineHeight / 2, kBottom - kLineHeight / 2);
        const int chord = std::min(kReplyWidthMax, Painter::Chord(center, kLineHeight, 13));
        const int width = scroll_width ? std::min(chord, scroll_width) : chord;
        const auto row = Painter::NextLine(text, width, FontId::Body);
        if (y + kLineHeight / 2 > kTop && y - kLineHeight / 2 < kBottom && layout.count < layout.visible.size()) {
            layout.visible[layout.count++] = {row, 160 - width / 2, y};
        }
        y += kLineHeight;
    }
    layout.end = y - kLineHeight / 2;
    return layout;
}

void DrawBottomTalkBar(Painter& p, BaizeWatchMode::Phase phase, std::string_view asr,
                       std::string_view all_reply, std::string_view reply_status) {
    // Borderless translucent dark frosted capsule cradled by the 6 o'clock aurora mist band
    if (phase == BaizeWatchMode::Phase::Listening) {
        const auto lines = Painter::Wrap(asr.empty() ? "我在听" : asr, 136, FontId::Body);
        const std::string_view label = lines.empty() ? "我在听" : lines.back();
        const int tw = Painter::TextWidth(label, FontId::Body);
        const int pw = std::clamp(tw + 32, 106, 168);
        p.GlassPanel(160 - pw / 2, 195, pw, 28, 14, 0x202238, 0x191a2d, 212, 40, false);
        p.Text(label, 160, 209, 0xffffff, FontId::Body);
    } else {
        if (!all_reply.empty() && !reply_status.empty()) {
            p.Text(reply_status, 160, 185, 0xf2d4e4, FontId::Small);
        }
        p.GlassPanel(107, 195, 106, 28, 14, 0x1a1b2e, 0x161728, 192, 38, false);
        p.Text("点击说话", 160, 209, 0xffffff, FontId::Body);
    }
}
}  // namespace

void BaizeWatchMode::DrawDialogue(Painter& p, bool interactive) {
    // #05060C pure deep-space obsidian + 6 o'clock native 1:1 ice-cyan -> blue -> violet -> sakura aurora mist
    p.FillCircle(0x05060c);
    p.StampBilinear(AssetId::aurora, {160.0f, 214.0f}, 2.0f);
    RenderTopOrb(p, true);
    DrawWatchBackChevron(p, 96, 38);
    if (locked_) {
        p.Text("已锁屏", 160, 118, 0xf1f4fa);
        return;
    }

    const std::string_view all(reply_ ? reply_ : "", reply_length_);
    const std::string_view answer = all.empty() ? std::string_view(reply_status_) : all;
    const auto user_rows = Painter::Wrap(user_, kUserWidth, FontId::Body);
    const int bubble_height = user_rows.empty() ? 0 : (18 + int(user_rows.size()) * 21);
    const int body_offset = bubble_height ? (bubble_height + 10) : 0;
    const int origin = kTop + body_offset + kLineHeight / 2;

    const auto natural = LayoutReply(answer, origin);
    const int scroll_width = (natural.end + kTailPadding > kBottom)
        ? std::min(Painter::Chord(kTop + kLineHeight / 2, kLineHeight, 13),
                   Painter::Chord(kBottom - kLineHeight / 2, kLineHeight, 13))
        : 0;
    const auto unscrolled = scroll_width ? LayoutReply(answer, origin, scroll_width) : natural;
    const int limit = std::max(0, unscrolled.end + kTailPadding - kBottom);
    const int scroll = follow_tail_ ? limit : std::min(dialogue_scroll_, limit);
    const int overscroll = (interactive && swipe_.target.kind == SwipeKind::Scroll)
        ? static_cast<int>(std::lround(swipe_.offset)) : 0;
    const int shift = scroll + overscroll;
    const int start = kTop - shift;
    const auto reply_rows = shift ? LayoutReply(answer, origin - shift, scroll_width) : unscrolled;

    if (interactive) {
        dialogue_max_ = limit;
        dialogue_scroll_ = scroll;
    }

    p.CutRows(kTop, kBottom);
    if (!user_rows.empty() && start + bubble_height > kTop && start < kBottom) {
        p.GlassPanel(160 - kBubbleWidth / 2, start, kBubbleWidth, bubble_height, 15,
                     kBubbleTopLeft, kBubbleBotRight, 250, 44, false);
        for (size_t i = 0; i < user_rows.size(); ++i) {
            const int y = start + 19 + int(i) * 21;
            if (y >= kTop - 8 && y < kBottom + 8) {
                p.Text(user_rows[i], 160 - kUserWidth / 2, y, 0xffffff, FontId::Body, false);
            }
        }
    }
    for (size_t i = 0; i < reply_rows.count; ++i) {
        const auto& row = reply_rows.visible[i];
        p.Text(row.text, row.x, row.y, 0xffffff, FontId::Body, false);
    }
    p.CutRows(0, kHeight);
    DrawBottomTalkBar(p, phase_, asr_, all, reply_status_);
}

bool BaizeWatchMode::ComposeDialogueFastScroll(bool interactive, lv_area_t* out_area, bool& full_circle) {
    full_circle = false;
    if (!buf_curr_ || !buf_next_ || locked_ || phase_ != Phase::Idle || energy_ > 0.005f) {
        return false;
    }

    constexpr int kStripLeft = 66;
    constexpr int kStripW    = 188; // 4-byte aligned, covers x = 66..253 (>= kBubbleWidth = 184)
    constexpr int kStripH    = 270; // 188 * 270 * 3 = 152,280 B <= 153,600 B (buf_next_)
    constexpr int kViewH     = kBottom - kTop; // 136 rows
    constexpr size_t kStripPixels = static_cast<size_t>(kStripW) * kStripH;

    uint16_t* strip_rgb   = buf_next_;
    uint8_t*  strip_alpha = reinterpret_cast<uint8_t*>(buf_next_ + kStripPixels);

    const bool content_changed = !dialog_cache_valid_ ||
                                 dialog_cached_turn_ != turn_ ||
                                 dialog_cached_reply_len_ != reply_length_ ||
                                 dialog_cached_user_ != user_ ||
                                 dialog_cached_status_ != reply_status_;

    int limit = std::max(0, dialog_total_h_ + kTailPadding - kViewH);
    int scroll = follow_tail_ ? limit : std::min(dialogue_scroll_, limit);
    const int overscroll = (interactive && swipe_.target.kind == SwipeKind::Scroll)
        ? static_cast<int>(std::lround(swipe_.offset)) : 0;
    int shift = scroll + overscroll;

    const int doc_end = std::max(0, dialog_total_h_ + 16);
    const int vis_d0 = std::clamp(shift, 0, doc_end);
    const int vis_d1 = std::clamp(shift + kViewH, 0, doc_end);
    const bool strip_miss = (vis_d0 < vis_d1) &&
                            (vis_d0 < dialog_strip_y0_ || vis_d1 > dialog_strip_y0_ + kStripH);

    if (content_changed || strip_miss) {
        wake_background_ready_ = false;
        swipe_curr_captured_ = false;
        swipe_next_valid_ = false;
        cards_bg_valid_ = false;
        cards_drag_cached_ = false;
        cards_bg_flushed_ = false;
        list_cache_valid_ = false;
        list_bg_flushed_ = false;

        const std::string_view all(reply_ ? reply_ : "", reply_length_);
        const std::string_view answer = all.empty() ? std::string_view(reply_status_) : all;

        if (content_changed) {
            Painter bg(buf_curr_, assets_);
            bg.FillCircle(0x05060c);
            bg.StampBilinear(AssetId::aurora, {160.0f, 214.0f}, 2.0f);
            RenderTopOrb(bg, false);
            DrawWatchBackChevron(bg, 96, 38);
            DrawBottomTalkBar(bg, Phase::Idle, {}, all, reply_status_);
            bg.Mask();

            dialog_cached_turn_ = turn_;
            dialog_cached_reply_len_ = reply_length_;
            dialog_cached_user_ = user_;
            dialog_cached_status_ = reply_status_;
            dialog_cache_valid_ = true;
            dialog_bg_flushed_ = false;
        }

        const auto user_rows = Painter::Wrap(user_, kUserWidth, FontId::Body);
        const int bubble_height = user_rows.empty() ? 0 : (18 + int(user_rows.size()) * 21);
        const int body_offset = bubble_height ? (bubble_height + 10) : 0;
        const int origin = kTop + body_offset + kLineHeight / 2;

        const auto natural = LayoutReply(answer, origin);
        const int scroll_width = (natural.end + kTailPadding > kBottom)
            ? std::min(Painter::Chord(kTop + kLineHeight / 2, kLineHeight, 13),
                       Painter::Chord(kBottom - kLineHeight / 2, kLineHeight, 13))
            : 0;

        std::vector<ReplyLine> doc_lines;
        doc_lines.reserve(24);
        {
            std::string_view rem = answer;
            int y_screen = origin;
            while (!rem.empty()) {
                const auto center = std::clamp(y_screen, kTop + kLineHeight / 2, kBottom - kLineHeight / 2);
                const int chord = std::min(kReplyWidthMax, Painter::Chord(center, kLineHeight, 13));
                const int width = scroll_width ? std::min(chord, scroll_width) : chord;
                const auto row = Painter::NextLine(rem, width, FontId::Body);
                doc_lines.push_back({row, 160 - width / 2, y_screen - kTop});
                y_screen += kLineHeight;
            }
            dialog_total_h_ = (y_screen - kLineHeight / 2) - kTop;
        }

        limit = std::max(0, dialog_total_h_ + kTailPadding - kViewH);
        scroll = follow_tail_ ? limit : std::min(dialogue_scroll_, limit);
        shift = scroll + overscroll;
        dialog_strip_y0_ = std::max(0, shift - 68);

        std::memset(strip_rgb, 0, kStripPixels * sizeof(uint16_t));
        std::memset(strip_alpha, 0, kStripPixels);
        Painter sp(strip_rgb, assets_, kStripW, kStripH, strip_alpha);

        if (!user_rows.empty() && bubble_height > dialog_strip_y0_ && 0 < dialog_strip_y0_ + kStripH) {
            const int by = -dialog_strip_y0_;
            sp.GlassPanel((160 - kBubbleWidth / 2) - kStripLeft, by, kBubbleWidth, bubble_height, 15,
                          kBubbleTopLeft, kBubbleBotRight, 250, 44, false);
            for (size_t i = 0; i < user_rows.size(); ++i) {
                const int ty = by + 19 + int(i) * 21;
                if (ty >= -16 && ty < kStripH + 16) {
                    sp.Text(user_rows[i], (160 - kUserWidth / 2) - kStripLeft, ty, 0xffffff, FontId::Body, false);
                }
            }
        }
        for (const auto& line : doc_lines) {
            const int ty = line.y - dialog_strip_y0_;
            if (ty >= -16 && ty < kStripH + 16) {
                sp.Text(line.text, line.x - kStripLeft, ty, 0xffffff, FontId::Body, false);
            }
        }
    }

    if (interactive) {
        dialogue_max_ = limit;
        dialogue_scroll_ = scroll;
    }

    if (!dialog_bg_flushed_) {
        std::memcpy(canvas_, buf_curr_, kWidth * kHeight * sizeof(uint16_t));
        canvas_corners_masked_ = true;
        dialog_bg_flushed_ = true;
        full_circle = true;
    } else {
        EnsureCanvasCornersMasked();
        for (int y = kTop; y < kBottom; ++y) {
            std::memcpy(canvas_ + y * kWidth + kStripLeft,
                        buf_curr_ + y * kWidth + kStripLeft,
                        kStripW * sizeof(uint16_t));
        }
        full_circle = false;
    }

    const auto* lut = GetCircleRowLut();
    for (int y = kTop; y < kBottom; ++y) {
        const int sy = (y - kTop) + shift - dialog_strip_y0_;
        if (static_cast<unsigned>(sy) >= static_cast<unsigned>(kStripH)) continue;
        const auto span = lut[y];
        const int x0 = std::max<int>(kStripLeft, span.x0);
        const int x1 = std::min<int>(kStripLeft + kStripW - 1, span.x1);
        if (x0 > x1) continue;

        uint16_t* dst = canvas_ + y * kWidth;
        const uint16_t* s_rgb = strip_rgb + sy * kStripW;
        const uint8_t*  s_a   = strip_alpha + sy * kStripW;

        int sx = x0 - kStripLeft;
        const int sx_end = x1 - kStripLeft;
        while (sx <= sx_end) {
            if ((sx & 3) == 0 && sx + 3 <= sx_end) {
                const uint32_t a4 = *reinterpret_cast<const uint32_t*>(s_a + sx);
                if (a4 == 0) { sx += 4; continue; }
                if ((a4 & 0xFEFEFEFEu) == 0xFEFEFEFEu) {
                    std::memcpy(dst + kStripLeft + sx, s_rgb + sx, 4 * sizeof(uint16_t));
                    sx += 4;
                    continue;
                }
            }
            const uint8_t a = s_a[sx];
            if (a) {
                const int x = kStripLeft + sx;
                dst[x] = (a >= 254) ? s_rgb[sx] : BlendRgb565Fast(dst[x], s_rgb[sx], a);
            }
            ++sx;
        }
    }

    if (out_area) {
        *out_area = {kStripLeft, kTop, kStripLeft + kStripW - 1, kBottom - 1};
    }
    return true;
}
}  // namespace baize_watch
