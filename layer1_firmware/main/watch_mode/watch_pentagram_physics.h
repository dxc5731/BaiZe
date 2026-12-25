#pragma once

// ============================================================================
// True 2D Concave Pentagram Rigid-Body Physics Solver (PSRAM-resident, zero heap)
// - Represents each crystal pentagram as a genuine 2D rigid body:
//     {x, y, vx, vy, theta, omega, inv_m, inv_i}
//   with 5 rounded star-tip spheres (r_tip) + 10-vertex closed concave pentagram
//   polyline (5 star tips & 5 V-shaped star valleys alternating).
// - 5 sub-steps per frame of 2D impulse-torque + generalized angular/linear
//   position projection:
//     1) 5 rounded star tips vs R_wall = 115px circular bezel -> off-center tip
//        impacts exert rotational torque (r x J) so single-tip landings tip over
//        and settle stably on TWO star legs along the bottom arc.
//     2) Bidirectional 5 rounded star tips vs 10 concave V-valley star edges ->
//        tips hitting sloped crystal ridges rotate and slide snugly into V-valleys
//        (true interlocking stack, zero fake outer-circle hover, zero overlap).
//     3) Low crystal restitution (~0.22), angular damping (0.96), flat-desk &
//        resting sleep deadzone (zero micro-jitter / zero SPI traffic at rest),
//        and wrist-flick tumble tosses.
// ============================================================================

#include <algorithm>
#include <cmath>
#include <cstdint>

namespace baize_watch {

struct PentagramBody {
    float x = 0.0f;          // px relative to dial center (160, 120)
    float y = 0.0f;
    float vx = 0.0f;         // px/s
    float vy = 0.0f;
    float theta = 0.0f;      // rad (+clockwise, 0 = top tip pointing -Y)
    float omega = 0.0f;      // rad/s
    float r_ext = 16.5f;     // outer tip extremity radius (15.0 / 16.5 / 18.0 px)
    float r_tip = 2.57f;     // rounded star-tip sphere radius (~2.34 / 2.57 / 2.80 px)
    float r_tip_c = 13.93f;  // r_ext - r_tip
    float r_val_skel = 6.98f;// concave V-valley skeleton vertex radius
    float inv_seg_len2 = 0.015f; // precomputed 1 / |tip_center - valley_skel|^2 (zero inner-loop float division!)
    float inv_m = 1.0f;
    float inv_i = 0.01f;
    uint8_t color_idx = 0;   // 0..5 Five-Emotion crystal palette
    uint8_t tier_idx = 1;    // 0=30px, 1=33px, 2=36px
    float vx_poly[10]{};     // alternating 5 tip centers (even) & 5 V-valleys (odd)
    float vy_poly[10]{};

    void UpdateVertices() {
        constexpr float kHalfPi = 1.570796327f;
        constexpr float kStep72 = 1.256637061f;
        constexpr float kHalf36 = 0.628318531f;
        for (int k = 0; k < 5; ++k) {
            const float a_tip = theta - kHalfPi + k * kStep72;
            const float a_val = a_tip + kHalf36;
            vx_poly[2 * k]     = x + r_tip_c * std::cos(a_tip);
            vy_poly[2 * k]     = y + r_tip_c * std::sin(a_tip);
            vx_poly[2 * k + 1] = x + r_val_skel * std::cos(a_val);
            vy_poly[2 * k + 1] = y + r_val_skel * std::sin(a_val);
        }
    }
};

struct PentagramPhysicsStats {
    uint32_t steps = 0;
    uint32_t nan_resets = 0;
    uint32_t oob_fixes = 0;
    uint32_t impulses = 0;
    float worst_overlap_px = 0.0f;
    float last_overlap_px = 0.0f;
    float max_speed = 0.0f;
    bool sleeping = false;
};

class WatchPentagramPhysics {
public:
    static constexpr int kMaxStars = 9;
    static constexpr int kMinStars = 6;
    static constexpr int kDefaultPadStars = 8;

    float wall_r = 115.0f;
    float gravity_px = 920.0f;
    float restitution = 0.22f;
    float rest_vel_thresh = 36.0f;
    float mu_wall = 0.24f;
    float mu_star = 0.13f;
    float ang_damp_60hz = 0.96f;
    float air_damp_per_s = 0.35f;
    float max_speed = 780.0f;
    float max_omega = 16.0f;
    int substeps = 3;

    int count = 0;
    PentagramBody b[kMaxStars]{};
    PentagramPhysicsStats stats{};

    void Clear() {
        count = 0;
        stats = {};
        sleeping_ = false;
        sleep_frames_ = 0;
    }

