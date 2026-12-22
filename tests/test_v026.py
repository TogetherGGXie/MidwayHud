"""v0.2.6：手动已拥有装备（仪表盘点选推进购买顺序）。"""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.data_pack import DataPack, load_seed
from midway_hud.engine import (buy_order, owned_item_names, recommend_all,
                               recommend_items)
from midway_hud.models import RunState, StateStore
from midway_hud.overlay import overlay_text
from midway_hud.server import App, serve

SNIPER = "npc_dota_hero_sniper"
ROUTE = ["艾莫克之鞋", "代达罗斯之殇", "怪蛇之息",
         "雷神之锤", "蝴蝶", "撒旦之邪力"]


class TestManualItemsStore(unittest.TestCase):
    def test_add_remove_dedupe_blank(self):
        store = StateStore()
        self.assertTrue(store.add_manual_item("艾莫克之鞋"))
        self.assertFalse(store.add_manual_item("艾莫克之鞋"))
        self.assertFalse(store.add_manual_item("  "))
        self.assertTrue(store.add_manual_item(" 强袭胸甲 "))
        self.assertEqual(store.get().manual_items, ["艾莫克之鞋", "强袭胸甲"])
        self.assertTrue(store.remove_manual_item("艾莫克之鞋"))
        self.assertFalse(store.remove_manual_item("艾莫克之鞋"))
        store.reset_run()
        self.assertEqual(store.get().manual_items, [])


class TestOwnedMergeAndAdvance(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())

    def test_owned_merges_recognized_and_manual(self):
        # 蝴蝶由识别 internal 名映射，艾莫克之鞋手动点选，去重合并
        state = RunState(hero_id=SNIPER, items_internal=["item_butterfly"],
                         manual_items=["艾莫克之鞋", "蝴蝶"])
        self.assertEqual(owned_item_names(state, self.pack),
                         ["蝴蝶", "艾莫克之鞋"])

    def test_buy_order_advances_with_manual(self):
        state = RunState(hero_id=SNIPER)
        order = buy_order(state, self.pack)
        self.assertEqual(order["next_item"], "艾莫克之鞋")
        self.assertFalse(order["chapters"][0]["items"][0]["manual"])

        state.manual_items = ROUTE[:2]
        order = buy_order(state, self.pack)
        self.assertEqual(order["owned_count"], 2)
        self.assertEqual(order["next_item"], "怪蛇之息")
        self.assertEqual(order["current_chapter"], 2)  # 推断推进
        first = order["chapters"][0]["items"][0]
        self.assertTrue(first["owned"] and first["manual"])
        self.assertTrue(order["chapters"][1]["items"][0]["next"])

        state.manual_items = ROUTE[:]
        order = buy_order(state, self.pack)
        self.assertIsNone(order["next_item"])
        self.assertEqual(order["owned_count"], 6)

    def test_recommend_skips_manual_owned(self):
        state = RunState(hero_id=SNIPER, gold=99999,
                         manual_items=["艾莫克之鞋", "强袭胸甲"],
                         shop_offers=["强袭胸甲", "蝴蝶"])
        names = [r["name"] for r in recommend_items(state, self.pack, limit=10)]
        self.assertNotIn("艾莫克之鞋", names)
        self.assertNotIn("强袭胸甲", names)  # 路线外已买也不再推
        self.assertEqual(names[0], "蝴蝶")    # 商店有售加权仍在

    def test_recommend_all_manual_items(self):
        state = RunState(hero_id=SNIPER, manual_items=["艾莫克之鞋"])
        out = recommend_all(state, self.pack)
        self.assertEqual(out["manual_items"], ["艾莫克之鞋"])
        self.assertIn("艾莫克之鞋", out["owned_items"])


class TestOverlayV026(unittest.TestCase):
    def test_buy_line_advances(self):
        pack = DataPack(load_seed())
        state = RunState(hero_id=SNIPER, scene="combat",
                         manual_items=ROUTE[:2])
        state_dict = state.to_dict()
        state_dict["screen_age_sec"] = 0.4
        text = overlay_text({"state": state_dict,
                             "recommendations": recommend_all(state, pack),
                             "board": {}})
        self.assertIn("购装 第2章（推断）: 怪蛇之息←下件 雷神之锤", text)
        self.assertIn("已有装备: 艾莫克之鞋、代达罗斯之殇", text)


class TestItemApi(unittest.TestCase):
    def test_item_endpoint_toggle_flow(self):
        app = App(DataPack(load_seed()))
        app.store.update_screen({"hero_id": SNIPER, "scene": "shop"})
        server = serve(app, 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(path, body):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read())

            payload = post("/api/item", {"action": "add", "name": "艾莫克之鞋"})
            rec = payload["recommendations"]
            self.assertEqual(rec["manual_items"], ["艾莫克之鞋"])
            self.assertEqual(rec["buy_order"]["next_item"], "代达罗斯之殇")
            self.assertTrue(
                rec["buy_order"]["chapters"][0]["items"][0]["manual"])
            self.assertNotIn("艾莫克之鞋",
                             [r["name"] for r in rec["items"]])

            # 重复添加去重；非路线装备也可加
            payload = post("/api/item", {"action": "add", "name": "艾莫克之鞋"})
            payload = post("/api/item", {"action": "add", "name": "强袭胸甲"})
            self.assertEqual(payload["recommendations"]["manual_items"],
                             ["艾莫克之鞋", "强袭胸甲"])

            payload = post("/api/item", {"action": "remove", "name": "艾莫克之鞋"})
            rec = payload["recommendations"]
            self.assertEqual(rec["buy_order"]["next_item"], "艾莫克之鞋")
            self.assertEqual(rec["manual_items"], ["强袭胸甲"])

            for bad in ({"action": "bogus", "name": "x"},
                        {"action": "add", "name": "  "}):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    post("/api/item", bad)
                self.assertEqual(ctx.exception.code, 400)

            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/meta", timeout=5) as resp:
                meta = json.loads(resp.read())
            self.assertIn("蝴蝶", meta["items"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
