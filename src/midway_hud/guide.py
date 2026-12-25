"""局内操作提示。手写打法和战报记录分开展示，场景没有首领识别。"""
from __future__ import annotations

from collections import Counter

from .builds import STYLE_NAMES, skill_rank

from .synergy import skill_fit

# 清怪和首领各给一个操作时机，避免把特定构筑或控制免疫当作前提。
TACTICS = {
    "legion_commander": ("等怪围住前排再放压倒性优势。", "先给自己强攻，避开重击再贴身输出。"),
    "sniper": ("榴霰弹封路口，边退边点近身怪。", "等首领出招后再开瞄准，留侧移空间。"),
    "muerta": ("唤魂封窄口，沿圈边打聚拢的怪。", "等首领站定再开越界，留足普攻时间。"),
    "snapfire": ("沿怪群侧面打，让霹雳铁手持续命中。", "等小怪散开再开霹雳铁手点首领。"),
    "troll_warlord": ("远程飞斧减速，靠近后切近战飞斧。", "躲完范围技再贴身，集中叠热血战魂。"),
    "mars": ("绕到侧面，用神之谴戒把怪推向墙。", "正面朝向首领，留竞技场隔开增援。"),
    "axe": ("绕近远程怪，等近战跟上再吼。", "把增援带到首领旁，靠螺旋一起打。"),
    "gyrocopter": ("等整波进射程再开高射火炮。", "清掉贴身小怪，让火箭弹幕集中打首领。"),
    "lina": ("沿怪行进方向放龙破斩，落点接光击阵。", "技能间穿插普攻续炽魂，移动后再放大。"),
    "windrunner": ("侧移把怪引成直线，再蓄力强力击。", "集中火力期间绕着打，留风行躲追击。"),
    "marci": ("把落单目标摔回怪群，留位移撤出。", "先开护卫术，等首领收招再接怒拳破。"),
    "hoodwink": ("爆栗出击造树，再接野地奇袭。", "拉开角度蓄一箭穿心，避开小怪挡线。"),
    "arc_warden": ("闪光幽魂铺在怪群前方，磁场护后排。", "本体和分身分开站，错开磁场覆盖时间。"),
    "kez": ("沿怪群长轴打回音重斩，留爪钩换位。", "躲过重击再切入，别把两段位移一起交。"),
    "kunkka": ("选前排怪打潮汐使者，让溅射扫后排。", "预判首领停步处放洪流，接船护住前排。"),
    "dawnbreaker": ("重锤穿过怪群，靠近后接星破天惊。", "等队友受压再开天光现世，避开危险落点。"),
    "largo": ("把怪聚到前排附近，用蛙力千钧覆盖。", "队友分散前先靠近主力，留疾步生风转场。"),
    "ursa": ("震撼大地减速，集中普攻先清高威胁怪。", "近身前开暴烈之爪，留激怒扛重击。"),
    "venomancer": ("守卫分散插在路口，沿怪群放瘴气。", "守卫分放两侧，补完持续伤害就走位。"),
    "mirana": ("普攻流开太阳金辉扫怪，技能流等怪聚齐再放群星风暴。",
               "首领收招后点射或补月神之箭，留一跳躲招。"),
    "shredder": ("飞轮切过整排怪，近身再放死亡旋风。", "首领移出飞轮就收回，保留换位的蓝量。"),
    "dazzle": ("前排被围时放暗影波，兼顾治疗和伤害。", "薄葬留给扛重击的人，结束前接暗影波。"),
    "void_spirit": ("共鸣脉冲贴群开，异化选安全点落地。", "留一段太虚之径撤出，异化躲重击。"),
    "keeper_of_the_light": ("站在长通道末端，朝来怪方向蓄冲击波。", "首领停步再蓄力，查克拉魔法给缺蓝主力。"),
    "oracle": ("对敌先放气运之末，命中前接涤罪之焰。", "虚妄之诺救急，效果结束前连续补治疗。"),
    "dark_seer": ("离子外壳套前排，真空把散怪拉回去。", "外壳给贴身队友，留加速帮被点名的人。"),
    "spirit_breaker": ("选后排怪冲刺，让路径穿过前排。", "先看冲刺落点，等地面危险区消失再冲。"),
    "crystal_maiden": ("冰霜新星减速整波，冰封禁制留给突进怪。", "等打断技能交完再开极寒领域，避开正面。"),
    "bex": ("等怪在路口聚齐，用舒格斯尖啸覆盖。", "神嚎之沌留给重击前，护盾期间拉开距离。"),
    "invoker": ("寒冰之墙减速，沿怪群方向放混沌陨石。", "灵动迅捷给持续输出位，停步时补阳炎冲击。"),
    "techies": ("粘性炸弹减速，感应地雷铺在行进路上。", "等首领收招再跳，落点要能步行撤出。"),
}


