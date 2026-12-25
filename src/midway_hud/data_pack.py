"""数据包加载：内置 seed / 用户导入 / 授权馈送。

注意：不抓取 midwaymadness.org（其条款禁止自动同步，见
docs/DATA_SOURCES.md）。load_feed 只用于站方书面许可后提供的
JSON 馈送地址，由用户在配置中显式填写，默认关闭。
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

SEED_PATH = Path(__file__).parent / "data" / "seed.json"


class DataPackError(ValueError):
    pass


def validate(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise DataPackError("数据包 schema 不支持（需要 schema=1）")
    heroes = data.get("heroes")
    if not isinstance(heroes, list) or len(heroes) < 1:
        raise DataPackError("数据包缺少 heroes")
    for hero in heroes:
        for key in ("id", "name_zh", "archetype", "routes"):
            if key not in hero:
                raise DataPackError(f"英雄条目缺少 {key}: {hero.get('id', '?')}")
    if not isinstance(data.get("items"), dict):
        raise DataPackError("数据包缺少 items")
    if not isinstance(data.get("souvenirs"), list):
        raise DataPackError("数据包缺少 souvenirs")
    return data


def load_seed() -> dict:
    return validate(json.loads(SEED_PATH.read_text(encoding="utf-8")))


def load_file(path: str | Path) -> dict:
    return validate(json.loads(Path(path).read_text(encoding="utf-8")))


def load_feed(url: str, timeout: float = 10.0) -> dict:
    """从授权馈送地址拉取数据包。仅在用户显式配置后调用。"""
    if not url.startswith("https://"):
        raise DataPackError("授权馈送地址必须是 https")
    request = urllib.request.Request(url, headers={"User-Agent": "MidwayHud/0.2"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return validate(json.loads(response.read().decode("utf-8")))


def merge_catalog(data: dict, catalog: dict,
                  adapt_routes: bool = True) -> dict:
    """把本地提取目录合并进 seed（v0.3.0）。

    策略：seed 保留路线/评分/梯队（自有判断），提取目录补全
    名称/真实价格/配方/英雄池并新增全量条目。价格为 0 的
    路线装被真实价格填充；纪念品中文名补齐时同步改
    popular_souvenirs 引用，避免断链。
    """
    import copy
    merged = copy.deepcopy(data)
    cat_items = catalog.get("items", {}) or {}
    cat_souvenirs = catalog.get("souvenirs", {}) or {}
    cat_augments = catalog.get("augments", {}) or {}
    cat_heroes = catalog.get("heroes", {}) or {}

    # 同名普通物品与活动古董以英雄池中的版本为准，保留两种 ID 的映射。
    pool_ids = {item for hero in cat_heroes.values()
                for item in hero.get("pool_items", [])}
    # 活动散件可能不在成品池，同名中立物品的价格为 0。优先可购买的活动版。
    def preferred_id(key):
        return (key in pool_ids, bool(cat_items[key].get("cost")),
                key.startswith("item_dc_"))

    def display_name(key, record):
        name = record.get("name_zh") or record.get("name_en") or key
        base, _, level = key.rpartition("_")
        if level.isdigit() and base in cat_items and not key.startswith("item_recipe_"):
            original = cat_items[base]
            if name == (original.get("name_zh") or original.get("name_en")):
                return f"{name}（{level}级）"
        if key.startswith("item_recipe_"):
            product = cat_items.get("item_" + key.removeprefix("item_recipe_"), {})
            target = product.get("name_zh") or product.get("name_en")
            if target and (name == target or name == key):
                return f"图纸（{target}）"
        return name

    by_display = {}
    for internal, record in cat_items.items():
        name = display_name(internal, record)
        if name not in by_display or preferred_id(internal) > preferred_id(by_display[name]):
            by_display[name] = internal
    aliases = {}
    # ---- 装备
    by_internal = {meta["internal"]: name
                   for name, meta in merged["items"].items()
                   if meta.get("internal")}
    by_en = {}
    for internal, record in cat_items.items():
        if record.get("name_en"):
            by_en[record["name_en"].lower()] = (internal, record)
    for name, meta in merged["items"].items():
        hit = None
        preferred = by_display.get(name)
        if preferred and (meta.get("internal") not in cat_items or
                          preferred_id(preferred) > preferred_id(meta["internal"])):
            hit = (preferred, cat_items[preferred])
        elif meta.get("internal") in cat_items:
            hit = (meta["internal"], cat_items[meta["internal"]])
        elif name.lower() in by_en:
            hit = by_en[name.lower()]
        else:
            for internal, record in cat_items.items():
                if record.get("name_zh") == name:
                    hit = (internal, record)
                    break
        if hit:
            internal, record = hit
            if meta.get("internal") and meta["internal"] != internal:
                aliases[meta["internal"]] = name
            meta["internal"] = internal
            if record.get("cost"):
                # 保留 seed 的稳定兼容字段，同时记录本机游戏当前价格。
                # 推荐引擎优先使用 catalog_cost，旧数据包仍可继续读取 cost。
                meta["catalog_cost"] = record["cost"]
                if not meta.get("cost"):
                    meta["cost"] = record["cost"]
            if record.get("recipe"):
                meta["recipe"] = record["recipe"]
            if record.get("slots"):
                meta["slots"] = record["slots"]
            by_internal[internal] = name
    for internal, record in cat_items.items():
        if internal in by_internal:
            continue
        display = display_name(internal, record)
        if display in merged["items"]:
            aliases[internal] = display
            continue
        if display in by_display and by_display[display] != internal:
            aliases[internal] = display
            continue
        merged["items"][display] = {
            "internal": internal, "cost": record.get("cost") or 0,
            "tags": [], "recipe": record.get("recipe", []),
            "slots": record.get("slots"),
            "antique": bool(record.get("antique")),
            "source": "catalog",
        }

    merged["item_aliases"] = aliases
    for meta in merged["items"].values():
        internal = meta.get("internal") or ""
        if internal.startswith("item_recipe_"):
            # 图纸本身是购买项，不可再展开为成品的配方。
            meta["recipe"] = []
            continue
        scroll = "item_recipe_" + internal.removeprefix("item_")
        recipe = cat_items.get(scroll, {})
        record = cat_items.get(internal, {})
        source = record if record.get("recipe") else recipe
        if not source.get("recipe"):
            continue
        variants = source.get("recipe_options") or [source["recipe"]]
        options = []
        for parts in variants:
            option = list(parts)
            if recipe.get("cost") and scroll not in option:
                option.append(scroll)
            options.append(option)
        meta["recipe_options"] = options
        meta["recipe"] = options[0]
        # 旧提取器丢星号材料、拼接互斥配方。价格对不上时等待新版重提取。
        if catalog.get("extract_revision") in (1, 2) and record.get("cost"):
            total = sum(cat_items.get(i, {}).get("cost", 0) for i in options[0])
            if total != record["cost"]:
                meta["recipe_incomplete"] = True

    # ---- 纪念品
    rename: dict[str, str] = {}
    existing = {s["name_zh"]: s for s in merged["souvenirs"]}
    existing_en = {s["name_en"].lower(): s for s in merged["souvenirs"]}
    for internal, record in cat_souvenirs.items():
        entry = None
        if record.get("name_zh") in existing:
            entry = existing[record["name_zh"]]
        elif record.get("name_en") and \
                record["name_en"].lower() in existing_en:
            entry = existing_en[record["name_en"].lower()]
        if entry is not None:
            entry["internal"] = internal
            if record.get("name_zh") and record["name_zh"] != entry["name_zh"]:
                entry["game_name"] = record["name_zh"]
            if record.get("heroes"):
                entry["pool_heroes"] = record["heroes"]
            # seed 里中文名缺失（=英文名）时用提取中文名替换
            if record.get("name_zh") and \
                    entry["name_zh"] == entry["name_en"] and \
                    record["name_zh"] != entry["name_zh"]:
                rename[entry["name_zh"]] = record["name_zh"]
                entry["name_zh"] = record["name_zh"]
            continue
        display_zh = record.get("name_zh") or record.get("name_en") \
            or internal
        if display_zh in existing:
            continue
        new_entry = {
            "name_zh": display_zh,
            "name_en": record.get("name_en") or display_zh,
            "internal": internal,
            # heroes=seed 人工亲和/专属；pool_heroes=提取的英雄池内可出
            "heroes": [], "pool_heroes": record.get("heroes", []),
            "tags": [], "base_score": 55, "source": "catalog",
        }
        merged["souvenirs"].append(new_entry)
        existing[display_zh] = new_entry
    if rename:
        for hero in merged["heroes"]:
            hero["popular_souvenirs"] = [
                rename.get(name, name)
                for name in hero.get("popular_souvenirs", [])]

    # ---- 强化（名称映射用，不编造分级）
    # 以内部名为键：中文名可能重名，用显示名作键会互相覆盖丢条目
    augments = {}
    for internal, record in cat_augments.items():
        augments[internal] = {"internal": internal,
                              "name_zh": record.get("name_zh", ""),
                              "name_en": record.get("name_en", ""),
                              "kind": record.get("kind", "affix")}
    merged["augments"] = augments

    # ---- 英雄池
    for hero in merged["heroes"]:
        record = cat_heroes.get(hero["id"])
        if record:
            hero["pool_items"] = record.get("pool_items", [])
            hero["pool_souvenirs"] = record.get("pool_souvenirs", [])
            if adapt_routes and catalog.get("extract_revision", 0) >= 2:
                _adapt_routes(hero, merged["items"])
            if not hero.get("name_en") and record.get("name_en"):
                hero["name_en"] = record["name_en"]
    merged["catalog"] = {
        "extracted_at": catalog.get("extracted_at", ""),
        "pak_mtime": catalog.get("pak_mtime", ""),
        "stats": {k: catalog.get("stats", {}).get(k)
                  for k in ("items", "souvenirs", "augments", "heroes",
                            "icons_total_ok", "pool_status")},
    }
    return validate(merged)


def _adapt_routes(hero, items):
    """仅对可完整替换的路线使用英雄池；缺数据时保留原始路线。"""
    available = set(hero["pool_items"])
    choices = [n for n, m in items.items()
               if m.get("internal") in available and m.get("tags") and m.get("cost")]
    for route in hero["routes"]:
        names = list(route["items"])
        if len(choices) < len(names):
            continue
        replaced = {}
        for index, name in enumerate(names):
            meta = items.get(name, {})
            if not meta.get("internal") or meta["internal"] in available:
                continue
            tags = set(meta.get("tags", []))
            def priority(candidate):
                shared = tags.intersection(items[candidate]["tags"])
                return (len(shared), "保命" in items[candidate]["tags"],
                        -abs(items[candidate]["cost"] - (meta.get("cost") or 0)))
            choice = max((n for n in choices if n not in names), key=priority)
            names[index] = choice
            replaced[choice] = name
        route["items"] = names
        route["replacements"] = replaced


class DataPack:
    """带索引的数据包视图。"""

    def __init__(self, data: dict) -> None:
        self.data = validate(data)
        self.heroes = {h["id"]: h for h in data["heroes"]}
        self.hero_by_zh = {h["name_zh"]: h for h in data["heroes"]}
        self.items = data["items"]
        self.item_by_internal = {
            meta["internal"]: name
            for name, meta in self.items.items() if meta.get("internal")
        }
        self.item_by_internal.update(data.get("item_aliases", {}))
        self.souvenirs = {s["name_zh"]: s for s in data["souvenirs"]}
        self.souvenir_aliases = {s["game_name"]: s for s in data["souvenirs"]
                                 if s.get("game_name")}
        self.souvenir_by_en = {s["name_en"].lower(): s for s in data["souvenirs"]}
        self.souvenir_by_internal = {
            s["internal"]: s for s in data["souvenirs"] if s.get("internal")}
        self.augments = data.get("augments", {}) or {}
        # 键为内部名（v0.3.1 起）；兼容旧格式（键为中文显示名）
        self.augment_by_internal = {}
        for key, meta in self.augments.items():
            internal = meta.get("internal") or key
            display = meta.get("name_zh") \
                or (key if key != internal else "") \
                or meta.get("name_en") or internal
            self.augment_by_internal[internal] = display

    @property
    def patch(self) -> str:
        return self.data.get("patch", "?")

    @property
    def generated_at(self) -> str:
        return self.data.get("generated_at", "?")

    def hero(self, hero_id: str) -> dict | None:
        return self.heroes.get(hero_id) or self.hero_by_zh.get(hero_id)

    def item_name_zh(self, internal: str) -> str | None:
        """模板内部名 -> 中文名；活动后缀 _dc 等做归一化。"""
        if internal in self.item_by_internal:
            return self.item_by_internal[internal]
        base = internal
        for suffix in ("_dc", "_dark_carnival"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
        return self.item_by_internal.get(base)

    def souvenir(self, name: str) -> dict | None:
        return self.souvenirs.get(name) \
            or self.souvenir_aliases.get(name) \
            or self.souvenir_by_en.get(name.strip().lower()) \
            or self.souvenir_by_internal.get(name.strip())

    def souvenir_name(self, name: str) -> str:
        return (self.souvenir(name) or {}).get("name_zh", name)

    def augment_name_zh(self, internal: str) -> str | None:
        return self.augment_by_internal.get(internal)

    def search_souvenirs(self, query: str, limit: int = 12) -> list[dict]:
        q = query.strip().lower()
        if not q:
            return list(self.souvenirs.values())[:limit]
        hits = [s for s in self.souvenirs.values()
                if q in s["name_zh"].lower() or q in s["name_en"].lower()]
        return hits[:limit]
