#!/usr/bin/env python3
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

from birdnet_bridge import (
    FILE_STICKER,
    RGB565_BYTES,
    Recognition,
    SerialBirdnetHost,
    load_map,
    lookup_species_index,
    metadata_for,
    recognition_from_predictions,
    rgb565_from_webp,
)
from birdnet_protocol import (
    ABORT, ACK, CACHE_QUERY, FILE_BEGIN, FILE_DATA, FILE_END, LOG, NACK,
    FrameReader, pack_ack, pack_frame,
)


ALBUM_HTML = r'''
<h2>How big is the Swinhoe's White-eye?</h2>
<p>The Swinhoe's White-eye is about ≈11 cm long and weighs around 11 g.</p>
<p>It is most often recorded in China, United States and Singapore.</p>
<p>At the hotspots we track, it is recorded most in April, October, November and December (Northern Hemisphere).</p>
<p>eBird records via GBIF up to 2024-12-31. A record means someone listed it; more records partly mean more birders, not more birds.</p>
<p>Data: eBird (via GBIF, CC BY 4.0) · AVONET</p>
'''


class FakeCacheSerial:
    def __init__(self, hit, respond=True):
        self.buffer = bytearray()
        self.hit = hit
        self.respond = respond

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, length):
        data = bytes(self.buffer[:length])
        del self.buffer[:length]
        return data

    def write(self, _data):
        if not self.respond:
            return len(_data)
        offset = RGB565_BYTES if self.hit else 0
        error = 0 if self.hit else 1
        self.buffer.extend(pack_ack(ACK, 1, CACHE_QUERY, 0, offset, error))
        return len(_data)


class FakeFileSerial:
    def __init__(self):
        self.buffer = bytearray()
        self.frames = []
        self.reader = FrameReader()
        self.received = 0
        self.write_sizes = []

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, length):
        data = bytes(self.buffer[:length])
        del self.buffer[:length]
        return data

    def flush(self):
        pass

    def write(self, data):
        self.write_sizes.append(len(data))
        frames = self.reader.feed(data)
        self.frames.extend(frames)
        for frame in frames:
            if frame.type == FILE_BEGIN:
                self.received = 0
                offset = 0
            elif frame.type == FILE_DATA:
                self.received += len(frame.payload)
                offset = self.received
            else:
                offset = self.received
            self.buffer.extend(pack_ack(ACK, frame.transaction, frame.type,
                                        frame.sequence, offset, 0))
        return len(data)


class SerialFileTests(unittest.TestCase):
    def test_file_data_chunks_are_bounded_to_256_bytes(self):
        serial = FakeFileSerial()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = serial
        host.reader = FrameReader()
        host.queue = []
        host.transaction = 0
        host.ABORT = ABORT
        host.ACK = ACK
        host.NACK = NACK
        host.FILE_BEGIN = FILE_BEGIN
        host.FILE_DATA = FILE_DATA
        host.FILE_END = FILE_END
        host.CACHE_QUERY = CACHE_QUERY
        host.LOG = LOG
        host.pack_frame = pack_frame
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(bytes(range(250)) * 4)
            host.send_file(FILE_STICKER, "Poecile atricapillus", path)
        chunks = [frame.payload for frame in serial.frames if frame.type == FILE_DATA]
        self.assertEqual(len(b"".join(chunks)), 1000)
        self.assertTrue(all(len(chunk) <= 256 for chunk in chunks))
        self.assertTrue(all(size <= 64 for size in serial.write_sizes))


class SerialCacheTests(unittest.TestCase):
    def query(self, hit, respond=True):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = FakeCacheSerial(hit, respond)
        host.reader = FrameReader()
        host.queue = []
        host.transaction = 0
        host.ABORT = ABORT
        host.ACK = ACK
        host.NACK = NACK
        host.CACHE_QUERY = CACHE_QUERY
        host.FILE_BEGIN = FILE_BEGIN
        host.FILE_DATA = FILE_DATA
        host.FILE_END = FILE_END
        host.LOG = LOG
        host.pack_frame = pack_frame
        recognition = Recognition("Poecile atricapillus", "Black-capped Chickadee", 0.82, 1, "test-map")
        times = iter(range(32))
        with mock.patch("birdnet_bridge.time.monotonic", side_effect=lambda: next(times, 31)):
            try:
                return host.query_cache(recognition)
            except TimeoutError:
                return None

    def test_cache_hit_accepts_sticker_size_offset(self):
        self.assertTrue(self.query(hit=True))

    def test_cache_miss_returns_false(self):
        self.assertFalse(self.query(hit=False))

    def test_cache_timeout_returns_false_instead_of_crashing(self):
        self.assertIs(self.query(hit=True, respond=False), False)


