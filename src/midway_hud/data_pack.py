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
        self.souvenirs = {s["name_zh"]: s for s in data["souvenirs"]}
        self.souvenir_by_en = {s["name_en"].lower(): s for s in data["souvenirs"]}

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
        return self.souvenirs.get(name) or self.souvenir_by_en.get(name.strip().lower())

    def search_souvenirs(self, query: str, limit: int = 12) -> list[dict]:
        q = query.strip().lower()
        if not q:
            return list(self.souvenirs.values())[:limit]
        hits = [s for s in self.souvenirs.values()
                if q in s["name_zh"].lower() or q in s["name_en"].lower()]
        return hits[:limit]
