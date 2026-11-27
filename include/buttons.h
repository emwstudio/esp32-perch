#pragma once

#include <stdint.h>

enum : uint8_t { BTN_A = 0, BTN_B = 1, BTN_C = 2 };

void buttonsBegin();
void buttonsUpdate();
bool btnPressedFor(uint8_t index, uint32_t ms);
bool btnWasReleased(uint8_t index);
bool buttonsAreTouch();

#define TOUCH_HIT_Y 398
