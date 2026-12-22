#include "baize_sdcard.h"
#include "baize_pixel_assets.h"

#include <cJSON.h>
#include <dirent.h>
#include <driver/gpio.h>
#include <driver/sdmmc_host.h>
#include <driver/sdspi_host.h>
#include <driver/spi_master.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <esp_vfs_fat.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <sys/stat.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <vector>

#define TAG "BaizeSdCard"

namespace {

constexpr const char* kMountPoint = "/sdcard";
constexpr const char* kBaizeRoot = "/sdcard/baize";
constexpr const char* kManifestPath = "/sdcard/baize/manifest_v1.json";
constexpr uint32_t kWavSampleRate = 16000;
constexpr float kTwoPi = 6.28318530718f;

struct SkinPresetDef {
    const char* id;
    const char* name_cn;
    uint32_t bg_hex;
    uint32_t stage_bg_hex;
    uint32_t border_hex;
    uint32_t primary_hex;
    uint32_t secondary_hex;
    uint32_t fur_hex;
    uint32_t cheek_hex;
};

constexpr SkinPresetDef kSkinPresets[] = {
    {"pixel_classic", "经典像素瑞兽", 0xCBE9EE, 0xFAF3E6, 0xDFB3AE, 0x6E888C, 0xDFB3AE, 0xFFFDF9, 0xE89AA8},
    {"ink_wash",      "水墨丹青灵卷", 0xD5DCE0, 0xF2EFE9, 0x9AA6AC, 0x5B6B70, 0xC85A53, 0xF7F7F5, 0xD46A63},
    {"chibi_cute",    "Q版奶萌团子",  0xFBE4EA, 0xFFF6F5, 0xEDA8B6, 0x96737D, 0xF4A3B4, 0xFFF9F6, 0xF48FA2},
};

constexpr const char* kExpressionCodes[] = {
    "happy", "proud", "empathetic", "calm", "thinking", "sleepy",
    "idle", "listening", "purr"
};

struct SolarTermPresetDef {
    const char* code;
    const char* name_cn;
    int approx_month;
    int approx_day;
    uint32_t accent_hex;
    uint32_t badge_bg_hex;
    const char* phenology_note;
};

constexpr SolarTermPresetDef kSolarTerms[24] = {
    {"xiaohan",     "小寒",  1,  5, 0x93C5FD, 0x102A45, "季冬微寒，宜温粥暖足"},
    {"dahan",       "大寒",  1, 20, 0x7DD3FC, 0x0E2942, "岁末凝寒，宜早卧养藏"},
    {"lichun",      "立春",  2,  4, 0x86EFAC, 0x103524, "东风解冻，宜舒展生发"},
    {"yushui",      "雨水",  2, 19, 0x6EE7B7, 0x0F3328, "春雨润物，宜健脾祛湿"},
    {"jingzhe",     "惊蛰",  3,  5, 0x4ADE80, 0x123822, "春雷初动，宜早起缓步"},
    {"chunfen",     "春分",  3, 20, 0x7FC7A6, 0x12362B, "昼夜均平，宜调和肝气"},
    {"qingming",    "清明",  4,  4, 0x5EEAD4, 0x0E3635, "桐始华明，宜踏青远眺"},
    {"guyu",        "谷雨",  4, 20, 0x34D399, 0x0F3529, "萍始生润，宜清茶润燥"},
    {"lixia",       "立夏",  5,  5, 0xFCA5A5, 0x3B1820, "万物繁秀，宜静心养神"},
    {"xiaoman",     "小满",  5, 21, 0xFBBF24, 0x3A290D, "麦气初盈，宜清淡慢饮"},
    {"mangzhong",   "芒种",  6,  5, 0xF59E0B, 0x3B250A, "仲夏时忙，宜午后小憩"},
    {"xiazhi",      "夏至",  6, 21, 0xFB7185, 0x3D1422, "日长至极，宜避暑平心"},
    {"xiaoshu",     "小暑",  7,  7, 0xF97316, 0x3D1E0B, "温风初至，宜温水莫贪冰"},
    {"dashu",       "大暑",  7, 22, 0xEF4444, 0x3D1216, "伏暑蒸腾，宜静息顾护脾胃"},
    {"liqiu",       "立秋",  8,  7, 0xFCD34D, 0x382A0E, "凉风渐至，宜收敛神气"},
    {"chushu",      "处暑",  8, 23, 0xFDE047, 0x352B0F, "暑气止息，宜润肺早眠"},
    {"bailu",       "白露",  9,  7, 0xE2E8F0, 0x1E2D3D, "露凝微凉，宜护颈添薄衣"},
    {"qiufen",      "秋分",  9, 23, 0xF2B441, 0x38270D, "秋色平分，宜温润平补"},
    {"hanlu",       "寒露", 10,  8, 0xCBD5E1, 0x1D2B3A, "寒露深重，宜温水泡脚"},
    {"shuangjiang", "霜降", 10, 23, 0xFDBA74, 0x382010, "草木摇落，宜温饮护胃"},
    {"lidong",      "立冬", 11,  7, 0x93C5FD, 0x132840, "水始冰凝，宜藏阳蓄力"},
    {"xiaoxue",     "小雪", 11, 22, 0xBAE6FD, 0x122B42, "虹藏不见，宜晒背温茶"},
    {"daxue",       "大雪", 12,  7, 0xDCE6F2, 0x142D45, "仲冬雪盛，宜温茶暖背"},
    {"dongzhi",     "冬至", 12, 21, 0xC4B5FD, 0x231C42, "一阳初生，宜静养安眠"},
};

struct AcupointSeedDef {
    const char* code;
    const char* file_stem;
    const char* category;
    const char* risk_level;
    const char* title_cn;
    const char* state_label;
    const char* body_part_cn;
    uint8_t rel_x_pct;
    uint8_t rel_y_pct;
    const char* location_tip;
    bool has_sprite_dir;
};

constexpr AcupointSeedDef kAcupointSeeds[16] = {
    {"AC-ACU-NEIGUAN",             "ac_acu_neiguan",            "acupoint",    "low",    "内关穴",   "心烦紧张 / 胸口发闷", "前臂掌侧", 50, 56,
     "掌心朝上，腕横纹正中向上三横指（2寸）两筋之间；拇指轻揉双侧各1分钟，微酸胀为度。", true},
    {"AC-ACU-SHENMEN",             "ac_acu_shenmen",            "acupoint",    "low",    "神门穴",   "思虑偏多 / 睡前清醒", "手腕小指侧", 68, 44,
     "仰掌，腕掌侧远端横纹小指侧端凹陷处；拇指缓慢点按画圈，配合深缓呼气各1分钟。", true},
    {"AC-ACU-TAICHONG",            "ac_acu_taichong",           "acupoint",    "low",    "太冲穴",   "郁闷烦躁 / 压力委屈", "足背趾间", 48, 62,
     "足背第1、2跖骨结合部前方凹陷处；拇指由踝向趾轻柔推揉各1分钟，配合长呼气。", true},
    {"AC-ACU-ZUSANLI",             "ac_acu_zusanli",            "acupoint",    "low",    "足三里",   "倦怠乏力 / 久坐没精神", "小腿前外侧", 58, 52,
     "正坐屈膝，外膝眼直下四横指（3寸）、胫骨外一横指；指腹平稳按揉各1.5分钟。", true},
    {"AC-ACU-TAIYANG",             "ac_acu_taiyang",            "acupoint",    "low",    "太阳穴",   "用眼疲劳 / 久盯屏幕头胀", "眉梢外侧", 72, 38,
     "闭目远眺，眉梢与外眼角连线中点向后一横指凹陷处；指腹轻柔画圈30~40秒。", true},
    {"AC-EX-BADUANJIN-SHUANGSHOU", "ac_ex_baduanjin",           "exercise",    "low",    "八段锦第一式", "久坐僵硬 / 午后困倦", "双手托天", 50, 32,
     "十指交叉掌心朝上随吸气缓缓上托至头顶，微展脊背；呼气沿体侧缓落，重复6~8次。", true},
    {"AC-BREATHE-478",             "ac_breathe_478",            "exercise",    "low",    "4-7-8呼吸", "焦虑紧绷 / 睡前难静心", "丹田调息", 50, 50,
     "放松双肩，鼻吸气4秒、温和屏息7秒、口缓呼气8秒；长按屏幕1.5秒可随时开启光圈。", false},
    {"AC-EX-FOOTBATH-EVENING",     "ac_ex_footbath_evening",    "exercise",    "low",    "睡前温水泡脚", "手脚偏凉 / 晚间难放松", "足踝温浴", 50, 72,
     "睡前1小时备38~42℃温水没过脚踝静泡10~15分钟至微暖擦干，忌大汗淋漓。", false},
    {"AC-FOOD-CHENPI-WARM",        "ac_food_chenpi_warm",       "food",        "low",    "陈皮温饮", "思虑偏重 / 午后滞闷口淡", "温茶理气", 50, 50,
     "取1~2小瓣日常陈皮以250ml温热水冲泡3~5分钟趁温慢饮，胃酸反流者改温开水。", false},
    {"AC-FOOD-PORRIDGE-ROUTINE",   "ac_food_porridge_routine",  "food",        "low",    "温热杂粮粥", "熬夜疲惫 / 三餐不规律", "脾胃温养", 50, 50,
     "晚间可调为温热易消化的小米山药软粥七八分饱，睡前2小时少食生冷夜宵。", false},
    {"AC-MUSIC-WUYIN-JUE",         "ac_music_wuyin_jue",        "music",       "low",    "五音角羽舒缓", "心情低落 / 睡前思绪杂乱", "五音静心", 50, 50,
     "将音量调至柔和，聆听角调（疏展）或羽调（安神）古琴曲，闭目放松眉心。", false},
    {"AC-MOXA-INFO-BASICS",        "ac_moxa_info_basics",       "moxibustion", "medium", "传统温灸科普", "畏寒怕冷 / 安全边界了解", "温通科普", 50, 50,
     "仅作传统养生文化了解，严禁在宿舍或密闭易燃环境自行明火施灸。", false},
    // Extended deterministic oral acupoint fallbacks when LLM recommends common points in text
    {"AC-ACU-YONGQUAN",            "ac_acu_yongquan",           "acupoint",    "low",    "涌泉穴",   "心火偏旺 / 晚间足凉难眠", "足底前凹", 50, 38,
     "卷足时足底前部人字纹凹陷处；睡前掌心搓热轻擦足心涌泉100次，引火归元安眠。", false},
    {"AC-ACU-HEGU",                "ac_acu_hegu",               "acupoint",    "low",    "合谷穴",   "头面紧绷 / 鼻塞肩酸", "手背虎口", 44, 48,
     "手背第1、2掌骨间，第2掌骨桡侧中点（虎口并拢肌肉最高处）；轻柔按揉勿猛掐，孕期禁按。", false},
    {"AC-ACU-FENGCHI",             "ac_acu_fengchi",            "acupoint",    "low",    "风池穴",   "肩颈僵硬 / 吹风头沉", "枕后双凹", 36, 40,
     "后颈枕骨下，胸锁乳突肌与斜方肌上端之间凹陷处；双手拇指温和向上轻揉1分钟。", false},
    {"AC-ACU-BAIHUI",              "ac_acu_baihui",             "acupoint",    "low",    "百会穴",   "神疲昏沉 / 思绪发沉", "头顶正中", 50, 22,
     "头顶正中线与两耳尖连线交点处；以指腹轻柔点按或顺时针摩抚1分钟，清神醒脑。", false},
};

#pragma pack(push, 1)
struct WavHeader44 {
    char riff_id[4];       // "RIFF"
    uint32_t riff_size;    // 36 + data_bytes
    char wave_id[4];       // "WAVE"
    char fmt_id[4];        // "fmt "
    uint32_t fmt_size;     // 16
    uint16_t audio_format; // 1 = PCM
    uint16_t num_channels; // 1 = Mono
    uint32_t sample_rate;  // 16000
    uint32_t byte_rate;    // 32000
    uint16_t block_align;  // 2
    uint16_t bits_per_sample; // 16
    char data_id[4];       // "data"
    uint32_t data_bytes;   // num_samples * 2
};
#pragma pack(pop)

void FillWavHeader(WavHeader44& hdr, uint32_t num_samples) {
    memcpy(hdr.riff_id, "RIFF", 4);
    uint32_t data_bytes = num_samples * sizeof(int16_t);
    hdr.riff_size = 36 + data_bytes;
    memcpy(hdr.wave_id, "WAVE", 4);
    memcpy(hdr.fmt_id, "fmt ", 4);
    hdr.fmt_size = 16;
    hdr.audio_format = 1;
    hdr.num_channels = 1;
    hdr.sample_rate = kWavSampleRate;
    hdr.byte_rate = kWavSampleRate * sizeof(int16_t);
    hdr.block_align = sizeof(int16_t);
    hdr.bits_per_sample = 16;
    memcpy(hdr.data_id, "data", 4);
    hdr.data_bytes = data_bytes;
}

uint16_t HexToRgb565(uint32_t hex) {
    uint16_t r = static_cast<uint16_t>((hex >> 16) & 0xFF);
    uint16_t g = static_cast<uint16_t>((hex >> 8) & 0xFF);
    uint16_t b = static_cast<uint16_t>(hex & 0xFF);
    return static_cast<uint16_t>(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}

float RaisedCosineFade(float t, float total_dur, float fade_in, float fade_out) {
    float env = 1.0f;
    if (fade_in > 0.0001f && t < fade_in) {
        env *= 0.5f * (1.0f - std::cos(3.14159265f * (t / fade_in)));
    }
    if (fade_out > 0.0001f && t > (total_dur - fade_out)) {
        float rem = std::max(0.0f, total_dur - t);
        env *= 0.5f * (1.0f - std::cos(3.14159265f * (rem / fade_out)));
    }
    return env;
}

float NormalizePcmToMaxRms(int16_t* samples, size_t count, float target_rms, float hard_max_rms = 3150.0f) {
    if (samples == nullptr || count == 0) return 0.0f;
    double sum_sq = 0.0;
    int32_t peak = 1;
    for (size_t i = 0; i < count; ++i) {
        int32_t v = samples[i];
        sum_sq += static_cast<double>(v) * static_cast<double>(v);
        int32_t av = std::abs(v);
        if (av > peak) peak = av;
    }
    float cur_rms = static_cast<float>(std::sqrt(sum_sq / static_cast<double>(count)));
    if (cur_rms < 1.0f) return cur_rms;

    float desired = std::min(target_rms, hard_max_rms);
    float gain = desired / cur_rms;
    if (peak * gain > 14000.0f) {
        gain = 14000.0f / static_cast<float>(peak);
    }

    double out_sq = 0.0;
    for (size_t i = 0; i < count; ++i) {
        int32_t scaled = static_cast<int32_t>(std::lround(samples[i] * gain));
        scaled = std::clamp<int32_t>(scaled, -24000, 24000);
        samples[i] = static_cast<int16_t>(scaled);
        out_sq += static_cast<double>(scaled) * static_cast<double>(scaled);
    }
    return static_cast<float>(std::sqrt(out_sq / static_cast<double>(count)));
}

} // namespace

std::string BaizeSdCard::ResolveCurrentSolarTermCode() {
    time_t now = 0;
    time(&now);
    struct tm timeinfo = {};
    localtime_r(&now, &timeinfo);
    int year = timeinfo.tm_year + 1900;
    if (year < 2025) {
        // Before RTC sync, fallback to mid-December solar term "daxue" (大雪)
        return "daxue";
    }
    int month = timeinfo.tm_mon + 1;
    int day = timeinfo.tm_mday;
    if (year >= 2001 && year <= 2099 && month >= 1 && month <= 12) {
        // 21st-century ShouXing astronomical solar term C constants (aligned with Android/L2/L3)
        static constexpr double kC21[24] = {
            5.4055, 20.12, 3.87, 18.73, 5.63, 20.646,
            4.81,   20.1,  5.52, 21.04, 5.678, 21.37,
            7.108,  22.83, 7.5,  23.13, 7.646, 23.042,
            8.318,  23.438, 7.438, 22.36, 7.18, 21.94
        };
        int y = year % 100;
        int leap = (y - 1) / 4;
        int idx1 = (month - 1) * 2;
        int idx2 = idx1 + 1;
        int d1 = static_cast<int>(y * 0.2422 + kC21[idx1]) - leap;
        int d2 = static_cast<int>(y * 0.2422 + kC21[idx2]) - leap;
        int chosen = (day >= d2) ? idx2 : ((day >= d1) ? idx1 : ((idx1 + 23) % 24));
        return kSolarTerms[chosen].code;
    }
    int md = month * 100 + day;
    const char* matched = "dongzhi"; // Jan 1..4 belongs to previous dongzhi
    for (const auto& st : kSolarTerms) {
        int st_md = st.approx_month * 100 + st.approx_day;
        if (md >= st_md) {
            matched = st.code;
        }
    }
    return matched;
}

bool BaizeSdCard::EnsureDir(const char* path) {
    struct stat st = {};
    if (stat(path, &st) == 0) {
        return S_ISDIR(st.st_mode);
    }
    return mkdir(path, 0775) == 0;
}

bool BaizeSdCard::FileExistsNonEmpty(const char* path, size_t min_bytes) const {
    struct stat st = {};
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode)) {
        return false;
    }
    return static_cast<size_t>(st.st_size) >= min_bytes;
}

