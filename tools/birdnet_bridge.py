#!/usr/bin/env python3
"""Offline BirdNET recognition and per-species cache generation for esp32-perch."""
import argparse
from dataclasses import dataclass, field
from datetime import date, datetime
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time
import urllib.request
import wave
import zlib

from PIL import Image, ImageOps
from wifi_serial import WifiSerial

ROOT = Path(__file__).resolve().parents[1]
CACHE_ROOT = Path(os.environ.get("PERCH_CACHE_DIR", ROOT / ".superpowers" / "birdnet-cache"))
DATA_SNAPSHOT = "fb4463b12e2d93c7dfc4335a1fc92203fb9173df"
DATA_ROOT = f"https://raw.githubusercontent.com/alchaincyf/huashu-bird-sticker/{DATA_SNAPSHOT}"
STICKERS_URL = f"{DATA_ROOT}/data/stickers.json"
SPECIES_URL = f"{DATA_ROOT}/data/species.json"
PCM_BYTES = 48000 * 3 * 2
RGB565_BYTES = 224 * 224 * 2
MISSING = "暂无资料"
MODEL = None
FILE_STICKER = 1
FILE_META = 2


@dataclass(frozen=True)
class Recognition:
    scientific_name: str
    english_name: str
    confidence: float
    species_index: int
    map_version: str
    candidates: list[dict] = field(default_factory=list)


def normalize_scientific(name: str) -> str:
    return " ".join(name.replace("_", " ").lower().split())


def load_map():
    return json.loads((ROOT / "assets" / "species-map.json").read_text(encoding="utf-8"))


def lookup_species_index(scientific_name: str, mapping=None) -> int:
    mapping = mapping or load_map()
    wanted = normalize_scientific(scientific_name)
    for entry in mapping["entries"]:
        if normalize_scientific(entry["scientificName"]) == wanted:
            return int(entry["speciesIndex"])
    return -1


SPECIES_ALIASES = {
    "parus minor": "Parus cinereus",
    "pachycephala fulvotincta": "Pachycephala calliope",
    "porphyrio poliocephalus": "Porphyrio porphyrio",
    "chrysococcyx lucidus": "Chalcites lucidus",
    "colluricincla rufogaster": "Colluricincla megarhyncha",
    "cercotrichas coryphoeus": "Tychaedon coryphoeus",
    "pachycephala fuliginosa": "Pachycephala pectoralis",
    "habia cristata": "Driophlox cristata",
    "mirafra affinis": "Plocealauda affinis",
    "bubulcus ibis": "Ardea ibis",
    "lanius melanoleucus": "Urolestes melanoleucus",
    "apus nipalensis": "Apus affinis",
    "cercotrichas signata": "Tychaedon signata",
    "corvus cornix": "Corvus corone",
    "porphyrio melanotus": "Porphyrio porphyrio",
    "cecropis striolata": "Cecropis daurica",
    "streptopelia chinensis": "Spilopelia chinensis",
}

NON_BIRD_LABELS = {
    "human vocal", "human non-vocal", "human humming",
    "engine", "power tools", "siren", "dog", "cat",
}

_RESOURCE_DOCUMENTS = None


def _local_chinese_names():
    text = (ROOT / "include" / "bird_names_zh.h").read_text(encoding="utf-8")
    names = [json.loads(value) for value in re.findall(r'^\s*("(?:[^"\\]|\\.)*")\s*,?\s*$', text, re.M)]
    if len(names) != 2423:
        raise RuntimeError(f"expected 2423 local Chinese names, found {len(names)}")
    return names


def _common_english_name(scientific_name: str) -> str:
    symbol = scientific_name.replace(" ", "_")
    text = (ROOT / "include" / "bird_data.h").read_text(encoding="utf-8")
    match = re.search(r'^\s*\{"([^"]+)",\s*\d+,\s*syl_' + re.escape(symbol) + r',', text, re.M)
    return match.group(1) if match else ""


