// Lyrebird on Waveshare ESP32-S3-Touch-AMOLED-2.16.
// A/C: bird / volume. B: mode / pause. All three are touch zones.
#include <Arduino.h>

#include "audio.h"
#include "bird_data.h"
#include "board_power.h"
#include "buttons.h"
#include "chorus.h"
#include "display.h"
#include "chinese_text.h"
#if LYREBIRD_FONT_UPLOAD
#include "font_receiver.h"
#endif
#include "syrinx.h"
#include "ui.h"
#if LYREBIRD_MIC_TEST
#include "mic_input.h"
#endif

#define AMOLED_BRIGHTNESS 200
#define VOL_HOLD_MS 300
#define VOL_STEP_MS 120
#define VOL_STEP 0.02f
#define PAUSE_HOLD_MS 1000
#define FRAME_MS 40
#define PAUSE_OFF_MS 60000

static bool volHoldA = false;
static bool volHoldC = false;
static bool bHoldHandled = false;
static uint32_t lastVolStepMs = 0;
static uint32_t lastToggleMs = 0;
static uint32_t pausedSinceMs = 0;
static bool dark = false;

void setup() {
    Serial.begin(115200);
    Serial.println("Lyrebird starting on Waveshare ESP32-S3-Touch-AMOLED-2.16");

    if (!boardDisplayBegin()) Serial.println("display: CO5300 init failed");
    if (!boardPowerBegin()) Serial.println("power: AXP2101 not found; shutdown disabled");

    buttonsBegin();
    chineseTextBegin();
#if LYREBIRD_FONT_UPLOAD
    fontReceiverRun();
#endif
    uiInit();
    audioInit();
    chorusInit();
#if LYREBIRD_MIC_TEST
    uint8_t* capture = micWindowBuffer();
    const size_t captured = capture ? micRecordWindow(
        MIC_SAMPLE_RATE, MIC_WINDOW_MS, capture, MIC_WINDOW_BYTES) : 0;
    Serial.printf("MICPCM %u\n", (unsigned)captured);
    if (captured) {
        Serial.write(capture, captured);
        Serial.flush();
    }
    Serial.println("MICPCM END");
    if (captured == MIC_WINDOW_BYTES) {
        chorusSetSlot(1);
        chorusSetMode(MODE_SOLO);
        audioSetVolume(BIRDNET_RESULT_VOLUME);
        audioSetRunning(true);
    }
#else
    audioSetRunning(true);
#endif

    uiFullRedraw();
}

static void sleepNow() {
    Serial.println("pause timeout: going dark");
    audioSetRunning(false);
    displayGfx().fillScreen(RGB565_BLACK);
    displayGfx().setTextSize(2);
    displayGfx().setTextColor(RGB565_WHITE, RGB565_BLACK);
    displayGfx().setCursor(12, 12);
    uiDrawText(12, 12, 2, RGB565_WHITE, RGB565_BLACK, "已暂停 正在关机");
    delay(900);
    displayGfx().fillScreen(RGB565_BLACK);
    displaySetBrightness(0);
    displaySetSleep(true);

    boardPowerShutdown();
    dark = true;
}

void loop() {
    buttonsUpdate();
    chorusTick();

    if (!chorusEnabled()) {
        if (!pausedSinceMs) pausedSinceMs = millis();
        else if (millis() - pausedSinceMs >= PAUSE_OFF_MS && !dark) sleepNow();
    } else {
        pausedSinceMs = 0;
    }

    if (dark) {
        const bool releasedA = btnWasReleased(BTN_A);
        const bool releasedB = btnWasReleased(BTN_B);
        const bool releasedC = btnWasReleased(BTN_C);
        if (releasedA || releasedB || releasedC) {
            dark = false;
            pausedSinceMs = millis();
            displaySetSleep(false);
            displaySetBrightness(AMOLED_BRIGHTNESS);
            uiFullRedraw();
        }
        delay(20);
        return;
    }

    bool chromeDirty = false;
    bool fullDirty = false;

    if (btnPressedFor(BTN_A, VOL_HOLD_MS)) {
        volHoldA = true;
        uint32_t nowMs = millis();
        if (nowMs - lastVolStepMs >= VOL_STEP_MS) {
            audioSetVolume(audioGetVolume() - VOL_STEP);
            lastVolStepMs = nowMs;
            chromeDirty = true;
        }
    }
    if (btnWasReleased(BTN_A)) {
        if (!volHoldA) {
            chorusSetSlot(chorusSlot() - 1);
            fullDirty = true;
        }
        volHoldA = false;
    }

    if (btnPressedFor(BTN_B, PAUSE_HOLD_MS) && !bHoldHandled
        && millis() - lastToggleMs > 400) {
        bHoldHandled = true;
        lastToggleMs = millis();
        bool on = !chorusEnabled();
        chorusSetEnabled(on);
        audioSetRunning(on);
        Serial.printf("B hold: chorus %s\n", on ? "on" : "paused");
        chromeDirty = true;
    }
    if (btnWasReleased(BTN_B)) {
        if (!bHoldHandled && chorusEnabled() && !chorusAllBirds()) {
            chorusSetMode(chorusMode() == MODE_CHORUS ? MODE_SOLO : MODE_CHORUS);
            chromeDirty = true;
        }
        bHoldHandled = false;
    }

    if (btnPressedFor(BTN_C, VOL_HOLD_MS)) {
        volHoldC = true;
        uint32_t nowMs = millis();
        if (nowMs - lastVolStepMs >= VOL_STEP_MS) {
            audioSetVolume(audioGetVolume() + VOL_STEP);
            lastVolStepMs = nowMs;
            chromeDirty = true;
        }
    }
    if (btnWasReleased(BTN_C)) {
        if (!volHoldC) {
            chorusSetSlot(chorusSlot() + 1);
            fullDirty = true;
        }
        volHoldC = false;
    }

    if (fullDirty) uiFullRedraw();
    else if (chromeDirty) uiChrome();

    static uint32_t lastFrameMs = 0;
    uint32_t now = millis();
    if (now - lastFrameMs >= FRAME_MS) {
        lastFrameMs = now;
        uiFrame();
    }

#if LYREBIRD_DEBUG_TOUCH
    static uint32_t lastPerfMs = 0;
    if (now - lastPerfMs >= 2000) {
        lastPerfMs = now;
        Serial.printf("perf: t=%lu slot=%d voices=%d dsp=%d%% vol=%d%% chorus=%d\n",
                      (unsigned long)now, chorusSlot() + 1, syrinxActiveVoices(),
                      (int)(audioGetLoad() * 100.0f + 0.5f),
                      (int)(audioGetVolume() * 100.0f + 0.5f), chorusEnabled());
    }
#endif

    delay(4);
}
