#include "baize_watch_mode.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace baize_watch {
namespace {
extern const uint8_t glyph_start[] asm("_binary_baize_watch_glyphs_bin_start");

inline uint16_t Color565(uint32_t rgb) {
    return static_cast<uint16_t>(((rgb >> 8) & 0xf800u) | ((rgb >> 5) & 0x07e0u) | ((rgb >> 3) & 0x001fu));
}

inline __attribute__((always_inline)) uint16_t Blend565Inline(uint16_t bg, uint16_t fg, unsigned alpha255) {
    return BlendRgb565Fast(bg, fg, alpha255);
}

// 4x4 Bayer threshold in [-15..+15] scaled for Q5/Q6 fixed-point dithering
constexpr int8_t kBayer4x4[4][4] = {
    {-15,   1, -11,   5},
    {  9,  -7,  13,  -3},
    { -9,   7, -13,   3},
    { 15,  -1,  11,  -5},
};

uint32_t NextCodepoint(std::string_view text, size_t& pos) {
    const uint8_t first = text[pos++];
    if (first < 0x80) return first;
    int count = first >= 0xf0 ? 3 : first >= 0xe0 ? 2 : first >= 0xc2 ? 1 : 0;
    if (!count || first > 0xf4 || pos + count > text.size()) return 0xfffd;
    const auto min_cp = count == 3 ? 0x10000 : count == 2 ? 0x800 : 0x80;
    uint32_t codepoint = first & (0x7f >> (count + 1));
    for (int i = 0; i < count; ++i) {
        const uint8_t next = text[pos];
        if ((next & 0xc0) != 0x80) return 0xfffd;
        codepoint = (codepoint << 6) | (next & 0x3f);
        ++pos;
    }
    if (codepoint < static_cast<unsigned>(min_cp) || codepoint > 0x10ffff ||
        (codepoint >= 0xd800 && codepoint <= 0xdfff)) return 0xfffd;
    return codepoint;
}

struct Glyph {
    const uint8_t* data = nullptr;
    int width = 0, height = 0, advance = 0, dx = 0, dy = 0;
    bool rle = false;
};

Glyph FindGlyph(uint32_t codepoint, FontId id) {
    const auto& font = kWatchFonts[static_cast<unsigned>(id)];
    unsigned first = 0, last = font.count;
    while (first < last) {
        const unsigned mid = first + (last - first) / 2;
        const auto* index = glyph_start + font.offset + mid * 6;
        const unsigned key = index[0] | (unsigned(index[1]) << 8);
        if (key == codepoint) {
            const unsigned offset = index[3] | (unsigned(index[4]) << 8) | (unsigned(index[5]) << 16);
            const auto* glyph = glyph_start + offset;
            return {glyph + 4, glyph[0] & 127, glyph[1], index[2], int8_t(glyph[2]),
                    int8_t(glyph[3]) + (font.ascent - font.descent) / 2, bool(glyph[0] & 128)};
        }
        if (key < codepoint) first = mid + 1;
        else last = mid;
    }
    if (id != FontId::Body) return FindGlyph(codepoint, FontId::Body);
    return {};
}

Glyph FindIvGlyph(uint32_t codepoint, IvFontId id) {
    const auto& font = kIvFonts[static_cast<unsigned>(id)];
    unsigned first = 0, last = font.count;
    while (first < last) {
        const unsigned mid = first + (last - first) / 2;
        const auto* index = glyph_start + font.offset + mid * 6;
        const unsigned key = index[0] | (unsigned(index[1]) << 8);
        if (key == codepoint) {
            const unsigned offset = index[3] | (unsigned(index[4]) << 8) | (unsigned(index[5]) << 16);
            const auto* glyph = glyph_start + offset;
            return {glyph + 4, glyph[0] & 127, glyph[1], index[2], int8_t(glyph[2]),
                    int8_t(glyph[3]) + (font.ascent - font.descent) / 2, bool(glyph[0] & 128)};
        }
        if (key < codepoint) first = mid + 1;
        else last = mid;
    }
    switch (id) {
        case IvFontId::Title19:
        case IvFontId::Vitals17:
            return FindGlyph(codepoint, FontId::Title);
        case IvFontId::Body14:
            return FindGlyph(codepoint, FontId::Label);
        case IvFontId::Semi13:
        case IvFontId::Status12:
            return FindGlyph(codepoint, FontId::Small);
        case IvFontId::Bpm31:
        case IvFontId::Hero46:
            return FindGlyph(codepoint, FontId::Time);
    }
    return FindGlyph(codepoint, FontId::Body);
}
}  // namespace

const CircleRowSpan* GetCircleRowLut() {
    static const auto table = []() {
        std::array<CircleRowSpan, kHeight> lut{};
        for (int y = 0; y < kHeight; ++y) {
            const float dy = y + 0.5f - kCenter.y;
            const float sq = kRadius * kRadius - dy * dy;
            if (sq > 0.0f) {
                const float half = std::sqrt(sq);
                const int left = static_cast<int>(std::ceil(kCenter.x - 0.5f - half));
                const int right = kWidth - 1 - left;
                lut[y].x0 = static_cast<int16_t>(left);
                lut[y].x1 = static_cast<int16_t>(right);
                const float cov = std::clamp(half - (kCenter.x - 0.5f - left) + 0.5f, 0.2f, 1.0f);
                lut[y].edge_a = static_cast<uint8_t>(std::lround(cov * 255.0f));
            } else {
                lut[y].x0 = 160;
                lut[y].x1 = 159;
                lut[y].edge_a = 0;
            }
        }
        return lut;
    }();
    return table.data();
}

inline void Painter::Pixel(int x, int y, uint16_t rgb, unsigned alpha) {
    if (x < clip_x0_ || x >= clip_x1_ || y < clip_y0_ || y >= clip_y1_ || alpha == 0) return;
    const size_t idx = static_cast<size_t>(y) * buf_w_ + x;
    auto& dst = pixels_[idx];
    if (alpha_plane_) {
        uint8_t& da = alpha_plane_[idx];
        if (alpha >= 254 || da == 0) {
            dst = (da == 0 || alpha >= 254) ? rgb : Blend565Inline(dst, rgb, alpha);
            da = alpha >= 254 ? 255 : static_cast<uint8_t>(alpha);
        } else {
            dst = Blend565Inline(dst, rgb, alpha);
            const unsigned out_a = alpha + ((da * (255u - alpha)) >> 8);
            da = static_cast<uint8_t>(out_a > 255u ? 255u : out_a);
        }
        return;
    }
    dst = Blend565Inline(dst, rgb, alpha);
}

void Painter::Clear() {
    std::memset(pixels_, 0, static_cast<size_t>(buf_w_) * buf_h_ * sizeof(uint16_t));
    if (alpha_plane_) {
        std::memset(alpha_plane_, 0, static_cast<size_t>(buf_w_) * buf_h_);
    }
}

void Painter::FillCircle(uint32_t color) {
    if (buf_w_ != kWidth || buf_h_ != kHeight) {
        Clear();
        return;
    }
    const uint16_t rgb = Color565(color);
    const auto* lut = GetCircleRowLut();
    for (int y = 0; y < kHeight; ++y) {
        const auto span = lut[y];
        uint16_t* row = pixels_ + y * kWidth;
        if (span.x0 > span.x1) {
            std::memset(row, 0, kWidth * sizeof(uint16_t));
        } else {
            if (span.x0 > 0) std::memset(row, 0, static_cast<size_t>(span.x0) * sizeof(uint16_t));
            std::fill(row + span.x0, row + span.x1 + 1, rgb);
            if (span.x1 + 1 < kWidth) {
                std::memset(row + span.x1 + 1, 0, static_cast<size_t>(kWidth - 1 - span.x1) * sizeof(uint16_t));
            }
        }
    }
}

