"""只在已持有的物品和已确认的强化上判断流派。分数表示倾向，不代表胜率。"""
from __future__ import annotations

from .builds import STYLE_NAMES, skill_name, skill_pair
from .synergy import profile

# 通用鞋、神杖、黑皇杖、保命装、图纸等不能单独证明输出方向。
_GEAR = {
    "physical": {"代达罗斯之殇": 3, "蝴蝶": 3, "雷神之锤": 3, "怪蛇之息": 3,
                 "银月之晶": 3, "金箍棒": 3, "狂战斧": 3, "弩炮": 3,
                 "撒旦之邪力": 2, "骑士剑": 2, "散夜对剑": 2, "飓风长戟": 2},
    "magic": {"法术棱镜": 3, "永恒遗物": 3, "虚灵之刃": 3, "苍洋魔杖": 3,
              "玲珑心": 2, "血精石": 2},
}
SWITCH_FRAMES = 3
_RELIC_WEIGHTS = {"日耀箭袋": 5, "踏月鞍": 2}


def _signals(state, hero, pack, *, use_screen=True):
    groups = dict(zip(STYLE_NAMES, skill_pair(hero)))
    evidence = {style: [] for style in groups}

    def direction(skills):
        matched = [s for s, names in groups.items() if set(names).intersection(skills)]
        return matched[0] if len(matched) == 1 else None

    def add(style, name, weight):
        evidence[style].append({"name": name, "weight": weight})

    on_hero = use_screen and (not state.hero_id or state.hero_id == state.effective_hero_id)
    gear = dict.fromkeys([*state.manual_items,
                          *(pack.item_name_zh(k) or k for k in state.items_internal if on_hero)])
    for style, weights in _GEAR.items():
        for name in gear:
            if name in weights:
                add(style, name, weights[name])

    seen = set()
    relics = [*state.owned_souvenirs, *state.screen_souvenirs] if on_hero else (
        state.manual_souvenirs or [n for n in state.owned_souvenirs if n not in state.screen_souvenirs])
    for raw in relics:
        entry = pack.souvenir(raw)
        if not entry or entry["name_zh"] in seen:
            continue
        name = entry["name_zh"]
        seen.add(name)
        label = entry.get("game_name") or name
        tags, skills = profile(entry)
        if skills:
            style = direction(skills)
            if style:
                # 米拉娜的箭袋直接强化太阳金辉，鞍座也可用于纯位移。
                add(style, label, _RELIC_WEIGHTS.get(name, 4))
        else:
            phys = bool({"物理", "暴击", "攻速"}.intersection(tags))
            magic = bool({"法系", "技能", "智力"}.intersection(tags))
            if phys != magic:
                add("physical" if phys else "magic", label, 2 if phys or "法系" in tags else 1)

    # 同一技能不同词条只取最高权重。仅标核心但没有登记的强化不计。
    boosts = {}
    for label in state.owned_augments:
        skill = skill_name(pack.augment_name_zh(label) or label)
        if direction([skill]):
            boosts[skill] = max(boosts.get(skill, 0), 6 if label in state.core_augments else 3)
    for skill, weight in boosts.items():
        add(direction([skill]), skill + ("（核心）" if weight == 6 else "（强化）"), weight)
    for group in evidence.values():
        group.sort(key=lambda e: -e["weight"])
    return evidence


def decide_build(state, pack, frame=False):
    """屏幕记录已通过逐格投票，反向切换再等连续确认。手动修正可立即生效。"""
    hero = pack.hero(state.effective_hero_id)
    if not hero or state.effective_build != "auto":
        return {}
    if state.locked_route and any(r["name"] == state.locked_route for r in hero["routes"]):
        return {"status": "locked", "reason": "战报已锁定，解锁后自动判断流派"}
    if not all(skill_pair(hero)):
        return {}
    old = state.build_decision
    if old.get("hero") != hero["id"]:
        old = {}
    current = old.get("style")
    recognition = state.recognition
    serial = recognition.get("frames")
    now = state.last_screen_at
    if frame and serial is not None and serial == old.get("frame"):
        return old
    stable = recognition.get("holdings_stable")
    if stable is None:
        stable = not any(k.startswith(("inventory:", "owned:")) for k in recognition.get("unknowns", []))
    if frame and (not stable or (state.hero_id and state.hero_id != state.effective_hero_id)):
        return {**old, "hero": hero["id"], "style": current, "frame": serial,
                "pending": None, "votes": 0, "status": "paused",
                "reason": "持有栏待确认，暂不切换"}
    evidence = _signals(state, hero, pack, use_screen=stable)
    if not frame and old and evidence == old.get("evidence"):
        return old
    scores = {s: sum(e["weight"] for e in group) for s, group in evidence.items()}
    leader, other = sorted(scores, key=scores.get, reverse=True)
    margin = scores[leader] - scores[other]
    result = {"hero": hero["id"], "style": current, "scores": scores, "evidence": evidence,
              "frame": serial, "at": now, "votes": 0, "pending": None}
    status = "observing"
    reason = "等待已选纪念品、装备或强化"
    strong = scores[leader] >= 5 and margin >= 3
    # 辅助、前排的保人或承伤技能也会出现在输出攻略中。没有对应装备时保留原路线。
    protect_role = (hero.get("archetype") in ("support", "frontline")
                    and not any(e["name"] in _GEAR[leader] for e in evidence[leader]))
    if protect_role:
        strong = False
    # 米拉娜开局只有一项明确投入时先给同方向攻略，标明这是暂定判断。
    tentative = (not strong and hero["id"] == "npc_dota_hero_mirana"
                 and not scores[other] and scores[leader] >= 3)
    if current and leader != current and scores[current]:
        strong = strong and margin >= 5
    if strong or tentative:
        if current and leader != current and frame:
            consecutive = (old.get("pending") == leader and 0 <= now - old["at"] <= 3
                           and (serial is None or serial == (old.get("frame") or 0) + 1))
            votes = old["votes"] + 1 if consecutive else 1
            if votes < SWITCH_FRAMES:
                return dict(result, status="pending", pending=leader, votes=votes,
                            reason=f"确认转{STYLE_NAMES[leader]} {votes}/{SWITCH_FRAMES}")
        result["style"] = leader
        status = "leaning" if tentative else "active"
        reason = "暂按此方向推荐" if tentative else (
            "多项持有吻合" if len(evidence[leader]) > 1 else "按关键选择推荐")
    elif current and scores[current]:
        status = "holding"
        reason = "两种方向都有投入，沿用当前流派" if scores[other] else "线索减少，沿用当前流派"
    else:
        result["style"] = None
        if protect_role and scores[leader]:
            reason = "保留辅助或前排路线，等待输出装备"
        elif scores[leader]:
            reason = ("物法混合，暂按原路线" if margin < 2 and scores[other]
                      else f"偏{STYLE_NAMES[leader]}，暂按原路线")
    return dict(result, status=status, reason=reason)