def resolve_species_resources(scientific_name: str, species_document: dict,
                              sticker_document: dict) -> tuple[dict, dict]:
    species_by_name = {normalize_scientific(row["scientificName"]): row
                       for row in species_document["species"]}
    stickers_by_name = {normalize_scientific(row["scientificName"]): row
                        for row in sticker_document["stickers"]}

    def matched(name):
        key = normalize_scientific(name)
        species = species_by_name.get(key)
        sticker = stickers_by_name.get(key)
        if species and sticker and sticker.get("file"):
            return species, sticker
        return None

    exact = matched(scientific_name)
    if exact:
        return exact

    common = _common_english_name(scientific_name).strip().lower()
    english_matches = [row for row in species_document["species"]
                       if row.get("names", {}).get("en", "").strip().lower() == common]
    if len(english_matches) > 1:
        raise ValueError(f"ambiguous English name for {scientific_name}: {common}")
    if len(english_matches) == 1:
        result = matched(english_matches[0]["scientificName"])
        if result:
            return result
        raise ValueError(f"English match lacks sticker data: {english_matches[0]['scientificName']}")

    alias = SPECIES_ALIASES.get(normalize_scientific(scientific_name))
    if alias:
        result = matched(alias)
        if result:
            return result
        raise ValueError(f"alias lacks complete data: {scientific_name} -> {alias}")
    raise ValueError(f"no complete species resources for {scientific_name}")


def has_complete_species_resources(scientific_name: str) -> bool:
    global _RESOURCE_DOCUMENTS
    if _RESOURCE_DOCUMENTS is None:
        _RESOURCE_DOCUMENTS = (
            _json_resource(SPECIES_URL, "species.json"),
            _json_resource(STICKERS_URL, "stickers.json"),
        )
    try:
        resolve_species_resources(scientific_name, *_RESOURCE_DOCUMENTS)
        return True
    except (ValueError, OSError, KeyError, TypeError):
        return False


def has_china_distribution(scientific_name: str) -> bool:
    if not has_complete_species_resources(scientific_name):
        return False
    try:
        species_row, _ = resolve_species_resources(scientific_name, *_RESOURCE_DOCUMENTS)
    except (ValueError, OSError, KeyError, TypeError):
        return False
    distribution = species_row.get("range", {})
    return ("china" in distribution.get("text", "").lower() or
            "中国" in distribution.get("zh-Hans", ""))


def validate_complete_metadata(metadata: dict, rgb565: bytes) -> None:
    for field in ("zh", "scientific", "matchScientific", "authority"):
        value = metadata.get(field)
        if not value or value == MISSING:
            raise ValueError(f"incomplete bird metadata: {field}")
    if metadata.get("speciesIndex", -1) < -1:
        raise ValueError("incomplete bird metadata: speciesIndex")
    if len(rgb565) != RGB565_BYTES:
        raise ValueError(f"invalid sticker size {len(rgb565)}")


def _download(url: str, cache_name: str) -> bytes:
    path = CACHE_ROOT / "http" / cache_name
    if path.exists():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "esp32-perch/1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = response.read()
            path.write_bytes(data)
            return data
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(0.25 * (attempt + 1))
    raise RuntimeError("unreachable download retry state")


def _json_resource(url: str, cache_name: str):
    return json.loads(_download(url, cache_name).decode("utf-8"))


def _number(value: str) -> str:
    return str(int(float(value))) if float(value).is_integer() else value


def _month_ranges(indices) -> str:
    ranges = []
    start = previous = indices[0]
    for current in indices[1:] + [None]:
        if current is not None and current == previous + 1:
            previous = current
            continue
        ranges.append(f"{start}月" if start == previous else f"{start}–{previous}月")
        if current is not None:
            start = previous = current
    return "、".join(ranges)


def _months(html: str) -> str:
    indices = [int(match) for match in re.findall(
        r'class="bar pk"[^>]*>.*?<em>(\d{1,2})</em>', html, re.S)]
    if not indices:
        match = re.search(r"recorded most in ([^.]+?) \(Northern Hemisphere\)", html)
        if match:
            month_names = ["January", "February", "March", "April", "May", "June",
                           "July", "August", "September", "October", "November", "December"]
            indices = [month_names.index(name) + 1 for name in month_names
                       if re.search(rf"\b{name}\b", match.group(1))]
    indices = sorted(set(index for index in indices if 1 <= index <= 12))
    if not indices:
        return MISSING
    return _month_ranges(indices) + "记录最多（北半球）"