void Painter::CopyFrame(const uint16_t* pixels) {
    std::memcpy(pixels_, pixels, static_cast<size_t>(buf_w_) * buf_h_ * sizeof(uint16_t));
}

void Painter::Background(AssetId id) {
    const auto& asset = assets_[static_cast<size_t>(id)];
    const int left = (buf_w_ - asset.width) / 2, top = (buf_h_ - asset.height) / 2;
    const auto* lut = (buf_w_ == kWidth && buf_h_ == kHeight) ? GetCircleRowLut() : nullptr;
    if (lut && asset.width == kDialSize && asset.height == kDialSize) {
        for (int y = 0; y < kDialTop; ++y) {
            std::memset(pixels_ + y * kWidth, 0, kWidth * sizeof(uint16_t));
        }
        for (int ay = 0; ay < asset.height; ++ay) {
            const int y = ay + top;
            const auto span = lut[y];
            uint16_t* dst_row = pixels_ + y * kWidth;
            if (span.x0 > 0) std::memset(dst_row, 0, static_cast<size_t>(span.x0) * sizeof(uint16_t));
            if (span.x0 <= span.x1) {
                const uint8_t* src_row = asset.rgb + (ay * asset.width + (span.x0 - left)) * 2;
                std::memcpy(dst_row + span.x0, src_row, static_cast<size_t>(span.x1 - span.x0 + 1) * sizeof(uint16_t));
            }
            if (span.x1 + 1 < kWidth) {
                std::memset(dst_row + span.x1 + 1, 0, static_cast<size_t>(kWidth - 1 - span.x1) * sizeof(uint16_t));
            }
        }
        for (int y = top + asset.height; y < kHeight; ++y) {
            std::memset(pixels_ + y * kWidth, 0, kWidth * sizeof(uint16_t));
        }
        return;
    }
    if (lut && asset.width < kDialSize && asset.height < kDialSize && asset.width > 0 && asset.height > 0) {
        const auto* src_rgb = reinterpret_cast<const uint16_t*>(asset.rgb);
        const int sw = asset.width, sh = asset.height;
        const int32_t step_x_q8 = (sw << 8) / kDialSize;
        const int32_t step_y_q8 = (sh << 8) / kDialSize;
        for (int y = 0; y < kDialTop; ++y) {
            std::memset(pixels_ + y * kWidth, 0, kWidth * sizeof(uint16_t));
        }
        for (int ay = 0; ay < kDialSize; ++ay) {
            const int y = ay + kDialTop;
            const auto span = lut[y];
            uint16_t* dst_row = pixels_ + y * kWidth;
            if (span.x0 > 0) std::memset(dst_row, 0, static_cast<size_t>(span.x0) * sizeof(uint16_t));
            if (span.x0 <= span.x1) {
                const int32_t vy_q8 = std::max<int32_t>(0, ay * step_y_q8 + (step_y_q8 >> 1) - 128);
                const int iy0 = std::min(sh - 1, static_cast<int>(vy_q8 >> 8));
                const int iy1 = std::min(sh - 1, iy0 + 1);
                const uint32_t fy = (vy_q8 >> 2) & 63u;
                const uint32_t ify = 64u - fy;
                const uint16_t* r0 = src_rgb + iy0 * sw;
                const uint16_t* r1 = src_rgb + iy1 * sw;
                const int8_t* brow = kBayer4x4[y & 3];
                for (int x = span.x0; x <= span.x1; ++x) {
                    const int ax = x - kDialLeft;
                    const int32_t vx_q8 = std::max<int32_t>(0, ax * step_x_q8 + (step_x_q8 >> 1) - 128);
                    const int ix0 = std::min(sw - 1, static_cast<int>(vx_q8 >> 8));
                    const int ix1 = std::min(sw - 1, ix0 + 1);
                    const uint32_t fx = (vx_q8 >> 2) & 63u;
                    const uint32_t ifx = 64u - fx;
                    const uint32_t w00 = ifx * ify, w10 = fx * ify, w01 = ifx * fy, w11 = fx * fy;
                    const uint16_t c00 = r0[ix0], c10 = r0[ix1], c01 = r1[ix0], c11 = r1[ix1];
                    const int32_t dither = 2048 + static_cast<int32_t>(brow[x & 3]) * 128;
                    const int32_t cr = std::clamp<int32_t>(static_cast<int32_t>((c00 >> 11) * w00 + (c10 >> 11) * w10 + (c01 >> 11) * w01 + (c11 >> 11) * w11) + dither, 0, 31 << 12) >> 12;
                    const int32_t cg = std::clamp<int32_t>(static_cast<int32_t>(((c00 >> 5) & 63u) * w00 + ((c10 >> 5) & 63u) * w10 + ((c01 >> 5) & 63u) * w01 + ((c11 >> 5) & 63u) * w11) + dither, 0, 63 << 12) >> 12;
                    const int32_t cb = std::clamp<int32_t>(static_cast<int32_t>((c00 & 31u) * w00 + (c10 & 31u) * w10 + (c01 & 31u) * w01 + (c11 & 31u) * w11) + dither, 0, 31 << 12) >> 12;
                    dst_row[x] = static_cast<uint16_t>((cr << 11) | (cg << 5) | cb);
                }
            }
            if (span.x1 + 1 < kWidth) {
                std::memset(dst_row + span.x1 + 1, 0, static_cast<size_t>(kWidth - 1 - span.x1) * sizeof(uint16_t));
            }
        }
        for (int y = kDialTop + kDialSize; y < kHeight; ++y) {
            std::memset(pixels_ + y * kWidth, 0, kWidth * sizeof(uint16_t));
        }
        return;
    }
    Clear();
    for (int y = 0; y < asset.height; ++y) {
        std::memcpy(pixels_ + (y + top) * buf_w_ + left, asset.rgb + y * asset.width * 2, asset.width * 2);
    }
}

