import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from midway_hud.config import Config
from midway_hud.data_pack import DataPack, load_seed, validate, DataPackError
from midway_hud.engine import recommend_all, recommend_items, recommend_souvenirs
from midway_hud.models import RunState, StateStore
from midway_hud.server import App, serve
from midway_hud.shuffle import ManualBoard


class TestDataPack(unittest.TestCase):
    def test_seed_has_31_heroes(self):
        pack = DataPack(load_seed())
        self.assertEqual(len(pack.heroes), 31)
        self.assertIsNotNone(pack.hero("npc_dota_hero_sniper"))
        self.assertEqual(pack.item_name_zh("item_greater_crit"), "代达罗斯之殇")
        self.assertEqual(pack.item_name_zh("item_greater_crit_dc"), "代达罗斯之殇")

    def test_validate_rejects_bad_schema(self):
        with self.assertRaises(DataPackError):
            validate({"schema": 99})


class TestEngine(unittest.TestCase):
    def setUp(self):
        self.pack = DataPack(load_seed())

    def test_items_skip_owned_and_rank_affordable(self):
        state = RunState(hero_id="npc_dota_hero_sniper", gold=6000,
                         items_internal=["item_greater_crit"])
        recs = recommend_items(state, self.pack)
        names = [r["name"] for r in recs]
        self.assertNotIn("代达罗斯之殇", names)
        self.assertTrue(recs[0]["reasons"])

    def test_souvenir_popular_wins(self):
        state = RunState(hero_id="npc_dota_hero_sniper",
                         owned_souvenirs=["训练瞄准镜"])
        recs = recommend_souvenirs(state, self.pack, ["救命锁链", "弹鼓", "不存在的纪念品"])
        self.assertEqual(recs[0]["name"], "弹鼓")
        self.assertTrue(recs[0]["pick"])
        unknown = [r for r in recs if not r["known"]]
        self.assertEqual(len(unknown), 1)

    def test_recommend_all_shape(self):
        state = RunState(manual_hero_id="npc_dota_hero_legion_commander", gold=1000)
        out = recommend_all(state, self.pack)
        self.assertEqual(out["hero"]["name_zh"], "军团指挥官")
        self.assertIn("run_advisor", out["links"])


class TestShuffleBoard(unittest.TestCase):
    def test_pool_validation_and_recommendation(self):
        board = ManualBoard()
        board.mark(0, "heart")
        board.mark(1, "heart")  # 固定池只有 1 个爱心，应报错提示
        self.assertTrue(board.validate_pool())
        board.mark(1, "tome")
        board.mark(2, "gold500")
        recs = board.recommendations()
        self.assertEqual(recs[0]["coord"], "A1")
        self.assertEqual(recs[0]["reward"], "heart")
        board.swap(0, 5)
        self.assertEqual(board.cells[5], "heart")

    def test_unknown_ev_uses_remaining_pool(self):
        board = ManualBoard()
        recs = board.recommendations()
        self.assertEqual(len(recs), 12)
        self.assertTrue(all(r["expected_value"] > 0 for r in recs))


