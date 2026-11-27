#include "buttons.h"

#include <Arduino.h>
#include <TouchDrvCSTXXX.hpp>
#include <Wire.h>

#include "board_config.h"

namespace {
constexpr uint32_t DEBOUNCE_MS = 30;

struct LogicalButton {
    bool raw = false;
    bool down = false;
    bool released = false;
    uint32_t rawSince = 0;
    uint32_t downSince = 0;

    void update(uint32_t now, bool pressed) {
        released = false;
        if (pressed != raw) {
            raw = pressed;
            rawSince = now;
        }
        if (down != raw && now - rawSince >= DEBOUNCE_MS) {
            down = raw;
            if (down) downSince = now;
            else released = true;
        }
    }

    bool pressedFor(uint32_t now, uint32_t duration) const {
        return down && now - downSince >= duration;
    }

    bool takeRelease() {
        const bool value = released;
        released = false;
        return value;
    }
};

TouchDrvCST92xx s_touch;
LogicalButton s_zone[3];
bool s_ready = false;
}

void buttonsBegin() {
    s_touch.setPins(board::TP_RST, board::TP_INT);
    s_ready = s_touch.begin(Wire, CST92XX_SLAVE_ADDRESS, board::IIC_SDA, board::IIC_SCL);
    if (!s_ready) {
        Serial.println("touch: CST9220 not found");
        return;
    }
    s_touch.setMaxCoordinates(board::LCD_WIDTH, board::LCD_HEIGHT);
    s_touch.setSwapXY(true);
    s_touch.setMirrorXY(true, false);
    Serial.printf("touch: %s\n", s_touch.getModelName());
}

bool buttonsAreTouch() { return true; }

void buttonsUpdate() {
    if (!s_ready) return;

    bool down[3] = {false, false, false};
    int16_t x[2], y[2];
    const uint8_t count = s_touch.getPoint(x, y, s_touch.getSupportTouchPoint());
    for (uint8_t i = 0; i < count; i++) {
        if (y[i] < TOUCH_HIT_Y) continue;
        int zone = (int)((int32_t)x[i] * 3 / board::LCD_WIDTH);
        if (zone < 0) zone = 0;
        else if (zone > 2) zone = 2;
        down[zone] = true;
    }

    const uint32_t now = millis();
    for (uint8_t i = 0; i < 3; i++) {
        s_zone[i].update(now, down[i]);
#if LYREBIRD_DEBUG_TOUCH
        static bool previous[3] = {false, false, false};
        if (previous[i] != s_zone[i].down) {
            Serial.printf("touch %c %s\n", 'A' + i, s_zone[i].down ? "down" : "up");
            previous[i] = s_zone[i].down;
        }
#endif
    }
}

bool btnPressedFor(uint8_t index, uint32_t ms) {
    return index <= BTN_C && s_zone[index].pressedFor(millis(), ms);
}

bool btnWasReleased(uint8_t index) {
    return index <= BTN_C && s_zone[index].takeRelease();
}