void Painter::BlitRawSprite(const uint16_t* rgb, const uint8_t* alpha, int sw, int sh,
                            Point pt, float scale, float opacity) {
    if (!rgb || sw <= 0 || sh <= 0 || scale <= 0.0f || opacity <= 0.0f) return;
    const uint32_t opa256 = static_cast<uint32_t>(std::clamp<int>(std::lround(opacity * 256.0f), 0, 256));
    if (opa256 == 0) return;

    if (std::abs(scale - 1.0f) < 0.002f) {
        const int left = static_cast<int>(std::lround(pt.x)) - sw / 2;
        const int top  = static_cast<int>(std::lround(pt.y)) - sh / 2;
        const int x0 = std::max(clip_x0_, left);
        const int x1 = std::min(clip_x1_, left + sw);
        const int y0 = std::max(clip_y0_, top);
        const int y1 = std::min(clip_y1_, top + sh);
        if (x0 >= x1 || y0 >= y1) return;

        const int span_w = x1 - x0;
        const int sx_base = x0 - left;
        if (!alpha_plane_) {
            if (!alpha && opa256 >= 255) {
                for (int y = y0; y < y1; ++y) {
                    std::memcpy(pixels_ + y * buf_w_ + x0,
                                rgb + (y - top) * sw + sx_base,
                                static_cast<size_t>(span_w) * sizeof(uint16_t));
                }
                return;
            }
            if (alpha && opa256 >= 255) {
                for (int y = y0; y < y1; ++y) {
                    const int srow = (y - top) * sw + sx_base;
                    const uint16_t* s_rgb = rgb + srow;
                    const uint8_t* s_a = alpha + srow;
                    uint16_t* d_rgb = pixels_ + y * buf_w_ + x0;
                    for (int i = 0; i < span_w; ++i) {
                        const uint8_t a = s_a[i];
                        if (a == 0) continue;
                        d_rgb[i] = (a >= 254) ? s_rgb[i] : Blend565Inline(d_rgb[i], s_rgb[i], a);
                    }
                }
                return;
            }
            const uint32_t const_a64 = (((255u * opa256) >> 8) + 2u) >> 2;
            const uint32_t const_inv64 = 64u - const_a64;
            for (int y = y0; y < y1; ++y) {
                const int srow = (y - top) * sw + sx_base;
                const uint16_t* s_rgb = rgb + srow;
                const uint8_t* s_a = alpha ? (alpha + srow) : nullptr;
                uint16_t* d_rgb = pixels_ + y * buf_w_ + x0;
                if (!s_a) {
                    for (int i = 0; i < span_w; ++i) {
                        const uint16_t fg = s_rgb[i], bg = d_rgb[i];
                        const uint32_t rb = ((((fg & 0xF81Fu) * const_a64) + ((bg & 0xF81Fu) * const_inv64) + 0x00010020u) >> 6) & 0xF81Fu;
                        const uint32_t g  = ((((fg & 0x07E0u) * const_a64) + ((bg & 0x07E0u) * const_inv64) + 0x00000400u) >> 6) & 0x07E0u;
                        d_rgb[i] = static_cast<uint16_t>(rb | g);
                    }
                } else {
                    for (int i = 0; i < span_w; ++i) {
                        const uint8_t sa = s_a[i];
                        if (sa == 0) continue;
                        if (sa >= 254) {
                            const uint16_t fg = s_rgb[i], bg = d_rgb[i];
                            const uint32_t rb = ((((fg & 0xF81Fu) * const_a64) + ((bg & 0xF81Fu) * const_inv64) + 0x00010020u) >> 6) & 0xF81Fu;
                            const uint32_t g  = ((((fg & 0x07E0u) * const_a64) + ((bg & 0x07E0u) * const_inv64) + 0x00000400u) >> 6) & 0x07E0u;
                            d_rgb[i] = static_cast<uint16_t>(rb | g);
                        } else {
                            const uint32_t a = (uint32_t(sa) * opa256) >> 8;
                            if (a) d_rgb[i] = Blend565Inline(d_rgb[i], s_rgb[i], a);
                        }
                    }
                }
            }
            return;
        }
        for (int y = y0; y < y1; ++y) {
            const int srow = (y - top) * sw + sx_base;
            const uint16_t* s_rgb = rgb + srow;
            const uint8_t* s_a = alpha ? (alpha + srow) : nullptr;
            for (int i = 0; i < span_w; ++i) {
                const uint32_t a = ((s_a ? uint32_t(s_a[i]) : 255u) * opa256) >> 8;
                if (a) Pixel(x0 + i, y, s_rgb[i], a);
            }
        }
        return;
    }

    const int w = static_cast<int>(std::lround(sw * scale));
    const int h = static_cast<int>(std::lround(sh * scale));
    if (w <= 0 || h <= 0) return;
    const int left = static_cast<int>(std::lround(pt.x)) - w / 2;
    const int top  = static_cast<int>(std::lround(pt.y)) - h / 2;
    const int x0 = std::max(clip_x0_, left);
    const int x1 = std::min(clip_x1_, left + w);
    const int y0 = std::max(clip_y0_, top);
    const int y1 = std::min(clip_y1_, top + h);
    if (x0 >= x1 || y0 >= y1) return;

    const uint32_t step_fp = static_cast<uint32_t>(65536.0f / scale);
    const int span_w = x1 - x0;
    const uint32_t sx_start_fp = static_cast<uint32_t>(x0 - left) * step_fp;

    if (!alpha_plane_) {
        const uint32_t const_a64 = (((255u * opa256) >> 8) + 2u) >> 2;
        const uint32_t const_inv64 = 64u - const_a64;
        for (int y = y0; y < y1; ++y) {
            const int sy = std::min(sh - 1, static_cast<int>((static_cast<uint32_t>(y - top) * step_fp) >> 16));
            const uint16_t* s_rgb = rgb + sy * sw;
            const uint8_t* s_a = alpha ? (alpha + sy * sw) : nullptr;
            uint16_t* d_rgb = pixels_ + y * buf_w_ + x0;
            uint32_t sxfp = sx_start_fp;
            if (opa256 >= 255) {
                for (int i = 0; i < span_w; ++i, sxfp += step_fp) {
                    const int sx = std::min(sw - 1, static_cast<int>(sxfp >> 16));
                    const uint8_t sa = s_a ? s_a[sx] : 255u;
                    if (sa == 0) continue;
                    d_rgb[i] = (sa >= 254) ? s_rgb[sx] : Blend565Inline(d_rgb[i], s_rgb[sx], sa);
                }
            } else {
                for (int i = 0; i < span_w; ++i, sxfp += step_fp) {
                    const int sx = std::min(sw - 1, static_cast<int>(sxfp >> 16));
                    const uint8_t sa = s_a ? s_a[sx] : 255u;
                    if (sa == 0) continue;
                    if (sa >= 254) {
                        const uint16_t fg = s_rgb[sx], bg = d_rgb[i];
                        const uint32_t rb = ((((fg & 0xF81Fu) * const_a64) + ((bg & 0xF81Fu) * const_inv64) + 0x00010020u) >> 6) & 0xF81Fu;
                        const uint32_t g  = ((((fg & 0x07E0u) * const_a64) + ((bg & 0x07E0u) * const_inv64) + 0x00000400u) >> 6) & 0x07E0u;
                        d_rgb[i] = static_cast<uint16_t>(rb | g);
                    } else {
                        const uint32_t a = (uint32_t(sa) * opa256) >> 8;
                        if (a) d_rgb[i] = Blend565Inline(d_rgb[i], s_rgb[sx], a);
                    }
                }
            }
        }
        return;
    }

    for (int y = y0; y < y1; ++y) {
        const int sy = std::min(sh - 1, static_cast<int>((static_cast<uint32_t>(y - top) * step_fp) >> 16));
        const uint16_t* s_rgb = rgb + sy * sw;
        const uint8_t* s_a = alpha ? (alpha + sy * sw) : nullptr;
        uint32_t sxfp = sx_start_fp;
        for (int i = 0; i < span_w; ++i, sxfp += step_fp) {
            const int sx = std::min(sw - 1, static_cast<int>(sxfp >> 16));
            const uint32_t a = ((s_a ? uint32_t(s_a[sx]) : 255u) * opa256) >> 8;
            if (a) Pixel(x0 + i, y, s_rgb[sx], a);
        }
    }
}

