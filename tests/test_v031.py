"""v0.3.1 审计修复回归测试。

覆盖：本地化文件纳入与优先级、vtex extra-data 偏移/内嵌 PNG
最大 mip、Steam 手动路径清洗/库枚举/回退、模板热加载清旧层与
相同向量去重、强化按内部名键控、图标候选全试与 slug 目录限制、
图标阶段容错保 catalog。
"""
import hashlib
import json
import random
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from midway_hud.data_pack import DataPack, load_seed, merge_catalog
from midway_hud.extract import catalog as catalog_mod
from midway_hud.extract import steam as steam_mod
from midway_hud.extract.catalog import run_extraction
from midway_hud.extract.steam import find_dota_install, normalize_dota_path
from midway_hud.extract.vtex import decode_vtex
from midway_hud.vision.frame import Frame
from midway_hud.vision.templates import TemplateLibrary

from test_v030 import build_vpk, make_fixture_dota, png_bytes, vtex_wrap


def pattern(name: str, size: int = 48) -> Frame:
    seed = int(hashlib.md5(name.encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    cells, cell = 6, size // 6
    frame = Frame.blank(size, size, (30, 30, 30))
    for cy in range(cells):
        for cx in range(cells):
            v = rng.randint(40, 255)
            frame = frame.fill_rect(cx * cell, cy * cell, cell, cell,
                                    (v, (v * 7) % 256, (v * 13) % 256))
    return frame


def make_dota(root: Path, entries) -> Path:
    dota = root / "dota 2 beta"
    (dota / "game" / "dota").mkdir(parents=True)
    build_vpk(dota / "game" / "dota" / "pak01_dir.vpk", entries)
    return dota


def loc_file(pairs: dict) -> bytes:
    body = " ".join(f'"{k}" "{v}"' for k, v in pairs.items())
    return f'"lang" {{ "Tokens" {{ {body} }} }}'.encode()


# ------------------------------------------------------------ (1) 本地化

class LocalizationTests(unittest.TestCase):
    def test_abilities_items_included_activity_names_win(self):
        items = '''"DOTAAbilities" {
          "item_alpha" { "ItemCost" "100" }
          "item_beta" { "ItemCost" "200" }
          "item_gamma" { "ItemCost" "300" }
          "item_delta" { "ItemCost" "400" }
        }'''
        tok = "DOTA_Tooltip_ability_item_"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dota = make_dota(root, [
                ("scripts/npc/npc_items.txt", items.encode(), 0x7FFF),
                ("resource/abilities_schinese.txt", loc_file({
                    tok + "alpha": "技能名甲", tok + "beta": "普通名乙",
                    tok + "gamma": "普通名丙"}), 0x7FFF),
                ("resource/items_schinese.txt", loc_file({
                    tok + "delta": "物品名丁"}), 0x7FFF),
                ("resource/items_english.txt", loc_file({
                    tok + "alpha": "Alpha Item"}), 0x7FFF),
                ("resource/dota_schinese.txt", loc_file({
                    tok + "beta": "本体名乙"}), 0x7FFF),
                ("resource/addon_schinese.txt", loc_file({
                    tok + "beta": "活动名乙", tok + "gamma": "活动名丙"}),
                 0x7FFF),
                ("resource/dark_carnival_schinese.txt", loc_file({
                    tok + "gamma": "嘉年华名丙"}), 0x7FFF),
            ])
            out = root / "config"
            run_extraction(dota, out)
            catalog = json.loads((out / "catalog.json").read_text(
                encoding="utf-8"))
            got = catalog["items"]
            # abilities_/items_ 文件被纳入
            self.assertEqual(got["item_alpha"]["name_zh"], "技能名甲")
            self.assertEqual(got["item_alpha"]["name_en"], "Alpha Item")
            self.assertEqual(got["item_delta"]["name_zh"], "物品名丁")
            # addon 覆盖 abilities/dota；dark_carnival 覆盖 addon
            self.assertEqual(got["item_beta"]["name_zh"], "活动名乙")
            self.assertEqual(got["item_gamma"]["name_zh"], "嘉年华名丙")


# ------------------------------------------------------------ (2) vtex

class VtexTests(unittest.TestCase):
    def test_extra_metadata_offset(self):
        # extra 表一项：etype=3(METADATA), eoffset=8（相对 offset
        # 字段 entry+4，指向 entry 后 12 字节处的 blob），esize=6
        extra = struct.pack("<III", 3, 8, 6) \
            + struct.pack("<HHH", 0, 4, 4)
        pixels = bytes(v for i in range(64)
                       for v in (i * 3 % 256, i * 5 % 256, 128, 255))
        frame, fmt = decode_vtex(
            vtex_wrap(8, 8, 4, pixels, extra=extra, extra_count=1))
        self.assertEqual(fmt, "RGBA8888")
        self.assertEqual((frame.width, frame.height), (4, 4))

    def test_embedded_png_picks_largest_mip(self):
        small = png_bytes(4, 4, (200, 30, 30))
        large = png_bytes(16, 16, (30, 200, 30))
        for payload in (small + large, large + small):
            frame, _ = decode_vtex(vtex_wrap(16, 16, 16, payload))
            self.assertEqual((frame.width, frame.height), (16, 16))
            self.assertEqual(frame.get(0, 0), (30, 200, 30))


# ------------------------------------------------------------ (3) Steam

class SteamManualPathTests(unittest.TestCase):
    def _fixture(self, root: Path):
        steam = root / "Steam"
        library = root / "SteamLibrary"
        dota = library / "steamapps" / "common" / "dota 2 beta"
        (dota / "game" / "dota").mkdir(parents=True)
        (dota / "game" / "dota" / "pak01_dir.vpk").write_bytes(b"x")
        (steam / "steamapps").mkdir(parents=True)
        (steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders" { "0" { "path" "%s" } "1" '
            '{ "path" "%s" } }' % (
                str(steam).replace("\\", "\\\\"),
                str(library).replace("\\", "\\\\")), encoding="utf-8")
        return steam, dota

    def test_quoted_steam_root_enumerates_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            steam, dota = self._fixture(Path(tmp))
            found, _ = find_dota_install(f'  "{steam}"  ')
            self.assertEqual(found, dota)
            self.assertEqual(normalize_dota_path(f" '{dota}' "), dota)

    def test_manual_failure_falls_back_to_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steam, dota = self._fixture(root)
            with mock.patch.object(steam_mod, "_registry_steam_paths",
                                   return_value=[]), \
                    mock.patch.object(steam_mod, "_common_steam_paths",
                                      return_value=[steam]):
                found, tried = find_dota_install(
                    str(root / "不存在的目录"))
            self.assertEqual(found, dota)
            self.assertTrue(any("自动查找" in t for t in tried))


# ------------------------------------------------- (4) 模板热加载/去重

class TemplateHotLoadTests(unittest.TestCase):
    def test_reload_clears_stale_extracted_keeps_builtin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builtin = root / "templates"
            (builtin / "souvenirs").mkdir(parents=True)
            pattern("builtin").save_png(
                builtin / "souvenirs" / "内置纪念品.png")
            extracted = root / "templates_extract"
            (extracted / "souvenirs").mkdir(parents=True)
            pattern("relic").save_png(
                extracted / "souvenirs" / "relic_x.png")
            (extracted / "aliases.json").write_text(
                json.dumps({"relic_x": "旧名"}), encoding="utf-8")

            library = TemplateLibrary(builtin)
            library.load(extracted)
            self.assertIn("旧名", library.templates["souvenirs"])
            self.assertIn("内置纪念品", library.templates["souvenirs"])

            # 改名后热加载：旧名不残留
            (extracted / "aliases.json").write_text(
                json.dumps({"relic_x": "新名"}), encoding="utf-8")
            library.load(extracted)
            self.assertIn("新名", library.templates["souvenirs"])
            self.assertNotIn("旧名", library.templates["souvenirs"])

            # 提取产物清空后热加载：提取模板全清，内置仍在
            (extracted / "souvenirs" / "relic_x.png").unlink()
            (extracted / "aliases.json").write_text("{}", encoding="utf-8")
            library.load(extracted)
            self.assertNotIn("新名", library.templates["souvenirs"])
            self.assertIn("内置纪念品", library.templates["souvenirs"])

    def test_identical_vectors_do_not_force_unknown(self):
        library = TemplateLibrary()
        icon = pattern("same-icon")
        library.add("items", "item_a", icon)
        library.add("items", "item_b", icon)  # 同向量重名
        library.add("items", "item_c", pattern("other-icon"))
        result = library.match("items", icon)
        self.assertTrue(result.known)
        self.assertIn(result.name, ("item_a", "item_b"))
        self.assertGreaterEqual(result.margin, library.min_margin)

    def test_catalog_mapping_keeps_different_names_unknown(self):
        library = TemplateLibrary(item_names={"item_a": "甲", "item_b": "乙"})
        icon = pattern("catalog-ambiguous")
        library.add("items", "item_a", icon)
        library.add("items", "item_b", icon)
        result = library.match("items", icon)
        self.assertIsNone(result.name)
        self.assertEqual(set(result.tied), {"item_a", "item_b"})


# ------------------------------------------------- (5) 强化内部名键控

class AugmentKeyTests(unittest.TestCase):
    def test_duplicate_zh_names_both_kept(self):
        catalog = {"augments": {
            "affix_one": {"name_zh": "同名强化", "name_en": "One",
                          "kind": "affix"},
            "affix_two": {"name_zh": "同名强化", "name_en": "Two",
                          "kind": "affix"},
            "affix_three": {"name_zh": "", "name_en": "Three",
                            "kind": "affix"},
        }}
        pack = DataPack(merge_catalog(load_seed(), catalog))
        self.assertEqual(set(pack.augments),
                         {"affix_one", "affix_two", "affix_three"})
        self.assertEqual(pack.augment_name_zh("affix_one"), "同名强化")
        self.assertEqual(pack.augment_name_zh("affix_two"), "同名强化")
        self.assertEqual(pack.augment_name_zh("affix_three"), "Three")


# ------------------------------------------- (6)(7) 图标候选与容错

class IconCandidateTests(unittest.TestCase):
    def test_equipment_icon_wins_over_cosmetic_with_same_name(self):
        texture = vtex_wrap(8, 8, 16, png_bytes())
        actual = "panorama/images/items/widget_png.vtex_c"
        cosmetic = "panorama/images/econ/items/axe/widget_png.vtex_c"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dota = self._dota_with_icons(root, [(cosmetic, texture, 0x7FFF),
                                                 (actual, texture, 0x7FFF)])
            run_extraction(dota, root / "config")
            catalog = catalog_mod.load_catalog(root / "config" / "catalog.json")
            self.assertEqual(catalog["items"]["item_widget"]["icon"], actual)

    def _dota_with_icons(self, root: Path, icon_entries,
                         name_en: str = "Shiny Widget"):
        items = '''"DOTAAbilities" {
          "item_widget" { "ItemCost" "100" }
        }'''
        english = loc_file(
            {"DOTA_Tooltip_ability_item_widget": name_en})
        return make_dota(root, [
            ("scripts/npc/npc_items.txt", items.encode(), 0x7FFF),
            ("resource/addon_english.txt", english, 0x7FFF),
            *icon_entries,
        ])

    def test_all_candidates_tried_beyond_four(self):
        # 前 4 个候选都是坏的（BC7 不支持），第 5 个才是好图；
        # 旧实现只试前 4 个会判失败。
        bad = vtex_wrap(4, 4, 20, b"\0" * 16)
        good = vtex_wrap(8, 8, 16, png_bytes())
        entries = [
            (f"panorama/images/items/{name}", bad, 0x7FFF)
            for name in ("item_widget_png.vtex_c", "item_widget.vtex_c",
                         "widget_png.vtex_c", "widget.vtex_c")
        ] + [("panorama/images/items/zzz_widget_png.vtex_c",
              good, 0x7FFF)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # slug zzz_widget 排序在最后，好图是第 5 个候选
            stats = run_extraction(
                self._dota_with_icons(root, entries, "Zzz Widget"),
                root / "config")
            self.assertEqual(stats["icons_ok"].get("items"), 1)

    def test_slug_only_under_icon_dirs(self):
        # slug 候选只在 portraits 目录有同名图：不应误用
        good = vtex_wrap(8, 8, 16, png_bytes())
        entries = [("panorama/images/portraits/shiny_widget_png.vtex_c",
                    good, 0x7FFF)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stats = run_extraction(self._dota_with_icons(root, entries),
                                   root / "config")
            self.assertEqual(stats["icons_ok"].get("items", 0), 0)
            self.assertEqual(stats["icons_failed"].get("items"), 1)

    def test_slug_under_spellicons_accepted(self):
        good = vtex_wrap(8, 8, 16, png_bytes())
        entries = [("panorama/images/spellicons/shiny_widget_png.vtex_c",
                    good, 0x7FFF)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stats = run_extraction(self._dota_with_icons(root, entries),
                                   root / "config")
            self.assertEqual(stats["icons_ok"].get("items"), 1)


class ExtractionRobustnessTests(unittest.TestCase):
    def test_one_icon_save_failure_keeps_catalog_and_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dota = make_fixture_dota(root)
            out = root / "config"
            # 占位目录让 greater_crit 图标 save_png 必失败
            (out / "templates_extract" / "items"
             / "item_greater_crit.png").mkdir(parents=True)
            stats = run_extraction(dota, out)
            self.assertTrue((out / "catalog.json").is_file())
            self.assertEqual(stats["items"], 2)
            # greater_crit 存盘失败 + ancient_shoe BC7 = 2 个失败，
            # 纪念品图标仍成功
            self.assertEqual(stats["icons_failed"]["items"], 2)
            self.assertEqual(stats["icons_ok"].get("souvenirs"), 1)

    def test_icon_stage_crash_still_writes_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dota = make_fixture_dota(root)
            out = root / "config"
            with mock.patch.object(
                    catalog_mod, "_extract_icons",
                    side_effect=RuntimeError("模拟图标阶段崩溃")):
                stats = run_extraction(dota, out)
            self.assertTrue((out / "catalog.json").is_file())
            self.assertEqual(stats["items"], 2)
            self.assertEqual(stats["souvenirs"], 1)
            self.assertIn("icon_stage_error", stats)
            catalog = json.loads((out / "catalog.json").read_text(
                encoding="utf-8"))
            self.assertIn("item_greater_crit", catalog["items"])


if __name__ == "__main__":
    unittest.main()
