#include "baize_watch_mode.h"
#include "watch_intervention.h"
#include <esp_timer.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace baize_watch {
namespace {
constexpr uint32_t kWhite = 0xffffff;
constexpr uint32_t kCatMuted = 0xb4b0cc;
constexpr uint32_t kListMeta = 0xa5a2c2;
constexpr uint32_t kListSource = 0x787692;
constexpr uint32_t kSectionGrey = 0x9692b4;
constexpr uint32_t kCyanLeft = 0x67e8f9;
constexpr uint32_t kPinkPurpleRight = 0xe879f9;
constexpr uint32_t kSakuraRight = 0xf48fb1;

constexpr int kCardW = 176;
constexpr int kCardH = 124;

bool Near(int x, int y, Point p, float radius) {
    return std::hypot(x - p.x, y - p.y) <= radius;
}

void Paragraph(Painter& p, std::string_view text, int y, int maximum, int width,
               uint32_t color, FontId font, int gap) {
    const auto lines = Painter::Wrap(text, width, font);
    for (size_t i = 0; i < std::min(size_t(maximum), lines.size()); ++i) {
        p.Text(lines[i], 160, y + int(i) * gap, color, font);
    }
}

enum class CardKind { Reminder, Fortune, Care };

CardKind ClassifyTodo(const Todo& item) {
    if (item.source == "daily_fortune" || item.category.find("灵签") != std::string::npos) {
        return CardKind::Fortune;
    }
    if (item.source == "reminder" && item.category.find("约定") != std::string::npos) {
        return CardKind::Reminder;
    }
    if (item.source == "reminder" && item.category.find("关怀") == std::string::npos &&
        item.category.find("调养") == std::string::npos) {
        return CardKind::Reminder;
    }
    return CardKind::Care;
}

// 16x16 (or 14x14 wing) circular colored category badge: warm gold clock / coral fortune / emerald leaf
void DrawCategoryBadge(Painter& p, int cx, int cy, int r_outer, const Todo& item) {
    const CardKind kind = ClassifyTodo(item);
    if (kind == CardKind::Reminder) {
        p.Disc(cx, cy, r_outer, 0x4b3722, 255);
        p.Disc(cx, cy, std::max(3, r_outer - 3), 0xe8a848, 255);
        p.Panel(cx, cy - 3, 1, 4, 0, 0x332211, 255);
        p.Panel(cx, cy, 3, 1, 0, 0x332211, 255);
    } else if (kind == CardKind::Fortune) {
        p.Disc(cx, cy, r_outer, 0x4c242e, 255);
        p.Disc(cx, cy, std::max(3, r_outer - 3), 0xf26b7a, 255);
        p.Disc(cx, cy, 1, 0xfff0f3, 255);
    } else {
        p.Disc(cx, cy, r_outer, 0x1e3c33, 255);
        p.Disc(cx, cy, std::max(3, r_outer - 3), 0x58c99c, 255);
        p.Panel(cx - 1, cy - 2, 3, 5, 1, 0x17322a, 220);
    }
}

uint32_t ListDotColor(const Todo& item) {
    const CardKind kind = ClassifyTodo(item);
    if (kind == CardKind::Reminder) return 0xf85c50;
    if (kind == CardKind::Fortune)  return 0xf48fb8;
    return 0x5eead4;
}

std::string_view SourceDescription(const Todo& item) {
    if (item.source == "reminder") {
        return (item.category.find("约定") != std::string::npos) ? "语音约定" : "白泽关怀提醒";
    }
    if (item.source == "daily_fortune") return "白泽每日灵签";
    if (item.source == "action_card")   return "中医经络调养";
    if (item.source == "report")        return "身心参考报告";
    return "白泽调理建议";
}

bool IsSeparatorCodepoint(uint32_t cp) {
    return cp == ' ' || cp == '\t' || cp == '\n' || cp == ':' || cp == 0xFF1A /*：*/ ||
           cp == ',' || cp == 0xFF0C /*，*/ || cp == 0x3001 /*、*/ || cp == 0x3002 /*。*/ ||
           cp == ';' || cp == 0xFF1B /*；*/ || cp == '|' || cp == 0xB7 /*·*/ || cp == '-';
}

size_t DecodeUtf8At(std::string_view src, size_t pos, uint32_t& cp) {
    if (pos >= src.size()) { cp = 0; return 0; }
    const uint8_t b = static_cast<uint8_t>(src[pos]);
    const size_t len = (b < 0x80) ? 1 : ((b >> 5) == 0x6 ? 2 : ((b >> 4) == 0xE ? 3 : 4));
    if (pos + len > src.size()) { cp = 0; return 0; }
    if (len == 1) cp = b;
    else if (len == 2) cp = ((b & 0x1Fu) << 6) | (static_cast<uint8_t>(src[pos + 1]) & 0x3Fu);
    else if (len == 3) cp = ((b & 0x0Fu) << 12) | ((static_cast<uint8_t>(src[pos + 1]) & 0x3Fu) << 6) |
                            (static_cast<uint8_t>(src[pos + 2]) & 0x3Fu);
    else cp = ((b & 0x07u) << 18) | ((static_cast<uint8_t>(src[pos + 1]) & 0x3Fu) << 12) |
              ((static_cast<uint8_t>(src[pos + 2]) & 0x3Fu) << 6) | (static_cast<uint8_t>(src[pos + 3]) & 0x3Fu);
    return len;
}

void TrimTrailingSeparators(std::string& s) {
    while (!s.empty()) {
        size_t last_pos = s.size() - 1;
        while (last_pos > 0 && (static_cast<uint8_t>(s[last_pos]) & 0xC0u) == 0x80u) {
            --last_pos;
        }
        uint32_t cp = 0;
        const size_t len = DecodeUtf8At(s, last_pos, cp);
        if (!len || !IsSeparatorCodepoint(cp)) break;
        s.erase(last_pos);
    }
}

std::string CleanSubtitleText(std::string_view src, bool strip_paren) {
    if (src.starts_with("此刻 · ")) src.remove_prefix(std::strlen("此刻 · "));
    else if (src.starts_with("此刻·")) src.remove_prefix(std::strlen("此刻·"));

    std::string out;
    out.reserve(src.size());
    bool in_paren = false;
    for (size_t pos = 0; pos < src.size();) {
        uint32_t cp = 0;
        const size_t len = DecodeUtf8At(src, pos, cp);
        if (!len || cp == '\n') break;
        if (strip_paren && (cp == '(' || cp == 0xFF08 /*（*/)) {
            in_paren = true;
            pos += len;
            continue;
        }
        if (strip_paren && in_paren) {
            if (cp == ')' || cp == 0xFF09 /*）*/) in_paren = false;
            pos += len;
            continue;
        }
        out.append(src, pos, len);
        pos += len;
    }
    TrimTrailingSeparators(out);
    return out;
}

std::string FitToPixelWidth(std::string_view src, int max_px, FontId font, bool strip_paren = false) {
    const std::string cleaned = CleanSubtitleText(src, strip_paren);
    if (Painter::TextWidth(cleaned, font) <= max_px) return cleaned;

    std::string out;
    out.reserve(cleaned.size());
    for (size_t pos = 0; pos < cleaned.size();) {
        uint32_t cp = 0;
        const size_t len = DecodeUtf8At(cleaned, pos, cp);
        if (!len) break;
        std::string candidate = out;
        candidate.append(cleaned, pos, len);
        if (Painter::TextWidth(candidate, font) > max_px) break;
        out.swap(candidate);
        pos += len;
    }
    TrimTrailingSeparators(out);
    return out;
}

// Extract clean `宜` / `忌` clause without cutting `、` phrases mid-word or overflowing `max_px`
std::string ExtractFortuneClause(std::string_view src, int max_px) {
    size_t pos = 0;
    while (pos < src.size()) {
        uint32_t cp = 0;
        const size_t len = DecodeUtf8At(src, pos, cp);
        if (!len || !IsSeparatorCodepoint(cp)) break;
        pos += len;
    }

    std::vector<std::string> parts;
    std::string cur;
    while (pos < src.size()) {
        if (src.substr(pos).starts_with("忌 ") || src.substr(pos).starts_with("忌：") ||
            ((!parts.empty() || cur.size() >= 6) && src.substr(pos).starts_with("忌"))) {
            break;
        }
        uint32_t cp = 0;
        const size_t len = DecodeUtf8At(src, pos, cp);
        if (!len || cp == '\n' || cp == 0x3002 /*。*/ || cp == 0xFF1B /*；*/) break;
        if (IsSeparatorCodepoint(cp)) {
            if (!cur.empty()) {
                parts.push_back(std::move(cur));
                cur.clear();
            }
            pos += len;
            continue;
        }
        cur.append(src, pos, len);
        pos += len;
    }
    if (!cur.empty()) parts.push_back(std::move(cur));
    if (parts.empty()) return {};

    std::string out = FitToPixelWidth(parts[0], max_px, FontId::Small);
    for (size_t i = 1; i < parts.size(); ++i) {
        std::string joined = out + parts[i];
        if (Painter::TextWidth(joined, FontId::Small) <= max_px) {
            out.swap(joined);
        } else {
            break;
        }
    }
    return out;
}

struct SubPillSpec {
    std::string prefix;
    uint32_t prefix_color = 0xf47280;
    std::string body;
    uint32_t body_color = 0xf5f3ff;
};

void BuildDualSubPills(const Todo& todo, SubPillSpec& left_pill, SubPillSpec& right_pill) {
    constexpr int kPrefixedMaxPx = 47;
    constexpr int kCenteredMaxPx = 63;

    if (ClassifyTodo(todo) == CardKind::Fortune ||
        todo.summary.starts_with("宜 ") || todo.summary.starts_with("宜：")) {
        const std::string combined = todo.summary + "\n" + todo.detail;
        const size_t yi_pos = combined.find("宜");
        const size_t ji_pos = combined.find("忌");
        std::string yi_val = (yi_pos != std::string::npos)
            ? ExtractFortuneClause(std::string_view(combined).substr(yi_pos + 3), kPrefixedMaxPx)
            : std::string{};
        std::string ji_val = (ji_pos != std::string::npos)
            ? ExtractFortuneClause(std::string_view(combined).substr(ji_pos + 3), kPrefixedMaxPx)
            : std::string{};
        if (yi_val.empty()) yi_val = "顺势";
        if (ji_val.empty()) ji_val = "急躁";
        left_pill  = {"宜", 0xf47280, yi_val, 0xf5f3ff};
        right_pill = {"忌", 0x9a96b8, ji_val, 0xe4e2f2};
        return;
    }

    if (todo.source == "reminder") {
        const char* tag_l = (todo.category.find("约定") != std::string::npos) ? "语音约定" : "主动关怀";
        std::string tag_r = (todo.status == "pending") ? "准时提醒"
                          : (!todo.updated_clock.empty() ? (todo.updated_clock + "更新") : "待确认");
        left_pill  = {"", 0xe8a848, FitToPixelWidth(tag_l, kCenteredMaxPx, FontId::Small), 0xeae7f8};
        right_pill = {"", 0x9a96b8, FitToPixelWidth(tag_r, kCenteredMaxPx, FontId::Small), 0xcac6e2};
        return;
    }

    if (todo.source == "action_card") {
        const char* dur = (todo.detail.find("2 分钟") != std::string::npos ||
                           todo.detail.find("2分钟") != std::string::npos) ? "各2分钟" : "各1分钟";
        left_pill  = {"", 0x6ee7b7, "轻揉穴位", 0xdcfce7};
        right_pill = {"", 0x9a96b8, dur, 0xd4d0ea};
        return;
    }

    if (todo.source == "report") {
        left_pill  = {"", 0x67e8f9, "周期小结", 0xe6f9ff};
        right_pill = {"", 0x9a96b8, "手机查看", 0xd4d0ea};
        return;
    }

    // `user_profile` (白泽调理笺: 饮茶/饮食/穴位/作息)
    const char* care_tag = "顺时调养";
    if (todo.title.find("饮茶") != std::string::npos) care_tag = "温热慢饮";
    else if (todo.title.find("饮食") != std::string::npos) care_tag = "温热少冷";
    else if (todo.title.find("穴位") != std::string::npos) care_tag = "轻揉舒缓";
    else if (todo.title.find("作息") != std::string::npos) care_tag = "呼吸助眠";
    left_pill  = {"", 0x6ee7b7, FitToPixelWidth(care_tag, kCenteredMaxPx, FontId::Small), 0xe2fbf0};
    right_pill = {"", 0x9a96b8, "白泽定制", 0xd4d0ea};
}

void PaintRichCardContent(Painter& cp, int ox, int oy, const Todo& todo) {
    // 176x124 card local layout with origin (ox, oy):
    // Row 1 (oy + 19): 16x16 badge + 14px `#B4B0CC` category
    DrawCategoryBadge(cp, ox + 20, oy + 19, 8, todo);
    const std::string cat_line = FitToPixelWidth(todo.category, 126, FontId::Label);
    if (!cat_line.empty()) {
        cp.Text(cat_line, ox + 33, oy + 19, kCatMuted, FontId::Label, false);
    }

    // Row 2 (oy + 45): pure white bold title (auto-scales Title -> Body -> Label -> Small so complete title fits cleanly!)
    const bool has_clock = !todo.trigger_clock.empty();
    FontId title_font = FontId::Title;
    if (Painter::TextWidth(todo.title, FontId::Title) > 154) {
        if (Painter::TextWidth(todo.title, FontId::Body) <= 156) {
            title_font = FontId::Body;
        } else if (!has_clock || Painter::TextWidth(todo.title, FontId::Label) <= 156) {
            title_font = FontId::Label;
        } else {
            title_font = FontId::Small;
        }
    }
    const auto title_lines = Painter::Wrap(todo.title, 156, title_font);
    if (!title_lines.empty()) {
        cp.Text(title_lines[0], ox + 11, oy + 45, kWhite, title_font, false);
        if (!has_clock && title_lines.size() > 1 && todo.summary.empty()) {
            cp.Text(FitToPixelWidth(title_lines[1], 154, title_font), ox + 11, oy + 67, kWhite, title_font, false);
        }
    }

    // Row 3 (oy + 70..72): prominent clock (`22:30`) or crisp single-line subtitle
    if (has_clock) {
        cp.Text(todo.trigger_clock, ox + 11, oy + 72, 0xf8f6ff, FontId::Time, false);
    } else if (ClassifyTodo(todo) == CardKind::Fortune) {
        std::string sub = (!todo.detail.empty() && !todo.detail.starts_with("宜"))
            ? FitToPixelWidth(todo.detail, 152, FontId::Label, true)
            : (!todo.updated_clock.empty() ? (todo.updated_clock + " 今日吉签") : "顺时应势 · 心安神定");
        cp.Text(FitToPixelWidth(sub, 152, FontId::Label), ox + 11, oy + 70, 0xd6d2ea, FontId::Label, false);
    } else if (todo.summary != todo.title && !todo.summary.empty()) {
        const std::string sub = FitToPixelWidth(todo.summary, 152, FontId::Label, true);
        if (!sub.empty()) {
            cp.Text(sub, ox + 11, oy + 70, 0xd6d2ea, FontId::Label, false);
        }
    }

    // Row 4 (oy + 91..112): dual structured `#2D2B42` sub-pills (75x21 each, pixel-clamped, zero overflow!)
    SubPillSpec lp{}, rp{};
    BuildDualSubPills(todo, lp, rp);
    const int pill_y = oy + 91;
    cp.GlassPanel(ox + 10, pill_y, 75, 21, 10, 0x2f2d45, 0x29273d, 240, 28, false);
    cp.GlassPanel(ox + 91, pill_y, 75, 21, 10, 0x2f2d45, 0x29273d, 240, 28, false);

    auto draw_mini_pill_text = [&](int px, const SubPillSpec& sp) {
        if (!sp.prefix.empty()) {
            cp.Text(sp.prefix, px + 6, pill_y + 10, sp.prefix_color, FontId::Small, false);
            cp.Text(sp.body, px + 21, pill_y + 10, sp.body_color, FontId::Small, false);
        } else {
            cp.Text(sp.body, px + 37, pill_y + 10, sp.body_color, FontId::Small, true);
        }
    };
    draw_mini_pill_text(ox + 10, lp);
    draw_mini_pill_text(ox + 91, rp);
}

void DrawTodoDualHeader(Painter& p) {
    // `白泽建议` (ice-cyan #67E8F9 -> pink-purple #E879F9 per-column gradient) | `全局待办` (#FFFFFF)
    p.GradientText("白泽建议", 123, 48, kCyanLeft, kPinkPurpleRight, FontId::Label, true);
    p.Panel(158, 42, 1, 12, 0, 0x62607e, 220);
    p.Text("全局待办", 194, 48, kWhite, FontId::Label, true);
}

void DrawViewAllButton(Painter& p) {
    p.GlassPanel(112, 194, 96, 28, 14, 0x27263a, 0x212032, 242, 38, false);
    p.GradientText("查看全部", 160, 208, kCyanLeft, kSakuraRight, FontId::Label, true);
}
}  // namespace

