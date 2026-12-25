"""准备阶段的天赋规划与仪表盘接口。"""
import json
from pathlib import Path
import sys
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.data_pack import DataPack, load_seed
from midway_hud.server import App, serve
from midway_hud.talents import TREE, TOTAL_COST, talent_plan


class TalentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = DataPack(load_seed())

    def test_hero_and_milestones(self):
        self.assertIsNone(talent_plan(None))
        self.assertIsNone(talent_plan({"id": "unlisted"}))
        self.assertEqual([sum(n["cost"] for n in row) for row in TREE.values()],
                         [18, 18, 18, 20, 18, 18, 18, 18])
        sniper = self.pack.hero("狙击手")
        plan = talent_plan(sniper, 5)
        self.assertEqual(plan["counts"]["进攻"], 3)
        self.assertEqual(plan["spent"], 3)
        self.assertEqual(plan["next_node"]["need"], 1)
        self.assertIn("攻击距离", plan["next_node"]["label"])
        self.assertEqual(talent_plan(sniper, 6)["counts"]["进攻"], 4)
        self.assertEqual(talent_plan(self.pack.hero("斧王"), 3)["counts"]["生存"], 3)
        mage = talent_plan(self.pack.hero("莉娜"), 17)
        self.assertEqual(mage["next_node"]["cost"], 4)
        self.assertIn("作用范围", mage["next_node"]["label"])

    def test_every_budget_and_hero_is_connected_and_never_overspends(self):
        self.assertEqual(len(TREE), 8)
        for hero in self.pack.heroes.values():
            previous = dict.fromkeys(TREE, 0)
            for points in range(TOTAL_COST + 1):
                plan = talent_plan(hero, points)
                self.assertIsNotNone(plan, hero["id"])
                expected, spent = dict.fromkeys(TREE, 0), 0
                for step in plan["steps"]:
                    row = step["row"]
                    self.assertEqual(step["first"], expected[row] + 1)
                    self.assertLessEqual(step["last"], len(TREE[row]))
                    spent += sum(n["cost"] for n in TREE[row][expected[row]:step["last"]])
                    self.assertEqual(spent, step["spent"])
                    expected[row] = step["last"]
                self.assertEqual(plan["counts"], expected)
                self.assertTrue(all(expected[k] >= previous[k] for k in TREE))
                previous = expected
                self.assertEqual(plan["spent"], spent)
                self.assertLessEqual(spent, points)
                if points == TOTAL_COST:
                    self.assertIsNone(plan["next_node"])
                    self.assertEqual(spent, points)
                else:
                    node = plan["next_node"]
                    self.assertEqual(node["column"], expected[node["row"]] + 1)
                    self.assertGreater(node["need"], 0)
                    self.assertEqual(node["need"], spent + node["cost"] - points)

    def test_state_tracks_hero_and_validates_query(self):
        app = App(self.pack)
        server = serve(app, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def get(path):
            with urlopen(f"http://127.0.0.1:{server.server_port}/api/" + path, timeout=3) as res:
                return json.load(res)

        try:
            self.assertEqual(get("meta")["talents"]["tree"], TREE)
            self.assertIsNone(get("state")["recommendations"]["talents"])
            app.store.update_screen({"hero_id": "npc_dota_hero_sniper"})
            self.assertEqual(get("state?points=6")["recommendations"]["talents"]["counts"]["进攻"], 4)
            app.store.update_manual({"manual_hero_id": "npc_dota_hero_crystal_maiden"})
            plan = get("state?points=6&target=test")["recommendations"]["talents"]
            self.assertEqual(plan["counts"]["技能"], 4)
            self.assertEqual(get("state?points=0")["recommendations"]["talents"]["spent"], 0)
            for invalid in ("-1", "1.2", "abc", str(TOTAL_COST + 1)):
                with self.assertRaises(HTTPError) as error:
                    get("state?points=" + invalid)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
            app.reset_run()
            # 新一局沿用原有的手动英雄，解除手选后不再使用上一局的识别结果。
            self.assertEqual(get("state")["recommendations"]["talents"]["style"], "团队支援")
            app.store.update_manual({"manual_hero_id": ""})
            self.assertIsNone(get("state")["recommendations"]["talents"])
        finally:
            server.shutdown()
            server.server_close()
