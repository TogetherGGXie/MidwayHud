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
    suggested = None
    if hero and route and not locked and opening \
            and opening in hero.get("popular_souvenirs", []):
        suggested = route.get("name", "")
    return {
        "locked": locked,
        "locked_route": state.locked_route,
        "active_route": route.get("name", "") if route else "",
        "routes": [r.get("name", "") for r in (hero or {}).get("routes", [])],
        "opening_souvenir": opening,
        "suggested_route": suggested,
        "suggested_reason": (f"开局纪念品「{opening}」是该英雄热门纪念品，"
                             "建议锁定路线收束推荐" if suggested else ""),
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
        cost = meta.get("cost") or 0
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
        if name in state.shop_offers:
            score += 40
            reasons.append("商店当前有售")
        results.append({"name": name, "score": score, "cost": cost,
                        "reasons": reasons, "tags": tags, "in_route": True})
    # 商店里有、但不在路线上的装备也提示（避免错过限时特惠）；
    # 已锁定路线时降权，避免被路线外装备带偏
    for offer in state.shop_offers:
        if offer not in route and offer not in owned:
            score = 10 if locked else 30
            reason = (f"商店当前有售，但已锁定路线「{route_entry.get('name', '')}」，"
                      "路线外装备降权" if locked
                      else "商店当前有售，但不在本路线内，按需考虑")
            results.append({"name": offer, "score": score, "cost": (pack.items.get(offer) or {}).get("cost", 0),
                            "reasons": [reason],
                            "tags": (pack.items.get(offer) or {}).get("tags", []),
                            "in_route": False})
    results.sort(key=lambda r: -r["score"])
    return results[:limit]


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
                            "reasons": ["数据包未收录，给基线分；以游戏内效果为准"]})
            continue
        score = entry.get("base_score", 55)
        reasons = []
        if hero and hero["id"] in entry.get("heroes", []):
            score += 30
            reasons.append(f"{hero['name_zh']} 热门/专属纪念品")
        if hero and entry["name_zh"] in hero.get("popular_souvenirs", []):
            score += 10
            reasons.append("社区高难构筑常见选择")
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
                        "known": True, "reasons": reasons or ["通用强度"]})
    results.sort(key=lambda r: -r["score"])
    if results:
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
    roles: set[str] = set()
    for mate in state.teammates:
        hero = pack.hero(mate)
        if hero:
            roles.update(hero.get("roles", []))
    gaps = []
    for needed in ("前排承伤", "首领输出", "清波输出", "辅助续航"):
        if needed not in roles:
            gaps.append(f"队伍缺「{needed}」，选装/纪念品时优先补位")
    return gaps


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
        "augments": recommend_augments(state, pack),
        "team_gaps": team_gaps(state, pack),
        "links": {
            "best_heroes": "https://midwaymadness.org/zh/best-heroes",
            "run_advisor": "https://midwaymadness.org/zh/run-advisor",
            "shuffle_tracker": "https://midwaymadness.org/zh/shuffle-helper",
        },
    }
