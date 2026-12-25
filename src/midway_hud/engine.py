"""推荐引擎：纯函数，输入状态+数据包，输出带理由的排序建议。

原则：数据不足时明说，不装懂；商店随机刷新，装备输出「看到就买」
清单；所有分数可解释（reasons 列表）。
"""
from __future__ import annotations

from .auto_build import decide_build
from .builds import STYLE_NAMES, affinity, build_route, skill_rank
from .crafting import craft_plan, item_price, upgrades
from .data_pack import DataPack
from .guide import run_guide, souvenir_hint
from .models import RunState
from .synergy import alternative, item_fit, priorities, profile, skill_fit
from .talents import DEFAULT_POINTS, talent_plan


def active_route(state: RunState, hero: dict | None, pack: DataPack | None = None) -> dict | None:
    """手动锁定优先。逐项比较纪念品、已有装备和关联技能，平局保留来源顺序。"""
    if not hero:
        return None
    if state.effective_build != "auto":
        return build_route(state, hero, pack)
    if state.locked_route:
        for route in hero["routes"]:
            if route.get("name") == state.locked_route:
                return route
    if pack:
        decision = state.build_decision or decide_build(state, pack)
        if decision.get("style"):
            return build_route(state, hero, pack, decision["style"])
    if not hero.get("routes"):
        return None
    routes = hero["routes"]
    if routes[0].get("publication"):
        held = set(state.owned_souvenirs or [state.opening_souvenir])
        gear = set(owned_item_names(state, pack) if pack else state.manual_items)
        focus = priorities(state, pack) if pack else {}
        if pack:
            held = {pack.souvenir_name(n) for n in held}

        def match(route):
            skills = {a.partition(" · ")[0] for a in route.get("augments", [])
                      if skill_fit(a, focus)}
            return (len(held.intersection(route["souvenirs"])),
                    len(gear.intersection(route["items"])), len(skills))

        return max(routes, key=match)
    return routes[0]


def route_status(state: RunState, pack: DataPack) -> dict:
    """路线锁定状态 + 自动建议（payload 用）。

    未手动锁定时，若开局纪念品（opening_souvenir 或已拥有首件）
    命中英雄 popular_souvenirs，建议锁定当前路线——只建议、
    不自动锁，仪表盘一键确认。
    """
    hero = pack.hero(state.effective_hero_id)
    route = active_route(state, hero, pack)
    opening = state.opening_souvenir or (
        state.owned_souvenirs[0] if state.owned_souvenirs else "")
    locked = bool(state.locked_route) and route is not None and not route.get("build") \
        and route.get("name") == state.locked_route
    popular = (route or {}).get("souvenirs") or (hero or {}).get("popular_souvenirs", [])
    suggested = None
    reason = ""
    # 局中换纪念品适配（v0.2.9）：未锁定时，任一已拥有纪念品
    # （含局中新换的）命中热门即建议锁定，理由注明触发的那件；
    # 已锁定时若已拥有纪念品里再无热门（开局件被换掉），提示
    # 可解锁重新评估——只提示，不自动解锁。
    names = (pack.souvenir_name(n) for n in (state.owned_souvenirs or [opening]))
    trigger = next((n for n in names if n in popular), "")
    if hero and route and not locked and trigger and not route.get("build"):
        suggested = route.get("name", "")
        reason = f"纪念品「{trigger}」匹配当前路线"
    warning = ""
    if locked and state.owned_souvenirs and not trigger:
        warning = ("持有的纪念品与当前路线不匹配，"
                   "可按 Ctrl+Alt+L 解锁重新评估")
    return {
        "build": route if route and route.get("build") else None,
        "decision": state.build_decision or decide_build(state, pack),
        "locked": locked,
        "locked_route": state.locked_route,
        "active_route": route.get("name", "") if route else "",
        "routes": [r.get("name", "") for r in (hero or {}).get("routes", [])],
        "reports": [r for r in (hero or {}).get("routes", []) if r.get("publication")],
        "as_of": pack.data.get("community_as_of"),
        "error": pack.data.get("community_error"),
        "opening_souvenir": opening,
        "suggested_route": suggested,
        "suggested_reason": reason,
        "route_warning": warning,
        "suggested_unlock": bool(warning),
    }