    float Rand01() {
        rng_ = rng_ * 1664525u + 1013904223u;
        return static_cast<float>(rng_ >> 8) * (1.0f / 16777216.0f);
    }

    bool Add(float r_ext, uint8_t color_idx, uint8_t tier_idx) {
        if (count >= kMaxStars) return false;
        PentagramBody& o = b[count++];
        o = {};
        o.r_ext = std::clamp(r_ext, 14.5f, 18.5f);
        o.r_tip = 2.41f * (o.r_ext / 15.5f); // 2.80px at r_ext=18.0px
        o.r_tip_c = o.r_ext - o.r_tip;
        o.r_val_skel = std::max(3.5f, o.r_ext * 0.52f - o.r_tip * 0.62f);
        constexpr float kCos36 = 0.809016994f;
        const float seg_l2 = o.r_tip_c * o.r_tip_c + o.r_val_skel * o.r_val_skel - 2.0f * o.r_tip_c * o.r_val_skel * kCos36;
        o.inv_seg_len2 = (seg_l2 > 1e-5f) ? (1.0f / seg_l2) : 0.015f;
        const float m = (o.r_ext / 16.5f) * (o.r_ext / 16.5f);
        o.inv_m = 1.0f / m;
        o.inv_i = 1.0f / (0.34f * m * o.r_ext * o.r_ext);
        o.color_idx = static_cast<uint8_t>(color_idx % 6);
        o.tier_idx = tier_idx;
        o.theta = (Rand01() - 0.5f) * 1.25f;
        o.UpdateVertices();
        sleeping_ = false;
        sleep_frames_ = 0;
        return true;
    }

    // Spawn stars in an airy upper-to-mid crescent and pre-settle slightly or drop naturally
    void ScatterAndPreSettle(bool pre_settle_bottom = true) {
        static constexpr float kSpawnX[kMaxStars] = {-62, -31, -4, 25, 57, -45, 7, 45, -16};
        static constexpr float kSpawnY[kMaxStars] = {-8, -32, -6, -36, -10, 22, 26, 20, -54};
        static constexpr float kSpawnTh[kMaxStars] = {0.32f, -0.48f, 0.75f, -0.25f, 0.55f, -0.62f, 0.18f, -0.40f, 0.12f};
        for (int i = 0; i < count; ++i) {
            b[i].x = kSpawnX[i];
            b[i].y = kSpawnY[i];
            b[i].vx = 0.0f;
            b[i].vy = 0.0f;
            b[i].theta = kSpawnTh[i];
            b[i].omega = 0.0f;
            b[i].UpdateVertices();
        }
        sleeping_ = false;
        sleep_frames_ = 0;
        if (pre_settle_bottom) {
            for (int k = 0; k < 38; ++k) {
                Step(1.0f / 30.0f, 0.0f, 1.0f, false);
            }
        }
    }

    void WakeUp() {
        sleeping_ = false;
        sleep_frames_ = 0;
        stats.sleeping = false;
    }

    void ApplyKick(float kx, float ky) {
        const float mag = std::hypot(kx, ky);
        if (mag < 1.0f) return;
        WakeUp();
        stats.impulses++;
        for (int i = 0; i < count; ++i) {
            const float s = 0.72f + 0.56f * Rand01();
            b[i].vx += kx * s + (Rand01() - 0.5f) * 0.42f * mag;
            b[i].vy += ky * s + (Rand01() - 0.5f) * 0.42f * mag;
            b[i].omega += (Rand01() - 0.5f) * std::min(11.0f, mag * 0.032f);
        }
    }