void Painter::StampBilinear(AssetId id, Point pt, float scale, float opacity) {
    const auto& art = assets_[static_cast<size_t>(id)];
    const auto* rgb = reinterpret_cast<const uint16_t*>(art.rgb);
    if (!rgb || !art.alpha || scale <= 0.0f || opacity <= 0.0f) return;

    const int sw = art.width, sh = art.height;
    const int w = static_cast<int>(std::lround(sw * scale));
    const int h = static_cast<int>(std::lround(sh * scale));
    if (w <= 0 || h <= 0) return;

    const int left = static_cast<int>(std::lround(pt.x)) - w / 2;
    const int top  = static_cast<int>(std::lround(pt.y)) - h / 2;
    const int x0 = std::max(clip_x0_, left);
    const int x1 = std::min(clip_x1_, left + w);
    const int y0 = std::max(clip_y0_, top);
    const int y1 = std::min(clip_y1_, top + h);
    if (x0 >= x1 || y0 >= y1) return;

    const uint32_t opa256 = static_cast<uint32_t>(std::clamp<int>(std::lround(opacity * 256.0f), 0, 256));
    const int32_t step_q8 = static_cast<int32_t>(std::lround(256.0f / scale));

    for (int y = y0; y < y1; ++y) {
        const int32_t vy_q8 = std::max<int32_t>(0, (y - top) * step_q8 + (step_q8 >> 1) - 128);
        const int iy0 = std::min(sh - 1, static_cast<int>(vy_q8 >> 8));
        const int iy1 = std::min(sh - 1, iy0 + 1);
        const uint32_t fy = (vy_q8 >> 2) & 63u; // 0..63
        const uint32_t ify = 64u - fy;

        const uint16_t* r0 = rgb + iy0 * sw;
        const uint16_t* r1 = rgb + iy1 * sw;
        const uint8_t*  a0 = art.alpha + iy0 * sw;
        const uint8_t*  a1 = art.alpha + iy1 * sw;
        uint16_t* dst = pixels_ + y * buf_w_;

        for (int x = x0; x < x1; ++x) {
            const int32_t vx_q8 = std::max<int32_t>(0, (x - left) * step_q8 + (step_q8 >> 1) - 128);
            const int ix0 = std::min(sw - 1, static_cast<int>(vx_q8 >> 8));
            const int ix1 = std::min(sw - 1, ix0 + 1);

            // Fast skip when all 4 quad samples are completely transparent (interior of wake_rim!)
            const uint32_t a00 = a0[ix0], a10 = a0[ix1], a01 = a1[ix0], a11 = a1[ix1];
            if ((a00 | a10 | a01 | a11) == 0) continue;

            const uint32_t fx = (vx_q8 >> 2) & 63u;
            const uint32_t ifx = 64u - fx;
            const uint32_t w00 = ifx * ify, w10 = fx * ify, w01 = ifx * fy, w11 = fx * fy; // sum = 4096

            const uint32_t a_bi = (a00 * w00 + a10 * w10 + a01 * w01 + a11 * w11 + 2048u) >> 12;
            const uint32_t out_a = (a_bi * opa256) >> 8;
            if (out_a == 0) continue;

            const uint16_t c00 = r0[ix0], c10 = r0[ix1], c01 = r1[ix0], c11 = r1[ix1];
            const int32_t dither = 2048 + static_cast<int32_t>(kBayer4x4[y & 3][x & 3]) * 128;
            const uint32_t cr = static_cast<uint32_t>(std::clamp<int32_t>(static_cast<int32_t>((c00 >> 11) * w00 + (c10 >> 11) * w10 + (c01 >> 11) * w01 + (c11 >> 11) * w11) + dither, 0, 31 << 12) >> 12);
            const uint32_t cg = static_cast<uint32_t>(std::clamp<int32_t>(static_cast<int32_t>(((c00 >> 5) & 63u) * w00 + ((c10 >> 5) & 63u) * w10 + ((c01 >> 5) & 63u) * w01 + ((c11 >> 5) & 63u) * w11) + dither, 0, 63 << 12) >> 12);
            const uint32_t cb = static_cast<uint32_t>(std::clamp<int32_t>(static_cast<int32_t>((c00 & 31u) * w00 + (c10 & 31u) * w10 + (c01 & 31u) * w01 + (c11 & 31u) * w11) + dither, 0, 31 << 12) >> 12);
            const uint16_t fg = static_cast<uint16_t>((cr << 11) | (cg << 5) | cb);
            dst[x] = Blend565Inline(dst[x], fg, out_a);
        }
    }
}

void Painter::Stamp(AssetId id, Point pt, float scale, float degrees, float opacity) {
    const auto& art = assets_[static_cast<size_t>(id)];
    const auto* rgb = reinterpret_cast<const uint16_t*>(art.rgb);
    if (!rgb || scale <= 0.0f || opacity <= 0.0f) return;
    if (degrees == 0.0f) {
        BlitRawSprite(rgb, art.alpha, art.width, art.height, pt, scale, opacity);
        return;
    }

    const float angle = degrees * 0.01745329252f;
    const float cosine = std::cos(angle), sine = std::sin(angle);
    const float hw = art.width * 0.5f, hh = art.height * 0.5f;
    const int box_x = static_cast<int>(std::ceil(scale * (std::abs(cosine) * hw + std::abs(sine) * hh)));
    const int box_y = static_cast<int>(std::ceil(scale * (std::abs(sine) * hw + std::abs(cosine) * hh)));
    const int cx = static_cast<int>(std::lround(pt.x)), cy = static_cast<int>(std::lround(pt.y));
    const int x0 = std::max(clip_x0_, cx - box_x), x1 = std::min(clip_x1_, cx + box_x);
    const int y0 = std::max(clip_y0_, cy - box_y), y1 = std::min(clip_y1_, cy + box_y);
    if (x0 >= x1 || y0 >= y1) return;

    const int32_t cos_fp = static_cast<int32_t>(std::lround((cosine / scale) * 65536.0f));
    const int32_t sin_fp = static_cast<int32_t>(std::lround((sine / scale) * 65536.0f));
    const int32_t hw_fp = static_cast<int32_t>(hw * 65536.0f);
    const int32_t hh_fp = static_cast<int32_t>(hh * 65536.0f);
    const int32_t x_start_q1 = (2 * x0 + 1) - static_cast<int32_t>(std::lround(2.0f * pt.x));
    const uint32_t opa256 = static_cast<uint32_t>(std::clamp<int>(std::lround(opacity * 256.0f), 0, 256));

    for (int y = y0; y < y1; ++y) {
        const int32_t dy_q1 = (2 * y + 1) - static_cast<int32_t>(std::lround(2.0f * pt.y));
        int32_t u_fp = hw_fp + ((cos_fp * x_start_q1 + sin_fp * dy_q1) >> 1);
        int32_t v_fp = hh_fp + ((cos_fp * dy_q1 - sin_fp * x_start_q1) >> 1);
        for (int x = x0; x < x1; ++x, u_fp += cos_fp, v_fp -= sin_fp) {
            const int ix = u_fp >> 16;
            const int iy = v_fp >> 16;
            if (static_cast<unsigned>(ix) >= static_cast<unsigned>(art.width) ||
                static_cast<unsigned>(iy) >= static_cast<unsigned>(art.height)) continue;
            const size_t i = static_cast<size_t>(iy) * art.width + ix;
            const uint32_t a = ((art.alpha ? uint32_t(art.alpha[i]) : 255u) * opa256) >> 8;
            if (a) Pixel(x, y, rgb[i], a);
        }
    }
}

