// BaiZe Watch Mode wiring v1
// ============================================================================
// Application — Demo Round extensions (separate TU, same class):
//   1. KEY3 short-press on-demand PC screen-mirror handshake (baize.screen_mirror / _ack lifecycle)
//   2. "腕上星晷" QMI8658 gravity five-emotion star watch face (enter/exit, gesture & IMU isolation,
//      L3 stars_sync + NVS offline cache + preset six-color fillers, RTC time sync, ♥ capsule)
// ============================================================================
#include "application.h"
#include "screen_input.h"
#include "watch_mode/baize_watch_mode.h"
#include "board.h"
#include "display.h"
#include "settings.h"
#include "baize_sdcard.h"
#include "baize_screen_mirror.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <nvs.h>
#include <cJSON.h>
#include <sys/time.h>

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <ctime>

#define TAG "BaizeDemo"

namespace {

struct StarColorInfo {
    const char* code;
    const char* name_cn;
};

constexpr StarColorInfo kStarColorTable[6] = {
    {"danzhu", "丹朱"},    // 喜
    {"hupo", "琥珀"},      // 思
    {"shuangyue", "霜月"}, // 忧
    {"cangdai", "苍黛"},   // 怒
    {"xuanming", "玄冥"},  // 恐
    {"wenyu", "温玉"},     // 和
};

int ColorIndexOf(const std::string& code) {
    for (int i = 0; i < 6; ++i) {
        if (code == kStarColorTable[i].code) return i;
    }
    return 5;
}

struct PresetStar {
    const char* color;
    const char* symbol;
    const char* host;
    const char* title;
    int r;
};

// Six-color Guofeng demo memory stars (shown only to top the dial up to 18 beads when real L3 stars < 14)
constexpr PresetStar kPresetStars[18] = {
    {"danzhu", "qinglong", "角", "晨读一页得新知", 6},
    {"hupo", "xuanwu", "斗", "深夜复盘思绪长", 5},
    {"shuangyue", "xuanwu", "虚", "秋雨夜里的想念", 6},
    {"cangdai", "qinglong", "房", "据理力争终释然", 5},
    {"xuanming", "baihu", "昴", "答辩前夜定心丸", 7},
    {"wenyu", "xuanwu", "室", "秋夜答辩终落定", 7},
    {"danzhu", "zhuque", "星", "老友重逢共饮茶", 7},
    {"hupo", "baihu", "娄", "慢下来想清楚的事", 6},
    {"shuangyue", "baihu", "毕", "离家远行的不舍", 5},
    {"cangdai", "baihu", "参", "被误解后的冷静", 6},
    {"xuanming", "xuanwu", "危", "体检报告前忐忑", 5},
    {"wenyu", "xuanwu", "壁", "陈皮暖饮贺收官", 6},
    {"danzhu", "zhuque", "翼", "社团演出圆满谢幕", 5},
    {"hupo", "zhuque", "井", "午后读书偶得", 7},
    {"shuangyue", "xuanwu", "女", "一封未寄出的信", 7},
    {"cangdai", "qinglong", "氐", "排队插曲一笑而过", 7},
    {"xuanming", "qinglong", "尾", "第一次独自远行", 6},
    {"wenyu", "qinglong", "心", "和家人视频的温暖", 5},
};

constexpr int kMinRealBeforeFill = 14;
constexpr int kFillTarget = 18;
constexpr int kMaxWatchStars = 20;

std::string JsonStr(const cJSON* obj, const char* key) {
    const cJSON* it = cJSON_GetObjectItem(obj, key);
    return (cJSON_IsString(it) && it->valuestring) ? std::string(it->valuestring) : std::string();
}

int JsonInt(const cJSON* obj, const char* key, int dflt) {
    const cJSON* it = cJSON_GetObjectItem(obj, key);
    return cJSON_IsNumber(it) ? it->valueint : dflt;
}

bool JsonBool(const cJSON* obj, const char* key, bool dflt) {
    const cJSON* it = cJSON_GetObjectItem(obj, key);
    if (cJSON_IsBool(it)) return cJSON_IsTrue(it);
    return dflt;
}

std::string Utf8Truncate(const std::string& s, size_t max_bytes) {
    if (s.size() <= max_bytes) return s;
    size_t pos = max_bytes;
    while (pos > 0 && (static_cast<unsigned char>(s[pos]) & 0xC0) == 0x80) --pos;
    return s.substr(0, pos);
}

} // namespace

