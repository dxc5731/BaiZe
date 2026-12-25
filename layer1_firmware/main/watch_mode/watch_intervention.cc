#include "watch_intervention.h"
#include "settings.h"
#include "system_info.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <lwip/inet.h>
#include <lwip/netdb.h>
#include <lwip/sockets.h>
#include <fcntl.h>
#include <errno.h>

namespace baize_watch {
namespace {

constexpr char kTag[] = "BaizeIv";
constexpr int64_t kRealFeedbackWaitMs = 9000;
constexpr size_t kSeenIdCap = 24;

// Slide-14 exact sRGB palette (README Section 2.3)
constexpr uint32_t kBgHighlightRgb = 0x17312F;  // radial top highlight
constexpr uint32_t kBgBodyRgb      = 0x071314;  // radial main body (65%)
constexpr uint32_t kInnerRimRgb    = 0x102B28;  // inner dark ring inside accent ring
constexpr uint32_t kJogMintRgb     = 0x84EAD1;  // jogging standby ring & vitals
constexpr uint32_t kAmberAccentRgb = 0xFFD08B;  // mapped from #D9822B (meeting, sweet, breath)
constexpr uint32_t kMintAccentRgb  = 0x89EDD0;  // mapped from #4A7C59 (game) & breathing done
constexpr uint32_t kCriticalRgb    = 0xFF6B57;  // safety critical alert priority
constexpr uint32_t kWhiteRgb       = 0xFFFFFF;  // title, primary text, secondary button text
constexpr uint32_t kPrimaryBtnText = 0x102120;  // dark charcoal-teal text on bright primary pill
constexpr uint32_t kSecBtnBgRgb    = 0x2B393A;  // flat dark gray-green secondary pill
constexpr uint32_t kStandbySubRgb  = 0xE2F6EE;  // standby bottom status & confirmed subtitle

constexpr int8_t kBayer4x4[4][4] = {
    {-15,   1, -11,   5},
    {  9,  -7,  13,  -3},
    { -9,   7, -13,   3},
    { 15,  -1,  11,  -5},
};

extern const uint8_t glyph_start[] asm("_binary_baize_watch_glyphs_bin_start");

inline uint16_t Pack565(uint32_t rgb) {
    return static_cast<uint16_t>(((rgb >> 8) & 0xF800u) | ((rgb >> 5) & 0x07E0u) | ((rgb >> 3) & 0x001Fu));
}

bool HasWatchGlyphExact(uint32_t codepoint, FontId id) {
    const auto& font = kWatchFonts[static_cast<unsigned>(id)];
    unsigned first = 0, last = font.count;
    while (first < last) {
        const unsigned mid = first + (last - first) / 2;
        const auto* index = glyph_start + font.offset + mid * 6;
        const unsigned key = index[0] | (unsigned(index[1]) << 8);
        if (key == codepoint) return true;
        if (key < codepoint) first = mid + 1;
        else last = mid;
    }
    return false;
}

bool HasIvGlyphOrFallback(uint32_t codepoint, IvFontId id) {
    const auto& font = kIvFonts[static_cast<unsigned>(id)];
    unsigned first = 0, last = font.count;
    while (first < last) {
        const unsigned mid = first + (last - first) / 2;
        const auto* index = glyph_start + font.offset + mid * 6;
        const unsigned key = index[0] | (unsigned(index[1]) << 8);
        if (key == codepoint) return true;
        if (key < codepoint) first = mid + 1;
        else last = mid;
    }
    switch (id) {
        case IvFontId::Title19:
        case IvFontId::Vitals17:
            return HasWatchGlyphExact(codepoint, FontId::Title) || HasWatchGlyphExact(codepoint, FontId::Body);
        case IvFontId::Body14:
            return HasWatchGlyphExact(codepoint, FontId::Label) || HasWatchGlyphExact(codepoint, FontId::Body);
        case IvFontId::Semi13:
        case IvFontId::Status12:
            return HasWatchGlyphExact(codepoint, FontId::Small) || HasWatchGlyphExact(codepoint, FontId::Body);
        case IvFontId::Bpm31:
        case IvFontId::Hero46:
            return HasWatchGlyphExact(codepoint, FontId::Time) || HasWatchGlyphExact(codepoint, FontId::Body);
    }
    return false;
}

bool DecodeNextUtf8(std::string_view text, size_t& pos, uint32_t& out_cp) {
    if (pos >= text.size()) return false;
    const uint8_t b0 = static_cast<uint8_t>(text[pos]);
    if (b0 < 0x80) {
        ++pos;
        out_cp = b0;
        return true;
    }
    const int extra = (b0 >= 0xF0) ? 3 : (b0 >= 0xE0) ? 2 : (b0 >= 0xC2) ? 1 : 0;
    if (!extra || b0 > 0xF4 || pos + 1 + extra > text.size()) return false;
    const uint32_t min_cp = (extra == 3) ? 0x10000u : (extra == 2) ? 0x800u : 0x80u;
    uint32_t cp = b0 & (0x7Fu >> (extra + 1));
    for (int i = 1; i <= extra; ++i) {
        const uint8_t bx = static_cast<uint8_t>(text[pos + i]);
        if ((bx & 0xC0u) != 0x80u) return false;
        cp = (cp << 6) | (bx & 0x3Fu);
    }
    if (cp < min_cp || cp > 0x10FFFFu || (cp >= 0xD800u && cp <= 0xDFFFu)) return false;
    pos += 1 + extra;
    out_cp = cp;
    return true;
}

// Strict UTF-8 codepoint-by-codepoint decoding & capping (never truncates mid-byte; rejects invalid UTF-8)
bool ExtractCleanUtf8(std::string_view src, size_t max_codepoints, std::string& out) {
    out.clear();
    out.reserve(src.size());
    size_t pos = 0;
    size_t count = 0;
    while (pos < src.size()) {
        const size_t start = pos;
        uint32_t cp = 0;
        if (!DecodeNextUtf8(src, pos, cp)) {
            return false;
        }
        if (cp == '\r') continue;
        if (count < max_codepoints) {
            out.append(src.data() + start, pos - start);
            ++count;
        }
    }
    return true;
}

bool EqualsIgnoreCaseAscii(std::string_view a, std::string_view b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i) {
        if (std::tolower(static_cast<unsigned char>(a[i])) !=
            std::tolower(static_cast<unsigned char>(b[i]))) {
            return false;
        }
    }
    return true;
}

uint32_t ParseHexColor(std::string_view hex, uint32_t fallback) {
    if (hex.size() == 7 && hex[0] == '#') {
        char buf[8]{};
        std::memcpy(buf, hex.data() + 1, 6);
        char* endp = nullptr;
        unsigned long val = std::strtoul(buf, &endp, 16);
        if (endp == buf + 6) return static_cast<uint32_t>(val & 0xFFFFFFu);
    }
    return fallback;
}

// README Section 2.3 dark-screen perceptual color mapping
uint32_t MapSlide14AccentColor(std::string_view star_color_hex, std::string_view priority) {
    if (priority == "critical" || priority == "safety") {
        return kCriticalRgb;
    }
    if (EqualsIgnoreCaseAscii(star_color_hex, "#D9822B")) {
        return kAmberAccentRgb;  // #FFD08B
    }
    if (EqualsIgnoreCaseAscii(star_color_hex, "#4A7C59")) {
        return kMintAccentRgb;   // #89EDD0
    }
    const uint32_t raw = ParseHexColor(star_color_hex, 0xD9822Bu);
    if (raw == 0xD9822Bu) return kAmberAccentRgb;
    if (raw == 0x4A7C59u) return kMintAccentRgb;
    // Brighten custom star colors for dark circular screen readability
    const int r = std::clamp<int>(std::lround(((raw >> 16) & 0xFF) * 0.62f + 255.0f * 0.38f), 0, 255);
    const int g = std::clamp<int>(std::lround(((raw >> 8) & 0xFF) * 0.62f + 255.0f * 0.38f), 0, 255);
    const int b = std::clamp<int>(std::lround((raw & 0xFF) * 0.62f + 255.0f * 0.38f), 0, 255);
    return (static_cast<uint32_t>(r) << 16) | (static_cast<uint32_t>(g) << 8) | static_cast<uint32_t>(b);
}

uint32_t LerpRgb888(uint32_t c0, uint32_t c1, float t) {
    const float u = std::clamp(t, 0.0f, 1.0f);
    const int r = static_cast<int>(std::lround(((c0 >> 16) & 0xFF) * (1.0f - u) + ((c1 >> 16) & 0xFF) * u));
    const int g = static_cast<int>(std::lround(((c0 >> 8) & 0xFF) * (1.0f - u) + ((c1 >> 8) & 0xFF) * u));
    const int b = static_cast<int>(std::lround((c0 & 0xFF) * (1.0f - u) + (c1 & 0xFF) * u));
    return (static_cast<uint32_t>(r) << 16) | (static_cast<uint32_t>(g) << 8) | static_cast<uint32_t>(b);
}

std::string Last8Id(std::string_view id) {
    if (id.size() <= 8) return std::string(id);
    return std::string(id.substr(id.size() - 8));
}

std::string RedactSecret(std::string_view secret) {
    if (secret.empty()) return "<empty>";
    char buf[32];
    std::snprintf(buf, sizeof(buf), "<redacted:len=%u>", static_cast<unsigned>(secret.size()));
    return buf;
}

void EmitCameraSerial(const char* line) {
    if (!line || !line[0]) return;
    std::printf("%s\n", line);
    std::fflush(stdout);
}

bool IsWifiStaIpReady() {
    esp_netif_t* netif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    if (!netif) return false;
    esp_netif_ip_info_t ip{};
    if (esp_netif_get_ip_info(netif, &ip) != ESP_OK) return false;
    return ip.ip.addr != 0;
}

std::string JsonEscape(std::string_view s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char ch : s) {
        const unsigned char c = static_cast<unsigned char>(ch);
        if (c == '"' || c == '\\') { out.push_back('\\'); out.push_back(ch); }
        else if (c == '\n') { out += "\\n"; }
        else if (c >= 0x20) { out.push_back(ch); }
    }
    return out;
}

// Parse HTTP Date header e.g. "Date: Sat, 19 Dec 2026 12:59:10 GMT" -> UTC epoch seconds
int64_t ParseHttpDateHeaderUtc(std::string_view raw_headers) {
    size_t pos = 0;
    while (pos < raw_headers.size()) {
        size_t eol = raw_headers.find("\r\n", pos);
        if (eol == std::string_view::npos) eol = raw_headers.size();
        std::string_view line = raw_headers.substr(pos, eol - pos);
        pos = eol + 2;
        if (line.size() >= 29 && EqualsIgnoreCaseAscii(line.substr(0, 5), "date:")) {
            std::string_view v = line.substr(5);
            while (!v.empty() && v.front() == ' ') v.remove_prefix(1);
            // Expect "Sat, 19 Dec 2026 12:59:10 GMT"
            const size_t comma = v.find(',');
            if (comma == std::string_view::npos || comma + 22 > v.size()) return 0;
            std::string s(v.substr(comma + 1));
            int day = 0, year = 0, hh = 0, mm = 0, ss = 0;
            char mon_s[8]{};
            if (std::sscanf(s.c_str(), " %d %3s %d %d:%d:%d", &day, mon_s, &year, &hh, &mm, &ss) == 6) {
                static constexpr const char* kMons[12] = {
                    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
                };
                int mon = -1;
                for (int i = 0; i < 12; ++i) {
                    if (EqualsIgnoreCaseAscii(mon_s, kMons[i])) { mon = i; break; }
                }
                if (mon >= 0 && year >= 2024) {
                    // Days from 1970-01-01 (Howard Hinnant civil-from-days inverse)
                    int y = year - (mon <= 1 ? 1 : 0);
                    const int era = (y >= 0 ? y : y - 399) / 400;
                    const unsigned yoe = static_cast<unsigned>(y - era * 400);
                    const unsigned m_adj = static_cast<unsigned>(mon + (mon > 1 ? -2 : 10));  // Mar=1..Feb=12 -> 0..11: mon>1 ? mon-2 : mon+10
                    const unsigned doy = (153u * (m_adj) + 2u) / 5u + static_cast<unsigned>(day) - 1u;
                    const unsigned doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
                    const int64_t days = static_cast<int64_t>(era) * 146097 + static_cast<int64_t>(doe) - 719468;
                    return days * 86400 + hh * 3600 + mm * 60 + ss;
                }
            }
        }
    }
    return 0;
}

// Synthetic fixtures for exercising the local renderer and JSON parser.
constexpr const char* kOfflineEmptyJson = R"({"code":0,"data":null,"msg":""})";

constexpr const char* kOfflineMeetingJson = R"({
  "code": 0,
  "data": {
    "event_id": "demo-breathing",
    "popup_payload": {
      "popup_id": "demo-breathing",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#D9822B",
      "top_status_line": "离线示例",
      "title": "呼吸练习",
      "primary_text": "请按屏幕提示开始呼吸练习。",
      "scroll_detail_text": "此处无用户数据。",
      "buttons": [
        {
          "button_id": "start_breathing",
          "label": "呼吸1分钟",
          "role": "primary",
          "action": "start_breathing"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": {
        "duration_sec": 60,
        "inhale_sec": 4,
        "hold_sec": 2,
        "exhale_sec": 4,
        "cycles": 6,
        "phase_texts": [
          "吸气 4秒",
          "屏息 2秒",
          "慢呼 4秒"
        ]
      }
    },
    "is_demo": true
  },
  "msg": ""
})";

constexpr const char* kOfflineMilkTeaJson = R"({
  "code": 0,
  "data": {
    "event_id": "demo-reminder",
    "popup_payload": {
      "popup_id": "demo-reminder",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#D9822B",
      "top_status_line": "离线示例",
      "title": "演示提醒",
      "primary_text": "这是一条用于界面检查的提示。",
      "scroll_detail_text": "此处无用户数据。",
      "buttons": [
        {
          "button_id": "acknowledge",
          "label": "记下了",
          "role": "primary",
          "action": "acknowledge"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": null
    },
    "is_demo": true
  },
  "msg": ""
})";

