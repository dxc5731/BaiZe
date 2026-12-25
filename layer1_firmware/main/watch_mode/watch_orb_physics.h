#pragma once

namespace baize_watch {

struct Point {
    float x = 0, y = 0;
};

enum class Face : int { Pink = 0, Digital = 1, Stars = 2 };
inline constexpr int kFaceCount = 3;
inline constexpr int kWidth = 320, kHeight = 240, kRadius = 118;
inline constexpr Point kCenter{160, 120}, kPinkStart{113, 140}, kDigitalSeat{160, 130};

class OrbPhysics {
public:
    Point position = kPinkStart;
    Point velocity{};
    float rotation = 0;  // degrees, 0 = upright cute sleeping face
    float ang_vel = 0;   // deg/s for roly-poly underdamped self-righting
    void Reset(Point point);
    void Freeze();
    void ResetMotion();
    bool Step(Point gravity_g, float dt, Face face);
    static Point SafeSeat(Point near);
private:
    Point filtered_{};
};

}  // namespace baize_watch