void Painter::Panel(int x, int y, int w, int h, int radius, uint32_t color, int alpha) {
    if (w <= 0 || h <= 0 || alpha <= 0) return;
    const int x0 = std::max(clip_x0_, x), x1 = std::min(clip_x1_, x + w);
    const int y0 = std::max(clip_y0_, y), y1 = std::min(clip_y1_, y + h);
    if (x0 >= x1 || y0 >= y1) return;

    const uint16_t rgb = Color565(color);
    const int r = std::max(0, std::min({radius, h / 2, w / 2}));
    const int r2 = r * r;
    const unsigned a = static_cast<unsigned>(std::min(255, alpha));

    for (int py = y0; py < y1; ++py) {
        const int iy = py - y;
        const int dy = std::max({r - iy, iy - (h - 1 - r), 0});
        if (dy == 0 && !alpha_plane_) {
            uint16_t* d = pixels_ + py * buf_w_;
            if (a >= 254) {
                std::fill(d + x0, d + x1, rgb);
            } else {
                for (int px = x0; px < x1; ++px) d[px] = Blend565Inline(d[px], rgb, a);
            }
            continue;
        }
        const int dy2 = dy * dy;
        for (int px = x0; px < x1; ++px) {
            const int ix = px - x;
            const int dx = std::max({r - ix, ix - (w - 1 - r), 0});
            if (dx * dx + dy2 <= r2) {
                Pixel(px, py, rgb, a);
            }
        }
    }
}

void Painter::GlassPanel(int x, int y, int w, int h, int radius,
                         uint32_t top_color, uint32_t bot_color, int alpha,
                         int top_sheen_alpha, bool top_gleam) {
    if (w <= 0 || h <= 0 || alpha <= 0) return;
    const int x0 = std::max(clip_x0_, x), x1 = std::min(clip_x1_, x + w);
    const int y0 = std::max(clip_y0_, y), y1 = std::min(clip_y1_, y + h);
    if (x0 >= x1 || y0 >= y1) return;

    const int r = std::max(0, std::min({radius, h / 2, w / 2}));
    const float rf = static_cast<float>(r);
    const unsigned base_a = static_cast<unsigned>(std::min(255, alpha));

    const int r0 = (top_color >> 16) & 0xFF, g0 = (top_color >> 8) & 0xFF, b0 = top_color & 0xFF;
    const int r1 = (bot_color >> 16) & 0xFF, g1 = (bot_color >> 8) & 0xFF, b1 = bot_color & 0xFF;
    const int inv_h = std::max(1, h - 1);
    const int inv_w = std::max(1, w - 1);

    for (int py = y0; py < y1; ++py) {
        const int iy = py - y;
        const int dy = std::max({r - iy, iy - (h - 1 - r), 0});
        const int ty256 = (iy * 192) / inv_h; // 75% vertical + 25% horizontal diagonal sheen

        for (int px = x0; px < x1; ++px) {
            const int ix = px - x;
            unsigned cov_a = base_a;
            if (dy > 0) {
                const int dx = std::max({r - ix, ix - (w - 1 - r), 0});
                if (dx > 0) {
                    const float dist = std::sqrt(static_cast<float>(dx * dx + dy * dy));
                    const float aa = std::clamp(rf + 0.5f - dist, 0.0f, 1.0f);
                    if (aa <= 0.004f) continue;
                    cov_a = static_cast<unsigned>((base_a * static_cast<unsigned>(aa * 256.0f)) >> 8);
                    if (cov_a == 0) continue;
                }
            }

            const int t256 = std::clamp(ty256 + (ix * 64) / inv_w, 0, 256);
            const int cr8 = r0 + (((r1 - r0) * t256) >> 8);
            const int cg8 = g0 + (((g1 - g0) * t256) >> 8);
            const int cb8 = b0 + (((b1 - b0) * t256) >> 8);

            // 4x4 Bayer ordered dithering onto RGB565 lattice (single-cycle >>13 shift, zero integer division!)
            const int bd256 = static_cast<int>(kBayer4x4[py & 3][px & 3]) << 8; // [-3840..+3840]
            const int q5_r = std::clamp((cr8 * 1000 + bd256 + 4096) >> 13, 0, 31);
            const int q6_g = std::clamp((cg8 * 2024 + bd256 + 4096) >> 13, 0, 63);
            const int q5_b = std::clamp((cb8 * 1000 + bd256 + 4096) >> 13, 0, 31);
            uint16_t fg = static_cast<uint16_t>((q5_r << 11) | (q6_g << 5) | q5_b);

            // 1px subtle top glass highlight ONLY along the top edge (`rgba(255,255,255,0.16)`)
            if (iy == 0 && top_sheen_alpha > 0) {
                const int span_l = std::max(2, r - 3);
                const int span_r = w - 1 - span_l;
                if (ix >= span_l && ix <= span_r && span_r > span_l) {
                    const float u = static_cast<float>(ix - span_l) / static_cast<float>(span_r - span_l);
                    const float taper = std::sin(u * 3.14159265f);
                    float gleam = 1.0f;
                    if (top_gleam) {
                        const float dg = (u - 0.21f) / 0.11f;
                        gleam += 1.75f * std::exp(-dg * dg);
                    }
                    const unsigned hl_a = static_cast<unsigned>(std::clamp<int>(std::lround(top_sheen_alpha * std::sqrt(std::max(0.0f, taper)) * gleam), 0, 120));
                    if (hl_a > 0) {
                        fg = Blend565Inline(fg, 0xFFFFu, hl_a);
                    }
                }
            }
            Pixel(px, py, fg, cov_a);
        }
    }
}

void Painter::ArcBar(Point center, float radius, float thickness, float deg_start, float deg_end,
                     uint32_t color, int alpha) {
    if (alpha <= 0 || thickness <= 0.0f || deg_end <= deg_start) return;
    const uint16_t rgb = Color565(color);
    constexpr float kRad = 0.01745329252f;
    const float a0 = deg_start * kRad, a1 = deg_end * kRad;
    const float half_t = thickness * 0.5f;
    const int x0 = std::max(clip_x0_, static_cast<int>(std::floor(center.x + (radius - half_t - 2.0f) * std::cos(std::max(std::abs(a0), std::abs(a1)))) - 3));
    const int x1 = std::min(clip_x1_ - 1, static_cast<int>(std::ceil(center.x + radius + half_t + 2.0f)));
    const int y0 = std::max(clip_y0_, static_cast<int>(std::floor(center.y + (radius + half_t + 2.0f) * std::sin(a0)) - 2));
    const int y1 = std::min(clip_y1_ - 1, static_cast<int>(std::ceil(center.y + (radius + half_t + 2.0f) * std::sin(a1)) + 2));

    for (int py = y0; py <= y1; ++py) {
        const float dy = py + 0.5f - center.y;
        for (int px = x0; px <= x1; ++px) {
            const float dx = px + 0.5f - center.x;
            const float rr = std::hypot(dx, dy);
            const float dr = std::abs(rr - radius);
            if (dr >= half_t + 0.7f) continue;
            const float ang = std::atan2(dy, dx);
            if (ang < a0 - 0.02f || ang > a1 + 0.02f) continue;
            float cov = std::clamp(half_t + 0.5f - dr, 0.0f, 1.0f);
            if (ang < a0) cov *= std::clamp(1.0f - (a0 - ang) * radius, 0.0f, 1.0f);
            if (ang > a1) cov *= std::clamp(1.0f - (ang - a1) * radius, 0.0f, 1.0f);
            const unsigned pa = static_cast<unsigned>(std::clamp<int>(std::lround(alpha * cov), 0, 255));
            if (pa) Pixel(px, py, rgb, pa);
        }
    }
}

