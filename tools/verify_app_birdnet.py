#!/usr/bin/env python3
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def read(path):
    file = ROOT / path
    if not file.exists():
        failures.append(f"missing {path}")
        return ""
    return file.read_text(encoding="utf-8")


def body(source, signature):
    start = source.find(signature)
    if start < 0:
        return ""
    opening = source.find("{", start + len(signature))
    if opening < 0:
        return ""
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1:index]
    return ""


header = read("include/app_birdnet.h")
source = read("src/app_birdnet.cpp")
for state in ("RADAR_IDLE", "RECORDING", "UPLOADING", "INFERRING", "RESULT", "SAFE_SILENCE"):
    require(state in header, f"missing app state {state}")
for interface in ("appBirdnetSetup", "appBirdnetLoop", "appBirdnetButton"):
    require(interface in header, f"missing {interface}")
    require(interface in source, f"implementation lacks {interface}")
require("micRecordWindow" in source, "app must record through the verified microphone driver")
require("linkSendPcm" in source and "linkPoll" in source, "app must send PCM and poll results")
require("120000" in source, "inference and resource transfer need an independent timeout")
for token in ("s_window", "s_window < 5", "s_window++", "startAttempt", "linkAbort",
              "宿主断开或识别超时", "资料获取失败", "TF 读写失败", "暂无该鸟合成音"):
    require(token in source, f"retry/resilience path lacks {token}")
require("RadarState state{radarPhase(s_state), s_window" in source,
        "radar must expose the current window counter")
button = body(source, "void appBirdnetButton")
require("setState(RADAR_IDLE)" in button, "result button must return to radar without recording")
require("radarUiReset" in button, "result-to-radar transition must clear old result text and credits")
require("startAttempt" in button, "button must start a bounded attempt or abort/restart")

setup = body(source, "void appBirdnetSetup")
require("chorusSetEnabled(false)" in setup, "startup must not auto-play chorus")
require("audioSetRunning(false)" in setup or "audioEnterSafeSilence" in setup,
        "startup must remain silent")
require("linkInit" in setup, "setup must initialize the bounded USB link")
require("INPUT_PULLUP" in setup, "GPIO18 must use the onboard pull-up")

result = body(source, "void acceptResult")
for token in ("confidence >= 0.65f", "speciesIndex >= 0", "SPECIES_COUNT",
              "chorusSetSlot", "chorusSetMode(MODE_SOLO)", "galaxySetSpecies",
              "audioSetVolume(BIRDNET_RESULT_VOLUME)", "audioSetRunning(true)"):
    require(token in result, f"result path lacks {token}")
require("audioEnterSafeSilence" in result, "rejected results must remain silent")
require("linkLog" in result, "device must report whether solo playback started or was rejected")

main = read("src/main.cpp")
require("appBirdnetSetup" in main and "appBirdnetLoop" in main,
        "main must delegate to the BirdNET state machine")
loop = body(main, "void loop()")
require("appBirdnetLoop" in loop, "main loop must poll BirdNET")
app_loop = body(source, "void appBirdnetLoop")
require("chorusTick" in app_loop, "result mode must keep scheduling Lyrebird notes")
require("new " not in app_loop, "main loop must not allocate memory per frame")
for legacy in ("btnPressedFor", "PAUSE_OFF_MS", "VOL_HOLD_MS", "sleepNow", "chorusSetSlot(chorusSlot()"):
    require(legacy not in loop, f"legacy gesture/timeout remains active: {legacy}")

galaxy_h = read("include/galaxy.h")
galaxy = read("src/galaxy.cpp")
require("galaxySetSpecies" in galaxy_h and "galaxySetSpecies" in galaxy,
        "galaxy needs single-species selection")
require("s_onlySpecies" in galaxy, "galaxy must filter other species in result mode")

host = read("tools/birdnet_bridge.py")
require("--listen" in host, "host bridge needs serial listen mode")
require("FrameReader" in host and "pack_frame" in host, "host must use PBRD codec")
require("CACHE_QUERY" in host, "host must query TF before file transfer")
require("FILE_META" in host and "FILE_STICKER" in host, "host must commit sticker before meta")
require("send_file" in host and "wait_ack" in host, "host file transfer must be stop-wait")
require("recognize_pcm" in host, "host must run offline BirdNET, not an online API")
require("cache_status = 4" in host, "host must distinguish TF error=4 from resource download failures")
require("DeviceAborted" in host and "except DeviceAborted" in host,
        "host must recover from a device abort instead of exiting")
require("waiting for device" in host, "idle serial listening must not exit after 30 seconds")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("BirdNET app checks passed: bounded state flow, silent recording, validated solo and host serial bridge")