constexpr const char* kOfflineGamingJson = R"({
  "code": 0,
  "data": {
    "event_id": "demo-rest",
    "popup_payload": {
      "popup_id": "demo-rest",
      "fullscreen": true,
      "priority": "normal",
      "vibrate_mode": "gentle_double",
      "star_color_hex": "#4A7C59",
      "top_status_line": "离线示例",
      "title": "休息提示",
      "primary_text": "请按需要处理这条演示提示。",
      "scroll_detail_text": "此处无用户数据。",
      "buttons": [
        {
          "button_id": "acknowledge",
          "label": "这就睡",
          "role": "primary",
          "action": "acknowledge"
        },
        {
          "button_id": "snooze",
          "label": "稍后",
          "role": "secondary",
          "action": "snooze"
        }
      ],
      "breathing_guide": null
    },
    "is_demo": true
  },
  "msg": ""
})";

constexpr const char* kDemoBreathingCompletionText =
    "呼吸练习已完成。";

// Complete 528-char repertoire from glyphs.txt for boot self-test audit
constexpr const char* kHandoffGlyphs528 =
    "一七三上下不与且两个中主九习了争事二于五人仅从以件休会传估位住体作你佩例依保债值倾偏做停健傍儿允兄先免入全八六共关再写冲准凌减几击分切划刚利别到制前功务动医十升午半即压去及反发取口另叫召可合同后吗否吧听吸周呼和品啊啦器四回困图在场均坐域基处备复夜天失奶好如始子字存安完定实察对小尝就尽局屏己已师希常幕平并幻库开异式张弹当录待很得心忆快态思急息惯想意感愿慢戏成我或戴户手才打扰找把报拜拟择持指换据排接控推提操支收改放救数整文断新日早时明星是显晒晚晨景暂有服朗望期未本机束来杯松林果查标核检模次歇止正此步段气氧求汇没泳泽活浅测浏消涨深游滑演澈灌灯点熬片状率球理甜用由电留白的盘目直看眠睡知确示礼神秒称稍稳窗立竞端第等答算精糕糖紧累约线练组终经绑结给络绪续绷缓缩网翻考聊联胜能脑自若茶蛋血行表要见观览觉解触计认记讲许论设评识试话该语说请读败赢跑跟路跳身转轮轻载输辩达过运近返还这进连送适选道都醒重量钟锁键闭问间阅阈降零需静面音页预食饮馈馋首骑高黑默"
    "，。！？、：；（）【】· !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~";

bool IsClosingPunct(uint32_t cp) {
    switch (cp) {
        case ',': case '.': case '!': case '?': case ':': case ';': case ')': case ']':
        case 0xFF0C /*，*/: case 0x3002 /*。*/: case 0xFF01 /*！*/: case 0xFF1F /*？*/:
        case 0x3001 /*、*/: case 0xFF1A /*：*/: case 0xFF1B /*；*/: case 0xFF09 /*）*/:
        case 0x3011 /*】*/:
            return true;
        default:
            return false;
    }
}

bool IsAsciiAtomChar(uint32_t cp) {
    return (cp >= '0' && cp <= '9') || (cp >= 'A' && cp <= 'Z') || (cp >= 'a' && cp <= 'z') ||
           cp == '.' || cp == '+' || cp == '%';
}

int ChordAvailWidthAtY(int cy, int half_line_h = 8, int max_box_w = 193) {
    // README Section 2.2: R_safe = D/2 - 6*s = 118 - 6 = 112; dy = further edge of line from cy=120
    constexpr float kRsafe2 = 112.0f * 112.0f;
    const float dy1 = std::abs((cy - half_line_h) - 120.0f);
    const float dy2 = std::abs((cy + half_line_h) - 120.0f);
    const float dy = std::max(dy1, dy2);
    if (dy >= 111.0f) return 80;
    const int chord = static_cast<int>(2.0f * std::sqrt(kRsafe2 - dy * dy));
    return std::min(max_box_w, chord);
}

// Wrap text within the circular chord without splitting UTF-8 or numbers and units.
std::vector<std::string_view> WrapSlide14Text(std::string_view text, IvFontId font,
                                              int base_y = 111, int line_step = 20, int max_box_w = 193) {
    std::vector<std::string_view> lines;
    size_t cursor = 0;
    while (cursor < text.size()) {
        while (cursor < text.size() && (text[cursor] == ' ' || text[cursor] == '\n')) {
            ++cursor;
        }
        if (cursor >= text.size()) break;

        const int row_y = base_y + static_cast<int>(lines.size()) * line_step;
        const int width = ChordAvailWidthAtY(row_y, 8, max_box_w);

        size_t pos = cursor;
        size_t last_fit = cursor;
        size_t before_atom = cursor;
        bool in_atom = false;

        while (pos < text.size()) {
            const size_t char_start = pos;
            uint32_t cp = 0;
            if (!DecodeNextUtf8(text, pos, cp)) break;
            if (cp == '\n') {
                last_fit = char_start;
                break;
            }
            const bool atom = IsAsciiAtomChar(cp);
            if (atom && !in_atom) {
                before_atom = char_start;
            }
            in_atom = atom;

            const std::string_view candidate = text.substr(cursor, pos - cursor);
            const int w = Painter::IvTextWidth(candidate, font);
            const int limit = IsClosingPunct(cp) ? (width + 12) : width;
            if (w > limit && last_fit > cursor) {
                if (atom && before_atom > cursor) {
                    last_fit = before_atom;
                }
                break;
            }
            last_fit = pos;
        }

        if (last_fit < text.size()) {
            size_t peek_pos = last_fit;
            uint32_t next_cp = 0;
            if (DecodeNextUtf8(text, peek_pos, next_cp) && IsClosingPunct(next_cp)) {
                size_t back = last_fit;
                while (back > cursor) {
                    --back;
                    if ((static_cast<uint8_t>(text[back]) & 0xC0u) != 0x80u) break;
                }
                if (back > cursor) {
                    last_fit = back;
                }
            }
        }

        std::string_view line = text.substr(cursor, last_fit - cursor);
        while (!line.empty() && (line.back() == ' ' || line.back() == '\n')) {
            line.remove_suffix(1);
        }
        if (!line.empty()) lines.push_back(line);
        cursor = (last_fit > cursor) ? last_fit : (cursor + 1);
        if (cursor < text.size() && text[cursor] == '\n') ++cursor;
    }
    return lines;
}

bool AuditCenteredIvLinesInCircle(const std::vector<std::string_view>& lines, IvFontId font,
                                  int first_y, int line_step, int& inout_min_margin, int& inout_clipped) {
    const auto* lut = GetCircleRowLut();
    const int half_h = kIvFonts[static_cast<unsigned>(font)].px / 2 + 1;
    bool all_ok = true;
    for (size_t i = 0; i < lines.size(); ++i) {
        const int cy = first_y + static_cast<int>(i) * line_step;
        const int w = Painter::IvTextWidth(lines[i], font);
        const int x_left = 160 - (w + 1) / 2;
        const int x_right = 160 + (w + 1) / 2;
        for (int py = cy - half_h; py <= cy + half_h; ++py) {
            if (py < kDialTop || py >= kDialTop + kDialSize) {
                ++inout_clipped;
                all_ok = false;
                continue;
            }
            const auto span = lut[py];
            if (span.x0 > span.x1) {
                ++inout_clipped;
                all_ok = false;
                continue;
            }
            const int m = std::min(x_left - span.x0, span.x1 - x_right);
            inout_min_margin = std::min(inout_min_margin, m);
            if (m < 4) {
                ++inout_clipped;
                all_ok = false;
            }
        }
    }
    return all_ok;
}

// Fast 4x4 Bayer-dithered `radial-gradient(ellipse at top, #17312F, #071314 65%)`
// + anti-aliased `#102B28` inner dark border + full 360-deg `accent_rgb` thin outer ring
void DrawSlide14DialBackdrop(Painter& painter, uint32_t accent_rgb) {
    uint16_t* pixels = painter.RawPixels();
    if (!pixels || painter.BufWidth() != kWidth || painter.BufHeight() != kHeight) {
        painter.Clear();
        return;
    }

    // 256-step sqrt lookup for top radial gradient (65% of D=236 => R_grad = 153.4px, R_grad^2 = 23532)
    static const auto grad_lut = []() {
        std::array<uint8_t, 256> lut{};
        for (int i = 0; i < 256; ++i) {
            const float d = std::sqrt(static_cast<float>(i * 128));
            const float t = std::clamp(d / 153.4f, 0.0f, 1.0f);
            lut[i] = static_cast<uint8_t>(std::lround(t * 255.0f));
        }
        return lut;
    }();

    const auto* row_lut = GetCircleRowLut();
    constexpr int r0_top = (kBgHighlightRgb >> 16) & 0xFF;  // 23
    constexpr int g0_top = (kBgHighlightRgb >> 8) & 0xFF;   // 49
    constexpr int b0_top = kBgHighlightRgb & 0xFF;          // 47
    constexpr int r1_bot = (kBgBodyRgb >> 16) & 0xFF;       // 7
    constexpr int g1_bot = (kBgBodyRgb >> 8) & 0xFF;        // 19
    constexpr int b1_bot = kBgBodyRgb & 0xFF;               // 20

    for (int y = 0; y < kHeight; ++y) {
        uint16_t* dst = pixels + y * kWidth;
        const auto span = row_lut[y];
        if (span.x0 > span.x1) {
            std::memset(dst, 0, kWidth * sizeof(uint16_t));
            continue;
        }
        if (span.x0 > 0) {
            std::memset(dst, 0, static_cast<size_t>(span.x0) * sizeof(uint16_t));
        }
        if (span.x1 + 1 < kWidth) {
            std::memset(dst + span.x1 + 1, 0, static_cast<size_t>(kWidth - 1 - span.x1) * sizeof(uint16_t));
        }

        const int dy_c = y - 120;
        const int dy_c2 = dy_c * dy_c;
        const int dy_top = y - kDialTop;
        // Elliptical top highlight (wider horizontally, matching CSS `ellipse at top`)
        const int dy_top_scaled2 = (dy_top * dy_top);
        const int8_t* brow = kBayer4x4[y & 3];

        for (int x = span.x0; x <= span.x1; ++x) {
            const int dx_c = x - 160;
            const int r2_c = dx_c * dx_c + dy_c2;

            // Compute Bayer-dithered radial background color
            const int d2_top = (dx_c * dx_c * 3) / 4 + dy_top_scaled2;
            const uint32_t t255 = grad_lut[std::min(255, d2_top >> 7)];
            const uint32_t inv = 255u - t255;
            const int dither = brow[x & 3];  // [-15..+15]

            const int r8_bg = static_cast<int>((r0_top * inv + r1_bot * t255) / 255u);
            const int g8_bg = static_cast<int>((g0_top * inv + g1_bot * t255) / 255u);
            const int b8_bg = static_cast<int>((b0_top * inv + b1_bot * t255) / 255u);

            const int r5 = std::clamp((r8_bg * 31 + 127 + dither * 8) / 255, 0, 31);
            const int g6 = std::clamp((g8_bg * 63 + 127 + dither * 8) / 255, 0, 63);
            const int b5 = std::clamp((b8_bg * 31 + 127 + dither * 8) / 255, 0, 31);
            uint16_t px565 = static_cast<uint16_t>((r5 << 11) | (g6 << 5) | b5);

            // Outer 5.5px annulus: smooth `#102B28` inner dark ring (r=113.8..116.2) + `accent_rgb` outer ring (r=116.2..118.0)
            if (r2_c >= 112 * 112) {
                const float dxf = (x + 0.5f) - 160.0f;
                const float dyf = (y + 0.5f) - 120.0f;
                const float dist = std::sqrt(dxf * dxf + dyf * dyf);
                if (dist > 113.3f) {
                    const uint32_t bg_rgb = (static_cast<uint32_t>(r8_bg) << 16) |
                                            (static_cast<uint32_t>(g8_bg) << 8) |
                                            static_cast<uint32_t>(b8_bg);
                    uint32_t ring_rgb = bg_rgb;
                    if (dist < 114.3f) {
                        ring_rgb = LerpRgb888(bg_rgb, kInnerRimRgb, dist - 113.3f);
                    } else if (dist < 115.7f) {
                        ring_rgb = kInnerRimRgb;
                    } else if (dist < 116.7f) {
                        ring_rgb = LerpRgb888(kInnerRimRgb, accent_rgb, dist - 115.7f);
                    } else if (dist <= 117.4f) {
                        ring_rgb = accent_rgb;
                    } else {
                        const float edge_cov = std::clamp(118.35f - dist, 0.0f, 1.0f);
                        ring_rgb = LerpRgb888(0x000000u, accent_rgb, edge_cov);
                    }
                    px565 = Pack565(ring_rgb);
                }
            }
            dst[x] = px565;
        }
    }
}

// Flat solid pill button with smooth signed-distance anti-aliased rounded corners (no purple glass tint!)
void DrawFlatSmoothPill(Painter& painter, int x, int y, int w, int h, int radius, uint32_t fill_rgb) {
    uint16_t* pixels = painter.RawPixels();
    if (!pixels || w <= 0 || h <= 0) return;
    const int x0 = std::max(0, x);
    const int x1 = std::min(kWidth, x + w);
    const int y0 = std::max(0, y);
    const int y1 = std::min(kHeight, y + h);
    if (x0 >= x1 || y0 >= y1) return;

    const uint16_t fg565 = Pack565(fill_rgb);
    const int r = std::max(0, std::min({radius, w / 2, h / 2}));
    const float rf = static_cast<float>(r);

    for (int py = y0; py < y1; ++py) {
        const int iy = py - y;
        const int dy = std::max({r - iy, iy - (h - 1 - r), 0});
        uint16_t* row = pixels + py * kWidth;
        if (dy == 0) {
            std::fill(row + x0, row + x1, fg565);
            continue;
        }
        for (int px = x0; px < x1; ++px) {
            const int ix = px - x;
            const int dx = std::max({r - ix, ix - (w - 1 - r), 0});
            if (dx == 0) {
                row[px] = fg565;
            } else {
                const float dist = std::sqrt(static_cast<float>(dx * dx + dy * dy));
                const float cov = std::clamp(rf + 0.5f - dist, 0.0f, 1.0f);
                if (cov >= 0.995f) {
                    row[px] = fg565;
                } else if (cov > 0.005f) {
                    row[px] = BlendRgb565Fast(row[px], fg565, static_cast<unsigned>(cov * 255.0f));
                }
            }
        }
    }
}

