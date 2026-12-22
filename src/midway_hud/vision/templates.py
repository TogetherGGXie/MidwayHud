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

try:
    import numpy as np
except ImportError:  # 支持纯标准库模式
    np = None
from dataclasses import dataclass
from pathlib import Path

from .frame import Frame, ImageError, load_image

CATEGORIES = ("items", "souvenirs", "heroes", "digits", "anchors", "augments")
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


class TemplateLibrary:
    def __init__(self, root: str | Path | None = None,
                 threshold: float = 0.75, min_margin: float = 0.03):
        self.root = Path(root) if root else None
        self.threshold = threshold
        self.min_margin = min_margin
        self.templates: dict[str, dict[str, list[float]]] = {
            cat: {} for cat in CATEGORIES}
        self._lock = threading.RLock()
        self._matrices = {}
        self.load_errors: list[str] = []
        if self.root:
            self.load(self.root)

    def load(self, root: str | Path) -> None:
        root = Path(root)
        with self._lock:
            self._load(root)

    def _load(self, root: Path) -> None:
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
                self.load_errors.append(f"{alias_file}: {exc}")
        manifest = root / "manifest.json"
        active = None
        if manifest.is_file():
            import json
            try:
                active = set(json.loads(manifest.read_text(encoding="utf-8")))
            except (ValueError, TypeError, OSError):
                self.load_errors.append("图标清单无效，请重新提取")
        for category in CATEGORIES:
            folder = root / category
            if not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                if active is not None and f"{category}/{path.name}" not in active:
                    continue
                if path.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                try:
                    self.add(category, aliases.get(path.stem, path.stem),
                             load_image(path))
                except (ImageError, OSError) as exc:
                    self.load_errors.append(f"{path}: {exc}")

    def add(self, category: str, name: str, frame: Frame) -> bool:
        with self._lock:
            vector = normalize_icon(frame)
            if vector is None:
                self.load_errors.append(f"{category}/{name}: 模板近乎纯色，已跳过")
                return False
            self.templates.setdefault(category, {})[name] = vector
            self._matrices.pop(category, None)
            return True

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {cat: len(items) for cat, items in self.templates.items()}

    def match(self, category: str, roi_frame: Frame,
              candidates: list[str] | None = None) -> MatchResult:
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
            else:
                entries = tuple(pool.items())
        vector = normalize_icon(roi_frame)
        if vector is None:
            return MatchResult(None, 0.0, 0.0, blank=True)
        if fast:
            scores = np.einsum("ij,j->i", matrix, vector)
            best, second = scores.argsort()[-2:][::-1]
            best_score, best_name = float(scores[best]), names[best]
            second_score, second_name = float(scores[second]), names[second]
        else:
            scored = sorted(
                ((sum(a * b for a, b in zip(vector, tmpl)), name)
                 for name, tmpl in entries), reverse=True)
            best_score, best_name = scored[0]
            second_score, second_name = scored[1] if len(scored) > 1 else (0.0, None)
        confidence = max(0.0, min(1.0, best_score))
        margin = best_score - second_score
        if confidence < self.threshold or margin < self.min_margin:
            return MatchResult(None, confidence, margin, second_name)
        return MatchResult(best_name, confidence, margin, second_name)
