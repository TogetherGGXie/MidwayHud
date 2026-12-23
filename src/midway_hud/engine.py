"""推荐引擎：纯函数，输入状态+数据包，输出带理由的排序建议。

原则：数据不足时明说，不装懂；商店随机刷新，装备输出「看到就买」
清单；所有分数可解释（reasons 列表）。
"""
from __future__ import annotations

from .data_pack import DataPack
from .models import RunState


def active_route(state: RunState, hero: dict | None) -> dict | None:
    """当前生效路线：锁定名命中 routes 列表则用它，否则第一条。

    数据结构支持多路线（seed 目前每英雄 1 条「通用路线」），
    锁定名对不上（换英雄/数据更新）时回退第一条，不报错。
    """
    if not hero or not hero.get("routes"):
        return None
    if state.locked_route:
        for route in hero["routes"]:
            if route.get("name") == state.locked_route:
                return route
    return hero["routes"][0]


def route_status(state: RunState, pack: DataPack) -> dict:
    """路线锁定状态 + 自动建议（payload 用）。

    未手动锁定时，若开局纪念品（opening_souvenir 或已拥有首件）
    命中英雄 popular_souvenirs，建议锁定当前路线——只建议、
    不自动锁，仪表盘一键确认。
    """
    hero = pack.hero(state.effective_hero_id)
    route = active_route(state, hero)
    opening = state.opening_souvenir or (
        state.owned_souvenirs[0] if state.owned_souvenirs else "")
    locked = bool(state.locked_route) and route is not None \
        and route.get("name") == state.locked_route
    popular = (hero or {}).get("popular_souvenirs", [])
    suggested = None
    reason = ""
    # 局中换纪念品适配（v0.2.9）：未锁定时，任一已拥有纪念品
    # （含局中新换的）命中热门即建议锁定，理由注明触发的那件；
    # 已锁定时若已拥有纪念品里再无热门（开局件被换掉），提示
    # 可解锁重新评估——只提示，不自动解锁。
    trigger = next((n for n in state.owned_souvenirs if n in popular),
                   opening if opening in popular
                   and not state.owned_souvenirs else "")
    if hero and route and not locked and trigger:
        suggested = route.get("name", "")
        reason = (f"已拥有纪念品「{trigger}」是该英雄热门纪念品，"
                  "建议锁定路线收束推荐")
    warning = ""
    if locked and state.owned_souvenirs and not trigger:
        warning = ("已拥有纪念品中无路线热门件（可能已换掉开局件），"
                   "可按 Ctrl+Alt+L 解锁重新评估")
    return {
        "locked": locked,
        "locked_route": state.locked_route,
        "active_route": route.get("name", "") if route else "",
        "routes": [r.get("name", "") for r in (hero or {}).get("routes", [])],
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


def buy_order(state: RunState, pack: DataPack) -> dict | None:
    hero = pack.hero(state.effective_hero_id)
    route = active_route(state, hero)
    if not route:
        return None
    order = chapter_buy_order(route.get("items", []),
                              owned_item_names(state, pack), state.chapter,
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
    owned = set(owned_item_names(state, pack))
    route_entry = active_route(state, hero)
    route = route_entry["items"] if route_entry else []
    locked = route_status(state, pack)["locked"]
    results = []
    for idx, name in enumerate(route):
        if name in owned:
            continue
        meta = pack.items.get(name, {})
        cost = meta.get("catalog_cost") or meta.get("cost") or 0
        score = 100 - idx * 12
        reasons = [f"路线第 {idx + 1} 件"]
        if locked:
            score += 15
            reasons.append(f"已锁定路线「{route_entry.get('name', '')}」，路线内加权")
        if cost and state.gold is not None:
            if state.gold >= cost:
                score += 18
                reasons.append(f"金币足够（{state.gold} ≥ {cost}），商店刷出立刻买")
            elif state.gold >= cost * 0.6:
                score += 6
                reasons.append(f"还差 {cost - state.gold} 金，优先买它的散件占位")
            else:
                reasons.append(f"还差 {cost - state.gold} 金，先攒钱/买散件")
        elif cost:
            # 金币未知（v0.2.8）：不显示差价、不参与打分，不当 0 金
            reasons.append(f"{cost} 金（金币未知，仪表盘手动填后显示差价）")
        else:
            reasons.append("价格以游戏内为准")
        tags = meta.get("tags", [])
        if state.lives == 0 and "保命" in tags:
            score += 15
            reasons.append("剩余生命为 0，保命装权重上调")
        if state.difficulty >= 5 and "首领" in tags:
            score += 10
            reasons.append("高难度首领战，首领输出权重上调")
        if state.chapter == 1 and idx >= 4:
            score -= 8
            reasons.append("第一章先成型前三件，终局装后置")
        replaced = route_entry.get("replacements", {}).get(name)
        if replaced:
            reasons.append(f"英雄装备池中没有{replaced}，改选{name}")
        parts = [pack.item_name_zh(i) for i in meta.get("recipe", [])]
        on_sale = [part for part in parts if part in state.shop_offers and part not in owned]
        if name in state.shop_offers:
            score += 40
            reasons.insert(0, "商店当前有售")
        elif on_sale:
            score += 14
            reasons.insert(0, "在售散件：" + "、".join(on_sale))
        results.append({"name": name, "score": score, "cost": cost,
                        "reasons": reasons, "tags": tags, "in_route": True})
    # 商店里有、但不在路线上的装备也提示（避免错过限时特惠）；
    # 已锁定路线时降权，避免被路线外装备带偏
    for offer in dict.fromkeys(state.shop_offers):
        if offer not in route and offer not in owned:
            score = 10 if locked else 30
            reason = (f"商店当前有售，但已锁定路线「{route_entry.get('name', '')}」，"
                      "路线外装备降权" if locked
                      else "商店当前有售，但不在本路线内，按需考虑")
            offer_meta = pack.items.get(offer) or {}
            results.append({"name": offer, "score": score, "cost": offer_meta.get("catalog_cost") or offer_meta.get("cost") or 0,
                            "reasons": [reason],
                            "tags": (pack.items.get(offer) or {}).get("tags", []),
                            "in_route": False})
    def priority(item):
        available = item["name"] in state.shop_offers and item["in_route"]
        affordable = state.gold is not None and 0 < item["cost"] <= state.gold
        item["in_shop"] = item["name"] in state.shop_offers
        item["affordable"] = affordable if item["cost"] and state.gold is not None else None
        return (available and affordable, available, item["score"])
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
    """最佳搭档提示（规则来源：seed 共现，v0.2.9）。

    规则：某英雄 popular_souvenirs 同时含本件与另一件，则另一件
    记一次共现；按共现次数排序。无共现返回空，不编造搭档。
    """
    counts: dict[str, int] = {}
    for hero in pack.data["heroes"]:
        popular = hero.get("popular_souvenirs", [])
        if name in popular:
            for other in popular:
                if other != name:
                    counts[other] = counts.get(other, 0) + 1
    return [n for n, _ in sorted(counts.items(),
                                 key=lambda kv: (-kv[1], kv[0]))[:limit]]


def recommend_souvenirs(state: RunState, pack: DataPack,
                        candidates: list[str] | None = None) -> list[dict]:
    hero = pack.hero(state.effective_hero_id)
    names = candidates if candidates is not None else state.souvenir_candidates
    owned_tags: set[str] = set()
    for owned_name in state.owned_souvenirs:
        entry = pack.souvenir(owned_name)
        if entry:
            owned_tags.update(entry.get("tags", []))
    results = []
    for name in names:
        if not name:
            continue  # 未认清卡位（None 占位）不参与打分
        entry = pack.souvenir(name)
        if not entry:
            results.append({"name": name, "score": 40, "known": False,
                            "tier": None, "base_score": None, "tags": [],
                            "partners": souvenir_partners(name, pack),
                            "reasons": ["数据包未收录，给基线分；以游戏内效果为准"]})
            continue
        score = entry.get("base_score", 55)
        reasons = []
        # heroes=seed 人工亲和/专属(+30)；pool_heroes=提取池内可出(+10)
        if hero and hero["id"] in entry.get("heroes", []):
            score += 30
            reasons.append(f"{hero['name_zh']} 热门/专属纪念品")
        elif hero and hero["id"] in entry.get("pool_heroes", []):
            score += 10
            reasons.append(f"在{hero['name_zh']}纪念品池内")
        if hero and entry["name_zh"] in hero.get("popular_souvenirs", []):
            score += 10
            reasons.append("英雄路线热门选择")
            if route_status(state, pack)["locked"]:
                score += 10
                reasons.append(f"已锁定路线「{state.locked_route}」，路线热门纪念品加权")
        elif hero and route_status(state, pack)["locked"]:
            score -= 5
            reasons.append(f"已锁定路线「{state.locked_route}」，非路线热门纪念品降权")
        synergy = owned_tags.intersection(entry.get("tags", []))
        if synergy:
            score += min(18, 6 * len(synergy))
            reasons.append("与已拥有纪念品协同：" + "、".join(sorted(synergy)))
        if state.lives == 0 and "保命" in entry.get("tags", []):
            score += 15
            reasons.append("剩余生命为 0，保命优先")
        if state.difficulty >= 5 and "首领" in entry.get("tags", []):
            score += 8
            reasons.append("高难度首领战加权")
        if entry["name_zh"] in state.owned_souvenirs:
            score -= 25
            reasons.append("已拥有同名纪念品，重复收益递减")
        results.append({"name": entry["name_zh"], "score": score,
                        "known": True,
                        "tier": souvenir_tier(entry.get("base_score")),
                        "base_score": entry.get("base_score"),
                        "tags": entry.get("tags", []),
                        "partners": souvenir_partners(entry["name_zh"], pack),
                        "reasons": reasons or ["通用强度"]})
    results.sort(key=lambda r: -r["score"])
    if results and results[0]["known"]:
        results[0]["pick"] = True
    return results


def recommend_augments(state: RunState, pack: DataPack) -> list[dict]:
    """强化优先级：技能等级（手动补录）越高越优先，大招加权。"""
    results = []
    for ability in state.abilities:
        if ability.level <= 0:
            continue
        score = ability.level * 10 + (25 if ability.ultimate else 0)
        reasons = [f"当前 {ability.level} 级"]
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


def souvenir_compare(state: RunState, pack: DataPack) -> dict:
    """纪念品候选并排对比（v0.2.9）：保留卡位顺序（含未认清
    占位），每张带分数/自有分级/搭档/理由，附识别覆盖率，
    避免「★首选其实是唯一认出的」误导。"""
    candidates = list(state.souvenir_candidates or [])
    scored = {r["name"]: r for r in recommend_souvenirs(state, pack)}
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


def recommend_all(state: RunState, pack: DataPack) -> dict:
    hero = pack.hero(state.effective_hero_id)
    return {
        "hero": ({"id": hero["id"], "name_zh": hero["name_zh"],
                  "tier": hero.get("tier"), "roles": hero.get("roles", [])}
                 if hero else None),
        "data_patch": pack.patch,
        "data_generated_at": pack.generated_at,
        "owned_items": owned_item_names(state, pack),
        "manual_items": list(state.manual_items or []),
        "route": route_status(state, pack),
        "buy_order": buy_order(state, pack),
        "owned_augments": list(state.owned_augments or []),
        "items": recommend_items(state, pack),
        "souvenirs": recommend_souvenirs(state, pack),
        "souvenir_compare": souvenir_compare(state, pack),
        "augment_progress": augment_progress(state),
        "augments": recommend_augments(state, pack),
        "team_gaps": team_gaps(state, pack),
        "links": {
            "best_heroes": "https://midwaymadness.org/zh/best-heroes",
            "run_advisor": "https://midwaymadness.org/zh/run-advisor",
            "shuffle_tracker": "https://midwaymadness.org/zh/shuffle-helper",
        },
    }
