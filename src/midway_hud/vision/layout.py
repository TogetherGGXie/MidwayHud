"""按 3840×2160 实机画面标定的 16:9 布局，可通过 roi_overrides 覆盖。"""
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


def _hud(x: int, y: int, w: int, h: int) -> ROI:
    """在基准分辨率定义区域，避免逐列累积舍入误差。"""
    return ROI(x / 3840, y / 2160, w / 3840, h / 2160)


def default_layout() -> dict[str, ROI]:
    """队伍栏首个头像，底部 6 个主槽和 3 个背包槽，右下角金币栏。"""
    layout: dict[str, ROI] = {
        "hero_portrait": _hud(323, 11, 198, 126),
        # 紧凑队伍栏。底部技能和等级随装备栏反向移动。
        "compact_ability": _hud(1583, 1891, 106, 106),
        "compact_ability_wide": _hud(1491, 1891, 100, 100),
        # 单个已持有纪念品的居中位置。每新增一件，整排左移半格。
        "owned_souvenir_center": _hud(3096, 2024, 88, 88),
        "stage_round": _hud(1955, 10, 22, 29),
        "stage_chapter": _hud(1926, 10, 22, 29),
        "next_chapter": _hud(1976, 141, 16, 27),
        "next_round": _hud(1999, 141, 16, 27),
        "chapter": _hud(1861, 10, 27, 29),
        "difficulty": _hud(42, 126, 27, 36),
        "hero_level": _hud(1086, 2093, 48, 38),
        "life_shields": _hud(374, 119, 96, 26),
        "gold": _hud(3490, 2060, 305, 70),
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
    for i in range(4):
        layout[f"compact_hero_{i}"] = _hud(322 + i * 150, 14, 148, 88)
        layout[f"compact_lives_{i}"] = _hud(344 + i * 150, 90, 96, 26)
    for i, x in enumerate((935, 1539, 2144)):
        layout[f"compact_shop_{i}"] = _hud(x, 368, 154, 112)
        layout[f"shop_pin_{i}"] = _hud(x + 71, 295, 10, 46)
        layout[f"component_column_{i}"] = _hud(765 + 604 * i, 570, 125, 1080)
    # 图标内框，不含相邻槽的边缘与按键标记。
    for i in range(9):
        row, col = divmod(i, 3)
        y, height = (2081, 62) if row == 2 else (1887 + row * 96, 89)
        layout[f"inventory_{i}"] = _hud(2244 + col * 132, y, 121, height)
        if row == 2:
            # 图标上下被裁掉，按原比例取中心，与物品模板的中心区域对齐。
            layout[f"backpack_{i}"] = _hud(2251 + col * 132, 2074, 104, 76)
    # 奖励事件的三张水平卡，与旧版下方两张大卡共存。
    for i, cx in enumerate((1609, 2241, 2870)):
        layout[f"reward_{i}"] = _hud(cx - 52, 662, 104, 104)
        layout[f"reward_panel_{i}"] = _hud(cx - 245, 1050, 490, 300)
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