std::string ExtractPhaseShortName(std::string_view phase_text, const char* fallback) {
    if (phase_text.empty()) return fallback;
    const size_t sp = phase_text.find(' ');
    std::string_view head = (sp != std::string_view::npos) ? phase_text.substr(0, sp) : phase_text;
    return head.empty() ? std::string(fallback) : std::string(head);
}

bool ParseEventObject(const cJSON* data, IvPopupEvent& out_ev, bool& out_valid_fullscreen, std::string& out_err) {
    out_ev = {};
    out_valid_fullscreen = false;
    const cJSON* eid = cJSON_GetObjectItemCaseSensitive(data, "event_id");
    const cJSON* pp = cJSON_GetObjectItemCaseSensitive(data, "popup_payload");
    if (!cJSON_IsString(eid) || !eid->valuestring || eid->valuestring[0] == '\0') {
        out_err = "missing_event_id";
        return false;
    }
    if (!cJSON_IsObject(pp)) {
        out_err = "missing_popup_payload";
        return false;
    }
    if (!ExtractCleanUtf8(eid->valuestring, 64, out_ev.event_id)) {
        out_err = "bad_utf8_event_id";
        return false;
    }
    out_ev.is_demo = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(data, "is_demo"));

    const cJSON* fs = cJSON_GetObjectItemCaseSensitive(pp, "fullscreen");
    out_ev.fullscreen = (fs == nullptr) ? true : cJSON_IsTrue(fs);
    if (!out_ev.fullscreen) {
        out_valid_fullscreen = false;
        return true;
    }

    auto read_str = [&](const cJSON* obj, const char* key, size_t max_cp, std::string& dst) -> bool {
        const cJSON* item = cJSON_GetObjectItemCaseSensitive(obj, key);
        if (!item || cJSON_IsNull(item)) {
            dst.clear();
            return true;
        }
        if (!cJSON_IsString(item) || !item->valuestring) return false;
        return ExtractCleanUtf8(item->valuestring, max_cp, dst);
    };

    if (!read_str(pp, "popup_id", 64, out_ev.popup_id) ||
        !read_str(pp, "priority", 16, out_ev.priority) ||
        !read_str(pp, "vibrate_mode", 24, out_ev.vibrate_mode) ||
        !read_str(pp, "star_color_hex", 16, out_ev.star_color_hex) ||
        !read_str(pp, "top_status_line", 24, out_ev.top_status_line) ||
        !read_str(pp, "title", 12, out_ev.title) ||
        !read_str(pp, "primary_text", 56, out_ev.primary_text) ||
        !read_str(pp, "scroll_detail_text", 80, out_ev.scroll_detail_text)) {
        out_err = "bad_utf8_popup_fields";
        return false;
    }
    if (out_ev.priority.empty()) out_ev.priority = "normal";
    out_ev.mapped_accent_rgb = MapSlide14AccentColor(out_ev.star_color_hex, out_ev.priority);

    const cJSON* btns = cJSON_GetObjectItemCaseSensitive(pp, "buttons");
    if (cJSON_IsArray(btns)) {
        const cJSON* b = nullptr;
        cJSON_ArrayForEach(b, btns) {
            if (!cJSON_IsObject(b) || out_ev.buttons.size() >= 2) continue;
            IvButton btn;
            if (!read_str(b, "button_id", 32, btn.button_id) ||
                !read_str(b, "label", 8, btn.label) ||
                !read_str(b, "role", 16, btn.role) ||
                !read_str(b, "action", 32, btn.action)) {
                out_err = "bad_utf8_button";
                return false;
            }
            if (!btn.label.empty() && !btn.action.empty()) {
                out_ev.buttons.push_back(std::move(btn));
            }
        }
    }

    const cJSON* bg = cJSON_GetObjectItemCaseSensitive(pp, "breathing_guide");
    if (cJSON_IsObject(bg)) {
        auto num_or = [](const cJSON* o, const char* k, int def) {
            const cJSON* f = cJSON_GetObjectItemCaseSensitive(o, k);
            return cJSON_IsNumber(f) ? f->valueint : def;
        };
        out_ev.breathing_guide.present = true;
        out_ev.breathing_guide.duration_sec = std::clamp(num_or(bg, "duration_sec", 60), 6, 300);
        out_ev.breathing_guide.inhale_sec = std::clamp(num_or(bg, "inhale_sec", 4), 1, 20);
        out_ev.breathing_guide.hold_sec = std::clamp(num_or(bg, "hold_sec", 2), 0, 20);
        out_ev.breathing_guide.exhale_sec = std::clamp(num_or(bg, "exhale_sec", 4), 1, 20);
        out_ev.breathing_guide.cycles = std::clamp(num_or(bg, "cycles", 6), 1, 30);
        const cJSON* pts = cJSON_GetObjectItemCaseSensitive(bg, "phase_texts");
        if (cJSON_IsArray(pts)) {
            int idx = 0;
            const cJSON* pt = nullptr;
            cJSON_ArrayForEach(pt, pts) {
                if (idx >= 3) break;
                if (cJSON_IsString(pt) && pt->valuestring) {
                    std::string s;
                    if (ExtractCleanUtf8(pt->valuestring, 16, s) && !s.empty()) {
                        out_ev.breathing_guide.phase_texts[idx] = std::move(s);
                    }
                }
                ++idx;
            }
        }
    }

    out_valid_fullscreen = true;
    return true;
}

}  // namespace

const char* IvStateName(IvState s) {
    switch (s) {
        case IvState::IDLE_WATCHFACE: return "IDLE_WATCHFACE";
        case IvState::POPUP_MAIN:     return "POPUP_MAIN";
        case IvState::POPUP_DETAIL:   return "POPUP_DETAIL";
        case IvState::BREATHING_60S:  return "BREATHING_60S";
        case IvState::BREATHING_DONE: return "BREATHING_DONE";
        case IvState::CONFIRMED:      return "CONFIRMED";
    }
    return "IDLE_WATCHFACE";
}

WatchInterventionManager& WatchInterventionManager::Get() {
    static WatchInterventionManager instance;
    return instance;
}

void WatchInterventionManager::UpdateOverlayFlagLocked() {
    const bool active_overlay = (state_ != IvState::IDLE_WATCHFACE) ||
                                standby_dial_enabled_.load(std::memory_order_relaxed);
    has_overlay_.store(active_overlay, std::memory_order_release);
}

void WatchInterventionManager::SetStandbyDialEnabled(bool enabled) {
    std::lock_guard<std::mutex> lock(mutex_);
    standby_dial_enabled_.store(enabled, std::memory_order_relaxed);
    UpdateOverlayFlagLocked();
}

bool WatchInterventionManager::IsStandbyDialEnabled() const {
    return standby_dial_enabled_.load(std::memory_order_relaxed);
}

void WatchInterventionManager::Initialize(std::function<int()> read_real_hr_bpm,
                                          std::function<void()> wake_and_enter_watch,
                                          std::function<bool(const std::string&)> send_ws_json,
                                          std::function<bool()> is_device_sleeping) {
    std::lock_guard<std::mutex> lock(mutex_);
    read_real_hr_bpm_ = std::move(read_real_hr_bpm);
    wake_and_enter_watch_ = std::move(wake_and_enter_watch);
    send_ws_json_ = std::move(send_ws_json);
    is_device_sleeping_ = std::move(is_device_sleeping);

    Settings nvs("baize", false);
    std::string host_nvs = nvs.GetString("iv_host", "");
    int port_nvs = nvs.GetInt("iv_port", 0);
    std::string id_nvs = nvs.GetString("iv_dev_id", "");
    std::string key_nvs = nvs.GetString("iv_dev_key", "");
    if (key_nvs.empty()) {
        key_nvs = nvs.GetString("device_key", "");
    }

    if (!host_nvs.empty()) cfg_.server_ip = host_nvs;
    if (port_nvs > 0 && port_nvs <= 65535) cfg_.port = port_nvs;
    if (!id_nvs.empty()) cfg_.device_id = id_nvs;
    if (cfg_.device_id.empty()) cfg_.device_id = SystemInfo::GetMacAddress();
    if (cfg_.device_key.empty() && !key_nvs.empty()) cfg_.device_key = key_nvs;
    cfg_.poll_interval_ms = std::clamp<int>(nvs.GetInt("iv_poll_ms", BAIZE_IV_POLL_INTERVAL_MS), 800, 5000);
    // Default to normal Luxury Watch Faces at boot so swipe/Todo/Dialogue work immediately;
    // Slide-14 standby/jogging dial activates on `J 19:15 128` or `W`, and popups overlay automatically.
    standby_dial_enabled_.store(false, std::memory_order_relaxed);
    UpdateOverlayFlagLocked();

    ESP_LOGI(kTag,
             "[IV-INIT] target=http://%s:%d/api/v1/interventions/esp32/poll interval=%dms X-Device-Id=%s X-Device-Key=%s",
             cfg_.server_ip.c_str(), cfg_.port, cfg_.poll_interval_ms,
             cfg_.device_id.c_str(), RedactSecret(cfg_.device_key).c_str());
}

void WatchInterventionManager::Configure(const std::string& server_ip, int port,
                                         const std::string& device_id, const std::string& device_key,
                                         bool persist_nvs) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!server_ip.empty()) cfg_.server_ip = server_ip;
    if (port > 0 && port <= 65535) cfg_.port = port;
    if (!device_id.empty()) cfg_.device_id = device_id;
    if (!device_key.empty()) cfg_.device_key = device_key;
    last_logged_poll_key_.clear();
    if (persist_nvs) {
        Settings nvs("baize", true);
        if (!server_ip.empty()) nvs.SetString("iv_host", cfg_.server_ip);
        if (port > 0 && port <= 65535) nvs.SetInt("iv_port", cfg_.port);
        if (!device_id.empty()) nvs.SetString("iv_dev_id", cfg_.device_id);
        if (!device_key.empty()) nvs.SetString("iv_dev_key", cfg_.device_key);
    }
    ESP_LOGI(kTag, "[IV-CFG] Updated http://%s:%d X-Device-Id=%s X-Device-Key=%s (persisted=%d)",
             cfg_.server_ip.c_str(), cfg_.port, cfg_.device_id.c_str(),
             RedactSecret(cfg_.device_key).c_str(), int(persist_nvs));
}

bool WatchInterventionManager::ParsePollResponseJson(std::string_view json_text,
                                                     bool& out_has_event,
                                                     IvPopupEvent& out_event,
                                                     std::string& out_err) {
    out_has_event = false;
    out_event = {};
    out_err.clear();
    if (json_text.empty()) {
        out_err = "empty_body";
        return false;
    }
    cJSON* root = cJSON_ParseWithLength(json_text.data(), json_text.size());
    if (!root) {
        out_err = "json_truncated_or_invalid";
        return false;
    }
    if (!cJSON_IsObject(root)) {
        cJSON_Delete(root);
        out_err = "root_not_object";
        return false;
    }
    const cJSON* code = cJSON_GetObjectItemCaseSensitive(root, "code");
    if (!cJSON_IsNumber(code) || code->valueint != 0) {
        out_err = "code_nonzero";
        cJSON_Delete(root);
        return false;
    }
    const cJSON* data = cJSON_GetObjectItemCaseSensitive(root, "data");
    if (!data || cJSON_IsNull(data)) {
        cJSON_Delete(root);
        out_has_event = false;
        return true;
    }
    if (!cJSON_IsObject(data)) {
        cJSON_Delete(root);
        out_err = "data_not_object_or_null";
        return false;
    }
    bool valid_fs = false;
    const bool ok = ParseEventObject(data, out_event, valid_fs, out_err);
    cJSON_Delete(root);
    if (!ok) return false;
    out_has_event = valid_fs;
    return true;
}

