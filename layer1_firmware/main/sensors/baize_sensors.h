#ifndef BAIZE_SENSORS_H
#define BAIZE_SENSORS_H

#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <driver/i2c_master.h>

#include <atomic>
#include <cstdint>
#include <functional>
#include <mutex>

// Biometric snapshot exposed for dialogue telemetry & Round 7 "4-7-8 同频呼吸" pre/post HR delta
struct BaizeBiometricsSnapshot {
    bool sensor_present = false;   // MAX30102 (0x57) online & PART_ID == 0x15
    bool finger_detected = false;  // IR_DC above finger contact threshold
    bool valid = false;            // Confidence gate passed (>=3 stable IBIs)
    int heart_rate_bpm = 0;        // 45..180 when valid, 0 otherwise
    int spo2_pct = 0;              // 85..100 when valid, 0 otherwise
    float confidence = 0.0f;       // 0.0..1.0 pulse regularity confidence
    uint32_t ir_dc = 0;            // Latest raw/DC IR count (noise floor audit when off-finger)
    uint32_t red_dc = 0;           // Latest raw/DC Red count
    int64_t timestamp_ms = 0;
};

struct BaizeEnvironmentSnapshot {
    bool aht30_present = false;    // AHT30 (0x38 on Bus 2)
    bool ltr_present = false;      // LTR-578ALS-01 (0x53) or AP3216C (0x1E)
    bool is_ltr578 = true;         // true=LTR-578ALS-01 (0x53), false=AP3216C (0x1E)
    bool qmi8658_present = false;  // QMI8658 (0x6A on Bus 2)
    bool env_valid = false;
    float temp_raw_c = 0.0f;
    float temp_offset_c = 0.0f;
    float temp_comp_c = 0.0f;
    float humidity_raw_rh = 0.0f;
    float humidity_comp_rh = 0.0f;
    uint32_t als_raw = 0;
    float als_lux = 0.0f;
    uint16_t ps_raw = 0;
    uint16_t ps_baseline = 0;
    bool is_dark_env = false;
    // Round 6: Real-time QMI8658 6-axis IMU gravity & angular rate telemetry
    float acc_x_g = 0.0f;
    float acc_y_g = 0.0f;
    float acc_z_g = 1.0f;
    float acc_norm_g = 1.0f;
    float gyro_norm_dps = 0.0f;
    float tilt_delta_deg = 0.0f;
    uint32_t uptime_sec = 0;
};

struct BaizeSensorsCallbacks {
    // Fired on PS hand approach ("未触先迎") when cooldown/sleep wake allows
    std::function<void(uint16_t ps_raw, uint16_t ps_baseline, float als_lux, bool is_dark)> on_proximity_greet;
    // Fired when finger first touches MAX30102 (keeps screen awake)
    std::function<void()> on_finger_touch;
    // Fired immediately when pulse transitions to locked valid reading OR finger is released after valid reading
    std::function<void(bool finger_on, bool just_locked)> on_biometrics_event;
    // Fired ~every 450ms when UI sensor bar should refresh
    std::function<void()> on_ui_refresh;
    // Round 6: QMI8658 6-axis IMU reader (under Bus2 mutex) + gesture guard + motion callbacks
    std::function<bool(float& ax, float& ay, float& az, float& gx, float& gy, float& gz)> read_imu_raw;
    // Task 1.1: Fast 50Hz 6-byte accel-only lock-free publisher when watch dial / star chart wants gravity
    std::function<bool()> wants_watch_gravity;
    std::function<bool()> is_watch_active;
    std::function<bool(float& ax, float& ay, float& az)> read_watch_accel;
    std::function<bool()> can_trigger_imu_gesture;
    std::function<void(float peak_g, float tilt_deg, float mean_gyro_dps)> on_hug_rock;
    std::function<void(float peak_g, int reversals)> on_shake_fortune;
};

class BaizeSensors {
public:
    // Tunable bare-board self-heating steady-state offset & thermal time constant (overridable via NVS "baize")
    static constexpr float kDefaultTempDeltaMaxC = 2.0f;
    static constexpr float kDefaultTempTauSec = 180.0f;

    BaizeSensors();
    ~BaizeSensors();

    bool Initialize(i2c_master_bus_handle_t bus2_handle,
                    std::recursive_mutex* bus2_mutex,
                    bool qmi8658_online,
                    BaizeSensorsCallbacks callbacks);

