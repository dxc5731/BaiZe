#pragma once

// ============================================================================
// BaiZe ESP32 Circular Screen Intervention Local Configuration Template
// ----------------------------------------------------------------------------
// IMPORTANT:
// - Put real Wi-Fi / SERVER_IP / X-Device-Id / X-Device-Key secrets inside
//   `esp32_intervention_config.local.h` (git-ignored) or NVS namespace `baize`
//   (`iv_host`, `iv_port`, `iv_dev_id`, `iv_dev_key`).
// - NEVER commit plaintext device keys to shared source files or print them
//   in serial logs!
// ============================================================================

#if __has_include("esp32_intervention_config.local.h")
#include "esp32_intervention_config.local.h"
#endif

// Optional Wi-Fi override (empty string = reuse existing firmware/NVS Wi-Fi)
#ifndef BAIZE_IV_WIFI_SSID
#define BAIZE_IV_WIFI_SSID ""
#endif

#ifndef BAIZE_IV_WIFI_PASSWORD
#define BAIZE_IV_WIFI_PASSWORD ""
#endif

// Backend HTTP / WS server address (default port 8000)
#ifndef BAIZE_IV_SERVER_IP
#define BAIZE_IV_SERVER_IP "192.168.137.1"
#endif

#ifndef BAIZE_IV_SERVER_PORT
#define BAIZE_IV_SERVER_PORT 8000
#endif

// Device authentication headers:
//   X-Device-Id:  DEVICE_ID  (empty = use the board MAC address)
//   X-Device-Key: DEVICE_KEY (empty = read from NVS `baize/iv_dev_key` or `baize/dev_key`)
#ifndef BAIZE_IV_DEVICE_ID
#define BAIZE_IV_DEVICE_ID ""
#endif

#ifndef BAIZE_IV_DEVICE_KEY
#define BAIZE_IV_DEVICE_KEY ""
#endif

// Recommended non-blocking HTTP poll interval: 1200 ms (1.0 ~ 1.5 s)
#ifndef BAIZE_IV_POLL_INTERVAL_MS
#define BAIZE_IV_POLL_INTERVAL_MS 1200
#endif

// Boot directly into circular watch face (`IDLE_WATCHFACE`, D=236px @ cx=160,cy=120)
// Set to 1 for round-screen handoff acceptance; KEY4 short-press / swipe-down still toggles Desk Mode.
#ifndef BAIZE_IV_BOOT_INTO_WATCH
#define BAIZE_IV_BOOT_INTO_WATCH 1
#endif
