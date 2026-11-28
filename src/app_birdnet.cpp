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
#include "radar_ui.h"
#include "result_ui.h"
#include "ui.h"

namespace {
AppBirdnetState s_state = RADAR_IDLE;
bool s_buttonDown = false;
uint32_t s_inferStarted = 0;
uint32_t s_lastFrame = 0;
uint32_t s_radarFrame = 0;
float s_bestConfidence = 0.0f;
uint8_t s_window = 0;
const char* s_errorDetail = nullptr;

void recordWindow();

RadarPhase radarPhase(AppBirdnetState state) {
    switch (state) {
        case RECORDING: return RadarPhase::REC;
        case UPLOADING: return RadarPhase::LISTEN;
        case INFERRING: return RadarPhase::AI;
        default: return RadarPhase::STBY;
    }
}

void drawRadar() {
    RadarState state{radarPhase(s_state), s_window, 5, s_bestConfidence, s_radarFrame, s_errorDetail};
    radarUiDraw(state);
}

void setState(AppBirdnetState state) {
    Serial.printf("app: state %d -> %d\n", (int)s_state, (int)state);
    s_state = state;
    if (state != RESULT) drawRadar();
}

void drawResult(const LinkResult& result) {
    CacheEntry entry;
    const CacheStatus status = cacheLookup(result.scientificName, result.mapVersion, entry);
    if (status != CACHE_HIT) {
        snprintf(entry.zh, sizeof(entry.zh), "%s", result.englishName);
        snprintf(entry.en, sizeof(entry.en), "%s", result.englishName);
        snprintf(entry.scientific, sizeof(entry.scientific), "%s", result.scientificName);
    }
    entry.speciesIndex = result.speciesIndex;
    const char* uiStatus = nullptr;
    if (result.confidence < 0.65f) uiStatus = "置信度不足 未播放";
    else if (result.speciesIndex < 0) uiStatus = "暂无该鸟合成音";
    else if (result.cacheStatus == 4 || status == CACHE_SD_ERROR) uiStatus = "TF 读写失败 已降级";
    else if (result.cacheStatus == 3) uiStatus = "资料获取失败 已降级";
    else if (status != CACHE_HIT) uiStatus = "资料降级";
    resultUiDraw(entry, result.confidence, uiStatus);
}

void acceptResult(const LinkResult& result) {
    if (result.confidence > s_bestConfidence) s_bestConfidence = result.confidence;
    if (result.confidence < 0.65f && s_window < 5) {
        s_window++;
        linkLog("app: retry next window");
        recordWindow();
        return;
    }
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

void recordWindow() {
    Serial.println("app: record begin");
    setState(RECORDING);
    uint8_t* pcm = micWindowBuffer();
    const size_t captured = pcm ? micRecordWindow(MIC_SAMPLE_RATE, MIC_WINDOW_MS, pcm, MIC_WINDOW_BYTES) : 0;
    Serial.printf("app: record captured %u bytes\n", (unsigned)captured);
    if (captured != MIC_WINDOW_BYTES) {
        s_errorDetail = "录音失败 请重试";
        setState(SAFE_SILENCE);
        audioEnterSafeSilence();
        return;
    }
    setState(UPLOADING);
    const bool sent = linkSendPcm(pcm, MIC_WINDOW_BYTES);
    Serial.printf("app: PCM upload %s\n", sent ? "ok" : "failed");
    if (!sent) {
        s_errorDetail = "USB 上传失败";
        setState(SAFE_SILENCE);
        audioEnterSafeSilence();
        return;
    }
    s_inferStarted = millis();
    setState(INFERRING);
}

void startAttempt() {
    if (s_state == UPLOADING || s_state == INFERRING) linkAbort();
    s_window = 1;
    s_bestConfidence = 0.0f;
    s_errorDetail = nullptr;
    recordWindow();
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
    if (s_state == RESULT) {
        chorusSetEnabled(false);
        audioSetRunning(false);
        audioEnterSafeSilence();
        galaxySetSpecies(-1);
        s_window = 0;
        s_bestConfidence = 0.0f;
        s_errorDetail = nullptr;
        radarUiReset();
        setState(RADAR_IDLE);
        return;
    }
    startAttempt();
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
        } else if (millis() - s_inferStarted >= 120000) {
            s_errorDetail = "宿主断开或识别超时";
            setState(SAFE_SILENCE);
            audioEnterSafeSilence();
        }
        linkPoll();
    }
    if (s_state == RESULT && millis() - s_lastFrame >= 40) {
        s_lastFrame = millis();
        galaxyFrame();
    } else if (s_state != RESULT && millis() - s_lastFrame >= 100) {
        s_lastFrame = millis();
        s_radarFrame++;
        drawRadar();
    }
    delay(2);
}