bool WatchInterventionManager::RunOfflineSelfTest() {
    bool has_ev = false;
    IvPopupEvent ev{};
    std::string err;

    // 1. Empty poll check (`http/empty.json`)
    if (!ParsePollResponseJson(kOfflineEmptyJson, has_ev, ev, err) || has_ev) {
        ESP_LOGE(kTag, "[IV-SELFTEST] FAIL empty poll parse: err=%s", err.c_str());
        return false;
    }

    // 2. Full 528-char glyphs.txt + Slide-14 font coverage audit
    int missing_glyphs = 0;
    {
        std::string_view all_g(kHandoffGlyphs528);
        size_t pos = 0;
        uint32_t cp = 0;
        while (DecodeNextUtf8(all_g, pos, cp)) {
            if (cp < 0x20) continue;
            for (IvFontId fid : {IvFontId::Semi13, IvFontId::Body14, IvFontId::Title19}) {
                if (!HasIvGlyphOrFallback(cp, fid)) {
                    ++missing_glyphs;
                }
            }
        }
        for (char d : std::string_view("0123456789:")) {
            if (!HasIvGlyphOrFallback(static_cast<uint8_t>(d), IvFontId::Hero46)) ++missing_glyphs;
        }
        for (char d : std::string_view("0123456789 bpm")) {
            if (!HasIvGlyphOrFallback(static_cast<uint8_t>(d), IvFontId::Bpm31)) ++missing_glyphs;
        }
    }

    // 3. Verify synthetic payload layout on the circular display.
    const char* scenes[3] = {kOfflineMeetingJson, kOfflineMilkTeaJson, kOfflineGamingJson};
    int clipped_lines = 0;
    int min_rim_margin = 999;

    for (int i = 0; i < 3; ++i) {
        if (!ParsePollResponseJson(scenes[i], has_ev, ev, err) || !has_ev) {
            ESP_LOGE(kTag, "[IV-SELFTEST] FAIL scene[%d] parse: err=%s", i, err.c_str());
            return false;
        }
        AuditCenteredIvLinesInCircle({ev.top_status_line}, IvFontId::Semi13, 55, 17, min_rim_margin, clipped_lines);
        AuditCenteredIvLinesInCircle({ev.title}, IvFontId::Title19, 83, 24, min_rim_margin, clipped_lines);

        auto main_lines = WrapSlide14Text(ev.primary_text, IvFontId::Body14, 111, 20, 193);
        const int y0_main = 131 - (static_cast<int>(main_lines.size()) - 1) * 10;
        AuditCenteredIvLinesInCircle(main_lines, IvFontId::Body14, y0_main, 20, min_rim_margin, clipped_lines);

        auto detail_lines = WrapSlide14Text(ev.scroll_detail_text, IvFontId::Body14, 111, 20, 193);
        const int step_det = (detail_lines.size() <= 3) ? 20 : 17;
        const int y0_det = (detail_lines.size() <= 3)
            ? (131 - (static_cast<int>(detail_lines.size()) - 1) * 10)
            : 104;
        AuditCenteredIvLinesInCircle(detail_lines, IvFontId::Body14, y0_det, step_det, min_rim_margin, clipped_lines);
    }

    auto done_lines = WrapSlide14Text(kDemoBreathingCompletionText, IvFontId::Body14, 131, 20, 193);
    AuditCenteredIvLinesInCircle(done_lines, IvFontId::Body14, 131, 20, min_rim_margin, clipped_lines);

    // 4. Truncation & invalid UTF-8 rejection test
    std::string_view truncated(kOfflineMeetingJson, 120);
    if (ParsePollResponseJson(truncated, has_ev, ev, err)) {
        ESP_LOGE(kTag, "[IV-SELFTEST] FAIL truncated JSON was not rejected");
        return false;
    }
    std::string bad_utf8_json = R"({"code":0,"data":{"event_id":"12345678","popup_payload":{"title":")";
    bad_utf8_json.push_back(static_cast<char>(0xE4));
    bad_utf8_json.push_back(static_cast<char>(0xB8));
    bad_utf8_json += R"("},"is_demo":true},"msg":""})";
    if (ParsePollResponseJson(bad_utf8_json, has_ev, ev, err)) {
        ESP_LOGE(kTag, "[IV-SELFTEST] FAIL half-truncated UTF-8 sequence was not rejected");
        return false;
    }

    const bool pass = (missing_glyphs == 0 && clipped_lines == 0);
    ESP_LOGI(kTag,
             "[IV-SELFTEST] %s: scenes=4(empty+3) glyphs528_missing=%d clipped_lines=%d min_circle_rim_margin=%dpx utf8_trunc_reject=OK",
             pass ? "PASS" : "FAIL", missing_glyphs, clipped_lines, min_rim_margin);
    return pass;
}

bool WatchInterventionManager::HasOverlay() const {
    return has_overlay_.load(std::memory_order_relaxed);
}

bool WatchInterventionManager::HasIdleJoggingDemoBanner() const {
    return false;  // Standby & Jogging are now rendered full-dial in DrawOverlay matching reference/jog.png
}

IvState WatchInterventionManager::GetState() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return state_;
}

std::string WatchInterventionManager::GetActiveEventId() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return current_.event_id;
}

std::string WatchInterventionManager::DebugJson() const {
    std::lock_guard<std::mutex> lock(mutex_);
    char buf[448];
    std::snprintf(buf, sizeof(buf),
                  "{\"iv_state\":\"%s\",\"standby_dial\":%s,\"jog_demo\":%s,\"event_id\":\"%s\","
                  "\"title\":\"%s\",\"same_id_polls\":%lu,\"pending_actions\":%u,\"retrying\":%s}",
                  IvStateName(state_),
                  standby_dial_enabled_.load(std::memory_order_relaxed) ? "true" : "false",
                  jog_serial_demo_active_ ? "true" : "false",
                  JsonEscape(current_.event_id).c_str(),
                  JsonEscape(current_.title).c_str(),
                  static_cast<unsigned long>(same_id_poll_streak_),
                  static_cast<unsigned>(action_queue_.size()),
                  action_retrying_ ? "true" : "false");
    return buf;
}

std::string WatchInterventionManager::FormatStandbyClockLocked(int64_t now_ms) const {
    if (jog_serial_demo_active_ && !jog_time_str_.empty()) {
        return jog_time_str_;
    }
    time_t utc_sec = std::time(nullptr);
    if (utc_sec < 1700000000 && http_synced_epoch_sec_ > 1700000000) {
        utc_sec = static_cast<time_t>(http_synced_epoch_sec_ + std::max<int64_t>(0, (now_ms - http_synced_mono_ms_) / 1000));
    }
    if (utc_sec >= 1700000000) {
        // Use CST-8 (+8h) consistent with BaiZe East-8 watch timezone
        time_t cst_sec = utc_sec + 8 * 3600;
        struct tm tm_cst{};
        gmtime_r(&cst_sec, &tm_cst);
        char buf[16];
        std::snprintf(buf, sizeof(buf), "%02d:%02d", tm_cst.tm_hour, tm_cst.tm_min);
        return buf;
    }
    return "--:--";
}

bool WatchInterventionManager::IsDemoBreathingLocked() const {
    if (!current_.is_demo) return false;
    return current_.title == "呼吸练习";
}

void WatchInterventionManager::RememberFinishedIdLocked(const std::string& event_id) {
    if (event_id.empty()) return;
    if (IsFinishedIdLocked(event_id)) return;
    seen_finished_ids_.push_back(event_id);
    while (seen_finished_ids_.size() > kSeenIdCap) {
        seen_finished_ids_.pop_front();
    }
}

bool WatchInterventionManager::IsFinishedIdLocked(const std::string& event_id) const {
    return std::find(seen_finished_ids_.begin(), seen_finished_ids_.end(), event_id) != seen_finished_ids_.end();
}

void WatchInterventionManager::ReturnToIdleLocked(bool remember_shown_id, const char* reason) {
    if (remember_shown_id && !current_.event_id.empty()) {
        RememberFinishedIdLocked(current_.event_id);
    }
    ESP_LOGI(kTag, "[IV-STATE] %s -> IDLE_WATCHFACE (id=%s reason=%s)",
             IvStateName(state_), Last8Id(current_.event_id).c_str(), reason ? reason : "manual");
    state_ = IvState::IDLE_WATCHFACE;
    current_from_offline_ = false;
    action_in_flight_ = false;
    action_retrying_ = false;
    locked_action_event_id_.clear();
    breath_event_id_.clear();
    breath_completion_queued_ = false;
    breath_awaiting_real_feedback_ = false;
    same_id_poll_streak_ = 0;
    btn_hitbox_count_ = 0;
    UpdateOverlayFlagLocked();
}

void WatchInterventionManager::EnterPopupMainLocked(const IvPopupEvent& ev, bool from_offline_test,
                                                    const char* transport, int64_t now_ms) {
    current_ = ev;
    current_from_offline_ = from_offline_test;
    state_ = IvState::POPUP_MAIN;
    state_entered_ms_ = now_ms;
    action_in_flight_ = false;
    action_retrying_ = false;
    locked_action_event_id_.clear();
    same_id_poll_streak_ = 0;
    UpdateOverlayFlagLocked();

    const std::string id8 = Last8Id(current_.event_id);
    const std::string poll_key = "event:" + current_.event_id;
    if (last_logged_poll_key_ != poll_key) {
        last_logged_poll_key_ = poll_key;
        char line[192];
        std::snprintf(line, sizeof(line), "POLL  200  demo=%d  id=%s  title=%s",
                      current_.is_demo ? 1 : 0, id8.c_str(), current_.title.c_str());
        EmitCameraSerial(line);
    }
    (void)transport;
}

void WatchInterventionManager::EnterBreathingLocked(const std::string& event_id,
                                                    bool local_demo_mode, int speed_scale,
                                                    bool submit_demo_online, int64_t accepted_at_ms) {
    if (!current_.breathing_guide.present) {
        ESP_LOGW(kTag, "[IV-BREATH] breathing_guide is null -> skipping breathing state");
        return;
    }
    state_ = IvState::BREATHING_60S;
    state_entered_ms_ = accepted_at_ms;
    breath_event_id_ = event_id.empty() ? current_.event_id : event_id;
    breath_accepted_ms_ = accepted_at_ms;
    breath_speed_scale_ = std::clamp(speed_scale, 1, 30);
    breath_last_left_drawn_ = -1;
    breath_last_phase_drawn_ = -1;
    breath_last_cycle_logged_ = -1;
    breath_last_phase_logged_ = -1;
    breath_last_hr_drawn_ = -1;
    breath_completion_queued_ = false;
    breath_local_demo_ = local_demo_mode;
    breath_submit_demo_online_ = submit_demo_online;
    breath_awaiting_real_feedback_ = false;
    action_in_flight_ = false;
    action_retrying_ = false;
    real_pre_hr_bpm_ = (!local_demo_mode && read_real_hr_bpm_) ? std::max(0, read_real_hr_bpm_()) : 0;
    real_post_hr_bpm_ = 0;
    UpdateOverlayFlagLocked();
}

void WatchInterventionManager::EnterBreathingDoneLocked(std::string_view completion_text,
                                                        int hr_pre, int hr_post, int64_t now_ms) {
    completion_text_ = completion_text.empty()
        ? kDemoBreathingCompletionText
        : std::string(completion_text);
    done_pre_hr_ = hr_pre;
    done_post_hr_ = hr_post;
    state_ = IvState::BREATHING_DONE;
    state_entered_ms_ = now_ms;
    action_in_flight_ = false;
    action_retrying_ = false;
    locked_action_event_id_.clear();
    breath_awaiting_real_feedback_ = false;
    if (!breath_event_id_.empty()) {
        RememberFinishedIdLocked(breath_event_id_);
    } else if (!current_.event_id.empty()) {
        RememberFinishedIdLocked(current_.event_id);
    }
    UpdateOverlayFlagLocked();
}

void WatchInterventionManager::EnterConfirmedLocked(int64_t now_ms) {
    state_ = IvState::CONFIRMED;
    state_entered_ms_ = now_ms;
    action_in_flight_ = false;
    action_retrying_ = false;
    locked_action_event_id_.clear();
    if (!current_.event_id.empty()) {
        RememberFinishedIdLocked(current_.event_id);
    }
    UpdateOverlayFlagLocked();
}

void WatchInterventionManager::IngestPollResult(bool has_event, const IvPopupEvent& ev,
                                                bool from_offline_test, const char* transport,
                                                int64_t now_ms) {
    if (!from_offline_test && is_device_sleeping_ && is_device_sleeping_()) {
        // Strict unified sleep whitelist: background Slide-14 intervention popups MUST NOT wake a sleeping device!
        return;
    }
    bool need_wake_watch = false;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!has_event) {
            if (!from_offline_test && last_logged_poll_key_ != "empty") {
                last_logged_poll_key_ = "empty";
                EmitCameraSerial("POLL  200  data=null");
            }
            // Empty poll (`data: null`):
            // - NEVER clear ongoing BREATHING_60S, BREATHING_DONE, CONFIRMED, or an event with an in-flight action POST!
            // - If showing an unacted online POPUP_MAIN / POPUP_DETAIL and backend cleared pending events
            //   (e.g. operator clicked Jogging scene), return cleanly to standby dial.
            if (!from_offline_test && !current_from_offline_ && !action_in_flight_ &&
                (state_ == IvState::POPUP_MAIN || state_ == IvState::POPUP_DETAIL)) {
                ReturnToIdleLocked(false, "poll_empty_cleared");
            }
            return;
        }

        // Same event_id currently displayed or already handled -> NEVER redraw, re-vibrate, or restart countdown!
        if (state_ != IvState::IDLE_WATCHFACE && ev.event_id == current_.event_id && !from_offline_test) {
            ++same_id_poll_streak_;
            return;
        }
        if (!from_offline_test && IsFinishedIdLocked(ev.event_id)) {
            return;
        }

        // During 60s breathing (or waiting for breathing_completed receipt), ordinary new popups MUST NOT
        // hijack or overwrite the locked breathing event_id; only `priority == "critical"` safety alerts preempt!
        if (!from_offline_test && state_ == IvState::BREATHING_60S && ev.priority != "critical") {
            return;
        }
        if (!from_offline_test && action_in_flight_ && !locked_action_event_id_.empty() &&
            ev.priority != "critical") {
            return;
        }

        EnterPopupMainLocked(ev, from_offline_test, transport, now_ms);
        need_wake_watch = true;
    }
    if (need_wake_watch && wake_and_enter_watch_) {
        wake_and_enter_watch_();
    }
}

void WatchInterventionManager::QueueActionLocked(const IvPendingAction& item) {
    if (item.event_id.empty() || item.action.empty()) return;
    for (const auto& existing : action_queue_) {
        if (existing.event_id == item.event_id && existing.action == item.action) {
            return;
        }
    }
    action_queue_.push_back(item);
}