COUNTRIES = {
    "China": "中国", "United States": "美国", "Singapore": "新加坡",
    "Thailand": "泰国", "Malaysia": "马来西亚", "Vietnam": "越南",
    "Laos": "老挝", "South Korea": "韩国", "Taiwan": "中国台湾",
    "Hong Kong": "中国香港", "Japan": "日本", "India": "印度",
    "Indonesia": "印度尼西亚", "Australia": "澳大利亚", "Canada": "加拿大",
    "Mexico": "墨西哥", "Brazil": "巴西", "United Kingdom": "英国",
    "France": "法国", "Germany": "德国", "Spain": "西班牙",
    "Portugal": "葡萄牙", "Italy": "意大利", "Netherlands": "荷兰",
    "New Zealand": "新西兰", "South Africa": "南非", "Argentina": "阿根廷",
    "Chile": "智利", "Colombia": "哥伦比亚", "Peru": "秘鲁",
    "Ecuador": "厄瓜多尔", "Costa Rica": "哥斯达黎加", "Panama": "巴拿马",
    "Philippines": "菲律宾", "Saint Pierre and Miquelon": "圣皮埃尔和密克隆群岛",
}


def _places(html: str) -> str:
    match = re.search(r"most often recorded in ([^.]+)\.", html)
    if match:
        names = [part.strip() for part in re.split(r",| and ", match.group(1)) if part.strip()]
        if names:
            return "、".join(COUNTRIES.get(name, name) for name in names) + "记录较多"
    match = re.search(r"最常(?:在|于)([^<。]+)", html)
    if not match:
        return MISSING
    known = set(COUNTRIES.values())
    names = []
    for part in match.group(1).split("、"):
        part = part.strip()
        if not part:
            continue
        left, separator, right = part.partition("和")
        if separator and right in known:
            names.extend((left, right))
        else:
            names.append(part)
    if not names:
        return MISSING
    return "、".join(names) + "记录较多"


def _length_mass(html: str):
    length = re.search(r"about\s*≈?([0-9.]+)\s*cm\s*long", html)
    mass = re.search(r"weighs around\s*([0-9.]+)\s*g", html)
    if not length:
        length = re.search(r"Length\s*≈?\s*([0-9.]+)\s*cm", html)
    if not mass:
        mass = re.search(r"Weight\s*≈?\s*([0-9.]+)\s*g", html)
    if not length:
        length = re.search(r"体长[^0-9]{0,12}([0-9.]+)\s*厘米", html)
    if not mass:
        mass = re.search(r"体重[^0-9]{0,12}([0-9.]+)\s*克", html)
    length_text = f"约{_number(length.group(1))}厘米" if length else MISSING
    mass_text = f"约{_number(mass.group(1))}克" if mass else MISSING
    return length_text, mass_text


def metadata_for(recognition: Recognition, species_row: dict,
                 sticker_row: dict, album_html: str) -> dict:
    length, mass = _length_mass(album_html)
    names = species_row.get("names", {})
    record_terms = "GBIF" in album_html and (
        "CC BY 4.0" in album_html or "creativecommons.org/licenses/by/4.0/" in album_html)
    cutoff = None
    if record_terms:
        cutoff = re.search(r"up to (\d{4}-\d{2}-\d{2})", album_html)
        if not cutoff:
            cutoff = re.search(r"截至(\d{4}-\d{2}-\d{2})", album_html)
    sticker_license = sticker_row.get("license", "")
    sticker_credit = "Bird Album / huashu-bird-sticker"
    if sticker_license:
        sticker_credit += f", {sticker_license.replace('-', ' ')}"
    elif "https://creativecommons.org/licenses/by/4.0/" in album_html:
        sticker_credit += ", CC BY 4.0"
    data_credit = "eBird（经GBIF），CC BY 4.0；AVONET；Bird Album" if record_terms else MISSING
    local_names = _local_chinese_names()
    local_zh = local_names[recognition.species_index] if 0 <= recognition.species_index < len(local_names) else ""
    return {
        "formatVersion": 1,
        "mapVersion": recognition.map_version,
        "zh": local_zh or names.get("zh-Hans", recognition.english_name),
        "en": names.get("en", recognition.english_name),
        "scientific": species_row.get("scientificName", recognition.scientific_name),
        "matchScientific": recognition.scientific_name,
        "authority": species_row.get("authority", MISSING),
        "length": length,
        "mass": mass,
        "months": _months(album_html) if record_terms else MISSING,
        "places": _places(album_html) if record_terms else MISSING,
        "recordCutoff": cutoff.group(1) if cutoff else MISSING,
        "recordBasis": "观鸟记录，记录多不代表鸟更多",
        "speciesIndex": recognition.species_index,
        "stickerCrc": "",
        "sourceSnapshot": DATA_SNAPSHOT,
        "capturedAt": date.today().isoformat(),
        "stickerCredit": sticker_credit,
        "dataCredit": data_credit,
        "sourceCredit": ("Lyrebird / SHA5B, CC BY-NC-SA 4.0; "
                         "https://github.com/sha5b/Lyrebird; " + sticker_row.get("page", MISSING)),
    }


