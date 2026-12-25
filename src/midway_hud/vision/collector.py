"""采集线程：自适应间隔抓帧 -> 识别 -> 多帧投票 -> 写 StateStore。

战斗/未知场景低频（省 CPU），商店/选择界面高频（决策窗口短）。
capture_fn 可注入，方便离线测试与 --recognize-image 复用。
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from ..data_pack import DataPack
from ..models import StateStore
from .capture import CaptureUnavailable, capture_frame
from .frame import Frame
from .recognize import Observation, ObservationFilter, Recognizer

FAST_SCENES = {"shop", "souvenir", "augment"}


class ScreenCollector:
    def __init__(self, store: StateStore, pack: DataPack,
                 recognizer: Recognizer,
                 capture_fn: Callable[[], Frame] | None = None,
                 vote_frames: int = 3,
                 fast_interval: float = 0.15,
                 slow_interval: float = 0.7):
        self.store = store
        self.pack = pack
        self.recognizer = recognizer
        self.capture_fn = capture_fn or capture_frame
        self.filter = ObservationFilter(required=vote_frames)
        self.fast_interval = fast_interval
        self.slow_interval = slow_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_ms = 0.0
        self.frames = 0
        self.last_scene = "unknown"
        self.last_error = ""
        self.last_observation: Observation | None = None
        self.last_frame: Frame | None = None  # 供仪表盘一键存校准样本
        self.last_frame_at = 0.0

    @property
    def interval(self) -> float:
        return (self.fast_interval if self.last_scene in FAST_SCENES
                else self.slow_interval)

    def status(self) -> dict:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "frames": self.frames,
            "processing_ms": self.last_ms,
            "last_scene": self.last_scene,
            "last_error": self.last_error,
            "interval_sec": self.interval,
            "templates": self.recognizer.library.counts(),
            "template_errors": self.recognizer.library.load_errors[:5],
        }

    def step(self) -> Observation:
        """抓一帧并处理（线程循环与测试共用）。"""
        frame = self.capture_fn()
        self.last_frame = frame
        self.last_frame_at = time.time()
        obs = self.recognizer.recognize(frame)
        self.frames += 1
        self.last_scene = obs.scene
        self.last_observation = obs
        patch = self.filter.apply(obs)
        state_patch = self._to_state_patch(patch)
        # 已提交的物品必须在当前帧仍可见。遮挡或新物品还在逐格投票时不累计转型票。
        def stable(field, slots):
            known = self.filter.committed.get(field, ())
            return [n for n in known if n] == [n for n in slots or () if n]

        state_patch["recognition"] = {
            "holdings_stable": (
                bool(obs.inventory or obs.owned_souvenirs is not None)
                and (not self.filter.committed.get("hero") or obs.hero == self.filter.committed["hero"])
                and stable("inventory", obs.inventory)
                and stable("owned_souvenirs", obs.owned_souvenirs)),
            "scene": obs.scene,
            "scene_confidence": round(obs.scene_confidence, 3),
            "confidences": {k: round(v, 3)
                            for k, v in obs.confidences.items()},
            "unknowns": obs.unknowns,
            "frames": self.frames,
        }
        # scene 只走投票滤波提交（2 帧，v0.2.9），不再单帧直写防闪烁
        self.store.update_screen(state_patch)
        return obs

    def _to_state_patch(self, patch: dict) -> dict:
        out: dict = {}
        if "scene" in patch:
            out["scene"] = patch["scene"]
        if patch.get("hero"):
            out["hero_id"] = patch["hero"]
        if any(name in patch for name in ObservationFilter.STATUS):
            out["screen_status"] = {
                name: patch[name] for name in ObservationFilter.STATUS if name in patch}
        if "gold" in patch:
            out["gold"] = patch["gold"]
        if "inventory" in patch:
            out["items_internal"] = [n for n in patch["inventory"] if n]
        if "shop_items" in patch:
            out["shop_offers"] = [
                self.pack.item_name_zh(n) or n
                for n in patch["shop_items"] if n]
        if "owned_souvenirs" in patch:
            names = []
            for n in patch["owned_souvenirs"]:
                if n:
                    entry = self.pack.souvenir(n)
                    names.append(entry["name_zh"] if entry else n)
            out["screen_souvenirs"] = list(dict.fromkeys(names))
        if "souvenir_candidates" in patch:
            # 保留卡位：未认清的卡留 None 占位，Ctrl+Alt+1/2/3
            # 才能对应到第 N 张卡（v0.2.8）
            names = []
            for n in patch["souvenir_candidates"]:
                if not n:
                    names.append(None)
                    continue
                entry = self.pack.souvenir(n)
                names.append(entry["name_zh"] if entry else n)
            out["souvenir_candidates"] = names
        if "augment_candidates" in patch:
            out["augment_candidates"] = [
                (self.pack.augment_name_zh(n) or n) if n else None
                for n in patch["augment_candidates"]]
        return out

    def reset_filter(self) -> None:
        """新一局：清投票滤波，让同英雄/同候选能重新提交。"""
        self.filter.reset()
        self.last_scene = "unknown"

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.step()
                self.last_error = ""
            except CaptureUnavailable as exc:
                self.last_error = str(exc)
                self._stop.wait(0.7)  # 捕获不可用时慢重试，不刷屏
                continue
            except Exception as exc:  # 采集线程不能拖垮主程序
                self.last_error = f"识别失败: {exc}"
            elapsed = time.monotonic() - started
            self.last_ms = round(1000 * elapsed, 1)
            self._stop.wait(max(0.02, elapsed * 0.25, self.interval - elapsed))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="midway-screen-collector")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
