#ifndef BAIZE_WATCH_PHYSICS_H
#define BAIZE_WATCH_PHYSICS_H

// ============================================================================
// "腕上星晷" Wrist Star-Sundial: 2D circular-cavity rigid bead physics (header-only, zero heap inside)
// - Semi-implicit Euler with N sub-steps (default 5) + 2 position-projection iterations per sub-step (PBD style)
// - Circular watch cavity constraint (dist + r_i <= R_cavity) & bead-bead non-penetration (dist >= r_i + r_j)
// - Jade-like low restitution (~0.38) with inelastic resting contacts below rest_vel_thresh -> stable stacking
// - Flat-on-desk static-friction dead zone & wrist-flick impulse tosses (applied by caller as kick velocities)
// - Self-audit: NaN resets, out-of-bounds fixes, worst residual overlap, peak speed
// The body array lives inside the WatchStarPhysics object, which the caller allocates in 8MB PSRAM.
// ============================================================================

#include <algorithm>
#include <cmath>
#include <cstdint>

struct WatchBody {
    float x = 0.0f;   // px, relative to dial center (+X right)
    float y = 0.0f;   // px, relative to dial center (+Y down)
    float vx = 0.0f;  // px/s
    float vy = 0.0f;  // px/s
    float r = 6.0f;   // px
    float inv_m = 1.0f;
    uint8_t color_idx = 0;
    uint8_t r_idx = 0;
    uint16_t spec_idx = 0;
};

struct WatchPhysicsStats {
    uint32_t steps = 0;
    uint32_t nan_resets = 0;
    uint32_t oob_fixes = 0;
    uint32_t impulses = 0;
    float last_overlap_px = 0.0f;
    float worst_overlap_px = 0.0f;
    float max_speed = 0.0f;
    float gx = 0.0f;
    float gy = 0.0f;
    bool deadzone = false;
};

class WatchStarPhysics {
public:
    static constexpr int kMaxBodies = 24;

    float cavity_r = 103.0f;
    float gravity_px = 950.0f;        // px/s^2 per 1 g of in-plane gravity
    float restitution = 0.38f;        // warm jade low bounce (0.35 ~ 0.42)
    float rest_vel_thresh = 38.0f;    // px/s: slower impacts are fully inelastic (no micro-jitter)
    float wall_tangent_damp = 0.030f; // rolling damping along the bezel arc per contact
    float bead_tangent_damp = 0.020f;
    float air_damp_per_s = 0.30f;
    float flat_friction = 0.88f;      // per frame velocity retention in the flat-desk dead zone
    float max_speed = 820.0f;
    int substeps = 5;
    int iterations = 2;

    int count = 0;
    WatchBody b[kMaxBodies];
    WatchPhysicsStats stats;

    void Clear() {
        count = 0;
        stats = WatchPhysicsStats();
    }

    float Rand01() {
        rng_ = rng_ * 1664525u + 1013904223u;
        return static_cast<float>(rng_ >> 8) * (1.0f / 16777216.0f);
    }

    bool Add(float x, float y, float r, uint8_t color_idx, uint8_t r_idx, uint16_t spec_idx) {
        if (count >= kMaxBodies) return false;
        WatchBody& o = b[count++];
        o.x = x;
        o.y = y;
        o.vx = 0.0f;
        o.vy = 0.0f;
        o.r = r;
        o.inv_m = 36.0f / (r * r);
        o.color_idx = color_idx;
        o.r_idx = r_idx;
        o.spec_idx = spec_idx;
        return true;
    }

    // Golden-angle "star map" scatter + overlap relaxation (no gravity) for a pretty initial dial
    void ScatterSpiral() {
        const float usable = cavity_r - 14.0f;
        for (int i = 0; i < count; ++i) {
            float rad = std::sqrt((i + 0.6f) / static_cast<float>(std::max(1, count))) * usable;
            float ang = i * 2.39996323f + 0.7f;
            b[i].x = rad * std::cos(ang);
            b[i].y = rad * std::sin(ang) + 6.0f;
            b[i].vx = 0.0f;
            b[i].vy = 0.0f;
        }
        for (int k = 0; k < 40; ++k) {
            SolveConstraints(false);
        }
    }

