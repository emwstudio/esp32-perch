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

RadarPhase radarPhase(AppBirdnetState state) {
    switch (state) {
        case RECORDING: return RadarPhase::REC;
        case UPLOADING: return RadarPhase::LISTEN;
        case INFERRING: return RadarPhase::AI;
        default: return RadarPhase::STBY;
    }
}

void drawRadar() {
    RadarState state{radarPhase(s_state), 1, 5, s_bestConfidence, s_radarFrame};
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
    resultUiDraw(entry, result.confidence);
}

void acceptResult(const LinkResult& result) {
    if (result.confidence > s_bestConfidence) s_bestConfidence = result.confidence;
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
    s_bestConfidence = 0.0f;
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
        } else if (millis() - s_inferStarted >= 120000) {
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
