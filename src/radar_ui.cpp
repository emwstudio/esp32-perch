#include "radar_ui.h"

#include <Arduino.h>
#include <math.h>
#include <stdio.h>

#include "display.h"
#include "ui.h"

namespace {
PsramCanvas* s_canvas = nullptr;
bool s_canvasFailed = false;
RadarPhase s_lastPhase = RadarPhase::STBY;
uint8_t s_lastWindow = 255;
int s_lastPercent = -1;
bool s_textDirty = true;

const uint16_t R_BG = RGB565_BLACK;
const uint16_t R_TEXT = RGB565_WHITE;
const uint16_t R_ACCENT = RGB565_YELLOW;
const uint16_t C_GRID = rgb565(52, 52, 58);

const char* phaseName(RadarPhase phase) {
    switch (phase) {
        case RadarPhase::LISTEN: return "LISTEN";
        case RadarPhase::REC: return "REC";
        case RadarPhase::AI: return "AI";
        default: return "STBY";
    }
}

const char* phaseHint(RadarPhase phase) {
    switch (phase) {
        case RadarPhase::LISTEN: return "上传中";
        case RadarPhase::REC: return "录音中";
        case RadarPhase::AI: return "识别中";
        default: return "GPIO18 开始";
    }
}

uint16_t sweepColor(int index) {
    const int level = 220 - index * 4;
    return rgb565(level > 0 ? level : 0, level > 0 ? level * 2 / 5 : 0, 0);
}
}

void radarUiReset() {
    displayGfx().fillScreen(R_BG);
    s_lastPhase = RadarPhase::STBY;
    s_lastWindow = 255;
    s_lastPercent = -1;
    s_textDirty = true;
}

void radarUiDraw(const RadarState& state) {
    if (!s_canvas && !s_canvasFailed) {
        s_canvas = new PsramCanvas(360, 360, 60, 60);
        if (!s_canvas || !s_canvas->begin()) {
            delete s_canvas;
            s_canvas = nullptr;
            s_canvasFailed = true;
            Serial.println("radar: canvas allocation failed");
        }
        displayGfx().fillScreen(R_BG);
    }

    const int percent = (int)(state.bestConfidence * 100.0f + 0.5f);
    const bool phaseChanged = s_textDirty || state.phase != s_lastPhase;
    const bool statsChanged = s_textDirty || state.window != s_lastWindow || percent != s_lastPercent;
    if (s_textDirty) uiDrawText(16, 12, 3, R_ACCENT, R_BG, "听声识鸟");
    if (phaseChanged) {
        uiDrawText(374, 24, 2, R_TEXT, R_BG, phaseName(state.phase));
        uiDrawText(300, 438, 1, R_TEXT, R_BG, state.detail ? state.detail : phaseHint(state.phase));
    }
    if (!s_canvas) {
        uiDrawText(120, 220, 2, R_TEXT, R_BG, "雷达缓冲区不足");
        return;
    }

    s_canvas->fillScreen(R_BG);
    constexpr int cx = 180;
    constexpr int cy = 180;
    for (int radius = 56; radius <= 168; radius += 56) {
        s_canvas->drawCircle(cx, cy, radius, C_GRID);
    }
    s_canvas->drawLine(cx - 168, cy, cx + 168, cy, C_GRID);
    s_canvas->drawLine(cx, cy - 168, cx, cy + 168, C_GRID);

    for (int degrees = 0; degrees < 360; degrees += 30) {
        const float angle = degrees * (3.14159265f / 180.0f);
        const int x0 = cx + (int)(158 * cosf(angle));
        const int y0 = cy + (int)(158 * sinf(angle));
        const int x1 = cx + (int)(168 * cosf(angle));
        const int y1 = cy + (int)(168 * sinf(angle));
        s_canvas->drawLine(x0, y0, x1, y1, C_GRID);
    }

    const float sweep = state.frame * 0.225f;
    for (int i = 0; i < 48; i++) {
        const float angle = sweep - i * 0.018f;
        s_canvas->drawLine(cx, cy, cx + (int)(166 * cosf(angle)),
                           cy + (int)(166 * sinf(angle)), sweepColor(i));
    }

    if (state.bestConfidence > 0.0f) {
        const int tx = cx + 72;
        const int ty = cy - 48;
        const uint16_t color = state.bestConfidence >= 0.65f ? R_ACCENT : R_TEXT;
        s_canvas->fillCircle(tx, ty, 4, color);
        s_canvas->drawCircle(tx, ty, 9, color);
        s_canvas->drawLine(tx - 8, ty - 2, tx, ty - 7, color);
        s_canvas->drawLine(tx, ty - 7, tx + 8, ty - 2, color);
    }
    s_canvas->flush();

    if (statsChanged) {
        char window[20];
        snprintf(window, sizeof(window), "W%u/%u", state.window, state.maxWindows);
        char best[24];
        snprintf(best, sizeof(best), "MAX %d%%", percent);
        uiDrawText(16, 438, 1, R_TEXT, R_BG, window);
        uiDrawText(116, 438, 1, R_TEXT, R_BG, best);
    }
    s_lastPhase = state.phase;
    s_lastWindow = state.window;
    s_lastPercent = percent;
    s_textDirty = false;
}