const Todo* BaizeWatchMode::Find(std::string_view id) const {
    const auto it = std::find_if(todos_.begin(), todos_.end(), [&](const Todo& todo) { return todo.id == id; });
    return it == todos_.end() ? nullptr : &*it;
}

size_t BaizeWatchMode::CarouselCount() const {
    const auto now = UtcNow();
    return std::count_if(todos_.begin(), todos_.end(), [=](const Todo& item) {
        return item.carousel && (!item.expire_epoch || item.expire_epoch > now);
    });
}

const Todo* BaizeWatchMode::Card() const {
    int index = 0;
    const Todo* first = nullptr;
    const auto now = UtcNow();
    for (const auto& item : todos_) {
        if (!item.carousel || (item.expire_epoch && item.expire_epoch <= now)) continue;
        if (!first) first = &item;
        if (index++ == cards_index_) return &item;
    }
    return first;
}

void BaizeWatchMode::OpenCards() {
    if (action_failed_) {
        action_failed_ = false;
        cards_bg_valid_ = false;
    }
    ChangePage(Page::Cards);
}

void BaizeWatchMode::OpenDetail(const Todo& todo, Page from) {
    detail_id_ = todo.id;
    detail_from_ = from;
    detail_scroll_ = 0;
    action_failed_ = false;
    ChangePage(Page::Detail);
}

