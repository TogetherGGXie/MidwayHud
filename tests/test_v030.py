"""v0.3.0 本地提取管线合成 fixture 测试。

我们没有 Dota 2 实机文件，fixture 按公开格式规范手写构造：
KV1/KV3 文本、VPK v2 目录+分卷、二进制 KV3 v1/v5、资源容器、
vtex 内嵌 PNG/DXT1/DXT5、Steam libraryfolders。
"""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from midway_hud.data_pack import DataPack, load_seed, merge_catalog
from midway_hud.extract.catalog import run_extraction
from midway_hud.extract.kv import (localization_tokens, parse_kv1,
                                   parse_kv3_text)
from midway_hud.extract.kv3 import (KV3Error, lz4_block_decompress,
                                    parse_compiled_kv3)
from midway_hud.extract.steam import find_dota_install, normalize_dota_path
from midway_hud.extract.vpk import VPK
from midway_hud.extract.vtex import VTexError, decode_vtex
from midway_hud.vision.frame import Frame
from midway_hud.vision.templates import TemplateLibrary

# ------------------------------------------------------------ fixture 构造

def build_vpk(dir_path: Path, entries: list[tuple[str, bytes, int]],
              archives: dict[int, bytes] | None = None) -> None:
    """entries: (path, data, archive_index)；0x7FFF=内嵌 dir 文件。"""
    archives = archives or {}
    tree = bytearray()
    embedded = bytearray()
    by_ext: dict[str, dict[str, list]] = {}
    for path, data, archive_index in entries:
        folder, _, name = path.rpartition("/")
        stem, _, ext = name.rpartition(".")
        by_ext.setdefault(ext, {}).setdefault(folder or " ", []).append(
            (stem, data, archive_index))
    for ext, folders in by_ext.items():
        tree += ext.encode() + b"\0"
        for folder, files in folders.items():
            tree += folder.encode() + b"\0"
            for stem, data, archive_index in files:
                tree += stem.encode() + b"\0"
                if archive_index == 0x7FFF:
                    offset = len(embedded)
                    embedded += data
                    length = len(data)
                    preload = b""
                elif archive_index == 0:
                    # 分卷 0：data 放 preload 区演示
                    offset, length, preload = 0, 0, data
                else:
                    blob = archives[archive_index]
                    offset, length, preload = 0, len(blob), b""
                tree += struct.pack("<IHHIIH", 0, len(preload),
                                    archive_index, offset, length, 0xFFFF)
                tree += preload
            tree += b"\0"
        tree += b"\0"
    tree += b"\0"
    header = struct.pack("<III", 0x55AA1234, 2, len(tree))
    header += struct.pack("<IIII", 0, 0, 0, 0)  # v2 附加字段
    dir_path.write_bytes(header + bytes(tree) + bytes(embedded))
    for index, blob in archives.items():
        name = dir_path.name.replace("_dir.vpk", f"_{index:03d}.vpk")
        (dir_path.parent / name).write_bytes(blob)


def kv3_v1_encode(doc) -> bytes:
    """手写二进制 KV3 v1 编码器（未压缩），与解码器互为镜像验证。"""
    strings: list[str] = []
    types: list[int] = []
    b1, b4, b8 = bytearray(), [], []

    def sid(text):
        if text not in strings:
            strings.append(text)
        return strings.index(text)

    def collect_types(v):
        # 类型流是前序遍历
        if isinstance(v, dict):
            types.append(9)
            for item in v.values():
                collect_types(item)
        elif isinstance(v, list):
            types.append(8)
            for item in v:
                collect_types(item)
        elif isinstance(v, bool):
            types.append(2)
        elif isinstance(v, int):
            types.append(11)
        elif isinstance(v, float):
            types.append(5)
        elif isinstance(v, str):
            types.append(6)
        else:
            types.append(1)

    def collect_lanes(v):
        # lane 消费顺序与读取器一致：容器长度、成员名 id、值
        if isinstance(v, dict):
            b4.append(len(v))
            for key, item in v.items():
                b4.append(sid(key))
                collect_lanes(item)
        elif isinstance(v, list):
            b4.append(len(v))
            for item in v:
                collect_lanes(item)
        elif isinstance(v, bool):
            b1.append(1 if v else 0)
        elif isinstance(v, int):
            b4.append(v)
        elif isinstance(v, float):
            b8.append(v)
        elif isinstance(v, str):
            b4.append(sid(v))

    collect_types(doc)
    collect_lanes(doc)
    string_bytes = b"".join(s.encode() + b"\0" for s in strings)
    lane4 = struct.pack(f"<{len(b4) + 1}i", len(strings), *b4)
    buffer = bytes(b1)
    buffer += b"\0" * ((4 - len(buffer) % 4) % 4)
    buffer += lane4
    buffer += b"\0" * ((8 - len(buffer) % 8) % 8)
    buffer += b"".join(struct.pack("<d", v) for v in b8)
    buffer += string_bytes
    buffer += bytes(types)
    buffer += struct.pack("<I", 0xFFEEDD00)
    header = struct.pack("<I", 0x4B563301) + b"\0" * 16
    header += struct.pack("<IIIII", 0, len(b1), len(b4) + 1, len(b8),
                          len(buffer))
    return header + buffer