void Painter::Segment(Point a, Point b, float width, uint32_t color) {
    const float dx = b.x - a.x, dy = b.y - a.y;
    const float length2 = dx * dx + dy * dy;
    if (length2 <= 0) return;
    const auto rgb = Color565(color);
    const int y0 = std::max(clip_y0_, static_cast<int>(std::floor(std::min(a.y, b.y) - width)));
    const int y1 = std::min(clip_y1_ - 1, static_cast<int>(std::ceil(std::max(a.y, b.y) + width)));
    const int x0 = std::max(clip_x0_, static_cast<int>(std::floor(std::min(a.x, b.x) - width)));
    const int x1 = std::min(clip_x1_ - 1, static_cast<int>(std::ceil(std::max(a.x, b.x) + width)));
    for (int y = y0; y <= y1; ++y) {
        for (int x = x0; x <= x1; ++x) {
            const float px = x + 0.5f - a.x, py = y + 0.5f - a.y;
            const float t = std::clamp((px * dx + py * dy) / length2, 0.f, 1.f);
            const float radius = std::max(0.5f, width * (1 - 0.78f * t));
            const float al = std::clamp(radius + 0.5f - std::hypot(px - dx * t, py - dy * t), 0.f, 1.f);
            Pixel(x, y, rgb, static_cast<unsigned>(255 * al));
        }
    }
}

void Painter::Tint(uint32_t color, int alpha) {
    const auto rgb = Color565(color);
    const unsigned inverse = 255 - alpha;
    const auto mix = [=](unsigned base, unsigned over) { return (base * inverse + over * alpha + 127) / 255; };
    std::array<uint16_t, 32> red, blue;
    std::array<uint16_t, 64> green;
    for (unsigned i = 0; i < green.size(); ++i) {
        green[i] = mix(i, (rgb >> 5) & 63) << 5;
        if (i < 32) {
            red[i] = mix(i, rgb >> 11) << 11;
            blue[i] = mix(i, rgb & 31);
        }
    }
    const auto* lut = GetCircleRowLut();
    for (int y = 2; y < kHeight - 2; ++y) {
        const auto span = lut[y];
        auto* row = pixels_ + y * buf_w_;
        for (int x = span.x0; x <= span.x1; ++x) {
            const uint16_t pixel = row[x];
            row[x] = red[pixel >> 11] | green[(pixel >> 5) & 63] | blue[pixel & 31];
        }
    }
}

void Painter::Ring(Point center, float radius, float width, uint32_t color) {
    const auto rgb = Color565(color);
    const float inner = radius - width * 0.5f;
    const float outer = radius + width * 0.5f;
    for (int y = std::floor(center.y - outer - 1); y <= center.y + outer; ++y) {
        if (y < clip_y0_ || y >= clip_y1_) continue;
        const float dy = y + 0.5f - center.y;
        const float outside = (outer + 1) * (outer + 1) - dy * dy;
        if (outside <= 0) continue;
        const int end = std::ceil(std::sqrt(outside));
        const float inside = (inner - 1) * (inner - 1) - dy * dy;
        const int start = inside > 0 ? std::floor(std::sqrt(inside)) : 0;
        for (int dx = start; dx < end; ++dx) {
            const float distance = std::sqrt((dx + 0.5f) * (dx + 0.5f) + dy * dy);
            const float alpha = std::clamp(std::min(distance - inner, outer - distance) + 0.5f, 0.f, 1.f);
            Pixel(int(center.x) + dx, y, rgb, static_cast<unsigned>(255 * alpha));
            Pixel(int(center.x) - dx - 1, y, rgb, static_cast<unsigned>(255 * alpha));
        }
    }
}

void Painter::Mask() {
    if (buf_w_ != kWidth || buf_h_ != kHeight) return;
    const auto* lut = GetCircleRowLut();
    for (int y = 0; y < kHeight; ++y) {
        const auto span = lut[y];
        if (span.x0 > span.x1) {
            std::memset(pixels_ + y * kWidth, 0, kWidth * sizeof(uint16_t));
        } else {
            if (span.x0 > 0) {
                std::memset(pixels_ + y * kWidth, 0, static_cast<size_t>(span.x0) * sizeof(uint16_t));
            }
            if (span.x1 + 1 < kWidth) {
                std::memset(pixels_ + y * kWidth + span.x1 + 1, 0,
                            static_cast<size_t>(kWidth - 1 - span.x1) * sizeof(uint16_t));
            }
        }
    }
}

int Painter::TextWidth(std::string_view text, FontId font) {
    int width = 0;
    for (size_t pos = 0; pos < text.size();) width += FindGlyph(NextCodepoint(text, pos), font).advance;
    return width;
}

void Painter::Text(std::string_view text, int x, int y, uint32_t color, FontId font, bool centered, int radius) {
    if (text.empty()) return;
    int pen = centered ? x - TextWidth(text, font) / 2 : x;
    const uint16_t fg565 = Color565(color);

    for (size_t pos = 0; pos < text.size();) {
        const auto glyph = FindGlyph(NextCodepoint(text, pos), font);
        const int bend = radius ? ((pen - x) * (pen - x)) / radius : 0;
        const int top = y + bend + glyph.dy;
        const int left = pen + glyph.dx;
        pen += glyph.advance;
        if (!glyph.width || top >= clip_y1_ || top + glyph.height <= clip_y0_ ||
            left >= clip_x1_ || left + glyph.width <= clip_x0_) continue;

        const uint8_t* run = glyph.data;
        unsigned remaining = 0, level = 0;
        unsigned i = 0;
        if (!alpha_plane_) {
            for (int row = 0; row < glyph.height; ++row) {
                const int dy = top + row;
                const bool row_vis = (dy >= clip_y0_ && dy < clip_y1_);
                uint16_t* dst_row = row_vis ? (pixels_ + dy * buf_w_) : nullptr;
                for (int col = 0; col < glyph.width; ++col, ++i) {
                    if (glyph.rle) {
                        if (!remaining) { level = *run & 15u; remaining = (*run++ >> 4) + 1u; }
                        --remaining;
                    } else {
                        level = (glyph.data[i >> 1] >> ((i & 1u) ? 0 : 4)) & 15u;
                    }
                    if (!level || !row_vis) continue;
                    const int dx = left + col;
                    if (dx < clip_x0_ || dx >= clip_x1_) continue;
                    dst_row[dx] = (level == 15u) ? fg565 : Blend565Inline(dst_row[dx], fg565, 17u * level);
                }
            }
        } else {
            for (int row = 0; row < glyph.height; ++row) {
                const int dy = top + row;
                for (int col = 0; col < glyph.width; ++col, ++i) {
                    if (glyph.rle) {
                        if (!remaining) { level = *run & 15u; remaining = (*run++ >> 4) + 1u; }
                        --remaining;
                    } else {
                        level = (glyph.data[i >> 1] >> ((i & 1u) ? 0 : 4)) & 15u;
                    }
                    if (!level) continue;
                    Pixel(left + col, dy, fg565, 17u * level);
                }
            }
        }
    }
}