void BaizeWatchMode::FocusCarouselCard(std::string_view id) {
    if (id.empty()) return;
    const auto now = UtcNow();
    int idx = 0;
    for (const auto& item : todos_) {
        if (!item.carousel || (item.expire_epoch && item.expire_epoch <= now)) continue;
        if (item.id == id) {
            if (cards_index_ != idx) {
                cards_index_ = idx;
                cards_drag_cached_ = false;
            }
            return;
        }
        ++idx;
    }
}

BaizeWatchMode::Page BaizeWatchMode::ReturnPage(Page page) const {
    switch (page) {
        case Page::Detail: return Page::Cards;
        case Page::List: return Page::Cards;
        case Page::Reminder: return reminder_from_;
        case Page::Wake:
        case Page::Dialogue:
            if (wake_from_ == Page::Detail && !Find(detail_id_)) return Page::Cards;
            if (wake_from_ == Page::Reminder) {
                const auto* reminder = Find(due_id_);
                if (!reminder || reminder->trigger_epoch > UtcNow()) return reminder_from_;
            }
            if (wake_from_ == Page::Wake || wake_from_ == Page::Dialogue) return Page::Face;
            return wake_from_;
        default: return Page::Face;
    }
}

BaizeWatchMode::GestureResult BaizeWatchMode::LeaveDialogueToOriginLocked() {
    voice_cancelled_ = true;
    hide_reply_ = true;
    asr_.clear();
    asr_started_ = asr_final_ = false;
    if (wake_from_ == Page::Detail && !Find(detail_id_)) {
        FocusCarouselCard(detail_id_);
    }
    ChangePage(ReturnPage(Page::Dialogue));
    return GestureResult::StopListening;
}

void BaizeWatchMode::Back() {
    const auto from = page_;
    if (from == Page::Reminder) due_id_.clear();
    if (from == Page::Detail) FocusCarouselCard(detail_id_);
    ChangePage(ReturnPage(from));
    if (from == Page::Reminder) ShowPendingReminder();
}

void BaizeWatchMode::ShowPendingReminder() {
    if (guest_ || locked_ || page_ == Page::Reminder || page_ == Page::Wake || phase_ != Phase::Idle) return;
    while (!due_queue_.empty()) {
        auto id = std::move(due_queue_.front());
        due_queue_.pop_front();
        const auto* item = Find(id);
        if (!item || item->trigger_epoch > UtcNow()) continue;
        due_id_ = std::move(id);
        reminder_from_ = page_;
        ChangePage(Page::Reminder);
        return;
    }
}

