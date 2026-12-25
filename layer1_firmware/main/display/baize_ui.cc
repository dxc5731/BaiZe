// BaiZe Watch Mode wiring v1
#include "baize_ui.h"
#include "watch_mode/baize_watch_mode.h"

using baize_watch::BaizeWatchMode;
#include "baize_screen_mirror.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

#define TAG "BaizeUI"

LV_FONT_DECLARE(font_puhui_14_1);
LV_FONT_DECLARE(font_puhui_20_4);

namespace {

// Warm Guofeng Xuan-Paper Transient Card Palette (Task 2.3 unified aesthetic)
constexpr uint32_t kXuanPaperBgHex     = 0xFAF3E6; // 温润宣纸米白底
constexpr uint32_t kXuanPaperInsetHex  = 0xF2E7D5; // 浅杏宣纸内衬
constexpr uint32_t kCoralBorderHex     = 0xDFB3AE; // 珊瑚浅粉像素细边
constexpr uint32_t kCoralAccentHex     = 0xD67A84; // 珊瑚朱砂柔红强调
constexpr uint32_t kDeepInkTextHex     = 0x5A4A48; // 深褐墨字
constexpr uint32_t kMutedInkTextHex    = 0x8A7673; // 浅褐辅字
constexpr uint32_t kHudTealHex         = 0x6E888C; // 四角无边框浅灰青色
constexpr uint32_t kJadeAccentHex      = 0x6BAE92; // 温玉翠竹青

// 4x4 Bayer ordered dithering matrix scaled to [-0.46875, +0.46875]
constexpr float kBayer4x4[4][4] = {
    {-0.46875f,  0.03125f, -0.34375f,  0.15625f},
    { 0.28125f, -0.21875f,  0.40625f, -0.09375f},
    {-0.28125f,  0.21875f, -0.40625f,  0.09375f},
    { 0.46875f, -0.03125f,  0.34375f, -0.15625f},
};

struct SkinGradientPalette {
    uint32_t top_hex;
    uint32_t mid_hex;
    uint32_t bot_hex;
    uint32_t hud_hex;
    uint32_t card_bg_hex;
    uint32_t card_border_hex;
    uint32_t card_ink_hex;
};

SkinGradientPalette GetSkinPalette(const std::string& skin_id) {
    if (skin_id == "ink_wash") {
        return {0xD5DCE0, 0xECECE8, 0xE5DFD3, 0x5B6B70, 0xF4F1EA, 0x9FAAB0, 0x3D464A};
    }
    if (skin_id == "chibi_cute") {
        return {0xFBE4EA, 0xFDF2F4, 0xFFF5E4, 0x94727C, 0xFFF7F6, 0xEAA8B6, 0x61474D};
    }
    // Default flagship: pixel_classic (Image B exact celadon -> creamy jade -> warm rice-paper)
    return {0xCBE9EE, 0xECF4F0, 0xF7EFE0, kHudTealHex, kXuanPaperBgHex, kCoralBorderHex, kDeepInkTextHex};
}

inline uint16_t PackRgb565Le(int r, int g, int b) {
    uint16_t r5 = static_cast<uint16_t>(std::clamp(r, 0, 255) >> 3) & 0x1Fu;
    uint16_t g6 = static_cast<uint16_t>(std::clamp(g, 0, 255) >> 2) & 0x3Fu;
    uint16_t b5 = static_cast<uint16_t>(std::clamp(b, 0, 255) >> 3) & 0x1Fu;
    return static_cast<uint16_t>((r5 << 11) | (g6 << 5) | b5);
}

inline uint16_t FilterRgb565ForSkin(uint16_t c565, int skin_mode) {
    if (skin_mode == 0) {
        return c565; // pixel_classic: 1:1 native color
    }
    int r = (((c565 >> 11) & 0x1F) * 527 + 23) >> 6;
    int g = (((c565 >> 5) & 0x3F) * 259 + 33) >> 6;
    int b = ((c565 & 0x1F) * 527 + 23) >> 6;

    if (skin_mode == 1) {
        // ink_wash: Sumi monochrome Xuan-paper shading + selective cinnabar accent on rosy heart/blush
        int lum = (77 * r + 150 * g + 29 * b) >> 8;
        int redness = r - ((140 * g + 116 * b) >> 8);
        int ir = std::min(255, (lum * 248) / 256 + 4);
        int ig = std::min(255, (lum * 250) / 256 + 5);
        int ib = std::min(255, (lum * 253) / 256 + 7);
        if (redness > 14) {
            int w = std::min(165, (redness - 14) * 3); // 0..165 / 256 cinnabar retention
            int cr = std::min(255, (r * 245) / 256 + 12);
            int cg = (g * 214) / 256;
            int cb = (b * 210) / 256;
            r = (ir * (256 - w) + cr * w) >> 8;
            g = (ig * (256 - w) + cg * w) >> 8;
            b = (ib * (256 - w) + cb * w) >> 8;
        } else {
            r = ir;
            g = ig;
            b = ib;
        }
        return PackRgb565Le(r, g, b);
    }

    // chibi_cute: warm pastel sakura-cream boost
    int mean = (r + g + b) / 3;
    int nr = mean + ((r - mean) * 302) / 256 + 5;
    int ng = mean + ((g - mean) * 270) / 256 + 1;
    int nb = mean + ((b - mean) * 276) / 256 + 3;
    return PackRgb565Le(nr, ng, nb);
}

void StyleCleanBox(lv_obj_t* obj) {
    lv_obj_set_style_pad_all(obj, 0, 0);
    lv_obj_set_style_border_width(obj, 0, 0);
    lv_obj_set_scrollbar_mode(obj, LV_SCROLLBAR_MODE_OFF);
    lv_obj_remove_flag(obj, LV_OBJ_FLAG_SCROLLABLE);
}

void StyleXuanPaperCard(lv_obj_t* obj, const SkinGradientPalette& pal, int radius = 8, int border_w = 1) {
    StyleCleanBox(obj);
    lv_obj_set_style_bg_color(obj, lv_color_hex(pal.card_bg_hex), 0);
    lv_obj_set_style_bg_opa(obj, LV_OPA_90, 0);
    lv_obj_set_style_border_width(obj, border_w, 0);
    lv_obj_set_style_border_color(obj, lv_color_hex(pal.card_border_hex), 0);
    lv_obj_set_style_radius(obj, radius, 0);
    lv_obj_set_style_shadow_width(obj, 0, 0);
}

void RecursiveCancelAnims(lv_obj_t* obj) {
    if (obj == nullptr) return;
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; ++i) {
        RecursiveCancelAnims(lv_obj_get_child(obj, static_cast<int32_t>(i)));
    }
    lv_anim_delete(obj, nullptr);
}

const char* WuyinToastNameCn(const std::string& tr) {
    if (tr == "wu-gong" || tr == "wu_gong" || tr == "gong") return "♪ 宫音·健脾";
    if (tr == "wu-shang" || tr == "wu_shang" || tr == "shang") return "♪ 商音·润肺";
    if (tr == "wu-jiao" || tr == "wu_jiao" || tr == "jue" || tr == "jiao") return "♪ 角音·疏肝";
    if (tr == "wu-zhi" || tr == "wu_zhi" || tr == "zhi") return "♪ 徵音·养心";
    if (tr == "wu-yu" || tr == "wu_yu" || tr == "yu") return "♪ 羽音·安眠";
    if (tr == "white-noise" || tr == "white_noise") return "♪ 雨声·伴眠";
    return "";
}

uint32_t DarkenHexColor(uint32_t hex, int num = 200, int den = 256) {
    int r = (((hex >> 16) & 0xFF) * num) / den;
    int g = (((hex >> 8) & 0xFF) * num) / den;
    int b = ((hex & 0xFF) * num) / den;
    return (static_cast<uint32_t>(std::clamp(r, 0, 255)) << 16) |
           (static_cast<uint32_t>(std::clamp(g, 0, 255)) << 8) |
           static_cast<uint32_t>(std::clamp(b, 0, 255));
}

std::string FormatWakeWordHudText(const std::string& raw_cn) {
    const std::string src = raw_cn.empty() ? "白泽白泽" : raw_cn;
    constexpr size_t kMaxCodepoints = 8; // >= 6 chars guaranteed full display without touching eye or left HUD
    size_t i = 0;
    size_t cp_count = 0;
    size_t cut_at_7 = src.size();
    while (i < src.size()) {
        unsigned char c = static_cast<unsigned char>(src[i]);
        size_t step = 1;
        if ((c & 0x80u) == 0) {
            step = 1;
        } else if ((c & 0xE0u) == 0xC0u) {
            step = 2;
        } else if ((c & 0xF0u) == 0xE0u) {
            step = 3;
        } else if ((c & 0xF8u) == 0xF0u) {
            step = 4;
        }
        if (i + step > src.size()) {
            break;
        }
        i += step;
        cp_count++;
        if (cp_count == kMaxCodepoints - 1) {
            cut_at_7 = i;
        }
        if (cp_count > kMaxCodepoints) {
            return "唤醒词：" + src.substr(0, cut_at_7) + "…";
        }
    }
    return "唤醒词：" + src;
}

int SolarSeasonIndex(const std::string& term_code) {
    // 0=winter (❄), 1=spring, 2=summer, 3=autumn
    if (term_code == "lichun" || term_code == "yushui" || term_code == "jingzhe" ||
        term_code == "chunfen" || term_code == "qingming" || term_code == "guyu") {
        return 1;
    }
    if (term_code == "lixia" || term_code == "xiaoman" || term_code == "mangzhong" ||
        term_code == "xiazhi" || term_code == "xiaoshu" || term_code == "dashu") {
        return 2;
    }
    if (term_code == "liqiu" || term_code == "chushu" || term_code == "bailu" ||
        term_code == "qiufen" || term_code == "hanlu" || term_code == "shuangjiang") {
        return 3;
    }
    return 0;
}

} // namespace

BaizeStageDisplay::BaizeStageDisplay(esp_lcd_panel_io_handle_t panel_io, esp_lcd_panel_handle_t panel,
                                     int width, int height, int offset_x, int offset_y,
                                     bool mirror_x, bool mirror_y, bool swap_xy, DisplayFonts fonts)
    : SpiLcdDisplay(panel_io, panel, width, height, offset_x, offset_y, mirror_x, mirror_y, swap_xy, fonts) {
    BaizeSdCard::GetInstance().LoadSkinTheme("pixel_classic", active_skin_);
    BaizeSdCard::GetInstance().LoadSolarTerm(BaizeSdCard::ResolveCurrentSolarTermCode(), active_term_);
    AllocateAndPreloadPsramAssets();
    BuildStageUi();
    // Demo Round: key-triggered PC mirror hook (LV_EVENT_FLUSH_START, pre-byteswap native RGB565 -> PSRAM shadow)
    BaizeScreenMirror::GetInstance().AttachDisplay(display_, width_, height_, [this]() {
        RequestBaizeFullRedraw();
    });
}

BaizeStageDisplay::~BaizeStageDisplay() {
    BaizeScreenMirror::GetInstance().Stop("display_destroyed");
    {
        DisplayLockGuard lock(this);
        DestroyHintToastLocked();
        if (mirror_dot_ != nullptr) {
            lv_obj_delete(mirror_dot_);
            mirror_dot_ = nullptr;
        }
    }
    {
        DisplayLockGuard lock(this);
        BaizeWatchMode::Get().DetachLocked();
        if (anim_timer_ != nullptr) {
            lv_timer_delete(anim_timer_);
            anim_timer_ = nullptr;
        }
        DestroyPulsePillLocked();
        DestroyWuyinToastLocked();
        DestroyHdViewfinderLocked();
        DestroyBreathingOverlayLocked();
        DestroyFortuneOverlayLocked();
        DestroyAcupointOverlayLocked();
        DestroyPairingOverlayLocked();
    }

    auto free_psram = [](void*& p) {
        if (p != nullptr) {
            heap_caps_free(p);
            p = nullptr;
        }
    };
    void* p_bg = psram_bg_rgb565_;
    void* p_pool = psram_sprite_pool_;
    void* p_act = psram_active_frame_;
    free_psram(p_bg);
    free_psram(p_pool);
    free_psram(p_act);
    psram_bg_rgb565_ = nullptr;
    psram_sprite_pool_ = nullptr;
    psram_active_frame_ = nullptr;

    for (size_t i = 0; i < BaizePixelAssets::kPoseCount; ++i) {
        if (mouth_patches_[i].mid_buf) heap_caps_free(mouth_patches_[i].mid_buf);
        if (mouth_patches_[i].open_buf) heap_caps_free(mouth_patches_[i].open_buf);
    }
    auto free_icon = [](HudIconRuntime& ic) {
        if (ic.data != nullptr) {
            heap_caps_free(ic.data);
            ic.data = nullptr;
        }
    };
    free_icon(icon_net_online_);
    free_icon(icon_net_reconn_);
    free_icon(icon_net_offline_);
    free_icon(icon_eye_open_);
    free_icon(icon_eye_closed_);
    free_icon(icon_wuyin_note_);
    for (int i = 0; i < 4; ++i) free_icon(icon_solar_[i]);
}

