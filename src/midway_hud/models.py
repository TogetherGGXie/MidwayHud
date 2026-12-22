"""局内状态模型。屏幕识别字段与手动修正字段分开标注来源。"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, asdict


@dataclass
class Ability:
    name: str
    level: int = 0
    ultimate: bool = False
    passive: bool = False


@dataclass
class RunState:
    # 屏幕识别（source=screen，经多帧投票提交）
    source: str = "screen"
    screen_active: bool = False
    scene: str = "unknown"       # combat/shop/souvenir/augment/unknown
    hero_id: str = ""            # npc_dota_hero_*
    gold: int = 0
    items_internal: list = field(default_factory=list)   # item_* 内部名
    shop_offers: list = field(default_factory=list)      # 中文名
    souvenir_candidates: list = field(default_factory=list)  # 中文名
    augment_candidates: list = field(default_factory=list)   # 中文名
    recognition: dict = field(default_factory=dict)      # 置信度/未知项
    last_screen_at: float = 0.0
    # 手动补录/修正（屏幕拿不到或识别不准时）
    hero_level: int = 0
    abilities: list = field(default_factory=list)        # list[Ability]
    difficulty: int = 0          # 1-6, 0=未填
    chapter: int = 0             # 1-3, 0=未填
    round_no: int = 0
    lives: int = -1              # -1=未填
    owned_souvenirs: list = field(default_factory=list)
    # 路线锁定（v0.2.5）：locked_route 为路线名，空=未锁；
    # opening_souvenir 为开局纪念品，用于建议锁定
    locked_route: str = ""
    opening_souvenir: str = ""
    # 强化栏（v0.2.5）：已镶嵌强化名，手动确认加入（识别不自动确认）
    owned_augments: list = field(default_factory=list)
    teammates: list = field(default_factory=list)
    manual_hero_id: str = ""     # 手动选英雄，优先于识别结果
    manual_items: list = field(default_factory=list)     # 中文名

    @property
    def effective_hero_id(self) -> str:
        return self.manual_hero_id or self.hero_id

    def to_dict(self) -> dict:
        d = asdict(self)
        d["effective_hero_id"] = self.effective_hero_id
        d["screen_age_sec"] = (round(time.time() - self.last_screen_at, 1)
                               if self.last_screen_at else None)
        return d


class StateStore:
    """线程安全的状态容器：采集线程写、引擎/界面读。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = RunState()

    def get(self) -> RunState:
        with self._lock:
            return RunState(**{**asdict(self._state),
                               "abilities": [Ability(**a) if isinstance(a, dict) else a
                                             for a in self._state.abilities]})

    def update_screen(self, patch: dict) -> None:
        allowed = {"scene", "hero_id", "gold", "items_internal",
                   "shop_offers", "souvenir_candidates", "augment_candidates",
                   "recognition"}
        with self._lock:
            for k, v in patch.items():
                if k in allowed:
                    setattr(self._state, k, v)
            self._state.source = "screen"
            self._state.screen_active = True
            self._state.last_screen_at = time.time()

    def update_manual(self, patch: dict) -> None:
        allowed = {"difficulty", "chapter", "round_no", "lives",
                   "owned_souvenirs", "souvenir_candidates", "shop_offers",
                   "teammates", "manual_hero_id", "manual_items", "gold",
                   "hero_level", "locked_route", "opening_souvenir",
                   "owned_augments"}
        with self._lock:
            for k, v in patch.items():
                if k in allowed:
                    setattr(self._state, k, v)

    def add_owned_augment(self, name: str) -> bool:
        """把强化加入强化栏（去重）。返回是否实际新增。"""
        name = (name or "").strip()
        if not name:
            return False
        with self._lock:
            if name in self._state.owned_augments:
                return False
            self._state.owned_augments.append(name)
            return True

    def remove_owned_augment(self, name: str) -> bool:
        name = (name or "").strip()
        with self._lock:
            if name not in self._state.owned_augments:
                return False
            self._state.owned_augments.remove(name)
            return True

    def add_manual_item(self, name: str) -> bool:
        """把装备加入手动已拥有（去重）。返回是否实际新增。

        装备栏识别未校准前，章节购买顺序靠手动点选推进（v0.2.6）；
        识别 items_internal 与 manual_items 在引擎侧合并判定 owned。
        """
        name = (name or "").strip()
        if not name:
            return False
        with self._lock:
            if name in self._state.manual_items:
                return False
            self._state.manual_items.append(name)
            return True

    def remove_manual_item(self, name: str) -> bool:
        name = (name or "").strip()
        with self._lock:
            if name not in self._state.manual_items:
                return False
            self._state.manual_items.remove(name)
            return True

    def reset_run(self) -> None:
        with self._lock:
            keep = {k: getattr(self._state, k)
                    for k in ("difficulty", "manual_hero_id", "screen_active")}
            self._state = RunState(**keep)