bool WatchInterventionManager::Tick(int64_t now_ms) {
    std::lock_guard<std::mutex> lock(mutex_);

    if (state_ == IvState::IDLE_WATCHFACE) {
        if (!standby_dial_enabled_.load(std::memory_order_relaxed)) {
            return false;
        }
        const std::string clk = FormatStandbyClockLocked(now_ms);
        const int live_hr = (!jog_serial_demo_active_ && read_real_hr_bpm_) ? std::max(0, read_real_hr_bpm_()) : jog_hr_bpm_;
        if (clk != last_standby_clock_drawn_ ||
            live_hr != last_standby_hr_drawn_ ||
            poll_http_ok_ != last_standby_online_drawn_) {
            return true;
        }
        return false;
    }

    // README Section 4 & 7: No auto-flip or auto-click timeout on POPUP_MAIN, POPUP_DETAIL, BREATHING_DONE, CONFIRMED!
    if (state_ == IvState::POPUP_MAIN || state_ == IvState::POPUP_DETAIL ||
        state_ == IvState::BREATHING_DONE || state_ == IvState::CONFIRMED) {
        return false;
    }

    if (state_ == IvState::BREATHING_60S) {
        if (breath_awaiting_real_feedback_) {
            if (now_ms >= breath_feedback_deadline_ms_) {
                EnterBreathingDoneLocked("慢呼吸已完成，实测脉率已平缓。", real_pre_hr_bpm_, real_post_hr_bpm_, now_ms);
                return true;
            }
            return false;
        }

        const auto& bg = current_.breathing_guide;
        const int64_t total_ms = static_cast<int64_t>(std::max(1, bg.duration_sec)) * 1000;
        const int64_t elapsed_ms = std::max<int64_t>(0, (now_ms - breath_accepted_ms_) * breath_speed_scale_);

        // README Section 5: Check completion BEFORE modulo!
        if (elapsed_ms >= total_ms) {
            if (breath_completion_queued_) {
                return false;  // Waiting for HTTP `status=completed` response
            }
            breath_completion_queued_ = true;
            const int dur_sec = std::max(1, bg.duration_sec);

            // Offline test mode (no live backend HTTP): render local completion preview
            if (current_from_offline_ && !breath_submit_demo_online_) {
                EnterBreathingDoneLocked(kDemoBreathingCompletionText, 0, 0, now_ms);
                return true;
            }

            // Real sensor domain: NEVER submit simulated HR values (`README.md` line 230 & 307)!
            real_post_hr_bpm_ = read_real_hr_bpm_ ? std::max(0, read_real_hr_bpm_()) : 0;
            if (real_pre_hr_bpm_ > 0 && real_post_hr_bpm_ > 0) {
                breath_awaiting_real_feedback_ = true;
                breath_feedback_deadline_ms_ = now_ms + kRealFeedbackWaitMs;
                return true;
            }
            ESP_LOGI(kTag, "[IV-BREATH] Real domain missing MAX30102 HR (pre=%d post=%d) -> local finish without simulated POST",
                     real_pre_hr_bpm_, real_post_hr_bpm_);
            EnterBreathingDoneLocked("60秒慢呼吸练习已完成，身心舒缓下来啦。", 0, 0, now_ms);
            return true;
        }

        const int inhale_ms = bg.inhale_sec * 1000;
        const int hold_ms = bg.hold_sec * 1000;
        const int exhale_ms = bg.exhale_sec * 1000;
        const int cycle_ms = std::max(1000, inhale_ms + hold_ms + exhale_ms);
        const int cycle_idx = std::min(bg.cycles, static_cast<int>(elapsed_ms / cycle_ms) + 1);
        const int phase_ms = static_cast<int>(elapsed_ms % cycle_ms);

        int phase_idx = 0;
        int left_sec = 1;
        if (phase_ms < inhale_ms) {
            phase_idx = 0;
            left_sec = static_cast<int>(std::ceil((inhale_ms - phase_ms) / 1000.0));
        } else if (phase_ms < inhale_ms + hold_ms) {
            phase_idx = 1;
            left_sec = static_cast<int>(std::ceil((inhale_ms + hold_ms - phase_ms) / 1000.0));
        } else {
            phase_idx = 2;
            left_sec = static_cast<int>(std::ceil((cycle_ms - phase_ms) / 1000.0));
        }
        left_sec = std::max(1, left_sec);

        const bool linche_demo = IsDemoBreathingLocked() || breath_local_demo_;
        const int live_hr = (!linche_demo && read_real_hr_bpm_) ? std::max(0, read_real_hr_bpm_()) : 0;
        const int disp_hr = linche_demo
            ? static_cast<int>(std::lround(114.0 - 32.0 * (static_cast<double>(elapsed_ms) / static_cast<double>(total_ms))))
            : live_hr;

        // Print concise camera-friendly TIMER line ONLY when phase transitions (18 clean lines over 60s)
        if (cycle_idx != breath_last_cycle_logged_ || phase_idx != breath_last_phase_logged_) {
            breath_last_cycle_logged_ = cycle_idx;
            breath_last_phase_logged_ = phase_idx;
            static constexpr const char* kFallbackPhases[3] = {"吸气", "屏息", "慢呼"};
            const std::string p_short = ExtractPhaseShortName(bg.phase_texts[phase_idx], kFallbackPhases[phase_idx]);
            const char* hr_src = linche_demo ? "demo" : (live_hr > 0 ? "sensor" : "none");
            char tline[128];
            std::snprintf(tline, sizeof(tline), "TIMER cycle=%d/%d  phase=%s  left=%d  hr_source=%s",
                          cycle_idx, bg.cycles, p_short.c_str(), left_sec, hr_src);
            EmitCameraSerial(tline);
        }

        if (left_sec != breath_last_left_drawn_ ||
            phase_idx != breath_last_phase_drawn_ ||
            disp_hr != breath_last_hr_drawn_) {
            return true;
        }
        return false;
    }

    return false;
}

void WatchInterventionManager::DrawIdleJoggingBanner(Painter& painter) {
    (void)painter;
}

void WatchInterventionManager::DrawOverlay(Painter& painter, int64_t now_ms) {
    std::lock_guard<std::mutex> lock(mutex_);

    // 1. STANDBY / JOGGING SILENT (`reference/jog.png`, README Section 2.4)
    if (state_ == IvState::IDLE_WATCHFACE) {
        if (!standby_dial_enabled_.load(std::memory_order_relaxed)) return;
        DrawSlide14DialBackdrop(painter, kJogMintRgb);

        const std::string clk = FormatStandbyClockLocked(now_ms);
        last_standby_clock_drawn_ = clk;
        last_standby_online_drawn_ = poll_http_ok_;

        // (120,94) on 240-basis -> (160, 94) on 320x240 D=236
        painter.IvText(clk, 160, 94, kWhiteRgb, IvFontId::Hero46);

        if (jog_serial_demo_active_) {
            last_standby_hr_drawn_ = jog_hr_bpm_;
            char vitals[48];
            std::snprintf(vitals, sizeof(vitals), "HR %d | 慢跑中", jog_hr_bpm_);
            painter.IvText(vitals, 160, 137, kJogMintRgb, IvFontId::Vitals17);
            painter.IvText("运动习惯时段 · 静默免打扰", 160, 162, kStandbySubRgb, IvFontId::Status12);
        } else {
            const int live_hr = read_real_hr_bpm_ ? std::max(0, read_real_hr_bpm_()) : 0;
            last_standby_hr_drawn_ = live_hr;
            if (live_hr > 0) {
                char vitals[48];
                std::snprintf(vitals, sizeof(vitals), "HR %d | 待机中", live_hr);
                painter.IvText(vitals, 160, 137, kJogMintRgb, IvFontId::Vitals17);
            } else {
                painter.IvText("白泽圆屏 · 待机中", 160, 137, kJogMintRgb, IvFontId::Vitals17);
            }
            painter.IvText(poll_http_ok_ ? "体征守护已连接 · 静默待机" : "正在连接服务...",
                           160, 162, kStandbySubRgb, IvFontId::Status12);
        }
        return;
    }

    // 2. POPUP_MAIN & POPUP_DETAIL (`reference/meeting.png`, `sweet.png`, `game.png`, README Section 2.2)
    if (state_ == IvState::POPUP_MAIN || state_ == IvState::POPUP_DETAIL) {
        const uint32_t acc = current_.mapped_accent_rgb;
        DrawSlide14DialBackdrop(painter, acc);

        // Top status line: 240-basis (120, 54) -> screen (160, 55), 13px semibold accent color
        if (!current_.top_status_line.empty()) {
            painter.IvText(current_.top_status_line, 160, 55, acc, IvFontId::Semi13);
        }

        // Title: 240-basis (120, 82) -> screen (160, 83), 19px bold white single line
        if (!current_.title.empty()) {
            painter.IvText(current_.title, 160, 83, kWhiteRgb, IvFontId::Title19);
        }

        // Body text (`primary_text` on POPUP_MAIN, `scroll_detail_text` on POPUP_DETAIL preserving `[演示数据]`/`[设备实测]`)
        const std::string& body_src = (state_ == IvState::POPUP_MAIN)
            ? current_.primary_text
            : (current_.scroll_detail_text.empty() ? current_.primary_text : current_.scroll_detail_text);

        auto lines = WrapSlide14Text(body_src, IvFontId::Body14, 111, 20, 193);
        int btn_cy = 180;  // 240-basis y=181 -> screen y=180
        if (lines.size() <= 3) {
            // 3 lines centered around y=131 -> y = 111, 131, 151 (exact 20px step)
            const int first_y = 131 - (static_cast<int>(lines.size()) - 1) * 10;
            for (size_t i = 0; i < lines.size(); ++i) {
                painter.IvText(lines[i], 160, first_y + static_cast<int>(i) * 20, kWhiteRgb, IvFontId::Body14);
            }
        } else {
            // README Section 2.2: Longer custom reminders add 1 row, shift body slightly up & buttons slightly down
            const size_t n = std::min<size_t>(4, lines.size());
            for (size_t i = 0; i < n; ++i) {
                painter.IvText(lines[i], 160, 105 + static_cast<int>(i) * 17, kWhiteRgb, IvFontId::Body14);
            }
            btn_cy = 184;
        }

        // Dynamic Buttons: text_width + 10px left + 10px right padding, 5px gap, group centered at x=160, h=26, r=13
        btn_hitbox_count_ = 0;
        const size_t bcnt = std::min<size_t>(2, current_.buttons.size());
        if (bcnt > 0) {
            constexpr int kBtnH = 26;
            constexpr int kBtnGap = 5;
            int widths[2]{0, 0};
            int total_w = 0;
            for (size_t i = 0; i < bcnt; ++i) {
                widths[i] = std::clamp(Painter::IvTextWidth(current_.buttons[i].label, IvFontId::Semi13) + 20, 44, 118);
                total_w += widths[i];
            }
            if (bcnt == 2) total_w += kBtnGap;

            int cur_x = 160 - total_w / 2;
            const int top_y = btn_cy - kBtnH / 2;
            for (size_t i = 0; i < bcnt; ++i) {
                const auto& btn = current_.buttons[i];
                const bool is_primary = (btn.role == "primary") || (i == 0 && btn.role != "secondary");
                const uint32_t pill_bg = is_primary ? acc : kSecBtnBgRgb;
                const uint32_t pill_fg = is_primary ? kPrimaryBtnText : kWhiteRgb;
                DrawFlatSmoothPill(painter, cur_x, top_y, widths[i], kBtnH, 13, pill_bg);
                painter.IvText(btn.label, cur_x + widths[i] / 2, btn_cy, pill_fg, IvFontId::Semi13);

                btn_hitboxes_[btn_hitbox_count_++] = IvButtonHitBox{
                    static_cast<int>(i), cur_x - 4, top_y - 4, widths[i] + 8, kBtnH + 8
                };
                cur_x += widths[i] + kBtnGap;
            }
        }

        if (action_retrying_) {
            painter.IvText("正在重试", 160, 206, acc, IvFontId::Status12);
        }
        return;
    }

    // 3. BREATHING_60S (`reference/breath.png`, README Section 2.4 & Section 5)
    if (state_ == IvState::BREATHING_60S) {
        DrawSlide14DialBackdrop(painter, kAmberAccentRgb);

        if (breath_awaiting_real_feedback_) {
            painter.IvText("实测呼吸反馈", 160, 56, kAmberAccentRgb, IvFontId::Semi13);
            char hr_line[48];
            std::snprintf(hr_line, sizeof(hr_line), "[设备实测] HR %d -> %d bpm", real_pre_hr_bpm_, real_post_hr_bpm_);
            painter.IvText(hr_line, 160, 84, kWhiteRgb, IvFontId::Body14);
            painter.IvText("本次慢呼吸感觉如何？", 160, 114, kWhiteRgb, IvFontId::Body14);

            DrawFlatSmoothPill(painter, 70, 144, 56, 26, 13, kAmberAccentRgb);
            painter.IvText("有帮助", 98, 157, kPrimaryBtnText, IvFontId::Semi13);
            DrawFlatSmoothPill(painter, 132, 144, 56, 26, 13, kSecBtnBgRgb);
            painter.IvText("无感", 160, 157, kWhiteRgb, IvFontId::Semi13);
            DrawFlatSmoothPill(painter, 194, 144, 56, 26, 13, kSecBtnBgRgb);
            painter.IvText("不适", 222, 157, kWhiteRgb, IvFontId::Semi13);
            return;
        }

        const auto& bg = current_.breathing_guide;
        const int64_t total_ms = static_cast<int64_t>(std::max(1, bg.duration_sec)) * 1000;
        const int64_t elapsed_ms = std::clamp<int64_t>((now_ms - breath_accepted_ms_) * breath_speed_scale_, 0, total_ms);

        if (elapsed_ms >= total_ms && breath_completion_queued_) {
            painter.IvText("HR 82 bpm", 160, 78, kAmberAccentRgb, IvFontId::Semi13);
            painter.IvText(action_retrying_ ? "正在重试" : "练习完成", 160, 106, kWhiteRgb, IvFontId::Title19);
            painter.IvText("0", 160, 147, kWhiteRgb, IvFontId::Hero46);
            return;
        }

        const int inhale_ms = bg.inhale_sec * 1000;
        const int hold_ms = bg.hold_sec * 1000;
        const int exhale_ms = bg.exhale_sec * 1000;
        const int cycle_ms = std::max(1000, inhale_ms + hold_ms + exhale_ms);
        const int phase_ms = static_cast<int>(elapsed_ms % cycle_ms);

        int phase_idx = 0;
        int left_sec = 1;
        if (phase_ms < inhale_ms) {
            phase_idx = 0;
            left_sec = static_cast<int>(std::ceil((inhale_ms - phase_ms) / 1000.0));
        } else if (phase_ms < inhale_ms + hold_ms) {
            phase_idx = 1;
            left_sec = static_cast<int>(std::ceil((inhale_ms + hold_ms - phase_ms) / 1000.0));
        } else {
            phase_idx = 2;
            left_sec = static_cast<int>(std::ceil((cycle_ms - phase_ms) / 1000.0));
        }
        left_sec = std::max(1, left_sec);

        const bool linche_demo = IsDemoBreathingLocked() || breath_local_demo_;
        const int live_hr = (!linche_demo && read_real_hr_bpm_) ? std::max(0, read_real_hr_bpm_()) : 0;
        const int disp_hr = linche_demo
            ? static_cast<int>(std::lround(114.0 - 32.0 * (static_cast<double>(elapsed_ms) / static_cast<double>(total_ms))))
            : live_hr;

        breath_last_left_drawn_ = left_sec;
        breath_last_phase_drawn_ = phase_idx;
        breath_last_hr_drawn_ = disp_hr;

        // (120, 77) on 240-basis -> screen (160, 78): Amber 13px HR
        char hr_buf[40];
        if (disp_hr > 0) {
            std::snprintf(hr_buf, sizeof(hr_buf), "HR %d bpm", disp_hr);
        } else {
            const int cyc = std::min(bg.cycles, static_cast<int>(elapsed_ms / cycle_ms) + 1);
            std::snprintf(hr_buf, sizeof(hr_buf), "第 %d / %d 轮", cyc, bg.cycles);
        }
        painter.IvText(hr_buf, 160, 78, kAmberAccentRgb, IvFontId::Semi13);

        // (120, 105) on 240-basis -> screen (160, 105): White 19px Bold phase name ("吸气" / "屏息" / "慢呼")
        static constexpr const char* kFallbackPhases[3] = {"吸气", "屏息", "慢呼"};
        const std::string phase_short = ExtractPhaseShortName(bg.phase_texts[phase_idx], kFallbackPhases[phase_idx]);
        painter.IvText(phase_short, 160, 105, kWhiteRgb, IvFontId::Title19);

        // (120, 148) on 240-basis -> screen (160, 147): White 46px Bold remaining integer seconds
        char sec_buf[16];
        std::snprintf(sec_buf, sizeof(sec_buf), "%d", left_sec);
        painter.IvText(sec_buf, 160, 147, kWhiteRgb, IvFontId::Hero46);
        return;
    }

    // 4. BREATHING_DONE (`reference/done.png`, README Section 2.4)
    if (state_ == IvState::BREATHING_DONE) {
        DrawSlide14DialBackdrop(painter, kMintAccentRgb);

        // (120, 66) -> screen (160, 67): 13px Mint-Cyan "呼吸练习完成"
        painter.IvText("呼吸练习完成", 160, 67, kMintAccentRgb, IvFontId::Semi13);

        // (120, 99) -> screen (160, 101): 31px Bold Mint-Cyan "82 bpm"
        char bpm_buf[32];
        if (done_post_hr_ > 0) {
            std::snprintf(bpm_buf, sizeof(bpm_buf), "%d bpm", done_post_hr_);
        } else {
            std::snprintf(bpm_buf, sizeof(bpm_buf), "60 s");
        }
        painter.IvText(bpm_buf, 160, 101, kMintAccentRgb, IvFontId::Bpm31);

        // (120, 152) -> screen (160, 151): White 14px 3-line server `completion_text` (y = 131, 151, 171)
        auto lines = WrapSlide14Text(completion_text_, IvFontId::Body14, 131, 20, 193);
        const size_t n = std::min<size_t>(4, lines.size());
        const int step = (n <= 3) ? 20 : 17;
        const int first_y = 151 - (static_cast<int>(n) - 1) * (step / 2);
        for (size_t i = 0; i < n; ++i) {
            painter.IvText(lines[i], 160, first_y + static_cast<int>(i) * step, kWhiteRgb, IvFontId::Body14);
        }
        return;
    }

    // 5. CONFIRMED (`已确认`, README Section 2.4: shown ONLY after server returns `dismissed`)
    if (state_ == IvState::CONFIRMED) {
        const uint32_t acc = (current_.mapped_accent_rgb != 0) ? current_.mapped_accent_rgb : kAmberAccentRgb;
        DrawSlide14DialBackdrop(painter, acc);
        painter.IvText("已收到", 160, 108, kWhiteRgb, IvFontId::Title19);
        painter.IvText("稍后再见", 160, 138, kStandbySubRgb, IvFontId::Body14);
    }
}