void BaizeStageDisplay::AllocateAndPreloadPsramAssets() {
    int64_t t0_us = esp_timer_get_time();

    // 1. 150 KB PSRAM pre-rendered 320x240 RGB565 dithered gradient canvas
    const size_t bg_bytes = static_cast<size_t>(width_) * static_cast<size_t>(height_) * sizeof(uint16_t);
    psram_bg_rgb565_ = static_cast<uint16_t*>(
        heap_caps_malloc(bg_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (psram_bg_rgb565_ != nullptr) {
        std::memset(&bg_img_dsc_, 0, sizeof(bg_img_dsc_));
        bg_img_dsc_.header.magic = LV_IMAGE_HEADER_MAGIC;
        bg_img_dsc_.header.cf = LV_COLOR_FORMAT_RGB565;
        bg_img_dsc_.header.flags = 0;
        bg_img_dsc_.header.w = width_;
        bg_img_dsc_.header.h = height_;
        bg_img_dsc_.header.stride = width_ * 2;
        bg_img_dsc_.data_size = bg_bytes;
        bg_img_dsc_.data = reinterpret_cast<const uint8_t*>(psram_bg_rgb565_);
    }

    // Consecutive frames of a pose fit together. Other poses decode when first displayed.
    const size_t pool_bytes = kSpriteCacheSlots * BaizePixelAssets::kSpriteRawFrameBytes;
    psram_sprite_pool_ = static_cast<uint8_t*>(
        heap_caps_malloc(pool_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (psram_sprite_pool_ != nullptr) {
        for (uint8_t pid = 0; pid < static_cast<uint8_t>(BaizePixelAssets::kPoseCount); ++pid) {
            const auto& pe = BaizePixelAssets::GetPoseEntry(static_cast<BaizePixelAssets::PoseId>(pid));

            // Unpack 16x12 mouth lip-sync patches for upright sitting emotions
            if (pe.has_mouth_patch) {
                mouth_patches_[pid].x = pe.mouth_x;
                mouth_patches_[pid].y = pe.mouth_y;
                mouth_patches_[pid].mid_buf = static_cast<uint8_t*>(
                    heap_caps_malloc(BaizePixelAssets::kMouthPatchRawBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
                );
                mouth_patches_[pid].open_buf = static_cast<uint8_t*>(
                    heap_caps_malloc(BaizePixelAssets::kMouthPatchRawBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
                );
                if (mouth_patches_[pid].mid_buf && mouth_patches_[pid].open_buf) {
                    bool ok1 = BaizePixelAssets::UnpackRleToBuffer(
                        pe.mouth_mid_rle, mouth_patches_[pid].mid_buf, BaizePixelAssets::kMouthPatchRawBytes
                    );
                    bool ok2 = BaizePixelAssets::UnpackRleToBuffer(
                        pe.mouth_open_rle, mouth_patches_[pid].open_buf, BaizePixelAssets::kMouthPatchRawBytes
                    );
                    mouth_patches_[pid].valid = (ok1 && ok2);
                }
            }
        }
    }

    // 3. 99.2 KB PSRAM 184x184 RGB565A8 1:1 active display frame buffer
    const size_t active_bytes = static_cast<size_t>(BaizePixelAssets::kSpriteDispW) *
                                static_cast<size_t>(BaizePixelAssets::kSpriteDispH) * 3u;
    psram_active_frame_ = static_cast<uint8_t*>(
        heap_caps_calloc(1, active_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (psram_active_frame_ != nullptr) {
        std::memset(&active_sprite_dsc_, 0, sizeof(active_sprite_dsc_));
        active_sprite_dsc_.header.magic = LV_IMAGE_HEADER_MAGIC;
        active_sprite_dsc_.header.cf = LV_COLOR_FORMAT_RGB565A8;
        active_sprite_dsc_.header.flags = 0;
        active_sprite_dsc_.header.w = BaizePixelAssets::kSpriteDispW;
        active_sprite_dsc_.header.h = BaizePixelAssets::kSpriteDispH;
        active_sprite_dsc_.header.stride = BaizePixelAssets::kSpriteDispW * 2;
        active_sprite_dsc_.data_size = active_bytes;
        active_sprite_dsc_.data = psram_active_frame_;
    }

    // 4. Unpack 4-corner pixel HUD micro-icons into PSRAM RGB565A8 descriptors
    auto load_icon = [](const char* name, HudIconRuntime& out) {
        const auto* entry = BaizePixelAssets::FindHudIcon(name);
        if (entry == nullptr) return;
        size_t sz = static_cast<size_t>(entry->w) * static_cast<size_t>(entry->h) * 3u;
        out.data = static_cast<uint8_t*>(heap_caps_malloc(sz, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (out.data == nullptr) return;
        if (!BaizePixelAssets::UnpackRleToBuffer(entry->rle, out.data, sz)) {
            heap_caps_free(out.data);
            out.data = nullptr;
            return;
        }
        std::memset(&out.dsc, 0, sizeof(out.dsc));
        out.dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
        out.dsc.header.cf = LV_COLOR_FORMAT_RGB565A8;
        out.dsc.header.flags = 0;
        out.dsc.header.w = entry->w;
        out.dsc.header.h = entry->h;
        out.dsc.header.stride = entry->w * 2;
        out.dsc.data_size = sz;
        out.dsc.data = out.data;
    };

    load_icon("net_online", icon_net_online_);
    load_icon("net_reconnecting", icon_net_reconn_);
    load_icon("net_offline", icon_net_offline_);
    load_icon("eye_open", icon_eye_open_);
    load_icon("eye_closed", icon_eye_closed_);
    load_icon("wuyin_note", icon_wuyin_note_);
    load_icon("solar_winter", icon_solar_[0]);
    load_icon("solar_spring", icon_solar_[1]);
    load_icon("solar_summer", icon_solar_[2]);
    load_icon("solar_autumn", icon_solar_[3]);

    float dt_ms = (esp_timer_get_time() - t0_us) / 1000.0f;
    ESP_LOGI(TAG,
             "[PIXEL-ENGINE] Reserved %u PSRAM sprite slots (%u B) + 150KB dithered canvas in %.2f ms "
             "(free_sram=%lu B, min_sram=%lu B, free_psram=%lu B)",
             static_cast<unsigned>(kSpriteCacheSlots), static_cast<unsigned>(pool_bytes), dt_ms,
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
}

void BaizeStageDisplay::RenderDitheredBackgroundLocked() {
    if (psram_bg_rgb565_ == nullptr) return;
    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);

    const float tr = static_cast<float>((pal.top_hex >> 16) & 0xFF);
    const float tg = static_cast<float>((pal.top_hex >> 8) & 0xFF);
    const float tb = static_cast<float>(pal.top_hex & 0xFF);

    const float mr = static_cast<float>((pal.mid_hex >> 16) & 0xFF);
    const float mg = static_cast<float>((pal.mid_hex >> 8) & 0xFF);
    const float mb = static_cast<float>(pal.mid_hex & 0xFF);

    const float br = static_cast<float>((pal.bot_hex >> 16) & 0xFF);
    const float bg = static_cast<float>((pal.bot_hex >> 8) & 0xFF);
    const float bb = static_cast<float>(pal.bot_hex & 0xFF);

    constexpr float kMidStop = 0.54f;
    const float inv_h = 1.0f / static_cast<float>(std::max(1, height_ - 1));

    for (int y = 0; y < height_; ++y) {
        float t = static_cast<float>(y) * inv_h;
        float r_row, g_row, b_row;
        if (t <= kMidStop) {
            float u = t / kMidStop;
            float us = u * (0.75f + 0.25f * u * (3.0f - 2.0f * u));
            r_row = tr + (mr - tr) * us;
            g_row = tg + (mg - tg) * us;
            b_row = tb + (mb - tb) * us;
        } else {
            float u = (t - kMidStop) / (1.0f - kMidStop);
            float us = u * (0.75f + 0.25f * u * (3.0f - 2.0f * u));
            r_row = mr + (br - mr) * us;
            g_row = mg + (bg - mg) * us;
            b_row = mb + (bb - mb) * us;
        }

        uint16_t* dst_row = psram_bg_rgb565_ + y * width_;
        const float* bayer_row = kBayer4x4[y & 3];
        for (int x = 0; x < width_; ++x) {
            float d = bayer_row[x & 3];
            int ri = static_cast<int>(std::lround(r_row + d * 6.5f));
            int gi = static_cast<int>(std::lround(g_row + d * 3.25f));
            int bi = static_cast<int>(std::lround(b_row + d * 6.5f));
            dst_row[x] = PackRgb565Le(ri, gi, bi);
        }
    }
    if (bg_img_ != nullptr) {
        lv_obj_invalidate(bg_img_);
    }
}

void BaizeStageDisplay::BlitSprite2xToActiveBufferLocked(BaizePixelAssets::PoseId pose,
                                                         uint8_t frame_idx,
                                                         uint8_t mouth_level) {
    if (psram_sprite_pool_ == nullptr || psram_active_frame_ == nullptr) {
        return;
    }

    const auto& pe = BaizePixelAssets::GetPoseEntry(pose);
    uint8_t clamped_f = (pe.frame_count > 0) ? (frame_idx % pe.frame_count) : 0;
    int skin_mode = (active_skin_.skin_id == "ink_wash") ? 1
                    : ((active_skin_.skin_id == "chibi_cute") ? 2 : 0);

    if (rendered_pose_ == static_cast<int>(pose) &&
        rendered_frame_ == static_cast<int>(clamped_f) &&
        rendered_mouth_ == static_cast<int>(mouth_level) &&
        rendered_skin_id_ == active_skin_.skin_id) {
        return; // Zero redundant 2x blit & zero redundant SPI LCD traffic!
    }
    const size_t global_frame = pe.first_global_frame + clamped_f;
    const size_t slot = global_frame % kSpriteCacheSlots;
    auto* src_frame = psram_sprite_pool_ + slot * BaizePixelAssets::kSpriteRawFrameBytes;
    if (sprite_cache_ids_[slot] != static_cast<int>(global_frame)) {
        auto& sd = BaizeSdCard::GetInstance();
        if (!sd.IsLiveVfsMounted() || !sd.LoadCustomPixelSpriteFrame(
                "pixel_classic", pe.code, clamped_f, src_frame, BaizePixelAssets::kSpriteRawFrameBytes)) {
            if (!BaizePixelAssets::UnpackRleToBuffer(BaizePixelAssets::GetGlobalFrameRle(global_frame),
                    src_frame, BaizePixelAssets::kSpriteRawFrameBytes)) {
                sprite_cache_ids_[slot] = -1;
                return;
            }
        }
        sprite_cache_ids_[slot] = static_cast<int>(global_frame);
    }
    rendered_pose_ = static_cast<int>(pose);
    rendered_frame_ = static_cast<int>(clamped_f);
    rendered_mouth_ = static_cast<int>(mouth_level);
    rendered_skin_id_ = active_skin_.skin_id;

    constexpr int kGW = BaizePixelAssets::kSpriteGridW; // 92
    constexpr int kGH = BaizePixelAssets::kSpriteGridH; // 92
    constexpr int kDW = BaizePixelAssets::kSpriteDispW; // 184
    constexpr int kDH = BaizePixelAssets::kSpriteDispH; // 184

    const uint16_t* src_c565 = reinterpret_cast<const uint16_t*>(src_frame);
    const uint8_t* src_a8 = src_frame + (kGW * kGH * 2);

    uint16_t* dst_c565 = reinterpret_cast<uint16_t*>(psram_active_frame_);
    uint8_t* dst_a8 = psram_active_frame_ + (kDW * kDH * 2);

    // 1. Crisp 2x integer nearest-neighbor blit (each 92x92 pixel -> clean 2x2 block in 184x184)
    for (int gy = 0; gy < kGH; ++gy) {
        const uint16_t* s_col_row = src_c565 + gy * kGW;
        const uint8_t* s_alp_row = src_a8 + gy * kGW;

        uint16_t* d_col_r0 = dst_c565 + (gy * 2) * kDW;
        uint16_t* d_col_r1 = d_col_r0 + kDW;
        uint8_t* d_alp_r0 = dst_a8 + (gy * 2) * kDW;
        uint8_t* d_alp_r1 = d_alp_r0 + kDW;

        for (int gx = 0; gx < kGW; ++gx) {
            uint8_t a = s_alp_row[gx];
            uint16_t c = (a > 0) ? FilterRgb565ForSkin(s_col_row[gx], skin_mode) : 0u;
            int dx = gx * 2;
            d_col_r0[dx] = c;
            d_col_r0[dx + 1] = c;
            d_col_r1[dx] = c;
            d_col_r1[dx + 1] = c;

            d_alp_r0[dx] = a;
            d_alp_r0[dx + 1] = a;
            d_alp_r1[dx] = a;
            d_alp_r1[dx + 1] = a;
        }
    }

    // 2. Overlay 16x12 dynamic ω-mouth lip-sync patch during SPEAKING on upright emotions
    uint8_t p_idx = static_cast<uint8_t>(pose);
    if (mouth_level > 0 && pose != BaizePixelAssets::kPoseSpeaking &&
        p_idx < static_cast<uint8_t>(BaizePixelAssets::kPoseCount) &&
        mouth_patches_[p_idx].valid) {
        const auto& mp = mouth_patches_[p_idx];
        const uint8_t* p_buf = (mouth_level >= 2) ? mp.open_buf : mp.mid_buf;
        if (p_buf != nullptr) {
            constexpr int kPW = static_cast<int>(BaizePixelAssets::kMouthPatchW); // 16
            constexpr int kPH = static_cast<int>(BaizePixelAssets::kMouthPatchH); // 12
            const uint16_t* p_c565 = reinterpret_cast<const uint16_t*>(p_buf);
            const uint8_t* p_a8 = p_buf + (kPW * kPH * 2);

            // Compensate for per-frame upper-body breath (-1px Y) or proud head-tilt (+1px X)
            // so the speaking mouth stays 100% locked directly beneath BaiZe's nose on every frame!
            int frame_dx = 0;
            int frame_dy = 0;
            if ((pose == BaizePixelAssets::kPoseCalm || pose == BaizePixelAssets::kPoseHappy ||
                 pose == BaizePixelAssets::kPoseEmpathetic) && clamped_f == 1) {
                frame_dy = -1;
            } else if (pose == BaizePixelAssets::kPoseProud && clamped_f == 1) {
                frame_dx = 1;
            }

            for (int py = 0; py < kPH; ++py) {
                int gy = static_cast<int>(mp.y) + py + frame_dy;
                if (gy < 0 || gy >= kGH) continue;
                uint16_t* d_col_r0 = dst_c565 + (gy * 2) * kDW;
                uint16_t* d_col_r1 = d_col_r0 + kDW;
                uint8_t* d_alp_r0 = dst_a8 + (gy * 2) * kDW;
                uint8_t* d_alp_r1 = d_alp_r0 + kDW;

                for (int px = 0; px < kPW; ++px) {
                    int gx = static_cast<int>(mp.x) + px + frame_dx;
                    if (gx < 0 || gx >= kGW) continue;
                    uint8_t a = p_a8[py * kPW + px];
                    if (a == 0) continue;
                    uint16_t c = FilterRgb565ForSkin(p_c565[py * kPW + px], skin_mode);
                    int dx = gx * 2;
                    d_col_r0[dx] = c;
                    d_col_r0[dx + 1] = c;
                    d_col_r1[dx] = c;
                    d_col_r1[dx + 1] = c;
                    d_alp_r0[dx] = a;
                    d_alp_r0[dx + 1] = a;
                    d_alp_r1[dx] = a;
                    d_alp_r1[dx + 1] = a;
                }
            }
        }
    }

    if (sprite_img_ != nullptr) {
        lv_obj_invalidate(sprite_img_);
    }
}

void BaizeStageDisplay::BuildStageUi() {
    DisplayLockGuard lock(this);
    lv_obj_t* scr = lv_screen_active();
    BaizeWatchMode::Get().AttachLocked(scr, [this]() { EnforceOverlayZOrderLocked(); });

    if (container_ != nullptr) {
        lv_obj_add_flag(container_, LV_OBJ_FLAG_HIDDEN);
    }

    StyleCleanBox(scr);
    lv_obj_set_style_bg_color(scr, lv_color_hex(0xECF4F0), 0);
    lv_obj_set_style_text_font(scr, &font_puhui_14_1, 0);

    // 1. Full-screen 320x240 Guofeng Ordered-Dithered Gradient Background Canvas (PSRAM)
    RenderDitheredBackgroundLocked();
    if (psram_bg_rgb565_ != nullptr) {
        bg_img_ = lv_image_create(scr);
        lv_image_set_src(bg_img_, &bg_img_dsc_);
        lv_obj_set_pos(bg_img_, 0, 0);
        lv_obj_remove_flag(bg_img_, LV_OBJ_FLAG_CLICKABLE);
    }

    // 2. Main Pixel BaiZe Stage Sprite (184x184 = 76.7% of screen height, centered at (68, 28))
    if (psram_active_frame_ != nullptr) {
        sprite_img_ = lv_image_create(scr);
        lv_image_set_src(sprite_img_, &active_sprite_dsc_);
        lv_obj_set_pos(sprite_img_, (width_ - BaizePixelAssets::kSpriteDispW) / 2, 28);
        lv_obj_remove_flag(sprite_img_, LV_OBJ_FLAG_CLICKABLE);
        BlitSprite2xToActiveBufferLocked(BaizePixelAssets::kPoseCalm, 0, 0);
    }

    // 3. Four-Corner Minimalist Low-Contrast Micro-HUD
    // (A) Top-Left: 18x12 Auspicious Cloud Signal Icon + Optional Guest Isolation Capsule ("访客")
    if (icon_net_offline_.data != nullptr) {
        net_icon_img_ = lv_image_create(scr);
        lv_image_set_src(net_icon_img_, &icon_net_offline_.dsc);
        lv_obj_set_pos(net_icon_img_, 10, 9);
        lv_obj_remove_flag(net_icon_img_, LV_OBJ_FLAG_CLICKABLE);
    }

    guest_pill_lbl_ = lv_label_create(scr);
    lv_obj_set_style_text_font(guest_pill_lbl_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(guest_pill_lbl_, lv_color_hex(0x7D5F62), 0);
    lv_obj_set_style_bg_color(guest_pill_lbl_, lv_color_hex(kXuanPaperBgHex), 0);
    lv_obj_set_style_bg_opa(guest_pill_lbl_, LV_OPA_80, 0);
    lv_obj_set_style_border_width(guest_pill_lbl_, 1, 0);
    lv_obj_set_style_border_color(guest_pill_lbl_, lv_color_hex(kCoralBorderHex), 0);
    lv_obj_set_style_radius(guest_pill_lbl_, 7, 0);
    lv_obj_set_style_pad_left(guest_pill_lbl_, 5, 0);
    lv_obj_set_style_pad_right(guest_pill_lbl_, 5, 0);
    lv_obj_set_style_pad_top(guest_pill_lbl_, 0, 0);
    lv_obj_set_style_pad_bottom(guest_pill_lbl_, 0, 0);
    lv_label_set_text(guest_pill_lbl_, "访客");
    lv_obj_set_pos(guest_pill_lbl_, 32, 7);
    lv_obj_add_flag(guest_pill_lbl_, LV_OBJ_FLAG_HIDDEN);

    // (B) Top-Right: "唤醒词：xxx" (left of eye, >=6 chars clear room) + Optional 10x12 `♪` + 16x12 Eyelash Eye
    wake_word_lbl_ = lv_label_create(scr);
    lv_obj_set_style_text_font(wake_word_lbl_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(wake_word_lbl_, lv_color_hex(DarkenHexColor(kHudTealHex)), 0);
    lv_obj_set_style_bg_opa(wake_word_lbl_, LV_OPA_TRANSP, 0);
    lv_obj_remove_flag(wake_word_lbl_, LV_OBJ_FLAG_CLICKABLE);
    lv_label_set_text(wake_word_lbl_, FormatWakeWordHudText(wake_word_cn_).c_str());
    lv_obj_align(wake_word_lbl_, LV_ALIGN_TOP_RIGHT, -(10 + 16 + 6), 7);

    if (icon_wuyin_note_.data != nullptr) {
        wuyin_note_img_ = lv_image_create(scr);
        lv_image_set_src(wuyin_note_img_, &icon_wuyin_note_.dsc);
        lv_obj_set_pos(wuyin_note_img_, width_ - 10 - 16 - 4 - 10, 9);
        lv_obj_remove_flag(wuyin_note_img_, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_add_flag(wuyin_note_img_, LV_OBJ_FLAG_HIDDEN);
    }
    if (icon_eye_open_.data != nullptr) {
        eye_icon_img_ = lv_image_create(scr);
        lv_image_set_src(eye_icon_img_, &icon_eye_open_.dsc);
        lv_obj_set_pos(eye_icon_img_, width_ - 10 - 16, 9);
        lv_obj_remove_flag(eye_icon_img_, LV_OBJ_FLAG_CLICKABLE);
    }

    // (C) Bottom-Left: Borderless `#6E888C` Calibrated Temperature & Humidity (`26.0℃ · 59%`)
    env_corner_lbl_ = lv_label_create(scr);
    lv_obj_set_style_text_font(env_corner_lbl_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(env_corner_lbl_, lv_color_hex(kHudTealHex), 0);
    lv_obj_set_style_bg_opa(env_corner_lbl_, LV_OPA_TRANSP, 0);
    lv_label_set_text(env_corner_lbl_, "--.-℃ · --%");
    lv_obj_align(env_corner_lbl_, LV_ALIGN_BOTTOM_LEFT, 10, -7);

    // (D) Bottom-Right: 12x12 Seasonal Pixel Icon + 2-char Solar Term (`大雪`)
    solar_box_ = lv_obj_create(scr);
    lv_obj_set_size(solar_box_, LV_SIZE_CONTENT, 16);
    lv_obj_set_style_bg_opa(solar_box_, LV_OPA_TRANSP, 0);
    StyleCleanBox(solar_box_);
    lv_obj_set_style_pad_column(solar_box_, 4, 0);
    lv_obj_set_flex_flow(solar_box_, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(solar_box_, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_remove_flag(solar_box_, LV_OBJ_FLAG_CLICKABLE);

    if (icon_solar_[0].data != nullptr) {
        solar_icon_img_ = lv_image_create(solar_box_);
        lv_image_set_src(solar_icon_img_, &icon_solar_[0].dsc);
    }
    solar_corner_lbl_ = lv_label_create(solar_box_);
    lv_obj_set_style_text_font(solar_corner_lbl_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(solar_corner_lbl_, lv_color_hex(kHudTealHex), 0);
    lv_label_set_text(solar_corner_lbl_, "大雪");
    lv_obj_align(solar_box_, LV_ALIGN_BOTTOM_RIGHT, -10, -7);

    // 4. Top-layer full-screen pure-black dimming curtain (Round 5 <=0.8 lux night sleep)
    dark_curtain_ = lv_obj_create(lv_layer_top());
    lv_obj_set_size(dark_curtain_, width_, height_);
    lv_obj_align(dark_curtain_, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(dark_curtain_, lv_color_hex(0x000000), 0);
    lv_obj_set_style_bg_opa(dark_curtain_, LV_OPA_TRANSP, 0);
    StyleCleanBox(dark_curtain_);
    lv_obj_remove_flag(dark_curtain_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(dark_curtain_, LV_OBJ_FLAG_HIDDEN);

    RefreshCornerHudLocked();

    // 90ms (11.1 FPS) zero-stutter sprite & transient micro-animation timer
    anim_timer_ = lv_timer_create([](lv_timer_t* t) {
        auto* self = static_cast<BaizeStageDisplay*>(lv_timer_get_user_data(t));
        if (self != nullptr) {
            self->OnAnimTimerLocked();
        }
    }, 90, this);
}

void BaizeStageDisplay::RefreshCornerHudLocked() {
    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);

    // Top-left cloud signal icon
    if (net_icon_img_ != nullptr) {
        if (net_status_ >= 2 && icon_net_online_.data != nullptr) {
            lv_image_set_src(net_icon_img_, &icon_net_online_.dsc);
        } else if (net_status_ == 1 && icon_net_reconn_.data != nullptr) {
            lv_image_set_src(net_icon_img_, &icon_net_reconn_.dsc);
        } else if (icon_net_offline_.data != nullptr) {
            lv_image_set_src(net_icon_img_, &icon_net_offline_.dsc);
        }
    }

    // Guest isolation badge ("访客" ONLY in guest mode; 100% hidden in Owner mode!)
    if (guest_pill_lbl_ != nullptr) {
        if (is_guest_) {
            lv_obj_set_style_bg_color(guest_pill_lbl_, lv_color_hex(pal.card_bg_hex), 0);
            lv_obj_set_style_border_color(guest_pill_lbl_, lv_color_hex(pal.card_border_hex), 0);
            lv_obj_remove_flag(guest_pill_lbl_, LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(guest_pill_lbl_, LV_OBJ_FLAG_HIDDEN);
        }
    }

    // Top-right eyelash eye + optional Wuyin musical note `♪` + "唤醒词：xxx" pinned to its left
    if (eye_icon_img_ != nullptr) {
        if (vision_privacy_ && icon_eye_open_.data != nullptr) {
            lv_image_set_src(eye_icon_img_, &icon_eye_open_.dsc);
        } else if (!vision_privacy_ && icon_eye_closed_.data != nullptr) {
            lv_image_set_src(eye_icon_img_, &icon_eye_closed_.dsc);
        }
    }
    if (wuyin_note_img_ != nullptr) {
        if (wuyin_active_) {
            lv_obj_remove_flag(wuyin_note_img_, LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(wuyin_note_img_, LV_OBJ_FLAG_HIDDEN);
        }
    }
    if (wake_word_lbl_ != nullptr) {
        lv_obj_set_style_text_color(wake_word_lbl_, lv_color_hex(DarkenHexColor(pal.hud_hex)), 0);
        std::string wake_hud = FormatWakeWordHudText(wake_word_cn_);
        if (std::strcmp(lv_label_get_text(wake_word_lbl_), wake_hud.c_str()) != 0) {
            lv_label_set_text(wake_word_lbl_, wake_hud.c_str());
        }
        // Keep a strict 6px gap left of `eye_icon_img_` (x=294..310), or 6px left of `wuyin_note_img_` (x=280..290) when playing
        int right_ofs = wuyin_active_ ? -(10 + 16 + 4 + 10 + 6) : -(10 + 16 + 6);
        lv_obj_align(wake_word_lbl_, LV_ALIGN_TOP_RIGHT, right_ofs, 7);
    }

    // Bottom-left temperature/humidity color
    if (env_corner_lbl_ != nullptr) {
        lv_obj_set_style_text_color(env_corner_lbl_, lv_color_hex(pal.hud_hex), 0);
    }

    // Bottom-right solar term icon + 2 chars (auto-hidden when solar_term_auto_ == false!)
    if (solar_box_ != nullptr) {
        if (!solar_term_auto_ || active_term_.name_cn.empty()) {
            lv_obj_add_flag(solar_box_, LV_OBJ_FLAG_HIDDEN);
        } else {
            int s_idx = SolarSeasonIndex(active_term_.code);
            if (solar_icon_img_ != nullptr && icon_solar_[s_idx].data != nullptr) {
                lv_image_set_src(solar_icon_img_, &icon_solar_[s_idx].dsc);
            }
            if (solar_corner_lbl_ != nullptr) {
                lv_obj_set_style_text_color(solar_corner_lbl_, lv_color_hex(pal.hud_hex), 0);
                lv_label_set_text(solar_corner_lbl_, active_term_.name_cn.c_str());
            }
            lv_obj_remove_flag(solar_box_, LV_OBJ_FLAG_HIDDEN);
            lv_obj_align(solar_box_, LV_ALIGN_BOTTOM_RIGHT, -10, -7);
        }
    }
}

void BaizeStageDisplay::OnAnimTimerLocked() {
    anim_tick_++;
    int64_t now_ms = esp_timer_get_time() / 1000;

    // 1. Auto-expire transient MAX30102 pulse capsule 2.0s after finger leaves
    if (pulse_pill_ != nullptr) {
        if (!pulse_finger_on_ && pulse_hide_at_ms_ > 0 && now_ms >= pulse_hide_at_ms_) {
            DestroyPulsePillLocked();
        } else if (pulse_finger_on_ && !pulse_locked_ && pulse_pill_lbl_ != nullptr && (anim_tick_ % 4 == 0)) {
            static constexpr const char* kPulseDots[3] = {"♥ ·", "♥ ··", "♥ ···"};
            lv_label_set_text(pulse_pill_lbl_, kPulseDots[(anim_tick_ / 4) % 3]);
        }
    }

    // 2. Auto-expire transient 2.0s KEY2 Wuyin track switch toast
    if (wuyin_toast_ != nullptr && wuyin_toast_hide_at_ms_ > 0 && now_ms >= wuyin_toast_hide_at_ms_) {
        DestroyWuyinToastLocked();
    }

    // 2b. Demo Round: transient mirror hint capsule (soft 240ms fade-out, then zero-leak destroy)
    if (hint_toast_ != nullptr && hint_toast_hide_at_ms_ > 0) {
        if (now_ms >= hint_toast_hide_at_ms_) {
            DestroyHintToastLocked();
        } else if (!hint_toast_fading_ && now_ms >= hint_toast_hide_at_ms_ - 260) {
            hint_toast_fading_ = true;
            lv_obj_fade_out(hint_toast_, 240, 0);
        }
    }

    // 2c. Demo Round: while the round watch face fully covers the stage, skip the BaiZe sprite blit (0 wasted SPI/CPU)
    if (BaizeWatchMode::Get().Active()) {
        return;
    }

    // 3. Gently pulse top-right Wuyin `♪` note opacity while playing
    if (wuyin_active_ && wuyin_note_img_ != nullptr) {
        uint8_t n_opa = ((anim_tick_ / 8) & 1) ? LV_OPA_70 : LV_OPA_COVER;
        lv_obj_set_style_image_opa(wuyin_note_img_, n_opa, 0);
    }

    // 4. Determine active True-Pixel BaiZe pose, frame index, and lip-sync mouth level
    int phase = dialogue_phase_.load(std::memory_order_relaxed);
    BaizePixelAssets::PoseId target_pose = BaizePixelAssets::ParsePoseCode(active_expr_.c_str());
    uint8_t frame_idx = 0;
    uint8_t mouth_level = 0;

    if (phase == 1) {
        // LISTENING: Perked ears + real-time mic_rms pale-jade pixel energy aura scaling!
        target_pose = BaizePixelAssets::kPoseListening;
        uint32_t raw_mic = get_mic_rms_cb_ ? get_mic_rms_cb_() : 0;
        smoothed_mic_rms_ = 0.55f * smoothed_mic_rms_ + 0.45f * static_cast<float>(raw_mic);
        if (smoothed_mic_rms_ >= 620.0f) {
            frame_idx = 2; // Radiant outer jade aura + 3 concentric ripples
        } else if (smoothed_mic_rms_ >= 195.0f) {
            frame_idx = 1; // Mid jade aura + 2 concentric ripples
        } else {
            // Quiet ambient breathing between level 0 and level 1
            frame_idx = ((anim_tick_ / 9) % 3 == 1) ? 1 : 0;
        }
    } else if (phase == 2) {
        // THINKING: <5ms instant paw-on-cheek head-tilt + · -> o -> O every 270ms (~300ms)!
        target_pose = BaizePixelAssets::kPoseThinking;
        frame_idx = static_cast<uint8_t>((anim_tick_ / 3) & 3u);
    } else if (phase == 3) {
        // SPEAKING: Real-time downlink TTS audio energy drives ω-mouth lip-sync across emotions!
        if (target_pose == BaizePixelAssets::kPoseListening ||
            target_pose == BaizePixelAssets::kPoseThinking ||
            target_pose == BaizePixelAssets::kPoseSleepy) {
            target_pose = BaizePixelAssets::kPoseCalm;
        }
        uint32_t spk_rms = get_tts_spk_rms_cb_ ? get_tts_spk_rms_cb_() : 0;
        if (spk_rms < 240) {
            smoothed_spk_rms_ *= 0.35f; // Fast mouth close on inter-clause pause & tts:stop!
        } else {
            smoothed_spk_rms_ = 0.40f * smoothed_spk_rms_ + 0.60f * static_cast<float>(spk_rms);
        }

        if (smoothed_spk_rms_ < 310.0f) {
            mouth_level = 0;
        } else if (smoothed_spk_rms_ < 1450.0f) {
            mouth_level = 1;
        } else {
            // Natural syllable articulation flutter during sustained loud vowels
            mouth_level = ((anim_tick_ % 3) == 1) ? 1 : 2;
        }

        if (target_pose == BaizePixelAssets::kPoseSpeaking) {
            frame_idx = mouth_level;
            mouth_level = 0;
        } else if (target_pose == BaizePixelAssets::kPoseCalm) {
            frame_idx = ((anim_tick_ / 15) & 1u); // Gentle 1px breathing while speaking
        } else {
            const auto& pe = BaizePixelAssets::GetPoseEntry(target_pose);
            frame_idx = static_cast<uint8_t>((anim_tick_ / 5) % std::max<uint8_t>(1, pe.frame_count));
        }
    } else {
        // IDLE standby / companion interaction
        if (wuyin_active_ && target_pose == BaizePixelAssets::kPoseCalm) {
            // Task 2.3: While playing offline/background Wuyin sleep companion, curl up on cloud cushion!
            target_pose = BaizePixelAssets::kPoseSleepy;
        }

        if (target_pose == BaizePixelAssets::kPoseCalm) {
            // Natural blink every 3.6s ~ 4.9s (40..54 ticks @ 90ms) + slow 1px breathing
            if (blink_step_ >= 0) {
                static constexpr uint8_t kBlinkSeq[3] = {2, 3, 2}; // half -> closed -> half
                frame_idx = kBlinkSeq[blink_step_];
                blink_step_++;
                if (blink_step_ >= 3) {
                    blink_step_ = -1;
                    // Deterministic pseudo-random interval 40..54 ticks (3.6s .. 4.86s)
                    next_blink_tick_ = anim_tick_ + 40u + ((anim_tick_ * 7u + 5u) % 15u);
                }
            } else {
                if (anim_tick_ >= next_blink_tick_) {
                    blink_step_ = 0;
                    frame_idx = 2;
                } else {
                    // Slow peaceful breathing cycle (~2.9s full period: 16 ticks frame 0, 16 ticks frame 1)
                    frame_idx = ((anim_tick_ / 16u) & 1u);
                }
            }
        } else if (target_pose == BaizePixelAssets::kPoseSleepy) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 9u) % 3u); // Slow drifting zZ
        } else if (target_pose == BaizePixelAssets::kPoseHappy) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 3u) % 3u); // Q-bouncy sparkle
        } else if (target_pose == BaizePixelAssets::kPoseEmpathetic) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 4u) % 3u); // Rising pink heart
        } else if (target_pose == BaizePixelAssets::kPoseSad) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 6u) % 3u); // Shimmering teardrop
        } else if (target_pose == BaizePixelAssets::kPoseProud) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 4u) % 2u); // Smug poke wink/tilt
        } else if (target_pose == BaizePixelAssets::kPosePurr) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 3u) % 3u); // Blissful tail wag + note
        } else if (target_pose == BaizePixelAssets::kPoseThinking) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 3u) & 3u);
        } else if (target_pose == BaizePixelAssets::kPoseListening) {
            frame_idx = static_cast<uint8_t>((anim_tick_ / 4u) % 3u);
        }
    }

    BlitSprite2xToActiveBufferLocked(target_pose, frame_idx, mouth_level);

    // 5. Shaking fortune card micro-oscillation
    if (fortune_visible_.load() && fortune_shaking_.load() && fortune_overlay_ != nullptr) {
        int8_t fx = ((anim_tick_ & 1u) == 0u) ? -3 : 3;
        lv_obj_align(fortune_overlay_, LV_ALIGN_CENTER, fx, 0);
    }

    // 6. Dual-frame acupoint pressing indicator pulse
    if (acupoint_visible_.load() && acupoint_overlay_ != nullptr) {
        bool frame_b = ((anim_tick_ / 6u) & 1u) != 0u;
        if (acupoint_pulse_ring_ != nullptr) {
            int r_sz = frame_b ? 26 : 18;
            lv_obj_set_size(acupoint_pulse_ring_, r_sz, r_sz);
            lv_obj_set_style_radius(acupoint_pulse_ring_, r_sz / 2, 0);
            lv_obj_set_style_bg_opa(acupoint_pulse_ring_, frame_b ? LV_OPA_30 : LV_OPA_50, 0);
            lv_obj_set_pos(acupoint_pulse_ring_, acupoint_dot_cx_ - r_sz / 2, acupoint_dot_cy_ - r_sz / 2);
        }
        if (acupoint_target_dot_ != nullptr) {
            int d_sz = frame_b ? 10 : 8;
            lv_obj_set_size(acupoint_target_dot_, d_sz, d_sz);
            lv_obj_set_style_radius(acupoint_target_dot_, d_sz / 2, 0);
            lv_obj_set_pos(acupoint_target_dot_, acupoint_dot_cx_ - d_sz / 2, acupoint_dot_cy_ - d_sz / 2);
        }
    }
}

