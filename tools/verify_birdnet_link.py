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


header = read("include/birdnet_link.h")
source = read("src/birdnet_link.cpp")
for name in ("linkSendPcm", "linkService", "linkPoll", "linkAbort", "linkTakeResult", "linkLog"):
    require(name in header, f"header lacks {name}")
require("void (*onProgress)()" in header, "PCM upload must accept a radar progress callback")
for token in ("LINK_MAX_PAYLOAD = 2048", "LINK_MAX_PATH = 128", "LINK_MAX_TEXT = 2048"):
    require(token in header, f"missing bound: {token}")
for name in ("waitAck", "sendAck", "sendNack", "readExact", "resetTransaction", "crc32Update"):
    require(name in source, f"link lacks {name}")
for token in ("REC_START", "REC_DATA", "REC_END", "FILE_BEGIN", "FILE_DATA", "FILE_END",
              "CACHE_QUERY", "RESULT", "ABORT", "expectedSequence", "receivedBytes"):
    require(token in source, f"link lacks protocol element {token}")
require("malloc" not in source and "new " not in source,
        "link must use bounded static buffers, not dynamic allocation")
require("WiFi.mode(WIFI_STA)" in source and
        "WiFi.begin(PERCH_WIFI_SSID, PERCH_WIFI_PASSWORD)" in source,
        "firmware must join the existing router LAN instead of creating an access point")
require("WiFi.begin();" in source,
        "empty build-time credentials must fall back to the router config already stored on the device")
require("#include <ESPmDNS.h>" in source and "MDNS.begin(\"perch\")" in source,
        "firmware must advertise perch.local on the router LAN")
require("link: WiFi status=" in source and "link: ip=" in source and "link: mdns=" in source,
        "firmware must report WiFi, IP and mDNS states without exposing router credentials")
require("WiFi.softAP" not in source and "perch1234" not in source,
        "firmware must not create the PERCH access point or embed its password")
require("s_server.begin()" in source and "8765" in source,
        "firmware must listen for the Mac TCP connection on port 8765")
require("linkAvailable" in source and "linkRead" in source and "linkWrite" in source,
        "all link I/O must use the WiFiClient transport wrapper")
require("cacheLookup" in source, "file transfer must query paired cache before sending")
require("cacheWriterAbort" in source, "abort must discard partial cache file")
main = read("src/main.cpp")
rx_config = main.find("Serial.setRxBufferSize(4096);")
serial_begin = main.find("Serial.begin(115200);")
require(rx_config >= 0 and serial_begin > rx_config,
        "HWCDC RX buffer must be 4096 before Serial.begin to avoid truncating frames")
require("resetTransaction" in body(source, "void linkAbort"), "ABORT must reset transaction state")
require("offset" in body(source, "void sendNack"), "NACK must include confirmed byte offset")

send = body(source, "bool linkSendPcm(")
wait_ack = body(source, "bool waitAck(")
require("onProgress();" in wait_ack, "ACK waits must service the radar instead of freezing it")
require("onProgress" in send, "PCM must forward the radar callback into every ACK wait")
require("waitAck" in send, "PCM must stop and wait for each ACK")
require("sequence" in send and "offset" in send, "PCM ACK must validate sequence and offset")
require("REC_END" in send and "crc" in send, "PCM needs independent REC_END with full CRC")

poll = body(source, "void linkPoll()")
read_frame = body(source, "bool readFrame")
require("readExact(frame.payload, length, 500)" in read_frame,
        "2048-byte payloads need a 500 ms read budget instead of the 2 ms idle poll budget")
file_data = body(source, "void handleFileData")
file_end = body(source, "void handleFileEnd")
require("frame.sequence != " in file_data, "receiver must reject out-of-order chunks")
require("expectedSequence" in file_data and "receivedBytes" in file_data,
        "receiver must report current expected sequence/offset")
require("sendAck(frame.type, frame.transaction, frame.sequence, receivedBytes, 0);" in file_data,
        "FILE_DATA ACK must confirm the received sequence, not the next expected sequence")
require("FILE_END" in poll and "cacheWriterFinish" in file_end,
        "receiver must finish files only after CRC validation")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("BirdNET USB link checks passed: bounded frames, stop-wait ACK, offsets, abort and cache queries")