void WatchInterventionManager::FlipPopupPage(int64_t now_ms) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (state_ == IvState::POPUP_MAIN) {
        state_ = IvState::POPUP_DETAIL;
        state_entered_ms_ = now_ms;
    } else if (state_ == IvState::POPUP_DETAIL) {
        state_ = IvState::POPUP_MAIN;
        state_entered_ms_ = now_ms;
    }
}

bool WatchInterventionManager::TriggerButtonByRole(std::string_view role, int64_t now_ms, const char* input_source) {
    int match_idx = -1;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ != IvState::POPUP_MAIN && state_ != IvState::POPUP_DETAIL) return false;
        for (size_t i = 0; i < current_.buttons.size(); ++i) {
            if (current_.buttons[i].role == role) {
                match_idx = static_cast<int>(i);
                break;
            }
        }
        if (match_idx < 0) {
            if (role == "primary" && !current_.buttons.empty()) match_idx = 0;
            else if (role == "secondary" && current_.buttons.size() >= 2) match_idx = 1;
        }
    }
    if (match_idx < 0) return false;
    return TriggerButtonByIndex(match_idx, now_ms, input_source);
}

bool WatchInterventionManager::TriggerButtonByIndex(int btn_idx, int64_t now_ms, const char* input_source) {
    (void)input_source;
    std::string ws_out;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ != IvState::POPUP_MAIN && state_ != IvState::POPUP_DETAIL) return false;
        if (action_in_flight_) return false;
        if (btn_idx < 0 || static_cast<size_t>(btn_idx) >= current_.buttons.size()) return false;

        const IvButton btn = current_.buttons[btn_idx];
        if (current_from_offline_) {
            // Pure offline parsing self-test mode: transition locally without network
            if (btn.action == "start_breathing" && current_.breathing_guide.present) {
                EnterBreathingLocked(current_.event_id, true, 1, false, now_ms);
            } else if (btn.action == "snooze") {
                ReturnToIdleLocked(true, "offline_snooze");
            } else {
                EnterConfirmedLocked(now_ms);
            }
            return true;
        }

        // Formal online mode: lock current event_id and drive next state STRICTLY from server POST response!
        locked_action_event_id_ = current_.event_id;
        action_in_flight_ = true;
        action_retrying_ = false;
        std::string body = "{\"action\":\"" + JsonEscape(btn.action) + "\"}";
        QueueActionLocked(IvPendingAction{current_.event_id, btn.action, body, 0, 0, 0, 0});

        // Only emit WS backup action when HTTP polling worker is disabled
        if (!poll_enabled_.load(std::memory_order_relaxed) && send_ws_json_) {
            char msg[256];
            std::snprintf(msg, sizeof(msg),
                          "{\"type\":\"watch.popup_action\",\"message_id\":\"watch-%lu\","
                          "\"payload\":{\"event_id\":\"%s\",\"action\":\"%s\"}}",
                          static_cast<unsigned long>(++ws_msg_seq_),
                          JsonEscape(current_.event_id).c_str(),
                          JsonEscape(btn.action).c_str());
            ws_out = msg;
        }
    }
    if (!ws_out.empty() && send_ws_json_) {
        send_ws_json_(ws_out);
    }
    return true;
}

bool WatchInterventionManager::HandleUsbSerialCommand(std::string_view raw_line, int64_t now_ms) {
    // Trim leading/trailing spaces, tabs, CR, LF; ignore empty lines (`README.md` Section 4)
    while (!raw_line.empty() && (raw_line.front() == ' ' || raw_line.front() == '\t' ||
                                 raw_line.front() == '\r' || raw_line.front() == '\n')) {
        raw_line.remove_prefix(1);
    }
    while (!raw_line.empty() && (raw_line.back() == ' ' || raw_line.back() == '\t' ||
                                 raw_line.back() == '\r' || raw_line.back() == '\n')) {
        raw_line.remove_suffix(1);
    }
    if (raw_line.empty()) return false;

    if (raw_line == "1") {
        EmitCameraSerial("INPUT usb_serial  key=1");
        const bool ok = TriggerButtonByRole("primary", now_ms, "usb_serial");
        if (ok) BaizeWatchMode::Get().RequestFullRedraw();
        return true;
    }

    if (raw_line == "2") {
        EmitCameraSerial("INPUT usb_serial  key=2");
        const bool ok = TriggerButtonByRole("secondary", now_ms, "usb_serial");
        if (ok) BaizeWatchMode::Get().RequestFullRedraw();
        return true;
    }

    if (raw_line == "D" || raw_line == "d") {
        EmitCameraSerial("INPUT usb_serial  key=D");
        FlipPopupPage(now_ms);
        BaizeWatchMode::Get().RequestFullRedraw();
        return true;
    }

    if (raw_line == "R" || raw_line == "r") {
        EmitCameraSerial("INPUT usb_serial  key=R");
        bool changed = false;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            // README Section 4: Leave BREATHING_DONE or CONFIRMED back to standby; ignore during 60s breathing!
            if (state_ == IvState::BREATHING_DONE || state_ == IvState::CONFIRMED) {
                standby_dial_enabled_.store(true, std::memory_order_relaxed);
                ReturnToIdleLocked(true, "usb_serial_R");
                changed = true;
            } else if (state_ == IvState::IDLE_WATCHFACE) {
                jog_serial_demo_active_ = false;
                standby_dial_enabled_.store(true, std::memory_order_relaxed);
                UpdateOverlayFlagLocked();
                changed = true;
            }
        }
        if (changed) {
            if (wake_and_enter_watch_) wake_and_enter_watch_();
            BaizeWatchMode::Get().RequestFullRedraw();
        }
        return true;
    }

    // `J 19:15 128` (or `J` default 19:15 128): optional local jogging standby input (`source=serial_demo`)
    if ((raw_line[0] == 'J' || raw_line[0] == 'j') &&
        (raw_line.size() == 1 || raw_line[1] == ' ' || raw_line[1] == '\t')) {
        std::string t_str = "19:15";
        int hr_val = 128;
        if (raw_line.size() > 1) {
            std::string args(raw_line.substr(1));
            char tb[16]{};
            int hv = 0;
            const int n = std::sscanf(args.c_str(), " %15s %d", tb, &hv);
            if (n >= 1 && std::strchr(tb, ':') != nullptr) {
                t_str = tb;
            }
            if (n >= 2 && hv >= 30 && hv <= 240) {
                hr_val = hv;
            }
        }
        bool applied = false;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (state_ != IvState::BREATHING_60S) {
                if (state_ != IvState::IDLE_WATCHFACE) {
                    ReturnToIdleLocked(false, "serial_jog_demo");
                }
                jog_serial_demo_active_ = true;
                jog_time_str_ = t_str;
                jog_hr_bpm_ = hr_val;
                standby_dial_enabled_.store(true, std::memory_order_relaxed);
                UpdateOverlayFlagLocked();
                applied = true;
            }
        }
        if (applied) {
            char log_buf[128];
            std::snprintf(log_buf, sizeof(log_buf),
                          "INPUT usb_serial  key=J  time=%s  hr=%d  source=serial_demo",
                          t_str.c_str(), hr_val);
            EmitCameraSerial(log_buf);
            if (wake_and_enter_watch_) wake_and_enter_watch_();
            BaizeWatchMode::Get().RequestFullRedraw();
        }
        return true;
    }

    // Optional `W` helper to toggle between Slide-14 standby dial and the 3 Luxury Watch Faces
    if (raw_line == "W" || raw_line == "w") {
        bool now_en = false;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (state_ == IvState::IDLE_WATCHFACE) {
                now_en = !standby_dial_enabled_.load(std::memory_order_relaxed);
                standby_dial_enabled_.store(now_en, std::memory_order_relaxed);
                UpdateOverlayFlagLocked();
            }
        }
        BaizeWatchMode::Get().RequestFullRedraw();
        return true;
    }

    return false;
}

bool WatchInterventionManager::OnTouchRelease(int start_x, int start_y, int end_x, int end_y,
                                              int dx, int dy, int max_dist, int dur_ms, int64_t now_ms) {
    (void)start_x;
    (void)start_y;
    if (!HasOverlay()) return false;

    const bool is_tap = (max_dist <= 14 && dur_ms < 750);
    const bool is_hswipe = (std::abs(dx) >= 34 && std::abs(dx) > std::abs(dy));
    const bool is_swipe = (std::abs(dx) >= 24 || std::abs(dy) >= 22);

    const IvState cur_state = GetState();
    if (cur_state == IvState::IDLE_WATCHFACE) {
        // Any horizontal or vertical swipe on Slide-14 standby dial exits back to interactive Watch Mode
        if (is_hswipe || is_swipe) {
            SetStandbyDialEnabled(false);
            return false;
        }
        return true;
    }

    if (cur_state == IvState::POPUP_MAIN || cur_state == IvState::POPUP_DETAIL) {
        if (is_tap) {
            int hit_idx = -1;
            {
                std::lock_guard<std::mutex> lock(mutex_);
                for (size_t i = 0; i < btn_hitbox_count_; ++i) {
                    const auto& hb = btn_hitboxes_[i];
                    if (end_x >= hb.x && end_x <= hb.x + hb.w &&
                        end_y >= hb.y && end_y <= hb.y + hb.h) {
                        hit_idx = hb.index;
                        break;
                    }
                }
            }
            if (hit_idx >= 0) {
                char line[64];
                std::snprintf(line, sizeof(line), "INPUT touch  key=%d", hit_idx + 1);
                EmitCameraSerial(line);
                return TriggerButtonByIndex(hit_idx, now_ms, "touch");
            }
        }
        if (is_swipe) {
            EmitCameraSerial("INPUT touch  key=D");
            FlipPopupPage(now_ms);
            return true;
        }
        return true;
    }

    if (cur_state == IvState::BREATHING_60S) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (breath_awaiting_real_feedback_ && is_tap && end_y >= 136 && end_y <= 176) {
            const char* fb = (end_x < 129) ? "helpful" : (end_x < 191 ? "no_effect" : "unwell");
            const int dur = std::max(1, current_.breathing_guide.duration_sec);
            char body[220];
            std::snprintf(body, sizeof(body),
                          "{\"action\":\"breathing_completed\",\"duration_sec\":%d,"
                          "\"pre_hr_bpm\":%d,\"post_hr_bpm\":%d,\"feedback_result\":\"%s\"}",
                          dur, real_pre_hr_bpm_, real_post_hr_bpm_, fb);
            action_in_flight_ = true;
            locked_action_event_id_ = breath_event_id_;
            QueueActionLocked(IvPendingAction{breath_event_id_, "breathing_completed", body, 0,
                                              real_pre_hr_bpm_, real_post_hr_bpm_, dur});
            breath_awaiting_real_feedback_ = false;
        }
        return true;
    }

    if (cur_state == IvState::BREATHING_DONE || cur_state == IvState::CONFIRMED) {
        if (is_tap || is_swipe) {
            EmitCameraSerial("INPUT touch  key=R");
            std::lock_guard<std::mutex> lock(mutex_);
            ReturnToIdleLocked(true, "touch_return");
            return true;
        }
        return true;
    }

    return true;
}

