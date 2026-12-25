"""Regression tests for the in-game HUD. Only synthetic pixels are used."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_vision import make_library, paste_roi, pattern
from midway_hud.app import _parse_roi
from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import recommend_all
from midway_hud.models import StateStore
from midway_hud.vision.collector import ScreenCollector
from midway_hud.vision.recognize import Observation, ObservationFilter
from midway_hud.vision import Frame, Recognizer, TemplateLibrary, build_layout
from midway_hud.vision.gold import read_gold, read_status_number


def counter(text):
    # Hand-drawn, variable width digits including the thousands separator.
    font = {
        "1": ("001", "011", "111", "101", "001", "001", "001", "001",
              "001", "001", "001", "001", "001"),
        "7": ("1111111", "1111111", "0000110", "0000110", "0000110",
              "0001100", "0001100", "0011000", "0011000", "0011000",
              "0110000", "0110000", "0110000"),
        "0": ("0011100", "0111110", "1110011", "1100011", "1100011",
              "1100011", "1100011", "1100011", "1100011", "1100011",
              "1110011", "0111110", "0011100"),
        ",": ("11", "11", "11", "11", "10"),
    }
    width = 66 + sum(len(font[d][0]) * 3 + 9 for d in text)
    x = 183 - width // 2
    color = (240, 193, 72)
    frame = Frame.blank(305, 70).fill_rect(x, 13, 66, 40, color)
    x += 66
    for d in text:
        glyph = font[d]
        x += 9
        for y, row in enumerate(glyph):
            for j, bit in enumerate(row):
                if bit == "1":
                    frame = frame.fill_rect(x + j * 3, (42 if d == "," else 13) + y * 3,
                                            3, 3, color)
        x += len(glyph[0]) * 3
    return frame


class TestHudRecognition(unittest.TestCase):
    def test_compact_team_uses_selected_ability_and_respects_override(self):
        layout = build_layout()
        lib = make_library()
        lib.add("heroes", "ally", pattern("ally"))
        lib.add("hero_abilities", "ally", pattern("ally-spell"))
        frame = Frame.blank(2560, 1440)
        frame = paste_roi(frame, layout, "compact_hero_0", pattern("hero-sniper"))
        frame = paste_roi(frame, layout, "compact_ability", pattern("ally-spell"))
        rec = Recognizer(lib, layout)
        self.assertIsNone(rec.recognize(frame).hero)
        frame = paste_roi(frame, layout, "compact_hero_1", pattern("ally"))
        self.assertEqual(rec.recognize(frame).hero, "ally")
        fixed = build_layout({"hero_portrait": [0, 0, .05, .05]})
        self.assertIsNone(Recognizer(lib, fixed).recognize(frame).hero)

    def test_compact_shop_requires_pins_and_two_targets(self):
        layout = build_layout()
        rec = Recognizer(make_library(), layout)
        frame = Frame.blank(1920, 1080, (52, 45, 65))
        frame = paste_roi(frame, layout, "compact_shop_0", pattern("item_assault"))
        for i in (0, 1):
            x, y, w, h = layout[f"shop_pin_{i}"].to_pixels(frame)
            frame = frame.fill_rect(x, y + h // 4, w, h // 4, (225, 194, 157))
        self.assertNotEqual(rec.recognize(frame).scene, "shop")
        frame = paste_roi(frame, layout, "compact_shop_2", pattern("item_butterfly"))
        self.assertEqual(rec.recognize(frame).shop_items,
                         ["item_assault", None, "item_butterfly"])
        fixed = build_layout({"shop_0": [0, 0, .05, .05]})
        self.assertNotEqual(Recognizer(rec.library, fixed).recognize(frame).scene, "shop")
        frame = frame.fill_rect(*layout["shop_pin_0"].to_pixels(frame), (0, 0, 0))
        self.assertNotEqual(rec.recognize(frame).scene, "shop")

    def test_match_cache_isolated_and_invalidated_on_template_change(self):
        icon = pattern("match-cache")
        lib = TemplateLibrary()
        lib.add("items", "first", icon)
        lib.match("items", icon).name = "changed"
        self.assertEqual(lib.match("items", icon).name, "first")
        self.assertIsNone(lib.match("items", icon, candidates=["absent"]).name)
        lib.add("items", "first", pattern("unrelated"))
        self.assertIsNone(lib.match("items", icon).name)

    def test_backpack_uses_brightness_of_colored_template(self):
        icon = pattern("item_assault")
        pixels = icon.pixels
        gray = bytes(map(max, pixels[::3], pixels[1::3], pixels[2::3]))
        mono = Frame(icon.width, icon.height, b"".join(bytes([v]) * 3 for v in gray))
        layout = build_layout()
        frame = paste_roi(Frame.blank(3840, 2160), layout, "backpack_6", mono)
        self.assertEqual(Recognizer(make_library(), layout).recognize(frame).inventory[6],
                         "item_assault")

    def test_gold_without_external_templates(self):
        for text in ("0", "7", "17", "701", "1,707"):
            with self.subTest(text=text):
                self.assertEqual(read_gold(counter(text))[0], int(text.replace(",", "")))

    def test_missing_or_malformed_amount(self):
        for text in ("", "7,10", "17,0", "017", "1707"):
            self.assertIsNone(read_gold(counter(text))[0])
        self.assertIsNone(read_gold(counter("707").fill_rect(235, 0, 70, 70, (0, 0, 0)))[0])
        self.assertIsNone(read_gold(Frame.blank(305, 70))[0])

    def test_calibration_matches_runtime_rounding(self):
        frame = Frame.blank(1280, 720)
        layout = build_layout()
        for name in ("hero_portrait", "inventory_2", "inventory_8", "gold"):
            roi = layout[name]
            self.assertEqual(_parse_roi(f"{roi.x},{roi.y},{roi.w},{roi.h}", frame),
                             roi.to_pixels(frame))

    def test_inventory_moves_as_a_unit(self):
        layout = build_layout()
        recognizer = Recognizer(make_library(), layout)
        frame = Frame.blank(1920, 1080)
        frame = frame.fill_rect(1102, 935, 202, 1, (146, 132, 101))
        x, y, w, h = layout["inventory_1"].to_pixels(frame)
        frame = frame.paste(pattern("item_assault").resize(w, h), x - 14, y)
        self.assertEqual(recognizer._inventory_offset(frame), -14)
        self.assertEqual(recognizer.recognize(frame).inventory[1], "item_assault")
        fixed = build_layout({"inventory_1": [0.33, 0.44, 0.05, 0.05]})
        self.assertEqual(Recognizer(make_library(), fixed)._inventory_offset(frame), 0)

    def test_three_reward_cards_keep_unknown_middle_slot(self):
        layout = build_layout()
        frame = Frame.blank(1920, 1080, (30, 22, 38))
        for i in range(3):
            frame = frame.fill_rect(*layout[f"reward_panel_{i}"].to_pixels(frame), (20, 54, 46))
        for i, name in [(0, "弹鼓"), (2, "救命锁链")]:
            frame = paste_roi(frame, layout, f"reward_{i}", pattern("souv-" + name))
        obs = Recognizer(make_library(), layout).recognize(frame)
        self.assertEqual(obs.scene, "souvenir")
        self.assertEqual(obs.souvenir_candidates, ["弹鼓", None, "救命锁链"])

    def test_purple_loading_screen_is_not_shop(self):
        obs = Recognizer(TemplateLibrary()).recognize(Frame.blank(1280, 720, (30, 22, 38)))
        self.assertEqual(obs.scene, "unknown")


class TestAutomaticHoldings(unittest.TestCase):
    def setUp(self):
        self.layout = build_layout()
        self.lib = make_library()
        self.recognizer = Recognizer(self.lib, self.layout)

    def held_frame(self, names):
        frame = Frame.blank(1920, 1080, (22, 27, 39))
        rows = (len(names) + 3) // 4
        for i, name in enumerate(names):
            x = 1570 + (i % 4) * 44 - (min(4, len(names)) - 1) * 22
            y = 1034 - (rows - 1 - i // 4) * 72
            frame = frame.fill_rect(x - 7, y - 26, 14, 1, (111, 87, 61))
            for dy in (-23, 23):
                frame = frame.fill_rect(x - 7, y + dy, 14, 1, (0, 0, 0))
            if name:
                icon = pattern("souv-" + name).resize(44, 44)
                frame = frame.paste(icon, x - 22, y - 22)
        if rows > 1:
            y = 1034 - (rows - 1) * 72 - 47
            frame = frame.fill_rect(1589, y - 2, 16, 5, (137, 137, 137))
            frame = frame.fill_rect(1596, y - 2, 2, 5, (12, 12, 12))
        return frame

    def test_held_row_centers_wraps_and_keeps_unknown_slots(self):
        names = ["弹鼓", "救命锁链", None, "店主的青睐", "弹鼓"]
        for n in range(1, 6):
            with self.subTest(n=n):
                obs = self.recognizer.recognize(self.held_frame(names[:n]))
                self.assertEqual(obs.owned_souvenirs, names[:n])
                self.assertEqual(obs.souvenir_candidates, [])
        frame = Frame.blank(1920, 1080)
        self.assertIsNone(self.recognizer.recognize(frame).owned_souvenirs)

    def test_reward_cards_not_added_to_current_holdings(self):
        frame = self.held_frame(["弹鼓"])
        for i in range(3):
            frame = frame.fill_rect(*self.layout[f"reward_panel_{i}"].to_pixels(frame),
                                    (20, 54, 46))
        for i, name in enumerate(("救命锁链", "店主的青睐")):
            frame = paste_roi(frame, self.layout, f"reward_{i}", pattern("souv-" + name))
        obs = self.recognizer.recognize(frame)
        self.assertEqual(obs.scene, "souvenir")
        self.assertEqual(obs.owned_souvenirs, ["弹鼓"])
        self.assertEqual(obs.souvenir_candidates, ["救命锁链", "店主的青睐", None])

    def test_barred_item_requires_both_bars(self):
        icon = pattern("item_assault").resize(144, 144)
        self.assertIsNone(self.lib.match_barred_item(icon))
        for start, width in ((5, 5), (17, 6)):
            icon = icon.fill_rect(24 + start * 4, 0, width * 4, 144, (23, 23, 23))
        self.assertEqual(self.lib.match_barred_item(icon).name, "item_assault")

    def test_rapid_gold_requires_two_confident_readings(self):
        votes = ObservationFilter(3)
        for n, score in [(100, .95), (101, .75), (102, .94)]:
            self.assertNotIn("gold", votes.apply(Observation(gold=n, confidences={"gold": score})))
        patch = votes.apply(Observation(gold=105, confidences={"gold": .97}))
        self.assertEqual(patch["gold"], 105)
        self.assertNotIn("gold", votes.apply(Observation(gold=1105, confidences={"gold": .95})))

    def test_slot_votes_ignore_obstruction_and_clear_on_empty(self):
        votes = ObservationFilter(2)
        def feed(**kwargs):
            for _ in range(2):
                patch = votes.apply(Observation(**kwargs))
            return patch
        feed(inventory=["a", "b"], owned_souvenirs=["x", "y"])
        patch = feed(inventory=[None, "c"], owned_souvenirs=[None, "y", "z"])
        self.assertEqual(patch["inventory"], ["a", "c"])
        self.assertEqual(patch["owned_souvenirs"], ["x", "y", "z"])
        self.assertEqual(feed(inventory=[None, None]), {})
        patch = feed(inventory=[None, "c"], empty_inventory={0})
        self.assertEqual(patch["inventory"], [None, "c"])
        self.assertEqual(feed(owned_souvenirs=[]), {})
        self.assertEqual(feed(owned_souvenirs=[])["owned_souvenirs"], [])

    def test_automatic_fields_feed_engine_but_are_not_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manual.json"
            pack = DataPack(load_seed())
            store = StateStore(path)
            collector = ScreenCollector(store, pack, self.recognizer, vote_frames=2)
            obs = Observation(hero="npc_dota_hero_sniper", scene="combat", gold=321,
                              inventory=["item_assault"], lives=2, difficulty=5,
                              chapter=2, hero_level=15, owned_souvenirs=["弹鼓", "弹鼓"])
            for _ in range(2):
                store.update_screen(collector._to_state_patch(collector.filter.apply(obs)))
            self.assertFalse(store.add_owned_souvenir("弹鼓"))
            self.assertTrue(store.add_owned_souvenir("救命锁链"))
            self.assertEqual(store.get().opening_souvenir, "")
            data = store.get()
            self.assertEqual(data.owned_souvenirs, ["弹鼓", "救命锁链"])
            self.assertEqual(data.manual_souvenirs, ["救命锁链"])
            self.assertEqual(recommend_all(data, pack)["route"]["opening_souvenir"], "弹鼓")
            self.assertEqual((data.lives, data.difficulty, data.chapter, data.hero_level),
                             (2, 5, 2, 15))
            store.update_manual({"lives": 0})
            self.assertEqual(store.get().lives, 0)
            store.update_manual({"lives": -1})
            self.assertEqual(store.get().lives, 2)
            restored = StateStore(path).get()
            self.assertEqual(restored.owned_souvenirs, ["救命锁链"])
            self.assertEqual((restored.lives, restored.difficulty), (-1, 0))
            for _ in range(2):
                patch = collector.filter.apply(Observation(hero="other"))
                store.update_screen(collector._to_state_patch(patch))
            self.assertEqual(store.get().screen_souvenirs, [])
            self.assertEqual(store.get().items_internal, [])
            self.assertEqual(store.get().screen_status, {})
            self.assertIsNone(store.get().gold)
            store.reset_run()
            self.assertEqual(store.get().owned_souvenirs, [])

    def test_shield_count_is_variable_and_zero_is_valid(self):
        for n, lives in ((3, 2), (2, 1), (1, 0)):
            panel = Frame.blank(96, 26)
            for i in range(n):
                center = 48 + (2 * i - n + 1) * 16
                panel = panel.fill_rect(center - 6, 0, 12, 5, (180, 148, 120))
                color = (160, 53, 41) if i < lives else (48, 25, 21)
                panel = panel.fill_rect(center - 8, 11, 16, 14, color)
            frame = Frame.blank(3840, 2160).paste(panel, 374, 119)
            self.assertEqual(self.recognizer._read_lives(frame), lives)
        self.assertIsNone(self.recognizer._read_lives(Frame.blank(1280, 720)))

    def test_complete_status_digits_only(self):
        glyph = counter("1")
        # Extract only the numeral from the synthetic gold counter.
        digit = glyph.crop(216, 13, 9, 39).resize(12, 26)
        panel = Frame.blank(48, 38).paste(digit, 18, 6)
        self.assertEqual(read_status_number(panel, "hero_level")[0], 1)
        self.assertIsNone(read_status_number(panel, "difficulty")[0])
        self.assertIsNone(read_status_number(panel.crop(21, 0, 27, 38), "hero_level")[0])
