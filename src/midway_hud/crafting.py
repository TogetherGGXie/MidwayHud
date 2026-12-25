"""按单件目标展开合成树。每条可选路径独立消耗一份装备栏快照。"""
from __future__ import annotations

from collections import Counter
from itertools import islice

from .data_pack import DataPack
from .models import RunState


def item_price(meta: dict) -> int | None:
    return meta.get("catalog_cost") or meta.get("cost") or None


def _variants(pack, name, stock, ancestors=()):
    """逐个尝试互斥配方，兄弟节点共享余量。已合成的中间件不再拆开。"""
    meta = pack.items.get(name, {})
    node = {"name": name, "price": item_price(meta), "owned": stock[name] > 0,
            "scroll": (meta.get("internal") or "").startswith("item_recipe_"),
            "parts": [], "options": []}
    if node["owned"]:
        rest = stock.copy()
        rest[name] -= 1
        yield node, rest
        return
    if name in ancestors or len(ancestors) >= 12 or meta.get("recipe_incomplete"):
        return
    choices = meta.get("recipe_options") or ([meta["recipe"]] if meta.get("recipe") else [])
    if not choices or node["scroll"]:
        yield node, stock
        return
    options = [[pack.item_name_zh(k) or k for k in parts] for parts in choices if parts]
    if len(options) > 1:
        node["options"] = options

    def expand(parts, index, remaining, done):
        if index == len(parts):
            yield dict(node, parts=done), remaining
            return
        for child, rest in _variants(pack, parts[index], remaining, ancestors + (name,)):
            yield from expand(parts, index + 1, rest, done + [child])

    for parts in options:
        if len(parts) <= 32:
            yield from expand(parts, 0, stock, [])


def _walk(node):
    yield node
    for part in node["parts"]:
        yield from _walk(part)


def _summarize(root, offers, gold):
    used = Counter()
    missing = Counter()
    purchases = {}
    prices = {}
    for node in reversed(list(_walk(root))):
        name = node["name"]
        parts = node["parts"]
        prices[name] = node["price"]
        if node["owned"]:
            used[name] += 1
            node["remaining"] = 0
        elif not parts:
            missing[name] += 1
            node["remaining"] = node["price"]
        else:
            costs = [p["remaining"] for p in parts]
            node["remaining"] = sum(costs) if None not in costs else None
        node["in_shop"] = name in offers
        if node is root or node["owned"] or node["remaining"] == 0:
            continue
        # 合成中间件只有在架上才当成直购目标，避免重复购买它的下级材料。
        if not parts or node["in_shop"]:
            purchases[name] = {"name": name, "cost": node["price"],
                               "in_shop": node["in_shop"], "scroll": node["scroll"]}

    def priority(part):
        cost = part["cost"]
        affordable = cost is not None and gold is not None and cost <= gold
        return (not (part["in_shop"] and affordable), not part["in_shop"],
                not affordable, part["scroll"], cost is None, cost or 0)

    def counts(group):
        return [{"name": n, "count": group[n], "price": prices[n], "in_shop": n in offers}
                for n in reversed(group)]

    cost = root["remaining"]
    # 部分活动装备标价与材料合计不一致，费用只按缺件列表估算。
    mismatch = any(
        n["parts"] and n["price"] and all(c["price"] for c in n["parts"])
        and sum(c["price"] for c in n["parts"]) != n["price"] for n in _walk(root))
    next_part = min(purchases.values(), key=priority, default=None)
    return {"name": root["name"], "parts": root["parts"], "options": root["options"],
            "price": root["price"], "owned": root["owned"], "estimate": mismatch,
            "used": counts(used), "missing": counts(missing),
            "remaining": cost, "ready": not missing and not root["owned"],
            "shortfall": max(0, cost - gold) if cost is not None and gold is not None else None,
            "next": next_part}


def craft_plan(pack: DataPack, name: str, owned: list[str], state: RunState) -> dict | None:
    """返回最省补购费用的方案，价格未知不等于免费。"""
    meta = pack.items.get(name, {})
    if not (meta.get("recipe") or meta.get("recipe_options")):
        return None
    stock = Counter(owned)
    offers = set(state.shop_offers)

    def rank(plan):
        price = plan["remaining"]
        return (price is None, price or 0, -sum(p["count"] for p in plan["used"]),
                not (plan["next"] or {}).get("in_shop"), len(plan["missing"]))

    # 限制自定义包的组合数，本机配方最多仅有少量分支。
    plans = (_summarize(root, offers, state.gold) for root, _ in
             islice(_variants(pack, name, stock), 128))
    plan = min(plans, key=rank, default=None)
    if plan and plan["owned"]:
        # 已拥有的成品仍可查原始配方，查询不再消耗当前装备栏。
        reference = craft_plan(pack, name, [], RunState())
        if reference:
            plan["options"] = reference["options"] or [
                [part["name"] for part in reference["parts"]]]
            plan["parts"] = reference["parts"]
    return plan


def upgrades(pack, state, owned, items):
    """从当前材料反查英雄池里的其它成品，每个目标独立比较，不累加。"""
    if not owned:
        return []
    hero = pack.hero(state.effective_hero_id) or {}
    pool = hero.get("pool_items") or []
    candidates = (dict.fromkeys(pack.item_name_zh(k) for k in pool) if pool else pack.items)
    shown = {item["name"] for item in items if item["in_route"]}
    result = []
    for name in candidates:
        if not name or name in owned or name in shown:
            continue
        plan = craft_plan(pack, name, owned, state)
        if plan and plan["used"]:
            result.append({k: plan[k] for k in
                           ("name", "used", "remaining", "ready", "shortfall", "next")})
    result.sort(key=lambda p: (p["remaining"] is None, p["remaining"] or 0, p["name"]))
    return result