// ---------------------------------------------------------------------------
// 1. KEY3 short-press PC screen mirror
// ---------------------------------------------------------------------------
std::string Application::ResolveMirrorUdpHost() const {
    Settings ws("websocket", false);
    std::string url = ws.GetString("url", CONFIG_BAIZE_WS_URL);
    if (url.empty()) url = CONFIG_BAIZE_WS_URL;
    size_t p = url.find("://");
    std::string rest = (p == std::string::npos) ? url : url.substr(p + 3);
    size_t end = rest.find_first_of(":/");
    std::string host = (end == std::string::npos) ? rest : rest.substr(0, end);
    return host.empty() ? std::string("192.168.137.1") : host;
}

void Application::OnKey3ShortPressMirror(const char* source) {
    std::string src = source ? source : "key3";
    WakeScreenFromDarkSleep("key3_mirror");
    TouchUserActivity();
    Schedule([this, src]() {
        auto disp = Board::GetInstance().GetDisplay();
        int st = mirror_state_.load();
        int64_t now_ms = esp_timer_get_time() / 1000;
        if (st == 2) {
            StopScreenMirror(src == "key3" ? "key3_stop" : "debug_stop", true, true);
            return;
        }
        if (st == 1 && now_ms - mirror_request_ms_ < 3000) {
            ESP_LOGI(TAG, "[MIRROR] request already in flight, ignoring duplicate KEY3");
            return;
        }
        if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
            mirror_state_.store(0);
            if (disp) disp->ShowBaizeHintToast("网关未连接 · 暂无法投屏", 2000, true);
            ESP_LOGW(TAG, "[MIRROR] KEY3 request ignored: L2 WebSocket offline (0 UDP)");
            return;
        }
        mirror_state_.store(1);
        mirror_request_ms_ = now_ms;
        mirror_requests_++;
        char buf[200];
        snprintf(buf, sizeof(buf),
                 "{\"type\":\"baize.screen_mirror\",\"action\":\"request_start\",\"source\":\"%s\","
                 "\"width\":320,\"height\":240,\"pixel\":\"rgb565le_rle\",\"udp_max\":1400}",
                 src.c_str());
        protocol_->SendJsonText(buf);
        ESP_LOGI(TAG, "[MIRROR->L2] baize.screen_mirror request_start (source=%s, #%lu) | UDP packets so far=%lu",
                 src.c_str(), (unsigned long)mirror_requests_,
                 (unsigned long)BaizeScreenMirror::GetInstance().GetStats().packets);
    });
}

void Application::HandleScreenMirrorAck(const cJSON* root) {
    bool accepted = JsonBool(root, "accepted", false);
    bool force_key = JsonBool(root, "force_key", false);
    int port = JsonInt(root, "udp_port", 8766);
    std::string reason = JsonStr(root, "reason");
    std::string host_override = JsonStr(root, "udp_host");
    Schedule([this, accepted, force_key, port, reason, host_override]() {
        auto disp = Board::GetInstance().GetDisplay();
        if (accepted) {
            if (mirror_state_.load() == 2) {
                if (force_key) {
                    BaizeScreenMirror::GetInstance().RequestKeyFrame();
                }
                return;
            }
            std::string host = host_override.empty() ? ResolveMirrorUdpHost() : host_override;
            bool ok = BaizeScreenMirror::GetInstance().Start(host, static_cast<uint16_t>(port > 0 ? port : 8766));
            if (ok) {
                mirror_state_.store(2);
                if (disp) {
                    disp->SetBaizeMirrorIndicator(true);
                    disp->ShowBaizeHintToast("已开启电脑投屏", 1200, false);
                }
                ESP_LOGI(TAG, "[MIRROR-ACK] accepted -> streaming RGB565 dirty strips to %s:%d", host.c_str(), port);
            } else {
                mirror_state_.store(0);
                if (disp) disp->ShowBaizeHintToast("投屏启动失败", 1500, true);
                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendJsonText("{\"type\":\"baize.screen_mirror\",\"action\":\"stop\",\"reason\":\"start_failed\"}");
                }
            }
            return;
        }
        if (reason == "viewer_not_open") {
            mirror_state_.store(0);
            if (disp) disp->ShowBaizeHintToast("请先在电脑打开投屏页", 2000, true);
            ESP_LOGI(TAG, "[MIRROR-ACK] rejected (viewer_not_open) -> NOT streaming (0 bandwidth/CPU, UDP packets=%lu)",
                     (unsigned long)BaizeScreenMirror::GetInstance().GetStats().packets);
            return;
        }
        if (mirror_state_.load() != 0) {
            StopScreenMirror(reason.empty() ? "l2_rejected" : reason.c_str(), false, false);
            if (disp) {
                disp->ShowBaizeHintToast(reason == "viewer_closed" ? "电脑投屏页已关闭" : "画面共享已结束", 1200, false);
            }
        }
        ESP_LOGI(TAG, "[MIRROR-ACK] accepted=false reason=%s -> mirror OFF", reason.c_str());
    });
}