bool BaizeSdCard::WriteTextFile(const char* path, const std::string& content) {
    FILE* f = fopen(path, "wb");
    if (f == nullptr) {
        ESP_LOGW(TAG, "Failed to open '%s' for writing", path);
        return false;
    }
    size_t written = fwrite(content.data(), 1, content.size(), f);
    fclose(f);
    return written == content.size();
}

bool BaizeSdCard::WriteCompactSpriteBin(const char* path,
                                        uint16_t primary_rgb565,
                                        uint16_t secondary_rgb565,
                                        uint8_t pattern_seed) {
    // 16x16 RGB565 compact tile header (4B: magic 'B','Z', w=16, h=16) + 512B pixel data
    uint8_t buf[4 + 16 * 16 * 2];
    buf[0] = 'B';
    buf[1] = 'Z';
    buf[2] = 16;
    buf[3] = 16;
    uint16_t* px = reinterpret_cast<uint16_t*>(buf + 4);
    for (int y = 0; y < 16; ++y) {
        for (int x = 0; x < 16; ++x) {
            int dx = x - 8;
            int dy = y - 8;
            bool ring = (dx * dx + dy * dy <= 49) && (dx * dx + dy * dy >= 20);
            bool eye = ((y == 6 + (pattern_seed & 1)) && (x == 5 || x == 10));
            px[y * 16 + x] = eye ? secondary_rgb565 : (ring ? primary_rgb565 : 0x0862);
        }
    }
    FILE* f = fopen(path, "wb");
    if (!f) return false;
    size_t n = fwrite(buf, 1, sizeof(buf), f);
    fclose(f);
    return n == sizeof(buf);
}