void BaizeWatchMode::DrawCards(Painter& p, float drag, int neighbor) {
    p.Background(AssetId::todo);
    RenderTopOrb(p, false);
    if (guest_ || locked_) {
        p.Text("全局待办", 160, 48, kWhite);
        p.Text(locked_ ? "已锁屏" : "访客模式", 160, 120, kCatMuted);
        return;
    }
    DrawTodoDualHeader(p);

    const auto now = UtcNow();
    const auto card_at = [&](int index) -> const Todo* {
        for (const auto& item : todos_) {
            if (item.carousel && (!item.expire_epoch || item.expire_epoch > now) && index-- == 0) return &item;
        }
        return nullptr;
    };
    const int count = CarouselCount();
    const auto* item = Card();
    if (item) {
        const int side = drag < 0 ? -1 : 1;
        const float fraction = std::min(1.f, std::abs(drag) / float(kCardW));
        const auto* incoming = neighbor >= 0 ? card_at(neighbor) : nullptr;
        const auto draw_card = [&](const Todo& todo, int cx, int alpha, bool reveal_text) {
            const int x0 = cx - kCardW / 2;
            const int y0 = 62;
            p.GlassPanel(x0, y0, kCardW, kCardH, 18, 0x242337, 0x1d1c2e, alpha, 46, true);
            if (reveal_text && std::abs(cx - 160) <= 52) {
                PaintRichCardContent(p, x0, y0, todo);
            }
        };

        if (count > 1) {
            const auto* previous = card_at((cards_index_ + count - 1) % count);
            const auto* next = card_at((cards_index_ + 1) % count);
            // Left & right wing peeking cards (`#171625`) with ONLY centered 14x14 category icon
            if (previous && (!incoming || side < 0)) {
                p.GlassPanel(36, 66, 30, 114, 16, 0x171625, 0x13121f, 236, 24, false);
                DrawCategoryBadge(p, 54, 94, 7, *previous);
            }
            if (next && (!incoming || side > 0)) {
                p.GlassPanel(254, 66, 30, 114, 16, 0x171625, 0x13121f, 236, 24, false);
                DrawCategoryBadge(p, 265, 94, 7, *next);
            }
            if (incoming) {
                draw_card(*incoming, 160 - side * kCardW + static_cast<int>(std::lround(drag)),
                          static_cast<int>(150 + 96 * fraction), fraction > 0.68f);
            }
        }
        draw_card(*item, 160 + static_cast<int>(std::lround(drag)),
                  static_cast<int>(246 - 76 * fraction), fraction < 0.32f);

        if (count > 1) {
            const int visible = std::min(5, count);
            const int position = visible * (fraction > 0.55f && neighbor >= 0 ? neighbor : cards_index_) / count;
            int py = 112;
            for (int i = 0; i < visible; ++i) {
                const int ph = (i == position) ? 10 : 3;
                p.Panel(268, py, 3, ph, 1, i == position ? 0xd4d0ec : 0x6c6888, 235);
                py += ph + 5;
            }
        }
    } else {
        p.Text(todos_.empty() ? "暂时没有待办" : "没有轮播待办", 160, 120, kCatMuted);
    }

    if (online_ || !todos_.empty()) {
        DrawViewAllButton(p);
    } else {
        p.GlassPanel(112, 194, 96, 28, 14, 0x27263a, 0x212032, 242, 36, false);
        p.Text("点此重试", 160, 208, kCyanLeft, FontId::Label);
    }
    if (action_failed_) {
        p.Text("同步失败，点此重试", 160, 189, 0xf5aabd, FontId::Small);
    } else if (!online_ && last_sync_epoch_) {
        const auto last_sync = LocalTime(last_sync_epoch_);
        char subtitle[40];
        std::snprintf(subtitle, sizeof(subtitle), "离线 · %02d:%02d 同步", last_sync.tm_hour, last_sync.tm_min);
        p.Text(subtitle, 160, 189, kCatMuted, FontId::Small);
    }
}

void BaizeWatchMode::PrepareCardsDragCache(int neighbor) {
    if (!buf_curr_ || !buf_next_) return;
    const bool need_slots = !cards_drag_cached_ ||
                            cards_cached_idx_ != cards_index_ ||
                            cards_cached_neighbor_ != neighbor;
    const bool need_bg = !cards_bg_valid_;
    if (!need_slots && !need_bg) return;

    if (need_slots) {
        swipe_curr_captured_ = false;
        dialog_cache_valid_ = false;
        dialog_bg_flushed_ = false;
        list_cache_valid_ = false;
        list_bg_flushed_ = false;

        constexpr size_t kCardPixels = static_cast<size_t>(kCardW) * kCardH; // 21,824
        constexpr size_t kCardRgbBytes = kCardPixels * sizeof(uint16_t);     // 43,648
        constexpr size_t kSlot1OffsetBytes = 65792;                          // 65,792 + 65,472 = 131,264 <= 153,600

        const auto now = UtcNow();
        const auto card_at = [&](int index) -> const Todo* {
            for (const auto& item : todos_) {
                if (item.carousel && (!item.expire_epoch || item.expire_epoch > now) && index-- == 0) return &item;
            }
            return nullptr;
        };

        auto bake_card_slot = [&](const Todo* todo, uint16_t* slot_rgb, uint8_t* slot_alpha) {
            if (!todo) return false;
            std::memset(slot_rgb, 0, kCardRgbBytes);
            std::memset(slot_alpha, 0, kCardPixels);
            Painter cp(slot_rgb, assets_, kCardW, kCardH, slot_alpha);
            cp.GlassPanel(0, 0, kCardW, kCardH, 18, 0x242337, 0x1d1c2e, 246, 46, true);
            PaintRichCardContent(cp, 0, 0, *todo);
            return true;
        };

        uint8_t* raw_curr = reinterpret_cast<uint8_t*>(buf_curr_);
        uint16_t* slot0_rgb   = reinterpret_cast<uint16_t*>(raw_curr);
        uint8_t*  slot0_alpha = raw_curr + kCardRgbBytes;
        uint16_t* slot1_rgb   = reinterpret_cast<uint16_t*>(raw_curr + kSlot1OffsetBytes);
        uint8_t*  slot1_alpha = raw_curr + kSlot1OffsetBytes + kCardRgbBytes;

        const Todo* curr_item = Card();
        const Todo* inc_item  = (neighbor >= 0) ? card_at(neighbor) : nullptr;
        bake_card_slot(curr_item, slot0_rgb, slot0_alpha);
        cards_has_incoming_ = bake_card_slot(inc_item, slot1_rgb, slot1_alpha);

        cards_drag_cached_ = true;
        cards_cached_idx_ = cards_index_;
        cards_cached_neighbor_ = neighbor;
    }

    if (need_bg) {
        wake_background_ready_ = false;
        swipe_next_valid_ = false;
        dialog_cache_valid_ = false;
        list_cache_valid_ = false;

        Painter bg(buf_next_, assets_);
        bg.Background(AssetId::todo);
        RenderTopOrb(bg, false);
        DrawTodoDualHeader(bg);
        if (online_ || !todos_.empty()) {
            DrawViewAllButton(bg);
        } else {
            bg.GlassPanel(112, 194, 96, 28, 14, 0x27263a, 0x212032, 242, 36, false);
            bg.Text("点此重试", 160, 208, kCyanLeft, FontId::Label);
        }
        if (action_failed_) {
            bg.Text("同步失败，点此重试", 160, 189, 0xf5aabd, FontId::Small);
        } else if (!online_ && last_sync_epoch_) {
            const auto last_sync = LocalTime(last_sync_epoch_);
            char subtitle[40];
            std::snprintf(subtitle, sizeof(subtitle), "离线 · %02d:%02d 同步", last_sync.tm_hour, last_sync.tm_min);
            bg.Text(subtitle, 160, 189, kCatMuted, FontId::Small);
        }
        bg.Mask();

        cards_bg_valid_ = true;
        cards_bg_flushed_ = false;
    }
}

