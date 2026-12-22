#!/usr/bin/env python3
"""生成内置数据包 seed.json。

数据为本项目初始校准（英雄梯队与热门纪念品参考 2026-12-21 社区公开
实战统计口径，路线为按职能原型整理的通用六格）。更新数据时改这里
再运行本脚本，不要手改 seed.json。来源与许可见 docs/DATA_SOURCES.md。
"""
import json
from pathlib import Path

# npc, 中文名, 英文名, 原型, 职能, 梯队, 热门纪念品[(英文, 中文)]
HEROES = [
    ("npc_dota_hero_legion_commander", "军团指挥官", "Legion Commander", "frontline", ["前排承伤", "辅助续航"], "S+", [("Stonehall Gauntlet", "石堂城护手"), ("Commander's Warhorn", "指挥官号角")]),
    ("npc_dota_hero_sniper", "狙击手", "Sniper", "physical_carry", ["首领输出", "清波输出"], "S+", [("Training Scope", "训练瞄准镜"), ("Drum Magazine", "弹鼓")]),
    ("npc_dota_hero_muerta", "琼英碧灵", "Muerta", "physical_carry", ["首领输出", "清波输出"], "S+", [("Veilwalker's Shroud", "帷行者罩袍"), ("Deadeye Flintlocks", "神枪手燧发枪")]),
    ("npc_dota_hero_snapfire", "电炎绝手", "Snapfire", "hybrid", ["清波输出", "首领输出"], "S+", [("Spread Shooter", "散弹发射器"), ("Dragon Shells", "龙焰弹")]),
    ("npc_dota_hero_troll_warlord", "巨魔战将", "Troll Warlord", "physical_carry", ["首领输出", "前排承伤"], "S+", [("Nothl Spear", "Nothl Spear"), ("Hypnotic Salts", "催眠盐")]),
    ("npc_dota_hero_mars", "玛尔斯", "Mars", "frontline", ["前排承伤", "辅助续航"], "S", [("Colosseum", "斗兽场"), ("Legion Standard", "军团战旗")]),
    ("npc_dota_hero_axe", "斧王", "Axe", "frontline", ["前排承伤", "辅助续航"], "S", [("Raging Rotor", "狂转旋翼"), ("Bloody Banner", "浴血战旗")]),
    ("npc_dota_hero_gyrocopter", "矮人直升机", "Gyrocopter", "physical_carry", ["清波输出", "首领输出"], "S", [("Wingman's Badge", "僚机徽章"), ("Napalm Array", "凝固汽油弹阵")]),
    ("npc_dota_hero_lina", "莉娜", "Lina", "magic_carry", ["首领输出"], "A", [("Splintered Bolt", "Splintered Bolt"), ("Dragon Wings", "龙翼")]),
    ("npc_dota_hero_windrunner", "风行者", "Windranger", "physical_carry", ["首领输出"], "A", [("Bladed Fletchettes", "刃羽飞镖"), ("Scattering Prism", "散射棱镜")]),
    ("npc_dota_hero_marci", "玛西", "Marci", "frontline", ["前排承伤", "辅助续航"], "A", [("Tempest Wraps", "Tempest Wraps"), ("Royal Escort Sash", "皇家护卫绶带")]),
    ("npc_dota_hero_hoodwink", "森海飞霞", "Hoodwink", "physical_carry", ["清波输出"], "A", [("Seed Repeater", "种子连发器"), ("Conifer Caltrops", "松针蒺藜")]),
    ("npc_dota_hero_arc_warden", "天穹守望者", "Arc Warden", "physical_carry", ["首领输出", "前排承伤"], "A", [("Blastfire Wraith", "爆焰幽魂"), ("Double Bubble", "双层气泡")]),
    ("npc_dota_hero_kez", "凯", "Kez", "physical_carry", ["首领输出", "前排承伤"], "A", [("Resonant Uchigatana", "共鸣打刀"), ("Yurnero's Katana", "尤涅若的武士刀")]),
    ("npc_dota_hero_kunkka", "昆卡", "Kunkka", "hybrid", ["清波输出", "前排承伤"], "A", [("Captain's Wheel", "船长舵轮"), ("Claddish Cutlass", "克拉狄什弯刀")]),
    ("npc_dota_hero_dawnbreaker", "破晓辰星", "Dawnbreaker", "frontline", ["前排承伤", "辅助续航"], "A", [("Sunward Armor", "向阳重甲"), ("Solar Battery", "太阳能电池")]),
    ("npc_dota_hero_largo", "朗戈", "Largo", "support", ["辅助续航"], "A", [("Stomping Metronome", "踏拍节拍器"), ("Frogling Flippers", "幼蛙脚蹼")]),
    ("npc_dota_hero_ursa", "熊战士", "Ursa", "physical_carry", ["首领输出", "前排承伤"], "B", [("Rampage Paws", "Rampage Paws"), ("Bear Scout's Sash", "熊斥候腰带")]),
    ("npc_dota_hero_venomancer", "剧毒术士", "Venomancer", "magic_carry", ["清波输出", "辅助续航"], "B", [("Spiteblood Gland", "怨血腺体"), ("Serpent Locket", "蛇纹挂坠")]),
    ("npc_dota_hero_mirana", "米拉娜", "Mirana", "physical_carry", ["首领输出"], "B", [("Sunburst Quiver", "日耀箭袋"), ("Moonstrider Saddle", "踏月鞍")]),
    ("npc_dota_hero_shredder", "伐木机", "Timbersaw", "frontline", ["前排承伤", "清波输出"], "B", [("Barbed Plate", "倒刺胸甲"), ("Warped Saw", "扭曲锯刃")]),
    ("npc_dota_hero_dazzle", "戴泽", "Dazzle", "support", ["辅助续航"], "B", [("Hexbloom Orchid", "妖术兰花"), ("Dezun Charm", "德尊护符")]),
    ("npc_dota_hero_void_spirit", "虚无之灵", "Void Spirit", "hybrid", ["清波输出", "前排承伤"], "B", [("Dimensional Blade", "次元之刃"), ("Aether Echoes", "以太回响")]),
    ("npc_dota_hero_keeper_of_the_light", "光之守卫", "Keeper of the Light", "support", ["辅助续航", "清波输出"], "B", [("Wizard's Staff", "巫师之杖"), ("Celestial Saddle", "天界鞍具")]),
    ("npc_dota_hero_oracle", "神谕者", "Oracle", "support", ["辅助续航"], "C", [("False Prophet's Manuscripts", "假先知的手稿"), ("Flameweaver's Spark", "炘之火")]),
    ("npc_dota_hero_dark_seer", "黑暗贤者", "Dark Seer", "frontline", ["前排承伤", "辅助续航"], "C", [("Pocket Mirror", "袖珍镜"), ("Ishkafel's Kaleidoscope", "依什卡菲尔的万花筒")]),
    ("npc_dota_hero_spirit_breaker", "裂魂人", "Spirit Breaker", "frontline", ["前排承伤", "清波输出"], "C", [("Frenzied Whistle", "狂奔哨"), ("Imperator's Regalia", "帝王礼装")]),
    ("npc_dota_hero_crystal_maiden", "水晶室女", "Crystal Maiden", "support", ["辅助续航", "清波输出"], "C", [("Arctic Coat", "极地大衣"), ("Miniature Igloo", "迷你冰屋")]),
    ("npc_dota_hero_bex", "贝格至友", "Bex & Bogg", "support", ["清波输出", "辅助续航"], "C", [("Bloated Bilesac", "肿胀胆囊"), ("Engorger's Orb", "饕餮宝珠")]),
    ("npc_dota_hero_invoker", "祈求者", "Invoker", "magic_carry", ["清波输出", "首领输出"], "C", [("Gaster's Focusing Lens", "加斯特的聚焦镜"), ("Buluphont's Aureal Halo", "布鲁冯的金辉光环")]),
    ("npc_dota_hero_techies", "工程师", "Techies", "magic_carry", ["清波输出"], "C", [("Spare Coil", "备用线圈"), ("Cluster Charge", "集束雷管")]),
]

