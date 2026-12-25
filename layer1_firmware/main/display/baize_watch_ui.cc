// Display integration for the mirror HUD and the active watch UI diagnostics.
#include "baize_ui.h"
#include "baize_screen_mirror.h"
#include "watch_mode/baize_watch_mode.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_memory_utils.h>
#include <esp_timer.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <new>

#define TAG "BaizeWatch"

LV_FONT_DECLARE(font_puhui_14_1);
LV_FONT_DECLARE(font_puhui_20_4);

namespace {

void StyleBare(lv_obj_t* obj) {
    lv_obj_set_style_pad_all(obj, 0, 0);
    lv_obj_set_style_border_width(obj, 0, 0);
    lv_obj_set_style_radius(obj, 0, 0);
    lv_obj_set_style_shadow_width(obj, 0, 0);
    lv_obj_set_scrollbar_mode(obj, LV_SCROLLBAR_MODE_OFF);
    lv_obj_remove_flag(obj, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_remove_flag(obj, LV_OBJ_FLAG_CLICKABLE);
}

void CancelAnimsRecursive(lv_obj_t* obj) {
    if (obj == nullptr) return;
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; ++i) {
        CancelAnimsRecursive(lv_obj_get_child(obj, static_cast<int32_t>(i)));
    }
    lv_anim_delete(obj, nullptr);
}

} // namespace

// ---------------------------------------------------------------------------
// Mirror indicator / hint toast / redraw
// ---------------------------------------------------------------------------
void BaizeStageDisplay::RequestBaizeFullRedraw() {
    DisplayLockGuard lock(this);
    lv_obj_invalidate(lv_screen_active());
    lv_obj_invalidate(lv_layer_top());
}

void BaizeStageDisplay::SetBaizeMirrorIndicator(bool on) {
    DisplayLockGuard lock(this);
    mirror_on_ = on;
    if (on) {
        if (mirror_dot_ == nullptr) {
            mirror_dot_ = lv_obj_create(lv_screen_active());
            StyleBare(mirror_dot_);
            lv_obj_set_size(mirror_dot_, 6, 6);
            lv_obj_set_style_radius(mirror_dot_, 2, 0);
            lv_obj_set_style_bg_color(mirror_dot_, lv_color_hex(0xE8868E), 0); // coral-pink pixel cast dot
            lv_obj_set_style_bg_opa(mirror_dot_, LV_OPA_COVER, 0);
            lv_obj_set_style_border_width(mirror_dot_, 1, 0);
            lv_obj_set_style_border_color(mirror_dot_, lv_color_hex(0xFFF1EE), 0);
            lv_obj_set_style_border_opa(mirror_dot_, LV_OPA_70, 0);
            lv_obj_set_pos(mirror_dot_, 31, 12);
        }
        lv_obj_remove_flag(mirror_dot_, LV_OBJ_FLAG_HIDDEN);
    } else if (mirror_dot_ != nullptr) {
        lv_obj_delete(mirror_dot_);
        mirror_dot_ = nullptr;
    }
    if (guest_pill_lbl_ != nullptr) {
        lv_obj_set_pos(guest_pill_lbl_, on ? 41 : 32, 7);
    }
    EnforceOverlayZOrderLocked();
}

void BaizeStageDisplay::DestroyHintToastLocked() {
    hint_toast_hide_at_ms_ = 0;
    hint_toast_fading_ = false;
    if (hint_toast_ != nullptr) {
        CancelAnimsRecursive(hint_toast_);
        lv_obj_delete(hint_toast_);
        hint_toast_ = nullptr;
        hint_toast_lbl_ = nullptr;
    }
}

void BaizeStageDisplay::ShowBaizeHintToast(const char* text, int duration_ms, bool bottom) {
    if (text == nullptr || text[0] == '\0') return;
    DisplayLockGuard lock(this);
    DestroyHintToastLocked();
    hint_toast_ = lv_obj_create(lv_screen_active());
    StyleBare(hint_toast_);
    lv_obj_set_size(hint_toast_, LV_SIZE_CONTENT, 24);
    lv_obj_set_style_bg_color(hint_toast_, lv_color_hex(0xFAF3E6), 0);
    lv_obj_set_style_bg_opa(hint_toast_, LV_OPA_90, 0);
    lv_obj_set_style_border_width(hint_toast_, 1, 0);
    lv_obj_set_style_border_color(hint_toast_, lv_color_hex(0xDFB3AE), 0);
    lv_obj_set_style_radius(hint_toast_, 12, 0);
    lv_obj_set_style_pad_left(hint_toast_, 11, 0);
    lv_obj_set_style_pad_right(hint_toast_, 11, 0);
    hint_toast_lbl_ = lv_label_create(hint_toast_);
    lv_obj_set_style_text_font(hint_toast_lbl_, &font_puhui_14_1, 0);
    lv_obj_set_style_text_color(hint_toast_lbl_, lv_color_hex(0x5A4A48), 0);
    lv_label_set_text(hint_toast_lbl_, text);
    lv_obj_center(hint_toast_lbl_);
    if (bottom) {
        lv_obj_align(hint_toast_, LV_ALIGN_BOTTOM_MID, 0, -10);
    } else {
        lv_obj_align(hint_toast_, LV_ALIGN_TOP_MID, 0, 8);
    }
    hint_toast_hide_at_ms_ = (esp_timer_get_time() / 1000) + std::max(400, duration_ms);
    hint_toast_fading_ = false;
    EnforceOverlayZOrderLocked();
    ESP_LOGI(TAG, "[HINT-TOAST] '%s' (%dms, %s)", text, duration_ms, bottom ? "bottom" : "top");
}

// ---------------------------------------------------------------------------
// Watch face: assets
// ---------------------------------------------------------------------------


// ---------------------------------------------------------------------------
// Watch face: lifecycle
// ---------------------------------------------------------------------------












// ---------------------------------------------------------------------------
// Watch face: 30 FPS physics + partial invalidation
// ---------------------------------------------------------------------------




int BaizeStageDisplay::FormatBaizeWatchStatsJson(char* buf, size_t cap) {
    const auto& watch = baize_watch::BaizeWatchMode::Get();
    constexpr unsigned caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA;
    const std::string state = watch.DebugStateJson();
    return snprintf(buf, cap, "%.*s,\"dma_free\":%u,\"dma_min\":%u}",
                    int(state.size() - 1), state.c_str(),
                    unsigned(heap_caps_get_free_size(caps)), unsigned(heap_caps_get_minimum_free_size(caps)));
}