    // Spawns a fresh bead "above" the pile (opposite to gravity) so it visibly falls in
    void PlaceAgainstGravity(int idx, float gx, float gy) {
        if (idx < 0 || idx >= count) return;
        float gl = std::sqrt(gx * gx + gy * gy);
        float ux = 0.0f, uy = -1.0f;
        if (gl > 0.05f) {
            ux = -gx / gl;
            uy = -gy / gl;
        }
        float rad = cavity_r - b[idx].r - 6.0f;
        b[idx].x = ux * rad + (Rand01() - 0.5f) * 10.0f;
        b[idx].y = uy * rad + (Rand01() - 0.5f) * 10.0f;
        b[idx].vx = 0.0f;
        b[idx].vy = 0.0f;
    }

    void ApplyKick(float kx, float ky) {
        float mag = std::sqrt(kx * kx + ky * ky);
        if (mag < 1.0f) return;
        stats.impulses++;
        for (int i = 0; i < count; ++i) {
            float s = 0.70f + 0.60f * Rand01();
            b[i].vx += kx * s + (Rand01() - 0.5f) * 0.45f * mag;
            b[i].vy += ky * s + (Rand01() - 0.5f) * 0.45f * mag;
        }
    }

    // gx_g / gy_g: in-plane gravity acting on the beads, in g units, screen axes (+X right, +Y down)
    void Step(float dt, float gx_g, float gy_g, bool deadzone) {
        stats.steps++;
        stats.deadzone = deadzone;
        const float ax = deadzone ? 0.0f : gx_g * gravity_px;
        const float ay = deadzone ? 0.0f : gy_g * gravity_px;
        stats.gx = ax;
        stats.gy = ay;
        const float h = dt / static_cast<float>(substeps);
        const float air = std::max(0.0f, 1.0f - air_damp_per_s * h);

        for (int s = 0; s < substeps; ++s) {
            for (int i = 0; i < count; ++i) {
                WatchBody& o = b[i];
                o.vx = (o.vx + ax * h) * air;
                o.vy = (o.vy + ay * h) * air;
                float sp2 = o.vx * o.vx + o.vy * o.vy;
                if (sp2 > max_speed * max_speed) {
                    float k = max_speed / std::sqrt(sp2);
                    o.vx *= k;
                    o.vy *= k;
                }
                o.x += o.vx * h;
                o.y += o.vy * h;
            }
            for (int it = 0; it < iterations; ++it) {
                SolveConstraints(true);
            }
        }

        if (deadzone) {
            for (int i = 0; i < count; ++i) {
                WatchBody& o = b[i];
                o.vx *= flat_friction;
                o.vy *= flat_friction;
                if (o.vx * o.vx + o.vy * o.vy < 25.0f) {
                    o.vx = 0.0f;
                    o.vy = 0.0f;
                }
            }
        }
        Audit();
    }

    float MeasureMaxOverlap() const {
        float worst = 0.0f;
        for (int i = 0; i < count; ++i) {
            for (int j = i + 1; j < count; ++j) {
                float dx = b[j].x - b[i].x;
                float dy = b[j].y - b[i].y;
                float d = std::sqrt(dx * dx + dy * dy);
                float ov = b[i].r + b[j].r - d;
                if (ov > worst) worst = ov;
            }
        }
        return worst;
    }

private:
    uint32_t rng_ = 0x9E3779B9u;