    // Returns true if physics ran (false if sleeping cleanly at rest!)
    bool Step(float dt, float gx_g, float gy_g, bool deadzone) {
        dt = std::clamp(dt, 0.001f, 0.050f);
        const float dg = std::hypot(gx_g - sleep_gx_, gy_g - sleep_gy_);
        if (sleeping_) {
            if (!deadzone && dg > 0.038f) {
                WakeUp();
            } else {
                stats.sleeping = true;
                return false;
            }
        }

        stats.steps++;
        const float ax = deadzone ? 0.0f : gx_g * gravity_px;
        const float ay = deadzone ? 0.0f : gy_g * gravity_px;
        const float h = dt / static_cast<float>(substeps);
        const float air = std::max(0.0f, 1.0f - air_damp_per_s * h);
        const float ang_retain = std::pow(ang_damp_60hz, 60.0f * h);

        for (int s = 0; s < substeps; ++s) {
            for (int i = 0; i < count; ++i) {
                PentagramBody& o = b[i];
                o.vx = (o.vx + ax * h) * air;
                o.vy = (o.vy + ay * h) * air;
                o.omega *= ang_retain;
                const float sp2 = o.vx * o.vx + o.vy * o.vy;
                if (sp2 > max_speed * max_speed) {
                    const float scale = max_speed / std::sqrt(sp2);
                    o.vx *= scale;
                    o.vy *= scale;
                }
                o.omega = std::clamp(o.omega, -max_omega, max_omega);
                o.x += o.vx * h;
                o.y += o.vy * h;
                o.theta += o.omega * h;
                o.UpdateVertices();
            }

            SolveWallContacts();
            SolveStarPairContacts();
        }

        if (deadzone) {
            for (int i = 0; i < count; ++i) {
                b[i].vx *= 0.85f;
                b[i].vy *= 0.85f;
                b[i].omega *= 0.82f;
            }
        }

        AuditAndCheckSleep(gx_g, gy_g);
        return true;
    }

private:
    uint32_t rng_ = 0x85EBCA6Bu;
    bool sleeping_ = false;
    int sleep_frames_ = 0;
    float sleep_gx_ = 0.0f, sleep_gy_ = 1.0f;

    static inline void ClosestOnSegFast(float px, float py, float ax, float ay, float bx, float by,
                                        float inv_l2, float& qx, float& qy) {
        const float abx = bx - ax, aby = by - ay;
        const float t = std::clamp(((px - ax) * abx + (py - ay) * aby) * inv_l2, 0.0f, 1.0f);
        qx = ax + t * abx;
        qy = ay + t * aby;
    }

    void SolveWallContacts() {
        for (int i = 0; i < count; ++i) {
            PentagramBody& o = b[i];
            const float lim = wall_r - o.r_tip;
            const float lim2 = lim * lim;
            for (int k = 0; k < 5; ++k) {
                const float tx = o.vx_poly[2 * k];
                const float ty = o.vy_poly[2 * k];
                const float d2 = tx * tx + ty * ty;
                if (d2 <= lim2 || d2 < 1e-8f) continue;
                const float d = std::sqrt(d2);
                const float nx = -tx / d, ny = -ty / d; // inward normal
                const float pen = d - lim;
                const float cx = tx - o.r_tip * nx;
                const float cy = ty - o.r_tip * ny;
                const float rx = cx - o.x, ry = cy - o.y;
                const float rn = rx * ny - ry * nx;
                const float kn = o.inv_m + rn * rn * o.inv_i;
                if (kn < 1e-7f) continue;

                const float corr = 0.80f * pen / kn;
                o.x += o.inv_m * corr * nx;
                o.y += o.inv_m * corr * ny;
                o.theta += o.inv_i * rn * corr;
                o.UpdateVertices();

                const float vcx = o.vx - o.omega * ry;
                const float vcy = o.vy + o.omega * rx;
                const float vn = vcx * nx + vcy * ny;
                if (vn < 0.0f) {
                    const float e = (-vn > rest_vel_thresh) ? restitution : 0.0f;
                    const float jn = -(1.0f + e) * vn / kn;
                    const float tan_x = -ny, tan_y = nx;
                    const float vt = vcx * tan_x + vcy * tan_y;
                    const float rt = rx * tan_y - ry * tan_x;
                    const float kt = o.inv_m + rt * rt * o.inv_i;
                    const float jt = std::clamp(-vt / std::max(kt, 1e-7f), -mu_wall * jn, mu_wall * jn);
                    const float jx = jn * nx + jt * tan_x;
                    const float jy = jn * ny + jt * tan_y;
                    o.vx += jx * o.inv_m;
                    o.vy += jy * o.inv_m;
                    o.omega += (rx * jy - ry * jx) * o.inv_i;
                }
            }
        }
    }

