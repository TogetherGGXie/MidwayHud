"""迷乱奇境准备阶段的升级点。按 7.42a 的行序、节点和消耗校准。

分支按游戏内从上到下排列，行内必须从左向右连续购买。
路线是本项目按英雄玩法设计的优先级，不代表胜率统计。
"""
from __future__ import annotations

# 同名的不同列可有不同数值。技能行的第六格需要 4 点。
_COSTS = (1, 1, 1, 3, 2, 2, 2, 6)
_ROWS = {
    "强化": ("属性 · 主属性 +3", "属性 · 主属性 +3", "全属性 +2", "初始强化 · 随机普通强化",
           "属性 · 主属性 +3", "初始强化升级 +1 级", "全属性 +3", "初始强化升级 +1 级"),
    "相关资源": ("活力 · 每级生命 +3", "能量 · 每级魔法 +3", "强效药剂 +5%", "额外生命 · 开局 +1 条",
              "强效药剂 +10%", "能量 · 每级魔法 +6", "活力 · 每级生命 +6", "额外最大生命数 · 上限和开局各 +1 条"),
    "进攻": ("攻击伤害 +4", "攻击速度 +5", "攻击伤害 +3", "攻击距离 +80（近战 +40）",
           "攻击速度 +10", "攻击伤害 +8", "强力攻击速度 +5%", "吸血 +8%"),
    "技能": ("施法距离 +40", "技能增强 +2%", "施法距离 +40", "冷却时间减少 5%",
           "技能增强 +2%", "作用范围 +50", "技能增强 +2%", "技能吸血 +8%"),
    "生存": ("魔法抗性 +2%", "迅捷 · 移速 +4", "战甲 · 护甲 +2", "闪避 +4%",
           "迅捷 · 移速 +4", "魔法抗性 +4%", "迅捷 · 移速 +4", "强力迅捷 · 移速 +5%"),
    "商店": ("初始金钱 +25", "刷新降价 5%", "初始金钱 +25", "额外限时优惠 +1",
           "免费刷新 +1", "初始金钱 +50", "免费刷新 +1", "额外商店栏位 +1"),
    "折扣": ("更大折扣 +1%", "强化降价 1%", "更大折扣 +1%", "生命降价 15%",
           "强化降价 2%", "更大折扣 +3%", "强化降价 2%", "更多折扣 · 50% 几率多一件折扣商品"),
    "运气": ("护身符 · 提升运气", "护身符 · 提升运气", "护身符 · 提升运气", "传奇强化 · 出现几率翻倍",
           "护身符 · 提升运气", "护身符 · 提升运气", "护身符 · 提升运气", "额外强化 · 多一件带强化的配件"),
}
TREE = {name: [{"label": label, "cost": 4 if name == "技能" and i == 5 else _COSTS[i]}
               for i, label in enumerate(labels)] for name, labels in _ROWS.items()}
TOTAL_COST = sum(node["cost"] for row in TREE.values() for node in row)
DEFAULT_POINTS = 20

