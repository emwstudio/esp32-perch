#!/usr/bin/env python3
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]

ARDUINO_STUB = r'''
#pragma once
#include <cstdint>
#include <cstddef>
#include <cstdio>
#include <cstring>
class FakeSerial {
public:
    int messages = 0;
    template <typename... Args> void printf(Args...) { messages++; }
    template <typename... Args> void println(Args...) { messages++; }
};
static FakeSerial Serial;
static uint32_t millis() { static uint32_t now = 0; return now += 40; }
'''

HEAP_STUB = r'''
#pragma once
#include <cstdlib>
#define MALLOC_CAP_SPIRAM 1
#define MALLOC_CAP_8BIT 2
static void* heap_caps_malloc(size_t size, uint32_t) { return malloc(size); }
'''

DISPLAY_STUB = r'''
#pragma once
#include <cstdint>
#include <cstddef>
class FakeDisplay {
public:
    int bitmapCalls = 0;
    int16_t bitmapX = -1, bitmapY = -1, bitmapW = -1, bitmapH = -1;
    int fillCalls = 0;
    void fillScreen(uint16_t) { fillCalls++; }
    void fillRect(int16_t, int16_t, int16_t, int16_t, uint16_t) {}
    void drawRect(int16_t, int16_t, int16_t, int16_t, uint16_t) {}
    void drawLine(int16_t, int16_t, int16_t, int16_t, uint16_t) {}
    void drawCircle(int16_t, int16_t, int16_t, uint16_t) {}
    void fillCircle(int16_t, int16_t, int16_t, uint16_t) {}
    void draw16bitRGBBitmap(int16_t x, int16_t y, uint16_t*, int16_t w, int16_t h) {
        bitmapCalls++;
        bitmapX = x; bitmapY = y; bitmapW = w; bitmapH = h;
    }
    void setTextSize(uint8_t) {}
    void setTextColor(uint16_t, uint16_t) {}
    void setCursor(int16_t, int16_t) {}
    void print(const char*) {}
};
static FakeDisplay s_display;
static FakeDisplay& displayGfx() { return s_display; }
static int canvasX = -1, canvasY = -1, canvasW = -1, canvasH = -1, canvasFlushes = 0;
class PsramCanvas : public FakeDisplay {
public:
    PsramCanvas(int16_t w, int16_t h, int16_t x, int16_t y) {
        canvasW = w; canvasH = h; canvasX = x; canvasY = y;
    }
    bool begin(int = 0) { return true; }
    void flush() { canvasFlushes++; }
};
constexpr uint16_t RGB565_BLACK = 0x0000;
constexpr uint16_t RGB565_WHITE = 0xFFFF;
constexpr uint16_t RGB565_YELLOW = 0xFD20;
constexpr uint16_t rgb565(uint8_t r, uint8_t g, uint8_t b) {
    return ((uint16_t)(r & 0xF8) << 8) | ((uint16_t)(g & 0xFC) << 3) | (b >> 3);
}
'''