void Application::StopScreenMirror(const char* reason, bool notify_l2, bool show_toast) {
    int prev = mirror_state_.exchange(0);
    BaizeScreenMirror::GetInstance().Stop(reason);
    auto disp = Board::GetInstance().GetDisplay();
    if (disp) {
        disp->SetBaizeMirrorIndicator(false);
        if (show_toast && prev != 0) {
            disp->ShowBaizeHintToast("已停止画面共享", 1200, false);
        }
    }
    if (notify_l2 && protocol_ && protocol_->IsAudioChannelOpened()) {
        char buf[120];
        snprintf(buf, sizeof(buf), "{\"type\":\"baize.screen_mirror\",\"action\":\"stop\",\"reason\":\"%s\"}",
                 reason ? reason : "stop");
        protocol_->SendJsonText(buf);
    }
    ESP_LOGI(TAG, "[MIRROR] stopped (reason=%s, prev_state=%d, notify_l2=%d)", reason ? reason : "-", prev, (int)notify_l2);
}

// ---------------------------------------------------------------------------
// 2. "腕上星晷" watch face
// ---------------------------------------------------------------------------


bool Application::ReadWatchScreenImu(float& sx, float& sy, float& sz) {
    float ax = 0, ay = 0, az = 1;
    uint32_t seq = 0;
    if (!baize_sensors_.GetLatestAccel(ax, ay, az, seq)) {
        return false;
    }
    const auto screen = baize_input::ProjectWatchGravity(ax, ay, watch_axis_map_);
    sx = screen.x;
    sy = screen.y;
    sz = az;
    return true;
}

void Application::CalibrateWatchGravity() {
    auto disp = Board::GetInstance().GetDisplay();
    float ax = 0, ay = 0, az = 1;
    uint32_t seq = 0;
    if (!baize_sensors_.GetLatestAccel(ax, ay, az, seq)) return;
    float planar = std::sqrt(ax * ax + ay * ay);
    if (planar < 0.35f) {
        if (disp) disp->ShowBaizeWatchCapsule("请把表盘竖起(下边朝地)再长按校准", 2500);
        ESP_LOGI(TAG, "[WATCH-CALIB] skipped: board too flat (planar=%.2fg)", planar);
        return;
    }
    const int saved = watch_axis_map_;
    int best = saved;
    float best_sy = -planar;
    for (int rotation = 0; rotation < 4; ++rotation) {
        const int code = (saved & 4) | rotation;
        const float sy = baize_input::ProjectWatchGravity(ax, ay, code).y;
        if (sy > best_sy) {
            best_sy = sy;
            best = code;
        }
    }
    watch_axis_map_ = best;
    baize_watch::BaizeWatchMode::Get().SetOrientation(best);
    nvs_handle_t h;
    if (nvs_open("baize", NVS_READWRITE, &h) == ESP_OK) {
        nvs_set_i32(h, "watch_axis", watch_axis_map_);
        nvs_commit(h);
        nvs_close(h);
    }
    if (disp) disp->ShowBaizeWatchCapsule("重力方向已校准 ✓", 2000);
    ESP_LOGI(TAG, "[WATCH-CALIB] raw=(%.3f,%.3f,%.3f)g -> axis_map %d -> %d (screen_down=%.2fg) persisted NVS",
             ax, ay, az, saved, best, best_sy);
}