    void SolveConstraints(bool with_velocity) {
        // 1. Watch cavity wall (dist + r <= R_cavity)
        for (int i = 0; i < count; ++i) {
            WatchBody& o = b[i];
            float lim = cavity_r - o.r;
            float d2 = o.x * o.x + o.y * o.y;
            if (d2 > lim * lim) {
                float d = std::sqrt(d2);
                float nx = o.x / d, ny = o.y / d;
                o.x = nx * lim;
                o.y = ny * lim;
                if (with_velocity) {
                    float vn = o.vx * nx + o.vy * ny;
                    if (vn > 0.0f) {
                        float e = (vn > rest_vel_thresh) ? restitution : 0.0f;
                        o.vx -= (1.0f + e) * vn * nx;
                        o.vy -= (1.0f + e) * vn * ny;
                    }
                    float vn2 = o.vx * nx + o.vy * ny;
                    float tx = o.vx - vn2 * nx;
                    float ty = o.vy - vn2 * ny;
                    o.vx -= tx * wall_tangent_damp;
                    o.vy -= ty * wall_tangent_damp;
                }
            }
        }
        // 2. Bead-bead non-penetration (dist >= r_i + r_j), inverse-mass weighted
        for (int i = 0; i < count; ++i) {
            for (int j = i + 1; j < count; ++j) {
                WatchBody& p = b[i];
                WatchBody& q = b[j];
                float dx = q.x - p.x;
                float dy = q.y - p.y;
                float rr = p.r + q.r;
                float d2 = dx * dx + dy * dy;
                if (d2 >= rr * rr) continue;
                float d = std::sqrt(d2);
                float nx, ny;
                if (d < 1e-4f) {
                    float a = Rand01() * 6.2831853f;
                    nx = std::cos(a);
                    ny = std::sin(a);
                    d = 0.0f;
                } else {
                    nx = dx / d;
                    ny = dy / d;
                }
                float overlap = rr - d;
                float wsum = p.inv_m + q.inv_m;
                float cp = overlap * (p.inv_m / wsum);
                float cq = overlap * (q.inv_m / wsum);
                p.x -= nx * cp;
                p.y -= ny * cp;
                q.x += nx * cq;
                q.y += ny * cq;
                if (with_velocity) {
                    float rvx = q.vx - p.vx;
                    float rvy = q.vy - p.vy;
                    float vrel = rvx * nx + rvy * ny;
                    if (vrel < 0.0f) {
                        float e = (-vrel > rest_vel_thresh) ? restitution : 0.0f;
                        float jimp = -(1.0f + e) * vrel / wsum;
                        p.vx -= jimp * p.inv_m * nx;
                        p.vy -= jimp * p.inv_m * ny;
                        q.vx += jimp * q.inv_m * nx;
                        q.vy += jimp * q.inv_m * ny;
                        // gentle tangential (rolling) friction between jade beads
                        float tvx = rvx - vrel * nx;
                        float tvy = rvy - vrel * ny;
                        float tf = bead_tangent_damp * 0.5f;
                        p.vx += tvx * tf;
                        p.vy += tvy * tf;
                        q.vx -= tvx * tf;
                        q.vy -= tvy * tf;
                    }
                }
            }
        }
    }

    void Audit() {
        float peak = 0.0f;
        for (int i = 0; i < count; ++i) {
            WatchBody& o = b[i];
            if (!std::isfinite(o.x) || !std::isfinite(o.y) || !std::isfinite(o.vx) || !std::isfinite(o.vy)) {
                o.x = (Rand01() - 0.5f) * 20.0f;
                o.y = -cavity_r * 0.4f;
                o.vx = 0.0f;
                o.vy = 0.0f;
                stats.nan_resets++;
            }
            float lim = cavity_r - o.r;
            float d2 = o.x * o.x + o.y * o.y;
            if (d2 > (lim + 0.75f) * (lim + 0.75f)) {
                float d = std::sqrt(d2);
                o.x = o.x / d * lim;
                o.y = o.y / d * lim;
                stats.oob_fixes++;
            }
            float sp = std::sqrt(o.vx * o.vx + o.vy * o.vy);
            if (sp > peak) peak = sp;
        }
        stats.max_speed = peak;
        if ((stats.steps & 7u) == 0u) {
            stats.last_overlap_px = MeasureMaxOverlap();
            if (stats.last_overlap_px > stats.worst_overlap_px) {
                stats.worst_overlap_px = stats.last_overlap_px;
            }
        }
    }
};

#endif // BAIZE_WATCH_PHYSICS_H
