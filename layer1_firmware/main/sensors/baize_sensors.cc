#include "baize_sensors.h"
#include "settings.h"

#include <freertos/idf_additions.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

#define TAG "BaizeSensors"

namespace {

constexpr uint32_t kBus2SpeedHz = 100000; // Steady 100kHz for mixed onboard + external DuPont bus
constexpr int kI2cTimeoutMs = 25;         // Bounded 25ms timeout prevents long Bus 2 stalls on DuPont vibration

// AHT30 (0x38)
constexpr uint8_t kAht30Addr = 0x38;
constexpr uint8_t kAht30CmdReset = 0xBA;
constexpr uint8_t kAht30CmdTrigger = 0xAC;

// LTR-578ALS-01 (0x53) & legacy AP3216C (0x1E)
constexpr uint8_t kLtr578Addr = 0x53;
constexpr uint8_t kAp3216cAddr = 0x1E;
constexpr uint8_t kLtr578MainCtrl = 0x00;
constexpr uint8_t kLtr578PsPulses = 0x02;
constexpr uint8_t kLtr578PsMeasRate = 0x03;
constexpr uint8_t kLtr578AlsMeasRate = 0x04;
constexpr uint8_t kLtr578AlsGain = 0x05;
constexpr uint8_t kLtr578PartId = 0x06;
constexpr uint8_t kLtr578PsData = 0x08;
constexpr uint8_t kLtr578AlsData = 0x0D;
constexpr uint8_t kAp3216cSysCon = 0x00;
constexpr uint8_t kAp3216cIrDataL = 0x0A;

// MAX30102 (0x57)
constexpr uint8_t kMax30102Addr = 0x57;
constexpr uint8_t kMaxRegIntrStatus1 = 0x00;
constexpr uint8_t kMaxRegIntrEnable1 = 0x02;
constexpr uint8_t kMaxRegIntrEnable2 = 0x03;
constexpr uint8_t kMaxRegFifoWrPtr = 0x04;
constexpr uint8_t kMaxRegFifoData = 0x07;
constexpr uint8_t kMaxRegFifoConfig = 0x08;
constexpr uint8_t kMaxRegModeConfig = 0x09;
constexpr uint8_t kMaxRegSpo2Config = 0x0A;
constexpr uint8_t kMaxRegLed1PaRed = 0x0C;
constexpr uint8_t kMaxRegLed2PaIr = 0x0D;
constexpr uint8_t kMaxRegRevId = 0xFE;
constexpr uint8_t kMaxRegPartId = 0xFF;
constexpr uint8_t kMaxExpectedPartId = 0x15;
constexpr uint8_t kMaxDefaultLedPa = 0x28; // ~8.0mA balanced drive (cool & anti-saturation)
constexpr uint8_t kMaxReducedLedPa = 0x18; // ~4.8mA fallback if strong skin reflection nears 18-bit rail

// Finger detection & DSP constants (25Hz effective rate = 100Hz / 4 hardware average)
constexpr uint32_t kFingerOnIrThreshold = 50000;
constexpr uint32_t kFingerOffIrThreshold = 45000;
constexpr uint32_t kFingerMinRedThreshold = 20000;
constexpr size_t kPpgWindowSize = 256;     // 10.24s @ 25Hz in PSRAM
constexpr size_t kRmsStatSamples = 75;     // 3.0s @ 25Hz for AC/DC RMS & SpO2 Ratio-of-Ratios
constexpr size_t kMaxIbiHistory = 7;

// Ambient light dark-mode hysteresis & PS proximity constants
// Calibrated on V1.1 board LTR-578ALS-01 (0.25 lux/count):
//   - Dim/shaded indoor desk (room lights ON): als_raw = 11..25 (2.8 ~ 6.2 lux) -> MUST STAY AWAKE!
//   - True lights-off pitch-dark room / covered: als_raw = 0..3  (0.0 ~ 0.75 lux) -> dark companion mode
constexpr float kDarkEnterLuxThreshold = 0.8f;
constexpr float kDarkExitLuxThreshold = 2.0f;
constexpr int64_t kDarkEnterConfirmMs = 3000;
constexpr int64_t kDarkExitConfirmMs = 600;
constexpr uint16_t kPsDeltaThreshold = 45;
constexpr uint16_t kPsMinAbsThreshold = 55;
constexpr int64_t kPsGreetCooldownMs = 6000;

int64_t NowMs() {
    return esp_timer_get_time() / 1000;
}

float MagnusSaturationVaporPressureHpa(float temp_c) {
    return 6.1094f * std::exp((17.625f * temp_c) / (temp_c + 243.04f));
}

esp_err_t WriteReg8(i2c_master_dev_handle_t dev, uint8_t reg, uint8_t val) {
    uint8_t buf[2] = {reg, val};
    return i2c_master_transmit(dev, buf, sizeof(buf), kI2cTimeoutMs);
}

esp_err_t ReadRegs(i2c_master_dev_handle_t dev, uint8_t reg, uint8_t* out, size_t len) {
    return i2c_master_transmit_receive(dev, &reg, 1, out, len, kI2cTimeoutMs);
}

float ComputeMedianFloat(const float* arr, size_t n) {
    if (n == 0) return 0.0f;
    float tmp[16];
    size_t k = std::min<size_t>(n, 16);
    for (size_t i = 0; i < k; ++i) tmp[i] = arr[i];
    std::sort(tmp, tmp + k);
    if (k & 1) {
        return tmp[k / 2];
    }
    return 0.5f * (tmp[k / 2 - 1] + tmp[k / 2]);
}

} // namespace

// Entire sensor & DSP workspace resides in 8MB Octal PSRAM (MALLOC_CAP_SPIRAM)
struct BaizeSensors::PsramWorkspace {
    // I2C device handles on Bus 2 (all 100kHz)
    i2c_master_dev_handle_t aht30_dev = nullptr;
    i2c_master_dev_handle_t ltr_dev = nullptr;
    i2c_master_dev_handle_t max_dev = nullptr;

    // Tunable thermal compensation params
    float temp_delta_max_c = BaizeSensors::kDefaultTempDeltaMaxC;
    float temp_tau_sec = BaizeSensors::kDefaultTempTauSec;

    // Live snapshots (copied under snap_mutex_)
    BaizeEnvironmentSnapshot env_snap;
    BaizeBiometricsSnapshot bio_snap;

    // AHT30 split state machine
    bool aht30_conversion_pending = false;
    int64_t aht30_trigger_ms = 0;
    int64_t aht30_last_sample_ms = -10000;
    int aht30_fail_streak = 0;

    // LTR-578ALS-01 / AP3216C state
    uint8_t ltr_addr = kLtr578Addr;
    uint8_t ltr_part_id = 0;
    int64_t ltr_last_poll_ms = 0;
    float ps_baseline_f = 0.0f;
    int ps_init_count = 0;
    int ps_near_streak = 0;
    bool ps_hand_present = false;
    int64_t last_ps_greet_ms = -10000;
    int64_t dark_candidate_since_ms = 0;
    int64_t bright_candidate_since_ms = 0;
    int ltr_fail_streak = 0;

    // MAX30102 connection & LED trim state
    uint8_t max_rev_id = 0;
    uint8_t max_led_pa = kMaxDefaultLedPa;
    int max_nack_streak = 0;
    int max_sat_streak = 0;
    int64_t max_last_probe_ms = -10000;
    bool pending_trim_down = false;

    // MAX30102 PSRAM ring buffers & traditional DSP filter states (25Hz)
    float ir_raw_ring[kPpgWindowSize];
    float red_raw_ring[kPpgWindowSize];
    float ir_ac_ring[kPpgWindowSize];
    float red_ac_ring[kPpgWindowSize];
    float ppg_bp_ring[kPpgWindowSize];
    size_t ring_head = 0;
    size_t ring_count = 0;
    size_t finger_touch_samples = 0;

    float dc_ir = 0.0f;
    float dc_red = 0.0f;
    float ac_hist[5];
    size_t ac_hist_cnt = 0;
    float lp_drift = 0.0f;
    float bp_prev2 = 0.0f;
    float bp_prev1 = 0.0f;
    int64_t prev1_sample_ms = 0;

    int64_t last_peak_ms = 0;
    float last_peak_amp = 0.0f;
    float ibi_history_ms[kMaxIbiHistory];
    size_t ibi_count = 0;
    size_t ibi_head = 0;

    float smoothed_bpm = 0.0f;
    float smoothed_spo2 = 0.0f;
    bool had_valid_in_current_touch = false;
    int last_fresh_bpm = 0;
    int last_fresh_spo2 = 0;
    int64_t last_fresh_ms = -100000;
    uint8_t fifo_burst_buf[48]; // 8 samples * 6 bytes scratch in PSRAM

    // Round 6/7: QMI8658 6-axis IMU motion classifier workspace (33.3Hz @ 30ms tick, 100% PSRAM)
    int64_t max_last_fifo_poll_ms = 0;
    int64_t watch_motion_quiet_until_ms = 0;
    bool imu_base_inited = false;
    float base_ax = 0.0f, base_ay = 0.0f, base_az = 1.0f;
    float lp_ax = 0.0f, lp_ay = 0.0f, lp_az = 1.0f;

    // Shake fortune sliding window (32 samples = 960ms @ 33.3Hz): reversals >= 3, peak >= 1.85g, gyro >= 35 dps, 10s cooldown
    float shake_norm_ring[32];
    float shake_gyro_ring[32];
    size_t shake_ring_idx = 0;
    int8_t shake_axis_sign[3] = {0, 0, 0};
    int64_t shake_rev_times_ms[12];
    size_t shake_rev_head = 0;
    int64_t last_shake_ms = -20000;