void BaizeStageDisplay::SetBaizeDialoguePhase(int phase) {
    int prev = dialogue_phase_.exchange(phase, std::memory_order_acq_rel);
    if (prev != phase && phase == 2) {
        // <5ms immediate visual switch into paw-on-cheek THINKING pose on listen:stop!
        DisplayLockGuard lock(this);
        BlitSprite2xToActiveBufferLocked(BaizePixelAssets::kPoseThinking, 1, 0);
    }
}

void BaizeStageDisplay::SetBaizeAudioEnergyCallbacks(std::function<uint32_t()> get_mic_rms,
                                                     std::function<uint32_t()> get_tts_spk_rms) {
    DisplayLockGuard lock(this);
    get_mic_rms_cb_ = std::move(get_mic_rms);
    get_tts_spk_rms_cb_ = std::move(get_tts_spk_rms);
}

void BaizeStageDisplay::SetBaizeSkinAndSolarTerm(const char* skin_id,
                                                 const char* solar_term,
                                                 bool solar_term_auto) {
    std::string req_skin = (skin_id && skin_id[0] != '\0') ? skin_id : active_skin_.skin_id;
    solar_term_auto_ = solar_term_auto;
    std::string req_term = solar_term_auto_
                               ? ((solar_term && solar_term[0] != '\0')
                                      ? solar_term
                                      : BaizeSdCard::ResolveCurrentSolarTermCode())
                               : ((solar_term && solar_term[0] != '\0') ? solar_term : active_term_.code);

    BaizeSdSkinTheme loaded_skin;
    BaizeSdSolarTerm loaded_term;
    BaizeSdCard::GetInstance().LoadSkinTheme(req_skin, loaded_skin);
    BaizeSdCard::GetInstance().LoadSolarTerm(req_term, loaded_term);

    DisplayLockGuard lock(this);
    bool skin_changed = (active_skin_.skin_id != loaded_skin.skin_id);
    active_skin_ = std::move(loaded_skin);
    active_term_ = std::move(loaded_term);
    if (skin_changed) {
        RenderDitheredBackgroundLocked();
        rendered_skin_id_.clear(); // Force instant re-tint of active pixel BaiZe sprite!
    }
    RefreshCornerHudLocked();
    OnAnimTimerLocked();
    ESP_LOGI(TAG, "[UI-THEME] Applied Guofeng pixel skin='%s'(%s) solar_term='%s'(%s, show=%d)",
             active_skin_.skin_id.c_str(), active_skin_.name_cn.c_str(),
             active_term_.code.c_str(), active_term_.name_cn.c_str(), (int)solar_term_auto_);
}