# 装备：中文名 -> (模板内部名或 None, 参考总价, 标签)
ITEMS = {
    "艾莫克之鞋": (None, 0, ["机动", "攻速"]),
    "代达罗斯之殇": ("item_greater_crit", 5100, ["物理", "暴击", "首领"]),
    "雷神之锤": ("item_mjollnir", 5500, ["物理", "清波", "攻速"]),
    "蝴蝶": ("item_butterfly", 5450, ["物理", "闪避", "保命"]),
    "撒旦之邪力": ("item_satanic", 5050, ["物理", "吸血", "保命"]),
    "怪蛇之息": (None, 0, ["物理", "首领"]),
    "玲珑心": ("item_octarine_core", 5275, ["法系", "冷却", "续航"]),
    "阿哈利姆神杖": ("item_ultimate_scepter", 4200, ["技能", "核心"]),
    "法术棱镜": (None, 0, ["法系", "冷却"]),
    "永恒遗物": ("item_dc_timeless_relic", 5375, ["法系", "爆发", "保命"]),
    "散慧对剑": ("item_kaya_and_sange", 4100, ["双修", "续航", "保命"]),
    "风之杖": ("item_wind_waker", 6800, ["保命", "机动"]),
    "瑞斯图尔的奉献": (None, 0, ["前排", "续航"]),
    "强袭胸甲": ("item_assault", 5125, ["前排", "护甲", "团队"]),
    "莫尔迪基安的护足": (None, 0, ["前排", "保命"]),
    "希瓦的守护": ("item_shivas_guard", 4850, ["前排", "清波", "减速"]),
    "卫士胫甲": ("item_guardian_greaves", 5050, ["辅助", "团队", "续航"]),
    "血精石": ("item_bloodstone", 4400, ["法系", "续航", "保命"]),
    "弩炮": (None, 0, ["物理", "首领", "古董"]),
    "守卫之眼": (None, 0, ["物理", "古董"]),
    "黑皇杖": ("item_black_king_bar", 4050, ["保命", "魔免"]),
    "散夜对剑": ("item_sange_and_yasha", 4100, ["物理", "保命", "机动"]),
    "慧夜对剑": ("item_yasha_and_kaya", 4100, ["双修", "机动"]),
    "宽容之靴": (None, 0, ["辅助", "机动"]),
    "原力鞋": (None, 0, ["辅助", "机动", "保命"]),
    "苍洋魔杖": (None, 0, ["法系", "古董"]),
    "浩劫巨锤": (None, 0, ["前排", "控制", "古董"]),
    "巨人之戒": (None, 0, ["前排", "古董"]),
    "秘术师铠甲": (None, 0, ["前排", "法抗", "古董"]),
    "圣化护服": (None, 0, ["辅助", "保命", "古董"]),
    "骑士剑": (None, 0, ["物理", "古董"]),
    "三叉戟": (None, 0, ["双修", "古董"]),
    "深渊便鞋": (None, 0, ["机动", "古董"]),
    "圣斧": (None, 0, ["物理", "古董"]),
    "飓风长戟": ("item_hurricane_pike", 4450, ["物理", "机动", "保命"]),
    "斯嘉蒂之眼": ("item_skadi", 5300, ["物理", "保命", "减速"]),
    "血棘": ("item_bloodthorn", 6800, ["物理", "爆发", "控制"]),
}