void BaizeWatchMode::ComposeCardsDrag(float drag, int neighbor,
                                      lv_area_t* out_areas, int& out_count, int max_areas, bool& use_dirty) {
    out_count = 0;
    use_dirty = false;
    PrepareCardsDragCache(neighbor);
    if (!cards_drag_cached_ || !cards_bg_valid_ || !buf_curr_ || !buf_next_) {
        Painter painter(canvas_, assets_);
        DrawCards(painter, drag, neighbor);
        painter.Mask();
        canvas_corners_masked_ = true;
        return;
    }

    constexpr int kBandY0 = 58;
    constexpr int kBandY1 = 192;
    constexpr int kNumBands = 8;
    const auto* lut = GetCircleRowLut();

    const bool need_full_sync = !cards_bg_flushed_ || !canvas_corners_masked_;
    if (need_full_sync) {
        std::memcpy(canvas_, buf_next_, kWidth * kHeight * sizeof(uint16_t));
        canvas_corners_masked_ = true;
        cards_bg_flushed_ = true;
    }

    constexpr size_t kCardRgbBytes = static_cast<size_t>(kCardW) * kCardH * sizeof(uint16_t);
    constexpr size_t kSlot1OffsetBytes = 65792;
    const uint8_t*  raw_curr    = reinterpret_cast<const uint8_t*>(buf_curr_);
    const uint16_t* slot0_rgb   = reinterpret_cast<const uint16_t*>(raw_curr);
    const uint8_t*  slot0_alpha = raw_curr + kCardRgbBytes;
    const uint16_t* slot1_rgb   = reinterpret_cast<const uint16_t*>(raw_curr + kSlot1OffsetBytes);
    const uint8_t*  slot1_alpha = raw_curr + kSlot1OffsetBytes + kCardRgbBytes;

    const auto now = UtcNow();
    const auto card_at = [&](int index) -> const Todo* {
        for (const auto& item : todos_) {
            if (item.carousel && (!item.expire_epoch || item.expire_epoch > now) && index-- == 0) return &item;
        }
        return nullptr;
    };

    const int count = CarouselCount();
    const int side = drag < 0 ? -1 : 1;
    const float fraction = std::min(1.f, std::abs(drag) / float(kCardW));
    const int dx_i = static_cast<int>(std::lround(drag));
    const Todo* previous = (count > 1) ? card_at((cards_index_ + count - 1) % count) : nullptr;
    const Todo* next     = (count > 1) ? card_at((cards_index_ + 1) % count) : nullptr;
    const int visible = std::min(5, count);
    const int position = (count > 1) ? (visible * (fraction > 0.55f && neighbor >= 0 ? neighbor : cards_index_) / count) : 0;

    int16_t bx0[kNumBands], bx1[kNumBands], by0[kNumBands], by1[kNumBands];
    for (int i = 0; i < kNumBands; ++i) {
        bx0[i] = 32767;
        bx1[i] = -1;
        by0[i] = 32767;
        by1[i] = -1;
    }
    alignas(4) uint16_t line[kWidth];

    for (int y = kBandY0; y <= kBandY1; ++y) {
        const auto sp = lut[y];
        if (sp.x0 > sp.x1) continue;
        const int cx0 = sp.x0, cx1 = sp.x1;
        line[cx0 & ~1] = 0;
        line[cx1 | 1] = 0;
        std::memcpy(line + cx0, buf_next_ + y * kWidth + cx0,
                    static_cast<size_t>(cx1 - cx0 + 1) * sizeof(uint16_t));

        Painter lp(line, assets_, kWidth, 1);
        lp.SetClip(cx0, 0, cx1 + 1, 1);

        if (count > 1) {
            if (y >= 66 && y < 180) {
                if (previous && (!cards_has_incoming_ || side < 0)) {
                    lp.Panel(36, 66 - y, 30, 114, 16, 0x171625, 236);
                    if (y >= 86 && y <= 102) DrawCategoryBadge(lp, 54, 94 - y, 7, *previous);
                }
                if (next && (!cards_has_incoming_ || side > 0)) {
                    lp.Panel(254, 66 - y, 30, 114, 16, 0x171625, 236);
                    if (y >= 86 && y <= 102) DrawCategoryBadge(lp, 265, 94 - y, 7, *next);
                }
            }
            if (cards_has_incoming_) {
                lp.BlitRawSprite(slot1_rgb, slot1_alpha, kCardW, kCardH,
                                 {float(160 - side * kCardW + dx_i), float(124 - y)},
                                 1.0f, 1.0f);
            }
        }
        lp.BlitRawSprite(slot0_rgb, slot0_alpha, kCardW, kCardH,
                         {float(160 + dx_i), float(124 - y)},
                         1.0f, 1.0f);

        if (count > 1 && y >= 110 && y <= 165) {
            int py = 112;
            for (int i = 0; i < visible; ++i) {
                const int ph = (i == position) ? 10 : 3;
                if (y >= py && y < py + ph) {
                    lp.Panel(268, py - y, 3, ph, 1, i == position ? 0xd4d0ec : 0x6c6888, 235);
                }
                py += ph + 5;
            }
        }

        if (need_full_sync) {
            std::memcpy(canvas_ + y * kWidth + cx0, line + cx0,
                        static_cast<size_t>(cx1 - cx0 + 1) * sizeof(uint16_t));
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
                const int b = (y - kBandY0) / 17;
                const int16_t rx0 = static_cast<int16_t>(std::max(cx0, w0 * 2));
                const int16_t rx1 = static_cast<int16_t>(std::min(cx1, w1 * 2 + 1));
                if (rx0 < bx0[b]) bx0[b] = rx0;
                if (rx1 > bx1[b]) bx1[b] = rx1;
                if (y < by0[b]) by0[b] = static_cast<int16_t>(y);
                if (y > by1[b]) by1[b] = static_cast<int16_t>(y);
            }
        }
    }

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