def souvenir_hint(slots, owned):
    """屏幕和手动对比复用同一结论，原始卡位不会随评分排序变化。"""
    known = [s for s in slots if s["known"]]
    if not known:
        return "等待识别纪念品", "可在纪念品页补录卡名"
    choices = [s for s in known if s["name"] not in owned]
    if not choices:
        return "已认出的纪念品都持有", "核对其余卡位和重复效果"
    choices = [s for s in choices if not s.get("off_style")]
    if not choices:
        return "已认出的新卡都偏离流派", "先核对卡面，有机会可重选"
    best = max(s["score"] for s in choices)
    winners = [s for s in choices if s["score"] == best]
    if len(winners) > 1:
        numbers = "、".join(str(s["slot"]) for s in winners)
        partial = "有未认清或未收录卡位 · " if len(known) < len(slots) else ""
        return f"第 {numbers} 张同分", partial + "按实际效果选，优先补当前短板"
    pick = winners[0]
    reason = pick["reasons"][0]
    if len(known) < len(slots):
        reason = f"仅比较已收录的 {len(known)}/{len(slots)} 张 · {reason}"
    return f"第 {pick['slot']} 张 · {pick.get('game_name') or pick['name']}", reason


def _card_hint(state, comparison, reports, route, boosts, held):
    if state.scene == "souvenir":
        return comparison["hint"]
    if state.scene == "augment":
        cards = state.augment_candidates
        if route.get("build"):
            skills = route["skills"]
            choices = [(i, a) for i, a in enumerate(cards, 1)
                       if a and skill_rank(a, skills) and a not in state.owned_augments]
            if choices:
                def priority(pair):
                    name = pair[1]
                    return (len(skill_fit(name, held)), skill_rank(name, skills),
                            -boosts.index(name) if name in boosts else -len(boosts))
                i, name = max(choices, key=priority)
                partial = "有未认清卡位 · " if not all(cards) else ""
                return f"第 {i} 张 · {name}", partial + STYLE_NAMES[route["build"]] + "主力技能"
            return "暂无已识别的流派强化", "优先找 " + " / ".join(skills or boosts[:2])
        hits = Counter(a for r in reports for a in set(r["augments"]))
        current = route.get("augments", [])
        options = [(i, a) for i, a in enumerate(cards, 1)
                   if a and (hits[a] or skill_fit(a, held)) and a not in state.owned_augments]
        if options:
            def rank(label):
                return len(skill_fit(label, held)), label in current, hits[label]

            slot, name = max(options, key=lambda option: rank(option[1]))
            tied = [str(i) for i, a in options if rank(a) == rank(name)]
            basis = "当前战报" if name in current else "其他战报"
            partial = "有未认清卡位 · " if not all(cards) else ""
            if len(tied) > 1:
                return f"第 {'、'.join(tied)} 张并列", partial + "优先选常用技能的强化"
            reason = f"{partial}{basis}携带 · 本英雄 {hits[name]}/{len(reports)} 套"
            sources = skill_fit(name, held)
            if sources:
                reason = f"{partial}配合「{sources[0]}」· 强化{name.partition(' · ')[0]}"
            if partial and boosts and boosts[0] != name:
                reason += f" · 另留意 {boosts[0]}"
            return f"第 {slot} 张 · {name}", reason
        if boosts and (not cards or not all(cards)):
            return "强化卡位未认全", "对照战报找 " + " / ".join(boosts[:2])
        if not any(cards):
            return "等待识别强化", "看常用技能的伤害和冷却，可在路线页手动登记"
        return "暂无匹配的新强化", "优先强化常用技能，检查重复项和负面效果"