def resource_wrap(data_block: bytes, tail: bytes = b"") -> bytes:
    header = struct.pack("<IHHII", 0, 12, 1, 8, 1)
    entry = b"DATA" + struct.pack("<II", 8, len(data_block))
    return header + entry + data_block + tail


def vtex_wrap(width, height, fmt, pixels, mips=1, extra=b"",
              extra_count=0):
    head = struct.pack("<HH", 1, 0) + b"\0" * 16
    head += struct.pack("<HHHBB", width, height, 1, fmt, mips)
    head += struct.pack("<III", 0, 8 if extra else 0, extra_count)
    return resource_wrap(head + extra, pixels)


def png_bytes(width=8, height=8, rgb=(200, 30, 30)):
    # 带渐变，否则纯色模板会被归一化拒绝；左上角保持 rgb 供断言
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            pixels += bytes((min(255, rgb[0] + x * 4),
                             min(255, rgb[1] + y * 8), rgb[2]))
    frame = Frame(width, height, bytes(pixels))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "icon.png"
        frame.save_png(path)
        return path.read_bytes()


# ------------------------------------------------------------ 解析器单测

class KvTextTests(unittest.TestCase):
    def test_kv1_nested_comments_conditionals(self):
        text = '''
        // 注释
        "DOTAAbilities"
        {
            "item_test" [$WIN32]
            {
                "ItemCost" "1500"
                "ItemRequirements" { "01" "item_a;item_b" }
            }
            #base "other.txt"
        }'''
        data = parse_kv1(text)
        entry = data["DOTAAbilities"]["item_test"]
        self.assertEqual(entry["ItemCost"], "1500")
        self.assertEqual(entry["ItemRequirements"]["01"], "item_a;item_b")

    def test_localization_tokens(self):
        text = '"lang" { "Language" "schinese" "Tokens" ' \
               '{ "DOTA_Tooltip_ability_item_x" "测试装备" } }'
        tokens = localization_tokens(text.encode())
        self.assertEqual(tokens["DOTA_Tooltip_ability_item_x"], "测试装备")

    def test_kv3_text(self):
        text = ('<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-'
                'a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-'
                'af65-e06e9c1e31c5} -->\n'
                '{ hero = "npc_dota_hero_sniper"\n'
                '  pool = [ "item_a", "item_b" ]\n'
                '  cost = 1500\n  ratio = 1.5\n  flag = true }')
        data = parse_kv3_text(text)
        self.assertEqual(data["hero"], "npc_dota_hero_sniper")
        self.assertEqual(data["pool"], ["item_a", "item_b"])
        self.assertEqual(data["cost"], 1500)
        self.assertTrue(data["flag"])


class VpkTests(unittest.TestCase):
    def test_dir_embedded_preload_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_vpk(root / "pak01_dir.vpk", [
                ("scripts/npc_items.txt", b"embedded-data", 0x7FFF),
                ("resource/addon_english.txt", b"preload-data", 0),
                ("panorama/images/icon_png.vtex_c", b"", 1),
            ], archives={1: b"archive-data"})
            with VPK(root / "pak01_dir.vpk") as vpk:
                self.assertEqual(vpk.read("scripts/npc_items.txt"),
                                 b"embedded-data")
                self.assertEqual(vpk.read("resource/addon_english.txt"),
                                 b"preload-data")
                self.assertEqual(
                    vpk.read("panorama/images/icon_png.vtex_c"),
                    b"archive-data")
                self.assertIn("scripts/npc_items.txt", vpk.paths())


class Kv3BinaryTests(unittest.TestCase):
    def test_v1_roundtrip(self):
        doc = {"npc_dota_hero_sniper": {
            "items": ["item_dark_carnival_relic_test", "item_greater_crit"],
            "count": 3, "ratio": 1.5, "flag": True}}
        parsed = parse_compiled_kv3(kv3_v1_encode(doc))
        self.assertEqual(parsed, doc)

    def test_v1_in_resource_container(self):
        doc = {"a": "b"}
        parsed = parse_compiled_kv3(resource_wrap(kv3_v1_encode(doc)))
        self.assertEqual(parsed, doc)

    def test_unknown_version_degrades(self):
        with self.assertRaises(KV3Error):
            parse_compiled_kv3(struct.pack("<I", 0x4B563309) + b"\0" * 64)

    def test_lz4_block(self):
        # literal "abcd" + match offset 4 length 4+4=8? 构造：
        # token 0x44: literal 4, match len 4(+4)=8, offset 4
        block = bytes([0x44]) + b"abcd" + struct.pack("<H", 4)
        self.assertEqual(lz4_block_decompress(block, 12), b"abcd" * 3)


