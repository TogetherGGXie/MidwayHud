"""图标模板库与模板匹配。

模板目录结构（文件名 = 内部名，扩展名 .bmp/.png/.ppm）::

    templates/
      items/item_greater_crit.bmp
      souvenirs/<纪念品中文名或英文名>.bmp
      heroes/npc_dota_hero_sniper.bmp
      digits/0.bmp ... digits/9.bmp
      anchors/shop.bmp / souvenir.bmp / augment.bmp / combat.bmp（可选）

匹配方法：ROI 与模板都取中心 2/3、缩放至 24x24、灰度零均值
单位范数归一化后算余弦相似度。最佳相似度低于阈值、或与次佳
差值太小（分不清）时返回未知，绝不猜。
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, replace
from operator import mul
from pathlib import Path

try:
    import numpy as np
except ImportError:  # 支持纯标准库模式
    np = None

from .frame import Frame, ImageError, load_image

try:
    from math import sumprod
except ImportError:  # Python 3.10 / 3.11
    def sumprod(left, right):
        return sum(map(mul, left, right))

CATEGORIES = ("items", "souvenirs", "heroes", "digits", "anchors", "augments",
              "hero_abilities")
ICON_SIZE = 24
IMAGE_SUFFIXES = {".bmp", ".png", ".ppm"}
# 模板文件名用 ASCII（Wine/旧代码页下中文文件名会丢失），
# 加载时映射回中文显示名，识别结果仍为中文名。
NAME_ALIASES = {
    "souv_mushroom_cape": "礼菇吉娜披风",
    "souv_pilot_radio": "飞行员电台",
    "aug_glass_cannon": "玻璃大炮强化",
    "aug_take_gold": "拿走金钱",
}


@dataclass
class MatchResult:
    name: str | None          # None = 未知（低于阈值或分不清）
    confidence: float         # 最佳相似度 0-1
    margin: float             # 最佳与次佳之差
    second_name: str | None = None
    blank: bool = False       # 区域近乎纯色，视为空槽
    tied: tuple[str, ...] = () # 完全相同且无法区分的候选

    @property
    def known(self) -> bool:
        return self.name is not None


def normalize_icon(frame: Frame) -> list[float] | None:
    """中心裁剪 + 缩放 + 灰度归一化；纯色区域返回 None。"""
    crop = frame.center_crop(2 / 3)
    if np is not None and min(crop.width, crop.height) >= ICON_SIZE:
        # 与 Frame.resize 的整像素分区、向下取整保持一致。
        pixels = np.frombuffer(crop.pixels, np.uint8).reshape(crop.height, crop.width, 3)
        x = np.arange(ICON_SIZE + 1) * crop.width // ICON_SIZE
        y = np.arange(ICON_SIZE + 1) * crop.height // ICON_SIZE
        sums = np.add.reduceat(pixels, x[:-1], axis=1, dtype=np.uint32)
        sums = np.add.reduceat(sums, y[:-1], axis=0)
        area = np.diff(y)[:, None] * np.diff(x)
        rgb = (sums // area[:, :, None]).reshape(-1, 3)
        gray = (rgb @ [0.299, 0.587, 0.114]).tolist()
    else:
        gray = crop.resize(ICON_SIZE, ICON_SIZE).gray()
    mean = sum(gray) / len(gray)
    centered = [v - mean for v in gray]
    norm = math.sqrt(sum(v * v for v in centered))
    if norm < 1e-6:
        return None
    return [v / norm for v in centered]


def is_blank(frame: Frame, std_threshold: float = 6.0) -> bool:
    crop = frame.center_crop(2 / 3)
    if np is not None:
        p = np.frombuffer(crop.pixels, np.uint8).reshape(-1, 3)
        gray = p[:, 0] * .299 + p[:, 1] * .587 + p[:, 2] * .114
        return bool(gray.std() < std_threshold)
    _mean, std = crop.stats()
    return std < std_threshold


def _backpack_vector(frame: Frame) -> list[float] | None:
    """背包的灰色图标保留 HSV 明度，彩色装备的加权灰度会丢掉蓝紫色高光。"""
    pixels = frame.pixels
    gray = bytes(map(max, pixels[::3], pixels[1::3], pixels[2::3]))
    rgb = bytearray(len(pixels))
    rgb[::3] = rgb[1::3] = rgb[2::3] = gray
    return normalize_icon(Frame(frame.width, frame.height, rgb))


def _uncovered_columns(vector):
    """禁用装备有两条固定竖栏，去掉遮挡列后重新做零均值归一化。"""
    visible = [v for i, v in enumerate(vector)
               if i % ICON_SIZE in {0, 1, 2, 3, 4, 10, 11, 12, 13, 14, 15, 16, 23}]
    mean = sum(visible) / len(visible)
    visible = [v - mean for v in visible]
    norm = math.sqrt(sum(v * v for v in visible)) or 1
    return [v / norm for v in visible]


class TemplateLibrary:
    def __init__(self, root: str | Path | None = None,
                 threshold: float = 0.75, min_margin: float = 0.03,
                 item_names: dict[str, str] | None = None):
        self.item_names = item_names or {}
        self.root = Path(root) if root else None
        self.threshold = threshold
        self.min_margin = min_margin
        self.templates: dict[str, dict[str, list[float]]] = {
            cat: {} for cat in CATEGORIES}
        self._lock = threading.RLock()
        self._matrices = {}
        self._barred_items = {}
        self._recent: dict[tuple, MatchResult] = {}
        self.load_errors: list[str] = []
        # 按来源分层：热加载同一目录时整层替换（清掉已删除/改名
        # 的旧模板），后加载的层覆盖先加载的同名模板，提取层
        # 清空后内置层仍在。add() 的手工模板单独一层。
        self._layers: dict[str, dict[str, dict[str, list[float]]]] = {}
        self._layer_errors: dict[str, list[str]] = {}
        if self.root:
            self.load(self.root)

    def _refresh(self) -> None:
        merged: dict[str, dict[str, list[float]]] = {
            cat: {} for cat in CATEGORIES}
        for layer in self._layers.values():
            for category, entries in layer.items():
                merged.setdefault(category, {}).update(entries)
        self.templates = merged
        self._barred_items.clear()
        self._recent = {}
        self._matrices.clear()  # 模板变化后矩阵缓存失效
        self.load_errors = [error for errors
                            in self._layer_errors.values()
                            for error in errors]

    def load(self, root: str | Path) -> None:
        with self._lock:
            self._load(Path(root))

    def _load(self, root: Path) -> None:
        key = str(root.resolve())
        layer: dict[str, dict[str, list[float]]] = {}
        errors: list[str] = []
        # 提取模板的 ASCII 文件名 -> 中文名映射（v0.3.0 aliases.json）
        aliases = dict(NAME_ALIASES)
        alias_file = root / "aliases.json"
        if alias_file.is_file():
            try:
                import json
                extra = json.loads(alias_file.read_text(encoding="utf-8"))
                if isinstance(extra, dict):
                    aliases.update({str(k): str(v)
                                    for k, v in extra.items()})
            except (OSError, ValueError) as exc:
                errors.append(f"{alias_file}: {exc}")
        # manifest 清单过滤过期图标（GPT 版）；无清单则全量加载
        manifest = root / "manifest.json"
        active = None
        if manifest.is_file():
            import json
            try:
                active = set(json.loads(manifest.read_text(encoding="utf-8")))
            except (ValueError, TypeError, OSError):
                errors.append("图标清单无效，请重新提取")
        for category in CATEGORIES:
            folder = root / category
            if not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                if active is not None and f"{category}/{path.name}" not in active:
                    continue
                if path.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                name = aliases.get(path.stem, path.stem)
                try:
                    icon = load_image(path)
                    vector = normalize_icon(icon)
                except (ImageError, OSError) as exc:
                    errors.append(f"{path}: {exc}")
                    continue
                if vector is None:
                    errors.append(
                        f"{category}/{name}: 模板近乎纯色，已跳过")
                    continue
                layer.setdefault(category, {})[name] = vector
                if category == "items":
                    layer.setdefault("backpack", {})[name] = _backpack_vector(icon) or vector
        # 同一来源重载：替换整层（保留层序），旧模板不残留
        self._layers[key] = layer
        self._layer_errors[key] = errors
        self._refresh()

    def add(self, category: str, name: str, frame: Frame) -> bool:
        with self._lock:
            vector = normalize_icon(frame)
            if vector is None:
                self._layer_errors.setdefault("", []).append(
                    f"{category}/{name}: 模板近乎纯色，已跳过")
                self._refresh()
                return False
            self._layers.setdefault("", {}).setdefault(
                category, {})[name] = vector
            if category == "items":
                self._layers[""].setdefault("backpack", {})[name] = _backpack_vector(frame) or vector
            self._refresh()
            return True

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {cat: len(pool) for cat, pool in self.templates.items()
                    if cat != "backpack"}

    def match(self, category: str, roi_frame: Frame,
              candidates: list[str] | None = None) -> MatchResult:
        # 同一格在连续帧通常完全相同。仅缓存小图标，不保留整帧或锚点区域。
        if candidates is not None or len(roi_frame.pixels) > 96 * 1024:
            return self._match(category, roi_frame, candidates)
        key = (category, roi_frame.width, roi_frame.height, roi_frame.pixels,
               self.threshold, self.min_margin)
        with self._lock:
            recent = self._recent
            cached = recent.get(key)
            if cached is not None:
                return replace(cached)
        result = self._match(category, roi_frame, None)
        with self._lock:
            # 若匹配期间发生热加载，recent 仍指向弃用的缓存。
            if len(recent) >= 64:
                recent.pop(next(iter(recent)))
            recent[key] = replace(result)
        return result

    def _match(self, category: str, roi_frame: Frame,
               candidates: list[str] | None) -> MatchResult:
        if is_blank(roi_frame):
            return MatchResult(None, 0.0, 0.0, blank=True)
        with self._lock:
            pool = self.templates.get(category, {})
            if candidates is not None:
                pool = {k: pool[k] for k in candidates if k in pool}
            if not pool:
                return MatchResult(None, 0.0, 0.0)
            fast = np is not None and candidates is None and len(pool) > 8
            if fast:
                if category not in self._matrices:
                    self._matrices[category] = (tuple(pool), np.array(list(pool.values())))
                names, matrix = self._matrices[category]
        vector = normalize_icon(roi_frame)
        if vector is None:
            return MatchResult(None, 0.0, 0.0, blank=True)
        if fast:
            scores = np.einsum("ij,j->i", matrix, vector)
            scored = [(float(scores[i]), names[i])
                      for i in range(len(names))]
        else:
            scored = [(sumprod(vector, tmpl), name)
                      for name, tmpl in pool.items()]
        return self._rank(category, pool, scored)

    def match_barred_item(self, icon: Frame) -> MatchResult | None:
        """只在两条竖栏都存在时复核，避免一般低分图标误匹配。"""
        vector = normalize_icon(icon)
        if vector is None:
            return None
        for x in (6, 7, 8, 19, 20, 21):
            col = vector[x::ICON_SIZE]
            if max(col) - min(col) > .055:
                return None
        with self._lock:
            pool = self.templates["items"]
            if not pool:
                return None
            if not self._barred_items:
                self._barred_items = {k: _uncovered_columns(v) for k, v in pool.items()}
            visible = _uncovered_columns(vector)
            scored = [(sumprod(visible, tmpl), name)
                      for name, tmpl in self._barred_items.items()]
        result = self._rank("items", pool, scored)
        return result if result.known and result.confidence >= .8 and result.margin >= .08 else None

    def _rank(self, category, pool, scored) -> MatchResult:
        best_score, best_name = max(scored)
        # 同一显示名的内部别名共享图标时不制造歧义。不同显示名
        # 共用图标时保留 unknown，避免按字典序猜错物品。
        labels = self.item_names if category in ("items", "backpack") else {}
        best_label = labels.get(best_name, best_name)
        def same_candidate(name: str) -> bool:
            if labels:
                return labels.get(name, name) == best_label
            return pool[name] == pool[best_name]
        second_score, second_name = max(
            ((score, name) for score, name in scored
             if not same_candidate(name)), default=(0.0, None))
        confidence = max(0.0, min(1.0, best_score))
        margin = best_score - second_score
        if (second_name and confidence >= self.threshold
                and margin <= 1e-12):
            tied = tuple(name for score, name in scored
                         if best_score - score <= 1e-12)
            if (all(pool[name] == pool[best_name] for name in tied)
                    and all(best_score - score >= self.min_margin
                            for score, name in scored if name not in tied)):
                return MatchResult(None, confidence, 0.0, second_name,
                                   tied=tied)
        if confidence < self.threshold or margin < self.min_margin:
            return MatchResult(None, confidence, margin, second_name)
        return MatchResult(best_name, confidence, margin, second_name)