ARCHETYPE_ROUTES = {
    "physical_carry": ["艾莫克之鞋", "代达罗斯之殇", "雷神之锤", "怪蛇之息", "蝴蝶", "撒旦之邪力"],
    "magic_carry": ["玲珑心", "阿哈利姆神杖", "法术棱镜", "散慧对剑", "永恒遗物", "风之杖"],
    "frontline": ["瑞斯图尔的奉献", "强袭胸甲", "莫尔迪基安的护足", "阿哈利姆神杖", "撒旦之邪力", "希瓦的守护"],
    "support": ["卫士胫甲", "玲珑心", "阿哈利姆神杖", "风之杖", "法术棱镜", "散慧对剑"],
    "hybrid": ["散慧对剑", "阿哈利姆神杖", "艾莫克之鞋", "代达罗斯之殇", "法术棱镜", "撒旦之邪力"],
}

# 英雄专属路线覆盖（通用校准，非照搬任何站点流派编排）
ROUTE_OVERRIDES = {
    "npc_dota_hero_sniper": ["艾莫克之鞋", "代达罗斯之殇", "怪蛇之息", "雷神之锤", "蝴蝶", "撒旦之邪力"],
    "npc_dota_hero_troll_warlord": ["撒旦之邪力", "散夜对剑", "瑞斯图尔的奉献", "代达罗斯之殇", "蝴蝶", "守卫之眼"],
    "npc_dota_hero_legion_commander": ["瑞斯图尔的奉献", "强袭胸甲", "莫尔迪基安的护足", "阿哈利姆神杖", "撒旦之邪力", "代达罗斯之殇"],
    "npc_dota_hero_gyrocopter": ["艾莫克之鞋", "雷神之锤", "怪蛇之息", "代达罗斯之殇", "蝴蝶", "弩炮"],
    "npc_dota_hero_lina": ["雷神之锤", "慧夜对剑", "代达罗斯之殇", "阿哈利姆神杖", "玲珑心", "怪蛇之息"],
    "npc_dota_hero_largo": ["阿哈利姆神杖", "卫士胫甲", "玲珑心", "瑞斯图尔的奉献", "散慧对剑", "法术棱镜"],
}