def rgb565_from_webp(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data)) as source:
        source = source.convert("RGBA")
        fitted = ImageOps.contain(source, (224, 224), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (224, 224), (0, 0, 0, 255))
        canvas.alpha_composite(fitted, ((224 - fitted.width) // 2,
                                       (224 - fitted.height) // 2))
        rgb = canvas.convert("RGB")
    output = bytearray(RGB565_BYTES)
    for index, (red, green, blue) in enumerate(rgb.getdata()):
        value = ((red >> 3) << 11) | ((green >> 2) << 5) | (blue >> 3)
        struct.pack_into("<H", output, index * 2, value)
    if len(output) != RGB565_BYTES:
        raise RuntimeError("incorrect RGB565 size")
    return bytes(output)


def read_wav_mono(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() != 48000 or wav.getsampwidth() != 2:
            raise ValueError("WAV must be 48 kHz, 16-bit PCM")
        channels = wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
    if channels == 1:
        return frames
    if channels == 2:
        from array import array
        return array("h", frames)[::2].tobytes()
    raise ValueError("WAV must be mono or stereo")


def capture_external_pcm():
    if os.environ.get("PERCH_AUDIO_INPUT", "device").lower() != "dji":
        return None
    device = os.environ.get("PERCH_AVFOUNDATION_DEVICE", ":0")
    with tempfile.NamedTemporaryFile(suffix=".wav") as handle:
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-f", "avfoundation", "-i", device,
            "-t", "4", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", handle.name,
        ], check=True, capture_output=True, timeout=20)
        pcm = read_wav_mono(Path(handle.name))
    if len(pcm) < PCM_BYTES:
        raise RuntimeError("DJI recording shorter than 3 seconds")
    return pcm[:PCM_BYTES]


def recognition_from_predictions(predictions) -> Recognition:
    rows = predictions.to_structured_array()
    if not len(rows):
        raise RuntimeError("BirdNET returned no predictions")
    mapping = load_map()
    candidates = []
    for row in rows:
        species_name = str(row["species_name"])
        scientific, separator, english = species_name.partition("_")
        if not separator:
            english = scientific
        candidates.append({
            "scientific_name": scientific,
            "english_name": english,
            "confidence": float(row["confidence"]),
            "species_index": lookup_species_index(scientific, mapping),
        })
    eligible = []
    for candidate in candidates:
        if normalize_scientific(candidate["scientific_name"]) in NON_BIRD_LABELS:
            continue
        if (candidate["species_index"] >= 0 or
                has_complete_species_resources(candidate["scientific_name"])):
            eligible.append(candidate)
    if eligible:
        highest = max(candidate["confidence"] for candidate in eligible)
        close = [candidate for candidate in eligible if highest - candidate["confidence"] <= 0.02]
        chinese = [candidate for candidate in close if has_china_distribution(candidate["scientific_name"])]
        selected = max(chinese or close, key=lambda candidate: candidate["confidence"])
    else:
        selected = candidates[0]
    return Recognition(selected["scientific_name"], selected["english_name"],
                       selected["confidence"], selected["species_index"],
                       mapping["mapVersion"], candidates)


def _write_pcm_wav(path: Path, pcm: bytes):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(pcm)


def recognize_pcm(pcm: bytes) -> Recognition:
    if len(pcm) != PCM_BYTES:
        raise ValueError(f"expected {PCM_BYTES} PCM bytes, got {len(pcm)}")
    global MODEL
    if MODEL is None:
        import birdnet
        MODEL = birdnet.load("acoustic", "2.4", "tf", library="litert")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
        path = Path(handle.name)
        _write_pcm_wav(path, pcm)
    try:
        predictions = MODEL.predict(str(path), top_k=5, n_workers=1,
                                    default_confidence_threshold=0.0)
        return recognition_from_predictions(predictions)
    finally:
        path.unlink(missing_ok=True)


def recognize_long_pcm(pcm: bytes) -> Recognition:
    if len(pcm) < PCM_BYTES:
        raise RuntimeError("DJI recording shorter than 3 seconds")
    best = None
    step = PCM_BYTES // 2
    for offset in range(0, len(pcm) - PCM_BYTES + 1, step):
        result = recognize_pcm(pcm[offset:offset + PCM_BYTES])
        if best is None or result.confidence > best.confidence:
            best = result
    return best


def save_recording_diagnostics(pcm: bytes, recognition, directory=None):
    root = Path(directory) if directory is not None else Path(os.environ.get(
        "PERCH_DIAGNOSTICS_DIR", ROOT / ".superpowers" / "birdnet-diagnostics"))
    root.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("%Y%m%dT%H%M%S.%f")
    wav_path = root / f"{stem}.wav"
    json_path = root / f"{stem}.json"
    _write_pcm_wav(wav_path, pcm)
    selected = None
    if recognition is not None:
        selected = {
            "scientific_name": recognition.scientific_name,
            "english_name": recognition.english_name,
            "confidence": recognition.confidence,
            "species_index": recognition.species_index,
            "map_version": recognition.map_version,
        }
    payload = {
        "recording": wav_path.name,
        "selected": selected,
        "candidates": recognition.candidates if recognition is not None else [],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return wav_path, json_path


def _safe_name(scientific_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", scientific_name)


def make_cache(scientific_name: str, output_root=None) -> dict:
    mapping = load_map()
    species_index = lookup_species_index(scientific_name, mapping)
    index = _json_resource(STICKERS_URL, "stickers.json")
    species_document = _json_resource(SPECIES_URL, "species.json")
    species_row, sticker_row = resolve_species_resources(scientific_name, species_document, index)
    page = sticker_row.get("page", "")
    album_url = page.replace("birdalbum.com/birds/", "birdalbum.com/zh/birds/") if page else ""
    album_html = _download(album_url, f"{_safe_name(scientific_name)}.html").decode("utf-8") if album_url else ""
    recognition = Recognition(scientific_name, species_row.get("names", {}).get("en", scientific_name),
                              0.0, species_index, mapping["mapVersion"])
    metadata = metadata_for(recognition, species_row, sticker_row, album_html)
    pixels = _download(f"{DATA_ROOT}/{sticker_row['file']}", _safe_name(sticker_row["file"])) if sticker_row.get("file") else b""
    rgb565 = rgb565_from_webp(pixels) if pixels else b""
    metadata["stickerCrc"] = f"{zlib.crc32(rgb565) & 0xFFFFFFFF:08x}"
    validate_complete_metadata(metadata, rgb565)

    directory = Path(output_root) if output_root else CACHE_ROOT / "birds"
    directory = directory / _safe_name(scientific_name)
    directory.mkdir(parents=True, exist_ok=True)
    sticker_path = directory / "sticker.rgb565"
    meta_path = directory / "meta.txt"
    sticker_path.write_bytes(rgb565)
    meta_path.write_text("\n".join(f"{key}={str(value).replace(chr(10), ' ')}"
                                     for key, value in metadata.items()) + "\n", encoding="utf-8")
    return {"directory": directory, "sticker": sticker_path, "meta": meta_path,
            "metadata": metadata}


class DeviceAborted(Exception):
    pass


class SerialBirdnetHost:
    def __init__(self, port_name):
        import serial
        from birdnet_protocol import (
            ABORT, ACK, CACHE_QUERY, FILE_BEGIN, FILE_DATA, FILE_END, LOG, NACK,
            REC_DATA, REC_END, REC_START, RESULT, FrameReader, pack_ack, pack_frame,
        )
        self.ABORT = ABORT
        self.ACK = ACK
        self.CACHE_QUERY = CACHE_QUERY
        self.FILE_BEGIN = FILE_BEGIN
        self.FILE_DATA = FILE_DATA
        self.FILE_END = FILE_END
        self.LOG = LOG
        self.NACK = NACK
        self.REC_DATA = REC_DATA
        self.REC_END = REC_END
        self.REC_START = REC_START
        self.RESULT = RESULT
        self.pack_ack = pack_ack
        self.pack_frame = pack_frame
        if os.environ.get("PERCH_TRANSPORT", "serial").lower() == "wifi":
            self.serial = WifiSerial(os.environ.get("PERCH_WIFI_HOST", "perch.local"),
                                     int(os.environ.get("PERCH_WIFI_PORT", "8765")))
        else:
            self.serial = serial.Serial(port_name, 115200, timeout=0.02, exclusive=True)
        self.serial.dtr = False
        self.serial.rts = True
        time.sleep(0.15)
        self.serial.rts = False
        self.serial.reset_input_buffer()
        self.serial.dtr = True
        self.reader = FrameReader()
        self.queue = []
        self.transaction = 0
        self.rec_transaction = None
        self.rec_size = 0
        self.rec_expected_sequence = 1
        self.pcm = bytearray()
        self.manual_process = None
        self.manual_path = None

    def next_transaction(self):
        self.transaction = (self.transaction + 1) & 0xFFFFFFFF
        if self.transaction == 0:
            self.transaction = 1
        return self.transaction

    def next_frame(self, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.queue:
                return self.queue.pop(0)
            data = self.serial.read(max(1, self.serial.in_waiting))
            if data:
                self.queue.extend(self.reader.feed(data))
        return None

    def send_ack(self, frame, error=0, offset=None):
        if offset is None:
            offset = len(self.pcm)
        self.serial.write(self.pack_ack(self.ACK, frame.transaction, frame.type,
                                        frame.sequence, offset, error))

    def send_nack(self, frame, error, offset=None):
        if offset is None:
            offset = len(self.pcm)
        self.serial.write(self.pack_ack(self.NACK, frame.transaction, frame.type,
                                        frame.sequence, offset, error))

    def wait_ack(self, transaction, original_type, sequence, offset, timeout=30, accepted_offsets=None):
        offsets = (offset,) if accepted_offsets is None else accepted_offsets
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.next_frame(max(0.01, deadline - time.monotonic()))
            if frame is None:
                break
            if frame.type == self.ABORT:
                raise DeviceAborted("device aborted transaction")
            if frame.type == self.LOG:
                print(frame.payload.decode("utf-8", errors="replace"), flush=True)
                continue
            if frame.type not in (self.ACK, self.NACK):
                continue
            if frame.transaction != transaction or len(frame.payload) != 8:
                continue
            original, acknowledged_sequence, acknowledged_offset, error = struct.unpack(
                "<BHIB", frame.payload)
            if original == original_type and acknowledged_sequence == sequence and acknowledged_offset in offsets:
                if frame.type == self.NACK:
                    raise RuntimeError(f"NACK type={original_type} sequence={sequence} error={error}")
                if error:
                    raise RuntimeError(f"ACK error type={original_type} error={error}")
                return error
        raise TimeoutError(f"ACK timeout type={original_type} sequence={sequence} offset={offset}")

    def handle_rec_start(self, frame):
        if len(frame.payload) != 12:
            self.send_nack(frame, 1)
            return
        sample_rate, total_bytes, _crc = struct.unpack("<III", frame.payload)
        if sample_rate != 48000 or total_bytes != PCM_BYTES:
            self.send_nack(frame, 1)
            return
        self.rec_transaction = frame.transaction
        self.rec_size = total_bytes
        self.rec_expected_sequence = 1
        self.pcm = bytearray()
        self.send_ack(frame, offset=0)

    def handle_rec_data(self, frame):
        if frame.transaction != self.rec_transaction:
            self.send_nack(frame, 1)
            return
        if frame.sequence < self.rec_expected_sequence:
            self.send_ack(frame)
            return
        if frame.sequence != self.rec_expected_sequence or len(self.pcm) + len(frame.payload) > self.rec_size:
            self.send_nack(frame, 2)
            return
        self.pcm.extend(frame.payload)
        self.rec_expected_sequence += 1
        self.send_ack(frame)

    def handle_rec_end(self, frame):
        expected_crc = struct.unpack("<I", frame.payload)[0] if len(frame.payload) == 4 else None
        valid = (frame.transaction == self.rec_transaction and
                 frame.sequence == self.rec_expected_sequence and
                 len(self.pcm) == self.rec_size and expected_crc == zlib.crc32(self.pcm) & 0xFFFFFFFF)
        if not valid:
            self.send_nack(frame, 3)
            self.rec_transaction = None
            return
        self.send_ack(frame, offset=len(self.pcm))
        pcm = bytes(self.pcm)
        self.rec_transaction = None
        self.process_recording(pcm)

    def query_cache(self, recognition):
        transaction = self.next_transaction()
        name = _safe_name(recognition.scientific_name).encode("ascii")[:47]
        map_version = recognition.map_version.encode("ascii")[:64]
        payload = name.ljust(48, b"\0") + map_version.ljust(65, b"\0")
        self.serial.write(self.pack_frame(self.CACHE_QUERY, transaction, 0, payload))
        try:
            self.wait_ack(transaction, self.CACHE_QUERY, 0, 0,
                          accepted_offsets=(0, RGB565_BYTES))
            return True
        except (RuntimeError, TimeoutError) as error:
            print(f"cache miss: {error}", flush=True)
            return False

    def write_frame(self, frame_type, transaction, sequence, payload):
        frame = self.pack_frame(frame_type, transaction, sequence, payload)
        for offset in range(0, len(frame), 64):
            part = frame[offset:offset + 64]
            if self.serial.write(part) != len(part):
                raise RuntimeError(f"short serial write type={frame_type} offset={offset}")

    def send_file(self, kind, scientific_name, path):
        data = Path(path).read_bytes()
        print(f"sending file: kind={kind} bytes={len(data)}", flush=True)
        crc = zlib.crc32(data) & 0xFFFFFFFF
        transaction = self.next_transaction()
        name = _safe_name(scientific_name).encode("ascii")[:47]
        payload = bytes([kind]) + name.ljust(48, b"\0") + struct.pack("<II", len(data), crc)
        self.write_frame(self.FILE_BEGIN, transaction, 0, payload)
        self.wait_ack(transaction, self.FILE_BEGIN, 0, 0)
        sequence = 0
        for offset in range(0, len(data), 256):
            chunk = data[offset:offset + 256]
            self.write_frame(self.FILE_DATA, transaction, sequence, chunk)
            self.wait_ack(transaction, self.FILE_DATA, sequence, offset + len(chunk))
            if sequence % 32 == 0:
                print(f"file progress: kind={kind} offset={offset + len(chunk)}/{len(data)}", flush=True)
            sequence += 1
        self.write_frame(self.FILE_END, transaction, sequence, struct.pack("<I", crc))
        self.wait_ack(transaction, self.FILE_END, sequence, len(data))

    def send_result(self, recognition, cache_status):
        transaction = self.next_transaction()
        lines = [
            f"scientific={recognition.scientific_name}",
            f"en={recognition.english_name}",
            f"confidence={recognition.confidence:.8f}",
            f"speciesIndex={recognition.species_index}",
            f"mapVersion={recognition.map_version}",
            f"cacheStatus={cache_status}",
        ]
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        if len(payload) > 2048:
            raise ValueError("result too large")
        self.serial.write(self.pack_frame(self.RESULT, transaction, 0, payload))

    def start_manual_capture(self):
        if os.environ.get("PERCH_AUDIO_INPUT", "device").lower() != "dji":
            print("manual capture requires PERCH_AUDIO_INPUT=dji", flush=True)
            self.send_result(Recognition("Capture error", "Capture error", 0.0, -1, ""), 1)
            return
        self.cancel_manual_capture()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            self.manual_path = Path(handle.name)
        device = os.environ.get("PERCH_AVFOUNDATION_DEVICE", ":0")
        self.manual_process = subprocess.Popen([
            "ffmpeg", "-y", "-v", "error", "-f", "avfoundation", "-i", device,
            "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(self.manual_path),
        ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        print("dji: manual recording started", flush=True)

    def cancel_manual_capture(self):
        process = getattr(self, "manual_process", None)
        path = getattr(self, "manual_path", None)
        self.manual_process = None
        self.manual_path = None
        if process is not None:
            try:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        if path is not None:
            Path(path).unlink(missing_ok=True)

    def stop_manual_capture(self):
        process = self.manual_process
        path = self.manual_path
        if process is None or path is None:
            return
        self.manual_process = None
        self.manual_path = None
        try:
            try:
                process.communicate(b"q", timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            pcm = read_wav_mono(path)
            recognition = recognize_long_pcm(pcm)
            self.deliver_recording(pcm, recognition)
        except Exception as error:
            print(f"manual recording error: {error}", flush=True)
            try:
                self.send_result(Recognition("Capture error", "Capture error", 0.0, -1, ""), 1)
            except Exception as send_error:
                print(f"manual recording result error: {send_error}", flush=True)
        finally:
            path.unlink(missing_ok=True)

    def handle_device_log(self, frame):
        message = frame.payload.decode("utf-8", errors="replace")
        print(message, flush=True)
        if message == "app: manual record begin":
            self.start_manual_capture()
        elif message == "app: manual record end":
            self.stop_manual_capture()
        elif message == "app: manual record cancel":
            self.cancel_manual_capture()

    def process_recording(self, pcm):
        pcm = capture_external_pcm() or pcm
        try:
            recognition = recognize_pcm(pcm)
        except Exception:
            save_recording_diagnostics(pcm, None)
            raise
        self.deliver_recording(pcm, recognition)

    def deliver_recording(self, pcm, recognition):
        save_recording_diagnostics(pcm, recognition)
        summary = dict(recognition.__dict__)
        summary.pop("candidates", None)
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        cache_status = 1
        if recognition.confidence >= 0.60:
            if not self.query_cache(recognition):
                try:
                    cached = make_cache(recognition.scientific_name)
                    sticker_size = cached["sticker"].stat().st_size
                    if sticker_size != RGB565_BYTES:
                        raise RuntimeError(f"invalid sticker size {sticker_size}")
                    self.send_file(FILE_STICKER, recognition.scientific_name, cached["sticker"])
                    self.send_file(FILE_META, recognition.scientific_name, cached["meta"])
                    cache_status = 0
                except Exception as error:
                    cache_status = 4 if "error=4" in str(error) else 3
                    print(f"resource error: {error}", flush=True)
            else:
                cache_status = 0
        self.send_result(recognition, cache_status)

    def run(self):
        while True:
            frame = self.next_frame()
            if frame is None:
                print("waiting for device...", flush=True)
                continue
            try:
                if frame.type == self.REC_START:
                    self.handle_rec_start(frame)
                elif frame.type == self.REC_DATA:
                    self.handle_rec_data(frame)
                elif frame.type == self.REC_END:
                    self.handle_rec_end(frame)
                elif frame.type == self.ABORT:
                    raise DeviceAborted("device aborted")
                elif frame.type == self.LOG:
                    self.handle_device_log(frame)
            except DeviceAborted:
                self.cancel_manual_capture()
                self.rec_transaction = None
                self.rec_size = 0
                self.rec_expected_sequence = 1
                self.pcm = bytearray()
                print("device transaction aborted; listening again", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", help="48 kHz mono WAV to identify")
    parser.add_argument("--cache", action="store_true", help="also generate sticker/meta cache")
    parser.add_argument("--listen", action="store_true", help="listen for PBRD/1 device recordings")
    parser.add_argument("--port", default="/dev/cu.usbmodem3101")
    args = parser.parse_args()
    if args.listen:
        SerialBirdnetHost(args.port).run()
        return
    if not args.self_test:
        parser.error("--self-test is required unless --listen is used")
    result = recognize_pcm(read_wav_mono(Path(args.self_test)))
    print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
    if args.cache and result.confidence >= 0.60:
        print(json.dumps(make_cache(result.scientific_name), ensure_ascii=False,
                         default=str, indent=2))


if __name__ == "__main__":
    main()
