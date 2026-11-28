#include "result_ui.h"

#include <Arduino.h>
#include <esp_heap_caps.h>
#include <stdio.h>
#include <string.h>

#include "display.h"
#include "galaxy.h"
#include "ui.h"

namespace {
const uint16_t C_BG = RGB565_BLACK;
const uint16_t C_TEXT = RGB565_WHITE;
const uint16_t C_ACCENT = RGB565_YELLOW;
const uint16_t C_RULE = rgb565(72, 72, 80);

void panelFrame(int16_t x, int16_t y) {
    displayGfx().fillRect(x, y, RESULT_PANEL_SIZE, 2, C_RULE);
    displayGfx().fillRect(x, y + RESULT_PANEL_SIZE - 2, RESULT_PANEL_SIZE, 2, C_RULE);
    displayGfx().fillRect(x, y, 2, RESULT_PANEL_SIZE, C_RULE);
    displayGfx().fillRect(x + RESULT_PANEL_SIZE - 2, y, 2, RESULT_PANEL_SIZE, C_RULE);
}

void panelMessage(int16_t x, const char* text) {
    resultUiText(x + 8, RESULT_PANEL_Y + 96, RESULT_PANEL_SIZE - 16, 32,
                 text, 2, 1, C_TEXT);
}
}

TextFitResult resultUiText(int16_t x, int16_t y, int16_t width, int16_t height,
                           const char* text, uint8_t maxSize, uint8_t minSize,
                           uint16_t color) {
    const bool missing = !text || !*text;
    if (missing) text = "暂无资料";
    char candidate[192];
    snprintf(candidate, sizeof(candidate), "%s", text);

    for (int size = maxSize; size >= (int)minSize; size--) {
        const int measured = uiTextWidth(candidate, (uint8_t)size);
        if (measured > 0 && measured <= width && size * 14 <= height) {
            uiDrawText(x, y, (uint8_t)size, color, C_BG, candidate);
            if (missing) return TextFitResult::MISSING;
            return size == maxSize ? TextFitResult::OK : TextFitResult::SHRUNK;
        }
    }

    char truncated[192];
    snprintf(truncated, sizeof(truncated), "%s", candidate);
    while (uiTextWidth(candidate, minSize) > 0 && *truncated) {
        size_t cut = strlen(truncated);
        do {
            cut--;
        } while (cut > 0 && (((uint8_t)truncated[cut] & 0xC0) == 0x80));
        truncated[cut] = 0;
        snprintf(candidate, sizeof(candidate), "%s...", truncated);
        const int measured = uiTextWidth(candidate, minSize);
        if (measured > 0 && measured <= width && minSize * 14 <= height) {
            uiDrawText(x, y, minSize, color, C_BG, candidate);
            return missing ? TextFitResult::MISSING : TextFitResult::ELLIPSIZED;
        }
    }

    snprintf(candidate, sizeof(candidate), "暂无资料");
    const int fallbackWidth = uiTextWidth(candidate, minSize);
    if (fallbackWidth > 0 && fallbackWidth <= width && minSize * 14 <= height) {
        uiDrawText(x, y, minSize, color, C_BG, candidate);
    }
    Serial.printf("result: text fallback failed at (%d,%d), field %dx%d\n",
                  x, y, width, height);
    return TextFitResult::FAILED;
}

void resultUiDraw(const CacheEntry& entry, float confidence, const char* status) {
    displayGfx().fillScreen(C_BG);
    displayGfx().fillRect(0, RESULT_HEADER_H - 2, 480, 2, C_ACCENT);

    resultUiText(12, 4, 224, 44, entry.zh, 3, 1, C_ACCENT);
    resultUiText(12, 52, 224, 32, entry.scientific, 2, 1, C_TEXT);
    resultUiText(12, 84, 224, 28, entry.authority, 2, 1, C_TEXT);
    char dimensions[56];
    snprintf(dimensions, sizeof(dimensions), "%s  %s", entry.length, entry.mass);
    resultUiText(244, 12, 224, 36, dimensions, 2, 1, C_TEXT);
    resultUiText(244, 52, 224, 32, entry.months, 2, 1, C_TEXT);
    resultUiText(244, 84, 224, 28, entry.places, 2, 1, C_TEXT);

    char score[40];
    snprintf(score, sizeof(score), "BirdNET %.0f%%", confidence * 100.0f);
    resultUiText(12, 116, 224, 20, score, 1, 1, C_TEXT);
    resultUiText(244, 116, 224, 20, entry.hasSticker ? "贴纸已配对" : "资料降级",
                 1, 1, C_TEXT);

    panelFrame(RESULT_LEFT_X, RESULT_PANEL_Y);
    panelFrame(RESULT_RIGHT_X, RESULT_PANEL_Y);

    if (entry.hasSticker) {
        uint16_t* pixels = (uint16_t*)heap_caps_malloc(
            CACHE_STICKER_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (pixels && cacheReadSticker(entry.scientific, pixels, RESULT_PANEL_SIZE * RESULT_PANEL_SIZE)) {
            displayGfx().draw16bitRGBBitmap(RESULT_LEFT_X, RESULT_PANEL_Y, pixels,
                                            RESULT_PANEL_SIZE, RESULT_PANEL_SIZE);
        } else {
            panelMessage(RESULT_LEFT_X, "贴纸读取失败");
        }
        free(pixels);
    } else {
        panelMessage(RESULT_LEFT_X, "暂无贴纸");
    }

    const bool hasSynthesis = confidence >= 0.65f && entry.speciesIndex >= 0;
    if (hasSynthesis) {
        galaxyInit(RESULT_RIGHT_X, RESULT_PANEL_Y, RESULT_PANEL_SIZE, RESULT_PANEL_SIZE);
        galaxyReset();
    } else {
        panelMessage(RESULT_RIGHT_X, "暂无合成音");
    }

    resultUiText(12, 388, 456, 16, status ? status : (entry.hasSticker ? "资料已缓存" : "资料降级"),
                 1, 1, C_TEXT);
    resultUiText(12, 408, 456, 16, entry.stickerCredit, 1, 1, C_TEXT);
    resultUiText(12, 428, 456, 16, entry.dataCredit, 1, 1, C_TEXT);
    resultUiText(12, 452, 456, 16, "GPIO18 返回雷达", 1, 1, C_TEXT);
}
