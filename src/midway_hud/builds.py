"""流派攻略。装备从本机英雄池中挑选，战报只提供强化名称，不修改原战报。"""
from __future__ import annotations

STYLE_NAMES = {"physical": "物理普攻", "magic": "法系技能"}
_GEAR = {
    "physical": ("艾莫克之鞋 雷神之锤 代达罗斯之殇 蝴蝶 撒旦之邪力 怪蛇之息 "
                 "狂战斧 银月之晶 强袭胸甲 飓风长戟 弩炮 骑士剑 散夜对剑 金箍棒 "
                 "鱼叉 迅疾闪光 守卫之眼 黑皇杖 极"),
    "magic": ("玲珑心 阿哈利姆神杖 法术棱镜 永恒遗物 血精石 苍洋魔杖 "
              "虚灵之刃 希瓦的守护 风之杖 黑皇杖 秘奥闪光 极"),
}
# 每位英雄两个方向的首选技能，左为普攻，右为施法。部分技能兼顾两种打法。
_SKILLS = {
    "mirana": ("太阳金辉 跳跃", "群星风暴 月神之箭"),
    "sniper": ("瞄准 爆头", "暗杀 榴霰弹"),
    "lina": ("炽魂 慢热", "龙破斩 光击阵 神灭斩"),
    "windrunner": ("集中火力 风行", "强力击 束缚击"),
    "gyrocopter": ("高射火炮 加力燃烧器", "火箭弹幕 召唤飞弹 追踪导弹"),
    "snapfire": ("霹雳铁手", "蜥蜴绝吻 电光石火 龙炎饼干"),
    "muerta": ("神枪在手 越界", "唤魂 弹无虚发"),
    "hoodwink": ("爆栗出击 密林奔走", "一箭穿心 野地奇袭"),
    "arc_warden": ("磁场 风暴双雄", "闪光幽魂 乱流"),
    "invoker": ("灵动迅捷 急速冷却", "混沌陨石 阳炎冲击 电磁脉冲"),
    "kunkka": ("潮汐使者", "幽灵船 洪流"),
    "legion_commander": ("勇气之霎 强攻", "压倒性优势 格斗士集结！"),
    "troll_warlord": ("热血战魂 战斗专注", "旋风飞斧"),
    "mars": ("神之谴戒", "热血竞技场 战神迅矛"),
    "axe": ("一人之军 狂战士之吼", "反击螺旋 淘汰之刃 战斗饥渴"),
    "marci": ("怒拳破 护卫术", "回身踢 过肩摔"),
    "kez": ("影武长刀 回音重斩", "天隼冲击 制敌爪钩"),
    "dawnbreaker": ("熠熠生辉 星破天惊", "天光现世 上界重锤"),
    "largo": ("疾步生风", "蛙力千钧 灵呱一闪"),
    "ursa": ("怒意狂击 超强力量", "震撼大地 激怒"),
    "venomancer": ("毒刺 蛇吻", "瘴气 恶性瘟疫 瘟疫守卫"),
    "shredder": ("活性护甲", "锯齿飞轮 死亡旋风 伐木锯链"),
    "dazzle": ("剧毒之触 编织", "暗影波 薄葬"),
    "void_spirit": ("太虚之径 共鸣脉冲", "异化 残阴"),
    "keeper_of_the_light": ("光明速度", "冲击波 灵魂形态 查克拉魔法"),
    "oracle": ("命运敕令", "气运之末 涤罪之焰 虚妄之诺"),
    "dark_seer": ("普通一拳 才思敏捷", "离子外壳 真空"),
    "spirit_breaker": ("巨力重击 威吓", "暗影冲刺 幽冥一击"),
    "crystal_maiden": ("冰川护体", "冰霜新星 极寒领域 冰封禁制"),
    "bex": ("彼端触须", "疯狂之渊 神嚎之沌 舒格斯尖啸"),
    "techies": ("活性电击", "粘性炸弹 感应地雷 爆破起飞！"),
}
_MIRANA = {
    "physical": {
        "souvenirs": "日耀箭袋 踏月鞍 陆行太刀 侧翼机枪 银夜战刃 斯莱瑞克之心",
        "wave": "等整波进入射程，开太阳金辉连续普攻，留一跳撤退。",
        "boss": "首领收招后开太阳金辉，侧跳避招后继续点射。",
    },
    "magic": {
        "souvenirs": "唤星者之视 月光箭羽 霜燃颅骨 基恩信标",
        "wave": "等怪聚在一起再放群星风暴，留跳跃拉开距离。",
        "boss": "清出箭道，瞄准首领停步的时机放月神之箭。",
    },
}


def skill_name(label):
    return label.partition("·")[0].partition("（")[0].partition("(")[0].strip()


def skill_rank(label, skills):
    skill = skill_name(label)
    return len(skills) - skills.index(skill) if skill in skills else 0


def affinity(build, tags, skills):
    """优先根据技能判定流派。冷却或机动等通用属性不单独决定流派。"""
    if any(skill_rank(skill, build["skills"]) for skill in skills):
        return 2
    if any(skill_rank(skill, build["other_skills"]) for skill in skills):
        return -1
    physical = bool({"物理", "暴击", "攻速", "敏捷"}.intersection(tags))
    magic = bool({"法系", "技能", "智力", "爆发"}.intersection(tags))
    if physical == magic:
        return 0
    return 1 if physical == (build["build"] == "physical") else -1


def skill_pair(hero):
    key = hero["id"].removeprefix("npc_dota_hero_")
    return [group.split() for group in _SKILLS.get(key, ("", ""))]


def build_route(state, hero, pack, style=None):
    style = style or state.effective_build
    if not hero or style not in STYLE_NAMES:
        return None
    key = hero["id"].removeprefix("npc_dota_hero_")
    pair = skill_pair(hero)
    skills, other = pair if style == "physical" else reversed(pair)
    special = _MIRANA[style] if key == "mirana" else {}
    pool = hero.get("pool_items")
    if pack and pool:
        allowed = {pack.item_name_zh(k) for k in pool}
    elif pack:
        allowed = set(pack.items)
    else:
        allowed = {n for r in hero["routes"] for n in r["items"]}
    items = [n for n in _GEAR[style].split() if n in allowed][:6]
    # 只引用与目标技能相符的强化，不把混合战报的其它技能带回推荐。
    boosts = dict.fromkeys(a for r in hero["routes"] for a in r.get("augments", [])
                           if skill_rank(a, skills))

    def rank(label):
        primary = any(word in label for word in (
            ("攻击速度", "攻击伤害", "攻击次数", "额外伤害") if style == "physical"
            else ("伤害", "冷却时间降低", "作用范围")))
        return skill_rank(label, skills), primary

    return {"name": f"{hero['name_zh']} · {STYLE_NAMES[style]}", "build": style,
            "other_skills": other,
            "items": items, "skills": skills, "augments": sorted(boosts, key=rank, reverse=True),
            "souvenirs": special.get("souvenirs", "").split(),
            "wave": special.get("wave"), "boss": special.get("boss") or ""}
