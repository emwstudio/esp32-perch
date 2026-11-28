#!/usr/bin/env python3
import os
import pathlib
import subprocess
import tempfile

from verify_ui_readouts import HEAP_STUB

ROOT = pathlib.Path(__file__).resolve().parents[1]

ARDUINO_STUB = r'''
#pragma once
#include <cstdint>
#include <cstddef>
class FakeSerial {
public:
    template <typename... Args> void printf(Args...) {}
    template <typename... Args> void print(Args...) {}
    template <typename... Args> void println(Args...) {}
};
static FakeSerial Serial;
static void delay(uint32_t) {}
'''

SDFAT_STUB = r'''
#pragma once
#include <cstdint>
#include <cstddef>
#define O_READ 0
#define SD_SCK_MHZ(mhz) (mhz)
class FsFile {
public:
    FsFile() = default;
    explicit operator bool() const { return false; }
    bool seek(uint32_t) { return false; }
    int read(void*, size_t) { return 0; }
    void close() {}
    uint32_t fileSize() const { return 0; }
};
class FakeCard {
public:
    uint8_t errorCode() const { return 0; }
    uint8_t errorData() const { return 0; }
};
class SdFs {
public:
    bool begin(int, int) { return false; }
    FsFile open(const char*, int) { return FsFile(); }
    bool exists(const char*) const { return false; }
    FakeCard* card() { return &card_; }
private:
    FakeCard card_;
};
'''

SPI_STUB = r'''
#pragma once
class SPIClass {
public:
    template <typename... Args> void begin(Args...) {}
};
static SPIClass SPI;
'''

BOARD_STUB = r'''
#pragma once
#include <cstdint>
namespace board {
constexpr int8_t SD_SCK = 2;
constexpr int8_t SD_MISO = 3;
constexpr int8_t SD_MOSI = 1;
constexpr int8_t SD_CS = 41;
}
'''

DISPLAY_STUB = r'''
#pragma once
#include <cstdint>
class FakeDisplay {
public:
    int bitmapCalls = 0;
    int16_t bitmapX = -1;
    int16_t bitmapY = -1;
    int16_t bitmapW = -1;
    int16_t bitmapH = -1;
    void draw16bitRGBBitmap(int16_t x, int16_t y, uint16_t*, int16_t w, int16_t h) {
        bitmapCalls++;
        bitmapX = x;
        bitmapY = y;
        bitmapW = w;
        bitmapH = h;
    }
};
FakeDisplay& displayGfx();
'''

TEST_SOURCE = r'''
#include "src/chinese_text.cpp"
#include <iostream>

static FakeDisplay s_display;
FakeDisplay& displayGfx() { return s_display; }
SdFs s_sdfat;
void sdLock() {}
void sdUnlock() {}

int main() {
    FT_Library library;
    FT_Face face;
    if (FT_Init_FreeType(&library) || FT_New_Face(library, "assets/fonts/NotoSansSC.ttf", 0, &face)) {
        std::cerr << "cannot initialize FreeType\n";
        return 2;
    }
    s_library = library;
    s_face = face;
    s_ready = true;

    chineseTextDrawBuffer(s_pixels, 480, 64, 12, 8, 2, 0xFFFF, 0x18E3, "标题");
    chineseTextDraw(20, 394, 2, 0xFFFF, 0x0000, "模式");
    if (s_display.bitmapCalls != 1 || s_display.bitmapX != 20 || s_display.bitmapY != 394) {
        std::cerr << "FAIL: direct text must render from a local buffer at the screen coordinates\n";
        return 1;
    }
    std::cout << "Chinese text buffer checks passed\n";
    FT_Done_Face(face);
    FT_Done_FreeType(library);
    s_face = nullptr;
    s_library = nullptr;
    s_ready = false;
    return 0;
}
'''


def main():
    with tempfile.TemporaryDirectory(prefix="lyrebird-font-test-") as tmp:
        tmp_path = pathlib.Path(tmp)
        (tmp_path / "Arduino.h").write_text(ARDUINO_STUB, encoding="utf-8")
        (tmp_path / "SdFat.h").write_text(SDFAT_STUB, encoding="utf-8")
        (tmp_path / "SPI.h").write_text(SPI_STUB, encoding="utf-8")
        (tmp_path / "board_config.h").write_text(BOARD_STUB, encoding="utf-8")
        (tmp_path / "display.h").write_text(DISPLAY_STUB, encoding="utf-8")
        (tmp_path / "esp_heap_caps.h").write_text(HEAP_STUB, encoding="utf-8")
        source = tmp_path / "test.cpp"
        source.write_text(TEST_SOURCE, encoding="utf-8")
        binary = tmp_path / "test"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "freetype2"], text=True).split()
        subprocess.run([
            "c++", "-std=c++17", "-I", str(tmp_path), "-I", str(ROOT / "include"),
            "-I", str(ROOT), str(source), "-o", str(binary), *flags
        ], check=True)
        env = dict(os.environ)
        env["DYLD_FALLBACK_LIBRARY_PATH"] = "/opt/homebrew/lib"
        subprocess.run([str(binary)], cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    main()