void BaizeWatchMode::DrawTodo(Painter& p, Page page, bool interactive) {
    if (page == Page::Cards) { DrawCards(p); return; }
    p.Background(AssetId::todo);
    RenderTopOrb(p, false);
    if (interactive) list_hits_.clear();
    // Clean centered title ONLY (ZERO `<` back arrow!)
    const auto title = [&p](std::string_view text) { p.Text(text, 160, 48, kWhite); };

    if (guest_ || locked_) {
        title("全局待办");
        p.Text(locked_ ? "已锁屏" : "访客模式", 160, 120, kCatMuted);
        return;
    }
    const int overscroll = (interactive && swipe_.target.kind == SwipeKind::Scroll)
        ? static_cast<int>(std::lround(swipe_.offset)) : 0;

    if (page == Page::List) {
        title("全部待办");
        const auto local = LocalTime();
        char today[12];
        std::strftime(today, sizeof(today), "%Y-%m-%d", &local);
        const auto now = UtcNow();
        const auto visible = [now](const Todo& item) { return !item.expire_epoch || item.expire_epoch > now; };
        int today_count = 0, later_count = 0;
        for (const auto& item : todos_) {
            if (!visible(item)) continue;
            if (item.trigger_date > today) ++later_count;
            else ++today_count;
        }

        constexpr int kListTop = 60;
        constexpr int kListBot = 224;
        constexpr int kFirstY  = 68;
        constexpr int kSecH    = 20;
        constexpr int kItemH   = 62; // 56px dark card + 6px gap
        const int end = kFirstY + (today_count > 0 ? kSecH : 0) + (later_count > 0 ? kSecH + 4 : 0) +
                        kItemH * (today_count + later_count);
        const int limit = std::max(0, end - 210);
        const int scroll = std::min(list_scroll_, limit) + overscroll;
        if (interactive) {
            list_max_ = limit;
            list_scroll_ = std::min(list_scroll_, limit);
        }
        if (end == kFirstY) {
            p.Text("暂时没有待办", 160, 122, kCatMuted);
            return;
        }

        p.CutRows(kListTop, kListBot);
        int offset = kFirstY;
        for (const bool later : {false, true}) {
            bool group_shown = false;
            for (const auto& item : todos_) {
                if ((item.trigger_date > today) != later || !visible(item)) continue;
                if (!group_shown) {
                    if (later && today_count > 0) offset += 4;
                    const int sy = offset - scroll;
                    if (sy >= 50 && sy <= 228) {
                        p.Text(later ? "以后" : "今天", 82, sy + 8, kSectionGrey, FontId::Small, false);
                    }
                    offset += kSecH;
                    group_shown = true;
                }
                const int card_top = offset - scroll;
                const int card_cy = card_top + 28;
                if (card_top >= 4 && card_top <= 226) {
                    // 180x56 deep charcoal-purple dark card (`#1B1A28`, r=14, 1px top sheen, ZERO white border!)
                    p.GlassPanel(70, card_top, 180, 56, 14, 0x1d1c2b, 0x191825, 246, 36, false);
                    const uint32_t dot_c = ListDotColor(item);
                    p.Disc(82, card_cy, 5, dot_c, 52);
                    p.Disc(82, card_cy, 3, dot_c, 255);

                    // Strictly left-aligned 3-tier typography
                    std::string meta = item.trigger_clock.empty()
                        ? item.category
                        : (item.trigger_clock + " · " + item.category);
                    if (!item.trigger_clock.empty() && item.trigger_epoch > 0 && item.trigger_epoch <= now) {
                        meta += " · 待处理";
                    }
                    const auto r1 = Painter::Wrap(meta, 146, FontId::Small);
                    if (!r1.empty()) p.Text(r1.front(), 95, card_top + 13, kListMeta, FontId::Small, false);

                    const FontId r2_font = (Painter::TextWidth(item.title, FontId::Body) <= 148) ? FontId::Body : FontId::Label;
                    const auto r2 = Painter::Wrap(item.title, 148, r2_font);
                    if (!r2.empty()) p.Text(r2.front(), 95, card_top + 29, kWhite, r2_font, false);

                    const auto r3 = Painter::Wrap(SourceDescription(item), 146, FontId::Small);
                    if (!r3.empty()) p.Text(r3.front(), 95, card_top + 45, kListSource, FontId::Small, false);

                    if (interactive && card_cy >= kListTop && card_cy <= kListBot) {
                        list_hits_.emplace_back(card_cy, item.id);
                    }
                }
                offset += kItemH;
            }
        }
        // Soft top & bottom obsidian scroll-edge vignette fade
        for (int vy = kListTop; vy < kListTop + 8; ++vy) {
            const int va = (kListTop + 8 - vy) * 20;
            p.Panel(42, vy, 236, 1, 0, 0x05060d, va);
        }
        for (int vy = 206; vy < kListBot; ++vy) {
            const int va = std::min(235, ((vy - 205) * 235) / 18);
            p.Panel(42, vy, 236, 1, 0, 0x04050b, va);
        }
        p.CutRows(0, kHeight);

        // Thin curved right-arc scrollbar (`watch_refs_v2/图3.jpeg`)
        p.ArcBar(kCenter, 110.5f, 2.2f, -22.0f, 26.0f, 0x2e2d42, 200);
        const float span_deg = 48.0f;
        const float thumb_deg = (limit > 0) ? std::max(12.0f, span_deg * (150.0f / float(150 + limit))) : span_deg;
        const float frac = (limit > 0) ? std::clamp(float(list_scroll_) / float(limit), 0.0f, 1.0f) : 0.0f;
        const float t0 = -22.0f + (span_deg - thumb_deg) * frac;
        p.ArcBar(kCenter, 110.5f, 2.4f, t0, t0 + thumb_deg, 0x8a87ac, 235);
        return;
    }

    const auto* item = Find(page == Page::Reminder ? due_id_ : detail_id_);
    if (!item) {
        if (page == Page::Detail) DrawWatchBackChevron(p, 88, 46);
        return;
    }
    if (page == Page::Reminder) {
        title("到点提醒");
        p.GlassPanel(72, 62, kCardW, kCardH, 18, 0x242337, 0x1d1c2e, 246, 46, true);
        Paragraph(p, item->title, 90, 2, 152, kWhite, FontId::Title, 22);
        p.Text(item->trigger_clock, 160, 140, 0xffeaae, FontId::Time);
        p.Text("×", 160, 173, kCatMuted, FontId::Title);
    } else {
        DrawWatchBackChevron(p, 88, 46);
        title(FitToPixelWidth(item->category, 108, FontId::Body));
        const std::string text = item->title +
                                 (item->title != item->summary && !item->summary.empty() ? "\n" + item->summary : "") +
                                 (item->detail.empty() ? "" : "\n" + item->detail);
        const auto lines = Painter::Wrap(text, 148, FontId::Body);
        const int limit = std::max(0, int(lines.size()) * 22 - 110);
        const int scroll = std::min(detail_scroll_, limit);
        if (interactive) {
            detail_max_ = limit;
            detail_scroll_ = scroll;
        }
        p.CutRows(64, 177);
        for (size_t i = 0; i < lines.size(); ++i) {
            const int y = 78 + int(i) * 22 - scroll - overscroll;
            if (y >= 55 && y <= 188) p.Text(lines[i], 160, y, kWhite);
        }
        p.CutRows(0, kHeight);
        if (!item->trigger_clock.empty()) p.Text(item->trigger_clock, 160, 183, kCyanLeft, FontId::Label);
    }
    if (item->actions) {
        p.GlassPanel(95, 193, 130, 26, 13, 0x28263d, 0x211f33, 242, 38, false);
        if (pending_request_.empty()) {
            if (item->actions & 1) p.Text("确认", 119, 206, kWhite, FontId::Label);
            if (item->actions & 2) p.Text("稍后", 160, 206, kCyanLeft, FontId::Label);
            if ((item->actions & 4) && page == Page::Detail) p.Text("取消", 201, 206, 0xf48fb1, FontId::Label);
        } else {
            p.Text("正在同步", 160, 206, kCatMuted, FontId::Label);
        }
        if (action_failed_) p.Text("稍后重试", 160, 184, 0xf48fb1, FontId::Small);
    }
}

void BaizeWatchMode::MakeAction(const Todo& item, const char* action) {
    if (guest_ || locked_ || !pending_request_.empty() || item.source != "reminder") return;
    request_.clear();
    auto* json = cJSON_CreateObject();
    if (!json) return;
    const auto tag = std::to_string(++request_seq_);
    cJSON_AddStringToObject(json, "type", "baize.watch_todo_action");
    cJSON_AddStringToObject(json, "request_id", tag.c_str());
    cJSON_AddStringToObject(json, "reminder_id", item.source_id.c_str());
    cJSON_AddStringToObject(json, "action", action);
    cJSON_AddStringToObject(json, "expected_trigger_time", item.trigger_time.c_str());
    cJSON_AddNumberToObject(json, "minutes", 10);
    char* encoded = cJSON_PrintUnformatted(json);
    cJSON_Delete(json);
    if (!encoded) return;
    request_ = encoded;
    cJSON_free(encoded);
    pending_request_ = tag;
    pending_reminder_ = item.source_id;
    action_failed_ = false;
    action_started_ = last_tick_;
    dirty_ = true;
}