void BaizeStageDisplay::SetBaizeTopBar(const char* wifi_text, bool gw_connected,
                                       const char* wake_word_cn,
                                       bool vision_privacy,
                                       const char* identity_badge) {
    std::string wf = wifi_text ? wifi_text : "";
    std::string wake_s = (wake_word_cn && wake_word_cn[0] != '\0') ? wake_word_cn : wake_word_cn_;
    if (wake_s.empty()) {
        wake_s = "白泽白泽";
    }
    std::string id_badge = (identity_badge && identity_badge[0] != '\0') ? identity_badge : "主人";
    std::string sig = wf + "|" + (gw_connected ? "1" : "0") + "|" + wake_s + "|" +
                      (vision_privacy ? "1" : "0") + "|" + id_badge;
    if (sig == last_top_sig_) {
        return;
    }
    last_top_sig_ = sig;

    bool wifi_ok = (wf.find("已连") != std::string::npos) ||
                   (wf.find("192.") != std::string::npos) ||
                   (wf.find("10.") != std::string::npos) ||
                   (wf.find("172.") != std::string::npos);

    DisplayLockGuard lock(this);
    net_status_ = (wifi_ok && gw_connected) ? 2 : (wifi_ok ? 1 : 0);
    wake_word_cn_ = wake_s;
    vision_privacy_ = vision_privacy;
    is_guest_ = (id_badge.find("访客") != std::string::npos);
    RefreshCornerHudLocked();
}

