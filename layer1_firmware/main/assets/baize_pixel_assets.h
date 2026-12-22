#ifndef BAIZE_PIXEL_ASSETS_H
#define BAIZE_PIXEL_ASSETS_H

#include <cstddef>
#include <cstdint>

namespace BaizePixelAssets {

static constexpr int kSpriteGridW = 92;
static constexpr int kSpriteGridH = 92;
static constexpr int kSpriteDispW = 184;
static constexpr int kSpriteDispH = 184;
static constexpr size_t kSpriteRawFrameBytes = 25392; // 92*92*2 (RGB565) + 92*92 (A8)
static constexpr size_t kMouthPatchW = 16;
static constexpr size_t kMouthPatchH = 12;
static constexpr size_t kMouthPatchRawBytes = 16 * 12 * 3;

enum PoseId : uint8_t {
    kPoseCalm = 0,
    kPoseListening = 1,
    kPoseThinking = 2,
    kPoseSpeaking = 3,
    kPoseHappy = 4,
    kPoseEmpathetic = 5,
    kPoseSad = 6,
    kPoseProud = 7,
    kPosePurr = 8,
    kPoseSleepy = 9,
    kPoseCount = 10
};

struct RleSlice {
    uint32_t offset;
    uint32_t length;
};

struct PoseCatalogEntry {
    PoseId id;
    const char* code;
    uint8_t frame_count;
    uint8_t first_global_frame;
    bool has_mouth_patch;
    uint8_t mouth_x;
    uint8_t mouth_y;
    RleSlice mouth_mid_rle;
    RleSlice mouth_open_rle;
};

struct HudIconEntry {
    const char* name;
    uint8_t w;
    uint8_t h;
    RleSlice rle;
};

static constexpr size_t kTotalSpriteFrames = 31;
static constexpr size_t kTotalHudIcons = 10;

const PoseCatalogEntry& GetPoseEntry(PoseId id);
PoseId ParsePoseCode(const char* expr_code);
const RleSlice& GetGlobalFrameRle(size_t global_frame_idx);
const HudIconEntry* FindHudIcon(const char* name);

bool UnpackRleToBuffer(const RleSlice& slice, uint8_t* dst, size_t expected_bytes);

const uint8_t* GetWakeChimeWavData(size_t& out_size);

} // namespace BaizePixelAssets

#endif // BAIZE_PIXEL_ASSETS_H
