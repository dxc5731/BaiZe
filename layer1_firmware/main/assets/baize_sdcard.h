#ifndef BAIZE_SDCARD_H
#define BAIZE_SDCARD_H

#include <driver/gpio.h>
#include <driver/spi_common.h>
#include <sdmmc_cmd.h>

#include <cstdint>
#include <map>
#include <mutex>
#include <string>
#include <vector>

struct BaizeSdSkinTheme {
    std::string skin_id;
    std::string name_cn;
    uint32_t bg_hex = 0x0B131A;
    uint32_t stage_bg_hex = 0x132330;
    uint32_t border_hex = 0x7FC7A6;
    uint32_t primary_hex = 0x7FC7A6;
    uint32_t secondary_hex = 0xF2B441;
    uint32_t fur_hex = 0xECFDF5;
    uint32_t cheek_hex = 0xFB7185;
    bool loaded_from_sd = false;
};

struct BaizeSdSolarTerm {
    std::string code;
    std::string name_cn;
    uint32_t accent_hex = 0x7DD3FC;
    uint32_t badge_bg_hex = 0x102E44;
    std::string phenology_note;
    bool loaded_from_sd = false;
};

struct BaizeSdAuditStats {
    bool mounted = false;
    bool bootstrapped_this_boot = false;
    std::string mount_mode = "uninitialized";
    std::string card_name;
    std::string root_entries_csv;
    uint64_t total_mb = 0;
    uint64_t free_mb = 0;
    uint32_t factory_root_entries = 0;
    uint32_t baize_file_count = 0;
    uint64_t baize_total_bytes = 0;
    int64_t bootstrap_elapsed_ms = 0;
};

struct BaizePsramWavBlob {
    uint8_t* data = nullptr;
    size_t size = 0;
};

struct BaizeAcupointCardMeta {
    std::string code;
    std::string name_cn;
    std::string state_label;
    std::string location_tip;
    std::string body_part_cn;
    uint8_t target_rel_x_pct = 50; // 0..100 schematic marker X%
    uint8_t target_rel_y_pct = 50; // 0..100 schematic marker Y%
    bool loaded_from_sd = false;
};

class BaizeSdCard {
public:
    static BaizeSdCard& GetInstance() {
        static BaizeSdCard instance;
        return instance;
    }

    BaizeSdCard(const BaizeSdCard&) = delete;
    BaizeSdCard& operator=(const BaizeSdCard&) = delete;

    // Mounts 64GB FAT32 TF card on shared SPI2 (CS=GPIO0, MISO=GPIO14, MOSI=GPIO47, SCLK=GPIO21)
    // and auto-bootstraps /sdcard/baize/ without touching any pre-existing factory directories.
    bool InitializeAndBootstrap(spi_host_device_t spi_host, gpio_num_t cs_gpio = GPIO_NUM_0);

    bool IsMounted() const { return stats_.mounted; }
    bool IsLiveVfsMounted() const { return mounted_; }
    BaizeSdAuditStats GetAuditStats() const;
    void LogAuditSummary();

    std::string ResolveSfxWavPath(const char* sfx_key) const;
    std::string ResolveWuyinWavPath(const std::string& track_code) const;
    bool GetCachedPsramWav(const std::string& virtual_path, const uint8_t*& out_data, size_t& out_size) const;

    // Round 7 Task 0 Fix 1: Thread-safe serialized VFS WAV probing & chunked reading under io_mutex_
    // (<=1920B per SPI2 transaction, zero leaked FILE* handles, zero contention with ST7789 LCD DMA)
    bool ProbeVfsWavHeader(const std::string& path,
                           uint16_t& out_num_ch,
                           uint32_t& out_sample_rate,
                           long& out_data_offset,
                           uint32_t& out_data_bytes) const;
    size_t ReadVfsFileChunk(const std::string& path, long offset, void* dst, size_t byte_count) const;

    bool LoadSkinTheme(const std::string& skin_id, BaizeSdSkinTheme& out_theme) const;
    bool LoadSolarTerm(const std::string& solar_term, BaizeSdSolarTerm& out_term) const;
    bool LoadAcupointCardMeta(const std::string& code, BaizeAcupointCardMeta& out_meta) const;
    bool SaveFortuneTodayCache(const std::string& json_text);

    // UI Remake: Optional custom LVGL9 RGB565A8 92x92 sprite frame override loader from /sdcard/baize/skins/
    bool LoadCustomPixelSpriteFrame(const std::string& skin_id,
                                    const char* pose_code,
                                    int frame_idx,
                                    uint8_t* dst_raw_rgb565a8,
                                    size_t expected_raw_bytes) const;

    // Lookup current solar term code ("lichun".."dahan") from system clock (defaults to "daxue" in mid-Dec)
    static std::string ResolveCurrentSolarTermCode();

private:
    BaizeSdCard() = default;
    ~BaizeSdCard() = default;

    bool EnsureDir(const char* path);
    bool FileExistsNonEmpty(const char* path, size_t min_bytes = 16) const;
    bool WriteTextFile(const char* path, const std::string& content);
    bool WriteCompactSpriteBin(const char* path, uint16_t primary_rgb565, uint16_t secondary_rgb565, uint8_t pattern_seed);
    bool SynthesizeAndWriteSfxWav(const char* path, const char* kind, int16_t* psram_scratch, size_t max_samples);
    bool SynthesizeAndWriteWuyinWav(const char* path, const char* mode_code, int16_t* psram_scratch, size_t chunk_samples);
    bool SynthesizePsramWuyinFallbackLocked(const char* virtual_path, const char* mode_code);
    bool BootstrapBaizeTree();
    void ScanAuditMetricsLocked();
    void CacheFileToPsramLocked(const char* path);
    void EnsureWakeChimePsramAndSdLocked();
    void SyncBuiltInPixelSpritesToSdLocked();
    void BuildDegradedPsramSfxFallbackLocked();

    mutable std::mutex io_mutex_;
    sdmmc_card_t* card_ = nullptr;
    bool mounted_ = false;
    bool init_attempted_ = false;
    BaizeSdAuditStats stats_;
    mutable std::map<std::string, BaizePsramWavBlob> psram_wav_cache_;
    mutable std::string active_degraded_wuyin_vpath_;
};

#endif // BAIZE_SDCARD_H