void BaizeStageDisplay::SetBaizeStatePanel(const char* state_text, uint32_t accent_rgb) {
    // Pure zero-text stage: state prompt banners removed from LCD (kept in ESP_LOGI serial diagnostics)
    (void)state_text;
    (void)accent_rgb;
}

void BaizeStageDisplay::SetBaizeMoodAndBadge(const char* expression_code,
                                             const char* action_card_code,
                                             const char* wuyin_track) {
    (void)action_card_code;
    std::string expr = (expression_code && expression_code[0] != '\0') ? expression_code : "calm";
    std::string wy = wuyin_track ? wuyin_track : "";
    bool wy_on = (!wy.empty() && wy != "stop");

    DisplayLockGuard lock(this);
    active_expr_ = expr;
    if (wuyin_active_ != wy_on) {
        wuyin_active_ = wy_on;
        RefreshCornerHudLocked();
    }
    OnAnimTimerLocked();
}

void BaizeStageDisplay::SetBaizeDialogueTurn(const char* user_line, const char* assistant_line) {
    // Pure zero-text stage: STT/TTS scrolling subtitles removed from LCD (kept in ESP_LOGI serial logs)
    (void)user_line;
    (void)assistant_line;
}

void BaizeStageDisplay::SetChatMessage(const char* role, const char* content) {
    // Pure zero-text stage: chat/system bubbles removed from LCD
    (void)role;
    (void)content;
}

void BaizeStageDisplay::UpdateStatusBar(bool update_all) {
    (void)update_all;
}

void BaizeStageDisplay::SetBaizeSensorReadings(bool env_valid, float temp_c, float hum_rh,
                                               bool finger_on, bool bio_locked, int bpm, int spo2) {
    char env_buf[32];
    if (env_valid) {
        snprintf(env_buf, sizeof(env_buf), "%.1f℃ · %.0f%%", temp_c, std::clamp(hum_rh, 0.0f, 100.0f));
    } else {
        snprintf(env_buf, sizeof(env_buf), "--.-℃ · --%%");
    }

    DisplayLockGuard lock(this);
    if (env_corner_lbl_ != nullptr && last_env_text_ != env_buf) {
        last_env_text_ = env_buf;
        lv_label_set_text(env_corner_lbl_, env_buf);
    }

    int64_t now_ms = esp_timer_get_time() / 1000;
    bool was_finger_on = pulse_finger_on_;
    pulse_finger_on_ = finger_on;
    pulse_locked_ = bio_locked && (bpm > 0);
    if (bpm > 0) pulse_bpm_ = bpm;
    if (spo2 > 0) pulse_spo2_ = spo2;

    if (finger_on) {
        pulse_hide_at_ms_ = 0;
        UpdateOrCreatePulsePillLocked();
    } else if (was_finger_on) {
        // Finger just removed -> smooth 2.0s linger then auto-destroy!
        pulse_hide_at_ms_ = now_ms + 2000;
    } else if (pulse_pill_ != nullptr && pulse_hide_at_ms_ > 0 && now_ms >= pulse_hide_at_ms_) {
        DestroyPulsePillLocked();
    }
}

void BaizeStageDisplay::SetBaizeSensorBar(const char* env_line, bool is_dark,
                                          const char* pulse_line, int pulse_mode, bool beat_toggle) {
    // Legacy string fallback shim (primary path uses SetBaizeSensorReadings)
    (void)env_line;
    (void)is_dark;
    (void)pulse_line;
    (void)pulse_mode;
    (void)beat_toggle;
}

void BaizeStageDisplay::UpdateOrCreatePulsePillLocked() {
    if (BaizeWatchMode::Get().Active()) {
        // Watch face shows its own ♥ capsule; never stack the stage pulse pill over the round dial
        DestroyPulsePillLocked();
        return;
    }
    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    if (pulse_pill_ == nullptr) {
        pulse_pill_ = lv_obj_create(lv_screen_active());
        lv_obj_set_size(pulse_pill_, LV_SIZE_CONTENT, 24);
        StyleXuanPaperCard(pulse_pill_, pal, 12, 1);
        lv_obj_set_style_pad_left(pulse_pill_, 10, 0);
        lv_obj_set_style_pad_right(pulse_pill_, 10, 0);
        lv_obj_remove_flag(pulse_pill_, LV_OBJ_FLAG_CLICKABLE);

        pulse_pill_lbl_ = lv_label_create(pulse_pill_);
        lv_obj_set_style_text_font(pulse_pill_lbl_, &font_puhui_14_1, 0);
        lv_obj_set_style_text_color(pulse_pill_lbl_, lv_color_hex(pal.card_ink_hex), 0);
        lv_obj_center(pulse_pill_lbl_);
    }

    if (pulse_pill_lbl_ != nullptr) {
        if (pulse_locked_ && pulse_bpm_ > 0) {
            char buf[36];
            snprintf(buf, sizeof(buf), "♥ %d · %d%%", pulse_bpm_, pulse_spo2_ > 0 ? pulse_spo2_ : 98);
            lv_label_set_text(pulse_pill_lbl_, buf);
        } else {
            lv_label_set_text(pulse_pill_lbl_, "♥ ···");
        }
    }
    lv_obj_align(pulse_pill_, LV_ALIGN_BOTTOM_MID, 0, -6);
    EnforceOverlayZOrderLocked();
}

void BaizeStageDisplay::DestroyPulsePillLocked() {
    pulse_hide_at_ms_ = 0;
    if (pulse_pill_ != nullptr) {
        RecursiveCancelAnims(pulse_pill_);
        lv_obj_delete(pulse_pill_);
        pulse_pill_ = nullptr;
        pulse_pill_lbl_ = nullptr;
    }
}

void BaizeStageDisplay::ShowBaizeWuyinTransientToast(const char* track_code, bool stopped) {
    std::string tr = track_code ? track_code : "";
    const char* label_cn = stopped ? "♪ 五音已停" : WuyinToastNameCn(tr);
    if (label_cn[0] == '\0') {
        label_cn = "♪ 五音已停";
    }

    DisplayLockGuard lock(this);
    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    if (wuyin_toast_ == nullptr) {
        wuyin_toast_ = lv_obj_create(lv_screen_active());
        lv_obj_set_size(wuyin_toast_, LV_SIZE_CONTENT, 24);
        StyleXuanPaperCard(wuyin_toast_, pal, 12, 1);
        lv_obj_set_style_pad_left(wuyin_toast_, 10, 0);
        lv_obj_set_style_pad_right(wuyin_toast_, 10, 0);
        lv_obj_remove_flag(wuyin_toast_, LV_OBJ_FLAG_CLICKABLE);

        wuyin_toast_lbl_ = lv_label_create(wuyin_toast_);
        lv_obj_set_style_text_font(wuyin_toast_lbl_, &font_puhui_14_1, 0);
        lv_obj_set_style_text_color(wuyin_toast_lbl_, lv_color_hex(pal.card_ink_hex), 0);
        lv_obj_center(wuyin_toast_lbl_);
    }
    if (wuyin_toast_lbl_ != nullptr) {
        lv_label_set_text(wuyin_toast_lbl_, label_cn);
    }
    lv_obj_align(wuyin_toast_, LV_ALIGN_TOP_MID, 0, 8);
    wuyin_toast_hide_at_ms_ = (esp_timer_get_time() / 1000) + 2000;
    EnforceOverlayZOrderLocked();
}

