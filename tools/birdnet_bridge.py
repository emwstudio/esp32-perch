#!/usr/bin/env python3
"""Offline BirdNET recognition and per-species cache generation for esp32-perch."""
import argparse
from dataclasses import dataclass
from datetime import date
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import urllib.request
import wave
import zlib

from PIL import Image, ImageOps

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


@dataclass(frozen=True)
class Recognition:
    scientific_name: str
    english_name: str
    confidence: float
    species_index: int
    map_version: str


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


def _download(url: str, cache_name: str) -> bytes:
    path = CACHE_ROOT / "http" / cache_name
    if path.exists():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "esp32-perch/1"})
    with urllib.request.urlopen(request, timeout=90) as response:
        data = response.read()
    path.write_bytes(data)
    return data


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
    return {
        "formatVersion": 1,
        "mapVersion": recognition.map_version,
        "zh": names.get("zh-Hans", recognition.english_name),
        "en": names.get("en", recognition.english_name),
        "scientific": recognition.scientific_name,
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
        "sourceCredit": sticker_row.get("page", MISSING),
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


def recognition_from_predictions(predictions) -> Recognition:
    rows = predictions.to_structured_array()
    if not len(rows):
        raise RuntimeError("BirdNET returned no predictions")
    row = rows[0]
    species_name = str(row["species_name"])
    scientific, separator, english = species_name.partition("_")
    if not separator:
        english = scientific
    mapping = load_map()
    return Recognition(scientific, english, float(row["confidence"]),
                       lookup_species_index(scientific, mapping), mapping["mapVersion"])


def recognize_pcm(pcm: bytes) -> Recognition:
    if len(pcm) != PCM_BYTES:
        raise ValueError(f"expected {PCM_BYTES} PCM bytes, got {len(pcm)}")
    global MODEL
    if MODEL is None:
        import birdnet
        MODEL = birdnet.load("acoustic", "2.4", "tf", library="litert")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
        path = Path(handle.name)
        with wave.open(handle, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(48000)
            wav.writeframes(pcm)
    try:
        predictions = MODEL.predict(str(path), top_k=1, n_workers=1,
                                    default_confidence_threshold=0.0)
        return recognition_from_predictions(predictions)
    finally:
        path.unlink(missing_ok=True)


def _safe_name(scientific_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", scientific_name)


def make_cache(scientific_name: str, output_root=None) -> dict:
    mapping = load_map()
    species_index = lookup_species_index(scientific_name, mapping)
    index = _json_resource(STICKERS_URL, "stickers.json")
    species_document = _json_resource(SPECIES_URL, "species.json")
    sticker_row = next((row for row in index["stickers"]
                        if normalize_scientific(row["scientificName"]) == normalize_scientific(scientific_name)), {})
    species_row = next((row for row in species_document["species"]
                        if normalize_scientific(row["scientificName"]) == normalize_scientific(scientific_name)), {})
    page = sticker_row.get("page", "")
    album_url = page.replace("birdalbum.com/birds/", "birdalbum.com/zh/birds/") if page else ""
    album_html = _download(album_url, f"{_safe_name(scientific_name)}.html").decode("utf-8") if album_url else ""
    recognition = Recognition(scientific_name, species_row.get("names", {}).get("en", scientific_name),
                              0.0, species_index, mapping["mapVersion"])
    metadata = metadata_for(recognition, species_row, sticker_row, album_html)
    pixels = _download(f"{DATA_ROOT}/{sticker_row['file']}", _safe_name(sticker_row["file"])) if sticker_row.get("file") else b""
    rgb565 = rgb565_from_webp(pixels) if pixels else b""
    metadata["stickerCrc"] = f"{zlib.crc32(rgb565) & 0xFFFFFFFF:08x}"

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", required=True, help="48 kHz mono WAV to identify")
    parser.add_argument("--cache", action="store_true", help="also generate sticker/meta cache")
    args = parser.parse_args()
    result = recognize_pcm(read_wav_mono(Path(args.self_test)))
    print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
    if args.cache and result.confidence >= 0.65:
        print(json.dumps(make_cache(result.scientific_name), ensure_ascii=False,
                         default=str, indent=2))


if __name__ == "__main__":
    main()
