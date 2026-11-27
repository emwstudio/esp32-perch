#pragma once

#include <stdint.h>

#define AUDIO_SAMPLE_RATE 22050

void audioInit();
void audioSetRunning(bool on);
void audioSetVolume(float v);
float audioGetVolume();

// Fraction of one stereo DMA block's wall time spent rendering it, smoothed.
float audioGetLoad();
