"""Recipes, shop hints and inventory consumption, using synthetic local data."""
import json
import sys
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.crafting import craft_plan
from midway_hud.data_pack import DataPack, load_seed, merge_catalog
from midway_hud.engine import recommend_all
from midway_hud.extract.catalog import _recipe_options
from midway_hud.models import RunState
from midway_hud.overlay import overlay_text
from midway_hud.server import App, serve


def fixture():
    seed = load_seed()
    hero = seed["heroes"][0]
    hero["routes"] = [{"name": "测试路线", "items": ["大件", "另件"]}]
    records = {}

    def add(key, name, cost, *options):
        records["item_" + key] = {
            "name_zh": name, "cost": cost, "recipe": list(options[0]) if options else [],
            "recipe_options": list(options)}

    add("small", "小件", 100)
    add("b", "乙", 200)
    add("c", "丙", 200)
    add("mid", "中件", 0)
    add("dc_mid", "中件", 350)
    add("recipe_dc_mid", "中件图纸", 50,
        ["item_small", "item_b"], ["item_small", "item_c"])
    add("big", "大件", 700)
    add("recipe_big", "大件图纸", 0, ["item_dc_mid", "item_dc_mid"])
    add("alt", "另件", 300)
    add("recipe_alt", "另件图纸", 0, ["item_small", "item_b"])
    add("extra", "池内升级", 550)
    add("recipe_extra", "升级图纸", 0, ["item_dc_mid", "item_b"])
    pool = {hero["id"]: {"pool_items": ["item_big", "item_alt", "item_extra"]}}
    data = merge_catalog(seed, {"items": records, "heroes": pool, "extract_revision": 3})
    return DataPack(data), hero["id"]


