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
for name in ("linkSendPcm", "linkPoll", "linkAbort", "linkTakeResult"):
    require(name in header, f"header lacks {name}")
for token in ("LINK_MAX_PAYLOAD = 2048", "LINK_MAX_PATH = 128", "LINK_MAX_TEXT = 2048"):
    require(token in header, f"missing bound: {token}")
for name in ("waitAck", "sendAck", "sendNack", "readExact", "resetTransaction", "crc32Update"):
    require(name in source, f"link lacks {name}")
for token in ("REC_START", "REC_DATA", "REC_END", "FILE_BEGIN", "FILE_DATA", "FILE_END",
              "CACHE_QUERY", "RESULT", "ABORT", "expectedSequence", "receivedBytes"):
    require(token in source, f"link lacks protocol element {token}")
require("malloc" not in source and "new " not in source,
        "link must use bounded static buffers, not dynamic allocation")
require("cacheLookup" in source, "file transfer must query paired cache before sending")
require("cacheWriterAbort" in source, "abort must discard partial cache file")
require("resetTransaction" in body(source, "void linkAbort"), "ABORT must reset transaction state")
require("offset" in body(source, "void sendNack"), "NACK must include confirmed byte offset")

send = body(source, "bool linkSendPcm(")
require("waitAck" in send, "PCM must stop and wait for each ACK")
require("sequence" in send and "offset" in send, "PCM ACK must validate sequence and offset")
require("REC_END" in send and "crc" in send, "PCM needs independent REC_END with full CRC")

poll = body(source, "void linkPoll()")
file_data = body(source, "void handleFileData")
file_end = body(source, "void handleFileEnd")
require("frame.sequence != " in file_data, "receiver must reject out-of-order chunks")
require("expectedSequence" in file_data and "receivedBytes" in file_data,
        "receiver must report current expected sequence/offset")
require("FILE_END" in poll and "cacheWriterFinish" in file_end,
        "receiver must finish files only after CRC validation")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("BirdNET USB link checks passed: bounded frames, stop-wait ACK, offsets, abort and cache queries")