class TestServer(unittest.TestCase):
    def test_screen_state_and_manual_flow(self):
        app = App(DataPack(load_seed()))
        app.store.update_screen({"hero_id": "npc_dota_hero_sniper",
                                 "gold": 5000, "scene": "souvenir"})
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

            payload = post("/api/manual", {"souvenir_candidates": ["弹鼓", "救命锁链"]})
            self.assertEqual(payload["state"]["hero_id"], "npc_dota_hero_sniper")
            self.assertEqual(payload["recommendations"]["souvenirs"][0]["name"], "弹鼓")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post("/api/unknown", {})
            self.assertEqual(ctx.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()


class TestSaveSample(unittest.TestCase):
    def _app_with_frame(self, tmp):
        import time
        from midway_hud.vision.frame import Frame

        class FakeCollector:
            last_frame = Frame(8, 6, bytes([10, 20, 30]) * 48)
            last_frame_at = time.time()

        app = App(DataPack(load_seed()), collector=FakeCollector(),
                  samples_dir=Path(tmp) / "samples")
        app.store.update_screen({"scene": "shop", "gold": 1234})
        return app

    def test_save_sample_writes_png_and_sidecar(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app_with_frame(tmp)
            result = app.save_sample("shop", delay_sec=0)
            self.assertTrue(result["ok"])
            image = Path(result["path"])
            self.assertTrue(image.is_file())
            self.assertEqual(image.suffix, ".png")
            meta = json.loads(image.with_suffix(".json").read_text(
                encoding="utf-8"))
            self.assertEqual(meta["label"], "shop")
            self.assertEqual((meta["width"], meta["height"]), (8, 6))
            self.assertEqual(meta["scene"], "shop")
            self.assertEqual(result["samples"]["counts"]["shop"], 1)
            self.assertEqual(result["samples"]["counts"]["combat"], 0)

    def test_save_sample_rejects_unknown_label_and_missing_frame(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app_with_frame(tmp)
            self.assertFalse(app.save_sample("../../evil")["ok"])
            bare = App(DataPack(load_seed()),
                       samples_dir=Path(tmp) / "samples")
            result = bare.save_sample("combat", delay_sec=0)
            self.assertFalse(result["ok"])
            self.assertIn("画面", result["error"])

    def test_save_sample_delay_waits_for_fresh_frame(self):
        # 点按钮时浏览器盖在游戏上：延迟后只存切回游戏后的新帧
        import tempfile
        import threading
        import time
        from midway_hud.vision.frame import Frame, load_image
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app_with_frame(tmp)
            collector = app.collector

            def switch_back():
                time.sleep(0.35)
                collector.last_frame = Frame(
                    8, 6, bytes([200, 100, 50]) * 48)
                collector.last_frame_at = time.time()

            threading.Thread(target=switch_back).start()
            started = time.time()
            result = app.save_sample("combat", delay_sec=0.3,
                                     fresh_timeout_sec=2.0)
            self.assertTrue(result["ok"], result)
            self.assertGreaterEqual(time.time() - started, 0.3)
            saved = load_image(result["path"])
            self.assertEqual(saved.get(0, 0), (200, 100, 50))

    def test_save_sample_delay_rejects_stale_frame(self):
        # 延迟后等不到新帧就报错，不存可能被浏览器遮挡的旧帧
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app_with_frame(tmp)
            result = app.save_sample("combat", delay_sec=0.2,
                                     fresh_timeout_sec=0.3)
            self.assertFalse(result["ok"])
            self.assertIn("新", result["error"])
            self.assertEqual(
                list((Path(tmp) / "samples").glob("*.png")), [])


class TestStateStore(unittest.TestCase):
    def test_manual_whitelist(self):
        store = StateStore()
        store.update_manual({"difficulty": 5, "hero_id": "hack"})
        state = store.get()
        self.assertEqual(state.difficulty, 5)
        self.assertEqual(state.hero_id, "")


class TestTemplatesDir(unittest.TestCase):
    def test_frozen_prefers_exe_sibling_templates(self):
        # exe 版：templates 放 exe 同目录，优先于 cwd
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp) / "app"
            (exe_dir / "templates" / "items").mkdir(parents=True)
            (exe_dir / "templates" / "items" / "x.png").write_bytes(b"x")
            fake_exe = exe_dir / "MidwayHud.exe"
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(fake_exe)):
                self.assertEqual(Config().resolve_templates_dir(),
                                 exe_dir / "templates")
            # 显式配置优先于 frozen 默认
            cfg = Config(templates_dir=str(Path(tmp) / "custom"))
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(fake_exe)):
                self.assertEqual(cfg.resolve_templates_dir(),
                                 Path(tmp) / "custom")


    def test_frozen_empty_sibling_templates_falls_to_builtin(self):
        # 空的 exe 同目录 templates 不遮蔽内置模板
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp) / "app"
            (exe_dir / "templates").mkdir(parents=True)
            builtin = Path(tmp) / "meipass" / "templates" / "items"
            builtin.mkdir(parents=True)
            (builtin / "y.png").write_bytes(b"y")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable",
                                      str(exe_dir / "MidwayHud.exe")), \
                    mock.patch.object(sys, "_MEIPASS",
                                      str(Path(tmp) / "meipass"),
                                      create=True):
                self.assertEqual(Config().resolve_templates_dir(),
                                 Path(tmp) / "meipass" / "templates")


if __name__ == "__main__":
    unittest.main()