def chapter_buy_order(route_items: list[str], owned_names,
                      chapter: int = 0, manual_names=None) -> dict:
    """路线装备按章节拆购买顺序（纯函数）。

    6 件拆 2/2/2（第1章前2、第2章中2、第3章后2）；件数不同
    时均分三章。chapter 填了用填的；未填按已拥有路线件数推断
    当前章并标注 chapter_inferred。
    """
    owned = set(owned_names or [])
    manual = set(manual_names or [])
    items = list(route_items or [])
    per = max(1, -(-len(items) // 3)) if items else 1
    chunks = [items[i * per:(i + 1) * per] for i in range(3)]
    owned_count = sum(1 for name in items if name in owned)
    next_item = next((name for name in items if name not in owned), None)
    if chapter and 1 <= chapter <= 3:
        current, inferred = chapter, False
    else:
        current = min(3, owned_count // per + 1) if items else 1
        inferred = True
    chapters = []
    for idx, chunk in enumerate(chunks, start=1):
        chapters.append({
            "chapter": idx,
            "current": idx == current,
            "items": [{"name": name, "owned": name in owned,
                       "manual": name in manual,
                       "next": name == next_item} for name in chunk],
        })
    return {"chapters": chapters, "current_chapter": current,
            "chapter_inferred": inferred, "next_item": next_item,
            "owned_count": owned_count, "total": len(items)}


def buy_order(state: RunState, pack: DataPack, ranked=None) -> dict | None:
    hero = pack.hero(state.effective_hero_id)
    route = active_route(state, hero, pack)
    if not route:
        return None
    names = route.get("items", [])
    owned = owned_item_names(state, pack)
    if ranked is None and (route.get("publication") or route.get("build") or state.owned_souvenirs):
        ranked = recommend_items(state, pack, limit=len(names))
    if route.get("publication") or route.get("build") or any(item.get("synergy") for item in ranked or []):
        # 战报没有真实购买时间线。快捷键和路线页都跟随同一份即时排序。
        ordered = [i["name"] for i in ranked if i["in_route"]]
        names = [n for n in names if n in owned] + ordered + [
            n for n in names if n not in owned and n not in ordered]
    order = chapter_buy_order(names, owned, state.chapter,
                              manual_names=state.manual_items)
    order["route"] = route.get("name", "")
    order["replacements"] = route.get("replacements", {})
    return order


def owned_item_names(state: RunState, pack: DataPack) -> list[str]:
    names = []
    for internal in state.items_internal:
        zh = pack.item_name_zh(internal)
        names.append(zh or internal)
    for name in state.manual_items:
        if name not in names:
            names.append(name)
    return names


def recommend_items(state: RunState, pack: DataPack, limit: int = 6) -> list[dict]:
    hero = pack.hero(state.effective_hero_id)
    if not hero:
        return []
    owned = owned_item_names(state, pack)
    route_entry = active_route(state, hero, pack)
    route = route_entry["items"] if route_entry else []
    locked = bool(route_entry and not route_entry.get("build") and
                  route_entry.get("name") == state.locked_route)
    held = _compatible_priorities(state, pack, route_entry)
    results = []
    for idx, name in enumerate(route):
        if name in owned:
            continue
        meta = pack.items.get(name, {})
        cost = item_price(meta) or 0
        plan = craft_plan(pack, name, owned, state)
        budget = plan["remaining"] if plan else cost or None
        reports = ""
        tags = meta.get("tags", [])
        outside = name in route_entry.get("outside_pool", [])
        if route_entry.get("build"):
            score = 100 - idx * 7
            reasons = [f"{STYLE_NAMES[route_entry['build']]} · 第 {idx + 1} 件"]
            if plan and plan["used"]:
                score += 15
                reasons.append("已有合成材料")
        elif route_entry.get("publication"):
            count = sum(name in r["items"] for r in hero["routes"])
            reports = f"{count}/{len(hero['routes'])}"
            score = 80 - idx * 3 + count * 6
            reasons = [f"本英雄 {reports} 套战报携带"]
            if state.chapter <= 1 and ("机动" in tags or "清波" in tags):
                score += 12
                reasons.append("前期优先走位和清怪")
            if plan and plan["used"]:
                score += 14
                if cost and budget is not None:
                    score += round(25 * max(0, 1 - budget / cost))
                reasons.append("已有合成材料")
        else:
            score = 100 - idx * 12
            reasons = [f"路线第 {idx + 1} 件"]
        bonus, synergy = item_fit(name, tags, held)
        if bonus:
            score += bonus
            reasons.insert(0, synergy)
        if outside:
            score -= 25
            reasons.append("战报持有，未列入本机英雄成品池，请核对商店或合成途径")
        if locked:
            score += 15
            reasons.append(f"已锁定路线「{route_entry.get('name', '')}」，路线内加权")
        if plan and plan["ready"]:
            score += 60
            reasons.append("材料已齐，可合成")
        elif budget is None:
            reasons.append("价格以游戏内为准")
        elif state.gold is None:
            reasons.append(f"还需 {budget} 金（金币未知）")
        elif state.gold >= budget:
            score += 18
            reasons.append("金币足够补齐材料" if plan else "金币足够购买")
        else:
            if state.gold >= budget * .6:
                score += 6
            reasons.append(f"还差 {budget - state.gold} 金")
        if 0 <= state.lives <= 1 and ("保命" in tags or "续航" in tags):
            score += 45 if state.lives == 0 else 24
            reasons.insert(0, f"仅剩 {state.lives} 条命，优先保命或续航")
        if state.difficulty >= 5 and "首领" in tags:
            score += 10
            reasons.append("高难度优先补首领输出")
        if state.chapter == 1 and idx >= 4:
            score -= 8
            reasons.append("第一章后置高价目标")
        replaced = route_entry.get("replacements", {}).get(name)
        if replaced:
            reasons.append(f"英雄装备池中没有{replaced}，改选{name}")
        next_part = plan and plan["next"]
        if name in state.shop_offers:
            score += 40
            reasons.insert(0, "商店当前有售")
        elif next_part and next_part["in_shop"]:
            score += 14
            reasons.insert(0, "在售散件：" + next_part["name"])
        results.append({"name": name, "score": score, "cost": cost, "plan": plan,
                        "reasons": reasons, "tags": tags, "in_route": True,
                        "outside_pool": outside, "reports": reports, "synergy": synergy})
    def components(plan):
        for part in plan["parts"]:
            yield part["name"]
            yield from components(part)

    materials = {name for item in results if item["plan"]
                 for name in components(item["plan"])}
    # 商店里有、但不在路线上的装备也提示（避免错过限时特惠）；
    # 已锁定路线时降权，避免被路线外装备带偏
    offers = [] if (route_entry or {}).get("build") else state.shop_offers
    for offer in dict.fromkeys(offers):
        if offer not in route and offer not in owned and offer not in materials:
            score = 10 if locked else 30
            reason = (f"商店当前有售，但已锁定路线「{route_entry.get('name', '')}」，"
                      "路线外装备降权" if locked
                      else "商店当前有售，但不在本路线内，按需考虑")
            offer_meta = pack.items.get(offer) or {}
            results.append({"name": offer, "score": score, "cost": item_price(offer_meta) or 0,
                            "plan": craft_plan(pack, offer, owned, state),
                            "reasons": [reason],
                            "tags": (pack.items.get(offer) or {}).get("tags", []),
                            "in_route": False})
    def priority(item):
        available = item["name"] in state.shop_offers and item["in_route"]
        plan = item["plan"]
        cost = plan["remaining"] if plan else item["cost"] or None
        item["in_shop"] = item["name"] in state.shop_offers
        item["affordable"] = (cost <= state.gold
                              if cost is not None and state.gold is not None else None)
        direct = item["cost"] or None
        item["can_buy_direct"] = (direct <= state.gold
                                  if direct is not None and state.gold is not None else None)
        part = (plan or {}).get("next") or {}
        buy_part = (part.get("in_shop") and item["in_route"] and state.gold is not None
                    and part["cost"] is not None and part["cost"] <= state.gold)
        saved = plan and plan["used"] and cost is not None and direct and cost < direct
        return (item["in_route"], bool(plan and plan["ready"]),
                available and bool(item["can_buy_direct"]) and not saved, bool(buy_part), available,
                bool(part.get("in_shop")), item["score"])
    results.sort(key=priority, reverse=True)
    return results[:limit]


def souvenir_tier(base_score) -> str:
    """自有评分分级（v0.2.9）：seed base_score 映射 T0/T1/T2。

    诚实标注：这是自有种子包评分（目前只有 70/55 两档，
    故暂无 T1），不是社区通关统计分级。
    """
    score = base_score or 0
    return "T0" if score >= 70 else "T1" if score >= 60 else "T2"


def souvenir_partners(name: str, pack: DataPack, limit: int = 3) -> list[str]:
    """按同一套战报内的共现次数排序，无战报时沿用内置搭档。"""
    counts: dict[str, int] = {}
    for hero in pack.data["heroes"]:
        groups = [r["souvenirs"] for r in hero["routes"] if r.get("publication")]
        for group in groups or [hero.get("popular_souvenirs", [])]:
            if name not in group:
                continue
            for other in group:
                if other != name:
                    counts[other] = counts.get(other, 0) + 1
    return [n for n, _ in sorted(counts.items(),
                                 key=lambda kv: (-kv[1], kv[0]))[:limit]]


def _compatible_priorities(state, pack, route):
    held = priorities(state, pack)
    if not route or not route.get("build"):
        return held
    return {name: (tags, skills) for name, (tags, skills) in held.items()
            if affinity(route, tags, skills) >= 0}


def recommend_souvenirs(state: RunState, pack: DataPack,
                        candidates: list[str] | None = None, *, with_partners=True) -> list[dict]:
    hero = pack.hero(state.effective_hero_id)
    names = candidates if candidates is not None else state.souvenir_candidates
    route = active_route(state, hero, pack) or {}
    report = route.get("publication")
    locked = bool(route and not route.get("build") and route.get("name") == state.locked_route)
    owned = {pack.souvenir_name(n) for n in state.owned_souvenirs}
    focus = _compatible_priorities(state, pack, route)
    results = []
    for name in names:
        if not name:
            continue  # 未认清卡位（None 占位）不参与打分
        entry = pack.souvenir(name)
        if not entry:
            results.append({"name": name, "score": 40, "known": False,
                            "tier": None, "base_score": None, "tags": [],
                            "partners": souvenir_partners(name, pack) if with_partners else [],
                            "reasons": ["数据包未收录，给基线分；以游戏内效果为准"]})
            continue
        build = route.get("build")
        score = 55 if report or build else entry.get("base_score", 55)
        reasons = []
        # heroes=seed 人工亲和/专属(+30)；pool_heroes=提取池内可出(+10)
        if report:
            count = sum(entry["name_zh"] in r["souvenirs"] for r in hero["routes"])
            if count:
                score += 5 * count
                reasons.append(f"本英雄 {count}/{len(hero['routes'])} 套战报携带")
            held = owned or {pack.souvenir_name(state.opening_souvenir)}
            matched = held.intersection(route["souvenirs"])
            if entry["name_zh"] in route["souvenirs"] and (locked or matched):
                score += 50 if locked else 30
                reasons.insert(0, "匹配已锁定战报" if locked else
                               f"与「{sorted(matched)[0]}」同套战报")
        elif not build and hero and hero["id"] in entry.get("heroes", []):
            score += 30
            reasons.append(f"{hero['name_zh']} 热门/专属纪念品")
        elif not build and hero and hero["id"] in entry.get("pool_heroes", []):
            score += 10
            reasons.append(f"在{hero['name_zh']}纪念品池内")
        if not build and not report and hero and entry["name_zh"] in hero.get("popular_souvenirs", []):
            score += 10
            reasons.append("英雄路线热门选择")
            if locked:
                score += 10
                reasons.append(f"已锁定路线「{state.locked_route}」，路线热门纪念品加权")
        elif not report and locked:
            score -= 5
            reasons.append(f"已锁定路线「{state.locked_route}」，非路线热门纪念品降权")
        tags, skills = profile(entry)
        if entry["name_zh"] not in owned:
            matches = []
            for source, (directions, abilities) in focus.items():
                shared = sorted(set(skills).intersection(abilities))
                overlap = sorted(set(tags).intersection(directions))
                if shared:
                    matches.append((24, source, "、".join(shared)))
                elif overlap:
                    matches.append((min(16, 8 * len(overlap)), source, "、".join(overlap)))
            if matches:
                bonus, source, common = max(matches)
                score += bonus
                reasons.insert(0, f"与「{source}」配合 · {common}")
        if 0 <= state.lives <= 1 and "保命" in tags:
            score += 40 if state.lives == 0 else 20
            reasons.insert(0, f"剩余生命 {state.lives}，保命优先")
        if state.difficulty >= 5 and "首领" in tags:
            score += 8
            reasons.append("高难度首领战加权")
        off_style = False
        if build:
            fit = affinity(route, tags, skills)
            off_style = fit < 0
            if fit > 0:
                score += 20 * fit
                if entry["name_zh"] in route["souvenirs"]:
                    score += 12 - route["souvenirs"].index(entry["name_zh"])
                reasons.insert(0, f"适合{STYLE_NAMES[build]} · " + "、".join(skills or tags[:2]))
            elif off_style:
                score = min(score, 30)
                reasons.insert(0, f"与{STYLE_NAMES[build]}方向不符")
        if entry["name_zh"] in owned:
            score = min(score, 35)
            reasons.insert(0, "已有同名纪念品，先核对能否叠加")
        results.append({"name": entry["name_zh"], "score": score,
                        "known": True, "off_style": off_style, "game_name": entry.get("game_name"),
                        "tier": None if report or build else souvenir_tier(entry.get("base_score")),
                        "base_score": 55 if report else entry.get("base_score"),
                        "tags": tags, "skills": skills,
                        "partners": souvenir_partners(entry["name_zh"], pack) if with_partners and not build else [],
                        "reasons": reasons or ["通用强度"]})
    results.sort(key=lambda r: -r["score"])
    choices = [r for r in results if r["known"] and not r["off_style"] and r["name"] not in owned]
    if choices and (len(choices) == 1 or choices[0]["score"] > choices[1]["score"]):
        choices[0]["pick"] = True
    return results


def recommend_augments(state: RunState, pack: DataPack) -> list[dict]:
    """强化优先级：技能等级（手动补录）越高越优先，大招加权。"""
    results = []
    route = active_route(state, pack.hero(state.effective_hero_id), pack)
    held = _compatible_priorities(state, pack, route)
    for ability in state.abilities:
        if ability.level <= 0:
            continue
        if route and route.get("build") and not skill_rank(ability.name, route["skills"]):
            continue
        score = ability.level * 10 + (25 if ability.ultimate else 0)
        reasons = [f"当前 {ability.level} 级"]
        sources = skill_fit(ability.name, held)
        if sources:
            score += 40
            reasons.insert(0, f"配合「{sources[0]}」")
        if ability.ultimate:
            reasons.append("大招强化优先")
        results.append({"ability": ability.name, "score": score, "reasons": reasons})
    results.sort(key=lambda r: -r["score"])
    tips = []
    owned_augments = [a for a in (state.owned_augments or []) if a]
    if owned_augments:
        tips.append(f"强化栏已有 {len(owned_augments)} 个："
                    + "、".join(owned_augments))
        for cand in state.augment_candidates or []:
            if cand and cand in owned_augments:
                tips.append(f"候选「{cand}」与已镶嵌强化同名，"
                            "重复镶嵌收益递减（用复制器翻倍核心技能除外）")
    tips += [
        "强化复制器：给单孔核心技能翻倍，不要浪费在过渡技能上",
        "强化增幅器：插在 4–8 孔主力大件上收益最高",
        "邪异强化：先看负面代价，低命/高难时慎拿",
    ]
    return [{"ability": r["ability"], "score": r["score"], "reasons": r["reasons"]}
            for r in results] + [{"ability": "镶嵌工具提示", "score": 0, "reasons": tips}]


def team_gaps(state: RunState, pack: DataPack) -> list[str]:
    """队伍职能缺口提示（队友由手动补录）。"""
    if not state.teammates:
        return []
    roles = set((pack.hero(state.effective_hero_id) or {}).get("roles", []))
    for mate in state.teammates:
        hero = pack.hero(mate)
        if hero:
            roles.update(hero.get("roles", []))
    gaps = []
    for needed in ("前排承伤", "首领输出", "清波输出", "辅助续航"):
        if needed not in roles:
            gaps.append(f"队伍缺「{needed}」，选装/纪念品时优先补位")
    return gaps


def souvenir_compare(state: RunState, pack: DataPack, recommendations=None) -> dict:
    """纪念品候选并排对比（v0.2.9）：保留卡位顺序（含未认清
    占位），每张带分数/自有分级/搭档/理由，附识别覆盖率，
    避免「★首选其实是唯一认出的」误导。"""
    candidates = list(state.souvenir_candidates or [])
    if recommendations is None:
        recommendations = recommend_souvenirs(state, pack)
    scored = {r["name"]: r for r in recommendations}
    slots = []
    for i, name in enumerate(candidates, start=1):
        if not name:
            slots.append({"slot": i, "name": None, "known": False,
                          "unrecognized": True})
            continue
        canonical = (pack.souvenir(name) or {}).get("name_zh", name)
        entry = dict(scored.get(canonical) or {"name": name, "score": 40,
                                          "known": False, "tier": None,
                                          "partners": [], "reasons": []})
        entry["slot"] = i
        entry["unrecognized"] = False
        slots.append(entry)
    recognized = sum(1 for n in candidates if n)
    return {"slots": slots, "recognized": recognized,
            "hint": souvenir_hint(slots, {pack.souvenir_name(n) for n in state.owned_souvenirs}),
            "total": len(candidates),
            "coverage_note": (f"{len(candidates)} 张中认出 {recognized} 张，"
                              "首选仅供参考" if candidates
                              and recognized < len(candidates) else "")}


def augment_progress(state: RunState) -> dict:
    """强化核心追踪（v0.2.9）：核心手动标记、目标手动设，
    seed 无强化分级数据，不编造档位。"""
    owned = [a for a in (state.owned_augments or []) if a]
    core = [a for a in (state.core_augments or []) if a in owned]
    target = state.augment_target or 0
    return {"owned": owned, "core": core, "owned_count": len(owned),
            "core_count": len(core), "target": target,
            "remaining": max(0, target - len(core)) if target else None}


def recommend_all(state: RunState, pack: DataPack, talent_points: int = DEFAULT_POINTS) -> dict:
    hero = pack.hero(state.effective_hero_id)
    owned = owned_item_names(state, pack)
    items = recommend_items(state, pack)
    status = route_status(state, pack)
    build = status["build"]
    other = [] if build else upgrades(pack, state, owned, items)
    top = next((item for item in items if item["in_route"]), None)
    focus = top and top["plan"]
    # 保留商店和路线优先级。没有在售目标时，优先展示库存能直接推进的合成。
    route = active_route(state, hero, pack)
    held = _compatible_priorities(state, pack, route)
    if (top and not build and not any(i.get("synergy") for i in items)
            and not status["reports"] and not top["in_shop"]
            and not ((focus or {}).get("next") or {}).get("in_shop")):
        choices = [item["plan"] for item in items
                   if item["in_route"] and item["plan"] and item["plan"]["used"]]
        if not status["locked"]:
            choices.extend(other)
        closest = min(choices, key=lambda p: (
            not p["ready"], not (p.get("next") or {}).get("in_shop"),
            p["remaining"] is None, p["remaining"] or 0), default=None)
        if closest:
            focus = (closest if "parts" in closest else
                     craft_plan(pack, closest["name"], owned, state))
    souvenirs = recommend_souvenirs(state, pack)
    comparison = souvenir_compare(state, pack, souvenirs)
    guide = run_guide(state, hero, status, items, focus, comparison, held)
    guide["alternative"] = "" if build else alternative(state, hero, pack, route, owned, held)
    if build:
        pool = hero.get("pool_souvenirs")
        available = ([pack.souvenir_name(n) for n in pool] if pool else
                     [n for n, s in pack.souvenirs.items() if hero["id"] in s.get("heroes", [])
                      or (not s.get("heroes") and not profile(s)[1])])
        candidates = [n for n in available if n not in held and n not in state.owned_souvenirs]
        future = recommend_souvenirs(state, pack, candidates, with_partners=False)
        guide["souvenirs"] = [s["name"] for s in future if s["known"] and not s["off_style"]
                              and affinity(build, s["tags"], s["skills"]) > 0][:2]
        guide["ignored"] = [n for n in priorities(state, pack) if n not in held]
    elif hero and held and not status["locked"]:
        # 选卡目标和真正三选一使用相同的排序。只考虑该英雄战报或推荐池里的条目。
        targets = dict.fromkeys([*guide["souvenirs"], *hero.get("popular_souvenirs", []),
                                 *(n for r in status["reports"] for n in r["souvenirs"])])
        candidates = [n for n in targets if n not in held and n not in state.owned_souvenirs]
        future = recommend_souvenirs(state, pack, candidates, with_partners=False)
        guide["souvenirs"] = [s["name"] for s in future if s["known"]][:2]
    guide["game_names"] = {n: pack.souvenirs[n]["game_name"]
                           for n in [*guide["souvenirs"], *state.owned_souvenirs]
                           if pack.souvenirs.get(n, {}).get("game_name")}
    return {
        "guide": guide,
        "hero": ({"id": hero["id"], "name_zh": hero["name_zh"],
                  "tier": hero.get("tier"), "roles": hero.get("roles", [])}
                 if hero else None),
        "talents": talent_plan(hero, talent_points, build["build"] if build else "auto"),
        "data_patch": pack.patch,
        "data_generated_at": pack.generated_at,
        "owned_items": owned,
        "upgrades": other,
        "craft_focus": focus,
        "manual_items": list(state.manual_items or []),
        "route": status,
        "buy_order": buy_order(state, pack, items),
        "owned_augments": list(state.owned_augments or []),
        "items": items,
        "souvenirs": souvenirs,
        "souvenir_compare": comparison,
        "augment_progress": augment_progress(state),
        "augments": recommend_augments(state, pack),
        "team_gaps": team_gaps(state, pack),
        "links": {
            "best_heroes": "https://midwaymadness.org/zh/best-heroes",
            "run_advisor": "https://midwaymadness.org/zh/run-advisor",
            "shuffle_tracker": "https://midwaymadness.org/zh/shuffle-helper",
        },
    }