void Application::RefreshWatchClockAndHeart() {
    auto disp = Board::GetInstance().GetDisplay();
    if (!disp || !watch_active_.load()) return;
    time_t now = time(nullptr);
    struct tm lt = {};
    localtime_r(&now, &lt);
    bool valid = has_server_time_ || (lt.tm_year + 1900) >= 2025;
    disp->SetBaizeWatchClock(lt.tm_hour, lt.tm_min, valid);

    BaizeBiometricsSnapshot bio = baize_sensors_.GetLatestBiometrics();
    int bpm = 0;
    bool live = false;
    if (sim_pulse_mode_ == 2) {
        bpm = sim_pulse_bpm_;
        live = true;
    } else if (bio.finger_detected && bio.valid && bio.heart_rate_bpm > 0) {
        bpm = bio.heart_rate_bpm;
        live = true;
    } else {
        BaizeBiometricsSnapshot fresh = baize_sensors_.GetFreshOrLiveBiometrics(10 * 60 * 1000);
        if (fresh.valid && fresh.heart_rate_bpm > 0) {
            bpm = fresh.heart_rate_bpm;
        }
    }
    disp->SetBaizeWatchHeart(bpm, live);
}

void Application::HandleTimeSync(const cJSON* root) {
    const cJSON* ep = cJSON_GetObjectItem(root, "epoch_ms");
    if (!cJSON_IsNumber(ep)) return;
    double epoch_ms = ep->valuedouble;
    std::string tz = JsonStr(root, "tz");
    if (tz.empty()) tz = "CST-8";
    struct timeval tv;
    tv.tv_sec = static_cast<time_t>(epoch_ms / 1000.0);
    tv.tv_usec = static_cast<suseconds_t>(std::fmod(epoch_ms, 1000.0) * 1000.0);
    settimeofday(&tv, nullptr);
    setenv("TZ", tz.c_str(), 1);
    tzset();
    has_server_time_ = true;
    time_t now = time(nullptr);
    struct tm lt = {};
    localtime_r(&now, &lt);
    std::string real_term = BaizeSdCard::ResolveCurrentSolarTermCode();
    ESP_LOGI(TAG, "[TIME-SYNC] RTC synced from L2: %04d-%02d-%02d %02d:%02d:%02d (TZ=%s, solar_term=%s)",
             lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, lt.tm_hour, lt.tm_min, lt.tm_sec,
             tz.c_str(), real_term.c_str());
    Schedule([this, real_term]() {
        RefreshWatchClockAndHeart();
        if (solar_term_auto_ && !solar_term_manual_pin_ && !real_term.empty()) {
            bool changed = (real_term != solar_term_);
            ApplySkinAndSolarTerm("", real_term, -1, changed);
        }
    });
}