class VtexTests(unittest.TestCase):
    def test_embedded_png(self):
        data = vtex_wrap(8, 8, 16, png_bytes())
        frame, fmt = decode_vtex(data)
        self.assertEqual(fmt, "PNG_RGBA8888")
        self.assertEqual((frame.width, frame.height), (8, 8))
        self.assertEqual(frame.get(0, 0), (200, 30, 30))

    def test_dxt1_solid_red(self):
        block = struct.pack("<HHI", 0xF800, 0x0000, 0)  # 全选 c0=红
        frame, fmt = decode_vtex(vtex_wrap(4, 4, 1, block))
        self.assertEqual(fmt, "DXT1")
        self.assertEqual(frame.get(0, 0), (255, 0, 0))

    def test_dxt5_solid(self):
        alpha = bytes([255, 255, 0, 0, 0, 0, 0, 0])
        color = struct.pack("<HHI", 0x07E0, 0x0000, 0)  # 绿
        frame, fmt = decode_vtex(vtex_wrap(4, 4, 2, alpha + color))
        self.assertEqual(fmt, "DXT5")
        self.assertEqual(frame.get(2, 2), (0, 255, 0))

    def test_dxt5_ycocg_metadata_uses_alpha_as_luminance(self):
        metadata = kv3_v1_encode({"m_SpecialDependencies": [
            {"m_String": "Texture Compiler Version Image YCoCg Conversion"}]})
        # 565 解码为 (132, 130, 8)，缩放 2 后 Co=2、Cg=1。
        pixels = bytes([100, 100]) + bytes(6) + struct.pack("<HHI", 0x8401, 0, 0)
        texture = vtex_wrap(4, 4, 2, pixels)[28:]
        header = struct.pack("<IHHII", 0, 12, 1, 8, 2)
        entries = (b"RED2" + struct.pack("<II", 20, len(metadata)) +
                   b"DATA" + struct.pack("<II", 8 + len(metadata), 40))
        frame, fmt = decode_vtex(header + entries + metadata + texture)
        self.assertEqual(fmt, "DXT5")
        self.assertEqual(frame.get(0, 0), (101, 101, 97))

    def test_bc7_unsupported_counted(self):
        with self.assertRaises(VTexError) as ctx:
            decode_vtex(vtex_wrap(4, 4, 20, b"\0" * 16))
        self.assertIn("BC7", str(ctx.exception))


