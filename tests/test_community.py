import json
import tempfile
import unittest
from pathlib import Path

from midway_hud.community import FILENAME, apply_routes, local_pack
from midway_hud.data_pack import DataPack
from midway_hud.engine import recommend_all, souvenir_partners
from midway_hud.models import RunState


def example_data():
    return {
        "schema": 1,
        "heroes": [{"id": hero, "name_zh": hero, "archetype": "support",
                    "routes": [{"name": "原始", "items": ["装备1"]}]}
                   for hero in ("甲", "乙")],
        "items": {f"装备{i}": {"internal": f"i{i}", "cost": 100 * i}
                  for i in range(1, 9)},
        "souvenirs": [{"internal": f"s{i}", "name_zh": f"纪念品{i}", "name_en": f"s{i}"}
                      for i in range(6)],
    }


def example_routes():
    return {"schema": 1, "as_of": "2026-12-17", "labels": {"a": "攻击力"},
            "heroes": {hero: [
                {"id": f"{i:032x}", "diff": 6, "sec": 1500,
                 "items": [f"i{i+3}", "i3", "i2", "i1"],
                 "souvenirs": ["s0", f"s{i}"], "augments": ["a"]}
                for i in range(1, 6)] for hero in ("甲", "乙")}}


class CommunityRoutesTest(unittest.TestCase):
    def test_local_reload_and_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(local_pack(example_data(), root).hero("甲")["routes"][0]["name"], "原始")
            (root / FILENAME).write_text(json.dumps(example_routes()), encoding="utf-8")
            pack = local_pack(example_data(), root)
        state = RunState(hero_id="甲", owned_souvenirs=["纪念品3"])
        result = recommend_all(state, pack)
        routes = result["route"]["reports"]
        self.assertEqual(len(routes), 5)
        self.assertEqual(result["route"]["suggested_route"], routes[2]["name"])
        self.assertEqual(routes[2]["final_items"][0], "装备6")
        self.assertEqual(result["buy_order"]["next_item"], "装备1")
        self.assertEqual(souvenir_partners("纪念品3", pack), ["纪念品0"])
        state.souvenir_candidates = ["纪念品1", "纪念品5"]
        state.locked_route = routes[4]["name"]
        result = recommend_all(state, pack)
        self.assertEqual(result["buy_order"]["route"], routes[4]["name"])
        self.assertEqual(result["souvenirs"][0]["name"], "纪念品5")
        state.hero_id = "乙"
        self.assertFalse(recommend_all(state, pack)["route"]["locked"])

    def test_invalid_snapshot_never_partially_replaces_heroes(self):
        for issue in ("missing", "unknown", "duplicate"):
            with self.subTest(issue=issue):
                pack = DataPack(example_data())
                snapshot = example_routes()
                rows = snapshot["heroes"]["乙"]
                if issue == "missing":
                    rows.pop()
                elif issue == "unknown":
                    rows[4]["items"][0] = "unknown"
                else:
                    rows[4]["items"] = rows[0]["items"][::-1]
                with self.assertRaises((ValueError, KeyError)):
                    apply_routes(pack, snapshot)
                self.assertEqual(pack.hero("甲")["routes"][0]["name"], "原始")
                self.assertNotIn("community_as_of", pack.data)
