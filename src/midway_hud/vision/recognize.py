"""识别管线：frame -> Observation，以及多帧投票时序滤波。

场景互斥判定顺序：锚点模板（若有）+ 内容匹配计数 + 面板特征
启发式综合打分，取最高分；都不达标标 unknown，不猜。底部 HUD
（英雄/装备栏/金币）在多数场景常驻，始终识别。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .frame import Frame
from .layout import (AUGMENT_SLOTS, INVENTORY_SLOTS, SHOP_SLOTS,
                     SOUVENIR_SLOTS, ROI, build_layout)
from .templates import MatchResult, TemplateLibrary, is_blank

SCENES = ("combat", "shop", "souvenir", "augment", "unknown")
GOLD_CELLS = 6  # 金币区按 6 位等分逐位识别（待实机校准）


@dataclass
class Observation:
    scene: str = "unknown"
    scene_confidence: float = 0.0
    shop_items: list = field(default_factory=list)        # list[str|None]
    souvenir_candidates: list = field(default_factory=list)
    augment_candidates: list = field(default_factory=list)
    inventory: list = field(default_factory=list)         # list[str|None] x9
    gold: int | None = None
    hero: str | None = None
    confidences: dict = field(default_factory=dict)
    unknowns: list = field(default_factory=list)
    at: float = 0.0

    def to_dict(self) -> dict:
        return {
            "scene": self.scene,
            "scene_confidence": round(self.scene_confidence, 3),
            "shop_items": self.shop_items,
            "souvenir_candidates": self.souvenir_candidates,
            "augment_candidates": self.augment_candidates,
            "inventory": self.inventory,
            "gold": self.gold,
            "hero": self.hero,
            "confidences": {k: round(v, 3) for k, v in self.confidences.items()},
            "unknowns": self.unknowns,
            "at": self.at,
        }


class Recognizer:
    def __init__(self, library: TemplateLibrary,
                 layout: dict[str, ROI] | None = None):
        self.library = library
        self.layout = layout or build_layout()

    def _match_slots(self, frame: Frame, slots: list[str], category: str,
                     obs: Observation, label: str) -> list[MatchResult]:
        results = []
        for slot in slots:
            roi = self.layout[slot]
            result = self.library.match(category, roi.crop(frame))
            results.append(result)
            obs.confidences[slot] = result.confidence
            if not result.known and not result.blank:
                obs.unknowns.append(f"{label}:{slot}")
        return results

    def _anchor_score(self, frame: Frame, scene: str) -> float:
        """锚点模板相似度；无该锚点模板时返回 0。"""
        if scene not in self.library.templates.get("anchors", {}):
            return 0.0
        roi = self.layout.get(f"{scene}_anchor")
        if roi is None:
            return 0.0
        result = self.library.match("anchors", roi.crop(frame),
                                    candidates=[scene])
        return result.confidence

    def _panel_feature(self, frame: Frame, scene: str) -> float:
        """无锚点模板时的弱启发式：面板区非纯色且偏暗（游戏面板特征）。

        只作辅助分，单独不足以判定场景；真实界面需锚点模板校准。
        """
        roi = self.layout.get(f"{scene}_panel")
        if roi is None:
            return 0.0
        mean, std = roi.crop(frame).stats()
        if std < 8:
            return 0.0
        return 0.25 if mean < 110 else 0.1

    @staticmethod
    def _color_frac(frame: Frame, roi: ROI, pred) -> float:
        """ROI 内满足颜色谓词的像素占比（步长采样，4K 帧也快）。

        实机样本标定（2026-12-21）：绿卡面板区 cardgreen 占比
        纪念品 0.73 / 强化 0.38 / 商店 0.06 / 战斗 0.02；商店
        面板 darkpurple 占比 商店 0.73 / 其余 <=0.52；强化橙色
        齿轮图标 orange 占比 0.057，纪念品徽章为 0。
        """
        x, y, w, h = roi.to_pixels(frame)
        step = max(1, min(w, h) // 120)
        hit = total = 0
        px = frame.pixels
        stride = frame.width * 3
        for yy in range(y, y + h, step):
            base = yy * stride
            for xx in range(x, x + w, step):
                i = base + xx * 3
                total += 1
                if pred(px[i], px[i + 1], px[i + 2]):
                    hit += 1
        return hit / total if total else 0.0

    def _scene_features(self, frame: Frame) -> dict:
        cardgreen = lambda r, g, b: g > r + 18 and g >= b and 30 < g < 90
        darkpurple = lambda r, g, b: (r < 70 and g < 60 and b < 90
                                      and b >= r and abs(r - g) < 25)
        orange = lambda r, g, b: r > 140 and 60 < g < 170 and b < 90 and r > g + 30
        return {
            "green": self._color_frac(frame, self.layout["souvenir_panel"],
                                      cardgreen),
            "shop_panel": self._color_frac(frame, self.layout["shop_panel"],
                                           darkpurple),
            "augment_orange": self._color_frac(
                frame, self.layout["augment_0"], orange),
        }

    def recognize(self, frame: Frame) -> Observation:
        obs = Observation(at=time.time())
        lib = self.library

        # 底部 HUD：英雄 / 装备栏 / 金币
        hero_result = lib.match("heroes",
                                self.layout["hero_portrait"].crop(frame))
        obs.hero = hero_result.name
        obs.confidences["hero_portrait"] = hero_result.confidence
        if not hero_result.known and not hero_result.blank:
            obs.unknowns.append("hero")
        inv_results = self._match_slots(frame, INVENTORY_SLOTS, "items",
                                        obs, "inventory")
        obs.inventory = [r.name for r in inv_results]
        obs.gold = self._recognize_gold(frame, obs)

        # 内容匹配（场景判定依据 + 场景内才采纳）
        shop_results = self._match_slots(frame, SHOP_SLOTS, "items",
                                         obs, "shop")
        souvenir_results = self._match_slots(frame, SOUVENIR_SLOTS,
                                             "souvenirs", obs, "souvenir")
        augment_results = self._match_slots(frame, AUGMENT_SLOTS,
                                            "augments", obs, "augment")
        shop_known = sum(1 for r in shop_results if r.known)
        souvenir_known = sum(1 for r in souvenir_results if r.known)
        augment_known = sum(1 for r in augment_results if r.known)
        feat = self._scene_features(frame)
        obs.confidences["feat_green"] = feat["green"]
        obs.confidences["feat_shop_panel"] = feat["shop_panel"]
        obs.confidences["feat_augment_orange"] = feat["augment_orange"]
        # 绿卡选择面板：橙色齿轮图标 -> 强化；否则纪念品徽章
        choice = feat["green"] > 0.25
        is_augment = choice and (feat["augment_orange"] > 0.02
                                 or augment_known >= 1)

        scores = {
            "shop": max(self._anchor_score(frame, "shop"),
                        min(1.0, shop_known / 3) if shop_known >= 2 else 0.0,
                        0.85 if feat["shop_panel"] > 0.60 and not choice
                        else 0.0),
            "souvenir": max(self._anchor_score(frame, "souvenir"),
                            0.9 if souvenir_known >= 2 else 0.0,
                            0.85 if choice and not is_augment else 0.0),
            "augment": max(self._anchor_score(frame, "augment"),
                           0.9 if augment_known >= 1 and choice else 0.0,
                           0.85 if is_augment else 0.0),
            "combat": max(self._anchor_score(frame, "combat"),
                          0.6 if hero_result.known and not choice
                          and feat["shop_panel"] <= 0.60 else 0.0),
        }
        # 纪念品与强化共用卡片区：锚点分决定，内容命中只支持纪念品
        best_scene = max(scores, key=lambda s: scores[s])
        best_score = scores[best_scene]
        second = sorted(scores.values(), reverse=True)[1]
        if best_score < 0.5 or best_score - second < 0.05:
            obs.scene = "unknown"
            obs.scene_confidence = best_score
        else:
            obs.scene = best_scene
            obs.scene_confidence = best_score
        obs.confidences["scene"] = obs.scene_confidence

        if obs.scene == "shop":
            obs.shop_items = [r.name for r in shop_results if not r.blank]
        elif obs.scene == "souvenir":
            obs.souvenir_candidates = [r.name for r in souvenir_results]
        elif obs.scene == "augment":
            obs.augment_candidates = [r.name for r in augment_results]
        # 非对应场景的槽位未知不算未知项，避免仪表盘刷屏
        if obs.scene != "shop":
            obs.unknowns = [u for u in obs.unknowns
                            if not u.startswith("shop:")]
        if obs.scene != "souvenir":
            obs.unknowns = [u for u in obs.unknowns
                            if not u.startswith("souvenir:")]
        if obs.scene != "augment":
            obs.unknowns = [u for u in obs.unknowns
                            if not u.startswith("augment:")]
        if not lib.templates.get("items"):
            obs.unknowns.append("templates:items 为空")
        if not lib.templates.get("souvenirs"):
            obs.unknowns.append("templates:souvenirs 为空")
        if not lib.templates.get("heroes"):
            obs.unknowns.append("templates:heroes 为空")
        if not lib.templates.get("digits"):
            obs.unknowns.append("templates:digits 为空，金币未知")
        return obs

    def _recognize_gold(self, frame: Frame, obs: Observation) -> int | None:
        if not self.library.templates.get("digits"):
            return None  # 无数字模板明确未知，不猜
        x, y, w, h = self.layout["gold"].to_pixels(frame)
        cell_w = max(1, w // GOLD_CELLS)
        digits: list[str] = []
        confidences = []
        for i in range(GOLD_CELLS):
            cell = frame.crop(x + i * cell_w, y, cell_w, h)
            if is_blank(cell):
                if digits:
                    digits.append("?")  # 数字中间出现空位 = 识别不可靠
                continue
            result = self.library.match("digits", cell)
            confidences.append(result.confidence)
            digits.append(result.name if result.known else "?")
        obs.confidences["gold"] = min(confidences) if confidences else 0.0
        if not digits or "?" in digits:
            obs.unknowns.append("gold")
            return None
        return int("".join(digits))


class ObservationFilter:
    """多帧投票：同一字段连续 required 帧一致才提交。

    防动画/悬停遮挡的单帧误认污染状态。提交后字段保持，
    直到新值同样连续 required 帧出现。
    """

    FIELDS = ("scene", "hero", "gold", "inventory", "shop_items",
              "souvenir_candidates", "augment_candidates")
    # 场景专属字段：离开对应场景必须清掉，否则旧候选/货架会
    # 一直留在状态里被引擎当当前画面算（v0.2.8 修过期候选）
    SCENE_FIELDS = {"shop": "shop_items", "souvenir": "souvenir_candidates",
                    "augment": "augment_candidates"}

    def __init__(self, required: int = 3):
        self.required = max(1, required)
        self._pending: dict[str, tuple] = {}
        self.committed: dict[str, object] = {}

    def reset(self) -> None:
        """新一局重置：清投票与已提交值，否则同英雄/同候选的
        patch 永不重发，状态一直为空（v0.2.8）。"""
        self._pending.clear()
        self.committed.clear()

    def _clear_stale_scene_fields(self, scene: str, patch: dict) -> None:
        keep = self.SCENE_FIELDS.get(scene)
        for field_name in self.SCENE_FIELDS.values():
            if field_name == keep:
                continue
            self._pending.pop(field_name, None)
            if self.committed.get(field_name):
                self.committed[field_name] = ()
                patch[field_name] = []

    def apply(self, obs: Observation) -> dict:
        """喂一帧观察，返回本次新提交的字段补丁（可能为空）。"""
        values = {
            "scene": obs.scene,
            "hero": obs.hero,
            "gold": obs.gold,
            "inventory": tuple(obs.inventory),
            "shop_items": tuple(obs.shop_items),
            "souvenir_candidates": tuple(obs.souvenir_candidates),
            "augment_candidates": tuple(obs.augment_candidates),
        }
        patch: dict = {}
        for name, value in values.items():
            if value is None or value == ():
                self._pending.pop(name, None)
                continue
            pending_value, count = self._pending.get(name, (None, 0))
            count = count + 1 if pending_value == value else 1
            self._pending[name] = (value, count)
            # 场景 2 帧投票防单帧闪烁（v0.2.9），其余字段 required 帧
            need = min(2, self.required) if name == "scene" else self.required
            if name == "scene" and value == "unknown":
                if not self.committed.get("scene"):
                    continue
                need = max(3, self.required)
            if count >= need and self.committed.get(name) != value:
                self.committed[name] = value
                patch[name] = list(value) if isinstance(value, tuple) else value
                if name == "scene":
                    self._clear_stale_scene_fields(value, patch)
        return patch
