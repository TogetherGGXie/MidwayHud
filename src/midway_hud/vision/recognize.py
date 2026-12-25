"""识别管线：frame -> Observation，以及多帧投票时序滤波。

场景互斥判定顺序：锚点模板（若有）+ 内容匹配计数 + 面板特征
启发式综合打分，取最高分；都不达标标 unknown，不猜。底部 HUD
（英雄/装备栏/金币）在多数场景常驻，始终识别。

性能门控（提取后模板池 items~415/augments~854，全槽匹配
4K 约 722ms/帧）：先算廉价面板颜色特征与锚点分，再决定
匹配哪些槽，阈值与打分不变——
- 强化：无绿卡选择面板且强化锚点分 <0.5 时，强化内容对
  场景分与候选都无贡献（打分公式要求 choice），整类跳过，
  结果与全量匹配逐项一致；
- 纪念品：无绿卡/锚点时顺序探针 3 槽，命中数已不可能
  达到内容判定门槛 2 才停，结果与全量匹配一致；
- 商店：紧凑布局先核对图钉和目标，再按边框找散件。原布局
  先探测两列，结合面板、锚点和上一帧决定是否匹配完整货架。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace

from .frame import Frame
from .gold import read_gold, read_status_number
from .layout import (AUGMENT_SLOTS, INVENTORY_SLOTS, SHOP_SLOTS,
                     SOUVENIR_SLOTS, ROI, build_layout)
from .templates import MatchResult, TemplateLibrary, is_blank

SCENES = ("combat", "shop", "souvenir", "augment", "unknown")
GOLD_CELLS = 6  # 兼容手工提供的六等分数字模板
# 商店面板 darkpurple 占比：商店样本 0.73、其余样本 <=0.52，
# 场景打分门槛 0.60。高于 0.52 即进入模糊带，全量匹配商店
# 槽保内容判定；低于等于 0.52 只探针目标槽（见模块 docstring）。
SHOP_PANEL_AMBIGUOUS = 0.52
ANCHOR_WIN = 0.5  # 锚点分达到场景胜出最低分才需该场景候选


@dataclass
class Observation:
    scene: str = "unknown"
    scene_confidence: float = 0.0
    shop_items: list = field(default_factory=list)        # list[str|None]
    souvenir_candidates: list = field(default_factory=list)
    augment_candidates: list = field(default_factory=list)
    empty_inventory: set[int] = field(default_factory=set)
    inventory: list = field(default_factory=list)         # list[str|None] x9
    # None 表示整栏不可见，列表内 None 表示有边框但图标被遮挡。
    owned_souvenirs: list[str | None] | None = None
    gold: int | None = None
    lives: int | None = None
    difficulty: int | None = None
    chapter: int | None = None
    round_no: int | None = None
    hero_level: int | None = None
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
            "owned_souvenirs": self.owned_souvenirs,
            "gold": self.gold,
            "hero": self.hero,
            "lives": self.lives,
            "difficulty": self.difficulty,
            "chapter": self.chapter,
            "round_no": self.round_no,
            "hero_level": self.hero_level,
            "confidences": {k: round(v, 3) for k, v in self.confidences.items()},
            "unknowns": self.unknowns,
            "at": self.at,
        }


class Recognizer:
    def __init__(self, library: TemplateLibrary,
                 layout: dict[str, ROI] | None = None, pack=None):
        self.pack = pack
        self._shop_probe = 0
        self._last_shop = False
        self.library = library
        self.layout = layout or build_layout()
        defaults = build_layout()
        self._auto_inventory = all(self.layout[k] == defaults[k] for k in INVENTORY_SLOTS)
        self._auto_hero = self.layout["hero_portrait"] == defaults["hero_portrait"]
        self._auto_shop = all(self.layout[k] == defaults[k] for k in SHOP_SLOTS)
        self._auto_level = self.layout.get("hero_level") == defaults["hero_level"]
        self._auto_lives = self.layout.get("life_shields") == defaults["life_shields"]

    def _inventory_offset(self, frame: Frame) -> int:
        """技能栏宽度随英雄改变。用装备面板上沿的亮线和内侧暗线找左边界。"""
        if not self._auto_inventory:
            return 0
        sx, sy = frame.width / 3840, frame.height / 2160
        if min(sx, sy) < 0.25:
            return 0
        origin = round(2233 * sx)
        start, end = origin - round(200 * sx), origin + round(200 * sx)
        # 内侧暗线独立取整，避免 1440p 时与亮线相距 2 像素却采到第 3 行。
        inner_y = round(1874 * sy)
        contrast = 19 if sy < .45 else 45
        top = round(1870 * sy)
        for y in (top, top - 1, top + 1):
            def edge(x):
                r, g, b = frame.get(x, y)
                return (r > 64 and (sy < .45 or (r >= g - 6 and g > b)) and
                        g - frame.get(x, inner_y)[1] > contrast)

            for x in range(start, end):
                r, g, b = frame.get(x, y)
                if not (r > 65 and g > b and r - frame.get(x - 1, y)[0] > 28):
                    continue
                # 只有连续跨越三列的边框才有效，避免锁到其他按钮。
                if sum(edge(x + round(d * sx)) for d in range(15, 400, 15)) >= 22:
                    return x - origin
        return 0

    def _hero(self, frame: Frame, offset: int) -> tuple[MatchResult, int | None]:
        """原布局优先。紧凑队伍栏按首个技能交叉核对选中英雄和盾牌位置。"""
        lib = self.library
        portrait = lib.match("heroes", self.layout["hero_portrait"].crop(frame))
        if portrait.known or not self._auto_hero or not lib.templates.get("heroes"):
            return portrait, None
        first = lib.match("heroes", self.layout["compact_hero_0"].crop(frame))
        if not first.known:
            return portrait, None
        if lib.templates.get("hero_abilities"):
            key = "compact_ability_wide" if offset > 0 else "compact_ability"
            ability = lib.match("hero_abilities", self.layout[key].crop(frame))
            if ability.known and ability.name != first.name:
                for i in range(1, 4):
                    team = lib.match("heroes", self.layout[f"compact_hero_{i}"].crop(frame))
                    if team.name == ability.name:
                        return team, i
                # 技能与队伍栏冲突，不能用首位英雄更新队友的装备。
                return portrait, None
        return first, 0

    def _read_lives(self, frame: Frame, slot: int | None = None) -> int | None:
        """盾牌随最大生命数居中，金边定位后按红色/暗色区分剩余生命。"""
        roi = self.layout.get(f"compact_lives_{slot}" if slot is not None
                              and self._auto_lives else "life_shields")
        if not roi:
            return None
        panel = roi.crop(frame)
        if panel.width < 30 or panel.height < 8:
            return None
        step = panel.width / 3
        for count in (3, 2, 1):
            lives = 0
            for i in range(count):
                center = panel.width / 2 + (i - (count - 1) / 2) * step
                rim = [panel.get(int(center), y) for y in range(max(1, panel.height // 4))]
                if not any(r > 125 and r > g > b and g > 90 for r, g, b in rim):
                    break
                pixels = [panel.get(round(center + dx * step), round(y * panel.height))
                          for dx in (-.15, 0, .15) for y in (.55, .65, .75)]
                red = sum(r > 105 and r > 2 * g and g >= b for r, g, b in pixels)
                dark = sum(18 < r < 75 and r > g >= b for r, g, b in pixels)
                if red >= 7 and i == lives:
                    lives += 1
                elif dark < 7:
                    break
            else:
                # 少一排盾时左右不能仍有盾面，防遮挡使三盾误降为一盾。
                if count < 3:
                    for side in (-1, 1):
                        x = round(panel.width / 2 + side * (count * .5 + .37) * step)
                        if 0 <= x < panel.width:
                            r, g, b = panel.get(x, round(.73 * panel.height))
                            if r > 30 and r > g * 1.5 and g >= b:
                                return None
                return lives
        return None

    def _read_owned_souvenirs(self, frame: Frame, obs: Observation) -> None:
        """只在独立持有栏查找圆框。奇数排居中，偶数排偏半格。"""
        roi = self.layout.get("owned_souvenir_center")
        if not roi or not self.library.templates.get("souvenirs"):
            return
        w, h = roi.w * frame.width, roi.h * frame.height
        if min(w, h) < 20:
            return
        cx = (roi.x + roi.w / 2) * frame.width
        cy = (roi.y + roi.h / 2) * frame.height

        def rim(x, cy):
            # 顶部铜边、内圈上下两条黑边。三点取样适应抗锯齿和像素舍入。
            if not (w / 2 <= x < frame.width - w / 2
                    and h * .65 <= cy < frame.height - h * .65):
                return False
            hits = 0
            for dx in (-.07, 0, .07):
                px = round(x + dx * w)
                r, g, b = frame.get(px, round(cy - .58 * h))
                if r < 46 or r < b + 4 or g < b - 3:
                    continue
                if all(min(frame.get(px, round(cy + dy * h) + d)[1]
                           for d in (-1, 0, 1)) < 25 for dy in (-.53, .52)):
                    hits += 1
            return hits >= 2

        def has_heading(y):
            # 标题右侧的灰色 i 图标与最上排同步移动，辨别空栏和遮挡。
            x, y = round(cx + w * 54 / 88), round(y - h * 94 / 88)
            if not (w * .2 < x < frame.width - w * .2 and 0 <= y < frame.height):
                return False
            sides = [frame.get(round(x + dx * w), y) for dx in (-.12, .12)]
            return (all(105 < min(rgb) and max(rgb) < 170 and max(rgb) - min(rgb) < 12
                        for rgb in sides) and frame.get(x, y)[1] < 90)

        # 每行四件。第五件出现后，原来的四件上移，新行从左边开始。
        centers = [cx + i * w / 2 for i in (-3, -1, 1, 3)]
        step = h * 144 / 88
        rows = 1
        for extra in range(1, 4):
            if sum(rim(x, cy - extra * step) for x in centers) < 3:
                break
            rows += 1
        if rows > 1:
            last = [i for i, x in enumerate(centers) if rim(x, cy)]
            if not last or not has_heading(cy - (rows - 1) * step):
                return
            positions = [(x, cy - row * step) for row in reversed(range(rows))
                         for x in (centers if row else centers[:max(last) + 1])]
        else:
            visible = {i for i in range(-3, 4) if rim(cx + i * w / 2, cy)}
            if not visible:
                # 完全被纯色弹窗挡住时不能提交空栏。
                content = frame.crop(round(cx - w * .5), round(cy - h * .5),
                                     round(w), round(h))
                if (has_heading(cy) and obs.hero and obs.gold is not None
                        and content.stats()[1] > 2):
                    obs.owned_souvenirs = []
                return
            span = max(map(abs, visible))
            if -span not in visible or span not in visible:
                return
            positions = [(cx + i * w / 2, cy) for i in range(-span, span + 1, 2)]

        names = []
        for x, y in positions:
            key = f"owned_souvenir_{len(names)}"
            result = None
            if rim(x, y):
                icon = frame.crop(round(x - w / 2), round(y - h / 2), round(w), round(h))
                result = self.library.match("souvenirs", icon)
                if not result.known and result.confidence > .55:
                    inner = self.library.match("souvenirs", icon.crop(
                        1, 1, icon.width - 2, icon.height - 2))
                    if inner.known and inner.confidence > result.confidence:
                        result = inner
                obs.confidences[key] = result.confidence
            names.append(result.name if result else None)
            if not names[-1]:
                obs.unknowns.append(f"owned:{key}")
        obs.owned_souvenirs = names

    def _match_one(self, frame: Frame, slot: str, category: str,
                   obs: Observation, label: str, icon: Frame | None = None) -> MatchResult:
        result = self.library.match(category, icon or self.layout[slot].crop(frame))
        # 两种魔晶共用图标，肉山掉落的消耗品不会在商店出售。
        if label == "shop" and (result.name == "item_aghanims_shard_roshan" or
                set(result.tied) == {"item_aghanims_shard", "item_aghanims_shard_roshan"}):
            items = self.library.templates["items"]
            if ("item_aghanims_shard" in items and items["item_aghanims_shard"] ==
                    items.get("item_aghanims_shard_roshan")):
                result = replace(result, name="item_aghanims_shard")
        if not result.known and result.tied and slot in SHOP_SLOTS[:3] and self.pack and obs.hero:
            hero = self.pack.hero(obs.hero) or {}
            allowed = set(hero.get("pool_items", ()))
            viable = [name for name in result.tied if name in allowed]
            if len(viable) == 1:
                result = replace(result, name=viable[0])
        obs.confidences[slot] = result.confidence
        if not result.known and not result.blank:
            obs.unknowns.append(f"{label}:{slot}")
        return result

    def _match_slots(self, frame: Frame, slots: list[str], category: str,
                     obs: Observation, label: str) -> list[MatchResult]:
        return [self._match_one(frame, slot, category, obs, label)
                for slot in slots]

    @staticmethod
    def _skipped(count: int) -> list[MatchResult]:
        """门控跳过的槽位占位：blank 使其不进候选/未知项，
        与「该槽为空」在下游处理一致；置信度不写入（未匹配）。"""
        return [MatchResult(None, 0.0, 0.0, blank=True)
                for _ in range(count)]

    def _compact_shop_visible(self, frame: Frame) -> bool:
        """两列以上同时有紫底金色或白色图钉，才探测紧凑商店。"""
        def has_pin(roi):
            x, y, w, h = roi.to_pixels(frame)
            if h < 6:
                return False
            top, pin, bottom = (frame.get(x + w // 2, y + h * k // 46)
                                for k in (5, 15, 40))
            return (pin[0] > 175 and pin[1] > 140 and pin[2] > 110 and
                    all(20 < g < r < b and g < 150 for r, g, b in (top, bottom)))

        return self._auto_shop and sum(has_pin(self.layout[f"shop_pin_{i}"])
                                       for i in range(3)) >= 2

    def _components(self, frame: Frame, column: int):
        """按图标黑边找散件，跳过已购的暗色行。展开属性会改变下一行的位置。"""
        x, y, w, h = self.layout[f"component_column_{column}"].to_pixels(frame)
        height = round(90 * h / 1080)
        if w < 30 or height < 20 or x < w // 16 or x + w + 3 >= frame.width:
            return
        xs = [x + round(w * k / 125) for k in (9, 35, 62, 86, 113)]

        # 缩小后两像素的黑边和邻近底色混合，允许半个底色像素。
        limit = 28 if w < 100 else 22

        def dark(px, py):
            return max(frame.get(px, py)) < limit

        def icon_width(top):
            # 实际宽度约为列宽的 92%–100%。确认右侧黑边贯穿图标，
            # 避免将展开说明的横线当作下一件商品的上沿。
            for width in range(w, round(w * .9), -1):
                right = x + width
                if (max(frame.get(right + 3, top + height // 2)) > 25 and
                        all(dark(right, top + dy) or dark(right - 1, top + dy)
                            for dy in (height // 16, height // 2, height * 15 // 16))):
                    return width
            return None

        end = y + h - height - 1
        while y < end:
            if (dark(xs[3], y) and max(frame.get(x - w // 16, y + height // 2)) > limit + 2
                    and (dark(x, y + height // 16) or dark(x - 1, y + height // 16))
                    and sum(dark(px, y + height) or dark(px, y + height + 1)
                            for px in xs) >= 4
                    and sum(dark(px, y) for px in xs) >= 3):
                width = icon_width(y)
                if width:
                    # 半分辨率下左边框和中心裁剪各向下取整半个像素。
                    left = x + 1 if w <= 64 else x
                    yield frame.crop(left, y, width, height + 2)
                    y += height
            y += 1

    def _compact_shop(self, frame: Frame, obs: Observation) -> bool:
        if not self._compact_shop_visible(frame):
            return False
        probe = Observation(hero=obs.hero)
        targets = [self._match_one(frame, f"shop_{i}", "items", probe, "shop",
                                   self.layout[f"compact_shop_{i}"].crop(frame))
                   for i in range(3)]
        if sum(t.known for t in targets) < 2:
            return False
        obs.confidences.update(probe.confidences)
        obs.unknowns.extend(probe.unknowns)
        obs.shop_items = [t.name for t in targets]
        for i in range(3):
            for row, icon in enumerate(self._components(frame, i)):
                if row >= 4:
                    break
                slot = f"shop_{3 + row * 3 + i}"
                part = self._match_one(frame, slot, "items", obs, "shop", icon)
                if part.known and part.name != targets[i].name:
                    obs.shop_items.append(part.name)
        obs.scene = "shop"
        obs.scene_confidence = obs.confidences["scene"] = 0.95
        self._last_shop = False  # 下一帧仍由图钉判断，无需强制扫描原布局
        self._shop_probe = 0
        return True

    def _match_shop(self, frame: Frame, obs: Observation,
                    full: bool) -> list[MatchResult]:
        """面板/锚点、上一帧商店、前两槽任一命中时全量匹配。
        其余帧每四帧复查整架，覆盖仅组件命中的情况。
        """
        self._shop_probe += 1
        full = full or self._last_shop or self._shop_probe >= 4
        results = []
        for slot in SHOP_SLOTS:
            result = self._match_one(frame, slot, "items", obs, "shop")
            results.append(result)
            full = full or result.known
            if len(results) == 2 and not full:
                break
        if full:
            self._shop_probe = 0
        obs.confidences["matched_shop"] = len(results)
        return results + self._skipped(len(SHOP_SLOTS) - len(results))

    def _match_souvenir(self, frame: Frame, obs: Observation,
                        full: bool) -> list[MatchResult]:
        """纪念品槽门控：full 时 3 槽全量；否则顺序探针，命中数
        已不可能达到内容判定门槛 2 才停（与全量结果一致）。"""
        if full:
            obs.confidences["matched_souvenir"] = len(SOUVENIR_SLOTS)
            return self._match_slots(frame, SOUVENIR_SLOTS, "souvenirs",
                                     obs, "souvenir")
        results = self._skipped(len(SOUVENIR_SLOTS))
        known = matched = 0
        for i, slot in enumerate(SOUVENIR_SLOTS):
            if known < 2 and known + (len(SOUVENIR_SLOTS) - i) < 2:
                break  # 剩余槽全命中也达不到门槛 2
            results[i] = self._match_one(frame, slot, "souvenirs",
                                         obs, "souvenir")
            matched += 1
            known += 1 if results[i].known else 0
        obs.confidences["matched_souvenir"] = matched
        return results

    def _match_augment(self, frame: Frame, obs: Observation,
                       needed: bool) -> list[MatchResult]:
        """强化槽门控：needed（绿卡面板或强化锚点可胜出）才匹配，
        否则整类跳过——无绿卡时强化内容不进任何场景分。"""
        if not needed:
            obs.confidences["matched_augment"] = 0
            return self._skipped(len(AUGMENT_SLOTS))
        obs.confidences["matched_augment"] = len(AUGMENT_SLOTS)
        return self._match_slots(frame, AUGMENT_SLOTS, "augments",
                                 obs, "augment")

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
        darkpurple = lambda r, g, b: (r < 70 and g < 60 and 15 < b < 90
                                      and b >= r and b > g and abs(r - g) < 25)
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
        offset = self._inventory_offset(frame)
        hero_result, team_slot = self._hero(frame, offset)
        obs.hero = hero_result.name
        if obs.hero:
            obs.lives = self._read_lives(frame, team_slot)
            for field_name in ("difficulty", "chapter", "hero_level"):
                if field_name in self.layout:
                    x, y, w, h = self.layout[field_name].to_pixels(frame)
                    if (field_name == "hero_level" and self._auto_level
                            and team_slot is not None and offset):
                        # 紧凑栏的基准等级圆圈对应装备栏左移 30 像素。
                        x -= offset + round(30 * frame.width / 3840)
                    value, score = read_status_number(frame.crop(x, y, w, h), field_name)
                    if field_name == "chapter":
                        if value is not None:
                            obs.round_no = 0  # 终章没有小关编号
                        elif "stage_chapter" in self.layout and "stage_round" in self.layout:
                            value, score = read_status_number(
                                self.layout["stage_chapter"].crop(frame), "chapter")
                            if value:
                                obs.round_no, obs.confidences["round_no"] = read_status_number(
                                    self.layout["stage_round"].crop(frame), "round_no")
                    setattr(obs, field_name, value)
                    obs.confidences[field_name] = score
        obs.confidences["hero_portrait"] = hero_result.confidence
        if not hero_result.known and not hero_result.blank:
            obs.unknowns.append("hero")
        for slot in INVENTORY_SLOTS:
            x, y, w, h = self.layout[slot].to_pixels(frame)
            icon = frame.crop(x + offset, y, w, h)
            result = lib.match("items", icon)
            # 空槽也有灰色纹理和阴影，低对比度时不能当成已有装备。
            if not result.blank and is_blank(icon, std_threshold=12):
                result = MatchResult(None, 0.0, 0.0, blank=True)
            if result.blank:
                # 只有主栏褐色底纹或背包暗色底纹才表示空槽。整屏变黑、弹窗
                # 等纯色遮挡均视为不可见，保留先前的稳定值。
                sample = icon.center_crop(.5)
                mean, std = sample.stats()
                low, high = (12, 38) if len(obs.inventory) >= 6 else (53, 103)
                if low <= mean <= high and .35 < std < 12:
                    obs.empty_inventory.add(len(obs.inventory))
            elif not result.known and not result.tied and result.confidence >= .48:
                result = lib.match_barred_item(icon) or result
            if (self._auto_inventory and len(obs.inventory) >= 6 and not result.known
                    and not result.blank and not result.tied and lib.templates.get("backpack")):
                bag = self.layout[f"backpack_{len(obs.inventory)}"]
                x, y, w, h = bag.to_pixels(frame)
                alt = lib.match("backpack", frame.crop(x + offset, y, w, h))
                if alt.confidence > result.confidence:
                    result = alt
            obs.inventory.append(result.name)
            obs.confidences[slot] = result.confidence
            if not result.known and not result.blank:
                obs.unknowns.append(f"inventory:{slot}")
        obs.gold = self._recognize_gold(frame, obs)
        self._read_owned_souvenirs(frame, obs)
        if self._compact_shop(frame, obs):
            return obs

        # 三张奖励卡可能覆盖在深色背景上，单看整屏颜色会被误判为商店。
        if all(f"reward_panel_{i}" in self.layout and f"reward_{i}" in self.layout
               and self._color_frac(frame, self.layout[f"reward_panel_{i}"],
                                lambda r, g, b: g > r + 15 and g >= b and 25 < g < 105)
               > 0.65 for i in range(3)):
            rewards = [lib.match("souvenirs", self.layout[f"reward_{i}"].crop(frame))
                       for i in range(3)]
            if sum(result.known for result in rewards) >= 2:
                obs.scene = "souvenir"
                obs.scene_confidence = obs.confidences["scene"] = 0.9
                obs.souvenir_candidates = [result.name for result in rewards]
                # 开局免费三选一时持有栏尚未绘制。核对“接下来 1-1”，
                # 其他弹窗下看不见的持有栏仍按未知处理。
                if (obs.owned_souvenirs is None and obs.hero_level == 1
                        and obs.gold is not None and all(obs.souvenir_candidates)
                        and all(read_status_number(self.layout[key].crop(frame), "chapter")[0] == 1
                                for key in ("next_chapter", "next_round"))):
                    obs.owned_souvenirs = []
                for i, result in enumerate(rewards):
                    obs.confidences[f"souvenir_{i}"] = result.confidence
                    if not result.known:
                        obs.unknowns.append(f"souvenir:souvenir_{i}")
                self._last_shop = False
                return obs

        # 先算廉价面板特征与锚点分，再门控内容匹配（见模块
        # docstring）；锚点无模板时 _anchor_score 直接返回 0。
        feat = self._scene_features(frame)
        obs.confidences["feat_green"] = feat["green"]
        obs.confidences["feat_shop_panel"] = feat["shop_panel"]
        obs.confidences["feat_augment_orange"] = feat["augment_orange"]
        # 绿卡选择面板：橙色齿轮图标 -> 强化；否则纪念品徽章
        choice = feat["green"] > 0.25
        anchors = {scene: self._anchor_score(frame, scene)
                   for scene in ("shop", "souvenir", "augment", "combat")}

        # 内容匹配（场景判定依据 + 场景内才采纳），按面板/锚点门控
        shop_results = self._match_shop(
            frame, obs,
            full=(feat["shop_panel"] > SHOP_PANEL_AMBIGUOUS
                  or anchors["shop"] >= ANCHOR_WIN))
        souvenir_results = self._match_souvenir(
            frame, obs,
            full=(choice or anchors["souvenir"] >= ANCHOR_WIN))
        augment_results = self._match_augment(
            frame, obs,
            needed=(choice or anchors["augment"] >= ANCHOR_WIN))
        shop_known = sum(1 for r in shop_results if r.known)
        souvenir_known = sum(1 for r in souvenir_results if r.known)
        augment_known = sum(1 for r in augment_results if r.known)
        is_augment = choice and (feat["augment_orange"] > 0.02
                                 or augment_known >= 1)

        # 选英雄和转场也有紫色背景，单凭背景不能判定此时商店已打开。
        shop_panel = feat["shop_panel"] > 0.60 and (
            hero_result.known or obs.gold is not None or shop_known > 0)
        scores = {
            "shop": max(anchors["shop"],
                        min(1.0, shop_known / 3) if shop_known >= 2 else 0.0,
                        0.85 if shop_panel and not choice
                        else 0.0),
            "souvenir": max(anchors["souvenir"],
                            0.9 if souvenir_known >= 2 else 0.0,
                            0.85 if choice and not is_augment else 0.0),
            "augment": max(anchors["augment"],
                           0.9 if augment_known >= 1 and choice else 0.0,
                           0.85 if is_augment else 0.0),
            "combat": max(anchors["combat"],
                          0.6 if hero_result.known and not choice
                          and not shop_panel else 0.0),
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

        self._last_shop = obs.scene == "shop"
        if self._last_shop:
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
        return obs

    def _recognize_gold(self, frame: Frame, obs: Observation) -> int | None:
        gold, score = read_gold(self.layout["gold"].crop(frame))
        obs.confidences["gold"] = score
        if gold is not None:
            return gold
        if not self.library.templates.get("digits"):
            obs.unknowns.append("gold")
            return None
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
        if not digits or not all(d in "0123456789" and len(d) == 1 for d in digits):
            obs.unknowns.append("gold")
            return None
        return int("".join(digits))


class ObservationFilter:
    """多帧投票：同一字段连续 required 帧一致才提交。

    防动画/悬停遮挡的单帧误认污染状态。提交后字段保持，
    直到新值同样连续 required 帧出现。
    """

    STATUS = ("lives", "difficulty", "chapter", "hero_level", "round_no")
    FIELDS = ("scene", "hero", "gold", *STATUS, "inventory", "owned_souvenirs",
              "shop_items", "souvenir_candidates", "augment_candidates")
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

    def _vote_slots(self, name, slots, empty, patch):
        """逐格投票。未知不等于空槽，不能阻塞其它槽位的更新。"""
        previous = self.committed.get(name, ())
        current = list(previous)
        if slots is None:
            for key in list(self._pending):
                if key.startswith(name + ":"):
                    self._pending.pop(key)
            return
        size = len(slots)
        size_key = name + ":size"
        last_size, count = self._pending.get(size_key, (None, 0))
        if last_size != size:
            for i in range(last_size or 0):
                self._pending.pop(f"{name}:{i}", None)
            count = 0
        self._pending[size_key] = (size, count + 1)
        current.extend([None] * (size - len(current)))
        for i, value in enumerate(slots):
            key = f"{name}:{i}"
            if value is None and i not in empty:
                self._pending.pop(key, None)
                continue
            old, votes = self._pending.get(key, (None, 0))
            votes = votes + 1 if old == value else 1
            self._pending[key] = (value, votes)
            if votes >= self.required:
                current[i] = value
        if count + 1 < (self.required * 2 if size == 0 else self.required):
            return
        if size < len(previous) and None in slots:
            return  # 缩短的纪念品栏有遮挡，暂不丢弃末尾项
        current = current[:size]
        if tuple(current) != previous:
            self.committed[name] = tuple(current)
            patch[name] = current

    def apply(self, obs: Observation) -> dict:
        """喂一帧观察，返回本次新提交的字段补丁（可能为空）。"""
        values = {
            "scene": obs.scene,
            "hero": obs.hero,
            "gold": obs.gold,
            **{name: getattr(obs, name) for name in self.STATUS},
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
            # 连续高置信度的小额进账无需等金币停止变化。
            if name == "gold":
                score = obs.confidences.get("gold", 0)
                if (pending_value is not None and 0 < value - pending_value <= 100
                        and min(score, self._pending.get("gold_score", (0,))[0]) >= .90):
                    need = 1
                self._pending["gold_score"] = (score, 1)
            if name == "scene" and value == "unknown":
                if not self.committed.get("scene"):
                    continue
                need = max(3, self.required)
            if count >= need and self.committed.get(name) != value:
                if name == "hero" and self.committed.get("hero"):
                    # 换英雄时清空未能重新确认的读数。
                    for field_name in ("inventory", "owned_souvenirs", "gold", *self.STATUS):
                        self.committed.pop(field_name, None)
                        patch[field_name] = [] if field_name in ("inventory", "owned_souvenirs") else None
                self.committed[name] = value
                patch[name] = list(value) if isinstance(value, tuple) else value
                if name == "scene":
                    self._clear_stale_scene_fields(value, patch)
        self._vote_slots("inventory", obs.inventory or None, obs.empty_inventory, patch)
        self._vote_slots("owned_souvenirs", obs.owned_souvenirs, (), patch)
        return patch