bool WatchInterventionManager::OnHardwareKey(int key_index, bool long_press, int64_t now_ms) {
    const IvState s = GetState();
    if (s == IvState::IDLE_WATCHFACE) return false;

    if (s == IvState::POPUP_MAIN || s == IvState::POPUP_DETAIL) {
        if (key_index == 1 && !long_press) {
            EmitCameraSerial("INPUT key  key=1");
            const bool ok = TriggerButtonByRole("primary", now_ms, "key");
            if (ok) BaizeWatchMode::Get().RequestFullRedraw();
            return ok;
        }
        if (key_index == 2) {
            if (long_press) {
                EmitCameraSerial("INPUT key  key=D");
                FlipPopupPage(now_ms);
                BaizeWatchMode::Get().RequestFullRedraw();
                return true;
            }
            EmitCameraSerial("INPUT key  key=2");
            const bool ok = TriggerButtonByRole("secondary", now_ms, "key");
            if (ok) BaizeWatchMode::Get().RequestFullRedraw();
            return ok;
        }
    }

    if (s == IvState::BREATHING_DONE || s == IvState::CONFIRMED) {
        if ((key_index == 1 || key_index == 2) && !long_press) {
            EmitCameraSerial("INPUT key  key=R");
            {
                std::lock_guard<std::mutex> lock(mutex_);
                ReturnToIdleLocked(true, "hardware_key_R");
            }
            BaizeWatchMode::Get().RequestFullRedraw();
            return true;
        }
    }
    return false;
}

void WatchInterventionManager::TriggerOfflineScene(int scene_index, int64_t now_ms) {
    if (scene_index < 0) {
        // Restore formal live standby mode cleanly after offline visual self-check
        {
            std::lock_guard<std::mutex> lock(mutex_);
            jog_serial_demo_active_ = false;
            standby_dial_enabled_.store(true, std::memory_order_relaxed);
            ReturnToIdleLocked(false, "offline_restore_live_standby");
        }
        if (wake_and_enter_watch_) wake_and_enter_watch_();
        return;
    }
    if (scene_index == 0) {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            ReturnToIdleLocked(false, "offline_scene0_jogging");
            jog_serial_demo_active_ = true;
            jog_time_str_ = "19:15";
            jog_hr_bpm_ = 128;
            standby_dial_enabled_.store(true, std::memory_order_relaxed);
            UpdateOverlayFlagLocked();
        }
        if (wake_and_enter_watch_) wake_and_enter_watch_();
        return;
    }
    if (scene_index == 4) {
        // Preview the local breathing screen.
        bool has_ev = false;
        IvPopupEvent ev{};
        std::string err;
        if (ParsePollResponseJson(kOfflineMeetingJson, has_ev, ev, err) && has_ev) {
            std::lock_guard<std::mutex> lock(mutex_);
            current_ = ev;
            current_from_offline_ = true;
            standby_dial_enabled_.store(true, std::memory_order_relaxed);
            EnterBreathingLocked(ev.event_id, true, 1, false, now_ms);
        }
        if (wake_and_enter_watch_) wake_and_enter_watch_();
        return;
    }
    if (scene_index == 5) {
        // Preview the local completion screen.
        {
            std::lock_guard<std::mutex> lock(mutex_);
            current_from_offline_ = true;
            standby_dial_enabled_.store(true, std::memory_order_relaxed);
            EnterBreathingDoneLocked(kDemoBreathingCompletionText, 0, 0, now_ms);
        }
        if (wake_and_enter_watch_) wake_and_enter_watch_();
        return;
    }
    if (scene_index == 6) {
        // Offline reference frame 6: `已确认` ("已收到" / "稍后再见")
        {
            std::lock_guard<std::mutex> lock(mutex_);
            current_from_offline_ = true;
            standby_dial_enabled_.store(true, std::memory_order_relaxed);
            EnterConfirmedLocked(now_ms);
        }
        if (wake_and_enter_watch_) wake_and_enter_watch_();
        return;
    }

    const char* raw = (scene_index == 1) ? kOfflineMeetingJson
                    : (scene_index == 2) ? kOfflineMilkTeaJson
                                         : kOfflineGamingJson;
    bool has_ev = false;
    IvPopupEvent ev{};
    std::string err;
    if (ParsePollResponseJson(raw, has_ev, ev, err) && has_ev) {
        IngestPollResult(true, ev, true, "offline_sample", now_ms);
    }
}

void WatchInterventionManager::TriggerLocalBreathingDemo(int speed_scale, bool submit_demo_online, int64_t now_ms) {
    bool need_wake = false;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!current_.breathing_guide.present) {
            bool has_ev = false;
            IvPopupEvent ev{};
            std::string err;
            if (ParsePollResponseJson(kOfflineMeetingJson, has_ev, ev, err) && has_ev) {
                current_ = ev;
                current_from_offline_ = !submit_demo_online;
            }
        }
        standby_dial_enabled_.store(true, std::memory_order_relaxed);
        if (submit_demo_online && current_.is_demo && !current_from_offline_) {
            locked_action_event_id_ = current_.event_id;
            action_in_flight_ = true;
            breath_speed_scale_ = std::clamp(speed_scale, 1, 30);
            breath_local_demo_ = true;
            breath_submit_demo_online_ = true;
            QueueActionLocked(IvPendingAction{current_.event_id, "start_breathing", "{\"action\":\"start_breathing\"}", 0, 0, 0, 0});
        } else {
            EnterBreathingLocked(current_.event_id, true, speed_scale, false, now_ms);
        }
        need_wake = true;
    }
    if (need_wake && wake_and_enter_watch_) wake_and_enter_watch_();
}

bool WatchInterventionManager::IsWsInterventionType(std::string_view type) const {
    return type == "command.watch_popup" || type == "command.light" ||
           type == "watch.ack" || type == "watch.error";
}

void WatchInterventionManager::HandleWsMessage(const cJSON* root) {
    if (!root) return;
    const cJSON* t = cJSON_GetObjectItemCaseSensitive(root, "type");
    if (!cJSON_IsString(t) || !t->valuestring) return;
    const std::string_view type(t->valuestring);

    if (type == "command.watch_popup" || type == "command.light") {
        const cJSON* cid = cJSON_GetObjectItemCaseSensitive(root, "command_id");
        std::string cmd_id = (cJSON_IsString(cid) && cid->valuestring) ? cid->valuestring : "";
        if (!cmd_id.empty() && send_ws_json_) {
            std::string ack = "{\"type\":\"command_ack\",\"command_id\":\"" + JsonEscape(cmd_id) + "\"}";
            send_ws_json_(ack);
        }
        bool duplicate_cmd = false;
        if (!cmd_id.empty()) {
            std::lock_guard<std::mutex> lock(mutex_);
            duplicate_cmd = std::find(seen_ws_cmd_ids_.begin(), seen_ws_cmd_ids_.end(), cmd_id) != seen_ws_cmd_ids_.end();
            if (!duplicate_cmd) {
                seen_ws_cmd_ids_.push_back(cmd_id);
                while (seen_ws_cmd_ids_.size() > kSeenIdCap) seen_ws_cmd_ids_.pop_front();
            }
        }
        if (duplicate_cmd || type == "command.light") {
            return;
        }
        const cJSON* payload = cJSON_GetObjectItemCaseSensitive(root, "payload");
        if (cJSON_IsObject(payload)) {
            IvPopupEvent ev{};
            bool valid_fs = false;
            std::string err;
            if (ParseEventObject(payload, ev, valid_fs, err) && valid_fs) {
                IngestPollResult(true, ev, false, "ws", esp_timer_get_time() / 1000);
            }
        }
        return;
    }

    if (type == "watch.ack") {
        // HTTP POST worker is authoritative for HTTP polling mode; WS ack acts only as backup if no HTTP action queued
        return;
    }

    if (type == "watch.error") {
        const cJSON* code = cJSON_GetObjectItemCaseSensitive(root, "code");
        ESP_LOGW(kTag, "[IV-WS] watch.error code=%d", cJSON_IsNumber(code) ? code->valueint : -1);
    }
}

void WatchInterventionManager::SetPollingEnabled(bool enabled) {
    poll_enabled_.store(enabled, std::memory_order_relaxed);
}