class SteamTests(unittest.TestCase):
    def test_libraryfolders_and_manual(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steam = root / "Steam"
            library = root / "SteamLibrary"
            dota = library / "steamapps" / "common" / "dota 2 beta"
            (dota / "game" / "dota").mkdir(parents=True)
            (dota / "game" / "dota" / "pak01_dir.vpk").write_bytes(b"x")
            (steam / "steamapps").mkdir(parents=True)
            (steam / "steamapps" / "libraryfolders.vdf").write_text(
                '"libraryfolders" { "0" { "path" "%s" } "1" '
                '{ "path" "%s" } }' % (steam, library), encoding="utf-8")
            found, _ = find_dota_install(str(dota / "game"))
            self.assertEqual(found, dota)
            self.assertEqual(normalize_dota_path(str(library)), dota)
            with mock.patch("midway_hud.extract.steam._registry_steam_paths",
                            return_value=[]), \
                    mock.patch("midway_hud.extract.steam._common_steam_paths",
                               return_value=[]):
                missing, tried = find_dota_install(str(root / "nowhere"))
            self.assertIsNone(missing)
            self.assertTrue(tried)


# ------------------------------------------------------------ 端到端提取

def make_fixture_dota(root: Path) -> Path:
    dota = root / "dota 2 beta"
    game = dota / "game"
    (game / "dota").mkdir(parents=True)
    relics = '''"DOTAAbilities" {
      "item_dark_carnival_relic_test" { "ItemCost" "0" }
      "item_greater_crit" { "ItemCost" "5150"
        "ItemRequirements" { "01" "item_lesser_crit;item_recipe_greater_crit" } }
      "item_ancient_shoe" { "ItemCost" "900" }
    }'''
    affixes = '''"DOTAAbilities" {
      "item_dark_carnival_affix_power" { }
    }'''
    english = '''"lang" { "Tokens" {
      "DOTA_Tooltip_ability_item_dark_carnival_relic_test" "Test Relic"
      "DOTA_Tooltip_ability_item_greater_crit" "Daedalus"
      "DOTA_Tooltip_ability_item_ancient_shoe" "Ancient Shoe"
      "DOTA_Tooltip_ability_item_dark_carnival_affix_power" "Power Affix"
    } }'''
    schinese = '''"lang" { "Tokens" {
      "DOTA_Tooltip_ability_item_dark_carnival_relic_test" "测试古董"
      "DOTA_Tooltip_ability_item_greater_crit" "代达罗斯之殇"
      "DOTA_Tooltip_ability_item_ancient_shoe" "艾莫克之鞋"
      "DOTA_Tooltip_ability_item_dark_carnival_affix_power" "力量词缀"
    } }'''
    icon = vtex_wrap(8, 8, 16, png_bytes())
    bc7_icon = vtex_wrap(4, 4, 20, b"\0" * 16)
    build_vpk(game / "dota" / "pak01_dir.vpk", [
        ("scripts/npc/npc_items_relics.txt", relics.encode(), 0x7FFF),
        ("scripts/npc/npc_items_affixes.txt", affixes.encode(), 0x7FFF),
        ("resource/addon_english.txt", english.encode(), 0x7FFF),
        ("resource/addon_schinese.txt", schinese.encode(), 0x7FFF),
        ("panorama/images/items/dark_carnival_relic_test_png.vtex_c",
         icon, 0x7FFF),
        ("panorama/images/items/greater_crit_png.vtex_c", icon, 0x7FFF),
        ("panorama/images/items/ancient_shoe_png.vtex_c", bc7_icon,
         0x7FFF),
    ])
    addon = game / "dota_addons" / "dark_carnival"
    addon.mkdir(parents=True)
    pool = {"npc_dota_hero_sniper": {"items": [
        "item_dark_carnival_relic_test", "item_greater_crit"]}}
    (addon / "dark_carnival_game_mode_item_pool.vdata_c").write_bytes(
        resource_wrap(kv3_v1_encode(pool)))
    return dota


class ExtractionE2ETests(unittest.TestCase):
    def test_extract_merge_and_templates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dota = make_fixture_dota(root)
            out = root / "config"
            stats = run_extraction(dota, out)
            self.assertEqual(stats["souvenirs"], 1)
            self.assertEqual(stats["items"], 2)
            self.assertEqual(stats["augments"], 1)
            self.assertEqual(stats["pool_status"], "kv3_parsed")
            self.assertEqual(stats["pool_heroes"], 1)
            self.assertGreaterEqual(stats["icons_total_ok"], 2)
            self.assertEqual(stats["icons_failed"]["items"], 1)  # BC7
            self.assertIn("BC7", stats["icon_formats"])

            catalog = json.loads((out / "catalog.json").read_text(
                encoding="utf-8"))
            self.assertEqual(
                catalog["items"]["item_greater_crit"]["cost"], 5150)
            self.assertEqual(
                catalog["items"]["item_greater_crit"]["recipe"],
                ["item_lesser_crit", "item_recipe_greater_crit"])
            self.assertEqual(
                catalog["souvenirs"]["item_dark_carnival_relic_test"]
                ["name_zh"], "测试古董")
            self.assertEqual(
                catalog["heroes"]["npc_dota_hero_sniper"]["pool_souvenirs"],
                ["item_dark_carnival_relic_test"])

            # 合并：seed 价格 0 的艾莫克之鞋被真实价格填充
            merged = merge_catalog(load_seed(), catalog)
            pack = DataPack(merged)
            self.assertEqual(pack.items["艾莫克之鞋"]["cost"], 900)
            # seed 有价则保留 seed 价格
            self.assertEqual(pack.items["代达罗斯之殇"]["cost"], 5100)
            self.assertIsNotNone(pack.souvenir("测试古董"))
            self.assertEqual(
                pack.augment_name_zh("item_dark_carnival_affix_power"),
                "力量词缀")

            # 提取模板可热加载，中文映射生效
            library = TemplateLibrary(out / "templates_extract")
            self.assertIn("测试古董", library.templates["souvenirs"])
            # 装备模板用内部名，collector 经 pack 映射中文名
            self.assertIn("item_greater_crit", library.templates["items"])

    def test_app_extract_now(self):
        from midway_hud.server import App
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dota = make_fixture_dota(root)
            app = App(DataPack(load_seed()),
                      config_dir_path=root / "config",
                      dota_path=str(dota))
            loaded = []
            app.on_extracted = loaded.append
            stats = app.run_extract_now()
            self.assertEqual(stats["souvenirs"], 1)
            self.assertTrue(loaded)
            self.assertIn("测试古董", app.pack.souvenirs)
            payload = app.state_payload()
            self.assertTrue(payload["extract"]["catalog"]["has_catalog"])


if __name__ == "__main__":
    unittest.main()