BaizeWatchMode::GestureResult BaizeWatchMode::Gesture(int x, int y, int dx, int dy, int max_dist, int ms) {
    using Result = GestureResult;
    std::lock_guard<std::mutex> lock(mutex_);
    if (!Active()) return Result::None;
    auto& iv = WatchInterventionManager::Get();
    if (iv.HasOverlay() && (iv.GetState() != IvState::IDLE_WATCHFACE || page_ == Page::Face)) {
        const bool consumed = iv.OnTouchRelease(
            x - dx, y - dy, x, y, dx, dy, max_dist, ms, esp_timer_get_time() / 1000);
        InvalidateDialCaches();
        dirty_ = true;
        if (consumed) return Result::None;
    }
    const bool horizontal = std::abs(dx) >= 35 && std::abs(dx) * 10 > std::abs(dy) * 14;
    const bool vertical = std::abs(dy) >= 15 && std::abs(dy) > std::abs(dx);
    const bool tap = max_dist <= kTapSlop && ms < kTapLimitMs;

    if (page_ == Page::Wake) {
        const bool cancel_swipe = (horizontal && dx > 0 && x - dx < 78) || (vertical && dy > 28);
        const bool cancel_tap = tap && ((x >= 52 && x <= 124 && y >= 14 && y <= 54) ||
                                        (y >= 194 && y <= 228 && std::abs(x - 160) <= 52));
        if (!cancel_swipe && !cancel_tap) return Result::None;
        CancelVoiceLocked();
        return Result::StopListening;
    }
    // Top-left '<' back chevron hit-boxes (evaluated BEFORE outer corner desktop hotspot)
    if (page_ == Page::Dialogue && tap && x >= 52 && x <= 124 && y >= 14 && y <= 54) {
        return LeaveDialogueToOriginLocked();
    }
    if (page_ == Page::Detail && tap && x >= 52 && x <= 116 && y >= 18 && y <= 63) {
        FocusCarouselCard(detail_id_);
        ChangePage(Page::Cards);
        return Result::None;
    }
    if (tap && x < 52 && y < 33) return Result::Desktop;

    if (page_ == Page::Face) {
        const auto target = HitFace(x, y);
        const bool center = Near(x, y, kCenter, kRadius - 4);
        if (vertical && dy < 0) {
            StartPageMotion({SwipeKind::Page, -1, Page::Cards}, Axis::Vertical, 190);
        } else if (vertical && dy > 0) {
            StartPageMotion({SwipeKind::Exit, 1}, Axis::Vertical, 200);
        } else if (horizontal) {
            const int dir = dx < 0 ? -1 : 1;
            const int next_idx = static_cast<int>(face_) - dir;
            if (next_idx >= 0 && next_idx < kFaceCount) {
                SwipeTarget st{SwipeKind::Face, dir, Page::Face, static_cast<Face>(next_idx), 0};
                StartPageMotion(st, Axis::Horizontal, 190);
            }
        } else if (ms >= 650 && max_dist <= kTapSlop && target == FaceTarget::None && center) {
            ChangeFace(static_cast<Face>((static_cast<int>(face_) + 1) % kFaceCount));
            return Result::FaceChanged;
        } else if (tap && !asleep_) {
            TapFace(target);
        }
        return Result::None;
    }

    if (page_ == Page::Dialogue) {
        if (horizontal && dx > 0 && x - dx < 78) return LeaveDialogueToOriginLocked();
        else if (vertical) ScrollBy(Scroll::Dialogue, dy);
        else if (tap && y >= 192 && y <= 226 && std::abs(x - 160) <= 72) {
            if (phase_ != Phase::Listening) return Result::Speak;
            CancelVoiceLocked();
            return Result::StopListening;
        }
        return Result::None;
    }

    if (horizontal && dx > 0 && page_ != Page::Cards) {
        Back();
        return Result::None;
    }

    if (page_ == Page::Cards) {
        if (vertical && dy < 0) {
            StartPageMotion({SwipeKind::Page, -1, Page::List}, Axis::Vertical, 188);
        } else if (vertical && dy > 0) {
            ChangePage(Page::Face);
        } else if (horizontal && CarouselCount() > 1) {
            const int size = CarouselCount();
            cards_index_ = (cards_index_ + (dx < 0 ? 1 : size - 1)) % size;
            cards_drag_cached_ = false;
            dirty_ = true;
        } else if (tap && y >= 178 && y < 194 && std::abs(x - 160) < 80 && (action_failed_ || !online_)) {
            return Result::Refresh;
        } else if (tap && y >= 193 && y <= 227 && std::abs(x - 160) < 66) {
            if (!online_ && todos_.empty()) return Result::Refresh;
            StartPageMotion({SwipeKind::Page, -1, Page::List}, Axis::Vertical, 188);
        } else if (tap && y >= 62 && y <= 186 && std::abs(x - 160) < 86) {
            if (const auto* item = Card()) OpenDetail(*item, Page::Cards);
        }
    } else if (page_ == Page::List) {
        if (vertical) {
            if (dy > 0 && list_scroll_ <= 0) Back();
            else ScrollBy(Scroll::List, dy);
        } else if (tap && std::abs(x - 160) < 90) {
            for (const auto& hit : list_hits_) {
                if (std::abs(y - hit.first) <= 28) {
                    if (const auto* item = Find(hit.second)) OpenDetail(*item, Page::List);
                    break;
                }
            }
        }
    } else if (page_ == Page::Detail && vertical) {
        ScrollBy(Scroll::Detail, dy);
    } else if (page_ == Page::Reminder && vertical && dy > 0) {
        Back();
    } else if (page_ == Page::Reminder && tap && y >= 162 && y < 190 && std::abs(x - 160) < 24) {
        Back();
    } else if (tap && y >= 192 && y <= 222 && std::abs(x - 160) < 68) {
        const auto* item = Find(page_ == Page::Reminder ? due_id_ : detail_id_);
        if (item) {
            const char* action = x < 140 && (item->actions & 1) ? "ack" :
                                 x >= 140 && x < 179 && (item->actions & 2) ? "snooze" :
                                 x >= 179 && page_ == Page::Detail && (item->actions & 4) ? "cancel" : nullptr;
            if (action) {
                MakeAction(*item, action);
                if (!request_.empty()) return Result::Action;
            }
        }
    }
    return Result::None;
}

void BaizeWatchMode::ScrollBy(Scroll screen, int dy) {
    if (screen == Scroll::List) list_scroll_ = std::clamp(list_scroll_ - dy, 0, list_max_);
    else if (screen == Scroll::Detail) detail_scroll_ = std::clamp(detail_scroll_ - dy, 0, detail_max_);
    else {
        dialogue_scroll_ = std::clamp(dialogue_scroll_ - dy, 0, dialogue_max_);
        follow_tail_ = dialogue_scroll_ >= dialogue_max_;
    }
    dirty_ = true;
}

