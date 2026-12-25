"""本机高难胜局快照。在游戏目录合并后加载，保留原战报的物品。"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from .crafting import item_price
from .data_pack import DataPack

FILENAME = "community_routes.json"


def _route(pack, hero, row, number, labels):
    pub, difficulty, seconds = row["id"], row["diff"], row["sec"]
    if not (re.fullmatch(r"[a-f0-9]{32}", pub) and
            type(difficulty) is int and difficulty >= 5 and
            type(seconds) is int and seconds > 0):
        raise ValueError("战报编号、难度或时长无效")
    gear = [pack.item_by_internal[key] for key in row["items"]]
    souvenirs = [pack.souvenir_by_internal[key]["name_zh"] for key in row["souvenirs"]]
    augments = [labels[key] for key in row["augments"]]
    if not (4 <= len(gear) <= 6 and len(set(gear)) == len(gear)
            and souvenirs and augments and all(isinstance(a, str) and a for a in augments)):
        raise ValueError(f"战报数据不完整 {pub}")

    # 结算栏没有时间线。显示原始栏位，另按本机价格推算购买清单。
    # 池外可能是散件、活动掉落或特惠，不能让通用模板自动换掉。
    pool = set(hero.get("pool_items", []))
    outside = [name for key, name in zip(row["items"], gear)
               if pool and key not in pool and pack.items[name]["internal"] not in pool]
    order = sorted(gear, key=lambda n: item_price(pack.items[n]) or float("inf"))
    return {
        "name": f"{hero['name_zh']} {number} · {souvenirs[0]} · 难{difficulty}",
        "items": order, "final_items": gear, "outside_pool": outside,
        "souvenirs": souvenirs, "augments": augments,
        "publication": pub, "difficulty": difficulty, "seconds": seconds,
        "ally": bool(row.get("ally")),
    }


def apply_routes(pack: DataPack, snapshot: dict) -> None:
    """完整校验后再切换所有英雄，避免半套数据生效。"""
    if snapshot["schema"] != 1 or set(snapshot["heroes"]) != set(pack.heroes):
        raise ValueError("战报版本或英雄列表不匹配")
    as_of = date.fromisoformat(snapshot["as_of"]).isoformat()
    updates = {}
    for key, hero in pack.heroes.items():
        rows = snapshot["heroes"][key]
        if not isinstance(rows, list) or len(rows) != 5:
            raise ValueError(f"{key} 需要五套路线")
        routes = [_route(pack, hero, row, i, snapshot["labels"])
                  for i, row in enumerate(rows, 1)]
        if (len({r["publication"] for r in routes}) != 5 or
                len({frozenset(r["items"]) for r in routes}) != 5):
            raise ValueError(f"{key} 有重复路线")
        counts = Counter(s for r in routes for s in r["souvenirs"])
        updates[key] = {"routes": routes,
                        "popular_souvenirs": [s for s, _ in counts.most_common(5)]}
    for key, update in updates.items():
        pack.heroes[key].update(update)
    # 模板给出完整内部名，快照只存后缀。保持候选、确认记录与战报同名。
    labels = {"item_dark_carnival_affix_" + k.lower(): v
              for k, v in snapshot["labels"].items() if isinstance(v, str) and v}
    for internal in pack.augment_by_internal:
        if internal.lower() in labels:
            pack.augment_by_internal[internal] = labels[internal.lower()]
    pack.data["community_as_of"] = as_of


def local_pack(data: dict, directory: Path) -> DataPack:
    pack = DataPack(data)
    path = directory / FILENAME
    if path.is_file():
        try:
            apply_routes(pack, json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            pack.data["community_error"] = f"战报加载失败，使用内置路线（{exc}）"
            print("[MidwayHud]", pack.data["community_error"])
    return pack