def purchase_hint(item, gold, offers):
    """直购按标价，合成按缺件。没有商店证据时只说要找什么。"""
    name = item["name"]
    plan = item.get("plan") or {}
    if plan.get("ready"):
        return f"合成 {name}", "材料已齐，无需再买散件"
    part = plan.get("next")
    direct = item["in_shop"] and (not part or not part["in_shop"] or
                                  (item["can_buy_direct"] and not plan.get("used")))
    # 手头够买成品且没有投入材料时，优先提示成品目标，避免只显示便宜散件。
    seek_finished = (part and not part["in_shop"] and not plan.get("used")
                     and item.get("can_buy_direct"))
    step = part if part and not direct and not seek_finished else item
    cost = step["cost"] or None
    price = f"{cost} 金" if cost else "核对标价"
    if cost and gold is not None and cost > gold:
        price += f" · 差 {cost - gold} 金"
    if step["in_shop"]:
        verb = "先买" if cost and gold is not None and gold >= cost else "在售"
    else:
        verb = "留钱找" if offers and not seek_finished else "优先找"
    if step is part:
        reason = f"合成 {name}"
        if plan["used"]:
            reason += " · 已有" + "、".join(p["name"] for p in plan["used"][:2])
    else:
        reason = "、".join(item["tags"]) or "当前路线目标"
        if plan.get("used") and plan.get("remaining") is not None and (
                cost is None or plan["remaining"] < cost):
            verb = "核对直购价" if step["in_shop"] else verb
            reason = f"已有材料，补齐需 {plan['remaining']} 金"
    if item.get("reports"):
        reason += f" · 战报 {item['reports']}"
    if item.get("synergy"):
        reason = item["synergy"] + " · " + reason
    if item.get("outside_pool"):
        reason += " · 池外，先核对来源"
    return f"{verb} {step['name']} · {price}", reason


def run_guide(state, hero, status, items, focus, comparison, held):
    route = status.get("build") or next((
        r for r in status["reports"] if r["name"] == status["active_route"]), {})
    wave, boss = TACTICS.get((hero or {}).get("id", "").removeprefix("npc_dota_hero_"), ("", ""))
    if route.get("build"):
        # 保留能沿用的英雄技巧。明确指向另一流派的提示改为当前方向的操作。
        physical = route["build"] == "physical"
        if any(s in wave for s in route["other_skills"]):
            wave = ("沿怪群边缘走位，优先点掉能打断普攻的敌人。" if physical else
                    "等前排聚怪再交范围技能，留一手控制应对突进。")
        if any(s in boss for s in route["other_skills"]):
            boss = ("等首领交完范围技再开攻速增益，走位时保持攻击距离。" if physical else
                    "等首领位移结束再交主力技能，冷却期间避开正面。")
        wave, boss = route["wave"] or wave, route["boss"] or boss
    anchored = status["locked"] or status["suggested_route"]
    souvenirs = (route.get("souvenirs") if anchored else None) or (
        hero or {}).get("popular_souvenirs", [])
    wish = [n for n in souvenirs if n not in state.owned_souvenirs and n not in held]
    boosts = [a for a in route.get("augments", []) if a not in state.owned_augments]
    boosts.sort(key=lambda a: (-len(skill_fit(a, held)), " · " not in a))
    hint = _card_hint(state, comparison, status["reports"], route, boosts, held)
    decision = status.get("decision") or {}
    if decision.get("pending"):
        if hint:
            hint = hint[0], decision["reason"] + "，选卡暂沿用原流派 · " + hint[1]
        else:
            hint = "暂缓购买，正在确认转型", decision["reason"]
    if not hint:
        target = next((i for i in items if i["in_route"]), None)
        if focus and target and focus["name"] != target["name"]:
            target = next((i for i in items if i["name"] == focus["name"]), {
                "name": focus["name"], "plan": focus, "in_shop": False, "tags": []})
        if target:
            hint = purchase_hint(target, state.gold, state.shop_offers)
            if not target.get("in_route"):
                hint = hint[0], "路线外升级 · " + hint[1]
            elif 0 <= state.lives <= 1 and {"保命", "续航"}.intersection(target["tags"]):
                hint = hint[0], "低命优先保命 · " + hint[1]
        elif route.get("build") and not route["items"]:
            hint = ("英雄池缺少匹配装备", "可切回自动或手动查配方")
        elif hero and hero.get("routes"):
            hint = ("路线装备已齐", "有空位再考虑额外升级")
        else:
            hint = ("", "")
    directions = [f"{name} → {' / '.join(skills[:2] + tags[:2])}"
                  for name, (tags, skills) in held.items()]
    if route.get("build") and state.scene != "augment":
        hint = hint[0], STYLE_NAMES[route["build"]] + " · " + hint[1]
    return {"action": hint[0], "reason": hint[1], "wave": wave, "boss": boss,
            "priorities": directions,
            "souvenirs": wish[:2], "augments": boosts[:2]}
