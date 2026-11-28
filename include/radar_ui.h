#pragma once

#include <stdint.h>

enum class RadarPhase : uint8_t {
    STBY,
    LISTEN,
    REC,
    AI,
};

struct RadarState {
    RadarPhase phase = RadarPhase::STBY;
    uint8_t window = 0;
    uint8_t maxWindows = 5;
    float bestConfidence = 0.0f;
    uint32_t frame = 0;
    const char* detail = nullptr;
};

void radarUiReset();
void radarUiDraw(const RadarState& state);