void Application::HandleStarsSync(const cJSON* root, bool from_cache) {
    const cJSON* arr = cJSON_GetObjectItem(root, "stars");
    if (!cJSON_IsArray(arr)) return;
    std::vector<WatchStarEntry> parsed;
    int n = cJSON_GetArraySize(arr);
    for (int i = 0; i < n && static_cast<int>(parsed.size()) < kMaxWatchStars; ++i) {
        const cJSON* s = cJSON_GetArrayItem(arr, i);
        if (!cJSON_IsObject(s)) continue;
        WatchStarEntry e;
        e.color = JsonStr(s, "color");
        if (e.color.empty()) e.color = JsonStr(s, "c");
        e.four_symbol = JsonStr(s, "four_symbol");
        if (e.four_symbol.empty()) e.four_symbol = JsonStr(s, "s");
        e.star_host = JsonStr(s, "star_host");
        if (e.star_host.empty()) e.star_host = JsonStr(s, "h");
        e.title = JsonStr(s, "title");
        if (e.title.empty()) e.title = JsonStr(s, "t");
        e.radius = std::clamp(JsonInt(s, "r", 6), 5, 7);
        e.demo = JsonBool(s, "demo", false) || JsonBool(s, "d", false);
        if (e.color.empty()) e.color = "wenyu";
        parsed.push_back(std::move(e));
    }
    std::string src = from_cache ? "nvs_cache" : JsonStr(root, "source");
    if (src.empty()) src = "l3";

    const bool titles_verified = !from_cache && JsonBool(root, "titles_verified", false);
    auto apply = [this, parsed = std::move(parsed), from_cache, src, titles_verified]() mutable {
        // Real stars first, then demo fillers; top up to 18 with built-in six-color presets if real < 14
        std::vector<WatchStarEntry> real, demo;
        for (auto& e : parsed) {
            (e.demo ? demo : real).push_back(e);
        }
        int prev_real = watch_real_star_count_;
        std::vector<WatchStarEntry> merged = real;
        if (static_cast<int>(real.size()) < kMinRealBeforeFill) {
            for (auto& d : demo) {
                if (static_cast<int>(merged.size()) >= kFillTarget) break;
                merged.push_back(d);
            }
            for (int i = 0; static_cast<int>(merged.size()) < kFillTarget && i < 18; ++i) {
                bool exists = false;
                for (const auto& m : merged) {
                    if (m.title == kPresetStars[i].title) {
                        exists = true;
                        break;
                    }
                }
                if (exists) continue;
                WatchStarEntry p;
                p.color = kPresetStars[i].color;
                p.four_symbol = kPresetStars[i].symbol;
                p.star_host = kPresetStars[i].host;
                p.title = kPresetStars[i].title;
                p.radius = kPresetStars[i].r;
                p.demo = true;
                merged.push_back(p);
            }
        }
        if (merged.size() > static_cast<size_t>(kMaxWatchStars)) merged.resize(kMaxWatchStars);
        watch_stars_ = std::move(merged);
        watch_real_star_count_ = static_cast<int>(real.size());
        watch_stars_source_ = src;

        if (titles_verified) {
            // Cache bead appearance for offline use; only demo captions are retained.
            size_t keep = std::min<size_t>(real.size() + demo.size(), static_cast<size_t>(kMaxWatchStars));
            std::vector<WatchStarEntry> all = real;
            all.insert(all.end(), demo.begin(), demo.end());
            while (keep > 0) {
                cJSON* out = cJSON_CreateObject();
                cJSON* a = cJSON_AddArrayToObject(out, "stars");
                for (size_t i = 0; i < keep && i < all.size(); ++i) {
                    cJSON* o = cJSON_CreateObject();
                    cJSON_AddStringToObject(o, "c", all[i].color.c_str());
                    cJSON_AddNumberToObject(o, "r", all[i].radius);
                    if (all[i].demo) {
                        cJSON_AddBoolToObject(o, "d", true);
                        cJSON_AddStringToObject(o, "s", all[i].four_symbol.c_str());
                        cJSON_AddStringToObject(o, "h", all[i].star_host.c_str());
                        cJSON_AddStringToObject(o, "t", Utf8Truncate(all[i].title, 36).c_str());
                    }
                    cJSON_AddItemToArray(a, o);
                }
                char* txt = cJSON_PrintUnformatted(out);
                cJSON_Delete(out);
                if (txt == nullptr) break;
                size_t len = strlen(txt);
                if (len < 3800) {
                    static std::string s_last_cached_stars;
                    if (s_last_cached_stars != txt) {
                        nvs_handle_t h;
                        if (nvs_open("baize", NVS_READWRITE, &h) == ESP_OK) {
                            std::string existing;
                            size_t ex_len = 0;
                            bool same = false;
                            if (nvs_get_str(h, "watch_stars", nullptr, &ex_len) == ESP_OK && ex_len == len + 1) {
                                existing.resize(ex_len);
                                if (nvs_get_str(h, "watch_stars", existing.data(), &ex_len) == ESP_OK &&
                                    std::memcmp(existing.data(), txt, len) == 0) {
                                    same = true;
                                }
                            }
                            if (!same) {
                                esp_err_t err = nvs_set_str(h, "watch_stars", txt);
                                if (err == ESP_OK) nvs_commit(h);
                                ESP_LOGI(TAG, "[STARS-CACHE] %u stars cached to NVS 'watch_stars' (%u B, err=%d)",
                                         (unsigned)keep, (unsigned)len, (int)err);
                            }
                            nvs_close(h);
                            s_last_cached_stars.assign(txt, len);
                        }
                    }
                    cJSON_free(txt);
                    break;
                }
                cJSON_free(txt);
                --keep;
            }
        }
        int real_now = watch_real_star_count_;
        ESP_LOGI(TAG, "[STARS-SYNC] source=%s real=%d (prev=%d) demo_fill=%d total=%u%s",
                 watch_stars_source_.c_str(), real_now, prev_real,
                 static_cast<int>(watch_stars_.size()) - real_now, (unsigned)watch_stars_.size(),
                 (watch_active_.load() && real_now > prev_real) ? " -> new bead(s) drop into the live dial" : "");
        PushWatchStarsToDisplay(titles_verified);
    };
    if (from_cache) {
        apply();
    } else {
        Schedule(std::move(apply));
    }
}

