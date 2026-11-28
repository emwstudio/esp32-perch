#include "app_birdnet.h"

#include <Arduino.h>
#include <stdio.h>

#include "audio.h"
#include "bird_cache.h"
#include "bird_data.h"
#include "birdnet_link.h"
#include "chorus.h"
#include "display.h"
#include "galaxy.h"
#include "mic_input.h"
#include "ui.h"

namespace {
AppBirdnetState s_state = RADAR_IDLE;
bool s_buttonDown = false;
uint32_t s_inferStarted = 0;
uint32_t s_lastFrame = 0;

void drawState(AppBirdnetState state) {
    const char* title = "听声识鸟";
    const char* detail = "GPIO18 开始";
    switch (state) {
        case RECORDING: detail = "正在录音 保持安静"; break;
        case UPLOADING: detail = "正在上传音频"; break;
        case INFERRING: detail = "BirdNET 识别中"; break;
        case SAFE_SILENCE: detail = "识别失败 请重试"; break;
        default: break;
    }
    displayGfx().fillScreen(RGB565_BLACK);
    uiDrawText(20, 20, 3, RGB565_YELLOW, RGB565_BLACK, title);
    uiDrawText(20, 68, 2, RGB565_WHITE, RGB565_BLACK, detail);
}

void setState(AppBirdnetState state) {
    Serial.printf("app: state %d -> %d\n", (int)s_state, (int)state);
    s_state = state;
    if (state != RESULT) drawState(state);
}

void drawResult(const LinkResult& result) {
    CacheEntry entry;
    const bool cached = cacheLookup(result.scientificName, result.mapVersion, entry) == CACHE_HIT;
    displayGfx().fillScreen(RGB565_BLACK);
    uiDrawText(20, 16, 3, RGB565_YELLOW, RGB565_BLACK,
               cached ? entry.zh : result.scientificName);
    uiDrawText(20, 60, 2, RGB565_WHITE, RGB565_BLACK, result.englishName);
    char confidence[48];
    snprintf(confidence, sizeof(confidence), "置信度 %.1f%%  索引 %ld",
             result.confidence * 100.0f, (long)result.speciesIndex);
    uiDrawText(20, 94, 2, RGB565_WHITE, RGB565_BLACK, confidence);
    if (result.confidence < 0.65f) {
        uiDrawText(20, 128, 2, RGB565_WHITE, RGB565_BLACK, "置信度不足 不播放");
    } else if (result.speciesIndex < 0) {
        uiDrawText(20, 128, 2, RGB565_WHITE, RGB565_BLACK, "暂无该鸟合成音");
    }
}

void acceptResult(const LinkResult& result) {
    const bool playable = result.confidence >= 0.65f &&
                          result.speciesIndex >= 0 && result.speciesIndex < SPECIES_COUNT;
    if (playable) {
        chorusSetSlot(result.speciesIndex);
        chorusSetMode(MODE_SOLO);
        galaxySetSpecies(result.speciesIndex);
        audioRestorePlayback();
        audioSetVolume(BIRDNET_RESULT_VOLUME);
        chorusSetEnabled(true);
        audioSetRunning(true);
    } else {
        audioEnterSafeSilence();
        galaxySetSpecies(-1);
    }
    char message[96];
    snprintf(message, sizeof(message), "app: %s index=%ld confidence=%.3f",
             playable ? "solo started" : "playback rejected",
             (long)result.speciesIndex, result.confidence);
    linkLog(message);
    setState(RESULT);
    drawResult(result);
}

void startRecording() {
    Serial.println("app: record begin");
    setState(RECORDING);
    uint8_t* pcm = micWindowBuffer();
    const size_t captured = pcm ? micRecordWindow(MIC_SAMPLE_RATE, MIC_WINDOW_MS, pcm, MIC_WINDOW_BYTES) : 0;
    Serial.printf("app: record captured %u bytes\n", (unsigned)captured);
    if (captured != MIC_WINDOW_BYTES) {
        setState(SAFE_SILENCE);
        audioEnterSafeSilence();
        return;
    }
    setState(UPLOADING);
    const bool sent = linkSendPcm(pcm, MIC_WINDOW_BYTES);
    Serial.printf("app: PCM upload %s\n", sent ? "ok" : "failed");
    if (!sent) {
        setState(SAFE_SILENCE);
        audioEnterSafeSilence();
        return;
    }
    s_inferStarted = millis();
    setState(INFERRING);
}
}

void appBirdnetSetup() {
    chorusSetEnabled(false);
    audioSetRunning(false);
    audioSetVolume(BIRDNET_RESULT_VOLUME);
    audioEnterSafeSilence();
    linkInit();
    pinMode(18, INPUT_PULLUP);
    s_buttonDown = digitalRead(18) == LOW;
    Serial.printf("app: GPIO18 initial level=%d\n", digitalRead(18));
    setState(RADAR_IDLE);
}

void appBirdnetButton() {
    if (s_state == RADAR_IDLE || s_state == RESULT || s_state == SAFE_SILENCE) startRecording();
}

void appBirdnetLoop() {
    chorusTick();
    const bool down = digitalRead(18) == LOW;
    if (down && !s_buttonDown) {
        Serial.printf("app: GPIO18 falling edge, state=%d\n", (int)s_state);
        appBirdnetButton();
    }
    s_buttonDown = down;

    if (s_state == INFERRING) {
        LinkResult result;
        if (linkTakeResult(result)) {
            acceptResult(result);
        } else if (millis() - s_inferStarted >= 30000) {
            setState(SAFE_SILENCE);
            audioEnterSafeSilence();
        }
        linkPoll();
    }
    if (s_state == RESULT && millis() - s_lastFrame >= 40) {
        s_lastFrame = millis();
        galaxyFrame();
    }
    delay(2);
}