TEST_SOURCE = r'''
#include <cstring>
#include <iostream>
#include <string>
#include <vector>
#include "src/result_ui.cpp"
#include "src/radar_ui.cpp"

static std::vector<std::string> texts;
static int stickerReads = 0;
static int galaxyCalls = 0;
static int galaxyX = -1, galaxyY = -1, galaxyW = -1, galaxyH = -1;

int uiTextWidth(const char* text, uint8_t size) {
    if (strstr(text, "FAIL")) return 0;
    int codepoints = 0;
    for (const uint8_t* p = (const uint8_t*)text; *p; p++) {
        if ((*p & 0xC0) != 0x80) codepoints++;
    }
    return codepoints * 6 * size;
}
void uiDrawText(int16_t, int16_t, uint8_t, uint16_t, uint16_t, const char* text) {
    texts.emplace_back(text);
}
bool cacheReadSticker(const char*, uint16_t* output, size_t pixels) {
    stickerReads++;
    for (size_t i = 0; i < pixels; i++) output[i] = 0x1234;
    return true;
}
void galaxyInit(int x, int y, int w, int h) {
    galaxyCalls++;
    galaxyX = x; galaxyY = y; galaxyW = w; galaxyH = h;
}
void galaxyReset() {}
void galaxyFrame() {}

static int failures = 0;
static void expect(bool condition, const char* message) {
    if (!condition) {
        std::cerr << "FAIL: " << message << "\n";
        failures++;
    }
}
static bool hasText(const char* wanted) {
    for (const auto& text : texts) if (text.find(wanted) != std::string::npos) return true;
    return false;
}
static CacheEntry swinhoe() {
    CacheEntry entry{};
    strcpy(entry.zh, "暗绿绣眼鸟");
    strcpy(entry.en, "Zosterops simplex");
    strcpy(entry.scientific, "Zosterops simplex");
    strcpy(entry.authority, "Swinhoe, 1861");
    strcpy(entry.length, "约11厘米");
    strcpy(entry.mass, "约11克");
    strcpy(entry.months, "4月、10–12月记录最多（北半球）");
    strcpy(entry.places, "中国、美国、新加坡记录较多");
    strcpy(entry.stickerCredit, "Bird Album / huashu-bird-sticker, CC BY 4.0");
    strcpy(entry.dataCredit, "eBird（经GBIF），CC BY 4.0；AVONET；Bird Album");
    entry.speciesIndex = 114;
    entry.hasSticker = true;
    return entry;
}

int main() {
    CacheEntry entry = swinhoe();
    resultUiDraw(entry, 0.91f);
    expect(RESULT_HEADER_H == 144, "result header is exactly 144 px");
    expect(RESULT_PANEL_SIZE == 224 && RESULT_PANEL_Y == 152, "panels are 224x224 below the header");
    expect(stickerReads == 1 && s_display.bitmapCalls >= 1, "cached sticker is read and drawn");
    expect(s_display.bitmapX == 12 && s_display.bitmapY == 152
           && s_display.bitmapW == 224 && s_display.bitmapH == 224,
           "left sticker occupies its own bounded panel");
    expect(galaxyCalls == 1 && galaxyX == 244 && galaxyY == 152 && galaxyW == 224 && galaxyH == 224,
           "single-species galaxy occupies the right panel");
    expect(hasText("暗绿绣眼鸟") && hasText("Zosterops simplex") && hasText("Swinhoe, 1861"),
           "Chinese name, scientific name and authority are visible");
    expect(hasText("约11厘米") && hasText("约11克"), "length and mass are visible");
    expect(hasText("4月") && hasText("中国、美国、新加坡"), "record months and places are visible");
    expect(hasText("BirdNET 91%"), "confidence is visible");
    expect(hasText("Bird Album / huashu-bird-sticker"), "sticker attribution is visible");
    expect(hasText("eBird"), "data attribution is visible");
    expect(!hasText("上一只") && !hasText("下一只") && !hasText("模式"), "bottom buttons are removed");

    texts.clear();
    const char* longName = "Pseudopodoces humilis with a deliberately very long scientific name that cannot fit";
    TextFitResult longFit = resultUiText(12, 52, 224, 28, longName, 2, 1, RGB565_WHITE);
    expect(longFit != TextFitResult::FAILED, "long scientific name has a visible bounded fallback");
    for (const auto& text : texts) {
        expect(uiTextWidth(text.c_str(), 1) <= 224, "fitted text never exceeds its field rectangle");
    }
    texts.clear();
    TextFitResult missingFit = resultUiText(12, 52, 224, 28, "", 2, 1, RGB565_WHITE);
    expect(missingFit == TextFitResult::MISSING && hasText("暂无资料"), "missing metadata is visibly marked");
    texts.clear();
    TextFitResult failedFit = resultUiText(12, 52, 224, 28, "FAIL", 2, 1, RGB565_WHITE);
    expect(failedFit == TextFitResult::FAILED && Serial.messages > 0,
           "text measurement failure is returned to the caller and logged");

    texts.clear();
    galaxyCalls = 0;
    stickerReads = 0;
    entry.hasSticker = false;
    entry.speciesIndex = -1;
    resultUiDraw(entry, 0.88f);
    expect(galaxyCalls == 0 && hasText("暂无合成音"), "unsupported synthesis has an explicit empty state");
    expect(hasText("暂无贴纸"), "missing sticker has an explicit empty state");

    texts.clear();
    canvasFlushes = 0;
    RadarState radar{RadarPhase::AI, 2, 5, 0.72f, 42};
    radarUiDraw(radar);
    expect(canvasW == 360 && canvasH == 360 && canvasX == 60 && canvasY == 60,
           "radar uses a bounded off-screen canvas");
    expect(canvasFlushes > 0, "radar scan is rendered");
    expect(hasText("AI") && hasText("W2/5") && hasText("MAX 72%"),
           "radar shows phase, current window and best confidence");
    expect(!hasText("FLIGHT") && !hasText("AIRPORT") && !hasText("RUNWAY"),
           "radar contains no plane-specific labels");

    if (failures == 0) std::cout << "BirdNET UI checks passed\n";
    return failures == 0 ? 0 : 1;
}
'''


def main():
    with tempfile.TemporaryDirectory(prefix="birdnet-ui-test-") as tmp:
        tmp_path = pathlib.Path(tmp)
        (tmp_path / "Arduino.h").write_text(ARDUINO_STUB, encoding="utf-8")
        (tmp_path / "esp_heap_caps.h").write_text(HEAP_STUB, encoding="utf-8")
        (tmp_path / "display.h").write_text(DISPLAY_STUB, encoding="utf-8")
        source = tmp_path / "test.cpp"
        source.write_text(TEST_SOURCE, encoding="utf-8")
        binary = tmp_path / "test"
        subprocess.run([
            "c++", "-std=c++17", "-I", str(tmp_path), "-I", str(ROOT / "include"),
            "-I", str(ROOT), str(source), "-o", str(binary)
        ], check=True)
        subprocess.run([str(binary)], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