bool BaizeWatchMode::ComposeListFastScroll(bool interactive, lv_area_t* out_area, bool& full_circle) {
    full_circle = false;
    if (!buf_curr_ || !buf_next_ || guest_ || locked_) return false;

    constexpr int kListTop   = 60;
    constexpr int kListBot   = 216;
    constexpr int kStripLeft = 68;
    constexpr int kStripW    = 184; // 4-byte aligned, covers 180px dark cards [70..250]!
    constexpr int kStripH    = 276; // 184 * 276 * 3 = 152,352 B <= 153,600 B (buf_next_)
    constexpr int kFirstY    = 68;
    constexpr int kSecH      = 20;
    constexpr int kItemH     = 62;
    constexpr size_t kStripPixels = static_cast<size_t>(kStripW) * kStripH;

    uint16_t* strip_rgb   = buf_next_;
    uint8_t*  strip_alpha = reinterpret_cast<uint8_t*>(buf_next_ + kStripPixels);

    const auto local = LocalTime();
    char today[12];
    std::strftime(today, sizeof(today), "%Y-%m-%d", &local);
    const auto now = UtcNow();
    const auto visible = [now](const Todo& item) { return !item.expire_epoch || item.expire_epoch > now; };

    int today_count = 0, later_count = 0;
    for (const auto& item : todos_) {
        if (!visible(item)) continue;
        if (item.trigger_date > today) ++later_count;
        else ++today_count;
    }
    const size_t vis_total = static_cast<size_t>(today_count + later_count);
    const int end = kFirstY + (today_count > 0 ? kSecH : 0) + (later_count > 0 ? kSecH + 4 : 0) +
                    kItemH * int(vis_total);
    const int limit = std::max(0, end - 210);
    const int overscroll = (interactive && swipe_.target.kind == SwipeKind::Scroll)
        ? static_cast<int>(std::lround(swipe_.offset)) : 0;
    const int clamped_scroll = std::min(list_scroll_, limit);
    const int scroll = clamped_scroll + overscroll;

    if (interactive) {
        list_max_ = limit;
        list_scroll_ = clamped_scroll;
        list_hits_.clear();
        int offset = kFirstY;
        for (const bool later : {false, true}) {
            bool group_shown = false;
            for (const auto& item : todos_) {
                if ((item.trigger_date > today) != later || !visible(item)) continue;
                if (!group_shown) {
                    if (later && today_count > 0) offset += 4;
                    offset += kSecH;
                    group_shown = true;
                }
                const int cy = (offset - scroll) + 28;
                if (cy >= kListTop && cy <= kListBot) list_hits_.emplace_back(cy, item.id);
                offset += kItemH;
            }
        }
    }

    const bool content_changed = !list_cache_valid_ ||
                                 list_cached_rev_ != revision_ ||
                                 list_cached_count_ != vis_total ||
                                 list_total_end_ != end;

    const int doc_end = std::max(0, end - kListTop + 24);
    const int vis_d0 = std::clamp(scroll, 0, doc_end);
    const int vis_d1 = std::clamp(scroll + (kListBot - kListTop), 0, doc_end);
    const bool strip_miss = (vis_d0 < vis_d1) &&
                            (vis_d0 < list_strip_y0_ || vis_d1 > list_strip_y0_ + kStripH);

    if (content_changed || strip_miss) {
        wake_background_ready_ = false;
        swipe_curr_captured_ = false;
        swipe_next_valid_ = false;
        cards_bg_valid_ = false;
        cards_drag_cached_ = false;
        cards_bg_flushed_ = false;
        dialog_cache_valid_ = false;
        dialog_bg_flushed_ = false;

        if (content_changed) {
            Painter bg(buf_curr_, assets_);
            bg.Background(AssetId::todo);
            RenderTopOrb(bg, false);
            bg.Text("全部待办", 160, 48, kWhite);
            if (end == kFirstY) bg.Text("暂时没有待办", 160, 122, kCatMuted);
            bg.Mask();

            list_cached_rev_ = revision_;
            list_cached_count_ = vis_total;
            list_total_end_ = end;
            list_cache_valid_ = true;
            list_bg_flushed_ = false;
        }

        list_strip_y0_ = std::max(0, scroll - 56);
        std::memset(strip_rgb, 0, kStripPixels * sizeof(uint16_t));
        std::memset(strip_alpha, 0, kStripPixels);
        Painter sp(strip_rgb, assets_, kStripW, kStripH, strip_alpha);

        int offset = kFirstY;
        for (const bool later : {false, true}) {
            bool group_shown = false;
            for (const auto& item : todos_) {
                if ((item.trigger_date > today) != later || !visible(item)) continue;
                if (!group_shown) {
                    if (later && today_count > 0) offset += 4;
                    const int sy = (offset - kListTop) - list_strip_y0_;
                    if (sy >= -16 && sy < kStripH + 16) {
                        sp.Text(later ? "以后" : "今天", 82 - kStripLeft, sy + 8, kSectionGrey, FontId::Small, false);
                    }
                    offset += kSecH;
                    group_shown = true;
                }
                const int sy_top = (offset - kListTop) - list_strip_y0_;
                if (sy_top >= -56 && sy_top < kStripH + 8) {
                    sp.GlassPanel(70 - kStripLeft, sy_top, 180, 56, 14, 0x1d1c2b, 0x191825, 246, 36, false);
                    const uint32_t dot_c = ListDotColor(item);
                    sp.Disc(82 - kStripLeft, sy_top + 28, 5, dot_c, 52);
                    sp.Disc(82 - kStripLeft, sy_top + 28, 3, dot_c, 255);

                    std::string meta = item.trigger_clock.empty()
                        ? item.category
                        : (item.trigger_clock + " · " + item.category);
                    if (!item.trigger_clock.empty() && item.trigger_epoch > 0 && item.trigger_epoch <= now) {
                        meta += " · 待处理";
                    }
                    const std::string r1 = FitToPixelWidth(meta, 146, FontId::Small);
                    if (!r1.empty()) sp.Text(r1, 95 - kStripLeft, sy_top + 13, kListMeta, FontId::Small, false);

                    const FontId r2_font = (Painter::TextWidth(item.title, FontId::Body) <= 148) ? FontId::Body : FontId::Label;
                    const std::string r2 = FitToPixelWidth(item.title, 148, r2_font);
                    if (!r2.empty()) sp.Text(r2, 95 - kStripLeft, sy_top + 29, kWhite, r2_font, false);

                    const std::string r3_raw = (!item.summary.empty() && item.summary != item.title)
                        ? item.summary
                        : std::string(SourceDescription(item));
                    const std::string r3 = FitToPixelWidth(r3_raw, 146, FontId::Small, true);
                    if (!r3.empty()) sp.Text(r3, 95 - kStripLeft, sy_top + 45, kListSource, FontId::Small, false);
                }
                offset += kItemH;
            }
        }
    }

    if (!list_bg_flushed_) {
        std::memcpy(canvas_, buf_curr_, kWidth * kHeight * sizeof(uint16_t));
        canvas_corners_masked_ = true;
        list_bg_flushed_ = true;
        full_circle = true;
    } else {
        EnsureCanvasCornersMasked();
        for (int y = kListTop; y < kListBot; ++y) {
            std::memcpy(canvas_ + y * kWidth + kStripLeft,
                        buf_curr_ + y * kWidth + 42,
                        0); // restore from buf_curr_ below across [kStripLeft..272]
        }
        for (int y = kListTop; y < kListBot; ++y) {
            std::memcpy(canvas_ + y * kWidth + kStripLeft,
                        buf_curr_ + y * kWidth + kStripLeft,
                        (276 - kStripLeft) * sizeof(uint16_t));
        }
        full_circle = false;
    }

    const auto* lut = GetCircleRowLut();
    for (int y = kListTop; y < kListBot; ++y) {
        const int sy = (y - kListTop) + scroll - list_strip_y0_;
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

    // Soft scroll-edge vignette + curved right-arc scrollbar
    Painter ov(canvas_, assets_);
    for (int vy = 204; vy < kListBot; ++vy) {
        const auto sp = lut[vy];
        if (sp.x0 <= sp.x1) {
            const int va = std::min(225, ((vy - 203) * 225) / 13);
            ov.Panel(sp.x0, vy, sp.x1 - sp.x0 + 1, 1, 0, 0x04050b, va);
        }
    }
    ov.ArcBar(kCenter, 110.5f, 2.2f, -22.0f, 26.0f, 0x2e2d42, 200);
    const float span_deg = 48.0f;
    const float thumb_deg = (limit > 0) ? std::max(12.0f, span_deg * (150.0f / float(150 + limit))) : span_deg;
    const float frac = (limit > 0) ? std::clamp(float(list_scroll_) / float(limit), 0.0f, 1.0f) : 0.0f;
    const float t0 = -22.0f + (span_deg - thumb_deg) * frac;
    ov.ArcBar(kCenter, 110.5f, 2.4f, t0, t0 + thumb_deg, 0x8a87ac, 235);
    ov.Mask();

    if (out_area) {
        *out_area = {kStripLeft, kListTop, 275, kListBot - 1};
    }
    return true;
}
}  // namespace baize_watch