    void ApplyPairContact(PentagramBody& a, PentagramBody& b_body,
                          float cx, float cy, float nx, float ny, float pen) {
        // Normal (nx, ny) points from B toward A
        const float rax = cx - a.x, ray = cy - a.y;
        const float rbx = cx - b_body.x, rby = cy - b_body.y;
        const float rn_a = rax * ny - ray * nx;
        const float rn_b = rbx * ny - rby * nx;
        const float kn = a.inv_m + b_body.inv_m + rn_a * rn_a * a.inv_i + rn_b * rn_b * b_body.inv_i;
        if (kn < 1e-7f) return;

        const float corr = 0.68f * std::max(0.0f, pen - 0.04f) / kn;
        if (corr > 0.0f) {
            a.x += a.inv_m * corr * nx;
            a.y += a.inv_m * corr * ny;
            a.theta += a.inv_i * rn_a * corr;
            b_body.x -= b_body.inv_m * corr * nx;
            b_body.y -= b_body.inv_m * corr * ny;
            b_body.theta -= b_body.inv_i * rn_b * corr;
            a.UpdateVertices();
            b_body.UpdateVertices();
        }

        const float vax = a.vx - a.omega * ray;
        const float vay = a.vy + a.omega * rax;
        const float vbx = b_body.vx - b_body.omega * rby;
        const float vby = b_body.vy + b_body.omega * rbx;
        const float rvx = vax - vbx, rvy = vay - vby;
        const float vn = rvx * nx + rvy * ny;
        if (vn < 0.0f) {
            const float e = (-vn > rest_vel_thresh) ? restitution : 0.0f;
            const float jn = -(1.0f + e) * vn / kn;
            const float tx = -ny, ty = nx;
            const float vt = rvx * tx + rvy * ty;
            const float rt_a = rax * ty - ray * tx;
            const float rt_b = rbx * ty - rby * tx;
            const float kt = a.inv_m + b_body.inv_m + rt_a * rt_a * a.inv_i + rt_b * rt_b * b_body.inv_i;
            const float jt = std::clamp(-vt / std::max(kt, 1e-7f), -mu_star * jn, mu_star * jn);
            const float jx = jn * nx + jt * tx;
            const float jy = jn * ny + jt * ty;
            a.vx += jx * a.inv_m;
            a.vy += jy * a.inv_m;
            a.omega += (rax * jy - ray * jx) * a.inv_i;
            b_body.vx -= jx * b_body.inv_m;
            b_body.vy -= jy * b_body.inv_m;
            b_body.omega -= (rbx * jy - rby * jx) * b_body.inv_i;
        }
    }

    void SolveStarPairContacts() {
        for (int i = 0; i < count; ++i) {
            for (int j = i + 1; j < count; ++j) {
                PentagramBody& a = b[i];
                PentagramBody& q = b[j];
                const float dxc = a.x - q.x, dyc = a.y - q.y;
                const float max_r = a.r_ext + q.r_ext;
                const float dc2 = dxc * dxc + dyc * dyc;
                if (dc2 >= max_r * max_r) continue;

                const float r_sum = a.r_tip + q.r_tip;
                const float r_sum2 = r_sum * r_sum;

                // 1) Inscribed core-core guard (prevents deep center tunneling & coincident centers on violent shake)
                const float core_a = a.r_val_skel + a.r_tip;
                const float core_q = q.r_val_skel + q.r_tip;
                const float core_sum = core_a + core_q;
                if (dc2 < core_sum * core_sum) {
                    const float dc = (dc2 > 1e-7f) ? std::sqrt(dc2) : 0.0f;
                    const float nx = (dc > 0.0f) ? (dxc / dc) : 1.0f;
                    const float ny = (dc > 0.0f) ? (dyc / dc) : 0.0f;
                    ApplyPairContact(a, q, q.x + nx * core_q, q.y + ny * core_q, nx, ny, core_sum - dc);
                }

                // 2) Star A's 5 rounded tips vs Star Q's 10 concave V-valley edges
                const float reach_q2 = (q.r_ext + a.r_tip) * (q.r_ext + a.r_tip);
                for (int k = 0; k < 5; ++k) {
                    const float ptx = a.vx_poly[2 * k], pty = a.vy_poly[2 * k];
                    const float tdqx = ptx - q.x, tdqy = pty - q.y;
                    if (tdqx * tdqx + tdqy * tdqy >= reach_q2) continue;
                    float best_d2 = r_sum2;
                    float bqx = 0.0f, bqy = 0.0f;
                    bool hit = false;
                    for (int e = 0; e < 10; ++e) {
                        const int e_next = (e == 9) ? 0 : (e + 1);
                        float qx, qy;
                        ClosestOnSegFast(ptx, pty, q.vx_poly[e], q.vy_poly[e], q.vx_poly[e_next], q.vy_poly[e_next], q.inv_seg_len2, qx, qy);
                        const float d2 = (ptx - qx) * (ptx - qx) + (pty - qy) * (pty - qy);
                        if (d2 < best_d2) {
                            best_d2 = d2;
                            bqx = qx;
                            bqy = qy;
                            hit = true;
                        }
                    }
                    if (hit) {
                        const float d = std::sqrt(best_d2);
                        float nx, ny;
                        if (d > 1e-4f) {
                            nx = (ptx - bqx) / d;
                            ny = (pty - bqy) / d;
                            if (nx * (ptx - q.x) + ny * (pty - q.y) < -2.0f) {
                                nx = -nx;
                                ny = -ny;
                            }
                        } else {
                            const float cd = std::max(1e-4f, std::hypot(ptx - q.x, pty - q.y));
                            nx = (ptx - q.x) / cd;
                            ny = (pty - q.y) / cd;
                        }
                        ApplyPairContact(a, q, bqx + nx * q.r_tip, bqy + ny * q.r_tip, nx, ny, r_sum - d);
                    }
                }

                // 3) Symmetric: Star Q's 5 rounded tips vs Star A's 10 concave V-valley edges
                const float reach_a2 = (a.r_ext + q.r_tip) * (a.r_ext + q.r_tip);
                for (int k = 0; k < 5; ++k) {
                    const float ptx = q.vx_poly[2 * k], pty = q.vy_poly[2 * k];
                    const float tdax = ptx - a.x, tday = pty - a.y;
                    if (tdax * tdax + tday * tday >= reach_a2) continue;
                    float best_d2 = r_sum2;
                    float bqx = 0.0f, bqy = 0.0f;
                    bool hit = false;
                    for (int e = 0; e < 10; ++e) {
                        const int e_next = (e == 9) ? 0 : (e + 1);
                        float qx, qy;
                        ClosestOnSegFast(ptx, pty, a.vx_poly[e], a.vy_poly[e], a.vx_poly[e_next], a.vy_poly[e_next], a.inv_seg_len2, qx, qy);
                        const float d2 = (ptx - qx) * (ptx - qx) + (pty - qy) * (pty - qy);
                        if (d2 < best_d2) {
                            best_d2 = d2;
                            bqx = qx;
                            bqy = qy;
                            hit = true;
                        }
                    }
                    if (hit) {
                        const float d = std::sqrt(best_d2);
                        float nx, ny;
                        if (d > 1e-4f) {
                            nx = (bqx - ptx) / d;
                            ny = (bqy - pty) / d;
                            if (nx * (a.x - ptx) + ny * (a.y - pty) < -2.0f) {
                                nx = -nx;
                                ny = -ny;
                            }
                        } else {
                            const float cd = std::max(1e-4f, std::hypot(a.x - ptx, a.y - pty));
                            nx = (a.x - ptx) / cd;
                            ny = (a.y - pty) / cd;
                        }
                        ApplyPairContact(a, q, ptx + nx * q.r_tip, pty + ny * q.r_tip, nx, ny, r_sum - d);
                    }
                }
            }
        }
    }