bool BaizeSdCard::SynthesizeAndWriteSfxWav(const char* path,
                                           const char* kind,
                                           int16_t* psram_scratch,
                                           size_t max_samples) {
    size_t num_samples = 0;
    float target_rms = 2200.0f;

    if (strcmp(kind, "poke") == 0) {
        // 0.35s playful pentatonic Palace-to-Fifth chime: C5 (523.25Hz) -> G5 (783.99Hz) + warm octave harmonic
        num_samples = std::min<size_t>(5600, max_samples);
        float dur = static_cast<float>(num_samples) / kWavSampleRate;
        for (size_t i = 0; i < num_samples; ++i) {
            float t = static_cast<float>(i) / kWavSampleRate;
            float s = 0.0f;
            // Note 1: C5 (0.00s .. 0.18s)
            if (t < 0.22f) {
                float env1 = RaisedCosineFade(t, 0.22f, 0.008f, 0.04f) * std::exp(-t * 9.5f);
                s += env1 * (0.76f * std::sin(kTwoPi * 523.25f * t) +
                             0.24f * std::sin(kTwoPi * 1046.50f * t));
            }
            // Note 2: G5 + E5 pentatonic third harmony (0.11s .. 0.35s)
            if (t >= 0.11f) {
                float t2 = t - 0.11f;
                float env2 = RaisedCosineFade(t2, dur - 0.11f, 0.008f, 0.045f) * std::exp(-t2 * 8.0f);
                s += env2 * (0.70f * std::sin(kTwoPi * 783.99f * t2) +
                             0.20f * std::sin(kTwoPi * 659.25f * t2) +
                             0.10f * std::sin(kTwoPi * 1567.98f * t2));
            }
            psram_scratch[i] = static_cast<int16_t>(std::clamp(s * 9000.0f, -24000.0f, 24000.0f));
        }
        target_rms = 2250.0f;
    } else if (strcmp(kind, "purr") == 0) {
        // 0.80s warm low-frequency soothing purr rhythm: C3 (130.81Hz) + G3 (196.00Hz) + E4 (329.63Hz) @ 4.6Hz purr swell
        num_samples = std::min<size_t>(12800, max_samples);
        float dur = static_cast<float>(num_samples) / kWavSampleRate;
        for (size_t i = 0; i < num_samples; ++i) {
            float t = static_cast<float>(i) / kWavSampleRate;
            float outer = RaisedCosineFade(t, dur, 0.08f, 0.14f);
            float purr_mod = 0.55f + 0.45f * std::sin(kTwoPi * 4.6f * t - 1.2f);
            float vib = 1.0f + 0.012f * std::sin(kTwoPi * 5.2f * t);
            float s = 0.54f * std::sin(kTwoPi * 130.81f * vib * t) +
                      0.32f * std::sin(kTwoPi * 196.00f * vib * t) +
                      0.14f * std::sin(kTwoPi * 329.63f * t);
            psram_scratch[i] = static_cast<int16_t>(std::clamp(outer * purr_mod * s * 9500.0f, -24000.0f, 24000.0f));
        }
        target_rms = 2300.0f;
    } else if (strcmp(kind, "shake") == 0) {
        // 0.60s crisp bamboo fortune-slip clatter: 5 damped wooden pentatonic modal taps (zero square wave!)
        num_samples = std::min<size_t>(9600, max_samples);
        constexpr float hit_times[5] = {0.015f, 0.115f, 0.210f, 0.325f, 0.445f};
        constexpr float modal_f0[5]  = {880.0f, 987.77f, 1046.50f, 1174.66f, 1318.51f}; // A5, B5/D6 pentatonic bamboo modes
        float dur = static_cast<float>(num_samples) / kWavSampleRate;
        for (size_t i = 0; i < num_samples; ++i) {
            float t = static_cast<float>(i) / kWavSampleRate;
            float s = 0.0f;
            for (int h = 0; h < 5; ++h) {
                if (t >= hit_times[h]) {
                    float dt = t - hit_times[h];
                    if (dt < 0.12f) {
                        float att = (dt < 0.003f) ? (dt / 0.003f) : 1.0f;
                        float dec = std::exp(-dt * 42.0f);
                        float f = modal_f0[h];
                        // Bamboo hollow tube modal ratios (1.0 : 1.52 : 2.38)
                        float tap = 0.58f * std::sin(kTwoPi * f * dt) +
                                    0.29f * std::sin(kTwoPi * (f * 1.52f) * dt) +
                                    0.13f * std::exp(-dt * 75.0f) * std::sin(kTwoPi * (f * 2.38f) * dt);
                        s += att * dec * tap;
                    }
                }
            }
            s *= RaisedCosineFade(t, dur, 0.005f, 0.04f);
            psram_scratch[i] = static_cast<int16_t>(std::clamp(s * 9500.0f, -24000.0f, 24000.0f));
        }
        target_rms = 2100.0f;
    } else {
        // "breath_cue": 0.40s gentle singing-bowl chime A4 (440Hz) + E5 (659.25Hz)
        num_samples = std::min<size_t>(6400, max_samples);
        float dur = static_cast<float>(num_samples) / kWavSampleRate;
        for (size_t i = 0; i < num_samples; ++i) {
            float t = static_cast<float>(i) / kWavSampleRate;
            float env = RaisedCosineFade(t, dur, 0.018f, 0.08f) * std::exp(-t * 4.8f);
            float s = 0.65f * std::sin(kTwoPi * 440.00f * t) +
                      0.25f * std::sin(kTwoPi * 659.25f * t) +
                      0.10f * std::sin(kTwoPi * 880.00f * t);
            psram_scratch[i] = static_cast<int16_t>(std::clamp(env * s * 8800.0f, -24000.0f, 24000.0f));
        }
        target_rms = 2050.0f;
    }

    float final_rms = NormalizePcmToMaxRms(psram_scratch, num_samples, target_rms, 3100.0f);
    WavHeader44 hdr = {};
    FillWavHeader(hdr, static_cast<uint32_t>(num_samples));

    if (path != nullptr && path[0] == '@' ) {
        // Store into PSRAM WAV cache under virtual path (path + 1)
        std::string vpath(path + 1);
        size_t total_b = sizeof(hdr) + num_samples * sizeof(int16_t);
        uint8_t* mem = static_cast<uint8_t*>(heap_caps_malloc(total_b, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!mem) return false;
        std::memcpy(mem, &hdr, sizeof(hdr));
        std::memcpy(mem + sizeof(hdr), psram_scratch, num_samples * sizeof(int16_t));
        auto it = psram_wav_cache_.find(vpath);
        if (it != psram_wav_cache_.end() && it->second.data != nullptr) {
            heap_caps_free(it->second.data);
        }
        psram_wav_cache_[vpath] = BaizePsramWavBlob{mem, total_b};
        ESP_LOGI(TAG, "Cached PSRAM SFX '%s' (%u B, %.2fs, RMS=%.0f <= 3200)",
                 vpath.c_str(), (unsigned)total_b,
                 static_cast<float>(num_samples) / kWavSampleRate, final_rms);
        return true;
    }

    FILE* f = fopen(path, "wb");
    if (!f) return false;
    bool ok = (fwrite(&hdr, 1, sizeof(hdr), f) == sizeof(hdr)) &&
              (fwrite(psram_scratch, sizeof(int16_t), num_samples, f) == num_samples);
    fclose(f);
    ESP_LOGI(TAG, "Synthesized SFX '%s' (%u B, %.2fs, RMS=%.0f <= 3200)",
             path, (unsigned)(sizeof(hdr) + num_samples * 2),
             static_cast<float>(num_samples) / kWavSampleRate, final_rms);
    return ok;
}

bool BaizeSdCard::SynthesizeAndWriteWuyinWav(const char* path,
                                             const char* mode_code,
                                             int16_t* psram_scratch,
                                             size_t chunk_samples) {
    // 8.0s = 128,000 samples (256,044 B) seamless loopable soothing Guqin pentatonic harmonic progression (RMS <= 2600)
    constexpr size_t kTotalSamples = 16000 * 8;
    constexpr float kTotalDur = 8.0f;

    // 4-note gentle 2.0s Guqin arpeggio + warm pad drone in exact integer Hz (guarantees 0-phase discontinuity at 8.0s loop!)
    float notes[4] = {262.0f, 294.0f, 330.0f, 392.0f}; // wu-gong (宫·土: C4-D4-E4-G4)
    float drone_hz = 131.0f;
    bool is_white_noise = false;

    if (strcmp(mode_code, "wu-shang") == 0) {
        notes[0] = 294.0f; notes[1] = 330.0f; notes[2] = 392.0f; notes[3] = 440.0f; // 商·金
        drone_hz = 147.0f;
    } else if (strcmp(mode_code, "wu-jiao") == 0) {
        notes[0] = 330.0f; notes[1] = 392.0f; notes[2] = 440.0f; notes[3] = 524.0f; // 角·木
        drone_hz = 165.0f;
    } else if (strcmp(mode_code, "wu-zhi") == 0) {
        notes[0] = 392.0f; notes[1] = 440.0f; notes[2] = 524.0f; notes[3] = 588.0f; // 徵·火
        drone_hz = 196.0f;
    } else if (strcmp(mode_code, "wu-yu") == 0) {
        notes[0] = 220.0f; notes[1] = 262.0f; notes[2] = 330.0f; notes[3] = 294.0f; // 羽·水 (A3-C4-E4-D4 sleep)
        drone_hz = 110.0f;
    } else if (strcmp(mode_code, "white-noise") == 0) {
        is_white_noise = true;
    }

    FILE* f = fopen(path, "wb");
    if (!f) return false;

    WavHeader44 hdr = {};
    FillWavHeader(hdr, kTotalSamples);
    if (fwrite(&hdr, 1, sizeof(hdr), f) != sizeof(hdr)) {
        fclose(f);
        return false;
    }

    uint32_t lfsr = 0xBA12E601u;
    float lp1 = 0.0f;
    float lp2 = 0.0f;
    double sum_sq = 0.0;
    size_t offset = 0;

    auto fast_smooth_edge = [](float pos, float total, float fi, float fo) -> float {
        float g = 1.0f;
        if (fi > 0.0f && pos < fi) {
            float u = pos / fi;
            g *= u * u * (3.0f - 2.0f * u);
        }
        if (fo > 0.0f && pos > total - fo) {
            float u = std::max(0.0f, (total - pos) / fo);
            g *= u * u * (3.0f - 2.0f * u);
        }
        return g;
    };

    struct FastRotor {
        float s = 0.0f, c = 1.0f, ds = 0.0f, dc = 1.0f;
        uint32_t n = 0;
        void Init(float hz) {
            float w = kTwoPi * hz / static_cast<float>(kWavSampleRate);
            s = 0.0f; c = 1.0f; ds = std::sin(w); dc = std::cos(w); n = 0;
        }
        inline void Step(float& os, float& oc) {
            os = s; oc = c;
            float ns = s * dc + c * ds;
            float nc = c * dc - s * ds;
            if ((++n & 1023u) == 0u) {
                float k = 1.5f - 0.5f * (ns * ns + nc * nc);
                ns *= k; nc *= k;
            }
            s = ns; c = nc;
        }
    };

    FastRotor r_swell, r_f0, r_d1, r_d2;
    r_swell.Init(is_white_noise ? (1.0f / kTotalDur) : 0.25f);
    r_d1.Init(drone_hz);
    r_d2.Init(drone_hz * 1.5f);
    int cur_note = -1;
    float env1 = 1.0f, env3 = 1.0f;
    const float kDec1 = std::exp(-1.15f / static_cast<float>(kWavSampleRate));
    const float kDec3 = std::exp(-2.20f / static_cast<float>(kWavSampleRate));

    while (offset < kTotalSamples) {
        size_t n = std::min(chunk_samples, kTotalSamples - offset);
        for (size_t i = 0; i < n; ++i) {
            size_t idx = offset + i;
            float t = static_cast<float>(idx) * (1.0f / static_cast<float>(kWavSampleRate));
            float sw_s, sw_c;
            r_swell.Step(sw_s, sw_c);
            float sample_f = 0.0f;

            if (is_white_noise) {
                lfsr ^= lfsr << 13;
                lfsr ^= lfsr >> 17;
                lfsr ^= lfsr << 5;
                float wn = (static_cast<int32_t>(lfsr & 0xFFFF) - 32768) * (1.0f / 32768.0f);
                lp1 += 0.085f * (wn - lp1);
                lp2 += 0.065f * (lp1 - lp2);
                float swell = 0.82f + 0.18f * sw_s;
                sample_f = lp2 * swell * 9200.0f * fast_smooth_edge(t, kTotalDur, 0.04f, 0.04f);
            } else {
                int note_idx = std::min(3, static_cast<int>(idx / 32000u));
                if (note_idx != cur_note) {
                    cur_note = note_idx;
                    r_f0.Init(notes[note_idx]);
                    env1 = 1.0f;
                    env3 = 1.0f;
                }
                float nt = static_cast<float>(idx - static_cast<size_t>(note_idx) * 32000u) * (1.0f / 16000.0f);
                float s1, c1, sd1, cd1, sd2, cd2;
                r_f0.Step(s1, c1);
                r_d1.Step(sd1, cd1);
                r_d2.Step(sd2, cd2);
                float s2 = 2.0f * s1 * c1;
                float s3 = s1 * (3.0f - 4.0f * s1 * s1);

                float pluck_env = fast_smooth_edge(nt, 2.0f, 0.06f, 0.25f) * env1;
                float drone_swell = 0.78f + 0.22f * (0.5f - 0.5f * sw_c);
                float guqin = pluck_env * (0.62f * s1 + 0.26f * s2 + 0.12f * env3 * s3);
                float pad = drone_swell * (0.30f * sd1 + 0.16f * sd2);
                sample_f = (guqin + pad) * 4100.0f;
                env1 *= kDec1;
                env3 *= kDec3;
            }

            float cl = std::clamp(sample_f, -12000.0f, 12000.0f);
            int32_t s16 = static_cast<int32_t>(cl >= 0.0f ? (cl + 0.5f) : (cl - 0.5f));
            psram_scratch[i] = static_cast<int16_t>(s16);
            sum_sq += static_cast<double>(s16) * static_cast<double>(s16);
        }

        if (fwrite(psram_scratch, sizeof(int16_t), n, f) != n) {
            fclose(f);
            return false;
        }
        offset += n;
        vTaskDelay(1);
    }

    fclose(f);
    float rms = static_cast<float>(std::sqrt(sum_sq / static_cast<double>(kTotalSamples)));
    ESP_LOGI(TAG, "Synthesized Wuyin '%s' (%u B, 8.0s loop, RMS=%.0f <= 3200)",
             path, (unsigned)(sizeof(hdr) + kTotalSamples * 2), rms);
    return true;
}

bool BaizeSdCard::BootstrapBaizeTree() {
    int64_t t0_ms = esp_timer_get_time() / 1000;
    ESP_LOGI(TAG, "[SD-BOOTSTRAP] Auto-creating /sdcard/baize/ resource tree (zero factory files touched)...");

    if (!EnsureDir(kBaizeRoot) ||
        !EnsureDir("/sdcard/baize/skins") ||
        !EnsureDir("/sdcard/baize/solar_terms") ||
        !EnsureDir("/sdcard/baize/acupoints") ||
        !EnsureDir("/sdcard/baize/stars") ||
        !EnsureDir("/sdcard/baize/audio") ||
        !EnsureDir("/sdcard/baize/audio/sfx") ||
        !EnsureDir("/sdcard/baize/audio/wuyin") ||
        !EnsureDir("/sdcard/baize/cache")) {
        ESP_LOGW(TAG, "[SD-BOOTSTRAP] Failed to create top-level /sdcard/baize directories");
        return false;
    }

    // 1. 3 Skins x (6 L3 expressions + 3 local states) theme & compact sprite tiles
    char path_buf[224];
    char json_buf[640];
    for (size_t s = 0; s < sizeof(kSkinPresets) / sizeof(kSkinPresets[0]); ++s) {
        const auto& sk = kSkinPresets[s];
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/skins/%s", sk.id);
        EnsureDir(path_buf);

        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/skins/%s/theme.json", sk.id);
        snprintf(json_buf, sizeof(json_buf),
                 "{\"skin_id\":\"%s\",\"name_cn\":\"%s\",\"bg_hex\":%lu,\"stage_bg_hex\":%lu,"
                 "\"border_hex\":%lu,\"primary_hex\":%lu,\"secondary_hex\":%lu,"
                 "\"fur_hex\":%lu,\"cheek_hex\":%lu}\n",
                 sk.id, sk.name_cn,
                 (unsigned long)sk.bg_hex, (unsigned long)sk.stage_bg_hex,
                 (unsigned long)sk.border_hex, (unsigned long)sk.primary_hex,
                 (unsigned long)sk.secondary_hex, (unsigned long)sk.fur_hex,
                 (unsigned long)sk.cheek_hex);
        WriteTextFile(path_buf, json_buf);

        uint16_t p565 = HexToRgb565(sk.primary_hex);
        uint16_t s565 = HexToRgb565(sk.secondary_hex);
        for (size_t e = 0; e < sizeof(kExpressionCodes) / sizeof(kExpressionCodes[0]); ++e) {
            snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/skins/%s/%s", sk.id, kExpressionCodes[e]);
            EnsureDir(path_buf);

            snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/skins/%s/%s/sprite.json", sk.id, kExpressionCodes[e]);
            snprintf(json_buf, sizeof(json_buf),
                     "{\"skin_id\":\"%s\",\"expression\":\"%s\",\"frame\":\"00.bin\",\"fps\":6}\n",
                     sk.id, kExpressionCodes[e]);
            WriteTextFile(path_buf, json_buf);

            snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/skins/%s/%s/00.bin", sk.id, kExpressionCodes[e]);
            WriteCompactSpriteBin(path_buf, p565, s565, static_cast<uint8_t>(s * 9 + e));
        }
    }

    // 2. 24 Solar Terms (lichun ~ dahan) palette & phenology notes
    for (const auto& st : kSolarTerms) {
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/solar_terms/%s.json", st.code);
        snprintf(json_buf, sizeof(json_buf),
                 "{\"code\":\"%s\",\"name_cn\":\"%s\",\"accent_hex\":%lu,"
                 "\"badge_bg_hex\":%lu,\"phenology_note\":\"%s\"}\n",
                 st.code, st.name_cn,
                 (unsigned long)st.accent_hex,
                 (unsigned long)st.badge_bg_hex,
                 st.phenology_note);
        WriteTextFile(path_buf, json_buf);
    }

    // 3. 12 Standard TCM Action Cards (100% aligned with L3 ai-workflows/seeds/actions/tcm_action_cards.json)
    //    Write both /sdcard/baize/acupoints/<stem>.json AND /sdcard/baize/acupoints/<CODE>/{meta.json,00.bin,01.bin}
    char acu_json_buf[896];
    for (size_t i = 0; i < 12; ++i) {
        const auto& ac = kAcupointSeeds[i];
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s.json", ac.file_stem);
        snprintf(acu_json_buf, sizeof(acu_json_buf),
                 "{\"code\":\"%s\",\"category\":\"%s\",\"risk_level\":\"%s\","
                 "\"title_cn\":\"%s\",\"state_label\":\"%s\",\"body_part_cn\":\"%s\","
                 "\"rel_x_pct\":%u,\"rel_y_pct\":%u,\"location_tip\":\"%s\"}\n",
                 ac.code, ac.category, ac.risk_level, ac.title_cn, ac.state_label,
                 ac.body_part_cn, (unsigned)ac.rel_x_pct, (unsigned)ac.rel_y_pct, ac.location_tip);
        WriteTextFile(path_buf, acu_json_buf);

        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s", ac.code);
        EnsureDir(path_buf);
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s/meta.json", ac.code);
        WriteTextFile(path_buf, acu_json_buf);
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s/00.bin", ac.code);
        WriteCompactSpriteBin(path_buf, HexToRgb565(0x7FC7A6), HexToRgb565(0xF2B441), static_cast<uint8_t>(i * 2));
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s/01.bin", ac.code);
        WriteCompactSpriteBin(path_buf, HexToRgb565(0x38BDF8), HexToRgb565(0xE64A33), static_cast<uint8_t>(i * 2 + 1));

        if (ac.has_sprite_dir) {
            snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s", ac.file_stem);
            EnsureDir(path_buf);
            snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/acupoints/%s/00.bin", ac.file_stem);
            WriteCompactSpriteBin(path_buf, HexToRgb565(0x7FC7A6), HexToRgb565(0xFB7185), static_cast<uint8_t>(i));
        }
    }

    // 4. 6 Five-Emotion Star Colors & 4 Symbols / 28 Mansions metadata
    const char* kColorsJson =
        "{\"version\":\"baize-star-colors-v1\",\"colors\":["
        "{\"color\":\"danzhu\",\"emotion_type\":\"xi\",\"name_cn\":\"丹朱色\",\"hex\":\"#E64A33\",\"rgb565\":57926},"
        "{\"color\":\"hupo\",\"emotion_type\":\"si\",\"name_cn\":\"琥珀黄\",\"hex\":\"#F2B441\",\"rgb565\":62888},"
        "{\"color\":\"shuangyue\",\"emotion_type\":\"you\",\"name_cn\":\"霜月白\",\"hex\":\"#DCE6F2\",\"rgb565\":57150},"
        "{\"color\":\"cangdai\",\"emotion_type\":\"nu\",\"name_cn\":\"苍黛青\",\"hex\":\"#2E7D6B\",\"rgb565\":11245},"
        "{\"color\":\"xuanming\",\"emotion_type\":\"kong\",\"name_cn\":\"玄冥蓝\",\"hex\":\"#2A4B8D\",\"rgb565\":10833},"
        "{\"color\":\"wenyu\",\"emotion_type\":\"he\",\"name_cn\":\"温玉莹\",\"hex\":\"#7FC7A6\",\"rgb565\":32308}"
        "]}\n";
    WriteTextFile("/sdcard/baize/stars/colors.json", kColorsJson);

    const char* kMansionsJson =
        "{\"version\":\"baize-star-mansions-v1\",\"symbols\":{"
        "\"qinglong\":[\"jiao\",\"kang\",\"di\",\"fang\",\"xin\",\"wei\",\"ji\"],"
        "\"zhuque\":[\"jing\",\"gui\",\"liu\",\"xing\",\"zhang\",\"yi\",\"zhen\"],"
        "\"baihu\":[\"kui\",\"lou\",\"wei_bh\",\"mao\",\"bi_bh\",\"zui\",\"shen\"],"
        "\"xuanwu\":[\"dou\",\"niu\",\"nv\",\"xu\",\"wei_xw\",\"shi\",\"bi_xw\"]"
        "}}\n";
    WriteTextFile("/sdcard/baize/stars/mansions_28.json", kMansionsJson);

    // 5. Synthesize 16kHz 16-bit Mono PCM WAV offline audio using 32KB PSRAM scratch buffer (0 B internal SRAM!)
    constexpr size_t kPsramAudioSamples = 16384; // 32,768 B in 8MB PSRAM
    int16_t* audio_scratch = static_cast<int16_t*>(
        heap_caps_malloc(kPsramAudioSamples * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (audio_scratch == nullptr) {
        ESP_LOGE(TAG, "[SD-BOOTSTRAP] Failed to allocate 32KB PSRAM scratch for WAV synthesis");
        return false;
    }

    bool wav_ok = true;
    wav_ok = SynthesizeAndWriteSfxWav("/sdcard/baize/audio/sfx/poke.wav", "poke", audio_scratch, kPsramAudioSamples) && wav_ok;
    wav_ok = SynthesizeAndWriteSfxWav("/sdcard/baize/audio/sfx/purr.wav", "purr", audio_scratch, kPsramAudioSamples) && wav_ok;
    wav_ok = SynthesizeAndWriteSfxWav("/sdcard/baize/audio/sfx/shake.wav", "shake", audio_scratch, kPsramAudioSamples) && wav_ok;
    wav_ok = SynthesizeAndWriteSfxWav("/sdcard/baize/audio/sfx/breath_cue.wav", "breath_cue", audio_scratch, kPsramAudioSamples) && wav_ok;

    constexpr const char* kWuyinTracks[6] = {
        "wu-gong", "wu-shang", "wu-jiao", "wu-zhi", "wu-yu", "white-noise"
    };
    for (const char* tr : kWuyinTracks) {
        snprintf(path_buf, sizeof(path_buf), "/sdcard/baize/audio/wuyin/%s.wav", tr);
        wav_ok = SynthesizeAndWriteWuyinWav(path_buf, tr, audio_scratch, kPsramAudioSamples) && wav_ok;
    }

    heap_caps_free(audio_scratch);

    // 6. Write atomic completion manifest_v1.json last
    int64_t elapsed_ms = (esp_timer_get_time() / 1000) - t0_ms;
    stats_.bootstrapped_this_boot = true;
    stats_.bootstrap_elapsed_ms = elapsed_ms;

    snprintf(json_buf, sizeof(json_buf),
             "{\n"
             "  \"manifest_version\": \"baize_sdcard_manifest_v1\",\n"
             "  \"skins\": [\"pixel_classic\", \"ink_wash\", \"chibi_cute\"],\n"
             "  \"solar_terms_count\": 24,\n"
             "  \"acupoint_cards_count\": 12,\n"
             "  \"star_colors_count\": 6,\n"
             "  \"sfx_wav\": [\"poke.wav\", \"purr.wav\", \"shake.wav\", \"breath_cue.wav\"],\n"
             "  \"wuyin_wav\": [\"wu-gong.wav\", \"wu-shang.wav\", \"wu-jiao.wav\", \"wu-zhi.wav\", \"wu-yu.wav\", \"white-noise.wav\"],\n"
             "  \"audio_format\": \"16000Hz_16bit_Mono_PCM_WAV_RMS_LE_3200\",\n"
             "  \"bootstrap_ms\": %ld\n"
             "}\n",
             (long)elapsed_ms);
    bool manifest_ok = WriteTextFile(kManifestPath, json_buf);
    ESP_LOGI(TAG, "[SD-BOOTSTRAP] Completed in %ld ms (wav_ok=%d, manifest_ok=%d)",
             (long)elapsed_ms, (int)wav_ok, (int)manifest_ok);
    return wav_ok && manifest_ok;
}

void BaizeSdCard::ScanAuditMetricsLocked() {
    if (!mounted_) return;

    uint64_t total_bytes = 0, free_bytes = 0;
    if (esp_vfs_fat_info(kMountPoint, &total_bytes, &free_bytes) == ESP_OK) {
        stats_.total_mb = total_bytes / (1024ULL * 1024ULL);
        stats_.free_mb = free_bytes / (1024ULL * 1024ULL);
    }

    // Count non-baize pre-existing factory entries at /sdcard root (read-only inspection!)
    uint32_t root_others = 0;
    std::string root_csv;
    if (DIR* rdir = opendir(kMountPoint)) {
        while (struct dirent* ent = readdir(rdir)) {
            if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
            if (!root_csv.empty()) root_csv += ", ";
            root_csv += ent->d_name;
            if (strcmp(ent->d_name, "baize") != 0) {
                root_others++;
            }
        }
        closedir(rdir);
    }
    stats_.factory_root_entries = root_others;
    stats_.root_entries_csv = root_csv;
    if (card_ != nullptr) {
        stats_.card_name = card_->cid.name;
    }

    //Iterative PSRAM-friendly directory walk of /sdcard/baize
    uint32_t file_cnt = 0;
    uint64_t byte_sum = 0;
    std::vector<std::string> stack;
    stack.reserve(32);
    stack.push_back(kBaizeRoot);

    while (!stack.empty()) {
        std::string cur = std::move(stack.back());
        stack.pop_back();
        DIR* d = opendir(cur.c_str());
        if (!d) continue;
        while (struct dirent* ent = readdir(d)) {
            if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
            std::string child = cur + "/" + ent->d_name;
            struct stat st = {};
            if (stat(child.c_str(), &st) == 0) {
                if (S_ISDIR(st.st_mode)) {
                    stack.push_back(std::move(child));
                } else if (S_ISREG(st.st_mode)) {
                    file_cnt++;
                    byte_sum += static_cast<uint64_t>(st.st_size);
                }
            }
        }
        closedir(d);
    }
    stats_.baize_file_count = file_cnt;
    stats_.baize_total_bytes = byte_sum;
}

void BaizeSdCard::CacheFileToPsramLocked(const char* path) {
    if (!mounted_ || path == nullptr) return;
    struct stat st = {};
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 44 || st.st_size > 512 * 1024) {
        return;
    }
    FILE* f = fopen(path, "rb");
    if (!f) return;
    size_t sz = static_cast<size_t>(st.st_size);
    uint8_t* mem = static_cast<uint8_t*>(heap_caps_malloc(sz, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!mem) {
        fclose(f);
        return;
    }
    size_t got = fread(mem, 1, sz, f);
    fclose(f);
    if (got != sz) {
        heap_caps_free(mem);
        return;
    }
    std::string key(path);
    auto it = psram_wav_cache_.find(key);
    if (it != psram_wav_cache_.end() && it->second.data != nullptr) {
        heap_caps_free(it->second.data);
    }
    psram_wav_cache_[key] = BaizePsramWavBlob{mem, sz};
}

bool BaizeSdCard::SynthesizePsramWuyinFallbackLocked(const char* virtual_path, const char* mode_code) {
    // 4.0s = 64,000 samples (128,044 B in 8MB PSRAM, 0 B internal SRAM!) seamless integer-cycle Guqin / rain loop
    constexpr size_t kLoopSamples = 16000 * 4;
    constexpr float kLoopDur = 4.0f;

    float notes[4] = {262.0f, 294.0f, 330.0f, 392.0f}; // wu-gong (宫·健脾)
    float drone_hz = 131.0f;
    bool is_white_noise = false;

    if (strcmp(mode_code, "wu-shang") == 0) {
        notes[0] = 294.0f; notes[1] = 330.0f; notes[2] = 392.0f; notes[3] = 440.0f; // 商·润肺
        drone_hz = 147.0f;
    } else if (strcmp(mode_code, "wu-jiao") == 0) {
        notes[0] = 330.0f; notes[1] = 392.0f; notes[2] = 440.0f; notes[3] = 524.0f; // 角·疏肝
        drone_hz = 165.0f;
    } else if (strcmp(mode_code, "wu-zhi") == 0) {
        notes[0] = 392.0f; notes[1] = 440.0f; notes[2] = 524.0f; notes[3] = 588.0f; // 徵·养心
        drone_hz = 196.0f;
    } else if (strcmp(mode_code, "wu-yu") == 0) {
        notes[0] = 220.0f; notes[1] = 262.0f; notes[2] = 330.0f; notes[3] = 294.0f; // 羽·补肾
        drone_hz = 110.0f;
    } else if (strcmp(mode_code, "white-noise") == 0) {
        is_white_noise = true;
    }

    size_t total_b = sizeof(WavHeader44) + kLoopSamples * sizeof(int16_t);
    uint8_t* mem = static_cast<uint8_t*>(heap_caps_malloc(total_b, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (mem == nullptr) {
        ESP_LOGW(TAG, "PSRAM low while caching offline Wuyin '%s'", virtual_path);
        return false;
    }

    WavHeader44 hdr = {};
    FillWavHeader(hdr, kLoopSamples);
    std::memcpy(mem, &hdr, sizeof(hdr));
    int16_t* pcm = reinterpret_cast<int16_t*>(mem + sizeof(hdr));

    uint32_t lfsr = 0xBA12E701u;
    float lp1 = 0.0f, lp2 = 0.0f;
    double sum_sq = 0.0;

    auto fast_smooth_edge = [](float pos, float total, float fi, float fo) -> float {
        float g = 1.0f;
        if (fi > 0.0f && pos < fi) {
            float u = pos / fi;
            g *= u * u * (3.0f - 2.0f * u);
        }
        if (fo > 0.0f && pos > total - fo) {
            float u = std::max(0.0f, (total - pos) / fo);
            g *= u * u * (3.0f - 2.0f * u);
        }
        return g;
    };

    struct FastRotor {
        float s = 0.0f, c = 1.0f, ds = 0.0f, dc = 1.0f;
        uint32_t n = 0;
        void Init(float hz) {
            float w = kTwoPi * hz / static_cast<float>(kWavSampleRate);
            s = 0.0f; c = 1.0f; ds = std::sin(w); dc = std::cos(w); n = 0;
        }
        inline void Step(float& os, float& oc) {
            os = s; oc = c;
            float ns = s * dc + c * ds;
            float nc = c * dc - s * ds;
            if ((++n & 1023u) == 0u) {
                float k = 1.5f - 0.5f * (ns * ns + nc * nc);
                ns *= k; nc *= k;
            }
            s = ns; c = nc;
        }
    };

    FastRotor r_swell, r_f0, r_d1, r_d2;
    r_swell.Init(1.0f / kLoopDur);
    r_d1.Init(drone_hz);
    r_d2.Init(drone_hz * 1.5f);
    int cur_note = -1;
    float env1 = 1.0f, env3 = 1.0f;
    const float kDec1 = std::exp(-1.45f / static_cast<float>(kWavSampleRate));
    const float kDec3 = std::exp(-2.40f / static_cast<float>(kWavSampleRate));

    for (size_t idx = 0; idx < kLoopSamples; ++idx) {
        float t = static_cast<float>(idx) * (1.0f / static_cast<float>(kWavSampleRate));
        float sw_s, sw_c;
        r_swell.Step(sw_s, sw_c);
        float sample_f = 0.0f;
        if (is_white_noise) {
            lfsr ^= lfsr << 13;
            lfsr ^= lfsr >> 17;
            lfsr ^= lfsr << 5;
            float wn = (static_cast<int32_t>(lfsr & 0xFFFF) - 32768) * (1.0f / 32768.0f);
            lp1 += 0.085f * (wn - lp1);
            lp2 += 0.065f * (lp1 - lp2);
            float swell = 0.82f + 0.18f * sw_s;
            sample_f = lp2 * swell * 9000.0f * fast_smooth_edge(t, kLoopDur, 0.035f, 0.035f);
        } else {
            // 1.0s per Guqin plucked harmonic x 4 notes = 4.0s exact integer-Hz loop (0 libm calls per sample!)
            int note_idx = std::min(3, static_cast<int>(idx / 16000u));
            if (note_idx != cur_note) {
                cur_note = note_idx;
                r_f0.Init(notes[note_idx]);
                env1 = 1.0f;
                env3 = 1.0f;
            }
            float nt = static_cast<float>(idx - static_cast<size_t>(note_idx) * 16000u) * (1.0f / 16000.0f);
            float s1, c1, sd1, cd1, sd2, cd2;
            r_f0.Step(s1, c1);
            r_d1.Step(sd1, cd1);
            r_d2.Step(sd2, cd2);
            float s2 = 2.0f * s1 * c1;
            float s3 = s1 * (3.0f - 4.0f * s1 * s1);

            float pluck_env = fast_smooth_edge(nt, 1.0f, 0.045f, 0.18f) * env1;
            float drone_swell = 0.78f + 0.22f * (0.5f - 0.5f * sw_c);
            float guqin = pluck_env * (0.62f * s1 + 0.26f * s2 + 0.12f * env3 * s3);
            float pad = drone_swell * (0.30f * sd1 + 0.16f * sd2);
            sample_f = (guqin + pad) * 4100.0f;
            env1 *= kDec1;
            env3 *= kDec3;
        }
        float cl = std::clamp(sample_f, -12000.0f, 12000.0f);
        int32_t s16 = static_cast<int32_t>(cl >= 0.0f ? (cl + 0.5f) : (cl - 0.5f));
        pcm[idx] = static_cast<int16_t>(s16);
        sum_sq += static_cast<double>(s16) * static_cast<double>(s16);
    }
    vTaskDelay(1);

    std::string vpath(virtual_path);
    auto it = psram_wav_cache_.find(vpath);
    if (it != psram_wav_cache_.end() && it->second.data != nullptr) {
        heap_caps_free(it->second.data);
    }
    psram_wav_cache_[vpath] = BaizePsramWavBlob{mem, total_b};
    float rms = static_cast<float>(std::sqrt(sum_sq / static_cast<double>(kLoopSamples)));
    ESP_LOGI(TAG, "Cached PSRAM Wuyin '%s' (%u B, 4.0s seamless loop, RMS=%.0f <= 3200)",
             vpath.c_str(), (unsigned)total_b, rms);
    return true;
}

void BaizeSdCard::EnsureWakeChimePsramAndSdLocked() {
    const std::string vpath = "/sdcard/baize/audio/sfx/wake_chime.wav";
    size_t chime_sz = 0;
    const uint8_t* chime_flash = BaizePixelAssets::GetWakeChimeWavData(chime_sz);

    // 1. If TF card is mounted, write /sdcard/baize/audio/sfx/wake_chime.wav when absent, then load from SD (allows user custom WAV!)
    if (mounted_ && chime_flash != nullptr && chime_sz > 44) {
        EnsureDir("/sdcard/baize");
        EnsureDir("/sdcard/baize/audio");
        EnsureDir("/sdcard/baize/audio/sfx");
        if (!FileExistsNonEmpty(vpath.c_str(), 1024)) {
            FILE* wf = fopen(vpath.c_str(), "wb");
            if (wf != nullptr) {
                fwrite(chime_flash, 1, chime_sz, wf);
                fclose(wf);
                ESP_LOGI(TAG, "Synced built-in non-vocal '%s' (%u B, 200ms) to TF card",
                         vpath.c_str(), (unsigned)chime_sz);
            }
        }
        CacheFileToPsramLocked(vpath.c_str());
    }

    // 2. Always guarantee resident 8MB PSRAM copy (~6.3 KB) for <3ms zero-SPI wake confirmation chime!
    auto it = psram_wav_cache_.find(vpath);
    if ((it == psram_wav_cache_.end() || it->second.data == nullptr) &&
        chime_flash != nullptr && chime_sz > 44) {
        uint8_t* mem = static_cast<uint8_t*>(heap_caps_malloc(chime_sz, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (mem != nullptr) {
            std::memcpy(mem, chime_flash, chime_sz);
            psram_wav_cache_[vpath] = BaizePsramWavBlob{mem, chime_sz};
            ESP_LOGI(TAG, "Preloaded resident PSRAM wake_chime '%s' (%u B, 200ms pentatonic D5->A5)",
                     vpath.c_str(), (unsigned)chime_sz);
        }
    }
}

void BaizeSdCard::SyncBuiltInPixelSpritesToSdLocked() {
    if (!mounted_) return;
    const char* kMarker = "/sdcard/baize/skins/pixel_classic/pixel_v2_ready.json";
    if (FileExistsNonEmpty(kMarker, 16)) {
        return;
    }

    uint8_t* tmp_frame = static_cast<uint8_t*>(
        heap_caps_malloc(12 + BaizePixelAssets::kSpriteRawFrameBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (tmp_frame == nullptr) {
        return;
    }

    // Build 12-byte LVGL v9 RGB565A8 header (magic=0x19, cf=0x14, w=92, h=92, stride=184)
    const uint32_t w0 = 0x19u | (0x14u << 8);
    const uint32_t w1 = static_cast<uint32_t>(BaizePixelAssets::kSpriteGridW) |
                        (static_cast<uint32_t>(BaizePixelAssets::kSpriteGridH) << 16);
    const uint32_t w2 = static_cast<uint32_t>(BaizePixelAssets::kSpriteGridW * 2);
    std::memcpy(tmp_frame + 0, &w0, 4);
    std::memcpy(tmp_frame + 4, &w1, 4);
    std::memcpy(tmp_frame + 8, &w2, 4);

    EnsureDir("/sdcard/baize");
    EnsureDir("/sdcard/baize/skins");
    EnsureDir("/sdcard/baize/skins/pixel_classic");

    char pbuf[192];
    uint32_t written_frames = 0;
    for (uint8_t pid = 0; pid < static_cast<uint8_t>(BaizePixelAssets::kPoseCount); ++pid) {
        const auto& pe = BaizePixelAssets::GetPoseEntry(static_cast<BaizePixelAssets::PoseId>(pid));
        snprintf(pbuf, sizeof(pbuf), "/sdcard/baize/skins/pixel_classic/%s", pe.code);
        EnsureDir(pbuf);
        for (uint8_t fi = 0; fi < pe.frame_count; ++fi) {
            const auto& slice = BaizePixelAssets::GetGlobalFrameRle(pe.first_global_frame + fi);
            if (BaizePixelAssets::UnpackRleToBuffer(slice, tmp_frame + 12, BaizePixelAssets::kSpriteRawFrameBytes)) {
                snprintf(pbuf, sizeof(pbuf), "/sdcard/baize/skins/pixel_classic/%s/%02u.bin", pe.code, (unsigned)fi);
                FILE* fp = fopen(pbuf, "wb");
                if (fp != nullptr) {
                    fwrite(tmp_frame, 1, 12 + BaizePixelAssets::kSpriteRawFrameBytes, fp);
                    fclose(fp);
                    written_frames++;
                }
            }
        }
    }
    heap_caps_free(tmp_frame);
    WriteTextFile(kMarker, "{\"version\":\"pixel_v2_rgb565a8_92x92\",\"frames\":31}\n");
    ESP_LOGI(TAG, "[SD-PIXEL-SYNC] Auto-synced %lu LVGL9 RGB565A8 92x92 frames to /sdcard/baize/skins/pixel_classic/",
             (unsigned long)written_frames);
}

bool BaizeSdCard::LoadCustomPixelSpriteFrame(const std::string& skin_id,
                                             const char* pose_code,
                                             int frame_idx,
                                             uint8_t* dst_raw_rgb565a8,
                                             size_t expected_raw_bytes) const {
    if (!mounted_ || pose_code == nullptr || dst_raw_rgb565a8 == nullptr) {
        return false;
    }
    std::lock_guard<std::mutex> lock(io_mutex_);
    char pbuf[192];
    snprintf(pbuf, sizeof(pbuf), "/sdcard/baize/skins/%s/%s/%02d.bin",
             skin_id.empty() ? "pixel_classic" : skin_id.c_str(),
             pose_code, frame_idx);
    struct stat st = {};
    if (stat(pbuf, &st) != 0 || !S_ISREG(st.st_mode)) {
        return false;
    }
    const size_t lv_total = 12 + expected_raw_bytes;
    if (static_cast<size_t>(st.st_size) != lv_total && static_cast<size_t>(st.st_size) != expected_raw_bytes) {
        return false;
    }
    FILE* fp = fopen(pbuf, "rb");
    if (fp == nullptr) {
        return false;
    }
    if (static_cast<size_t>(st.st_size) == lv_total) {
        uint8_t hdr[12] = {0};
        if (fread(hdr, 1, 12, fp) != 12 || hdr[0] != 0x19 || hdr[1] != 0x14) {
            fclose(fp);
            return false;
        }
    }
    size_t got = fread(dst_raw_rgb565a8, 1, expected_raw_bytes, fp);
    fclose(fp);
    return got == expected_raw_bytes;
}

void BaizeSdCard::BuildDegradedPsramSfxFallbackLocked() {
    EnsureWakeChimePsramAndSdLocked();
    constexpr size_t kScratchSamples = 16384;
    int16_t* scratch = static_cast<int16_t*>(
        heap_caps_malloc(kScratchSamples * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (!scratch) return;
    SynthesizeAndWriteSfxWav("@/sdcard/baize/audio/sfx/poke.wav", "poke", scratch, kScratchSamples);
    SynthesizeAndWriteSfxWav("@/sdcard/baize/audio/sfx/purr.wav", "purr", scratch, kScratchSamples);
    SynthesizeAndWriteSfxWav("@/sdcard/baize/audio/sfx/shake.wav", "shake", scratch, kScratchSamples);
    SynthesizeAndWriteSfxWav("@/sdcard/baize/audio/sfx/breath_cue.wav", "breath_cue", scratch, kScratchSamples);
    heap_caps_free(scratch);

    // Pre-cache 1 reusable 128KB PSRAM Wuyin track slot (`wu-yu` default) instead of 6 simultaneous
    // 128KB tracks -> saves +640 KB of 8MB PSRAM while synthesizing any other track on-demand in <85ms!
    active_degraded_wuyin_vpath_ = "/sdcard/baize/audio/wuyin/wu-yu.wav";
    SynthesizePsramWuyinFallbackLocked(active_degraded_wuyin_vpath_.c_str(), "wu-yu");
}

bool BaizeSdCard::GetCachedPsramWav(const std::string& virtual_path, const uint8_t*& out_data, size_t& out_size) const {
    std::lock_guard<std::mutex> lock(io_mutex_);
    auto it = psram_wav_cache_.find(virtual_path);
    if (it == psram_wav_cache_.end() || it->second.data == nullptr || it->second.size <= 44) {
        out_data = nullptr;
        out_size = 0;
        return false;
    }
    out_data = it->second.data;
    out_size = it->second.size;
    return true;
}

bool BaizeSdCard::InitializeAndBootstrap(spi_host_device_t spi_host, gpio_num_t cs_gpio) {
    std::lock_guard<std::mutex> lock(io_mutex_);
    if (init_attempted_) {
        return stats_.mounted;
    }
    init_attempted_ = true;

    // Ensure GPIO0 (TF_CS) & MISO (GPIO14) pull-ups are active (zero GPIO0 button ISR in firmware!)
    gpio_set_pull_mode(cs_gpio, GPIO_PULLUP_ONLY);
    gpio_set_pull_mode(GPIO_NUM_14, GPIO_PULLUP_ONLY);
    int cs_lvl = gpio_get_level(cs_gpio);
    int miso_lvl = gpio_get_level(GPIO_NUM_14);
    ESP_LOGI(TAG, "Pre-mount pin check on SPI%d: TF_CS(GPIO%d)=%d, SPI_MISO(GPIO14)=%d",
             (int)spi_host + 1, (int)cs_gpio, cs_lvl, miso_lvl);

    auto run_raw_spi_wakeup_probe = [&](bool verbose_log) {
        spi_device_interface_config_t devcfg = {};
        devcfg.clock_speed_hz = 200000; // 200kHz conservative SD power-on clock
        devcfg.mode = 0;
        devcfg.spics_io_num = GPIO_NUM_NC;
        devcfg.queue_size = 2;

        spi_device_handle_t probe_dev = nullptr;
        if (spi_bus_add_device(spi_host, &devcfg, &probe_dev) != ESP_OK) {
            return;
        }

        gpio_set_direction(cs_gpio, GPIO_MODE_INPUT_OUTPUT);
        gpio_set_pull_mode(cs_gpio, GPIO_PULLUP_ONLY);
        gpio_set_level(cs_gpio, 1);
        vTaskDelay(pdMS_TO_TICKS(5));

        uint8_t ff_buf[24];
        uint8_t rx_buf[24];
        memset(ff_buf, 0xFF, sizeof(ff_buf));
        uint8_t cmd0_tx[24];
        uint8_t cmd0_rx[24];

        for (int attempt = 0; attempt < 3; ++attempt) {
            // 1) Send 160 dummy clocks (20 bytes of 0xFF) with CS=HIGH & MOSI=HIGH
            memset(rx_buf, 0x00, sizeof(rx_buf));
            spi_transaction_t t_dummy = {};
            t_dummy.length = 20 * 8;
            t_dummy.rxlength = 0;
            t_dummy.tx_buffer = ff_buf;
            t_dummy.rx_buffer = rx_buf;
            spi_device_polling_transmit(probe_dev, &t_dummy);

            // 2) Send CMD0 (40 00 00 00 00 95) with CS=LOW and read 16 response bytes
            memset(cmd0_tx, 0xFF, sizeof(cmd0_tx));
            memset(cmd0_rx, 0x00, sizeof(cmd0_rx));
            cmd0_tx[0] = 0x40;
            cmd0_tx[1] = 0x00;
            cmd0_tx[2] = 0x00;
            cmd0_tx[3] = 0x00;
            cmd0_tx[4] = 0x00;
            cmd0_tx[5] = 0x95;

            gpio_set_level(cs_gpio, 0);
            spi_transaction_t t_cmd0 = {};
            t_cmd0.length = 22 * 8;
            t_cmd0.rxlength = 0;
            t_cmd0.tx_buffer = cmd0_tx;
            t_cmd0.rx_buffer = cmd0_rx;
            spi_device_polling_transmit(probe_dev, &t_cmd0);
            gpio_set_level(cs_gpio, 1);

            spi_transaction_t t_rel = {};
            t_rel.length = 2 * 8;
            t_rel.rxlength = 0;
            t_rel.tx_buffer = ff_buf;
            t_rel.rx_buffer = rx_buf;
            spi_device_polling_transmit(probe_dev, &t_rel);

            bool got_r1 = false;
            for (int k = 6; k < 22; ++k) {
                if (cmd0_rx[k] != 0xFF) {
                    got_r1 = true;
                    break;
                }
            }
            if (got_r1) break;
            vTaskDelay(pdMS_TO_TICKS(5));
        }

        if (verbose_log) {
            ESP_LOGI(TAG,
                     "[SD-PROBE] Raw 200kHz CMD0 MISO rx[6..17]: "
                     "%02X %02X %02X %02X %02X %02X %02X %02X %02X %02X %02X %02X (GPIO0=%d GPIO14=%d)",
                     cmd0_rx[6], cmd0_rx[7], cmd0_rx[8], cmd0_rx[9],
                     cmd0_rx[10], cmd0_rx[11], cmd0_rx[12], cmd0_rx[13],
                     cmd0_rx[14], cmd0_rx[15], cmd0_rx[16], cmd0_rx[17],
                     gpio_get_level(cs_gpio), gpio_get_level(GPIO_NUM_14));
        }

        spi_bus_remove_device(probe_dev);
        gpio_set_direction(cs_gpio, GPIO_MODE_INPUT);
        gpio_set_pull_mode(cs_gpio, GPIO_PULLUP_ONLY);
    };

    run_raw_spi_wakeup_probe(true);

    esp_vfs_fat_sdmmc_mount_config_t mount_config = {};
    mount_config.format_if_mount_failed = false; // NEVER format user's 64GB TF card!
    mount_config.max_files = 5;                  // Allocated in PSRAM via CONFIG_FATFS_ALLOC_PREFER_EXTRAM=y
    mount_config.allocation_unit_size = 16 * 1024;

    sdmmc_host_t host = SDSPI_HOST_DEFAULT();
    host.slot = spi_host;
    host.max_freq_khz = 12000; // 12MHz safe shared-SPI2 arbitration alongside 20MHz ST7789 LCD DMA

    sdspi_device_config_t slot_config = SDSPI_DEVICE_CONFIG_DEFAULT();
    slot_config.gpio_cs = cs_gpio;
    slot_config.host_id = spi_host;

    ESP_LOGI(TAG, "Mounting 64GB TF card at '%s' via SDSPI on shared SPI%d (CS=GPIO%d, MISO=GPIO14, 12MHz)...",
             kMountPoint, (int)spi_host + 1, (int)cs_gpio);

    esp_err_t ret = esp_vfs_fat_sdspi_mount(kMountPoint, &host, &slot_config, &mount_config, &card_);
    if (ret == ESP_OK) {
        mounted_ = true;
        stats_.mounted = true;
        stats_.mount_mode = "sdspi_boot_handoff";

        bool need_bootstrap = !FileExistsNonEmpty(kManifestPath, 64) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/sfx/poke.wav", 4096) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/sfx/purr.wav", 4096) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/sfx/shake.wav", 4096) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/wuyin/wu-yu.wav", 65536);
        if (need_bootstrap) {
            BootstrapBaizeTree();
        } else {
            ESP_LOGI(TAG, "[SD-READY] /sdcard/baize/manifest_v1.json already present -> skipping bootstrap");
        }

        SyncBuiltInPixelSpritesToSdLocked();
        EnsureWakeChimePsramAndSdLocked();
        ScanAuditMetricsLocked();
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/poke.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/purr.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/shake.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/breath_cue.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/wuyin/wu-yu.wav");
        active_degraded_wuyin_vpath_ = "/sdcard/baize/audio/wuyin/wu-yu.wav";
        LogAuditSummary();

        // Cleanly release SDSPI polling handle & pull TF_CS(GPIO0)=HIGH before 60MHz ST7789 LCD async DMA starts on shared SPI2_HOST!
        // Prevents ESP-IDF v5.4.4 spi_hal_setup_trans(spi_ll_get_running_cmd(hw) == 0) collision during runtime LVGL flushes.
        esp_vfs_fat_sdcard_unmount(kMountPoint, card_);
        card_ = nullptr;
        mounted_ = false; // VFS handed off; stats_.mounted & PSRAM WAV cache remain active
        gpio_set_direction(cs_gpio, GPIO_MODE_OUTPUT);
        gpio_set_pull_mode(cs_gpio, GPIO_PULLUP_ONLY);
        gpio_set_level(cs_gpio, 1);
        return true;
    }

    // Attempt 2: If card was latched into Native SD Bus Mode across continuous USB power (hot reset after prior LCD SPI traffic),
    // probe 1-bit SDMMC controller via ESP32-S3 GPIO Matrix (CLK=GPIO21, CMD=GPIO47, D0=GPIO14, LCD_CS=GPIO2 HIGH) BEFORE LCD init!
    ESP_LOGW(TAG, "SDSPI mount returned %s -> probing 1-bit SDMMC (CLK=21, CMD=47, D0=14) in case card latched in Native SD mode...",
             esp_err_to_name(ret));

    spi_bus_free(spi_host);
    gpio_set_direction(cs_gpio, GPIO_MODE_INPUT);
    gpio_set_pull_mode(cs_gpio, GPIO_PULLUP_ONLY);

    sdmmc_host_t mmc_host = SDMMC_HOST_DEFAULT();
    mmc_host.slot = SDMMC_HOST_SLOT_1;
    mmc_host.max_freq_khz = SDMMC_FREQ_DEFAULT;

    sdmmc_slot_config_t mmc_slot = SDMMC_SLOT_CONFIG_DEFAULT();
    mmc_slot.width = 1;
    mmc_slot.clk = GPIO_NUM_21;
    mmc_slot.cmd = GPIO_NUM_47;
    mmc_slot.d0 = GPIO_NUM_14;
    mmc_slot.flags |= SDMMC_SLOT_FLAG_INTERNAL_PULLUP;

    esp_err_t mmc_ret = esp_vfs_fat_sdmmc_mount(kMountPoint, &mmc_host, &mmc_slot, &mount_config, &card_);

    auto restore_shared_spi_bus = [&]() {
        spi_bus_config_t buscfg = {};
        buscfg.mosi_io_num = GPIO_NUM_47;
        buscfg.miso_io_num = GPIO_NUM_14;
        buscfg.sclk_io_num = GPIO_NUM_21;
        buscfg.quadwp_io_num = GPIO_NUM_NC;
        buscfg.quadhd_io_num = GPIO_NUM_NC;
        buscfg.max_transfer_sz = 320 * 240 * sizeof(uint16_t);
        ESP_ERROR_CHECK(spi_bus_initialize(spi_host, &buscfg, SPI_DMA_CH_AUTO));
    };

    if (mmc_ret == ESP_OK) {
        ESP_LOGI(TAG, "[SD-NATIVE-MOUNTED] 64GB TF card responded in 1-bit Native SDMMC mode! Bootstrapping & caching to PSRAM before SPI2 LCD handoff...");
        mounted_ = true;
        stats_.mounted = true;
        stats_.mount_mode = "sdmmc_1bit_boot_handoff";

        bool need_bootstrap = !FileExistsNonEmpty(kManifestPath, 64) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/sfx/poke.wav", 4096) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/sfx/purr.wav", 4096) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/sfx/shake.wav", 4096) ||
                              !FileExistsNonEmpty("/sdcard/baize/audio/wuyin/wu-yu.wav", 65536);
        if (need_bootstrap) {
            BootstrapBaizeTree();
        } else {
            ESP_LOGI(TAG, "[SD-READY] /sdcard/baize/manifest_v1.json already present -> skipping bootstrap");
        }

        SyncBuiltInPixelSpritesToSdLocked();
        EnsureWakeChimePsramAndSdLocked();
        ScanAuditMetricsLocked();
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/poke.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/purr.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/shake.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/sfx/breath_cue.wav");
        CacheFileToPsramLocked("/sdcard/baize/audio/wuyin/wu-yu.wav");
        LogAuditSummary();

        // Cleanly release SDMMC GPIO21/47/14 back to SPI2_HOST for 20MHz ST7789 LCD DMA
        esp_vfs_fat_sdcard_unmount(kMountPoint, card_);
        card_ = nullptr;
        mounted_ = false; // VFS handed off; stats_.mounted & PSRAM WAV cache remain active
        restore_shared_spi_bus();
        return true;
    }

    // Re-initialize SPI2_HOST for ST7789 LCD and synthesize soothing pentatonic SFX into 8MB PSRAM for zero-abort degraded operation
    restore_shared_spi_bus();
    mounted_ = false;
    stats_.mounted = false;
    stats_.mount_mode = "unmounted_psram_degraded";
    ESP_LOGW(TAG,
             "[SD-DEGRADED] Physical /sdcard did not respond on SDSPI (%s) or 1-bit SDMMC (%s) -> "
             "synthesizing PSRAM pentatonic SFX fallback & continuing cleanly without abort!",
             esp_err_to_name(ret), esp_err_to_name(mmc_ret));
    BuildDegradedPsramSfxFallbackLocked();
    return false;
}

BaizeSdAuditStats BaizeSdCard::GetAuditStats() const {
    std::lock_guard<std::mutex> lock(io_mutex_);
    return stats_;
}

void BaizeSdCard::LogAuditSummary() {
    if (!stats_.mounted) {
        ESP_LOGW(TAG, "[SD-AUDIT] /sdcard NOT mounted (mode=%s, PSRAM pentatonic SFX cache=%u files)",
                 stats_.mount_mode.c_str(), (unsigned)psram_wav_cache_.size());
        return;
    }

    struct stat st_poke = {}, st_purr = {}, st_shake = {}, st_breath = {}, st_yu = {}, st_wn = {};
    if (mounted_) {
        stat("/sdcard/baize/audio/sfx/poke.wav", &st_poke);
        stat("/sdcard/baize/audio/sfx/purr.wav", &st_purr);
        stat("/sdcard/baize/audio/sfx/shake.wav", &st_shake);
        stat("/sdcard/baize/audio/sfx/breath_cue.wav", &st_breath);
        stat("/sdcard/baize/audio/wuyin/wu-yu.wav", &st_yu);
        stat("/sdcard/baize/audio/wuyin/white-noise.wav", &st_wn);
    }

    auto wav_sz = [&](const char* p, const struct stat& st) -> long {
        if (st.st_size > 0) return (long)st.st_size;
        auto it = psram_wav_cache_.find(p);
        return (it != psram_wav_cache_.end()) ? (long)it->second.size : 0L;
    };

    ESP_LOGI(TAG,
             "[SD-AUDIT] Mounted='/sdcard' mode='%s' card='%s' cap=%luMB free=%luMB | root_entries=[%s] (factory_preserved=%lu) | "
             "baize_files=%lu baize_bytes=%luB (bootstrapped=%d in %ldms) | "
             "WAVs: poke=%ldB purr=%ldB shake=%ldB breath=%ldB wu-yu=%ldB white-noise=%ldB",
             stats_.mount_mode.c_str(),
             stats_.card_name.empty() ? "SDXC" : stats_.card_name.c_str(),
             (unsigned long)stats_.total_mb,
             (unsigned long)stats_.free_mb,
             stats_.root_entries_csv.c_str(),
             (unsigned long)stats_.factory_root_entries,
             (unsigned long)stats_.baize_file_count,
             (unsigned long)stats_.baize_total_bytes,
             (int)stats_.bootstrapped_this_boot,
             (long)stats_.bootstrap_elapsed_ms,
             wav_sz("/sdcard/baize/audio/sfx/poke.wav", st_poke),
             wav_sz("/sdcard/baize/audio/sfx/purr.wav", st_purr),
             wav_sz("/sdcard/baize/audio/sfx/shake.wav", st_shake),
             wav_sz("/sdcard/baize/audio/sfx/breath_cue.wav", st_breath),
             wav_sz("/sdcard/baize/audio/wuyin/wu-yu.wav", st_yu),
             wav_sz("/sdcard/baize/audio/wuyin/white-noise.wav", st_wn));
}

std::string BaizeSdCard::ResolveSfxWavPath(const char* sfx_key) const {
    if (sfx_key == nullptr || sfx_key[0] == '\0') {
        return "";
    }
    std::string path = std::string("/sdcard/baize/audio/sfx/") + sfx_key;
    if (path.size() < 4 || path.substr(path.size() - 4) != ".wav") {
        path += ".wav";
    }
    if (mounted_ && FileExistsNonEmpty(path.c_str(), 64)) {
        return path;
    }
    std::lock_guard<std::mutex> lock(io_mutex_);
    if (psram_wav_cache_.find(path) != psram_wav_cache_.end()) {
        return path;
    }
    return "";
}

std::string BaizeSdCard::ResolveWuyinWavPath(const std::string& track_code) const {
    if (track_code.empty()) {
        return "";
    }
    std::string hyphen_name = track_code;
    if (track_code == "gong" || track_code == "wu_gong" || track_code == "wu-gong") hyphen_name = "wu-gong";
    else if (track_code == "shang" || track_code == "wu_shang" || track_code == "wu-shang") hyphen_name = "wu-shang";
    else if (track_code == "jue" || track_code == "jiao" || track_code == "wu_jiao" || track_code == "wu-jiao") hyphen_name = "wu-jiao";
    else if (track_code == "zhi" || track_code == "wu_zhi" || track_code == "wu-zhi") hyphen_name = "wu-zhi";
    else if (track_code == "yu" || track_code == "wu_yu" || track_code == "wu-yu") hyphen_name = "wu-yu";
    else if (track_code == "white_noise" || track_code == "white-noise") hyphen_name = "white-noise";

    std::string p = "/sdcard/baize/audio/wuyin/" + hyphen_name + ".wav";
    if (mounted_ && FileExistsNonEmpty(p.c_str(), 64)) {
        return p;
    }
    std::lock_guard<std::mutex> lock(io_mutex_);
    if (psram_wav_cache_.find(p) != psram_wav_cache_.end()) {
        return p;
    }
    // Degraded single-slot PSRAM Wuyin synthesizer: free previous degraded Wuyin track & synthesize requested one (<85ms, 0 leak!)
    if (!mounted_) {
        if (!active_degraded_wuyin_vpath_.empty() && active_degraded_wuyin_vpath_ != p) {
            auto old_it = psram_wav_cache_.find(active_degraded_wuyin_vpath_);
            if (old_it != psram_wav_cache_.end()) {
                if (old_it->second.data != nullptr) {
                    heap_caps_free(old_it->second.data);
                }
                psram_wav_cache_.erase(old_it);
            }
        }
        if (const_cast<BaizeSdCard*>(this)->SynthesizePsramWuyinFallbackLocked(p.c_str(), hyphen_name.c_str())) {
            active_degraded_wuyin_vpath_ = p;
            return p;
        }
    }
    return "";
}

bool BaizeSdCard::LoadSkinTheme(const std::string& skin_id, BaizeSdSkinTheme& out_theme) const {
    // 1. Built-in fallback defaults first
    const SkinPresetDef* preset = &kSkinPresets[0];
    for (const auto& sk : kSkinPresets) {
        if (skin_id == sk.id) {
            preset = &sk;
            break;
        }
    }
    out_theme.skin_id = preset->id;
    out_theme.name_cn = preset->name_cn;
    out_theme.bg_hex = preset->bg_hex;
    out_theme.stage_bg_hex = preset->stage_bg_hex;
    out_theme.border_hex = preset->border_hex;
    out_theme.primary_hex = preset->primary_hex;
    out_theme.secondary_hex = preset->secondary_hex;
    out_theme.fur_hex = preset->fur_hex;
    out_theme.cheek_hex = preset->cheek_hex;
    out_theme.loaded_from_sd = false;

    if (!mounted_) {
        return false;
    }

    std::lock_guard<std::mutex> lock(io_mutex_);
    std::string path = "/sdcard/baize/skins/" + out_theme.skin_id + "/theme.json";
    FILE* f = fopen(path.c_str(), "rb");
    if (!f) return false;

    char buf[512];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    buf[n] = '\0';

    cJSON* root = cJSON_Parse(buf);
    if (!root) return false;

    auto get_u32 = [&](const char* key, uint32_t& dst) {
        cJSON* item = cJSON_GetObjectItem(root, key);
        if (cJSON_IsNumber(item)) dst = static_cast<uint32_t>(item->valuedouble);
    };
    cJSON* nm = cJSON_GetObjectItem(root, "name_cn");
    if (cJSON_IsString(nm) && nm->valuestring[0] != '\0') out_theme.name_cn = nm->valuestring;
    get_u32("bg_hex", out_theme.bg_hex);
    get_u32("stage_bg_hex", out_theme.stage_bg_hex);
    get_u32("border_hex", out_theme.border_hex);
    get_u32("primary_hex", out_theme.primary_hex);
    get_u32("secondary_hex", out_theme.secondary_hex);
    get_u32("fur_hex", out_theme.fur_hex);
    get_u32("cheek_hex", out_theme.cheek_hex);
    cJSON_Delete(root);

    out_theme.loaded_from_sd = true;
    return true;
}

bool BaizeSdCard::LoadSolarTerm(const std::string& solar_term, BaizeSdSolarTerm& out_term) const {
    const SolarTermPresetDef* preset = &kSolarTerms[22]; // default daxue (大雪)
    for (const auto& st : kSolarTerms) {
        if (solar_term == st.code) {
            preset = &st;
            break;
        }
    }
    out_term.code = preset->code;
    out_term.name_cn = preset->name_cn;
    out_term.accent_hex = preset->accent_hex;
    out_term.badge_bg_hex = preset->badge_bg_hex;
    out_term.phenology_note = preset->phenology_note;
    out_term.loaded_from_sd = false;

    if (!mounted_) {
        return false;
    }

    std::lock_guard<std::mutex> lock(io_mutex_);
    std::string path = "/sdcard/baize/solar_terms/" + out_term.code + ".json";
    FILE* f = fopen(path.c_str(), "rb");
    if (!f) return false;

    char buf[384];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    buf[n] = '\0';

    cJSON* root = cJSON_Parse(buf);
    if (!root) return false;

    cJSON* nm = cJSON_GetObjectItem(root, "name_cn");
    if (cJSON_IsString(nm) && nm->valuestring[0] != '\0') out_term.name_cn = nm->valuestring;
    cJSON* pn = cJSON_GetObjectItem(root, "phenology_note");
    if (cJSON_IsString(pn) && pn->valuestring[0] != '\0') out_term.phenology_note = pn->valuestring;
    cJSON* ac = cJSON_GetObjectItem(root, "accent_hex");
    if (cJSON_IsNumber(ac)) out_term.accent_hex = static_cast<uint32_t>(ac->valuedouble);
    cJSON* bg = cJSON_GetObjectItem(root, "badge_bg_hex");
    if (cJSON_IsNumber(bg)) out_term.badge_bg_hex = static_cast<uint32_t>(bg->valuedouble);
    cJSON_Delete(root);

    out_term.loaded_from_sd = true;
    return true;
}

bool BaizeSdCard::ProbeVfsWavHeader(const std::string& path,
                                    uint16_t& out_num_ch,
                                    uint32_t& out_sample_rate,
                                    long& out_data_offset,
                                    uint32_t& out_data_bytes) const {
    out_num_ch = 0;
    out_sample_rate = 0;
    out_data_offset = -1;
    out_data_bytes = 0;
    if (!mounted_ || path.empty()) {
        return false;
    }

    std::lock_guard<std::mutex> lock(io_mutex_);
    FILE* fp = fopen(path.c_str(), "rb");
    if (fp == nullptr) {
        return false;
    }

    uint8_t riff_hdr[12] = {0};
    if (fread(riff_hdr, 1, 12, fp) != 12 ||
        std::memcmp(riff_hdr, "RIFF", 4) != 0 ||
        std::memcmp(riff_hdr + 8, "WAVE", 4) != 0) {
        fclose(fp);
        return false;
    }

    uint16_t audio_fmt = 0;
    uint16_t bits_per_sample = 0;
    while (!feof(fp)) {
        uint8_t chdr[8] = {0};
        if (fread(chdr, 1, 8, fp) != 8) {
            break;
        }
        uint32_t csize = static_cast<uint32_t>(chdr[4]) |
                         (static_cast<uint32_t>(chdr[5]) << 8) |
                         (static_cast<uint32_t>(chdr[6]) << 16) |
                         (static_cast<uint32_t>(chdr[7]) << 24);
        if (std::memcmp(chdr, "fmt ", 4) == 0 && csize >= 16) {
            uint8_t fmt_buf[16] = {0};
            if (fread(fmt_buf, 1, 16, fp) != 16) break;
            audio_fmt = static_cast<uint16_t>(fmt_buf[0] | (fmt_buf[1] << 8));
            out_num_ch = static_cast<uint16_t>(fmt_buf[2] | (fmt_buf[3] << 8));
            out_sample_rate = static_cast<uint32_t>(fmt_buf[4]) |
                              (static_cast<uint32_t>(fmt_buf[5]) << 8) |
                              (static_cast<uint32_t>(fmt_buf[6]) << 16) |
                              (static_cast<uint32_t>(fmt_buf[7]) << 24);
            bits_per_sample = static_cast<uint16_t>(fmt_buf[14] | (fmt_buf[15] << 8));
            if (csize > 16) {
                fseek(fp, static_cast<long>(csize - 16 + (csize & 1)), SEEK_CUR);
            }
        } else if (std::memcmp(chdr, "data", 4) == 0) {
            out_data_offset = ftell(fp);
            out_data_bytes = csize;
            break;
        } else {
            if (fseek(fp, static_cast<long>(csize + (csize & 1)), SEEK_CUR) != 0) {
                break;
            }
        }
    }
    fclose(fp);

    return (audio_fmt == 1 && bits_per_sample == 16 &&
            (out_num_ch == 1 || out_num_ch == 2) &&
            out_sample_rate == 16000 &&
            out_data_offset >= 0 && out_data_bytes >= 64);
}

size_t BaizeSdCard::ReadVfsFileChunk(const std::string& path, long offset, void* dst, size_t byte_count) const {
    if (!mounted_ || path.empty() || offset < 0 || dst == nullptr || byte_count == 0) {
        return 0;
    }
    std::lock_guard<std::mutex> lock(io_mutex_);
    FILE* fp = fopen(path.c_str(), "rb");
    if (fp == nullptr) {
        return 0;
    }
    size_t got = 0;
    if (fseek(fp, offset, SEEK_SET) == 0) {
        got = fread(dst, 1, byte_count, fp);
    }
    fclose(fp);
    return got;
}

bool BaizeSdCard::LoadAcupointCardMeta(const std::string& code, BaizeAcupointCardMeta& out_meta) const {
    const AcupointSeedDef* matched = &kAcupointSeeds[1]; // default AC-ACU-SHENMEN
    for (const auto& ac : kAcupointSeeds) {
        if (code == ac.code) {
            matched = &ac;
            break;
        }
    }
    out_meta.code = code.empty() ? matched->code : code;
    out_meta.name_cn = matched->title_cn;
    out_meta.state_label = matched->state_label;
    out_meta.location_tip = matched->location_tip;
    out_meta.body_part_cn = matched->body_part_cn;
    out_meta.target_rel_x_pct = matched->rel_x_pct;
    out_meta.target_rel_y_pct = matched->rel_y_pct;
    out_meta.loaded_from_sd = false;

    if (!mounted_) {
        return false;
    }

    std::lock_guard<std::mutex> lock(io_mutex_);
    std::string p1 = "/sdcard/baize/acupoints/" + out_meta.code + "/meta.json";
    FILE* f = fopen(p1.c_str(), "rb");
    if (!f) {
        std::string p2 = std::string("/sdcard/baize/acupoints/") + matched->file_stem + ".json";
        f = fopen(p2.c_str(), "rb");
    }
    if (!f) {
        return false;
    }

    char buf[768];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    buf[n] = '\0';

    cJSON* root = cJSON_Parse(buf);
    if (!root) {
        return false;
    }
    cJSON* tc = cJSON_GetObjectItem(root, "title_cn");
    if (cJSON_IsString(tc) && tc->valuestring[0] != '\0') out_meta.name_cn = tc->valuestring;
    cJSON* sl = cJSON_GetObjectItem(root, "state_label");
    if (cJSON_IsString(sl) && sl->valuestring[0] != '\0') out_meta.state_label = sl->valuestring;
    cJSON* bp = cJSON_GetObjectItem(root, "body_part_cn");
    if (cJSON_IsString(bp) && bp->valuestring[0] != '\0') out_meta.body_part_cn = bp->valuestring;
    cJSON* lt = cJSON_GetObjectItem(root, "location_tip");
    if (cJSON_IsString(lt) && lt->valuestring[0] != '\0') out_meta.location_tip = lt->valuestring;
    cJSON* rx = cJSON_GetObjectItem(root, "rel_x_pct");
    if (cJSON_IsNumber(rx)) out_meta.target_rel_x_pct = static_cast<uint8_t>(std::clamp(rx->valueint, 10, 90));
    cJSON* ry = cJSON_GetObjectItem(root, "rel_y_pct");
    if (cJSON_IsNumber(ry)) out_meta.target_rel_y_pct = static_cast<uint8_t>(std::clamp(ry->valueint, 10, 90));
    cJSON_Delete(root);

    out_meta.loaded_from_sd = true;
    return true;
}

bool BaizeSdCard::SaveFortuneTodayCache(const std::string& json_text) {
    if (!mounted_ || json_text.empty()) return false;
    std::lock_guard<std::mutex> lock(io_mutex_);
    return WriteTextFile("/sdcard/baize/cache/fortune_today.json", json_text);
}