int Painter::IvTextWidth(std::string_view text, IvFontId font) {
    int width = 0;
    for (size_t pos = 0; pos < text.size();) width += FindIvGlyph(NextCodepoint(text, pos), font).advance;
    return width;
}

void Painter::IvText(std::string_view text, int x, int y, uint32_t color, IvFontId font, bool centered) {
    if (text.empty()) return;
    int pen = centered ? x - IvTextWidth(text, font) / 2 : x;
    const uint16_t fg565 = Color565(color);

    for (size_t pos = 0; pos < text.size();) {
        const auto glyph = FindIvGlyph(NextCodepoint(text, pos), font);
        const int top = y + glyph.dy;
        const int left = pen + glyph.dx;
        pen += glyph.advance;
        if (!glyph.width || top >= clip_y1_ || top + glyph.height <= clip_y0_ ||
            left >= clip_x1_ || left + glyph.width <= clip_x0_) continue;

        const uint8_t* run = glyph.data;
        unsigned remaining = 0, level = 0;
        unsigned i = 0;
        if (!alpha_plane_) {
            for (int row = 0; row < glyph.height; ++row) {
                const int dy = top + row;
                const bool row_vis = (dy >= clip_y0_ && dy < clip_y1_);
                uint16_t* dst_row = row_vis ? (pixels_ + dy * buf_w_) : nullptr;
                for (int col = 0; col < glyph.width; ++col, ++i) {
                    if (glyph.rle) {
                        if (!remaining) { level = *run & 15u; remaining = (*run++ >> 4) + 1u; }
                        --remaining;
                    } else {
                        level = (glyph.data[i >> 1] >> ((i & 1u) ? 0 : 4)) & 15u;
                    }
                    if (!level || !row_vis) continue;
                    const int dx = left + col;
                    if (dx < clip_x0_ || dx >= clip_x1_) continue;
                    dst_row[dx] = (level == 15u) ? fg565 : Blend565Inline(dst_row[dx], fg565, 17u * level);
                }
            }
        } else {
            for (int row = 0; row < glyph.height; ++row) {
                const int dy = top + row;
                for (int col = 0; col < glyph.width; ++col, ++i) {
                    if (glyph.rle) {
                        if (!remaining) { level = *run & 15u; remaining = (*run++ >> 4) + 1u; }
                        --remaining;
                    } else {
                        level = (glyph.data[i >> 1] >> ((i & 1u) ? 0 : 4)) & 15u;
                    }
                    if (!level) continue;
                    Pixel(left + col, dy, fg565, 17u * level);
                }
            }
        }
    }
}

void Painter::GradientText(std::string_view text, int x, int y, uint32_t first, uint32_t last,
                           FontId font, bool centered) {
    if (text.empty()) return;
    const int total_w = std::max(1, TextWidth(text, font));
    const int start_x = centered ? (x - total_w / 2) : x;
    int pen = start_x;

    const int r0 = (first >> 16) & 0xFF, g0 = (first >> 8) & 0xFF, b0 = first & 0xFF;
    const int r1 = (last >> 16) & 0xFF,  g1 = (last >> 8) & 0xFF,  b1 = last & 0xFF;

    for (size_t pos = 0; pos < text.size();) {
        const auto glyph = FindGlyph(NextCodepoint(text, pos), font);
        const int top = y + glyph.dy;
        const int left = pen + glyph.dx;
        pen += glyph.advance;
        if (!glyph.width || top >= clip_y1_ || top + glyph.height <= clip_y0_ ||
            left >= clip_x1_ || left + glyph.width <= clip_x0_) continue;

        // Precompute per-column RGB565 gradient across this glyph!
        uint16_t col_rgb[64];
        const int gw = std::min(glyph.width, 64);
        for (int c = 0; c < gw; ++c) {
            const int t256 = std::clamp(((left + c - start_x) * 256) / total_w, 0, 256);
            const uint32_t cr = static_cast<uint32_t>(r0 + (((r1 - r0) * t256) >> 8));
            const uint32_t cg = static_cast<uint32_t>(g0 + (((g1 - g0) * t256) >> 8));
            const uint32_t cb = static_cast<uint32_t>(b0 + (((b1 - b0) * t256) >> 8));
            col_rgb[c] = Color565((cr << 16) | (cg << 8) | cb);
        }

        const uint8_t* run = glyph.data;
        unsigned remaining = 0, level = 0, i = 0;
        for (int row = 0; row < glyph.height; ++row) {
            const int dy = top + row;
            for (int col = 0; col < glyph.width; ++col, ++i) {
                if (glyph.rle) {
                    if (!remaining) { level = *run & 15u; remaining = (*run++ >> 4) + 1u; }
                    --remaining;
                } else {
                    level = (glyph.data[i >> 1] >> ((i & 1u) ? 0 : 4)) & 15u;
                }
                if (!level || col >= gw) continue;
                Pixel(left + col, dy, col_rgb[col], 17u * level);
            }
        }
    }
}

void Painter::Disc(int x, int y, int radius, uint32_t color, unsigned alpha) {
    if (radius < 0 || alpha == 0) return;
    if (x + radius < clip_x0_ || x - radius >= clip_x1_ ||
        y + radius < clip_y0_ || y - radius >= clip_y1_) return;
    const auto rgb = Color565(color);
    const int j0 = std::max(-radius, clip_y0_ - y);
    const int j1 = std::min(radius, clip_y1_ - 1 - y);
    for (int j = j0; j <= j1; ++j) {
        const int extent = static_cast<int>(std::sqrt(radius * radius - j * j));
        const int i0 = std::max(-extent, clip_x0_ - x);
        const int i1 = std::min(extent, clip_x1_ - 1 - x);
        if (i0 > i1) continue;
        if (!alpha_plane_ && alpha >= 254) {
            uint16_t* row = pixels_ + (y + j) * buf_w_;
            std::fill(row + x + i0, row + x + i1 + 1, rgb);
        } else {
            for (int i = i0; i <= i1; ++i) Pixel(x + i, y + j, rgb, alpha);
        }
    }
}

WatchRect Painter::SwordBounds(Point center, float angle, float length, float tail, float half) {
    const float ux = std::sin(angle), uy = -std::cos(angle);
    const int left = static_cast<int>(std::floor(std::min(center.x + ux * length, center.x - ux * tail) - half - 1.5f));
    const int right = static_cast<int>(std::ceil(std::max(center.x + ux * length, center.x - ux * tail) + half + 3.5f));
    const int top = static_cast<int>(std::floor(std::min(center.y + uy * length, center.y - uy * tail) - half - 1.5f));
    const int bottom = static_cast<int>(std::ceil(std::max(center.y + uy * length, center.y - uy * tail) + half + 3.5f));
    return {
        static_cast<int16_t>(left),
        static_cast<int16_t>(top),
        static_cast<int16_t>(right),
        static_cast<int16_t>(bottom),
    };
}