    void AuditAndCheckSleep(float gx_g, float gy_g) {
        constexpr float kTau = 6.283185307f;
        float peak_v = 0.0f;
        float peak_w = 0.0f;
        for (int i = 0; i < count; ++i) {
            PentagramBody& o = b[i];
            if (!std::isfinite(o.x) || !std::isfinite(o.y) || !std::isfinite(o.vx) ||
                !std::isfinite(o.vy) || !std::isfinite(o.theta) || !std::isfinite(o.omega)) {
                o.x = (Rand01() - 0.5f) * 30.0f;
                o.y = -20.0f;
                o.vx = o.vy = o.omega = 0.0f;
                o.theta = 0.0f;
                o.UpdateVertices();
                stats.nan_resets++;
            }
            o.theta = std::fmod(o.theta, kTau);
            const float center_lim = wall_r - o.r_tip;
            const float cd2 = o.x * o.x + o.y * o.y;
            if (cd2 > center_lim * center_lim) {
                const float cd = std::sqrt(cd2);
                o.x *= center_lim / cd;
                o.y *= center_lim / cd;
                o.UpdateVertices();
                stats.oob_fixes++;
            }
            const float sp = std::hypot(o.vx, o.vy);
            if (sp > peak_v) peak_v = sp;
            if (std::abs(o.omega) > peak_w) peak_w = std::abs(o.omega);
        }
        stats.max_speed = peak_v;

        // Resting sleep latch: once all stars settle below sub-pixel motion for 10 frames, sleep cleanly!
        if (peak_v < 3.2f && peak_w < 0.14f) {
            if (++sleep_frames_ >= 10) {
                for (int i = 0; i < count; ++i) {
                    b[i].vx = b[i].vy = b[i].omega = 0.0f;
                }
                sleeping_ = true;
                sleep_gx_ = gx_g;
                sleep_gy_ = gy_g;
            }
        } else {
            sleep_frames_ = 0;
        }
        stats.sleeping = sleeping_;
    }
};

}  // namespace baize_watch