void Application::LoadWatchStarsCache() {
    nvs_handle_t h;
    std::string txt;
    int32_t axis = watch_axis_map_;
    if (nvs_open("baize", NVS_READONLY, &h) == ESP_OK) {
        size_t len = 0;
        if (nvs_get_str(h, "watch_stars", nullptr, &len) == ESP_OK && len > 1 && len < 4096) {
            txt.resize(len);
            if (nvs_get_str(h, "watch_stars", txt.data(), &len) != ESP_OK) {
                txt.clear();
            }
            while (!txt.empty() && txt.back() == '\0') txt.pop_back();
        }
        nvs_get_i32(h, "watch_axis", &axis);
        nvs_close(h);
    }
    watch_axis_map_ = std::clamp<int>(axis, 0, 7);
    if (!txt.empty()) {
        cJSON* root = cJSON_Parse(txt.c_str());
        if (root != nullptr) {
            HandleStarsSync(root, true);
            cJSON_Delete(root);
            ESP_LOGI(TAG, "[STARS-CACHE] restored %u watch stars from NVS (real=%d) axis_map=%d",
                     (unsigned)watch_stars_.size(), watch_real_star_count_, watch_axis_map_);
            return;
        }
    }
    // Built-in six-color Guofeng preset set (offline first boot)
    watch_stars_.clear();
    for (int i = 0; i < kFillTarget; ++i) {
        WatchStarEntry p;
        p.color = kPresetStars[i].color;
        p.four_symbol = kPresetStars[i].symbol;
        p.star_host = kPresetStars[i].host;
        p.title = kPresetStars[i].title;
        p.radius = kPresetStars[i].r;
        p.demo = true;
        watch_stars_.push_back(p);
    }
    watch_real_star_count_ = 0;
    watch_stars_source_ = "builtin";
    ESP_LOGI(TAG, "[STARS-CACHE] no NVS cache -> %u built-in six-color preset stars (axis_map=%d)",
             (unsigned)watch_stars_.size(), watch_axis_map_);
    PushWatchStarsToDisplay(false);
}

void Application::PushWatchStarsToDisplay(bool titles_verified) {
    std::vector<BaizeWatchStarSpec> specs;
    specs.reserve(watch_stars_.size());
    for (const auto& e : watch_stars_) {
        BaizeWatchStarSpec sp;
        int ci = ColorIndexOf(e.color);
        sp.color_idx = static_cast<uint8_t>(ci);
        sp.radius = static_cast<uint8_t>(std::clamp(e.radius, 5, 7));
        sp.demo = e.demo;
        std::string label = kStarColorTable[ci].name_cn;
        if (!e.star_host.empty()) {
            label += " · ";
            label += e.star_host;
            if (e.star_host.find("宿") == std::string::npos) label += "宿";
        }
        if (!e.title.empty()) {
            // Keep the 2.5s capsule inside the round dial (<= 8 CJK chars + "…")
            std::string t;
            size_t cps = 0, i = 0;
            while (i < e.title.size() && cps < 8) {
                unsigned char ch = static_cast<unsigned char>(e.title[i]);
                size_t len = (ch < 0x80) ? 1 : ((ch >> 5) == 0x6) ? 2 : ((ch >> 4) == 0xE) ? 3 : 4;
                t.append(e.title, i, len);
                i += len;
                ++cps;
            }
            if (i < e.title.size()) t += "..";
            label += " | ";
            label += t;
        }
        sp.label = label;
        specs.push_back(std::move(sp));
    }
    baize_watch::BaizeWatchMode::Get().SetStars(specs, titles_verified);
}