ARCHETYPE_TAGS = {
    "physical_carry": ["物理", "攻速", "暴击", "首领"],
    "magic_carry": ["法系", "冷却", "爆发", "清波"],
    "frontline": ["前排", "保命", "续航", "控制"],
    "support": ["辅助", "续航", "冷却", "团队"],
    "hybrid": ["双修", "机动", "保命"],
}

# 通用纪念品（名称为游戏内名称；标签为本项目校准）
SHARED_SOUVENIRS = [
    ("店主的青睐", "Shopkeeper's Favor", ["经济", "商店"]),
    ("救命锁链", "Lifeline", ["保命", "续航"]),
    ("疗愈之泉", "Healing Spring", ["续航", "团队"]),
    ("重铅骰子", "Loaded Dice", ["经济", "随机"]),
    ("催眠盐", "Hypnotic Salts", ["控制", "首领"]),
    ("维生素软糖", "Vitamin Gummies", ["续航", "属性"]),
    ("静心面具", "Serenity Mask", ["冷却", "法系"]),
    ("命运之轮", "Wheel of Fortune", ["随机", "经济"]),
]


def build() -> dict:
    heroes = []
    souvenirs = {}
    for npc, zh, en, arch, roles, tier, popular in HEROES:
        route = ROUTE_OVERRIDES.get(npc, ARCHETYPE_ROUTES[arch])
        heroes.append({
            "id": npc, "name_zh": zh, "name_en": en, "archetype": arch,
            "roles": roles, "tier": tier,
            "routes": [{"name": "通用路线", "items": route}],
            "popular_souvenirs": [p[1] for p in popular],
        })
        for s_en, s_zh in popular:
            entry = souvenirs.setdefault(s_zh, {
                "name_zh": s_zh, "name_en": s_en, "heroes": [],
                "tags": list(ARCHETYPE_TAGS[arch]), "base_score": 70,
            })
            if npc not in entry["heroes"]:
                entry["heroes"].append(npc)
    for s_zh, s_en, tags in SHARED_SOUVENIRS:
        souvenirs.setdefault(s_zh, {
            "name_zh": s_zh, "name_en": s_en, "heroes": [],
            "tags": tags, "base_score": 55,
        })
    return {
        "schema": 1,
        "patch": "7.42a",
        "generated_at": "2026-12-21",
        "source": "MidwayHud initial calibration (see docs/DATA_SOURCES.md)",
        "heroes": heroes,
        "items": {name: {"internal": internal, "cost": cost, "tags": tags}
                  for name, (internal, cost, tags) in ITEMS.items()},
        "souvenirs": sorted(souvenirs.values(), key=lambda s: s["name_zh"]),
        "archetype_tags": ARCHETYPE_TAGS,
    }


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "src/midway_hud/data/seed.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    data = build()
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out}: {len(data['heroes'])} heroes, "
          f"{len(data['items'])} items, {len(data['souvenirs'])} souvenirs")