# 每项是该分支要达到的列数。重复出现时，只继续点尚未点过的格子。
_PATHS = {
    "远程输出": "进攻4 强化4 进攻7 相关资源4 生存3 进攻8 强化6 运气4 商店4 技能4 强化8",
    "近战连击": "进攻3 强化3 生存3 进攻5 相关资源4 进攻8 强化6 生存6 运气4 技能4 强化8",
    "前排承伤": "生存3 相关资源4 强化4 生存6 技能4 相关资源8 强化6 生存8 运气4 强化8",
    "前排反击": "强化3 生存3 相关资源4 进攻3 强化6 技能4 进攻8 生存6 相关资源8 强化8",
    "技能清场": "技能4 强化4 技能6 相关资源4 生存3 技能8 强化6 运气4 商店4 强化8",
    "近身施法": "技能2 生存3 相关资源4 技能4 强化4 技能8 生存6 强化6 相关资源8 进攻3",
    "团队支援": "技能4 相关资源4 生存3 强化4 技能6 相关资源8 生存7 商店4 强化6 运气4",
    "混合输出": "进攻3 技能4 强化4 相关资源4 进攻5 生存3 技能6 进攻8 强化6 运气4 技能8",
    "机动冲阵": "生存3 相关资源4 生存7 技能4 生存8 强化4 相关资源8 进攻3 技能6",
}
_HEROES = {
    "legion_commander": ("前排反击", "决斗需要贴身站稳，先补属性和护甲，再转攻速和吸血。"),
    "sniper": ("远程输出", "先拉开普攻距离，再堆攻速，减少打首领时的走位损失。"),
    "muerta": ("远程输出", "优先射程和攻速，让大招期间能打出更多次攻击。"),
    "snapfire": ("混合输出", "先补普攻伤害，再缩短技能冷却，兼顾清场和持续输出。"),
    "troll_warlord": ("近战连击", "先拿攻击和属性，再补护甲与吸血，延长连续攻击时间。"),
    "mars": ("前排承伤", "贴身控场容易吃到集火，先补护甲和额外生命，再缩短控制间隔。"),
    "axe": ("前排承伤", "吼住多名敌人时先保命，优先护甲、额外生命和闪避。"),
    "gyrocopter": ("远程输出", "拉开攻击距离，靠攻击力与攻速强化多目标普攻。"),
    "lina": ("技能清场", "先拿施法距离和冷却缩减，再扩展技能范围，方便远程清波。"),
    "windrunner": ("远程输出", "优先攻击距离和伤害，减少追击首领时的输出空档。"),
    "marci": ("前排反击", "近身爆发需要承受反击，先补属性与护甲，再提普攻伤害。"),
    "hoodwink": ("混合输出", "普攻伤害配合弹射，施法距离和冷却让控制更灵活。"),
    "arc_warden": ("远程输出", "保持安全射程，先补普攻和攻速，再拿额外生命。"),
    "kez": ("近战连击", "先补攻击和属性，切入后靠护甲与吸血保持连击。"),
    "kunkka": ("混合输出", "先补攻击提高溅射收益，再缩短控场技能的冷却。"),
    "dawnbreaker": ("前排反击", "属性与生存保证近身连招，随后补攻击与技能周转。"),
    "largo": ("团队支援", "先提高施法覆盖和技能周转，再补魔法与生存维持支援。"),
    "ursa": ("近战连击", "贴身快速叠加伤害，先取攻速，站稳后再追吸血。"),
    "venomancer": ("技能清场", "先补施法距离和冷却，随后扩大持续伤害的覆盖范围。"),
    "mirana": ("远程输出", "先提高射程与攻速，技能间隙持续用普攻输出。"),
    "shredder": ("近身施法", "贴身施法需要防御，补完护甲再追冷却和技能吸血。"),
    "dazzle": ("团队支援", "拉长救人距离、缩短治疗间隔，随后补额外生命。"),
    "void_spirit": ("近身施法", "兼顾切入后的生存和技能循环，后续追范围与技能吸血。"),
    "keeper_of_the_light": ("团队支援", "先补施法距离和冷却，保证远程清波与队友支援。"),
    "oracle": ("团队支援", "先确保能远距离救人，再补额外生命和防御，避免先倒。"),
    "dark_seer": ("近身施法", "先补技能与护甲，再扩大控场范围，保证前排持续输出。"),
    "spirit_breaker": ("机动冲阵", "优先移速、护甲与额外生命，适合频繁冲阵和转场。"),
    "crystal_maiden": ("团队支援", "先取施法距离和冷却，补额外生命后再追范围。"),
    "bex": ("团队支援", "优先技能周转和生存，兼顾清波与持续支援。"),
    "invoker": ("技能清场", "先缩短技能冷却，再扩展作用范围，方便连续施法清波。"),
    "techies": ("技能清场", "先拿施法距离和冷却，再补范围与技能增强打群怪。"),
}


def talent_plan(hero: dict | None, points: int = DEFAULT_POINTS,
                build: str = "auto") -> dict | None:
    if not hero:
        return None
    profile = _HEROES.get(hero["id"].removeprefix("npc_dota_hero_"))
    if not profile:
        return None
    style, reason = profile
    if build == "physical":
        melee = hero["id"].removeprefix("npc_dota_hero_") in {
            "legion_commander", "troll_warlord", "mars", "axe", "marci", "kez",
            "kunkka", "dawnbreaker", "largo", "ursa", "shredder", "void_spirit",
            "dark_seer", "spirit_breaker"}
        style = "近战连击" if melee else "远程输出"
        reason = "物理流先补攻击与攻速，再补生存和吸血，保证持续普攻。"
    elif build == "magic":
        style = "技能清场"
        reason = "法系流先补施法距离和冷却，再提高技能伤害与覆盖范围。"
    points = max(0, min(points, TOTAL_COST))
    counts = dict.fromkeys(TREE, 0)
    spent, steps = 0, []
    plan = dict(style=style, reason=reason, points=points, counts=counts, steps=steps)
    # 固定优先级，点数增加时无需洗掉之前已点的节点。
    goals = _PATHS[style].split() + [name + "8" for name in
                                     ("强化", "运气", "商店", "相关资源", "生存", "技能", "进攻", "折扣")]
    for goal in goals:
        name, end = goal[:-1], int(goal[-1])
        start = counts[name]
        for column in range(start, end):
            node = TREE[name][column]
            if spent + node["cost"] > points:
                return dict(plan, spent=spent, next_node=dict(
                    row=name, column=column + 1, need=spent + node["cost"] - points, **node))
            spent += node["cost"]
            counts[name] += 1
            if column == start:
                steps.append(dict(row=name, first=start + 1))
            steps[-1].update(last=column + 1, spent=spent, label=node["label"])
    return dict(plan, spent=spent, next_node=None)