class TestCrafting(unittest.TestCase):
    def setUp(self):
        self.pack, self.hero = fixture()
        self.state = RunState(hero_id=self.hero)

    def plan(self, *owned):
        return craft_plan(self.pack, "大件", list(owned), self.state)

    def test_extract_alternatives_star_and_duplicates(self):
        self.assertEqual(_recipe_options({"ItemRequirements": {
            "01": "item_a*;item_b;item_b;", "02": "item_a;item_c"}}),
            [["item_a", "item_b", "item_b"], ["item_a", "item_c"]])
        self.assertEqual(_recipe_options({"ItemRecipe": "1"}), [])

    def test_same_name_upgrade_preserves_levels_and_scroll(self):
        items = {
            "item_rod": {"name_zh": "短杖", "cost": 500},
            "item_rod_2": {"name_zh": "短杖", "cost": 700},
            "item_recipe_rod": {"name_zh": "短杖图纸", "cost": 200},
            "item_recipe_rod_2": {"cost": 0, "recipe": ["item_rod", "item_recipe_rod"]},
        }
        pack = DataPack(merge_catalog(load_seed(), {"items": items}))
        plan = craft_plan(pack, "短杖（2级）", ["短杖"], self.state)
        self.assertEqual(plan["remaining"], 200)
        self.assertEqual(plan["next"]["name"], "短杖图纸")
        self.assertFalse(plan["estimate"])

    def test_price_conflict_is_marked(self):
        self.pack.items["大件"]["cost"] = 900
        plan = self.plan("中件")
        self.assertTrue(plan["estimate"])
        self.assertEqual(plan["remaining"], 350)

    def test_inventory_counts_and_intermediates(self):
        self.state.gold = 180
        plan = self.plan("中件", "小件")
        self.assertEqual(plan["remaining"], 250)
        self.assertEqual(plan["shortfall"], 70)
        self.assertEqual([p["name"] for p in plan["missing"]], ["乙", "中件图纸"])
        self.assertTrue(plan["parts"][0]["owned"])
        self.assertFalse(plan["parts"][0]["parts"])
        self.assertEqual(self.plan("小件")["remaining"], 600)
        self.assertEqual(self.plan()["missing"][0]["count"], 2)
        self.assertTrue(self.plan("中件", "中件")["ready"])
        self.assertTrue(self.plan("大件")["owned"])
        self.assertEqual(self.plan("大件")["missing"], [])

    def test_branch_choice_stock_not_shared_between_variants(self):
        plan = self.plan("乙", "丙", "小件", "小件", "中件图纸")
        self.assertEqual(plan["missing"], [{"name": "中件图纸", "count": 1,
                                            "in_shop": False, "price": 50}])
        self.assertEqual(plan["remaining"], 50)
        self.assertIsNone(plan["shortfall"])
        self.assertEqual(self.plan("中件", "丙")["remaining"], 150)

    def test_deep_shop_component_and_affordability(self):
        self.state.items_internal = ["item_mid", "item_small"]
        self.state.manual_items = ["中件"]
        self.state.shop_offers = ["丙"]
        self.state.gold = 250
        rec = recommend_all(self.state, self.pack)
        item = next(i for i in rec["items"] if i["name"] == "大件")
        self.assertTrue(item["affordable"])
        self.assertEqual(item["cost"], 700)
        self.assertEqual(item["plan"]["next"]["name"], "丙")
        self.assertEqual(item["plan"]["remaining"], 250)
        self.assertIn("在售散件：丙", item["reasons"])
        self.assertNotIn("丙", [i["name"] for i in rec["items"]])
        self.assertEqual(rec["upgrades"][0]["name"], "池内升级")

    def test_reverse_lookup_respects_route_lock_and_completed_recipe(self):
        self.state.items_internal = ["item_dc_mid"]
        rec = recommend_all(self.state, self.pack)
        self.assertEqual(rec["craft_focus"]["name"], "池内升级")
        self.state.locked_route = "测试路线"
        rec = recommend_all(self.state, self.pack)
        self.assertEqual(rec["craft_focus"]["name"], "大件")
        self.assertEqual(rec["upgrades"][0]["name"], "池内升级")
        plan = self.plan("大件")
        self.assertTrue(plan["owned"])
        self.assertEqual(len(plan["parts"]), 2)
        self.assertIsNone(plan["next"])

    def test_price_unknown_and_cycles(self):
        self.pack.items["乙"]["cost"] = self.pack.items["丙"]["cost"] = 0
        self.assertIsNone(self.plan()["remaining"])
        self.pack.items["中件"]["recipe_options"] = [["item_big"]]
        self.assertIsNone(self.plan())
        self.assertIsNone(craft_plan(self.pack, "小件", [], self.state))

    def test_snapshot_updates_and_no_duplicate_screen_plus_manual(self):
        app = App(self.pack)
        app.store.update_screen({"hero_id": self.hero, "items_internal": ["item_dc_mid"]})
        app.store.update_manual({"manual_items": ["中件"]})
        first = app.hud_payload("大件")
        self.assertEqual(first["recommendations"]["selected_plan"]["remaining"], 350)
        self.assertIn("已有 中件", overlay_text(first, compact=True))
        app.store.update_screen({"items_internal": ["item_mid", "item_dc_mid"]})
        second = app.hud_payload("大件")
        self.assertIn("材料已齐", overlay_text(second, compact=True))
        self.assertEqual(second["recommendations"]["selected_plan"]["remaining"], 0)
        app.store.update_screen({"items_internal": []})
        self.assertEqual(app.hud_payload("大件")["recommendations"]["selected_plan"]["remaining"], 350)

    def test_query_uses_snapshot_without_changing_inventory(self):
        app = App(self.pack)
        app.store.update_screen({"items_internal": ["item_dc_mid"]})
        server = serve(app, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for endpoint in ("state", "compact"):
                url = f"http://127.0.0.1:{server.server_port}/api/{endpoint}?"
                with urlopen(url + urlencode({"target": "大件"}), timeout=2) as response:
                    result = json.load(response)
                if endpoint == "state":
                    self.assertEqual(result["recommendations"]["selected_plan"]["remaining"], 350)
                else:
                    self.assertIn("大件 · 需 350 金", result["text"])
            self.assertEqual(app.store.get().items_internal, ["item_dc_mid"])
        finally:
            server.shutdown()
            server.server_close()
