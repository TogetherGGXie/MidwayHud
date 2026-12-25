"""局内状态模型。屏幕识别字段与手动修正字段分开标注来源。"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

BUILD_STYLES = ("auto", "physical", "magic")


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
    gold: int | None = None      # None=未知，不当 0
    items_internal: list = field(default_factory=list)   # item_* 内部名
    screen_status: dict = field(default_factory=dict)
    screen_souvenirs: list = field(default_factory=list)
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
    manual_status: dict = field(default_factory=dict)
    lives: int = -1              # -1=未填
    # 存储时 owned_souvenirs 沿用旧版手动字段。读取快照时单列手动项，
    # 合并结果供推荐和显示使用，自动识别内容不写入存档。
    owned_souvenirs: list = field(default_factory=list)
    manual_souvenirs: list = field(default_factory=list)
    # 路线锁定（v0.2.5）：locked_route 为路线名，空=未锁；
    # opening_souvenir 为开局纪念品，用于建议锁定
    locked_route: str = ""
    build_style: str = "auto"
    build_hero_id: str = ""
    # 随快照传给引擎，独立于手选字段，不写入本局存档。
    build_decision: dict = field(default_factory=dict)
    opening_souvenir: str = ""
    # 强化栏（v0.2.5）：已镶嵌强化名，手动确认加入（识别不自动确认）
    owned_augments: list = field(default_factory=list)
    # 强化核心追踪（v0.2.9）：seed 无强化分级数据，核心由用户手动
    # 标记、目标数手动设，不编造档位
    core_augments: list = field(default_factory=list)
    augment_target: int = 0      # 核心目标数，0=未设
    teammates: list = field(default_factory=list)
    manual_hero_id: str = ""     # 手动选英雄，优先于识别结果
    manual_items: list = field(default_factory=list)     # 中文名

    @property
    def effective_hero_id(self) -> str:
        return self.manual_hero_id or self.hero_id

    @property
    def effective_build(self) -> str:
        if self.build_hero_id and self.build_hero_id != self.effective_hero_id:
            return "auto"
        return self.build_style if self.build_style in BUILD_STYLES else "auto"

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("build_decision")
        d["effective_hero_id"] = self.effective_hero_id
        d["build_style"] = self.effective_build
        d["screen_age_sec"] = (round(time.time() - self.last_screen_at, 1)
                               if self.last_screen_at else None)
        return d


# 手动登记字段落盘（v0.2.8）：exe 误关/崩溃后重启恢复整局登记。
# 金币不落盘（识别值瞬时、手动值也很快过期，恢复了反而误导）。
PERSIST_FIELDS = ("manual_items", "owned_augments", "core_augments",
                  "augment_target", "owned_souvenirs",
                  "locked_route", "opening_souvenir", "manual_hero_id", "build_style", "build_hero_id",
                  "difficulty", "chapter", "round_no", "lives",
                  "hero_level", "teammates")
PERSIST_MAX_AGE_SEC = 12 * 3600


class StateStore:
    """线程安全的状态容器：采集线程写、引擎/界面读。

    persist_path 给定时，手动字段变更写 JSON 到该路径、启动时
    恢复（>12h 过期或文件损坏则忽略，不崩）；reset 清落盘。
    """

    def __init__(self, persist_path: Path | str | None = None, *, decide_build=None) -> None:
        self._lock = threading.Lock()
        self._decide_build = decide_build
        self._state = RunState()
        self.persist_path = Path(persist_path) if persist_path else None
        self.persist_error = ""
        if self.persist_path:
            self._restore()
        self._update_build()

    def _update_build(self, frame=False):
        if self._decide_build:
            self._state.build_decision = self._decide_build(self._state, frame)

    # ---- 落盘 / 恢复 ----
    def _restore(self) -> None:
        try:
            data = json.loads(self.persist_path.read_text(encoding="utf-8"))
            saved_at = float(data["saved_at"])
            saved = data["state"]
            if not isinstance(saved, dict):
                return
            age = time.time() - saved_at
            if age < 0 or age > PERSIST_MAX_AGE_SEC:
                return  # 过期（或时钟异常）不恢复上一局登记
            for name in PERSIST_FIELDS:
                if name not in saved:
                    continue
                value = saved[name]
                current = getattr(self._state, name)
                if isinstance(current, list):
                    if isinstance(value, list):
                        setattr(self._state, name,
                                [str(v) for v in value if v])
                elif isinstance(current, str):
                    if isinstance(value, str):
                        setattr(self._state, name, value)
                elif isinstance(current, int) and isinstance(value, int) \
                        and not isinstance(value, bool):
                    setattr(self._state, name, value)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # 损坏/缺失忽略，干净启动

    def _manual_changed_locked(self, update_build=True) -> None:
        """调用方须持锁。写失败只记录不抛，落盘不能拖垮 HUD。"""
        if update_build:
            self._update_build()
        if not self.persist_path:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"saved_at": time.time(),
                       "state": {k: getattr(self._state, k)
                                 for k in PERSIST_FIELDS}}
            tmp = self.persist_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False),
                           encoding="utf-8")
            tmp.replace(self.persist_path)
            self.persist_error = ""
        except OSError as exc:
            self.persist_error = str(exc)

    def _clear_persisted(self) -> None:
        if not self.persist_path:
            return
        try:
            self.persist_path.unlink(missing_ok=True)
        except OSError as exc:
            self.persist_error = str(exc)

    def get(self) -> RunState:
        with self._lock:
            data = asdict(self._state)
            data["abilities"] = [Ability(**a) for a in data["abilities"]]
            for name in ("lives", "difficulty", "chapter", "hero_level", "round_no"):
                unset = -1 if name == "lives" else 0
                if data[name] != unset:
                    data["manual_status"][name] = data[name]
                elif name == "round_no" and "chapter" in data["manual_status"]:
                    continue
                elif name in data["screen_status"]:
                    data[name] = data["screen_status"][name]
            data["manual_souvenirs"] = data["owned_souvenirs"]
            data["owned_souvenirs"] = list(dict.fromkeys(
                data["screen_souvenirs"] + data["manual_souvenirs"]))
            return RunState(**data)

    def update_screen(self, patch: dict) -> None:
        allowed = {"scene", "hero_id", "gold", "items_internal",
                   "shop_offers", "souvenir_candidates", "augment_candidates",
                   "recognition", "screen_souvenirs"}
        with self._lock:
            if patch.get("hero_id") and self._state.hero_id and patch["hero_id"] != self._state.hero_id:
                self._state.items_internal = []
                self._state.screen_souvenirs = []
            for k, v in patch.items():
                if k == "screen_status":
                    for name, value in v.items():
                        if value is None:
                            self._state.screen_status.pop(name, None)
                        else:
                            self._state.screen_status[name] = value
                elif k in allowed:
                    setattr(self._state, k, v)
            self._state.source = "screen"
            self._state.screen_active = True
            self._state.last_screen_at = time.time()
            if {"recognition", "hero_id", "items_internal", "screen_souvenirs"}.intersection(patch):
                self._update_build(frame=True)

    def update_manual(self, patch: dict) -> None:
        allowed = {"difficulty", "chapter", "round_no", "lives",
                   "owned_souvenirs", "souvenir_candidates", "shop_offers",
                   "teammates", "manual_hero_id", "manual_items", "gold",
                   "hero_level", "locked_route", "opening_souvenir",
                   "owned_augments", "core_augments", "augment_target"}
        if not isinstance(patch, dict):
            return
        int_ranges = {
            "difficulty": (0, 6), "chapter": (0, 3),
            "round_no": (0, 10_000), "lives": (-1, 99),
            "hero_level": (0, 30), "augment_target": (0, 20),
        }
        list_fields = {"owned_souvenirs", "souvenir_candidates",
                       "shop_offers", "teammates", "manual_items",
                       "owned_augments", "core_augments"}
        string_fields = {"manual_hero_id", "locked_route", "opening_souvenir"}
        with self._lock:
            for k, v in patch.items():
                if k not in allowed:
                    continue
                if k == "gold":
                    # 手动金币：None=清回未知；数字容错转 int，垃圾值忽略
                    if v is None:
                        self._state.gold = None
                    else:
                        try:
                            self._state.gold = max(0, int(v))
                        except (TypeError, ValueError):
                            pass
                    continue
                if k in int_ranges:
                    if isinstance(v, bool):
                        continue
                    try:
                        value = int(v)
                    except (TypeError, ValueError):
                        continue
                    low, high = int_ranges[k]
                    setattr(self._state, k, max(low, min(high, value)))
                elif k in list_fields:
                    if not isinstance(v, list):
                        continue
                    clean = []
                    for item in v[:100]:
                        if k == "souvenir_candidates" and (item is None or (isinstance(item, str) and not item.strip())):
                            clean.append(None)
                        elif isinstance(item, str) and item.strip():
                            clean.append(item.strip())
                    if (k == "owned_souvenirs" and "opening_souvenir" not in patch
                            and self._state.opening_souvenir in self._state.owned_souvenirs
                            and self._state.opening_souvenir not in clean):
                        self._state.opening_souvenir = ""
                    setattr(self._state, k, clean)
                elif k in string_fields:
                    if isinstance(v, str):
                        setattr(self._state, k, v.strip()[:200])
            # 先提交英雄，避免一次提交的字段顺序改变流派归属。
            if patch.get("build_style") in BUILD_STYLES and self._state.effective_hero_id:
                self._state.build_style = patch["build_style"]
                self._state.build_hero_id = self._state.effective_hero_id
            relevant = {"build_style", "manual_hero_id", "locked_route", "owned_souvenirs",
                        "owned_augments", "core_augments", "manual_items"}
            self._manual_changed_locked(update_build=bool(relevant.intersection(patch)))

    def add_owned_souvenir(self, name: str) -> bool:
        """确认选中的纪念品加入已拥有（去重）；首件自动填开局纪念品。"""
        name = (name or "").strip()
        if not name:
            return False
        with self._lock:
            if name in self._state.owned_souvenirs or name in self._state.screen_souvenirs:
                return False
            if not self._state.screen_souvenirs and not self._state.owned_souvenirs \
                    and not self._state.opening_souvenir:
                self._state.opening_souvenir = name
            self._state.owned_souvenirs.append(name)
            self._manual_changed_locked()
            return True

    def add_owned_augment(self, name: str) -> bool:
        """把强化加入强化栏（去重）。返回是否实际新增。"""
        name = (name or "").strip()
        if not name:
            return False
        with self._lock:
            if name in self._state.owned_augments:
                return False
            self._state.owned_augments.append(name)
            self._manual_changed_locked()
            return True

    def remove_owned_augment(self, name: str) -> bool:
        name = (name or "").strip()
        with self._lock:
            if name not in self._state.owned_augments:
                return False
            self._state.owned_augments.remove(name)
            if name in self._state.core_augments:
                self._state.core_augments.remove(name)
            self._manual_changed_locked()
            return True

    def set_core_augment(self, name: str, core: bool) -> bool:
        """手动标记/取消核心强化（v0.2.9）。标记时不在强化栏的
        先加入强化栏；取消只移出核心名单。"""
        name = (name or "").strip()
        if not name:
            return False
        with self._lock:
            if core:
                if name not in self._state.owned_augments:
                    self._state.owned_augments.append(name)
                if name in self._state.core_augments:
                    return False
                self._state.core_augments.append(name)
            else:
                if name not in self._state.core_augments:
                    return False
                self._state.core_augments.remove(name)
            self._manual_changed_locked()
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
            self._manual_changed_locked()
            return True

    def remove_manual_item(self, name: str) -> bool:
        name = (name or "").strip()
        with self._lock:
            if name not in self._state.manual_items:
                return False
            self._state.manual_items.remove(name)
            self._manual_changed_locked()
            return True

    def reset_run(self) -> None:
        with self._lock:
            keep = {k: getattr(self._state, k)
                    for k in ("difficulty", "manual_hero_id", "screen_active")}
            self._state = RunState(**keep)
            self._clear_persisted()
