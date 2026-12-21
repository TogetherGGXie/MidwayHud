"""ROI 布局：相对坐标 profile（16:9 基准）。

数值于 2026-12-21 按用户 4K 无边框（150% 缩放）实机样本校准；
inventory/gold 样本不可见，仍为未校准估算。校准方法见 README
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
    """实机校准布局（2026-12-21，4K 无边框 150% 缩放样本，相对坐标）。

    实测要点：本模式无底部 HUD（无小地图/装备栏/金币常驻区）；
    队伍头像在顶部，第一格为自己英雄。商店为右侧大面板，3 列
    目标装备 + 每列组件行；选纪念品/选强化为底部绿卡面板，
    样本均为 2 张卡（第 3 槽为兼容保留位，位置未实测）。
    inventory/gold 样本中不可见，ROI 为旧估算、**未校准**，
    识别结果不可信，勿据此推荐。
    """
    layout: dict[str, ROI] = {
        # 顶部队伍头像第一格（自己英雄），实测
        "hero_portrait": ROI(0.125, 0.008, 0.082, 0.082),
        # 未校准（样本不可见）：金币/装备栏旧估算保留
        "gold": ROI(0.598, 0.938, 0.078, 0.034),
        # 场景锚点区（可选锚点模板 anchors/<scene>.png）
        "shop_anchor": ROI(0.215, 0.115, 0.785, 0.885),
        "souvenir_anchor": ROI(0.510, 0.415, 0.480, 0.585),
        "augment_anchor": ROI(0.685, 0.520, 0.315, 0.450),
        "combat_anchor": ROI(0.660, 0.000, 0.200, 0.120),  # 顶部关卡计时区
        # 面板特征区（颜色启发式判定，见 recognize.py）
        "shop_panel": ROI(0.270, 0.150, 0.720, 0.800),
        "souvenir_panel": ROI(0.500, 0.400, 0.500, 0.600),
        "augment_panel": ROI(0.500, 0.400, 0.500, 0.600),
    }
    # 装备栏（未校准，样本不可见）：6 主槽 + 3 背包槽旧估算
    main = _grid(0.572, 0.828, 0.036, 0.048, 0.003, 0.004, 3, 6)
    backpack = _grid(0.692, 0.828, 0.026, 0.034, 0.003, 0.004, 1, 3)
    for i, roi in enumerate(main + backpack):
        layout[f"inventory_{i}"] = roi
    # 商店：shop_0..2 为 3 列目标装备大图标（实测）
    for i, x in enumerate((0.364, 0.601, 0.835)):
        layout[f"shop_{i}"] = ROI(x, 0.253, 0.062, 0.085)
    # shop_3..14 为组件行图标：3 列 x 4 行，行距约 0.101
    # （展开行会下推后续行，样本中攻击之爪行 y=0.738 而非 0.709，
    # 故组件槽位为近似定位，模板匹配容错靠中心裁剪）
    idx = 3
    for row in range(4):
        for x in (0.298, 0.534, 0.770):
            layout[f"shop_{idx}"] = ROI(x, 0.406 + row * 0.101, 0.050, 0.066)
            idx += 1
    # 选纪念品：2 张绿卡圆形徽章图标（实测）+ 第 3 槽兼容保留（未实测）
    layout["souvenir_0"] = ROI(0.599, 0.442, 0.058, 0.103)
    layout["souvenir_1"] = ROI(0.845, 0.438, 0.060, 0.106)
    layout["souvenir_2"] = ROI(0.270, 0.442, 0.058, 0.103)
    # 选强化：绿卡面板更靠右，橙色齿轮图标（实测；样本第二卡被右缘截断）
    layout["augment_0"] = ROI(0.746, 0.507, 0.058, 0.095)
    layout["augment_1"] = ROI(0.945, 0.504, 0.050, 0.092)
    layout["augment_2"] = ROI(0.550, 0.507, 0.058, 0.095)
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


SHOP_SLOTS = [f"shop_{i}" for i in range(15)]  # 3 目标 + 3列x4行组件
SOUVENIR_SLOTS = [f"souvenir_{i}" for i in range(3)]
AUGMENT_SLOTS = [f"augment_{i}" for i in range(3)]
INVENTORY_SLOTS = [f"inventory_{i}" for i in range(9)]