    BaizeBiometricsSnapshot GetLatestBiometrics() const;
    // Round 7 Task 1.1: Returns live MAX30102 pulse OR cached valid reading within 45s freshness window
    BaizeBiometricsSnapshot GetFreshOrLiveBiometrics(int64_t max_age_ms = 45000) const;
    BaizeEnvironmentSnapshot GetLatestEnvironment() const;
    bool IsDarkEnvironment() const { return is_dark_atomic_.load(); }
    bool IsFingerDetected() const { return finger_atomic_.load(); }
    void NotifyScreenSleepState(bool screen_asleep) { screen_asleep_atomic_.store(screen_asleep); }

    // Format compact JSON string for L1 -> L2 "baize.telemetry"
    int FormatTelemetryJson(char* out_buf, size_t out_cap, bool screen_asleep) const;

    // Demo Round "腕上星晷": 33.3Hz drift-free IMU cadence while the gravity watch face is shown,
    // lightweight latest raw accelerometer sample (g, chip axes) & synthetic wrist-shake HIL injection
    void SetWatchHighRateImu(bool enable) { watch_high_rate_.store(enable); }
    bool GetLatestAccel(float& ax, float& ay, float& az, uint32_t& seq) const {
        std::lock_guard<std::mutex> sl(accel_mutex_);
        ax = last_ax_;
        ay = last_ay_;
        az = last_az_;
        seq = accel_seq_;
        return accel_seq_ > 0;
    }
    void InjectSyntheticShake(int duration_ms, float amp_g, float freq_hz);
    void ApplySyntheticImuOverlay(float& ax, float& ay, float& az, float& gx, float& gy, float& gz);
    uint32_t GetImuSampleCount() const { return accel_seq_; }

private:
    struct PsramWorkspace; // 100% allocated in 8MB Octal PSRAM (zero internal DMA SRAM consumption!)

    i2c_master_bus_handle_t bus2_ = nullptr;
    std::recursive_mutex* bus2_mutex_ = nullptr;
    TaskHandle_t task_handle_ = nullptr;
    PsramWorkspace* ws_ = nullptr;
    mutable std::mutex snap_mutex_;
    BaizeSensorsCallbacks callbacks_;

    std::atomic<bool> running_{false};
    std::atomic<bool> is_dark_atomic_{false};
    std::atomic<bool> finger_atomic_{false};
    std::atomic<bool> screen_asleep_atomic_{false};

    // Demo Round: watch-mode IMU cadence + latest sample + synthetic shake injection
    std::atomic<bool> watch_high_rate_{false};
    mutable std::mutex accel_mutex_;
    float last_ax_ = 0.0f;
    float last_ay_ = 0.0f;
    float last_az_ = 1.0f;
    uint32_t accel_seq_ = 0;
    std::atomic<int64_t> synth_until_ms_{0};
    int64_t synth_start_ms_ = 0;
    float synth_amp_g_ = 0.0f;
    float synth_freq_hz_ = 0.0f;

    bool InitAht30Locked();
    bool TriggerAht30Locked();
    bool ReadAht30ResultLocked();

    bool InitLightProximityLocked();
    bool PollLightProximityLocked(int64_t now_ms, bool& fire_greet,
                                  uint16_t& greet_ps, uint16_t& greet_base,
                                  float& greet_lux, bool& greet_dark);

    bool ProbeAndInitMax30102Locked(bool log_missing_hint);
    bool SetMax30102LedCurrentLocked(uint8_t pa_val);
    bool PollMax30102FifoLocked(int64_t now_ms, bool& fire_touch,
                                bool& fire_bio_ev, bool& bio_finger_on, bool& bio_just_locked);
    void ProcessMax30102Sample(uint32_t red_raw, uint32_t ir_raw, int64_t sample_ms,
                               bool& fire_touch, bool& fire_bio_ev,
                               bool& bio_finger_on, bool& bio_just_locked);
    void ResetPulseDspState(bool keep_dc_floor);
    void PollImuAndClassifyMotion(int64_t now_ms, bool allow_gestures,
                                  bool& fire_shake, float& shake_peak_g, int& shake_reversals,
                                  bool& fire_hug, float& hug_peak_g, float& hug_tilt_deg, float& hug_gyro_dps);

    void SensorTaskLoop();
};

#endif // BAIZE_SENSORS_H