void Painter::Sword(Point center, float angle, float length, float tail, float half) {
    const WatchRect bounds = SwordBounds(center, angle, length, tail, half);
    const int c_x0 = std::max<int>(clip_x0_, bounds.x1);
    const int c_x1 = std::min<int>(clip_x1_ - 1, bounds.x2);
    const int c_y0 = std::max<int>(clip_y0_, bounds.y1);
    const int c_y1 = std::min<int>(clip_y1_ - 1, bounds.y2);
    if (c_x0 > c_x1 || c_y0 > c_y1) return;

    constexpr int kFpShift = 10;
    constexpr int32_t kOne = 1 << kFpShift;

    const float ux_f = std::sin(angle), uy_f = -std::cos(angle);
    const int32_t ux_fp = static_cast<int32_t>(std::lround(ux_f * kOne));
    const int32_t uy_fp = static_cast<int32_t>(std::lround(uy_f * kOne));
    const int32_t cx_fp = static_cast<int32_t>(std::lround(center.x * kOne));
    const int32_t cy_fp = static_cast<int32_t>(std::lround(center.y * kOne));

    const int32_t min_axis_fp = static_cast<int32_t>(std::lround((-tail - 0.5f) * kOne));
    const int32_t max_axis_fp = static_cast<int32_t>(std::lround((length + 0.5f) * kOne));
    const int32_t max_side_fp = static_cast<int32_t>(std::lround((half + 0.65f) * kOne));
    const int32_t pivot_fp    = 5 * kOne;
    const int32_t len_fp      = static_cast<int32_t>(std::lround(length * kOne));
    const int32_t tail_fp     = static_cast<int32_t>(std::lround(tail * kOne));
    const int32_t edge_pad_fp = static_cast<int32_t>(std::lround(0.6f * kOne));

    const int32_t tip_slope_q10  = static_cast<int32_t>(std::lround((half / std::max(1.0f, length - 5.0f)) * kOne));
    const int32_t base_min_fp    = static_cast<int32_t>(std::lround((half * 0.44f) * kOne));
    const int32_t tail_slope_q10 = static_cast<int32_t>(std::lround(((half * 0.56f) / std::max(1.0f, 5.0f + tail)) * kOne));

    const uint16_t shadow_c = Color565(0x814d58);
    const uint16_t lit_c    = Color565(0xfff9f4);
    const uint16_t dark_c   = Color565(0xbeb0b4);

    {
        const int32_t x0_rel = ((c_x0 - 2) << kFpShift) + (kOne >> 1) - cx_fp;
        for (int py = c_y0; py <= c_y1; ++py) {
            const int32_t y_rel = ((py - 2) << kFpShift) + (kOne >> 1) - cy_fp;
            int32_t axis_fp = (x0_rel * ux_fp + y_rel * uy_fp) >> kFpShift;
            int32_t side_fp = (y_rel * ux_fp - x0_rel * uy_fp) >> kFpShift;
            uint16_t* dst_row = pixels_ + py * buf_w_;
            for (int px = c_x0; px <= c_x1; ++px, axis_fp += ux_fp, side_fp -= uy_fp) {
                const int32_t abs_side = side_fp >= 0 ? side_fp : -side_fp;
                if (abs_side > max_side_fp || axis_fp < min_axis_fp || axis_fp > max_axis_fp) continue;
                const int32_t w_fp = (axis_fp >= pivot_fp)
                    ? ((len_fp - axis_fp) * tip_slope_q10) >> kFpShift
                    : base_min_fp + (((axis_fp + tail_fp) * tail_slope_q10) >> kFpShift);
                const int32_t e_fp = w_fp + edge_pad_fp - abs_side;
                if (e_fp <= 0) continue;
                const unsigned a = static_cast<unsigned>((std::min<int32_t>(e_fp, kOne) * 95) >> kFpShift);
                if (a) dst_row[px] = Blend565Inline(dst_row[px], shadow_c, a);
            }
        }
    }

    {
        const int32_t x0_rel = (c_x0 << kFpShift) + (kOne >> 1) - cx_fp;
        for (int py = c_y0; py <= c_y1; ++py) {
            const int32_t y_rel = (py << kFpShift) + (kOne >> 1) - cy_fp;
            int32_t axis_fp = (x0_rel * ux_fp + y_rel * uy_fp) >> kFpShift;
            int32_t side_fp = (y_rel * ux_fp - x0_rel * uy_fp) >> kFpShift;
            uint16_t* dst_row = pixels_ + py * buf_w_;
            for (int px = c_x0; px <= c_x1; ++px, axis_fp += ux_fp, side_fp -= uy_fp) {
                const int32_t abs_side = side_fp >= 0 ? side_fp : -side_fp;
                if (abs_side > max_side_fp || axis_fp < min_axis_fp || axis_fp > max_axis_fp) continue;
                const int32_t w_fp = (axis_fp >= pivot_fp)
                    ? ((len_fp - axis_fp) * tip_slope_q10) >> kFpShift
                    : base_min_fp + (((axis_fp + tail_fp) * tail_slope_q10) >> kFpShift);
                const int32_t e_fp = w_fp + edge_pad_fp - abs_side;
                if (e_fp <= 0) continue;
                const uint16_t fg = (side_fp < 0) ? dark_c : lit_c;
                if (e_fp >= kOne) {
                    dst_row[px] = fg;
                } else {
                    const unsigned a = static_cast<unsigned>((e_fp * 255) >> kFpShift);
                    dst_row[px] = Blend565Inline(dst_row[px], fg, a);
                }
            }
        }
    }
}

int Painter::Chord(int y, int height, int padding) {
    const float v = std::abs(y - kCenter.y) + height * 0.5f;
    return v < kRadius ? std::max(0, 2 * static_cast<int>(std::sqrt(kRadius * kRadius - v * v)) - 2 * padding) : 0;
}

std::string_view Painter::NextLine(std::string_view& text, int width, FontId font) {
    size_t pos = 0, last_break = 0, last_fit = 0;
    int advance = 0, break_advance = 0;
    while (pos < text.size()) {
        const auto cp = NextCodepoint(text, pos);
        if (cp == '\n') {
            last_fit = pos;
            break;
        }
        const int g_adv = FindGlyph(cp, font).advance;
        advance += g_adv;
        if (advance > width && last_fit) {
            const bool mid_ascii_word =
                (cp < 0x80 && cp != ' ' && cp != '-') &&
                last_break > 0 &&
                (advance - g_adv - break_advance) <= 44;
            if (mid_ascii_word) last_fit = last_break;
            break;
        }
        last_fit = pos;
        if (cp == ' ' || cp == '-') {
            last_break = pos;
            break_advance = advance;
        }
    }
    auto line = text.substr(0, last_fit);
    text.remove_prefix(last_fit);
    while (!line.empty() && (line.back() == ' ' || line.back() == '\n')) line.remove_suffix(1);
    return line;
}

std::vector<std::string_view> Painter::Wrap(std::string_view text, int width, FontId font) {
    std::vector<std::string_view> result;
    while (!text.empty()) result.push_back(NextLine(text, width, font));
    return result;
}

std::string Painter::Clean(std::string_view text) {
    std::string clean;
    clean.reserve(text.size());
    for (size_t pos = 0; pos < text.size();) {
        const size_t start = pos;
        const auto cp = NextCodepoint(text, pos);
        if (cp == '\n' || (cp != 0xfffd && cp != 0x25a1 && FindGlyph(cp, FontId::Body).advance)) {
            clean.append(text.substr(start, pos - start));
        } else if (cp >= 32) {
            char hex[15];
            std::snprintf(hex, sizeof(hex), "[U+%04lX]", static_cast<unsigned long>(cp));
            clean += hex;
        }
    }
    return clean;
}
}  // namespace baize_watch
