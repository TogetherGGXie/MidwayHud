"""推荐引擎：纯函数，输入状态+数据包，输出带理由的排序建议。

原则：数据不足时明说，不装懂；商店随机刷新，装备输出「看到就买」
清单；所有分数可解释（reasons 列表）。
"""
from __future__ import annotations

from .data_pack import DataPack
from .models import RunState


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
    route = hero["routes"][0]["items"]
    results = []
    for idx, name in enumerate(route):
        if name in owned:
            continue
        meta = pack.items.get(name, {})
        cost = meta.get("cost") or 0
        score = 100 - idx * 12
        reasons = [f"路线第 {idx + 1} 件"]
        if cost:
            if state.gold >= cost:
                score += 18
                reasons.append(f"金币足够（{state.gold} ≥ {cost}），商店刷出立刻买")
            elif state.gold >= cost * 0.6:
                score += 6
                reasons.append(f"还差 {cost - state.gold} 金，优先买它的散件占位")
            else:
                reasons.append(f"还差 {cost - state.gold} 金，先攒钱/买散件")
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
                        "reasons": reasons, "tags": tags})
    # 商店里有、但不在路线上的装备也提示（避免错过限时特惠）
    for offer in state.shop_offers:
        if offer not in route and offer not in owned:
            results.append({"name": offer, "score": 30, "cost": (pack.items.get(offer) or {}).get("cost", 0),
                            "reasons": ["商店当前有售，但不在本路线内，按需考虑"],
                            "tags": (pack.items.get(offer) or {}).get("tags", [])})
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
    tips = [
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
