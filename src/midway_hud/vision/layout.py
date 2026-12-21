"""ROI 布局：相对坐标 profile（16:9 基准）。

重要：以下数值是**待实机校准的初始值**，按 Dota 2 默认 HUD
的大致位置估算，未在真实游戏画面上验证。校准方法见 README
「校准流程」：--capture-sample 存图后对照调整 config.json 的
roi_overrides（键为 ROI 名，值为 [x, y, w, h] 相对坐标 0-1），
无需改代码。
"""
from __future__ import annotations

from dataclasses import dataclass

from .frame import Frame


@dataclass(frozen=True)
class ROI:
    x: float
    y: float
    w: float
    h: float

    def to_pixels(self, frame: Frame) -> tuple[int, int, int, int]:
        px = int(round(self.x * frame.width))
        py = int(round(self.y * frame.height))
        pw = max(1, int(round(self.w * frame.width)))
        ph = max(1, int(round(self.h * frame.height)))
        px = max(0, min(px, frame.width - 1))
        py = max(0, min(py, frame.height - 1))
        pw = min(pw, frame.width - px)
        ph = min(ph, frame.height - py)
        return px, py, pw, ph

    def crop(self, frame: Frame) -> Frame:
        return frame.crop(*self.to_pixels(frame))


def _grid(x0: float, y0: float, cell_w: float, cell_h: float,
          gap_x: float, gap_y: float, cols: int, count: int) -> list[ROI]:
    rois = []
    for i in range(count):
        col, row = i % cols, i // cols
        rois.append(ROI(x0 + col * (cell_w + gap_x),
                        y0 + row * (cell_h + gap_y), cell_w, cell_h))
    return rois


def default_layout() -> dict[str, ROI]:
    """16:9 默认 HUD 的初始 ROI（待实机校准）。"""
    layout: dict[str, ROI] = {
        # 底部 HUD
        "hero_portrait": ROI(0.405, 0.840, 0.050, 0.110),
        "gold": ROI(0.598, 0.938, 0.078, 0.034),
        # 场景锚点（面板标题/特征区，可放锚点模板 anchors/<scene>.bmp）
        "shop_anchor": ROI(0.700, 0.060, 0.280, 0.070),
        "souvenir_anchor": ROI(0.350, 0.180, 0.300, 0.070),
        "augment_anchor": ROI(0.350, 0.180, 0.300, 0.070),
        "combat_anchor": ROI(0.005, 0.790, 0.130, 0.200),  # 小地图区
        # 面板特征区（无锚点模板时的启发式判定）
        "shop_panel": ROI(0.690, 0.050, 0.300, 0.760),
        "souvenir_panel": ROI(0.220, 0.220, 0.560, 0.480),
        "augment_panel": ROI(0.220, 0.220, 0.560, 0.480),
    }
    # 装备栏：6 主槽（3x2）+ 3 背包槽
    main = _grid(0.572, 0.828, 0.036, 0.048, 0.003, 0.004, 3, 6)
    backpack = _grid(0.692, 0.828, 0.026, 0.034, 0.003, 0.004, 1, 3)
    for i, roi in enumerate(main + backpack):
        layout[f"inventory_{i}"] = roi
    # 商店货架：右侧面板 4 列 x 3 行（初始估算，待校准）
    for i, roi in enumerate(_grid(0.705, 0.170, 0.058, 0.085,
                                   0.008, 0.020, 4, 12)):
        layout[f"shop_{i}"] = roi
    # 纪念品/强化三选一卡片图标（画面正中横排三张）
    for i in range(3):
        layout[f"souvenir_{i}"] = ROI(0.285 + i * 0.175, 0.360, 0.070, 0.125)
        layout[f"augment_{i}"] = ROI(0.285 + i * 0.175, 0.360, 0.070, 0.125)
    return layout


def build_layout(overrides: dict | None = None) -> dict[str, ROI]:
    """默认布局 + config roi_overrides 覆盖（每项 [x, y, w, h]）。"""
    layout = default_layout()
    for name, value in (overrides or {}).items():
        try:
            x, y, w, h = (float(v) for v in value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"roi_overrides[{name!r}] 必须是 [x, y, w, h]") from exc
        if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
            raise ValueError(f"roi_overrides[{name!r}] 相对坐标越界: {value}")
        layout[name] = ROI(x, y, w, h)
    return layout


SHOP_SLOTS = [f"shop_{i}" for i in range(12)]
SOUVENIR_SLOTS = [f"souvenir_{i}" for i in range(3)]
AUGMENT_SLOTS = [f"augment_{i}" for i in range(3)]
INVENTORY_SLOTS = [f"inventory_{i}" for i in range(9)]