void BaizeStageDisplay::DestroyWuyinToastLocked() {
    wuyin_toast_hide_at_ms_ = 0;
    if (wuyin_toast_ != nullptr) {
        RecursiveCancelAnims(wuyin_toast_);
        lv_obj_delete(wuyin_toast_);
        wuyin_toast_ = nullptr;
        wuyin_toast_lbl_ = nullptr;
    }
}

void BaizeStageDisplay::SetBaizeWuyinPillState(const char* track_code, int fade_minutes, int env_pct) {
    (void)fade_minutes;
    (void)env_pct;
    std::string tr = track_code ? track_code : "";
    bool playing = (WuyinToastNameCn(tr)[0] != '\0');
    DisplayLockGuard lock(this);
    if (wuyin_active_ != playing) {
        wuyin_active_ = playing;
        RefreshCornerHudLocked();
        OnAnimTimerLocked();
    }
}

void BaizeStageDisplay::ShowBaizeHdViewfinder(bool visible) {
    DisplayLockGuard lock(this);
    if (!visible) {
        DestroyHdViewfinderLocked();
        return;
    }
    if (hd_viewfinder_ != nullptr) {
        return;
    }

    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    lv_obj_t* scr = lv_screen_active();
    hd_viewfinder_ = lv_obj_create(scr);
    lv_obj_set_size(hd_viewfinder_, width_, height_);
    lv_obj_set_pos(hd_viewfinder_, 0, 0);
    lv_obj_set_style_bg_opa(hd_viewfinder_, LV_OPA_TRANSP, 0);
    StyleCleanBox(hd_viewfinder_);
    lv_obj_remove_flag(hd_viewfinder_, LV_OBJ_FLAG_CLICKABLE);

    // 4 soft coral-pink pixel L-corner framing brackets (non-obstructive!)
    auto add_bar = [&](int x, int y, int w, int h) {
        lv_obj_t* b = lv_obj_create(hd_viewfinder_);
        lv_obj_set_size(b, w, h);
        lv_obj_set_pos(b, x, y);
        StyleCleanBox(b);
        lv_obj_set_style_bg_color(b, lv_color_hex(kCoralAccentHex), 0);
        lv_obj_set_style_bg_opa(b, LV_OPA_80, 0);
        lv_obj_set_style_radius(b, 1, 0);
    };
    constexpr int kM = 22;
    constexpr int kL = 18;
    constexpr int kT = 2;
    // Top-left
    add_bar(kM, kM + 4, kL, kT);
    add_bar(kM, kM + 4, kT, kL);
    // Top-right
    add_bar(width_ - kM - kL, kM + 4, kL, kT);
    add_bar(width_ - kM - kT, kM + 4, kT, kL);
    // Bottom-left
    add_bar(kM, height_ - kM - 4 - kT, kL, kT);
    add_bar(kM, height_ - kM - 4 - kL, kT, kL);
    // Bottom-right
    add_bar(width_ - kM - kL, height_ - kM - 4 - kT, kL, kT);
    add_bar(width_ - kM - kT, height_ - kM - 4 - kL, kT, kL);

    // Minimalist top lens dot capsule (zero verbose text!)
    lv_obj_t* pill = lv_obj_create(hd_viewfinder_);
    lv_obj_set_size(pill, 34, 18);
    StyleXuanPaperCard(pill, pal, 9, 1);
    lv_obj_align(pill, LV_ALIGN_TOP_MID, 0, 8);
    lv_obj_t* dot = lv_obj_create(pill);
    lv_obj_set_size(dot, 8, 8);
    StyleCleanBox(dot);
    lv_obj_set_style_radius(dot, 4, 0);
    lv_obj_set_style_bg_color(dot, lv_color_hex(kCoralAccentHex), 0);
    lv_obj_set_style_bg_opa(dot, LV_OPA_COVER, 0);
    lv_obj_center(dot);

    hd_viewfinder_visible_.store(true);
    EnforceOverlayZOrderLocked();
}

void BaizeStageDisplay::DestroyHdViewfinderLocked() {
    hd_viewfinder_visible_.store(false);
    if (hd_viewfinder_ != nullptr) {
        RecursiveCancelAnims(hd_viewfinder_);
        lv_obj_delete(hd_viewfinder_);
        hd_viewfinder_ = nullptr;
    }
}

