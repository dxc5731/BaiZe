#include "watch_orb_physics.h"

#include <algorithm>
#include <cmath>

namespace baize_watch {
namespace {
constexpr float kBallRadius = 17.0f, kMargin = 3.0f, kRestitution = 0.25f;
constexpr float kRollRadius = kRadius - kBallRadius - kMargin;
constexpr float kDegPerRad = 57.2957795f;
constexpr float kRadPerDeg = 0.0174532925f;

float Length(Point p) { return std::hypot(p.x, p.y); }

float WrapSignedDeg(float deg) {
    deg = std::fmod(deg + 180.0f, 360.0f);
    if (deg < 0.0f) deg += 360.0f;
    return deg - 180.0f;
}

void Rebound(Point& velocity, Point inward) {
    const float normal = velocity.x * inward.x + velocity.y * inward.y;
    if (normal < 0.0f) {
        velocity.x -= (1.0f + kRestitution) * normal * inward.x;
        velocity.y -= (1.0f + kRestitution) * normal * inward.y;
    }
}

void ContainAtRim(Point& position, Point& velocity) {
    const Point delta{position.x - kCenter.x, position.y - kCenter.y};
    const float length = Length(delta);
    if (length <= kRollRadius) return;
    const Point outward{delta.x / length, delta.y / length};
    position = {kCenter.x + kRollRadius * outward.x, kCenter.y + kRollRadius * outward.y};
    Rebound(velocity, {-outward.x, -outward.y});
}
}  // namespace

void OrbPhysics::Reset(Point point) {
    position = point;
    ResetMotion();
    rotation = 0.0f;
}

void OrbPhysics::Freeze() {
    velocity = {};
    ang_vel = 0.0f;
}

void OrbPhysics::ResetMotion() {
    Freeze();
    filtered_ = {};
}

bool OrbPhysics::Step(Point g, float dt, Face face) {
    dt = std::clamp(dt, 0.0f, 0.10f);
    if (dt <= 0.0f) return false;
    const Point old = position;
    const int old_slot = (static_cast<int>(std::lround(rotation / 22.5f)) % 16 + 16) % 16;

    const float filter = 1.0f - std::exp(-dt / 0.115f);
    filtered_.x += filter * (g.x - filtered_.x);
    filtered_.y += filter * (g.y - filtered_.y);
    Point a = filtered_;
    if (Length(a) < 0.055f) a = {};
    const float damping = std::exp(-(Length(a) < 0.055f ? 6.0f : 2.3f) * dt);
    velocity = {(velocity.x + 780.0f * a.x * dt) * damping, (velocity.y + 780.0f * a.y * dt) * damping};
    if (Length(velocity) < 1.3f && Length(a) == 0.0f) {
        velocity = {};
    }

    const int steps = std::max(1, static_cast<int>(std::ceil(dt / 0.016f)));
    for (int i = 0; i < steps; ++i) {
        position.x += velocity.x * dt / steps;
        position.y += velocity.y * dt / steps;
        ContainAtRim(position, velocity);
        if (face == Face::Digital && position.y < 67.0f) {
            position.y = 67.0f;
            Rebound(velocity, {0.0f, 1.0f});
        }
    }

    const float dx = position.x - old.x, dy = position.y - old.y;
    const float traveled = Length({dx, dy});
    const float speed = Length(velocity);

    // 1) True rolling rotation delta: d_theta = d_s / r along rolling direction
    if (traveled > 0.02f) {
        const float dtheta = std::copysign(traveled * kDegPerRad / kBallRadius, dx + 0.4f * dy);
        rotation = WrapSignedDeg(rotation + dtheta);
        if (speed >= 26.0f) {
            ang_vel = std::clamp(dtheta / dt, -540.0f, 540.0f);
        }
    }

    // 2) Roly-Poly Self-Righting (不倒翁微配重回正):
    // When the Jade Tuanzi Orb slows down near rest (`speed < 28 px/s`), apply a gentle
    // bottom-weighted spring-damper torque so BaiZe's little sleeping face wobbles twice
    // and naturally rights itself toward 0 deg upright, then sleeps cleanly at 0 CPU!
    if (speed < 28.0f) {
        rotation = WrapSignedDeg(rotation);
        const float roly_w = std::clamp(1.0f - speed / 28.0f, 0.0f, 1.0f);
        if (std::abs(rotation) > 0.8f || std::abs(ang_vel) > 3.5f) {
            constexpr int kRotSub = 3;
            const float h = dt / kRotSub;
            for (int k = 0; k < kRotSub; ++k) {
                const float torque_acc = (-142.0f * std::sin(rotation * kRadPerDeg) * kDegPerRad - 6.1f * ang_vel) * roly_w;
                ang_vel += torque_acc * h;
                rotation = WrapSignedDeg(rotation + ang_vel * h);
            }
            if (speed < 1.5f && std::abs(rotation) < 1.3f && std::abs(ang_vel) < 4.5f) {
                rotation = 0.0f;
                ang_vel = 0.0f;
            }
        } else if (speed < 1.5f) {
            rotation = 0.0f;
            ang_vel = 0.0f;
        }
    }

    const int new_slot = (static_cast<int>(std::lround(rotation / 22.5f)) % 16 + 16) % 16;
    return std::lround(old.x) != std::lround(position.x) ||
           std::lround(old.y) != std::lround(position.y) ||
           old_slot != new_slot;
}

Point OrbPhysics::SafeSeat(Point near) {
    const auto fits = [](Point p) {
        return std::hypot(std::abs(p.x - kCenter.x) + 36.0f, std::abs(p.y - kCenter.y) + 37.0f) <= kRadius - 3.0f;
    };
    if (fits(near)) return near;
    float inner = 0.0f, outer = 1.0f;
    for (int i = 0; i < 12; ++i) {
        const float fraction = (inner + outer) * 0.5f;
        const Point candidate{kCenter.x + (near.x - kCenter.x) * fraction, kCenter.y + (near.y - kCenter.y) * fraction};
        if (fits(candidate)) inner = fraction;
        else outer = fraction;
    }
    return {kCenter.x + (near.x - kCenter.x) * inner, kCenter.y + (near.y - kCenter.y) * inner};
}
}  // namespace baize_watch
