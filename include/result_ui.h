#pragma once

#include <stdint.h>

#include "bird_cache.h"

constexpr int16_t RESULT_HEADER_H = 144;
constexpr int16_t RESULT_PANEL_SIZE = 224;
constexpr int16_t RESULT_PANEL_Y = 152;
constexpr int16_t RESULT_LEFT_X = 12;
constexpr int16_t RESULT_RIGHT_X = 244;

enum class TextFitResult : uint8_t {
    OK,
    SHRUNK,
    ELLIPSIZED,
    MISSING,
    FAILED,
};

TextFitResult resultUiText(int16_t x, int16_t y, int16_t width, int16_t height,
                           const char* text, uint8_t maxSize, uint8_t minSize,
                           uint16_t color);
void resultUiDraw(const CacheEntry& entry, float confidence, const char* status = nullptr);