class ResourceTests(unittest.TestCase):
    def test_swinhoe_metadata(self):
        recognition = Recognition("Zosterops simplex", "Swinhoe's White-eye", 0.91, 114, "test-map")
        species_row = {"authority": "Swinhoe, 1861",
                       "names": {"en": "Swinhoe's White-eye", "zh-Hans": "暗绿绣眼鸟"}}
        sticker_row = {"file": "stickers/Passeriformes/Zosteropidae/Zosterops_simplex.webp",
                       "page": "https://birdalbum.com/birds/swinhoes-white-eye/",
                       "license": "CC-BY-4.0"}
        meta = metadata_for(recognition, species_row, sticker_row, ALBUM_HTML)
        self.assertEqual(meta["zh"], "暗绿绣眼鸟")
        self.assertEqual(meta["en"], "Swinhoe's White-eye")
        self.assertEqual(meta["scientific"], "Zosterops simplex")
        self.assertEqual(meta["authority"], "Swinhoe, 1861")
        self.assertEqual(meta["length"], "约11厘米")
        self.assertEqual(meta["mass"], "约11克")
        self.assertEqual(meta["months"], "4月、10–12月记录最多（北半球）")
        self.assertEqual(meta["places"], "中国、美国、新加坡记录较多")
        self.assertEqual(meta["recordCutoff"], "2024-12-31")
        self.assertEqual(meta["speciesIndex"], 114)
        self.assertIn("CC BY 4.0", meta["stickerCredit"])
        self.assertIn("观鸟记录", meta["recordBasis"])

    def test_chinese_album_metadata(self):
        recognition = Recognition("Poecile atricapillus", "Black-capped Chickadee", 0.81, 1, "test-map")
        species_row = {"authority": "(Linnaeus, 1766)",
                       "names": {"en": "Black-capped Chickadee", "zh-Hans": "黑顶山雀"}}
        html = r'''
        <p class="dims"><span><b>12厘米</b><small>体长</small></span><span><b>11克</b><small>体重</small></span></p>
        <p>黑顶山雀体长约12厘米，体重约11克。</p>
        <p class="best"><b>4月、10–12月记录最多</b> <i>·</i> 最常在美国、加拿大和圣皮埃尔和密克隆群岛</p>
        <div class="bar pk"><span style="height:100%"></span><em>4</em></div>
        <div class="bar pk"><span style="height:100%"></span><em>10</em></div>
        <div class="bar pk"><span style="height:100%"></span><em>11</em></div>
        <div class="bar pk"><span style="height:100%"></span><em>12</em></div>
        <p class="note">eBird记录（经GBIF），截至2024-12-31。</p>
        <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>
        '''
        meta = metadata_for(recognition, species_row, {"page": "https://birdalbum.com/birds/black-capped-chickadee/"}, html)
        self.assertEqual(meta["length"], "约12厘米")
        self.assertEqual(meta["mass"], "约11克")
        self.assertEqual(meta["months"], "4月、10–12月记录最多（北半球）")
        self.assertEqual(meta["places"], "美国、加拿大、圣皮埃尔和密克隆群岛记录较多")
        self.assertEqual(meta["recordCutoff"], "2024-12-31")
        self.assertIn("CC BY 4.0", meta["stickerCredit"])
        self.assertIn("GBIF", meta["dataCredit"])

    def test_record_stats_without_reuse_terms_are_missing(self):
        recognition = Recognition("Poecile atricapillus", "Black-capped Chickadee", 0.81, 1, "test-map")
        html = r'''
        <p>黑顶山雀体长约12厘米，体重约11克。</p>
        <p class="best"><b>5月记录最多</b> <i>·</i> 最常在美国、加拿大</p>
        <div class="bar pk"><span style="height:100%"></span><em>5</em></div>
        <p class="note">eBird记录（经GBIF），截至2024-12-31。</p>
        '''
        meta = metadata_for(recognition, {}, {}, html)
        self.assertEqual(meta["length"], "约12厘米")
        self.assertEqual(meta["mass"], "约11克")
        self.assertEqual(meta["months"], "暂无资料")
        self.assertEqual(meta["places"], "暂无资料")
        self.assertEqual(meta["recordCutoff"], "暂无资料")
        self.assertEqual(meta["dataCredit"], "暂无资料")

    def test_missing_data_and_unknown_species(self):
        recognition = Recognition("Unknown bird", "Unknown", 0.2, -1, "test-map")
        meta = metadata_for(recognition, {}, {}, "")
        self.assertEqual(meta["length"], "暂无资料")
        self.assertEqual(meta["mass"], "暂无资料")
        self.assertEqual(meta["months"], "暂无资料")
        self.assertEqual(meta["places"], "暂无资料")
        self.assertEqual(meta["speciesIndex"], -1)
        mapping = load_map()
        self.assertEqual(lookup_species_index("not a species", mapping), -1)
        self.assertEqual(lookup_species_index("zosterops_simplex", mapping), 114)

    def test_rgb565_conversion(self):
        image = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP")
        pixels = rgb565_from_webp(buffer.getvalue())
        self.assertEqual(len(pixels), 100352)
        self.assertEqual(pixels[:2], b"\x00\xf8")

    def test_structured_prediction_result(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Zosterops simplex_Swinhoe's White-eye", 0.91),
                    ("Parus minor_Japanese Tit", 0.42),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Zosterops simplex")
        self.assertEqual(result.english_name, "Swinhoe's White-eye")
        self.assertAlmostEqual(result.confidence, 0.91, places=5)
        self.assertEqual(result.species_index, 114)
        self.assertEqual(result.map_version, load_map()["mapVersion"])

    def test_empty_prediction_result(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([], dtype=[("species_name", object), ("confidence", np.float32)])

        with self.assertRaisesRegex(RuntimeError, "no predictions"):
            recognition_from_predictions(FakePredictions())


if __name__ == "__main__":
    unittest.main()