    // Gentle hug rock window (sustained 1.2~2.0s, tilt >= 12 deg, peak in [1.12g, 1.65g], smooth gyro rocking, 25s cooldown)
    int64_t hug_active_ms = 0;
    int64_t hug_pause_grace_ms = 0;
    int64_t hug_disqualified_until_ms = 0;
    float hug_peak_acc_g = 0.0f;
    float hug_gyro_sum = 0.0f;
    uint32_t hug_sample_cnt = 0;
    int8_t hug_last_gyro_sign = 0;
    int hug_gyro_reversals = 0;
    int64_t last_hug_rock_ms = -30000;
};

BaizeSensors::BaizeSensors() = default;

BaizeSensors::~BaizeSensors() {
    running_.store(false);
    if (task_handle_ != nullptr) {
        vTaskDelay(pdMS_TO_TICKS(120));
        vTaskDeleteWithCaps(task_handle_);
        task_handle_ = nullptr;
    }
    if (ws_ != nullptr) {
        if (bus2_mutex_ != nullptr) {
            std::lock_guard<std::recursive_mutex> lock(*bus2_mutex_);
            if (ws_->aht30_dev) i2c_master_bus_rm_device(ws_->aht30_dev);
            if (ws_->ltr_dev) i2c_master_bus_rm_device(ws_->ltr_dev);
            if (ws_->max_dev) i2c_master_bus_rm_device(ws_->max_dev);
        }
        heap_caps_free(ws_);
        ws_ = nullptr;
    }
}

