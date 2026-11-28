#pragma once

#include <stdint.h>

enum AppBirdnetState : uint8_t {
    RADAR_IDLE,
    RECORDING,
    UPLOADING,
    INFERRING,
    RESULT,
    SAFE_SILENCE,
};

void appBirdnetSetup();
void appBirdnetLoop();
void appBirdnetButton();