// ============================================================================
// Long-Press 1.5s "4-7-8 Co-Frequency Breathing" Concentric Stage Rings
// (Renders directly around Pixel BaiZe & Auspicious Cloud Cushion!)
// ============================================================================
void BaizeStageDisplay::EnsureBreathingOverlayLocked() {
    if (breath_overlay_ != nullptr) {
        return;
    }
    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    lv_obj_t* scr = lv_screen_active();
    breath_overlay_ = lv_obj_create(scr);
    lv_obj_set_size(breath_overlay_, width_, height_);
    lv_obj_set_pos(breath_overlay_, 0, 0);
    lv_obj_set_style_bg_opa(breath_overlay_, LV_OPA_TRANSP, 0);
    StyleCleanBox(breath_overlay_);
    lv_obj_remove_flag(breath_overlay_, LV_OBJ_FLAG_CLICKABLE);

    auto make_ring = [&](int sz, uint32_t border_hex, int bw, lv_opa_t bg_opa) -> lv_obj_t* {
        lv_obj_t* r = lv_obj_create(breath_overlay_);
        lv_obj_set_size(r, sz, sz);
        StyleCleanBox(r);
        lv_obj_set_style_radius(r, sz / 2, 0);
        lv_obj_set_style_bg_color(r, lv_color_hex(border_hex), 0);
        lv_obj_set_style_bg_opa(r, bg_opa, 0);
        lv_obj_set_style_border_width(r, bw, 0);
        lv_obj_set_style_border_color(r, lv_color_hex(border_hex), 0);
        lv_obj_set_style_border_opa(r, LV_OPA_70, 0);
        lv_obj_align(r, LV_ALIGN_CENTER, 0, 2);
        return r;
    };

    breath_ring_outer_ = make_ring(126, 0x84D2BA, 2, LV_OPA_10);
    breath_ring_mid_   = make_ring(98,  0xE2AAB4, 2, LV_OPA_10);
    breath_ring_core_  = make_ring(72,  0x84D2BA, 1, LV_OPA_0);

    // Keep Pixel BaiZe in front of the soft aura rings, and put the tiny single-char rhythm pill cleanly at top
    breath_pill_ = lv_obj_create(breath_overlay_);
    lv_obj_set_size(breath_pill_, LV_SIZE_CONTENT, 24);
    StyleXuanPaperCard(breath_pill_, pal, 12, 1);
    lv_obj_set_style_pad_left(breath_pill_, 10, 0);
    lv_obj_set_style_pad_right(breath_pill_, 10, 0);
    lv_obj_align(breath_pill_, LV_ALIGN_TOP_MID, 0, 8);

    breath_phase_label_ = lv_label_create(breath_pill_);
    lv_obj_set_style_text_font(breath_phase_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(breath_phase_label_, lv_color_hex(pal.card_ink_hex), 0);
    lv_label_set_text(breath_phase_label_, "吸 · 4");
    lv_obj_center(breath_phase_label_);

    breath_visible_.store(true);
    EnforceOverlayZOrderLocked();
}

void BaizeStageDisplay::DestroyBreathingOverlayLocked() {
    breath_visible_.store(false);
    if (breath_overlay_ != nullptr) {
        RecursiveCancelAnims(breath_overlay_);
        lv_obj_delete(breath_overlay_);
        breath_overlay_ = nullptr;
        breath_ring_outer_ = nullptr;
        breath_ring_mid_ = nullptr;
        breath_ring_core_ = nullptr;
        breath_pill_ = nullptr;
        breath_phase_label_ = nullptr;
        ESP_LOGI(TAG, "[UI-BREATH-CLEAN] Destroyed breathing rings cleanly (free_sram=%lu B, min_sram=%lu B, free_psram=%lu B)",
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    }
}

void BaizeStageDisplay::ShowBaizeBreathingFrame(int cycle_idx, int total_cycles,
                                                const char* phase_code, float phase_progress,
                                                int phase_rem_sec, int live_bpm) {
    (void)cycle_idx;
    (void)total_cycles;
    (void)live_bpm;
    float p = std::clamp(phase_progress, 0.0f, 1.0f);
    float smooth_p = 0.5f * (1.0f - std::cos(3.14159265f * p));
    std::string ph = phase_code ? phase_code : "inhale";

    int outer_d = 128;
    uint32_t ring_hex = 0x84D2BA; // Guofeng pale jade
    const char* single_char = "吸";
    if (ph == "inhale") {
        // 4s inhale expansion around BaiZe (118px -> 208px)
        outer_d = static_cast<int>(std::lround(118.0f + 90.0f * smooth_p));
        ring_hex = 0x7ECBB3;
        single_char = "吸";
    } else if (ph == "hold") {
        // 7s hold stillness with soft coral-jade shimmer
        float pulse = std::sin(6.2831853f * p * 2.0f);
        outer_d = 208 + static_cast<int>(std::lround(3.0f * pulse));
        ring_hex = 0xDFA6B0;
        single_char = "屏";
    } else {
        // 8s exhale serene convergence (208px -> 118px)
        outer_d = static_cast<int>(std::lround(208.0f - 90.0f * smooth_p));
        ring_hex = 0x84D2BA;
        single_char = "呼";
    }
    int mid_d = std::max(88, (outer_d * 80) / 100);
    int core_d = std::max(64, (outer_d * 60) / 100);

    char txt[24];
    snprintf(txt, sizeof(txt), "%s · %d", single_char, std::max(1, phase_rem_sec));

    DisplayLockGuard lock(this);
    EnsureBreathingOverlayLocked();
    if (breath_ring_outer_ != nullptr) {
        lv_obj_remove_flag(breath_ring_outer_, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_size(breath_ring_outer_, outer_d, outer_d);
        lv_obj_set_style_radius(breath_ring_outer_, outer_d / 2, 0);
        lv_obj_set_style_border_color(breath_ring_outer_, lv_color_hex(ring_hex), 0);
        lv_obj_set_style_bg_color(breath_ring_outer_, lv_color_hex(ring_hex), 0);
        lv_obj_align(breath_ring_outer_, LV_ALIGN_CENTER, 0, 2);
    }
    if (breath_ring_mid_ != nullptr) {
        lv_obj_remove_flag(breath_ring_mid_, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_size(breath_ring_mid_, mid_d, mid_d);
        lv_obj_set_style_radius(breath_ring_mid_, mid_d / 2, 0);
        lv_obj_set_style_border_color(breath_ring_mid_, lv_color_hex(0xE2AAB4), 0);
        lv_obj_align(breath_ring_mid_, LV_ALIGN_CENTER, 0, 2);
    }
    if (breath_ring_core_ != nullptr) {
        lv_obj_remove_flag(breath_ring_core_, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_size(breath_ring_core_, core_d, core_d);
        lv_obj_set_style_radius(breath_ring_core_, core_d / 2, 0);
        lv_obj_align(breath_ring_core_, LV_ALIGN_CENTER, 0, 2);
    }
    if (breath_phase_label_ != nullptr) {
        lv_label_set_text(breath_phase_label_, txt);
    }
    if (breath_pill_ != nullptr) {
        lv_obj_align(breath_pill_, LV_ALIGN_TOP_MID, 0, 8);
    }
}

void BaizeStageDisplay::ShowBaizeBreathingSummary(int cycles, int duration_sec,
                                                  int before_bpm, int after_bpm, int spo2_pct) {
    char pill_txt[40];
    if (before_bpm > 0 && after_bpm > 0) {
        snprintf(pill_txt, sizeof(pill_txt), "♥ %d → %d", before_bpm, after_bpm);
    } else {
        snprintf(pill_txt, sizeof(pill_txt), "调息礼成");
    }

    DisplayLockGuard lock(this);
    EnsureBreathingOverlayLocked();
    if (breath_ring_outer_) lv_obj_add_flag(breath_ring_outer_, LV_OBJ_FLAG_HIDDEN);
    if (breath_ring_mid_)   lv_obj_add_flag(breath_ring_mid_, LV_OBJ_FLAG_HIDDEN);
    if (breath_ring_core_)  lv_obj_add_flag(breath_ring_core_, LV_OBJ_FLAG_HIDDEN);
    if (breath_phase_label_) {
        lv_label_set_text(breath_phase_label_, pill_txt);
    }
    if (breath_pill_) {
        lv_obj_align(breath_pill_, LV_ALIGN_BOTTOM_MID, 0, -8);
    }
    ESP_LOGI(TAG, "[UI-BREATH-SUMMARY] Rendered compact capsule '%s' (cycles=%d dur=%ds before=%d after=%d spo2=%d)",
             pill_txt, cycles, duration_sec, before_bpm, after_bpm, spo2_pct);
}

void BaizeStageDisplay::HideBaizeBreathingOverlay() {
    if (!breath_visible_.load() && breath_overlay_ == nullptr) return;
    DisplayLockGuard lock(this);
    DestroyBreathingOverlayLocked();
}

// ============================================================================
// Shake Daily BaiZe Fortune Card (Warm Xuan-Paper Guofeng Pixel Card, On-Demand)
// ============================================================================
void BaizeStageDisplay::DestroyFortuneOverlayLocked() {
    fortune_shaking_.store(false);
    fortune_visible_.store(false);
    if (fortune_overlay_ != nullptr) {
        RecursiveCancelAnims(fortune_overlay_);
        lv_obj_delete(fortune_overlay_);
        fortune_overlay_ = nullptr;
        fortune_title_label_ = nullptr;
        fortune_poem_label_ = nullptr;
        fortune_yi_label_ = nullptr;
        fortune_ji_label_ = nullptr;
    }
}

void BaizeStageDisplay::ShowBaizeFortuneShaking() {
    DisplayLockGuard lock(this);
    DestroyAcupointOverlayLocked();
    DestroyBreathingOverlayLocked();
    DestroyFortuneOverlayLocked();

    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    fortune_overlay_ = lv_obj_create(lv_screen_active());
    lv_obj_set_size(fortune_overlay_, 236, 94);
    StyleXuanPaperCard(fortune_overlay_, pal, 10, 2);
    lv_obj_set_style_bg_opa(fortune_overlay_, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(fortune_overlay_, 10, 0);
    lv_obj_set_flex_flow(fortune_overlay_, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(fortune_overlay_, LV_FLEX_ALIGN_SPACE_AROUND, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_align(fortune_overlay_, LV_ALIGN_CENTER, 0, 0);

    fortune_title_label_ = lv_label_create(fortune_overlay_);
    lv_obj_set_style_text_font(fortune_title_label_, &font_puhui_20_4, 0);
    lv_obj_set_style_text_color(fortune_title_label_, lv_color_hex(kCoralAccentHex), 0);
    lv_label_set_text(fortune_title_label_, "白泽灵签");

    fortune_poem_label_ = lv_label_create(fortune_overlay_);
    lv_obj_set_style_text_font(fortune_poem_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(fortune_poem_label_, lv_color_hex(pal.card_ink_hex), 0);
    lv_label_set_text(fortune_poem_label_, "灵签轻摇择吉中 ···");

    fortune_shaking_.store(true);
    fortune_visible_.store(true);
    EnforceOverlayZOrderLocked();
}

void BaizeStageDisplay::ShowBaizeFortuneCard(const char* sign_no,
                                             const char* sign_title,
                                             const char* sign_poem,
                                             const char* yi,
                                             const char* ji,
                                             const char* date_str) {
    std::string sno = (sign_no && sign_no[0] != '\0') ? sign_no : "01";
    std::string stitle = (sign_title && sign_title[0] != '\0') ? sign_title : "松风明月";
    std::string spoem = (sign_poem && sign_poem[0] != '\0') ? sign_poem : "浮云散尽见星辰，温茶一盏养精神。";
    std::string syi = (yi && yi[0] != '\0') ? yi : "晒背片刻、慢饮温水";
    std::string sji = (ji && ji[0] != '\0') ? ji : "久视伤神、贪食生冷";
    (void)date_str;

    std::string hdr_title = "第 " + sno + " 签 · " + stitle;
    std::string yi_line = "宜 · " + syi;
    std::string ji_line = "忌 · " + sji;

    DisplayLockGuard lock(this);
    DestroyAcupointOverlayLocked();
    DestroyBreathingOverlayLocked();
    DestroyFortuneOverlayLocked();

    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    fortune_overlay_ = lv_obj_create(lv_screen_active());
    lv_obj_set_size(fortune_overlay_, 288, 196);
    StyleXuanPaperCard(fortune_overlay_, pal, 10, 2);
    lv_obj_set_style_bg_opa(fortune_overlay_, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(fortune_overlay_, 10, 0);
    lv_obj_set_style_pad_row(fortune_overlay_, 6, 0);
    lv_obj_set_flex_flow(fortune_overlay_, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(fortune_overlay_, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_align(fortune_overlay_, LV_ALIGN_CENTER, 0, 0);

    fortune_title_label_ = lv_label_create(fortune_overlay_);
    lv_obj_set_style_text_font(fortune_title_label_, &font_puhui_20_4, 0);
    lv_obj_set_style_text_color(fortune_title_label_, lv_color_hex(kCoralAccentHex), 0);
    lv_label_set_text(fortune_title_label_, hdr_title.c_str());

    lv_obj_t* poem_box = lv_obj_create(fortune_overlay_);
    lv_obj_set_size(poem_box, 264, 62);
    StyleCleanBox(poem_box);
    lv_obj_set_style_bg_color(poem_box, lv_color_hex(kXuanPaperInsetHex), 0);
    lv_obj_set_style_bg_opa(poem_box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(poem_box, 1, 0);
    lv_obj_set_style_border_color(poem_box, lv_color_hex(pal.card_border_hex), 0);
    lv_obj_set_style_radius(poem_box, 6, 0);
    lv_obj_set_style_pad_all(poem_box, 6, 0);

    fortune_poem_label_ = lv_label_create(poem_box);
    lv_obj_set_width(fortune_poem_label_, 248);
    lv_label_set_long_mode(fortune_poem_label_, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_font(fortune_poem_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(fortune_poem_label_, lv_color_hex(pal.card_ink_hex), 0);
    lv_obj_set_style_text_align(fortune_poem_label_, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_text(fortune_poem_label_, spoem.c_str());
    lv_obj_center(fortune_poem_label_);

    fortune_yi_label_ = lv_label_create(fortune_overlay_);
    lv_obj_set_width(fortune_yi_label_, 264);
    lv_label_set_long_mode(fortune_yi_label_, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_font(fortune_yi_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(fortune_yi_label_, lv_color_hex(0x3F7A63), 0);
    lv_label_set_text(fortune_yi_label_, yi_line.c_str());

    fortune_ji_label_ = lv_label_create(fortune_overlay_);
    lv_obj_set_width(fortune_ji_label_, 264);
    lv_label_set_long_mode(fortune_ji_label_, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_font(fortune_ji_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(fortune_ji_label_, lv_color_hex(0xB45962), 0);
    lv_label_set_text(fortune_ji_label_, ji_line.c_str());

    fortune_shaking_.store(false);
    fortune_visible_.store(true);
    EnforceOverlayZOrderLocked();
    ESP_LOGI(TAG, "[UI-FORTUNE] Rendered Xuan-paper card: %s | '%s' | %s | %s",
             hdr_title.c_str(), spoem.c_str(), yi_line.c_str(), ji_line.c_str());
}

void BaizeStageDisplay::HideBaizeFortuneCard() {
    if (!fortune_visible_.load() && fortune_overlay_ == nullptr) return;
    DisplayLockGuard lock(this);
    DestroyFortuneOverlayLocked();
}

// ============================================================================
// Acupoint Guidance Card (Warm Xuan-Paper Guofeng Pixel Card, On-Demand)
// ============================================================================
void BaizeStageDisplay::DestroyAcupointOverlayLocked() {
    acupoint_visible_.store(false);
    if (acupoint_overlay_ != nullptr) {
        RecursiveCancelAnims(acupoint_overlay_);
        lv_obj_delete(acupoint_overlay_);
        acupoint_overlay_ = nullptr;
        acupoint_pulse_ring_ = nullptr;
        acupoint_target_dot_ = nullptr;
        ESP_LOGI(TAG, "[UI-ACUPOINT-CLEAN] Destroyed acupoint card cleanly (free_sram=%lu B, min_sram=%lu B, free_psram=%lu B)",
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    }
}

void BaizeStageDisplay::ShowBaizeAcupointCard(const char* code, const char* name_cn,
                                              const char* body_part_cn, const char* state_label,
                                              const char* location_tip,
                                              uint8_t rel_x_pct, uint8_t rel_y_pct) {
    std::string c_str = (code && code[0] != '\0') ? code : "AC-ACU-SHENMEN";
    std::string n_str = (name_cn && name_cn[0] != '\0') ? name_cn : "神门穴";
    std::string b_str = (body_part_cn && body_part_cn[0] != '\0') ? body_part_cn : "经穴定位";
    (void)state_label;
    std::string t_str = (location_tip && location_tip[0] != '\0')
                            ? location_tip
                            : "以拇指指腹轻柔按揉1~2分钟，以微有酸胀感为度。";

    DisplayLockGuard lock(this);
    DestroyFortuneOverlayLocked();
    DestroyAcupointOverlayLocked();

    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    acupoint_overlay_ = lv_obj_create(lv_screen_active());
    lv_obj_set_size(acupoint_overlay_, 288, 192);
    StyleXuanPaperCard(acupoint_overlay_, pal, 10, 2);
    lv_obj_set_style_bg_opa(acupoint_overlay_, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(acupoint_overlay_, 8, 0);
    lv_obj_set_style_pad_row(acupoint_overlay_, 6, 0);
    lv_obj_set_flex_flow(acupoint_overlay_, LV_FLEX_FLOW_COLUMN);
    lv_obj_align(acupoint_overlay_, LV_ALIGN_CENTER, 0, 0);

    // Header Row
    lv_obj_t* hdr = lv_obj_create(acupoint_overlay_);
    lv_obj_set_size(hdr, 268, 24);
    StyleCleanBox(hdr);
    lv_obj_set_style_bg_opa(hdr, LV_OPA_TRANSP, 0);
    lv_obj_set_flex_flow(hdr, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(hdr, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);

    lv_obj_t* title_lbl = lv_label_create(hdr);
    lv_obj_set_style_text_font(title_lbl, &font_puhui_20_4, 0);
    lv_obj_set_style_text_color(title_lbl, lv_color_hex(pal.card_ink_hex), 0);
    lv_label_set_text(title_lbl, n_str.c_str());

    lv_obj_t* part_lbl = lv_label_create(hdr);
    lv_obj_set_style_text_font(part_lbl, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(part_lbl, lv_color_hex(kCoralAccentHex), 0);
    lv_label_set_text(part_lbl, b_str.c_str());

    // Content Row: Left Meridian Schematic (80x142) + Right Tip Box (182x142)
    lv_obj_t* mid_row = lv_obj_create(acupoint_overlay_);
    lv_obj_set_size(mid_row, 268, 144);
    StyleCleanBox(mid_row);
    lv_obj_set_style_bg_opa(mid_row, LV_OPA_TRANSP, 0);
    lv_obj_set_style_pad_column(mid_row, 6, 0);
    lv_obj_set_flex_flow(mid_row, LV_FLEX_FLOW_ROW);

    lv_obj_t* diagram_box = lv_obj_create(mid_row);
    lv_obj_set_size(diagram_box, 80, 142);
    StyleCleanBox(diagram_box);
    lv_obj_set_style_bg_color(diagram_box, lv_color_hex(kXuanPaperInsetHex), 0);
    lv_obj_set_style_bg_opa(diagram_box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(diagram_box, 1, 0);
    lv_obj_set_style_border_color(diagram_box, lv_color_hex(pal.card_border_hex), 0);
    lv_obj_set_style_radius(diagram_box, 6, 0);

    lv_obj_t* limb_outline = lv_obj_create(diagram_box);
    lv_obj_set_size(limb_outline, 48, 110);
    lv_obj_align(limb_outline, LV_ALIGN_CENTER, 0, 0);
    StyleCleanBox(limb_outline);
    lv_obj_set_style_bg_color(limb_outline, lv_color_hex(pal.card_bg_hex), 0);
    lv_obj_set_style_bg_opa(limb_outline, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(limb_outline, 1, 0);
    lv_obj_set_style_border_color(limb_outline, lv_color_hex(pal.card_border_hex), 0);
    lv_obj_set_style_radius(limb_outline, 16, 0);

    int clamped_rx = std::clamp<int>(rel_x_pct, 24, 76);
    int clamped_ry = std::clamp<int>(rel_y_pct, 22, 78);
    acupoint_dot_cx_ = 16 + (clamped_rx * 48) / 100;
    acupoint_dot_cy_ = 16 + (clamped_ry * 108) / 100;

    lv_obj_t* meridian_line = lv_obj_create(diagram_box);
    lv_obj_set_size(meridian_line, 2, 98);
    lv_obj_set_pos(meridian_line, acupoint_dot_cx_ - 1, 22);
    StyleCleanBox(meridian_line);
    lv_obj_set_style_bg_color(meridian_line, lv_color_hex(kJadeAccentHex), 0);
    lv_obj_set_style_bg_opa(meridian_line, LV_OPA_60, 0);

    acupoint_pulse_ring_ = lv_obj_create(diagram_box);
    lv_obj_set_size(acupoint_pulse_ring_, 20, 20);
    StyleCleanBox(acupoint_pulse_ring_);
    lv_obj_set_style_radius(acupoint_pulse_ring_, 10, 0);
    lv_obj_set_style_bg_color(acupoint_pulse_ring_, lv_color_hex(kCoralAccentHex), 0);
    lv_obj_set_style_bg_opa(acupoint_pulse_ring_, LV_OPA_40, 0);
    lv_obj_set_pos(acupoint_pulse_ring_, acupoint_dot_cx_ - 10, acupoint_dot_cy_ - 10);

    acupoint_target_dot_ = lv_obj_create(diagram_box);
    lv_obj_set_size(acupoint_target_dot_, 8, 8);
    StyleCleanBox(acupoint_target_dot_);
    lv_obj_set_style_radius(acupoint_target_dot_, 4, 0);
    lv_obj_set_style_bg_color(acupoint_target_dot_, lv_color_hex(kCoralAccentHex), 0);
    lv_obj_set_style_bg_opa(acupoint_target_dot_, LV_OPA_COVER, 0);
    lv_obj_set_pos(acupoint_target_dot_, acupoint_dot_cx_ - 4, acupoint_dot_cy_ - 4);

    lv_obj_t* tip_box = lv_obj_create(mid_row);
    lv_obj_set_size(tip_box, 182, 142);
    lv_obj_set_style_bg_color(tip_box, lv_color_hex(kXuanPaperInsetHex), 0);
    lv_obj_set_style_bg_opa(tip_box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(tip_box, 1, 0);
    lv_obj_set_style_border_color(tip_box, lv_color_hex(pal.card_border_hex), 0);
    lv_obj_set_style_radius(tip_box, 6, 0);
    lv_obj_set_style_pad_all(tip_box, 6, 0);
    lv_obj_set_scroll_dir(tip_box, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(tip_box, LV_SCROLLBAR_MODE_OFF);

    lv_obj_t* tip_lbl = lv_label_create(tip_box);
    lv_obj_set_width(tip_lbl, 168);
    lv_label_set_long_mode(tip_lbl, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_font(tip_lbl, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(tip_lbl, lv_color_hex(pal.card_ink_hex), 0);
    lv_label_set_text(tip_lbl, t_str.c_str());

    acupoint_visible_.store(true);
    EnforceOverlayZOrderLocked();
    ESP_LOGI(TAG, "[UI-ACUPOINT] Rendered Xuan-paper card '%s' (%s | %s) | free_sram=%lu B",
             c_str.c_str(), n_str.c_str(), b_str.c_str(),
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
}

void BaizeStageDisplay::HideBaizeAcupointCard() {
    if (!acupoint_visible_.load() && acupoint_overlay_ == nullptr) return;
    DisplayLockGuard lock(this);
    DestroyAcupointOverlayLocked();
}

// ============================================================================
// 100% Silent Star Memory Archiving (User Explicit Requirement: 0 Popup, 0 Flying Star, 0 Carousel!)
// ============================================================================
void BaizeStageDisplay::PlayBaizeFlyingStar(const char* four_symbol, const char* star_host,
                                            const char* color_code, const char* title) {
    ESP_LOGI(TAG, "[UI-STAR-SILENT] 100%% background silent star archive (0 screen popup): sym='%s' host='%s' color='%s' title='%s'",
             four_symbol ? four_symbol : "",
             star_host ? star_host : "",
             color_code ? color_code : "",
             title ? title : "");
}

void BaizeStageDisplay::SetBaizeIdleStarBadge(const char* four_symbol, const char* star_host,
                                              const char* color_code, const char* title,
                                              int badge_idx, int badge_total) {
    (void)four_symbol;
    (void)star_host;
    (void)color_code;
    (void)title;
    (void)badge_idx;
    (void)badge_total;
}

// ============================================================================
// 6-Digit Pairing Card (Warm Xuan-Paper Guofeng Pixel Card, On-Demand)
// ============================================================================
void BaizeStageDisplay::DestroyPairingOverlayLocked() {
    pair_visible_.store(false);
    if (pair_overlay_ != nullptr) {
        RecursiveCancelAnims(pair_overlay_);
        lv_obj_delete(pair_overlay_);
        pair_overlay_ = nullptr;
        pair_code_label_ = nullptr;
        pair_sub_label_ = nullptr;
        pair_foot_label_ = nullptr;
        ESP_LOGI(TAG, "[UI-PAIR-CLEAN] Destroyed pairing card cleanly (free_sram=%lu B, min_sram=%lu B, free_psram=%lu B)",
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    }
}

void BaizeStageDisplay::ShowBaizePairingCard(const char* pair_code, int expires_sec) {
    std::string raw = (pair_code && pair_code[0] != '\0') ? pair_code : "------";
    std::string spaced;
    for (size_t i = 0; i < raw.size(); ++i) {
        if (i > 0) spaced += "  ";
        spaced.push_back(raw[i]);
    }
    int mins = std::max(1, (expires_sec + 59) / 60);

    DisplayLockGuard lock(this);
    DestroyPairingOverlayLocked();

    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    pair_overlay_ = lv_obj_create(lv_screen_active());
    lv_obj_set_size(pair_overlay_, 280, 178);
    StyleXuanPaperCard(pair_overlay_, pal, 10, 2);
    lv_obj_set_style_bg_opa(pair_overlay_, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(pair_overlay_, 10, 0);
    lv_obj_set_style_pad_row(pair_overlay_, 6, 0);
    lv_obj_set_flex_flow(pair_overlay_, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(pair_overlay_, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_align(pair_overlay_, LV_ALIGN_CENTER, 0, 0);

    pair_sub_label_ = lv_label_create(pair_overlay_);
    lv_obj_set_style_text_font(pair_sub_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(pair_sub_label_, lv_color_hex(kCoralAccentHex), 0);
    lv_label_set_text(pair_sub_label_, "瑞兽结契码");

    lv_obj_t* code_box = lv_obj_create(pair_overlay_);
    lv_obj_set_size(code_box, 248, 72);
    StyleCleanBox(code_box);
    lv_obj_set_style_bg_color(code_box, lv_color_hex(kXuanPaperInsetHex), 0);
    lv_obj_set_style_bg_opa(code_box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(code_box, 1, 0);
    lv_obj_set_style_border_color(code_box, lv_color_hex(pal.card_border_hex), 0);
    lv_obj_set_style_radius(code_box, 8, 0);

    pair_code_label_ = lv_label_create(code_box);
    lv_obj_set_style_text_font(pair_code_label_, &font_puhui_20_4, 0);
    lv_obj_set_style_text_color(pair_code_label_, lv_color_hex(pal.card_ink_hex), 0);
    lv_label_set_text(pair_code_label_, spaced.c_str());
    lv_obj_center(pair_code_label_);

    char foot_buf[64];
    snprintf(foot_buf, sizeof(foot_buf), "App 洞天输入 · %d分钟有效", mins);
    pair_foot_label_ = lv_label_create(pair_overlay_);
    lv_obj_set_style_text_font(pair_foot_label_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(pair_foot_label_, lv_color_hex(kMutedInkTextHex), 0);
    lv_label_set_text(pair_foot_label_, foot_buf);

    pair_visible_.store(true);
    EnforceOverlayZOrderLocked();
    ESP_LOGI(TAG, "[UI-PAIR-CARD] Rendered Xuan-paper 6-digit pairing card: code='%s' expires=%ds",
             raw.c_str(), expires_sec);
}

void BaizeStageDisplay::ShowBaizePairingSuccess(const char* status_hint) {
    (void)status_hint;
    DisplayLockGuard lock(this);
    DestroyPairingOverlayLocked();

    SkinGradientPalette pal = GetSkinPalette(active_skin_.skin_id);
    pair_overlay_ = lv_obj_create(lv_screen_active());
    lv_obj_set_size(pair_overlay_, 188, 72);
    StyleXuanPaperCard(pair_overlay_, pal, 10, 2);
    lv_obj_set_style_bg_opa(pair_overlay_, LV_OPA_COVER, 0);
    lv_obj_align(pair_overlay_, LV_ALIGN_CENTER, 0, 0);

    pair_code_label_ = lv_label_create(pair_overlay_);
    lv_obj_set_style_text_font(pair_code_label_, &font_puhui_20_4, 0);
    lv_obj_set_style_text_color(pair_code_label_, lv_color_hex(kJadeAccentHex), 0);
    lv_label_set_text(pair_code_label_, "结契已成");
    lv_obj_center(pair_code_label_);

    pair_visible_.store(true);
    EnforceOverlayZOrderLocked();
    ESP_LOGI(TAG, "[UI-PAIR-OK] Rendered pairing success capsule");
}

void BaizeStageDisplay::HideBaizePairingCard() {
    if (!pair_visible_.load() && pair_overlay_ == nullptr) return;
    DisplayLockGuard lock(this);
    DestroyPairingOverlayLocked();
}

void BaizeStageDisplay::SetDarkCurtainOpacity(uint8_t opa) {
    if (curtain_opa_.load() == opa) {
        return;
    }
    curtain_opa_.store(opa);
    DisplayLockGuard lock(this);
    if (dark_curtain_ == nullptr) return;
    if (opa == 0) {
        lv_obj_set_style_bg_opa(dark_curtain_, LV_OPA_TRANSP, 0);
        lv_obj_add_flag(dark_curtain_, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_remove_flag(dark_curtain_, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_style_bg_opa(dark_curtain_, opa, 0);
    }
}

void BaizeStageDisplay::EnforceOverlayZOrderLocked() {
    // Deterministic Z-Order on active screen:
    // 1. bg_img_ (bottom)
    // 2. breath_overlay_ concentric rings -> sprite_img_ (BaiZe sits inside/over rings) -> breath_pill_
    //    Wait: keeping breath_overlay_ transparent over sprite_img_ with low-opa rings + top pill lets rings frame BaiZe cleanly!
    // 3. pulse_pill_ / wuyin_toast_ / hd_viewfinder_
    // 4. fortune_overlay_ / acupoint_overlay_
    // 5. pair_overlay_
    // 6. dark_curtain_ (lives on lv_layer_top(), always topmost)
    // The watch canvas covers desktop hints and the mirror indicator outside its circle.
    if (mirror_dot_ != nullptr) lv_obj_move_foreground(mirror_dot_);
    if (hint_toast_ != nullptr) lv_obj_move_foreground(hint_toast_);
    BaizeWatchMode::Get().RaiseLocked();
    if (breath_visible_.load() && breath_overlay_ != nullptr) {
        lv_obj_move_foreground(breath_overlay_);
    }
    if (pulse_pill_ != nullptr) {
        lv_obj_move_foreground(pulse_pill_);
    }
    if (wuyin_toast_ != nullptr) {
        lv_obj_move_foreground(wuyin_toast_);
    }
    if (hd_viewfinder_visible_.load() && hd_viewfinder_ != nullptr) {
        lv_obj_move_foreground(hd_viewfinder_);
    }
    if (fortune_visible_.load() && fortune_overlay_ != nullptr) {
        lv_obj_move_foreground(fortune_overlay_);
    }
    if (acupoint_visible_.load() && acupoint_overlay_ != nullptr) {
        lv_obj_move_foreground(acupoint_overlay_);
    }
    if (pair_visible_.load() && pair_overlay_ != nullptr) {
        lv_obj_move_foreground(pair_overlay_);
    }
}