bool BaizeSensors::Initialize(i2c_master_bus_handle_t bus2_handle,
                              std::recursive_mutex* bus2_mutex,
                              bool qmi8658_online,
                              BaizeSensorsCallbacks callbacks) {
    if (bus2_handle == nullptr || bus2_mutex == nullptr) {
        return false;
    }
    bus2_ = bus2_handle;
    bus2_mutex_ = bus2_mutex;
    callbacks_ = std::move(callbacks);

    if (ws_ == nullptr) {
        ws_ = static_cast<PsramWorkspace*>(
            heap_caps_calloc(1, sizeof(PsramWorkspace), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
        );
        if (ws_ == nullptr) {
            ESP_LOGE(TAG, "Failed to allocate PsramWorkspace (%u B) in PSRAM",
                     (unsigned)sizeof(PsramWorkspace));
            return false;
        }
    }

    // Read optional NVS thermal calibration overrides BEFORE starting PSRAM-stack task
    {
        Settings cfg("baize", false);
        int delta_c100 = cfg.GetInt("t_comp_c100", 200); // default 2.00 C
        int tau_s = cfg.GetInt("t_comp_tau_s", 180);    // default 180 s
        ws_->temp_delta_max_c = std::clamp(delta_c100 / 100.0f, 0.0f, 6.0f);
        ws_->temp_tau_sec = std::clamp(static_cast<float>(tau_s), 30.0f, 1800.0f);
    }

    ws_->env_snap = BaizeEnvironmentSnapshot{};
    ws_->env_snap.qmi8658_present = qmi8658_online;
    ws_->bio_snap = BaizeBiometricsSnapshot{};
    ws_->max_led_pa = kMaxDefaultLedPa;
    ws_->aht30_last_sample_ms = -10000;
    ws_->last_ps_greet_ms = -10000;
    ws_->max_last_probe_ms = -10000;
    ws_->last_shake_ms = -20000;
    ws_->last_hug_rock_ms = -30000;

    {
        std::lock_guard<std::recursive_mutex> lock(*bus2_mutex_);
        InitAht30Locked();
        InitLightProximityLocked();
        ProbeAndInitMax30102Locked(true);
    }

    {
        std::lock_guard<std::mutex> sl(snap_mutex_);
        // Snapshots already initialized inside ws_
    }

    running_.store(true);
    BaseType_t rc = xTaskCreatePinnedToCoreWithCaps(
        [](void* arg) {
            static_cast<BaizeSensors*>(arg)->SensorTaskLoop();
        },
        "baize_sensors",
        6144,
        this,
        4,
        &task_handle_,
        0,
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    );
    if (rc != pdPASS) {
        running_.store(false);
        ESP_LOGE(TAG, "Failed to spawn PSRAM-stack sensor task");
        return false;
    }

    ESP_LOGI(TAG,
             "[INIT-OK] BaizeSensors running on Core0 Prio2 (100%% PSRAM stack=6144B + workspace=%uB) | "
             "Bus2@100kHz: AHT30(0x38)=%d LTR578(0x%02X)=%d QMI8658(0x6A)=%d MAX30102(0x57)=%d (dT_max=%.2fC, tau=%.0fs)",
             (unsigned)sizeof(PsramWorkspace),
             (int)ws_->env_snap.aht30_present,
             (unsigned)ws_->ltr_addr,
             (int)ws_->env_snap.ltr_present,
             (int)ws_->env_snap.qmi8658_present,
             (int)ws_->bio_snap.sensor_present,
             ws_->temp_delta_max_c,
             ws_->temp_tau_sec);
    return true;
}

bool BaizeSensors::InitAht30Locked() {
    if (i2c_master_probe(bus2_, kAht30Addr, kI2cTimeoutMs) != ESP_OK) {
        ws_->env_snap.aht30_present = false;
        ESP_LOGW(TAG, "AHT30 (0x38 on Bus2) probe NACK -> present=false");
        return false;
    }
    if (ws_->aht30_dev == nullptr) {
        i2c_device_config_t cfg = {};
        cfg.dev_addr_length = I2C_ADDR_BIT_LEN_7;
        cfg.device_address = kAht30Addr;
        cfg.scl_speed_hz = kBus2SpeedHz;
        if (i2c_master_bus_add_device(bus2_, &cfg, &ws_->aht30_dev) != ESP_OK) {
            ws_->env_snap.aht30_present = false;
            return false;
        }
    }
    uint8_t rst = kAht30CmdReset;
    esp_err_t err = i2c_master_transmit(ws_->aht30_dev, &rst, 1, kI2cTimeoutMs);
    if (err == ESP_OK) {
        ws_->env_snap.aht30_present = true;
        ESP_LOGI(TAG, "AHT30 (0x38 on Bus2 @ 100kHz) initialized: present=true");
        return true;
    }
    ws_->env_snap.aht30_present = false;
    ESP_LOGW(TAG, "AHT30 (0x38 on Bus2) soft-reset failed (%s) -> present=false", esp_err_to_name(err));
    return false;
}

bool BaizeSensors::TriggerAht30Locked() {
    if (!ws_->env_snap.aht30_present || ws_->aht30_dev == nullptr) {
        return false;
    }
    uint8_t cmd[3] = {kAht30CmdTrigger, 0x33, 0x00};
    esp_err_t err = i2c_master_transmit(ws_->aht30_dev, cmd, sizeof(cmd), kI2cTimeoutMs);
    if (err != ESP_OK) {
        if (++ws_->aht30_fail_streak >= 3) {
            ESP_LOGW(TAG, "AHT30 (0x38) trigger NACK (%s)", esp_err_to_name(err));
        }
        return false;
    }
    ws_->aht30_conversion_pending = true;
    ws_->aht30_trigger_ms = NowMs();
    return true;
}

bool BaizeSensors::ReadAht30ResultLocked() {
    if (!ws_->aht30_conversion_pending || ws_->aht30_dev == nullptr) {
        return false;
    }
    uint8_t buf[6] = {0};
    esp_err_t err = i2c_master_receive(ws_->aht30_dev, buf, sizeof(buf), kI2cTimeoutMs);
    ws_->aht30_conversion_pending = false;
    if (err != ESP_OK) {
        if (++ws_->aht30_fail_streak >= 3) {
            ESP_LOGW(TAG, "AHT30 (0x38) read NACK (%s)", esp_err_to_name(err));
        }
        return false;
    }
    if ((buf[0] & 0x80) != 0) {
        // Still busy; skip gracefully without blocking Bus 2
        return false;
    }
    ws_->aht30_fail_streak = 0;

    uint32_t raw_h = ((uint32_t)buf[1] << 12) | ((uint32_t)buf[2] << 4) | (buf[3] >> 4);
    uint32_t raw_t = (((uint32_t)buf[3] & 0x0F) << 16) | ((uint32_t)buf[4] << 8) | buf[5];
    float rh_raw = std::clamp((float)raw_h * 100.0f / 1048576.0f, 1.0f, 99.5f);
    float t_raw = (float)raw_t * 200.0f / 1048576.0f - 50.0f;

    float uptime_s = static_cast<float>(esp_timer_get_time() / 1000000LL);
    // Exponential PCB self-heating model: dT(t) = dT_max * (1 - exp(-t / tau))
    // Add 0.45 * dT_max baseline warm floor if board was warm-restarted and raw temp > 26C,
    // blended smoothly into the exact exponential saturation curve dT_max!
    float exp_factor = 1.0f - std::exp(-uptime_s / ws_->temp_tau_sec);
    float delta_t = ws_->temp_delta_max_c * exp_factor;
    float t_comp = t_raw - delta_t;

    // Magnus saturation vapor pressure humidity recalculation
    float es_raw = MagnusSaturationVaporPressureHpa(t_raw);
    float e_actual = (rh_raw / 100.0f) * es_raw;
    float es_comp = MagnusSaturationVaporPressureHpa(t_comp);
    float rh_comp = (es_comp > 0.01f) ? std::clamp(100.0f * (e_actual / es_comp), 1.0f, 99.0f) : rh_raw;

    std::lock_guard<std::mutex> sl(snap_mutex_);
    ws_->env_snap.env_valid = true;
    ws_->env_snap.temp_raw_c = t_raw;
    ws_->env_snap.temp_offset_c = delta_t;
    ws_->env_snap.temp_comp_c = t_comp;
    ws_->env_snap.humidity_raw_rh = rh_raw;
    ws_->env_snap.humidity_comp_rh = rh_comp;
    ws_->env_snap.uptime_sec = static_cast<uint32_t>(uptime_s);
    return true;
}

bool BaizeSensors::InitLightProximityLocked() {
    // 1. Prefer V1.1 onboard LTR-578ALS-01 (0x53, PART_ID=0xB1)
    if (i2c_master_probe(bus2_, kLtr578Addr, kI2cTimeoutMs) == ESP_OK) {
        if (ws_->ltr_dev != nullptr && ws_->ltr_addr != kLtr578Addr) {
            i2c_master_bus_rm_device(ws_->ltr_dev);
            ws_->ltr_dev = nullptr;
        }
        if (ws_->ltr_dev == nullptr) {
            i2c_device_config_t cfg = {};
            cfg.dev_addr_length = I2C_ADDR_BIT_LEN_7;
            cfg.device_address = kLtr578Addr;
            cfg.scl_speed_hz = kBus2SpeedHz;
            if (i2c_master_bus_add_device(bus2_, &cfg, &ws_->ltr_dev) != ESP_OK) {
                ws_->ltr_dev = nullptr;
            }
        }
        if (ws_->ltr_dev != nullptr) {
            uint8_t pid = 0;
            if (ReadRegs(ws_->ltr_dev, kLtr578PartId, &pid, 1) == ESP_OK && ((pid & 0xF0) == 0xB0)) {
                ws_->ltr_addr = kLtr578Addr;
                ws_->ltr_part_id = pid;
                // Follow verified 11_bootloader BSP register configuration (ALS 18-bit 100ms Gain=3x + PS 11-bit 48 pulses)
                WriteReg8(ws_->ltr_dev, kLtr578AlsMeasRate, 0x22);
                WriteReg8(ws_->ltr_dev, kLtr578AlsGain, 0x01);
                WriteReg8(ws_->ltr_dev, kLtr578PsMeasRate, 0x45);
                WriteReg8(ws_->ltr_dev, kLtr578PsPulses, 0x30);
                if (WriteReg8(ws_->ltr_dev, kLtr578MainCtrl, 0x03) == ESP_OK) {
                    ws_->env_snap.ltr_present = true;
                    ws_->env_snap.is_ltr578 = true;
                    ESP_LOGI(TAG, "LTR-578ALS-01 (0x53 on Bus2 @ 100kHz) initialized: PART_ID=0x%02X ALS+PS active", pid);
                    return true;
                }
            }
        }
    }

    // 2. Fallback probe for legacy AP3216C (0x1E)
    if (i2c_master_probe(bus2_, kAp3216cAddr, kI2cTimeoutMs) == ESP_OK) {
        if (ws_->ltr_dev != nullptr) {
            i2c_master_bus_rm_device(ws_->ltr_dev);
            ws_->ltr_dev = nullptr;
        }
        i2c_device_config_t cfg = {};
        cfg.dev_addr_length = I2C_ADDR_BIT_LEN_7;
        cfg.device_address = kAp3216cAddr;
        cfg.scl_speed_hz = kBus2SpeedHz;
        if (i2c_master_bus_add_device(bus2_, &cfg, &ws_->ltr_dev) == ESP_OK) {
            WriteReg8(ws_->ltr_dev, kAp3216cSysCon, 0x03);
            uint8_t check = 0;
            if (ReadRegs(ws_->ltr_dev, kAp3216cSysCon, &check, 1) == ESP_OK && check == 0x03) {
                ws_->ltr_addr = kAp3216cAddr;
                ws_->env_snap.ltr_present = true;
                ws_->env_snap.is_ltr578 = false;
                ESP_LOGI(TAG, "AP3216C (0x1E legacy fallback on Bus2 @ 100kHz) initialized: ALS+PS active");
                return true;
            }
        }
    }

    ws_->env_snap.ltr_present = false;
    ESP_LOGW(TAG, "Neither LTR-578ALS-01 (0x53) nor AP3216C (0x1E) responded on Bus2 -> present=false");
    return false;
}

bool BaizeSensors::PollLightProximityLocked(int64_t now_ms, bool& fire_greet,
                                            uint16_t& greet_ps, uint16_t& greet_base,
                                            float& greet_lux, bool& greet_dark) {
    fire_greet = false;
    if (!ws_->env_snap.ltr_present || ws_->ltr_dev == nullptr) {
        return false;
    }

    uint16_t ps_val = 0;
    uint32_t als_raw = 0;
    float lux_val = 0.0f;

    if (ws_->env_snap.is_ltr578) {
        uint8_t ps_buf[2] = {0};
        uint8_t als_buf[3] = {0};
        if (ReadRegs(ws_->ltr_dev, kLtr578PsData, ps_buf, 2) != ESP_OK ||
            ReadRegs(ws_->ltr_dev, kLtr578AlsData, als_buf, 3) != ESP_OK) {
            if (++ws_->ltr_fail_streak >= 5) {
                ESP_LOGW(TAG, "LTR-578ALS-01 (0x53) read NACK streak=%d, re-enabling MAIN_CTRL", ws_->ltr_fail_streak);
                WriteReg8(ws_->ltr_dev, kLtr578MainCtrl, 0x03);
                ws_->ltr_fail_streak = 0;
            }
            return false;
        }
        ws_->ltr_fail_streak = 0;
        uint16_t raw_ps16 = ((uint16_t)ps_buf[1] << 8) | ps_buf[0];
        bool ps_overflow = (raw_ps16 & 0x0800) != 0;
        ps_val = ps_overflow ? 0 : (raw_ps16 & 0x07FF);

        als_raw = (((uint32_t)(als_buf[2] & 0x0F)) << 16) | ((uint32_t)als_buf[1] << 8) | als_buf[0];
        // Gain=3x, 18-bit 100ms -> ~0.25 lux/count
        lux_val = static_cast<float>(als_raw) * 0.25f;
    } else {
        uint8_t buf[6] = {0};
        if (ReadRegs(ws_->ltr_dev, kAp3216cIrDataL, buf, 6) != ESP_OK) {
            return false;
        }
        als_raw = ((uint32_t)buf[3] << 8) | buf[2];
        lux_val = static_cast<float>(als_raw) * 0.35f;
        ps_val = (buf[4] & 0x40) ? 0 : (((uint16_t)(buf[5] & 0x3F) << 4) | (buf[4] & 0x0F));
    }

    // 1. Dynamic PS baseline tracking & "未触先迎" proximity detection
    if (ws_->ps_init_count < 6) {
        if (ps_val < 500) {
            ws_->ps_baseline_f = (ws_->ps_init_count == 0)
                                     ? static_cast<float>(ps_val)
                                     : (ws_->ps_baseline_f * ws_->ps_init_count + ps_val) / (ws_->ps_init_count + 1);
            ws_->ps_init_count++;
        } else if (ws_->ps_init_count == 0) {
            ws_->ps_baseline_f = 20.0f;
            ws_->ps_init_count = 1;
        }
    }

    uint16_t base_u16 = static_cast<uint16_t>(std::round(ws_->ps_baseline_f));
    uint16_t trigger_thresh = std::max<uint16_t>(kPsMinAbsThreshold, base_u16 + kPsDeltaThreshold);
    uint16_t release_thresh = std::max<uint16_t>(base_u16 + 18, kPsMinAbsThreshold - 15);

    if (ps_val >= trigger_thresh) {
        ws_->ps_near_streak++;
        if (!ws_->ps_hand_present && ws_->ps_near_streak >= 2) {
            ws_->ps_hand_present = true;
            bool asleep = screen_asleep_atomic_.load();
            if (asleep || (now_ms - ws_->last_ps_greet_ms >= kPsGreetCooldownMs)) {
                ws_->last_ps_greet_ms = now_ms;
                fire_greet = true;
            }
        }
    } else {
        ws_->ps_near_streak = 0;
        if (ps_val <= release_thresh) {
            ws_->ps_hand_present = false;
            // Gently adapt baseline only when no object is hovering above sensor
            if (ws_->ps_init_count >= 6 && ps_val < 400) {
                ws_->ps_baseline_f = 0.97f * ws_->ps_baseline_f + 0.03f * static_cast<float>(ps_val);
                base_u16 = static_cast<uint16_t>(std::round(ws_->ps_baseline_f));
            }
        }
    }

    // 2. Dual-threshold hysteresis for night dark environment (prevents LCD self-glow oscillation!)
    bool prev_dark = is_dark_atomic_.load();
    bool new_dark = prev_dark;
    if (!prev_dark) {
        if (lux_val <= kDarkEnterLuxThreshold) {
            if (ws_->dark_candidate_since_ms == 0) {
                ws_->dark_candidate_since_ms = now_ms;
            } else if (now_ms - ws_->dark_candidate_since_ms >= kDarkEnterConfirmMs) {
                new_dark = true;
                ws_->dark_candidate_since_ms = 0;
                ESP_LOGI(TAG, "[ALS-DARK] Entered dark environment: lux=%.1f <= %.1f",
                         lux_val, kDarkEnterLuxThreshold);
            }
        } else {
            ws_->dark_candidate_since_ms = 0;
        }
    } else {
        if (lux_val >= kDarkExitLuxThreshold) {
            if (ws_->bright_candidate_since_ms == 0) {
                ws_->bright_candidate_since_ms = now_ms;
            } else if (now_ms - ws_->bright_candidate_since_ms >= kDarkExitConfirmMs) {
                new_dark = false;
                ws_->bright_candidate_since_ms = 0;
                ESP_LOGI(TAG, "[ALS-BRIGHT] Exited dark environment: lux=%.1f >= %.1f",
                         lux_val, kDarkExitLuxThreshold);
            }
        } else {
            ws_->bright_candidate_since_ms = 0;
        }
    }
    is_dark_atomic_.store(new_dark);

    if (fire_greet) {
        greet_ps = ps_val;
        greet_base = base_u16;
        greet_lux = lux_val;
        greet_dark = new_dark;
    }

    std::lock_guard<std::mutex> sl(snap_mutex_);
    ws_->env_snap.als_raw = als_raw;
    ws_->env_snap.als_lux = lux_val;
    ws_->env_snap.ps_raw = ps_val;
    ws_->env_snap.ps_baseline = base_u16;
    ws_->env_snap.is_dark_env = new_dark;
    ws_->env_snap.uptime_sec = static_cast<uint32_t>(esp_timer_get_time() / 1000000LL);
    return true;
}

bool BaizeSensors::ProbeAndInitMax30102Locked(bool log_missing_hint) {
    ws_->max_last_probe_ms = NowMs();
    if (i2c_master_probe(bus2_, kMax30102Addr, kI2cTimeoutMs) != ESP_OK) {
        ws_->bio_snap.sensor_present = false;
        if (log_missing_hint) {
            ESP_LOGW(TAG,
                     "[MAX30102-OFFLINE] 0x57 NOT detected on Bus2 (SDA2=GPIO38, SCL2=GPIO48)! "
                     "Check J4/J12 4Pin DuPont SDA/SCL/GND contact & 3.3V/5V LDO supply. Will auto-retry every 3s.");
        }
        return false;
    }

    if (ws_->max_dev == nullptr) {
        i2c_device_config_t cfg = {};
        cfg.dev_addr_length = I2C_ADDR_BIT_LEN_7;
        cfg.device_address = kMax30102Addr;
        cfg.scl_speed_hz = kBus2SpeedHz;
        if (i2c_master_bus_add_device(bus2_, &cfg, &ws_->max_dev) != ESP_OK) {
            ws_->max_dev = nullptr;
            ws_->bio_snap.sensor_present = false;
            return false;
        }
    }

    uint8_t part_id = 0;
    uint8_t rev_id = 0;
    esp_err_t pid_err = ReadRegs(ws_->max_dev, kMaxRegPartId, &part_id, 1);
    if (pid_err != ESP_OK || part_id != kMaxExpectedPartId) {
        ws_->bio_snap.sensor_present = false;
        ESP_LOGW(TAG, "MAX30102 (0x57) PART_ID check failed (%s): got 0x%02X (expected 0x15)",
                 esp_err_to_name(pid_err), part_id);
        return false;
    }
    ReadRegs(ws_->max_dev, kMaxRegRevId, &rev_id, 1);
    ws_->max_rev_id = rev_id;

    // Soft reset chip, clear FIFO pointers, configure 32-deep FIFO (SMP_AVE=4 + rollover) + SpO2 100Hz (25Hz effective) 18-bit
    WriteReg8(ws_->max_dev, kMaxRegModeConfig, 0x40);
    // Short spin wait (~2ms) for MAX30102 internal reset bit to clear without long bus stall
    for (int i = 0; i < 6; ++i) {
        uint8_t mc = 0x40;
        if (ReadRegs(ws_->max_dev, kMaxRegModeConfig, &mc, 1) == ESP_OK && (mc & 0x40) == 0) {
            break;
        }
    }

    uint8_t dummy_intr[2] = {0};
    ReadRegs(ws_->max_dev, kMaxRegIntrStatus1, dummy_intr, 2);
    WriteReg8(ws_->max_dev, kMaxRegIntrEnable1, 0x00);
    WriteReg8(ws_->max_dev, kMaxRegIntrEnable2, 0x00);

    uint8_t zero_ptrs[4] = {kMaxRegFifoWrPtr, 0x00, 0x00, 0x00}; // WR_PTR=0, OVF=0, RD_PTR=0
    i2c_master_transmit(ws_->max_dev, zero_ptrs, sizeof(zero_ptrs), kI2cTimeoutMs);

    ws_->max_led_pa = kMaxDefaultLedPa;
    if (WriteReg8(ws_->max_dev, kMaxRegFifoConfig, 0x5F) != ESP_OK ||
        WriteReg8(ws_->max_dev, kMaxRegSpo2Config, 0x27) != ESP_OK ||
        WriteReg8(ws_->max_dev, kMaxRegLed1PaRed, ws_->max_led_pa) != ESP_OK ||
        WriteReg8(ws_->max_dev, kMaxRegLed2PaIr, ws_->max_led_pa) != ESP_OK ||
        WriteReg8(ws_->max_dev, kMaxRegModeConfig, 0x03) != ESP_OK) {
        ws_->bio_snap.sensor_present = false;
        ESP_LOGW(TAG, "MAX30102 (0x57) register configuration NACK -> present=false");
        return false;
    }

    ws_->max_nack_streak = 0;
    ResetPulseDspState(false);
    {
        std::lock_guard<std::mutex> sl(snap_mutex_);
        ws_->bio_snap.sensor_present = true;
    }
    ESP_LOGI(TAG,
             "MAX30102 (0x57 on Bus2 @ 100kHz) verified & online: PART_ID=0x%02X REV_ID=0x%02X "
             "(SpO2 Red+IR, 100Hz/4=25Hz FIFO32, 18-bit, LED_PA=0x%02X)",
             part_id, rev_id, ws_->max_led_pa);
    return true;
}

bool BaizeSensors::SetMax30102LedCurrentLocked(uint8_t pa_val) {
    if (ws_->max_dev == nullptr) return false;
    if (WriteReg8(ws_->max_dev, kMaxRegLed1PaRed, pa_val) == ESP_OK &&
        WriteReg8(ws_->max_dev, kMaxRegLed2PaIr, pa_val) == ESP_OK) {
        ws_->max_led_pa = pa_val;
        return true;
    }
    return false;
}

void BaizeSensors::ResetPulseDspState(bool keep_dc_floor) {
    ws_->ring_head = 0;
    ws_->ring_count = 0;
    ws_->finger_touch_samples = 0;
    ws_->dc_ir = 0.0f;
    ws_->dc_red = 0.0f;
    ws_->ac_hist_cnt = 0;
    ws_->lp_drift = 0.0f;
    ws_->bp_prev2 = 0.0f;
    ws_->bp_prev1 = 0.0f;
    ws_->prev1_sample_ms = 0;
    ws_->last_peak_ms = 0;
    ws_->last_peak_amp = 0.0f;
    ws_->ibi_count = 0;
    ws_->ibi_head = 0;
    ws_->smoothed_bpm = 0.0f;
    ws_->smoothed_spo2 = 0.0f;
    ws_->max_sat_streak = 0;
    ws_->pending_trim_down = false;
    ws_->had_valid_in_current_touch = false;

    finger_atomic_.store(false);
    std::lock_guard<std::mutex> sl(snap_mutex_);
    ws_->bio_snap.finger_detected = false;
    ws_->bio_snap.valid = false;
    ws_->bio_snap.heart_rate_bpm = 0;
    ws_->bio_snap.spo2_pct = 0;
    ws_->bio_snap.confidence = 0.0f;
    if (!keep_dc_floor) {
        ws_->bio_snap.ir_dc = 0;
        ws_->bio_snap.red_dc = 0;
    }
}

bool BaizeSensors::PollMax30102FifoLocked(int64_t now_ms, bool& fire_touch,
                                          bool& fire_bio_ev, bool& bio_finger_on, bool& bio_just_locked) {
    fire_touch = false;
    fire_bio_ev = false;
    bio_finger_on = false;
    bio_just_locked = false;

    if (!ws_->bio_snap.sensor_present || ws_->max_dev == nullptr) {
        return false;
    }

    uint8_t ptrs[3] = {0}; // WR_PTR (0x04), OVF_COUNTER (0x05), RD_PTR (0x06)
    esp_err_t err = ReadRegs(ws_->max_dev, kMaxRegFifoWrPtr, ptrs, sizeof(ptrs));
    if (err != ESP_OK) {
        if (++ws_->max_nack_streak >= 3) {
            ESP_LOGW(TAG,
                     "[MAX30102-DISCONNECT] 3 consecutive I2C NACKs (%s) on 0x57 -> marking present=false & clearing BPM/SpO2!",
                     esp_err_to_name(err));
            ResetPulseDspState(false);
            {
                std::lock_guard<std::mutex> sl(snap_mutex_);
                ws_->bio_snap.sensor_present = false;
            }
            if (ws_->max_led_pa != kMaxDefaultLedPa) {
                ws_->max_led_pa = kMaxDefaultLedPa;
            }
        }
        return false;
    }
    ws_->max_nack_streak = 0;

    uint8_t wr_ptr = ptrs[0] & 0x1F;
    uint8_t ovf_cnt = ptrs[1] & 0x1F;
    uint8_t rd_ptr = ptrs[2] & 0x1F;
    int avail = (ovf_cnt > 0) ? 32 : ((wr_ptr - rd_ptr) & 0x1F);
    if (avail <= 0) {
        return true;
    }

    // Cap burst per 90ms cycle to at most 8 samples (48 bytes = <4.3ms @ 100kHz) so XL9555 PA mute is never delayed
    if (avail > 8) {
        avail = 8;
    }

    err = ReadRegs(ws_->max_dev, kMaxRegFifoData, ws_->fifo_burst_buf, static_cast<size_t>(avail) * 6);
    if (err != ESP_OK) {
        ws_->max_nack_streak++;
        return false;
    }

    // Reconstruct 25Hz (40ms step) sample timestamps ending at now_ms
    int64_t first_sample_ms = now_ms - static_cast<int64_t>(avail - 1) * 40;
    for (int i = 0; i < avail; ++i) {
        const uint8_t* p = ws_->fifo_burst_buf + i * 6;
        uint32_t red_raw = ((((uint32_t)p[0] << 16) | ((uint32_t)p[1] << 8) | p[2]) & 0x03FFFFu);
        uint32_t ir_raw = ((((uint32_t)p[3] << 16) | ((uint32_t)p[4] << 8) | p[5]) & 0x03FFFFu);
        ProcessMax30102Sample(red_raw, ir_raw, first_sample_ms + static_cast<int64_t>(i) * 40,
                              fire_touch, fire_bio_ev, bio_finger_on, bio_just_locked);
    }

    if (ws_->pending_trim_down && ws_->max_led_pa != kMaxReducedLedPa) {
        ws_->pending_trim_down = false;
        if (SetMax30102LedCurrentLocked(kMaxReducedLedPa)) {
            ws_->dc_ir = 0.0f;
            ws_->dc_red = 0.0f;
            ws_->finger_touch_samples = 0;
            ESP_LOGI(TAG, "MAX30102 auto-trimmed LED_PA -> 0x%02X to avoid ADC rail saturation", kMaxReducedLedPa);
        }
    } else if (!finger_atomic_.load() && ws_->max_led_pa != kMaxDefaultLedPa) {
        SetMax30102LedCurrentLocked(kMaxDefaultLedPa);
    }

    return true;
}

void BaizeSensors::ProcessMax30102Sample(uint32_t red_raw, uint32_t ir_raw, int64_t sample_ms,
                                         bool& fire_touch, bool& fire_bio_ev,
                                         bool& bio_finger_on, bool& bio_just_locked) {
    bool was_on = finger_atomic_.load();
    bool now_on = was_on ? (ir_raw >= kFingerOffIrThreshold && red_raw >= (kFingerMinRedThreshold - 4000))
                         : (ir_raw >= kFingerOnIrThreshold && red_raw >= kFingerMinRedThreshold);

    // Always update raw DC monitor values so off-finger noise floor is observable
    {
        std::lock_guard<std::mutex> sl(snap_mutex_);
        ws_->bio_snap.ir_dc = ir_raw;
        ws_->bio_snap.red_dc = red_raw;
        ws_->bio_snap.timestamp_ms = sample_ms;
    }

    if (!now_on) {
        if (was_on) {
            bool had_valid = ws_->had_valid_in_current_touch;
            ESP_LOGI(TAG, "[PULSE] Finger released (IR_DC=%lu < %lu) -> instant zero-fake-BPM clear",
                     (unsigned long)ir_raw, (unsigned long)kFingerOffIrThreshold);
            ResetPulseDspState(true);
            if (had_valid) {
                fire_bio_ev = true;
                bio_finger_on = false;
                bio_just_locked = false;
            }
        }
        return;
    }

    if (!was_on) {
        finger_atomic_.store(true);
        ws_->finger_touch_samples = 0;
        ws_->dc_ir = static_cast<float>(ir_raw);
        ws_->dc_red = static_cast<float>(red_raw);
        ws_->ac_hist_cnt = 0;
        ws_->lp_drift = 0.0f;
        ws_->bp_prev2 = 0.0f;
        ws_->bp_prev1 = 0.0f;
        ws_->last_peak_ms = 0;
        ws_->last_peak_amp = 0.0f;
        ws_->ibi_count = 0;
        ws_->ibi_head = 0;
        ws_->ring_head = 0;
        ws_->ring_count = 0;
        ws_->had_valid_in_current_touch = false;
        {
            std::lock_guard<std::mutex> sl(snap_mutex_);
            ws_->bio_snap.finger_detected = true;
            ws_->bio_snap.valid = false;
            ws_->bio_snap.heart_rate_bpm = 0;
            ws_->bio_snap.spo2_pct = 0;
            ws_->bio_snap.confidence = 0.0f;
        }
        fire_touch = true;
        ESP_LOGI(TAG, "[PULSE] Finger placed on MAX30102 window (IR_DC=%lu, RED_DC=%lu) -> filtering...",
                 (unsigned long)ir_raw, (unsigned long)red_raw);
    }

    // Saturation check near 18-bit rail (262143)
    if (ir_raw > 252000 && ws_->max_led_pa == kMaxDefaultLedPa) {
        if (++ws_->max_sat_streak >= 12) {
            ws_->pending_trim_down = true;
            ws_->max_sat_streak = 0;
        }
        return;
    }
    ws_->max_sat_streak = 0;

    ws_->finger_touch_samples++;
    float f_ir = static_cast<float>(ir_raw);
    float f_red = static_cast<float>(red_raw);

    // Fast settling during first 0.5s of touch transient, then 0.33Hz high-pass DC tracker
    float alpha_dc = (ws_->finger_touch_samples <= 12) ? 0.65f : 0.92f;
    ws_->dc_ir = alpha_dc * ws_->dc_ir + (1.0f - alpha_dc) * f_ir;
    ws_->dc_red = alpha_dc * ws_->dc_red + (1.0f - alpha_dc) * f_red;

    float ac_ir_raw = -(f_ir - ws_->dc_ir);   // Systolic absorption peak -> positive peak
    float ac_red_raw = -(f_red - ws_->dc_red);

    // Push into PSRAM circular statistical buffer
    size_t idx = ws_->ring_head;
    ws_->ir_raw_ring[idx] = ws_->dc_ir;
    ws_->red_raw_ring[idx] = ws_->dc_red;
    ws_->ir_ac_ring[idx] = ac_ir_raw;
    ws_->red_ac_ring[idx] = ac_red_raw;

    // 5-tap triangular smoothing filter [1, 2, 3, 2, 1] / 9 (~3.6Hz low-pass @ 25Hz)
    if (ws_->ac_hist_cnt < 5) {
        ws_->ac_hist[ws_->ac_hist_cnt++] = ac_ir_raw;
    } else {
        for (int k = 0; k < 4; ++k) ws_->ac_hist[k] = ws_->ac_hist[k + 1];
        ws_->ac_hist[4] = ac_ir_raw;
    }

    float lp = ac_ir_raw;
    if (ws_->ac_hist_cnt == 5) {
        lp = (ws_->ac_hist[0] + 2.0f * ws_->ac_hist[1] + 3.0f * ws_->ac_hist[2] +
              2.0f * ws_->ac_hist[3] + ws_->ac_hist[4]) * (1.0f / 9.0f);
    }
    ws_->lp_drift = 0.90f * ws_->lp_drift + 0.10f * lp;
    float bp = lp - ws_->lp_drift;

    ws_->ppg_bp_ring[idx] = bp;
    ws_->ring_head = (idx + 1) % kPpgWindowSize;
    if (ws_->ring_count < kPpgWindowSize) {
        ws_->ring_count++;
    }

    // Allow 14 samples (~0.56s) for initial contact transient to settle before peak detection
    if (ws_->finger_touch_samples < 14) {
        ws_->bp_prev2 = ws_->bp_prev1;
        ws_->bp_prev1 = bp;
        ws_->prev1_sample_ms = sample_ms;
        return;
    }

    // Compute 3-second rolling AC RMS & DC mean for adaptive peak threshold, Perfusion Index & SpO2 R-value
    size_t win_n = std::min(ws_->ring_count, kRmsStatSamples);
    float sum_bp2 = 0.0f;
    float sum_ir_ac2 = 0.0f;
    float sum_red_ac2 = 0.0f;
    float sum_ir_dc = 0.0f;
    float sum_red_dc = 0.0f;
    for (size_t k = 0; k < win_n; ++k) {
        size_t pos = (ws_->ring_head + kPpgWindowSize - 1 - k) % kPpgWindowSize;
        float b = ws_->ppg_bp_ring[pos];
        float ia = ws_->ir_ac_ring[pos];
        float ra = ws_->red_ac_ring[pos];
        sum_bp2 += b * b;
        sum_ir_ac2 += ia * ia;
        sum_red_ac2 += ra * ra;
        sum_ir_dc += ws_->ir_raw_ring[pos];
        sum_red_dc += ws_->red_raw_ring[pos];
    }

    float bp_rms = std::sqrt(sum_bp2 / static_cast<float>(win_n));
    float ir_ac_rms = std::sqrt(sum_ir_ac2 / static_cast<float>(win_n));
    float red_ac_rms = std::sqrt(sum_red_ac2 / static_cast<float>(win_n));
    float ir_dc_mean = sum_ir_dc / static_cast<float>(win_n);
    float red_dc_mean = sum_red_dc / static_cast<float>(win_n);
    float perfusion_idx = (ir_dc_mean > 1000.0f) ? (ir_ac_rms / ir_dc_mean) : 0.0f;

    // Physiological Perfusion Index gate (rejects lifeless flat reflection & extreme motion artifact)
    bool pi_plausible = (perfusion_idx >= 0.00035f && perfusion_idx <= 0.075f);

    // Local peak check at (n - 1) = ws_->bp_prev1
    float cand = ws_->bp_prev1;
    int64_t cand_ms = ws_->prev1_sample_ms;
    float adaptive_thresh = std::max(10.0f, 0.45f * bp_rms);

    if (pi_plausible && ws_->finger_touch_samples >= 16 &&
        cand > ws_->bp_prev2 && cand >= bp && cand >= adaptive_thresh) {
        if (ws_->last_peak_ms == 0) {
            ws_->last_peak_ms = cand_ms;
            ws_->last_peak_amp = cand;
        } else {
            int64_t dt_ms = cand_ms - ws_->last_peak_ms;
            if (dt_ms < 250) {
                // Within systolic upstroke window: keep the taller true apex
                if (cand > ws_->last_peak_amp) {
                    ws_->last_peak_ms = cand_ms;
                    ws_->last_peak_amp = cand;
                }
            } else if (dt_ms >= 330 && dt_ms <= 1400) {
                // Valid physiological beat interval (43 ~ 181 BPM)
                ws_->last_peak_ms = cand_ms;
                ws_->last_peak_amp = cand;

                ws_->ibi_history_ms[ws_->ibi_head] = static_cast<float>(dt_ms);
                ws_->ibi_head = (ws_->ibi_head + 1) % kMaxIbiHistory;
                if (ws_->ibi_count < kMaxIbiHistory) {
                    ws_->ibi_count++;
                }

                if (ws_->ibi_count >= 3) {
                    float med_ibi = ComputeMedianFloat(ws_->ibi_history_ms, ws_->ibi_count);
                    float inlier_sum = 0.0f;
                    float dev_sum = 0.0f;
                    int inliers = 0;
                    for (size_t j = 0; j < ws_->ibi_count; ++j) {
                        float v = ws_->ibi_history_ms[j];
                        float rel_err = std::fabs(v - med_ibi) / std::max(med_ibi, 1.0f);
                        if (rel_err <= 0.24f) {
                            inlier_sum += v;
                            dev_sum += rel_err;
                            inliers++;
                        }
                    }

                    if (inliers >= 3) {
                        float mean_ibi = inlier_sum / static_cast<float>(inliers);
                        float mean_rel_dev = dev_sum / static_cast<float>(inliers);
                        float conf = std::clamp(1.0f - mean_rel_dev * 3.5f, 0.0f, 1.0f);
                        float inst_bpm = std::clamp(60000.0f / mean_ibi, 45.0f, 180.0f);

                        if (ws_->smoothed_bpm <= 0.0f) {
                            ws_->smoothed_bpm = inst_bpm;
                        } else {
                            ws_->smoothed_bpm = 0.65f * ws_->smoothed_bpm + 0.35f * inst_bpm;
                        }

                        // Ratio-of-Ratios SpO2 quadratic calibration: R = (AC_red/DC_red) / (AC_ir/DC_ir)
                        float ratio_r = 0.60f;
                        if (ir_ac_rms > 4.0f && red_dc_mean > 5000.0f && ir_dc_mean > 5000.0f) {
                            ratio_r = (red_ac_rms / red_dc_mean) / (ir_ac_rms / ir_dc_mean);
                        }
                        ratio_r = std::clamp(ratio_r, 0.35f, 1.18f);
                        float inst_spo2 = -45.060f * ratio_r * ratio_r + 30.354f * ratio_r + 94.845f;
                        inst_spo2 = std::clamp(inst_spo2, 85.0f, 100.0f);
                        if (ws_->smoothed_spo2 <= 0.0f) {
                            ws_->smoothed_spo2 = inst_spo2;
                        } else {
                            ws_->smoothed_spo2 = 0.70f * ws_->smoothed_spo2 + 0.30f * inst_spo2;
                        }

                        if (conf >= 0.45f) {
                            int final_bpm = std::clamp<int>(static_cast<int>(std::round(ws_->smoothed_bpm)), 45, 180);
                            int final_spo2 = std::clamp<int>(static_cast<int>(std::round(ws_->smoothed_spo2)), 85, 100);
                            bool was_valid = false;
                            {
                                std::lock_guard<std::mutex> sl(snap_mutex_);
                                was_valid = ws_->bio_snap.valid;
                                ws_->bio_snap.valid = true;
                                ws_->bio_snap.heart_rate_bpm = final_bpm;
                                ws_->bio_snap.spo2_pct = final_spo2;
                                ws_->bio_snap.confidence = conf;
                                ws_->last_fresh_bpm = final_bpm;
                                ws_->last_fresh_spo2 = final_spo2;
                                ws_->last_fresh_ms = sample_ms;
                            }
                            ws_->had_valid_in_current_touch = true;
                            if (!was_valid) {
                                fire_bio_ev = true;
                                bio_finger_on = true;
                                bio_just_locked = true;
                                ESP_LOGI(TAG,
                                         "[PULSE-LOCKED] Valid pulse locked: BPM=%d SpO2=%d%% (conf=%.2f, R=%.2f, IR_DC=%.0f)",
                                         final_bpm, final_spo2, conf, ratio_r, ir_dc_mean);
                            }
                        }
                    }
                }
            } else if (dt_ms > 1400) {
                // Gap too long -> re-anchor peak sequence
                ws_->last_peak_ms = cand_ms;
                ws_->last_peak_amp = cand;
                if (dt_ms > 2400) {
                    ws_->ibi_count = 0;
                    ws_->ibi_head = 0;
                }
            }
        }
    }

    // If finger stays still on non-pulsatile surface > 3.2s without valid peaks, ensure valid=false
    if (ws_->last_peak_ms > 0 && (sample_ms - ws_->last_peak_ms) > 3200) {
        ws_->ibi_count = 0;
        std::lock_guard<std::mutex> sl(snap_mutex_);
        ws_->bio_snap.valid = false;
        ws_->bio_snap.heart_rate_bpm = 0;
        ws_->bio_snap.spo2_pct = 0;
        ws_->bio_snap.confidence = 0.0f;
    }

    ws_->bp_prev2 = ws_->bp_prev1;
    ws_->bp_prev1 = bp;
    ws_->prev1_sample_ms = sample_ms;
}

void BaizeSensors::ApplySyntheticImuOverlay(float& ax, float& ay, float& az, float& gx, float& gy, float& gz) {
    int64_t synth_until = synth_until_ms_.load(std::memory_order_acquire);
    if (synth_until <= 0) return;
    const int64_t now_ms = NowMs();
    if (now_ms < synth_until) {
        const float t = static_cast<float>(now_ms - synth_start_ms_) / 1000.0f;
        const float w = 6.2831853f * synth_freq_hz_;
        ax += synth_amp_g_ * std::cos(w * t);
        ay += synth_amp_g_ * std::sin(w * t);
        az += 0.15f * synth_amp_g_ * std::cos(w * t);
        gx += 120.0f * std::cos(w * t);
        gy += 90.0f * std::sin(w * t);
    } else {
        synth_until_ms_.store(0, std::memory_order_release);
        ESP_LOGI(TAG, "[IMU-SYNTH] synthetic wrist-tilt/shake burst finished");
    }
}

void BaizeSensors::PollImuAndClassifyMotion(int64_t now_ms, bool allow_gestures,
                                            bool& fire_shake, float& shake_peak_g, int& shake_reversals,
                                            bool& fire_hug, float& hug_peak_g, float& hug_tilt_deg, float& hug_gyro_dps) {
    fire_shake = false;
    fire_hug = false;
    if (!ws_->env_snap.qmi8658_present || !callbacks_.read_imu_raw) {
        return;
    }

    float ax = 0.0f, ay = 0.0f, az = 0.0f;
    float gx = 0.0f, gy = 0.0f, gz = 0.0f;
    if (!callbacks_.read_imu_raw(ax, ay, az, gx, gy, gz)) {
        return;
    }
    {
        std::lock_guard<std::mutex> al(accel_mutex_);
        last_ax_ = ax;
        last_ay_ = ay;
        last_az_ = az;
        accel_seq_++;
    }

    float acc_norm = std::sqrt(ax * ax + ay * ay + az * az);
    float gyro_norm = std::sqrt(gx * gx + gy * gy + gz * gz);

    if (!ws_->imu_base_inited && acc_norm > 0.45f && acc_norm < 1.65f) {
        ws_->base_ax = ax; ws_->base_ay = ay; ws_->base_az = az;
        ws_->lp_ax = ax;   ws_->lp_ay = ay;   ws_->lp_az = az;
        for (float& v : ws_->shake_norm_ring) v = acc_norm;
        ws_->imu_base_inited = true;
    }

    // Adapt resting desk baseline only when truly stationary (~1.0g & <10 dps)
    if (ws_->imu_base_inited && std::fabs(acc_norm - 1.0f) < 0.06f && gyro_norm < 10.0f) {
        ws_->base_ax = 0.985f * ws_->base_ax + 0.015f * ax;
        ws_->base_ay = 0.985f * ws_->base_ay + 0.015f * ay;
        ws_->base_az = 0.985f * ws_->base_az + 0.015f * az;
    }

    // Slow gravity vector tracker for 3D high-pass dynamic acceleration zero-crossing detection
    ws_->lp_ax = 0.92f * ws_->lp_ax + 0.08f * ax;
    ws_->lp_ay = 0.92f * ws_->lp_ay + 0.08f * ay;
    ws_->lp_az = 0.92f * ws_->lp_az + 0.08f * az;

    float base_norm = std::sqrt(ws_->base_ax * ws_->base_ax + ws_->base_ay * ws_->base_ay + ws_->base_az * ws_->base_az);
    float cos_ang = (ax * ws_->base_ax + ay * ws_->base_ay + az * ws_->base_az) /
                    std::max(0.05f, acc_norm * base_norm);
    float tilt_deg = std::acos(std::clamp(cos_ang, -1.0f, 1.0f)) * 57.2957795f;

    {
        std::lock_guard<std::mutex> sl(snap_mutex_);
        ws_->env_snap.acc_x_g = ax;
        ws_->env_snap.acc_y_g = ay;
        ws_->env_snap.acc_z_g = az;
        ws_->env_snap.acc_norm_g = acc_norm;
        ws_->env_snap.gyro_norm_dps = gyro_norm;
        ws_->env_snap.tilt_delta_deg = tilt_deg;
    }

    if (!allow_gestures) {
        // Task 0 Fix 3A: Flush shake & hug sliding windows during/after speaker playback so loud enclosure buzz leaves zero residue
        for (float& v : ws_->shake_norm_ring) v = 1.0f;
        for (float& g : ws_->shake_gyro_ring) g = 0.0f;
        std::memset(ws_->shake_rev_times_ms, 0, sizeof(ws_->shake_rev_times_ms));
        ws_->shake_axis_sign[0] = ws_->shake_axis_sign[1] = ws_->shake_axis_sign[2] = 0;
        ws_->hug_active_ms = 0;
        ws_->hug_pause_grace_ms = 0;
        ws_->hug_sample_cnt = 0;
        ws_->hug_gyro_sum = 0.0f;
        ws_->hug_peak_acc_g = 0.0f;
        ws_->hug_gyro_reversals = 0;
        return;
    }

    // A. Shake Fortune Classifier: >= 3 direction reversals within 950ms, peak >= 1.85g, AND gyro >= 35 dps (anti-speaker-buzz!)
    ws_->shake_norm_ring[ws_->shake_ring_idx] = acc_norm;
    ws_->shake_gyro_ring[ws_->shake_ring_idx] = gyro_norm;
    ws_->shake_ring_idx = (ws_->shake_ring_idx + 1) % 32;

    float dyn[3] = {ax - ws_->lp_ax, ay - ws_->lp_ay, az - ws_->lp_az};
    bool recorded_rev_this_tick = false;
    for (int axis = 0; axis < 3; ++axis) {
        int8_t new_sign = ws_->shake_axis_sign[axis];
        if (dyn[axis] >= 0.42f) new_sign = 1;
        else if (dyn[axis] <= -0.42f) new_sign = -1;

        if (new_sign != 0 && ws_->shake_axis_sign[axis] != 0 && new_sign != ws_->shake_axis_sign[axis]) {
            if (!recorded_rev_this_tick) {
                ws_->shake_rev_times_ms[ws_->shake_rev_head] = now_ms;
                ws_->shake_rev_head = (ws_->shake_rev_head + 1) % 12;
                recorded_rev_this_tick = true;
            }
        }
        if (new_sign != 0) {
            ws_->shake_axis_sign[axis] = new_sign;
        }
    }

    float window_peak_g = 0.0f;
    float window_peak_gyro = 0.0f;
    for (size_t i = 0; i < 32; ++i) {
        if (ws_->shake_norm_ring[i] > window_peak_g) window_peak_g = ws_->shake_norm_ring[i];
        if (ws_->shake_gyro_ring[i] > window_peak_gyro) window_peak_gyro = ws_->shake_gyro_ring[i];
    }
    int recent_revs = 0;
    for (int64_t rt : ws_->shake_rev_times_ms) {
        if (rt > 0 && (now_ms - rt) <= 950) {
            recent_revs++;
        }
    }

    if (window_peak_g >= 1.85f && window_peak_gyro >= 35.0f && recent_revs >= 3 &&
        (now_ms - ws_->last_shake_ms) >= 10000) {
        ws_->last_shake_ms = now_ms;
        ws_->hug_disqualified_until_ms = now_ms + 2500;
        ws_->hug_active_ms = 0;
        std::memset(ws_->shake_rev_times_ms, 0, sizeof(ws_->shake_rev_times_ms));
        fire_shake = true;
        shake_peak_g = window_peak_g;
        shake_reversals = recent_revs;
        ESP_LOGI(TAG, "[IMU-SHAKE] Shake fortune detected! peak=%.2fg (>=1.85g), gyro=%.1fdps (>=35dps), reversals=%d (>=3)",
                 window_peak_g, window_peak_gyro, recent_revs);
        return;
    }

    // B. Gentle Hug Rock Classifier (Task 4.2 stabilized thresholds against desk micro-vibrations):
    //    lifted/tilted off desk (>=18 deg), sustained >=1.65s, peak acc strictly in [1.16g, 1.65g], smooth angular rocking (45s cooldown)
    if (acc_norm > 1.65f) {
        ws_->hug_disqualified_until_ms = now_ms + 1500;
        ws_->hug_active_ms = 0;
        ws_->hug_sample_cnt = 0;
        ws_->hug_gyro_sum = 0.0f;
        ws_->hug_peak_acc_g = 0.0f;
        ws_->hug_gyro_reversals = 0;
        return;
    }
    if (now_ms < ws_->hug_disqualified_until_ms) {
        return;
    }

    bool tilted_in_arms = (tilt_deg >= 18.0f);
    bool gentle_swing = (gyro_norm >= 20.0f && gyro_norm <= 165.0f) && (acc_norm >= 0.82f && acc_norm <= 1.65f);

    if (tilted_in_arms && gentle_swing) {
        ws_->hug_active_ms += 30;
        ws_->hug_pause_grace_ms = 0;
        if (acc_norm > ws_->hug_peak_acc_g) ws_->hug_peak_acc_g = acc_norm;
        ws_->hug_gyro_sum += gyro_norm;
        ws_->hug_sample_cnt++;

        float dom_gyro = (std::fabs(gx) >= std::fabs(gy) && std::fabs(gx) >= std::fabs(gz))
                             ? gx : ((std::fabs(gy) >= std::fabs(gz)) ? gy : gz);
        int8_t g_sign = (dom_gyro >= 16.0f) ? 1 : ((dom_gyro <= -16.0f) ? -1 : 0);
        if (g_sign != 0 && ws_->hug_last_gyro_sign != 0 && g_sign != ws_->hug_last_gyro_sign) {
            ws_->hug_gyro_reversals++;
        }
        if (g_sign != 0) {
            ws_->hug_last_gyro_sign = g_sign;
        }

        float mean_gyro = (ws_->hug_sample_cnt > 0) ? (ws_->hug_gyro_sum / ws_->hug_sample_cnt) : 0.0f;
        if (ws_->hug_active_ms >= 1650 &&
            ws_->hug_peak_acc_g >= 1.16f && ws_->hug_peak_acc_g <= 1.65f &&
            mean_gyro >= 22.0f && ws_->hug_gyro_reversals >= 3 &&
            (now_ms - ws_->last_hug_rock_ms) >= 45000) {
            ws_->last_hug_rock_ms = now_ms;
            fire_hug = true;
            hug_peak_g = ws_->hug_peak_acc_g;
            hug_tilt_deg = tilt_deg;
            hug_gyro_dps = mean_gyro;
            ESP_LOGI(TAG, "[IMU-HUG-ROCK] Gentle hug rock detected! dur=%ldms peak=%.2fg tilt=%.1fdeg gyro=%.1fdps revs=%d",
                     (long)ws_->hug_active_ms, hug_peak_g, hug_tilt_deg, hug_gyro_dps, ws_->hug_gyro_reversals);
            ws_->hug_active_ms = 0;
            ws_->hug_sample_cnt = 0;
            ws_->hug_gyro_sum = 0.0f;
            ws_->hug_peak_acc_g = 0.0f;
            ws_->hug_gyro_reversals = 0;
        }
    } else if (ws_->hug_active_ms > 0 && tilted_in_arms && ws_->hug_pause_grace_ms < 180) {
        ws_->hug_pause_grace_ms += 30;
    } else {
        ws_->hug_active_ms = 0;
        ws_->hug_pause_grace_ms = 0;
        ws_->hug_sample_cnt = 0;
        ws_->hug_gyro_sum = 0.0f;
        ws_->hug_peak_acc_g = 0.0f;
        ws_->hug_gyro_reversals = 0;
        ws_->hug_last_gyro_sign = 0;
    }
}

void BaizeSensors::SensorTaskLoop() {
    uint32_t tick = 0;
    TickType_t last_wake = xTaskGetTickCount();
    bool was_high_rate = false;
    while (running_.load()) {
        int64_t now_ms = NowMs();

        bool fire_greet = false;
        uint16_t greet_ps = 0, greet_base = 0;
        float greet_lux = 0.0f;
        bool greet_dark = false;

        bool fire_touch = false;
        bool fire_bio_ev = false;
        bool bio_finger_on = false;
        bool bio_just_locked = false;

        bool fire_shake = false;
        float shake_peak_g = 0.0f;
        int shake_reversals = 0;
        bool fire_hug = false;
        float hug_peak_g = 0.0f, hug_tilt_deg = 0.0f, hug_gyro_dps = 0.0f;

        // 0. Task 1.1: Dynamic QMI8658 cadence on Core 0
        //    - Watch gravity active (Face / Stars & awake): 50Hz (20ms) 6-byte accel-only + lock-free publish (<1us)
        //    - Watch non-gravity page or dark-asleep: 0 IMU I2C reads, 50ms low-power standby
        //    - Desktop mode: 33.3Hz (30ms) 6-axis hug_rock / shake_fortune gesture classifier
        const bool watch_wants_g = (callbacks_.wants_watch_gravity && callbacks_.wants_watch_gravity()) ||
                                   watch_high_rate_.load(std::memory_order_relaxed);
        const bool watch_is_on = callbacks_.is_watch_active && callbacks_.is_watch_active();
        if (watch_wants_g && ws_->env_snap.qmi8658_present && callbacks_.read_watch_accel) {
            float ax = 0.0f, ay = 0.0f, az = 1.0f;
            if (callbacks_.read_watch_accel(ax, ay, az)) {
                {
                    std::lock_guard<std::mutex> al(accel_mutex_);
                    last_ax_ = ax;
                    last_ay_ = ay;
                    last_az_ = az;
                    accel_seq_++;
                }
                const float anorm = std::sqrt(ax * ax + ay * ay + az * az);
                if (std::isfinite(anorm) && std::fabs(anorm - 1.0f) > 0.14f) {
                    // Active wrist tilt / shake on watch face -> hold external DuPont Bus 2 burst polls quiet for 750ms!
                    ws_->watch_motion_quiet_until_ms = now_ms + 750;
                }
                {
                    std::lock_guard<std::mutex> sl(snap_mutex_);
                    ws_->env_snap.acc_x_g = ax;
                    ws_->env_snap.acc_y_g = ay;
                    ws_->env_snap.acc_z_g = az;
                    ws_->env_snap.acc_norm_g = anorm;
                }
            }
            // Keep shake/hug sliding windows flushed while in watch mode
            ws_->hug_active_ms = 0;
            ws_->hug_sample_cnt = 0;
        } else if (!watch_is_on) {
            ws_->watch_motion_quiet_until_ms = 0;
            bool allow_imu_gestures = callbacks_.can_trigger_imu_gesture ? callbacks_.can_trigger_imu_gesture() : true;
            PollImuAndClassifyMotion(now_ms, allow_imu_gestures,
                                     fire_shake, shake_peak_g, shake_reversals,
                                     fire_hug, hug_peak_g, hug_tilt_deg, hug_gyro_dps);
        }

        const bool bus2_motion_quiet = watch_wants_g && (now_ms < ws_->watch_motion_quiet_until_ms);

        // 1. MAX30102 FIFO burst read (~90ms interval) OR low-frequency 3s hot-reconnect probe
        //    Paused during active watch shaking so vibrating external DuPont jumpers never glitch I2C Bus 2!
        if (!bus2_motion_quiet && now_ms - ws_->max_last_fifo_poll_ms >= 90) {
            ws_->max_last_fifo_poll_ms = now_ms;
            std::lock_guard<std::recursive_mutex> lock(*bus2_mutex_);
            if (ws_->bio_snap.sensor_present) {
                PollMax30102FifoLocked(now_ms, fire_touch, fire_bio_ev, bio_finger_on, bio_just_locked);
            } else if (now_ms - ws_->max_last_probe_ms >= 3000) {
                ProbeAndInitMax30102Locked(false);
            }
        }

        // 2. LTR-578ALS-01 / AP3216C ALS + PS poll (~180ms interval, separate short mutex lock)
        if (!bus2_motion_quiet && now_ms - ws_->ltr_last_poll_ms >= 180) {
            ws_->ltr_last_poll_ms = now_ms;
            std::lock_guard<std::recursive_mutex> lock(*bus2_mutex_);
            if (ws_->env_snap.ltr_present) {
                PollLightProximityLocked(now_ms, fire_greet, greet_ps, greet_base, greet_lux, greet_dark);
            }
        }

        // 3. AHT30 split non-blocking conversion (every 4.0s trigger -> read >=90ms later, zero sleep under mutex!)
        if (!bus2_motion_quiet) {
            if (ws_->aht30_conversion_pending) {
                if (now_ms - ws_->aht30_trigger_ms >= 85) {
                    std::lock_guard<std::recursive_mutex> lock(*bus2_mutex_);
                    ReadAht30ResultLocked();
                }
            } else if (now_ms - ws_->aht30_last_sample_ms >= 4000) {
                ws_->aht30_last_sample_ms = now_ms;
                std::lock_guard<std::recursive_mutex> lock(*bus2_mutex_);
                if (!ws_->env_snap.aht30_present) {
                    InitAht30Locked();
                }
                TriggerAht30Locked();
            }
        }

        // 4. Fire callbacks OUTSIDE bus2_mutex_ so Application::Schedule / LVGL never contend with I2C Bus 2!
        if (fire_touch && callbacks_.on_finger_touch) {
            callbacks_.on_finger_touch();
        }
        if (fire_greet && callbacks_.on_proximity_greet) {
            callbacks_.on_proximity_greet(greet_ps, greet_base, greet_lux, greet_dark);
        }
        if (fire_bio_ev && callbacks_.on_biometrics_event) {
            callbacks_.on_biometrics_event(bio_finger_on, bio_just_locked);
        }
        if (fire_shake && callbacks_.on_shake_fortune) {
            callbacks_.on_shake_fortune(shake_peak_g, shake_reversals);
        }
        if (fire_hug && callbacks_.on_hug_rock) {
            callbacks_.on_hug_rock(hug_peak_g, hug_tilt_deg, hug_gyro_dps);
        }
        if (((!watch_is_on && tick % 15 == 0) || fire_touch || fire_bio_ev || (!watch_is_on && fire_greet)) &&
            callbacks_.on_ui_refresh) {
            callbacks_.on_ui_refresh();
        }

        tick++;
        if (watch_wants_g) {
            // Task 1.1: Watch face / star chart active & lit -> drift-free 50 Hz (20ms) QMI8658 cadence on Core 0!
            if (!was_high_rate) {
                last_wake = xTaskGetTickCount();
                was_high_rate = true;
            }
            xTaskDelayUntil(&last_wake, pdMS_TO_TICKS(20));
        } else {
            was_high_rate = false;
            vTaskDelay(pdMS_TO_TICKS(watch_is_on ? 50 : 30));
        }
    }
    task_handle_ = nullptr;
    vTaskDeleteWithCaps(NULL);
}

void BaizeSensors::InjectSyntheticShake(int duration_ms, float amp_g, float freq_hz) {
    synth_amp_g_ = std::clamp(amp_g, 0.2f, 3.0f);
    synth_freq_hz_ = std::clamp(freq_hz, 1.0f, 12.0f);
    synth_start_ms_ = NowMs();
    synth_until_ms_.store(synth_start_ms_ + std::clamp(duration_ms, 100, 5000));
    ESP_LOGI(TAG, "[IMU-SYNTH] synthetic wrist-shake burst armed: %dms amp=%.2fg freq=%.1fHz",
             duration_ms, synth_amp_g_, synth_freq_hz_);
}

BaizeBiometricsSnapshot BaizeSensors::GetLatestBiometrics() const {
    if (ws_ == nullptr) {
        return BaizeBiometricsSnapshot{};
    }
    std::lock_guard<std::mutex> sl(snap_mutex_);
    return ws_->bio_snap;
}

BaizeBiometricsSnapshot BaizeSensors::GetFreshOrLiveBiometrics(int64_t max_age_ms) const {
    if (ws_ == nullptr) {
        return BaizeBiometricsSnapshot{};
    }
    int64_t now_ms = NowMs();
    std::lock_guard<std::mutex> sl(snap_mutex_);
    if (ws_->bio_snap.valid && ws_->bio_snap.heart_rate_bpm > 0) {
        return ws_->bio_snap;
    }
    if (ws_->last_fresh_bpm > 0 && ws_->last_fresh_ms > 0 &&
        (now_ms - ws_->last_fresh_ms) <= max_age_ms) {
        BaizeBiometricsSnapshot cached = ws_->bio_snap;
        cached.valid = true;
        cached.heart_rate_bpm = ws_->last_fresh_bpm;
        cached.spo2_pct = ws_->last_fresh_spo2;
        cached.timestamp_ms = ws_->last_fresh_ms;
        return cached;
    }
    return ws_->bio_snap;
}

BaizeEnvironmentSnapshot BaizeSensors::GetLatestEnvironment() const {
    if (ws_ == nullptr) {
        return BaizeEnvironmentSnapshot{};
    }
    std::lock_guard<std::mutex> sl(snap_mutex_);
    return ws_->env_snap;
}

int BaizeSensors::FormatTelemetryJson(char* out_buf, size_t out_cap, bool screen_asleep) const {
    if (out_buf == nullptr || out_cap == 0) {
        return 0;
    }
    BaizeEnvironmentSnapshot env = GetLatestEnvironment();
    BaizeBiometricsSnapshot bio = GetLatestBiometrics();

    const char* ltr_name = !env.ltr_present ? "NONE" : (env.is_ltr578 ? "LTR-578ALS-01" : "AP3216C");
    const char* pulse_state = !bio.sensor_present ? "offline"
                              : (!bio.finger_detected ? "idle"
                              : (bio.valid ? "locked" : "measuring"));

    char hr_str[16];
    char spo2_str[16];
    if (bio.finger_detected && bio.valid && bio.heart_rate_bpm > 0) {
        snprintf(hr_str, sizeof(hr_str), "%d", bio.heart_rate_bpm);
    } else {
        snprintf(hr_str, sizeof(hr_str), "null");
    }
    if (bio.finger_detected && bio.valid && bio.spo2_pct > 0) {
        snprintf(spo2_str, sizeof(spo2_str), "%d", bio.spo2_pct);
    } else {
        snprintf(spo2_str, sizeof(spo2_str), "null");
    }

    char temp_raw_s[16], temp_off_s[16], temp_comp_s[16], hum_raw_s[16], hum_comp_s[16];
    if (env.env_valid) {
        snprintf(temp_raw_s, sizeof(temp_raw_s), "%.2f", env.temp_raw_c);
        snprintf(temp_off_s, sizeof(temp_off_s), "%.2f", env.temp_offset_c);
        snprintf(temp_comp_s, sizeof(temp_comp_s), "%.1f", env.temp_comp_c);
        snprintf(hum_raw_s, sizeof(hum_raw_s), "%.1f", env.humidity_raw_rh);
        snprintf(hum_comp_s, sizeof(hum_comp_s), "%.1f", env.humidity_comp_rh);
    } else {
        snprintf(temp_raw_s, sizeof(temp_raw_s), "null");
        snprintf(temp_off_s, sizeof(temp_off_s), "null");
        snprintf(temp_comp_s, sizeof(temp_comp_s), "null");
        snprintf(hum_raw_s, sizeof(hum_raw_s), "null");
        snprintf(hum_comp_s, sizeof(hum_comp_s), "null");
    }

    return snprintf(
        out_buf,
        out_cap,
        "{\"type\":\"baize.telemetry\","
        "\"aht30_present\":%s,\"ltr578_present\":%s,\"ltr_chip\":\"%s\","
        "\"qmi8658_present\":%s,\"max30102_present\":%s,"
        "\"temp_raw_c\":%s,\"temp_offset_c\":%s,\"temp_comp_c\":%s,"
        "\"humidity_raw_rh\":%s,\"humidity_rh\":%s,"
        "\"als_raw\":%lu,\"als_lux\":%.1f,\"ps_raw\":%u,\"ps_baseline\":%u,"
        "\"is_dark\":%s,\"screen_asleep\":%s,"
        "\"hr_present\":%s,\"finger_detected\":%s,\"pulse_state\":\"%s\","
        "\"ir_dc\":%lu,\"red_dc\":%lu,\"heart_rate_bpm\":%s,\"spo2_pct\":%s,"
        "\"acc_x_g\":%.3f,\"acc_y_g\":%.3f,\"acc_z_g\":%.3f,\"acc_norm_g\":%.3f,\"gyro_norm_dps\":%.1f,"
        "\"confidence\":%.2f,\"uptime_sec\":%lu}",
        env.aht30_present ? "true" : "false",
        env.ltr_present ? "true" : "false",
        ltr_name,
        env.qmi8658_present ? "true" : "false",
        bio.sensor_present ? "true" : "false",
        temp_raw_s,
        temp_off_s,
        temp_comp_s,
        hum_raw_s,
        hum_comp_s,
        (unsigned long)env.als_raw,
        env.als_lux,
        (unsigned)env.ps_raw,
        (unsigned)env.ps_baseline,
        env.is_dark_env ? "true" : "false",
        screen_asleep ? "true" : "false",
        bio.finger_detected ? "true" : "false",
        bio.finger_detected ? "true" : "false",
        pulse_state,
        (unsigned long)bio.ir_dc,
        (unsigned long)bio.red_dc,
        hr_str,
        spo2_str,
        env.acc_x_g,
        env.acc_y_g,
        env.acc_z_g,
        env.acc_norm_g,
        env.gyro_norm_dps,
        bio.confidence,
        (unsigned long)env.uptime_sec
    );
}
