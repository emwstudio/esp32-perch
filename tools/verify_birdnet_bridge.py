#!/usr/bin/env python3
import io
import json
import unittest

import numpy as np
from PIL import Image

from birdnet_bridge import (
    Recognition,
    load_map,
    lookup_species_index,
    metadata_for,
    recognition_from_predictions,
    rgb565_from_webp,
)


ALBUM_HTML = r'''
<h2>How big is the Swinhoe's White-eye?</h2>
<p>The Swinhoe's White-eye is about ≈11 cm long and weighs around 11 g.</p>
<p>It is most often recorded in China, United States and Singapore.</p>
<p>At the hotspots we track, it is recorded most in April, October, November and December (Northern Hemisphere).</p>
<p>eBird records via GBIF up to 2024-12-31. A record means someone listed it; more records partly mean more birders, not more birds.</p>
<p>Data: eBird (via GBIF, CC BY 4.0) · AVONET</p>
'''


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