void WatchInterventionManager::StartHttpWorker() {
    if (worker_started_.exchange(true)) return;

    constexpr uint32_t kStackBytes = 8192;
    auto* stack_mem = static_cast<StackType_t*>(
        heap_caps_malloc(kStackBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    auto* tcb_mem = static_cast<StaticTask_t*>(
        heap_caps_malloc(sizeof(StaticTask_t), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
    if (!stack_mem || !tcb_mem) {
        ESP_LOGE(kTag, "[IV-HTTP] Failed to allocate PSRAM worker stack");
        if (stack_mem) heap_caps_free(stack_mem);
        if (tcb_mem) heap_caps_free(tcb_mem);
        worker_started_.store(false);
        return;
    }
    TaskHandle_t h = xTaskCreateStaticPinnedToCore(
        &WatchInterventionManager::HttpWorkerTaskEntry,
        "baize_iv_poll",
        kStackBytes / sizeof(StackType_t),
        this,
        2,
        stack_mem,
        tcb_mem,
        0);
    if (!h) {
        ESP_LOGE(kTag, "[IV-HTTP] xTaskCreateStaticPinnedToCore failed");
        worker_started_.store(false);
    }
}

void WatchInterventionManager::HttpWorkerTaskEntry(void* arg) {
    static_cast<WatchInterventionManager*>(arg)->HttpWorkerLoop();
}

int WatchInterventionManager::PerformHttpRequest(const char* method, const std::string& host, int port,
                                                 const std::string& path, const std::string& dev_id,
                                                 const std::string& dev_key, const std::string& body,
                                                 std::string& out_response, std::string& out_err,
                                                 int64_t* out_http_epoch_sec) {
    out_response.clear();
    out_err.clear();
    if (out_http_epoch_sec) *out_http_epoch_sec = 0;

    char port_str[12];
    std::snprintf(port_str, sizeof(port_str), "%d", port);
    struct addrinfo hints{};
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    struct addrinfo* res = nullptr;
    if (lwip_getaddrinfo(host.c_str(), port_str, &hints, &res) != 0 || !res) {
        out_err = "dns_or_ip_invalid";
        return -1;
    }

    const int sock = lwip_socket(res->ai_family, res->ai_socktype, 0);
    if (sock < 0) {
        lwip_freeaddrinfo(res);
        out_err = "socket_create_failed";
        return -1;
    }

    int flags = lwip_fcntl(sock, F_GETFL, 0);
    lwip_fcntl(sock, F_SETFL, flags | O_NONBLOCK);
    int rc = lwip_connect(sock, res->ai_addr, res->ai_addrlen);
    lwip_freeaddrinfo(res);
    if (rc < 0 && errno != EINPROGRESS) {
        lwip_close(sock);
        out_err = "connect_immediate_fail";
        return -1;
    }
    if (rc != 0) {
        fd_set wfds;
        FD_ZERO(&wfds);
        FD_SET(sock, &wfds);
        struct timeval tv{1, 800000};
        if (lwip_select(sock + 1, nullptr, &wfds, nullptr, &tv) <= 0) {
            lwip_close(sock);
            out_err = "connect_timeout";
            return -1;
        }
        int so_err = 0;
        socklen_t slen = sizeof(so_err);
        if (lwip_getsockopt(sock, SOL_SOCKET, SO_ERROR, &so_err, &slen) < 0 || so_err != 0) {
            lwip_close(sock);
            out_err = "connect_refused";
            return -1;
        }
    }
    lwip_fcntl(sock, F_SETFL, flags & ~O_NONBLOCK);
    struct timeval io_tv{2, 200000};
    lwip_setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &io_tv, sizeof(io_tv));
    lwip_setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &io_tv, sizeof(io_tv));

    std::string req;
    req.reserve(256 + body.size());
    req += method;
    req += " ";
    req += path;
    req += " HTTP/1.1\r\nHost: ";
    req += host;
    req += ":";
    req += port_str;
    req += "\r\nX-Device-Id: ";
    req += dev_id;
    req += "\r\nX-Device-Key: ";
    req += dev_key;
    req += "\r\nAccept: application/json\r\nConnection: close\r\n";
    if (!body.empty() || std::strcmp(method, "POST") == 0) {
        req += "Content-Type: application/json\r\nContent-Length: ";
        req += std::to_string(body.size());
        req += "\r\n";
    }
    req += "\r\n";
    req += body;

    size_t sent = 0;
    while (sent < req.size()) {
        const int n = lwip_send(sock, req.data() + sent, req.size() - sent, 0);
        if (n <= 0) {
            lwip_close(sock);
            out_err = "send_failed";
            return -1;
        }
        sent += static_cast<size_t>(n);
    }

    std::string raw;
    raw.reserve(1024);
    char chunk[512];
    while (raw.size() < 16384) {
        const int n = lwip_recv(sock, chunk, sizeof(chunk), 0);
        if (n > 0) {
            raw.append(chunk, static_cast<size_t>(n));
        } else if (n == 0) {
            break;
        } else {
            lwip_close(sock);
            out_err = "recv_timeout";
            return -1;
        }
    }
    lwip_close(sock);

    const size_t hdr_end = raw.find("\r\n\r\n");
    if (hdr_end == std::string::npos) {
        out_err = "headers_truncated";
        return -1;
    }

    int status_code = -1;
    if (raw.size() >= 12 && raw.compare(0, 5, "HTTP/") == 0) {
        const size_t sp = raw.find(' ');
        if (sp != std::string::npos && sp + 4 <= hdr_end) {
            status_code = std::atoi(raw.c_str() + sp + 1);
        }
    }
    if (status_code <= 0) {
        out_err = "bad_status_line";
        return -1;
    }

    const std::string_view raw_headers(raw.data(), hdr_end);
    if (out_http_epoch_sec) {
        *out_http_epoch_sec = ParseHttpDateHeaderUtc(raw_headers);
    }

    std::string headers_lower(raw_headers);
    for (char& c : headers_lower) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    const std::string payload_part = raw.substr(hdr_end + 4);

    const size_t cl_pos = headers_lower.find("content-length:");
    if (cl_pos != std::string::npos) {
        const long expected_len = std::strtol(headers_lower.c_str() + cl_pos + 15, nullptr, 10);
        if (expected_len >= 0) {
            if (static_cast<long>(payload_part.size()) < expected_len) {
                out_err = "body_truncated_below_content_length";
                return -1;
            }
            out_response = payload_part.substr(0, static_cast<size_t>(expected_len));
            return status_code;
        }
    }

    if (headers_lower.find("transfer-encoding: chunked") != std::string::npos ||
        headers_lower.find("transfer-encoding:chunked") != std::string::npos) {
        size_t p = 0;
        std::string decoded;
        bool saw_zero_chunk = false;
        while (p < payload_part.size()) {
            const size_t crlf = payload_part.find("\r\n", p);
            if (crlf == std::string::npos) break;
            char* endp = nullptr;
            const unsigned long csize = std::strtoul(payload_part.c_str() + p, &endp, 16);
            if (endp == payload_part.c_str() + p) break;
            p = crlf + 2;
            if (csize == 0) {
                saw_zero_chunk = true;
                break;
            }
            if (p + csize + 2 > payload_part.size()) {
                out_err = "chunked_body_truncated";
                return -1;
            }
            decoded.append(payload_part.data() + p, csize);
            p += csize + 2;
        }
        if (!saw_zero_chunk) {
            out_err = "chunked_missing_terminator";
            return -1;
        }
        out_response.swap(decoded);
        return status_code;
    }

    out_response = payload_part;
    return status_code;
}

void WatchInterventionManager::HttpWorkerLoop() {
    static constexpr int kBackoffStepsMs[4] = {1000, 2000, 4000, 8000};
    int backoff_idx = -1;
    bool was_online = false;
    bool health_checked = false;

    while (true) {
        if (!poll_enabled_.load(std::memory_order_relaxed) || !IsWifiStaIpReady()) {
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }

        IvNetConfig snap;
        bool has_action = false;
        IvPendingAction act;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            snap = cfg_;
            if (!action_queue_.empty()) {
                has_action = true;
                act = action_queue_.front();
            }
        }

        if (snap.server_ip.empty() || snap.port <= 0 || snap.device_id.empty() || snap.device_key.empty()) {
            vTaskDelay(pdMS_TO_TICKS(1500));
            continue;
        }

        std::string resp;
        std::string net_err;
        int64_t hdr_epoch = 0;

        // README Section 3.4: Check `GET /health` once before authenticated polling
        if (!health_checked) {
            const int hcode = PerformHttpRequest("GET", snap.server_ip, snap.port, "/health",
                                                 snap.device_id, snap.device_key, "", resp, net_err, &hdr_epoch);
            if (hcode == 200) {
                health_checked = true;
                if (hdr_epoch > 1700000000) {
                    std::lock_guard<std::mutex> lock(mutex_);
                    http_synced_epoch_sec_ = hdr_epoch;
                    http_synced_mono_ms_ = esp_timer_get_time() / 1000;
                }
                char hline[128];
                std::snprintf(hline, sizeof(hline), "HEALTH 200  server=%s:%d", snap.server_ip.c_str(), snap.port);
                EmitCameraSerial(hline);
            }
        }

        // 1. Prioritize pending user action POST with identical retry payload on network timeout
        if (has_action) {
            const std::string path = "/api/v1/interventions/" + act.event_id + "/action";
            const int code = PerformHttpRequest("POST", snap.server_ip, snap.port, path,
                                                snap.device_id, snap.device_key, act.body_json,
                                                resp, net_err, &hdr_epoch);
            const std::string id8 = Last8Id(act.event_id);

            if (code < 0 || code >= 500) {
                backoff_idx = std::min(3, backoff_idx + 1);
                const int wait_ms = kBackoffStepsMs[backoff_idx];
                {
                    std::lock_guard<std::mutex> lock(mutex_);
                    action_retrying_ = true;
                }
                BaizeWatchMode::Get().RequestFullRedraw();
                char eline[160];
                std::snprintf(eline, sizeof(eline), "POST  ERR  id=%s  action=%s  reason=%s  retry_ms=%d",
                              id8.c_str(), act.action.c_str(), net_err.c_str(), wait_ms);
                EmitCameraSerial(eline);
                vTaskDelay(pdMS_TO_TICKS(wait_ms));
                continue;
            }

            backoff_idx = -1;
            const int64_t now_ms = esp_timer_get_time() / 1000;

            if (code == 200) {
                cJSON* root = cJSON_ParseWithLength(resp.data(), resp.size());
                const cJSON* bcode = root ? cJSON_GetObjectItemCaseSensitive(root, "code") : nullptr;
                const cJSON* data = root ? cJSON_GetObjectItemCaseSensitive(root, "data") : nullptr;
                if (cJSON_IsNumber(bcode) && bcode->valueint == 0 && cJSON_IsObject(data)) {
                    const cJSON* st = cJSON_GetObjectItemCaseSensitive(data, "status");
                    const cJSON* ct = cJSON_GetObjectItemCaseSensitive(data, "completion_text");
                    const cJSON* hd = cJSON_GetObjectItemCaseSensitive(data, "hr_delta_bpm");
                    const cJSON* du = cJSON_GetObjectItemCaseSensitive(data, "duration_sec");
                    const char* st_s = (cJSON_IsString(st) && st->valuestring) ? st->valuestring : "";

                    if (std::strcmp(st_s, "accepted") == 0) {
                        char pline[128];
                        std::snprintf(pline, sizeof(pline), "POST  200  id=%s  status=accepted", id8.c_str());
                        EmitCameraSerial(pline);
                        std::lock_guard<std::mutex> lock(mutex_);
                        const int sp_scale = (breath_local_demo_ && breath_submit_demo_online_)
                            ? std::max(1, breath_speed_scale_) : 1;
                        EnterBreathingLocked(act.event_id, breath_local_demo_, sp_scale,
                                             breath_submit_demo_online_, now_ms);
                    } else if (std::strcmp(st_s, "completed") == 0) {
                        const int delta_i = cJSON_IsNumber(hd) ? static_cast<int>(std::lround(hd->valuedouble))
                                                               : (act.pre_hr_bpm - act.post_hr_bpm);
                        const int dur_i = cJSON_IsNumber(du) ? du->valueint : act.duration_sec;
                        char pline[160];
                        std::snprintf(pline, sizeof(pline),
                                      "POST  200  id=%s  status=completed  delta=%+d  duration=%d",
                                      id8.c_str(), delta_i, dur_i);
                        EmitCameraSerial(pline);

                        std::string comp;
                        if (cJSON_IsString(ct) && ct->valuestring) ExtractCleanUtf8(ct->valuestring, 96, comp);
                        std::lock_guard<std::mutex> lock(mutex_);
                        const int pre = act.pre_hr_bpm > 0 ? act.pre_hr_bpm : real_pre_hr_bpm_;
                        const int post = act.post_hr_bpm > 0 ? act.post_hr_bpm : real_post_hr_bpm_;
                        EnterBreathingDoneLocked(comp, pre, post, now_ms);
                    } else if (std::strcmp(st_s, "dismissed") == 0) {
                        char pline[128];
                        std::snprintf(pline, sizeof(pline), "POST  200  id=%s  status=dismissed", id8.c_str());
                        EmitCameraSerial(pline);

                        std::lock_guard<std::mutex> lock(mutex_);
                        if (act.action == "snooze") {
                            ReturnToIdleLocked(true, "server_snooze_dismissed");
                        } else {
                            EnterConfirmedLocked(now_ms);
                        }
                    } else {
                        std::lock_guard<std::mutex> lock(mutex_);
                        action_in_flight_ = false;
                        action_retrying_ = false;
                    }
                    BaizeWatchMode::Get().RequestFullRedraw();
                } else {
                    std::lock_guard<std::mutex> lock(mutex_);
                    action_in_flight_ = false;
                    action_retrying_ = false;
                }
                if (root) cJSON_Delete(root);
            } else {
                // Explicit business rejection (401/403/404/409/422): stop invalid retries & print reason on serial
                const char* hint = (code == 401) ? "check_device_headers"
                                 : (code == 403) ? "check_device_binding"
                                 : (code == 404) ? "not_found_or_reseeded"
                                 : (code == 409) ? "already_handled_or_expired"
                                 : (code == 422) ? "invalid_action_or_hr_fields"
                                                 : "rejected";
                char rline[160];
                std::snprintf(rline, sizeof(rline), "POST  %d  id=%s  action=%s  reason=%s",
                              code, id8.c_str(), act.action.c_str(), hint);
                EmitCameraSerial(rline);

                std::lock_guard<std::mutex> lock(mutex_);
                action_in_flight_ = false;
                action_retrying_ = false;
                locked_action_event_id_.clear();
                if (code == 404 || code == 409) {
                    ReturnToIdleLocked(true, hint);
                }
                BaizeWatchMode::Get().RequestFullRedraw();
            }

            {
                std::lock_guard<std::mutex> lock(mutex_);
                if (!action_queue_.empty() &&
                    action_queue_.front().event_id == act.event_id &&
                    action_queue_.front().action == act.action) {
                    action_queue_.pop_front();
                }
            }
            vTaskDelay(pdMS_TO_TICKS(120));
            continue;
        }

        // 2. Non-blocking 1200ms HTTP Poll: GET /api/v1/interventions/esp32/poll
        if (is_device_sleeping_ && is_device_sleeping_()) {
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }
        const int64_t t0_ms = esp_timer_get_time() / 1000;
        const int code = PerformHttpRequest("GET", snap.server_ip, snap.port,
                                            "/api/v1/interventions/esp32/poll",
                                            snap.device_id, snap.device_key, "",
                                            resp, net_err, &hdr_epoch);
        if (code < 0 || code >= 500) {
            backoff_idx = std::min(3, backoff_idx + 1);
            const int wait_ms = kBackoffStepsMs[backoff_idx];
            if (was_online || backoff_idx == 0) {
                char oline[144];
                std::snprintf(oline, sizeof(oline), "POLL  ERR  reason=%s  backoff_ms=%d",
                              net_err.c_str(), wait_ms);
                EmitCameraSerial(oline);
            }
            was_online = false;
            {
                std::lock_guard<std::mutex> lock(mutex_);
                poll_http_ok_ = false;
                last_logged_poll_key_.clear();
            }
            vTaskDelay(pdMS_TO_TICKS(wait_ms));
            continue;
        }

        if (!was_online) {
            was_online = true;
        }
        backoff_idx = -1;

        if (code == 200) {
            {
                std::lock_guard<std::mutex> lock(mutex_);
                poll_http_ok_ = true;
                if (hdr_epoch > 1700000000) {
                    http_synced_epoch_sec_ = hdr_epoch;
                    http_synced_mono_ms_ = esp_timer_get_time() / 1000;
                }
            }
            bool has_ev = false;
            IvPopupEvent ev{};
            std::string parse_err;
            if (ParsePollResponseJson(resp, has_ev, ev, parse_err)) {
                const IvState prev_s = GetState();
                const std::string prev_id = GetActiveEventId();
                IngestPollResult(has_ev, ev, false, "http_poll", esp_timer_get_time() / 1000);
                if (GetState() != prev_s || GetActiveEventId() != prev_id) {
                    BaizeWatchMode::Get().RequestFullRedraw();
                }
            } else {
                ESP_LOGW(kTag, "[IV-POLL] JSON parse/truncation rejected (%s, bytes=%u) -> keep current state",
                         parse_err.c_str(), static_cast<unsigned>(resp.size()));
            }
        } else if (code == 401 || code == 403) {
            backoff_idx = std::min(3, backoff_idx + 1);
            const int wait_ms = kBackoffStepsMs[backoff_idx];
            if (last_logged_poll_key_ != "auth_err") {
                last_logged_poll_key_ = "auth_err";
                char aline[128];
                std::snprintf(aline, sizeof(aline), "POLL  %d  reason=%s",
                              code, code == 401 ? "check_device_headers" : "check_device_binding");
                EmitCameraSerial(aline);
            }
            vTaskDelay(pdMS_TO_TICKS(wait_ms));
            continue;
        }

        const int64_t elapsed_ms = (esp_timer_get_time() / 1000) - t0_ms;
        const int64_t sleep_ms = std::max<int64_t>(200, snap.poll_interval_ms - elapsed_ms);
        vTaskDelay(pdMS_TO_TICKS(static_cast<uint32_t>(sleep_ms)));
    }
}

}  // namespace baize_watch
