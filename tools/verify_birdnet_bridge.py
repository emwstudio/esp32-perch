#!/usr/bin/env python3
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import urllib.error
import wave
from unittest import mock

import numpy as np
from PIL import Image

from birdnet_bridge import (
    FILE_STICKER,
    PCM_BYTES,
    RGB565_BYTES,
    Recognition,
    SerialBirdnetHost,
    SPECIES_URL,
    STICKERS_URL,
    capture_external_pcm,
    _download,
    _json_resource,
    load_map,
    lookup_species_index,
    metadata_for,
    recognize_long_pcm,
    recognition_from_predictions,
    recognize_pcm,
    resolve_species_resources,
    rgb565_from_webp,
    save_recording_diagnostics,
    validate_complete_metadata,
)
from birdnet_protocol import (
    ABORT, ACK, CACHE_QUERY, FILE_BEGIN, FILE_DATA, FILE_END, LOG, NACK,
    Frame, FrameReader, pack_ack, pack_frame,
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
        self.assertIn("SHA5B", meta["sourceCredit"])
        self.assertIn("CC BY-NC-SA 4.0", meta["sourceCredit"])
        self.assertIn("https://github.com/sha5b/Lyrebird", meta["sourceCredit"])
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

    def test_download_retries_transient_error_and_reuses_cache(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b"complete-data"

        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.CACHE_ROOT", Path(directory)), \
                    mock.patch("birdnet_bridge.urllib.request.urlopen",
                               side_effect=[urllib.error.URLError("SSL EOF"), FakeResponse()]) as fetch, \
                    mock.patch("birdnet_bridge.time.sleep"):
                data = _download("https://example.test/data", "data.bin")
                self.assertEqual(data, b"complete-data")
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(_download("https://example.test/data", "data.bin"), b"complete-data")
                self.assertEqual(fetch.call_count, 2)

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

    def test_supported_species_outranks_non_bird_and_unsupported(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Human vocal_Human vocal", 0.99),
                    ("Engine_Engine", 0.95),
                    ("Pica pica_Eurasian Magpie", 0.82),
                    ("Unknown bird_Unknown", 0.75),
                    ("Zosterops simplex_Swinhoe's White-eye", 0.70),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Pica pica")
        self.assertEqual(result.species_index, 241)
        self.assertAlmostEqual(result.confidence, 0.82, places=5)
        self.assertEqual(len(result.candidates), 5)
        self.assertEqual(result.candidates[0]["scientific_name"], "Human vocal")
        self.assertEqual(result.candidates[0]["species_index"], -1)

    def test_sticker_backed_bird_is_not_replaced_by_low_confidence_species(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Streptopelia chinensis_Spotted Dove", 0.7189481854438782),
                    ("Cygnus columbianus_Tundra Swan", 0.01913130097091198),
                    ("Streptopelia decaocto_Eurasian Collared-Dove", 0.01905978098511696),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Streptopelia chinensis")
        self.assertEqual(result.english_name, "Spotted Dove")
        self.assertEqual(result.species_index, -1)
        self.assertAlmostEqual(result.confidence, 0.718948, places=5)

    def test_close_candidates_prefer_china_distribution(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Zenaida asiatica_White-winged Dove", 0.7330207824707031),
                    ("Streptopelia chinensis_Spotted Dove", 0.7233171463012695),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Streptopelia chinensis")
        self.assertAlmostEqual(result.confidence, 0.723317, places=5)

    def test_distant_candidates_keep_highest_confidence(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Zenaida asiatica_White-winged Dove", 0.80),
                    ("Streptopelia chinensis_Spotted Dove", 0.70),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Zenaida asiatica")
        self.assertAlmostEqual(result.confidence, 0.80, places=5)

    def test_bird_without_complete_sticker_data_is_not_selected(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Unknown bird_Unknown", 0.85),
                    ("Pica pica_Eurasian Magpie", 0.82),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Pica pica")
        self.assertEqual(result.species_index, 241)

    def test_unsupported_predictions_fall_back_to_first(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Human vocal_Human vocal", 0.99),
                    ("Engine_Engine", 0.80),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        result = recognition_from_predictions(FakePredictions())
        self.assertEqual(result.scientific_name, "Human vocal")
        self.assertEqual(result.species_index, -1)
        self.assertAlmostEqual(result.confidence, 0.99, places=5)
        self.assertEqual(len(result.candidates), 2)

    def test_recognize_pcm_requests_five_candidates(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([
                    ("Pica pica_Eurasian Magpie", 0.82),
                ], dtype=[("species_name", object), ("confidence", np.float32)])

        class FakeModel:
            def __init__(self):
                self.top_k = None

            def predict(self, _path, top_k, n_workers, default_confidence_threshold):
                self.top_k = top_k
                self.n_workers = n_workers
                self.threshold = default_confidence_threshold
                return FakePredictions()

        model = FakeModel()
        with mock.patch("birdnet_bridge.MODEL", model):
            recognize_pcm(bytes(PCM_BYTES))
        self.assertEqual(model.top_k, 5)
        self.assertEqual(model.n_workers, 1)
        self.assertEqual(model.threshold, 0.0)

    def test_empty_prediction_result(self):
        class FakePredictions:
            def to_structured_array(self):
                return np.array([], dtype=[("species_name", object), ("confidence", np.float32)])

        with self.assertRaisesRegex(RuntimeError, "no predictions"):
            recognition_from_predictions(FakePredictions())


class DiagnosticsTests(unittest.TestCase):
    def recognition(self):
        candidates = [
            {"scientific_name": f"Candidate {index}", "english_name": f"Bird {index}",
             "confidence": 0.9 - index * 0.1, "species_index": -1}
            for index in range(5)
        ]
        return Recognition("Pica pica", "Eurasian Magpie", 0.82, 241, "test-map", candidates)

    def test_long_recording_selects_best_overlapping_window(self):
        results = [
            Recognition("Alpha one", "One", 0.20, 1, "test-map"),
            Recognition("Beta two", "Two", 0.90, 2, "test-map"),
            Recognition("Gamma three", "Three", 0.40, 3, "test-map"),
        ]
        with mock.patch("birdnet_bridge.recognize_pcm", side_effect=results) as recognize:
            best = recognize_long_pcm(bytes(PCM_BYTES * 2))
        self.assertEqual(best.scientific_name, "Beta two")
        self.assertEqual(recognize.call_count, 3)

    def test_long_recording_rejects_short_audio(self):
        with self.assertRaisesRegex(RuntimeError, "shorter than 3 seconds"):
            recognize_long_pcm(bytes(PCM_BYTES - 2))

    def test_manual_log_dispatches_capture_commands(self):
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.start_manual_capture = mock.Mock()
        host.stop_manual_capture = mock.Mock()
        host.cancel_manual_capture = mock.Mock()
        host.handle_device_log(Frame(LOG, 0, 0, 0, b"app: manual record begin"))
        host.handle_device_log(Frame(LOG, 0, 0, 0, b"app: manual record end"))
        host.handle_device_log(Frame(LOG, 0, 0, 0, b"app: manual record cancel"))
        host.start_manual_capture.assert_called_once()
        host.stop_manual_capture.assert_called_once()
        host.cancel_manual_capture.assert_called_once()

    def test_stop_manual_capture_delivers_full_recording(self):
        recognition = self.recognition()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        process = mock.Mock()
        process.communicate.return_value = (b"", b"")
        host.manual_process = process
        host.deliver_recording = mock.Mock()
        pcm = bytes(PCM_BYTES * 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manual.wav"
            path.write_bytes(b"wav")
            host.manual_path = path
            with mock.patch("birdnet_bridge.read_wav_mono", return_value=pcm), \
                    mock.patch("birdnet_bridge.recognize_long_pcm", return_value=recognition):
                host.stop_manual_capture()
            self.assertFalse(path.exists())
        process.communicate.assert_called_once_with(b"q", timeout=15)
        host.deliver_recording.assert_called_once_with(pcm, recognition)
        self.assertIsNone(host.manual_process)
        self.assertIsNone(host.manual_path)

    def test_stop_timeout_kills_process_then_delivers_recording(self):
        recognition = self.recognition()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        process = mock.Mock()
        process.communicate.side_effect = subprocess.TimeoutExpired("ffmpeg", 15)
        host.manual_process = process
        host.deliver_recording = mock.Mock()
        pcm = bytes(PCM_BYTES * 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manual.wav"
            path.write_bytes(b"wav")
            host.manual_path = path
            with mock.patch("birdnet_bridge.read_wav_mono", return_value=pcm), \
                    mock.patch("birdnet_bridge.recognize_long_pcm", return_value=recognition):
                host.stop_manual_capture()
            self.assertFalse(path.exists())
        process.kill.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        host.deliver_recording.assert_called_once_with(pcm, recognition)

    def test_default_input_does_not_call_ffmpeg(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run") as run:
            self.assertIsNone(capture_external_pcm())
            run.assert_not_called()

    def test_dji_capture_reads_three_seconds(self):
        def fake_run(command, **_kwargs):
            output = Path(command[-1])
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(48000)
                wav.writeframes(bytes(range(256)) * 1500)
            return object()

        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji",
                                          "PERCH_AVFOUNDATION_DEVICE": ":0"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run", side_effect=fake_run) as run:
            pcm = capture_external_pcm()
        self.assertEqual(len(pcm), PCM_BYTES)
        self.assertEqual(pcm, (bytes(range(256)) * 1500)[:PCM_BYTES])
        command = run.call_args.args[0]
        self.assertIn("avfoundation", command)
        self.assertIn(":0", command)
        self.assertIn("4", command)

    def test_dji_capture_rejects_short_audio(self):
        def fake_run(command, **_kwargs):
            output = Path(command[-1])
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(48000)
                wav.writeframes(bytes(48000 * 2))
            return object()

        with mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji"}, clear=True), \
                mock.patch("birdnet_bridge.subprocess.run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "shorter than 3 seconds"):
                capture_external_pcm()

    def test_process_recording_uses_dji_pcm(self):
        recognition = self.recognition()
        external = bytes(PCM_BYTES)
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.send_result = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.capture_external_pcm", return_value=external), \
                    mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition) as recognize, \
                    mock.patch.dict(os.environ, {"PERCH_AUDIO_INPUT": "dji",
                                                  "PERCH_DIAGNOSTICS_DIR": directory}, clear=True):
                host.process_recording(bytes([0xFF]) * PCM_BYTES)
            recognize.assert_called_once_with(external)

    def test_process_recording_saves_wav_and_five_candidates(self):
        recognition = self.recognition()
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.send_result = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition), \
                    mock.patch.dict(os.environ, {"PERCH_DIAGNOSTICS_DIR": directory}):
                host.process_recording(bytes(PCM_BYTES))
            wavs = list(Path(directory).glob("*.wav"))
            jsons = list(Path(directory).glob("*.json"))
            self.assertEqual(len(wavs), 1)
            self.assertEqual(len(jsons), 1)
            with wave.open(str(wavs[0]), "rb") as wav:
                self.assertEqual(wav.getframerate(), 48000)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getnframes(), 48000 * 3)
            payload = json.loads(jsons[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["recording"], wavs[0].name)
            self.assertEqual(payload["selected"]["scientific_name"], "Pica pica")
            self.assertNotIn("candidates", payload["selected"])
            self.assertEqual(len(payload["candidates"]), 5)
        host.send_result.assert_called_once()

    def test_supported_species_above_sixty_percent_prepares_result(self):
        recognition = Recognition("Pica pica", "Eurasian Magpie", 0.605296, 241, "test-map")
        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.query_cache = mock.Mock(return_value=True)
        host.send_result = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("birdnet_bridge.recognize_pcm", return_value=recognition), \
                    mock.patch.dict(os.environ, {"PERCH_DIAGNOSTICS_DIR": directory}):
                host.process_recording(bytes(PCM_BYTES))
        host.query_cache.assert_called_once_with(recognition)
        host.send_result.assert_called_once_with(recognition, 0)

    def test_failed_recognition_still_saves_wav(self):
        with tempfile.TemporaryDirectory() as directory:
            wav_path, json_path = save_recording_diagnostics(bytes(PCM_BYTES), None, Path(directory))
            self.assertTrue(wav_path.exists())
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertIsNone(payload["selected"])
            self.assertEqual(payload["candidates"], [])


class SpeciesResourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.species = _json_resource(SPECIES_URL, "species.json")
        cls.stickers = _json_resource(STICKERS_URL, "stickers.json")

    def test_exact_scientific_match(self):
        species, sticker = resolve_species_resources("Zosterops simplex", self.species, self.stickers)
        self.assertEqual(species["scientificName"], "Zosterops simplex")
        self.assertTrue(sticker["file"])

    def test_unique_english_match(self):
        species, sticker = resolve_species_resources("troglodytes troglodytes", self.species, self.stickers)
        self.assertEqual(species["scientificName"], "Nannus troglodytes")
        self.assertTrue(sticker["file"])

    def test_verified_aliases(self):
        aliases = {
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
        self.assertEqual(len(aliases), 17)
        for original, canonical in aliases.items():
            with self.subTest(original=original):
                species, sticker = resolve_species_resources(original, self.species, self.stickers)
                self.assertEqual(species["scientificName"], canonical)
                self.assertTrue(sticker["file"])

    def test_unknown_and_multiple_english_matches_are_rejected(self):
        with self.assertRaises(ValueError):
            resolve_species_resources("not a bird", self.species, self.stickers)
        species = {"species": [
            {"scientificName": "Alpha one", "names": {"en": "Same bird"}},
            {"scientificName": "Beta two", "names": {"en": "Same bird"}},
        ]}
        stickers = {"stickers": []}
        with self.assertRaises(ValueError):
            resolve_species_resources("fake species", species, stickers)

    def test_local_chinese_name_and_canonical_metadata(self):
        species, sticker = resolve_species_resources("camaroptera brachyura", self.species, self.stickers)
        recognition = Recognition("Camaroptera brachyura", "Bleating Camaroptera", 0.9, 1576, "test-map")
        meta = metadata_for(recognition, species, sticker, ALBUM_HTML)
        self.assertEqual(meta["zh"], "绿背拱翅莺")
        self.assertEqual(meta["speciesIndex"], 1576)
        species, sticker = resolve_species_resources("parus minor", self.species, self.stickers)
        recognition = Recognition("Parus minor", "Japanese great tit", 0.9, 0, "test-map")
        meta = metadata_for(recognition, species, sticker, ALBUM_HTML)
        self.assertEqual(meta["scientific"], "Parus cinereus")
        self.assertEqual(meta["matchScientific"], "Parus minor")
        self.assertEqual(meta["speciesIndex"], 0)

    def test_spotted_dove_complete_metadata_allows_no_synthesis(self):
        species, sticker = resolve_species_resources("streptopelia chinensis", self.species, self.stickers)
        recognition = Recognition("Streptopelia chinensis", "Spotted Dove", 0.718948, -1, "test-map")
        meta = metadata_for(recognition, species, sticker, ALBUM_HTML)
        self.assertEqual(meta["zh"], "珠颈斑鸠")
        self.assertEqual(meta["scientific"], "Spilopelia chinensis")
        self.assertEqual(meta["matchScientific"], "Streptopelia chinensis")
        self.assertEqual(meta["speciesIndex"], -1)
        validate_complete_metadata(meta, bytes(RGB565_BYTES))

    def test_complete_metadata_validation(self):
        species, sticker = resolve_species_resources("Zosterops simplex", self.species, self.stickers)
        recognition = Recognition("Zosterops simplex", "Swinhoe's White-eye", 0.91, 114, "test-map")
        valid = metadata_for(recognition, species, sticker, ALBUM_HTML)
        validate_complete_metadata(valid, bytes(RGB565_BYTES))
        for field, value in (("zh", ""), ("scientific", ""), ("authority", ""), ("speciesIndex", -2)):
            with self.subTest(field=field):
                invalid = dict(valid)
                invalid[field] = value
                with self.assertRaises(ValueError):
                    validate_complete_metadata(invalid, bytes(RGB565_BYTES))
        with self.assertRaises(ValueError):
            validate_complete_metadata(valid, b"")


if __name__ == "__main__":
    unittest.main()
