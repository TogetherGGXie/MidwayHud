"""从用户本机 Dota 2 文件提取全量目录 + 图标模板。

只读用户自己的游戏安装：VPK 索引按需读文件 + 松散文件兜底，
产物 catalog.json 与 templates_extract/ 落配置目录，不进仓库、
不随 Release 分发。找不到/解析失败的文件逐项计数报告，
目录能补多少补多少，剩余回退 seed。
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from .kv import KVError, decode_text, localization_tokens, parse_any_text
from .kv3 import KV3Error, parse_compiled_kv3
from .vpk import VPK, VPKError
from .vtex import VTexError, decode_vtex

CATALOG_SCHEMA = 1
EXTRACT_REVISION = 4
_HERO_RE = re.compile(r"^npc_dota_hero_[a-z0-9_]+$")
_INTERNAL_RE = re.compile(r"^[a-z][a-z0-9_]{2,}$")
_MAX_TEXT_BYTES = 96 * 1024 * 1024


class ExtractError(ValueError):
    pass


# ------------------------------------------------------------ 文件来源

class _Sources:
    """统一文件索引：path(小写) -> 读取函数。addon 覆盖 base，
    松散文件覆盖 VPK（与游戏加载顺序一致）。"""

    def __init__(self):
        self._readers: dict[str, object] = {}
        self.origins: list[str] = []

    def add_vpk(self, pak_path: Path) -> str | None:
        try:
            vpk = VPK(pak_path)
        except VPKError as exc:
            return str(exc)
        for path in vpk.paths():
            self._readers[path] = (vpk, path)
        self.origins.append(f"{pak_path}（{len(vpk)} 文件）")
        return None

    def add_loose(self, root: Path, prefix: str) -> None:
        if not root.is_dir():
            return
        count = 0
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                full = Path(dirpath) / name
                rel = full.relative_to(root).as_posix().lower()
                self._readers[f"{prefix}/{rel}"] = (None, full)
                count += 1
        if count:
            self.origins.append(f"松散文件 {root}（{count}）")

    def read(self, path: str) -> bytes:
        kind, ref = self._readers[path]
        if kind is None:
            return Path(ref).read_bytes()
        return kind.read(ref)

    def paths(self) -> list[str]:
        return list(self._readers)

    def by_basename(self) -> dict[str, list[str]]:
        index: dict[str, list[str]] = {}
        for path in self._readers:
            index.setdefault(path.rsplit("/", 1)[-1], []).append(path)
        for paths in index.values():
            paths.sort(key=lambda p: (0 if "dark_carnival" in p else 1, p))
        return index


def _collect_sources(dota_root: Path) -> tuple[_Sources, list[str]]:
    sources = _Sources()
    errors = []
    pak_candidates = [dota_root / "game" / "dota" / "pak01_dir.vpk"]
    addons = dota_root / "game" / "dota_addons"
    if addons.is_dir():
        pak_candidates += sorted(addons.glob("*/pak01_dir.vpk"))
    game = dota_root / "game"
    if game.is_dir():
        for pak in sorted(game.glob("*/pak01_dir.vpk")):
            if pak not in pak_candidates:
                pak_candidates.append(pak)
    for pak in pak_candidates:
        if pak.is_file():
            error = sources.add_vpk(pak)
            if error:
                errors.append(error)
    sources.add_loose(addons, "dota_addons")
    sources.add_loose(dota_root / "game" / "dota" / "scripts",
                      "scripts")
    sources.add_loose(dota_root / "game" / "dota" / "resource",
                      "resource")
    return sources, errors


# ------------------------------------------------------------ 字段抽取

def _as_int(value) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _first_int(entry: dict, keys: tuple[str, ...]) -> int | None:
    lowered = {k.lower(): v for k, v in entry.items()}
    for key in keys:
        if key in lowered:
            value = _as_int(lowered[key])
            if value is not None:
                return value
    return None


def _recipe_options(entry: dict) -> list[list[str]]:
    """ItemRequirements 每个编号是一种配方。星号是物品标记，重复项表示数量。"""
    lowered = {k.lower(): v for k, v in entry.items()}
    for key in ("itemrequirements", "itemcomponents", "components",
                "recipe", "itemrecipe"):
        value = lowered.get(key)
        groups = value.values() if isinstance(value, dict) else [value]
        options = []
        for group in groups:
            parts = group if isinstance(group, list) else [group]
            names = [token.strip().rstrip("*") for part in parts if isinstance(part, str)
                     for token in re.split(r"[;,]", part) if token.strip()]
            if names and all(_INTERNAL_RE.fullmatch(n) for n in names):
                options.append(names)
        if options:
            return options
    return []


def _slots(entry: dict) -> int | None:
    for key, value in entry.items():
        low = key.lower()
        if ("socket" in low or "slot" in low) and "augment" in low \
                or low in ("augmentslots", "socketcount", "slotcount"):
            parsed = _as_int(value)
            if parsed is not None:
                return parsed
    return None


def _entry_name_tokens(internal: str, entry: dict) -> list[str]:
    tokens = [f"DOTA_Tooltip_ability_{internal}",
              f"DOTA_Tooltip_ability_{internal}:n",
              f"DOTA_Tooltip_item_{internal}", internal,
              f"dark_carnival_{internal}"]
    for key in ("name", "Name", "ItemName", "AbilityName", "display_name"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            tokens.append(value.lstrip("#"))
    return tokens


def _lookup_name(internal: str, entry: dict,
                 tokens_en: dict, tokens_zh: dict) -> tuple[str, str]:
    name_en = name_zh = ""
    for token in _entry_name_tokens(internal, entry):
        if not name_en:
            name_en = tokens_en.get(token) or tokens_en.get(token.lower(), "")
        if not name_zh:
            name_zh = tokens_zh.get(token) or tokens_zh.get(token.lower(), "")
        if name_en and name_zh:
            break
    # entry 里直接写的英文名（非 token 引用）
    if not name_en:
        for key in ("name", "Name", "ItemName"):
            value = entry.get(key)
            if isinstance(value, str) and value and not value.startswith("#") \
                    and "_" not in value:
                name_en = value
                break
    return name_en, name_zh


def _unwrap_entries(parsed) -> dict[str, dict]:
    """定义文件根结构容错：{包装层: {internal: {...}}} 或直接一层。"""
    if not isinstance(parsed, dict):
        return {}
    dict_values = {k: v for k, v in parsed.items() if isinstance(v, dict)}
    if not dict_values:
        return {}
    # 若根下只有一个大包装（键名不是内部名，如 DOTAAbilities）且
    # 其子项为 dict，剥一层
    if len(dict_values) == 1:
        wrapper, inner = next(iter(dict_values.items()))
        inner_dicts = {k: v for k, v in inner.items()
                       if isinstance(v, dict)}
        if inner_dicts and not _INTERNAL_RE.match(wrapper):
            return inner_dicts
    return dict_values


# ------------------------------------------------------------ 英雄池

def _pool_from_structure(node, pool: dict, hero_ctx: str | None = None):
    if isinstance(node, dict):
        hero = hero_ctx
        # 当前游戏版本的 item pool 使用 m_sHeroName，旧版本和测试
        # 数据则使用 hero/HeroName 等字段。两类都要保留上下文，
        # 否则真实安装只能提取出少数以英雄 ID 作为键的条目。
        for key in ("hero", "Hero", "hero_name", "HeroName", "m_hero",
                    "m_sHeroName"):
            value = node.get(key)
            if isinstance(value, str) and _HERO_RE.match(value):
                hero = value
        for key, value in node.items():
            if _HERO_RE.match(str(key)):
                _pool_from_structure(value, pool, str(key))
            else:
                _pool_from_structure(value, pool, hero)
    elif isinstance(node, list):
        for item in node:
            _pool_from_structure(item, pool, hero_ctx)
    elif isinstance(node, str) and hero_ctx:
        if node.startswith("item_") and _INTERNAL_RE.match(node):
            pool.setdefault(hero_ctx, set()).add(node)


def _pool_string_scan(data: bytes) -> dict[str, set]:
    text = data.decode("utf-8", errors="ignore")
    heroes = set(re.findall(r"npc_dota_hero_[a-z0-9_]+", text))
    return {hero: set() for hero in heroes}


# ------------------------------------------------------------ 主流程

def run_extraction(dota_root: str | Path, out_dir: str | Path,
                   progress=None) -> dict:
    """提取目录+图标到 out_dir，返回 stats。失败抛 ExtractError。"""
    dota_root = Path(dota_root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def report(stage: str, message: str, done=0, total=0):
        if progress:
            progress(stage, message, done, total)

    report("scan", f"扫描 {dota_root} 的 VPK 索引…")
    sources, source_errors = _collect_sources(dota_root)
    if not sources.paths():
        raise ExtractError(
            f"{dota_root} 下没找到 pak01_dir.vpk 或松散游戏文件，"
            "确认路径是 dota 2 beta 目录")
    by_base = sources.by_basename()
    stats: dict = {
        "sources": sources.origins,
        "source_errors": source_errors,
        "indexed_files": len(sources.paths()),
        "files_parsed": [], "files_failed": [],
    }

    def read_preferred(basenames: list[str]) -> list[tuple[str, bytes]]:
        found = []
        seen_paths = set()
        for base in basenames:
            for path in by_base.get(base, []):
                if path in seen_paths:
                    continue
                seen_paths.add(path)
                try:
                    data = sources.read(path)
                except (OSError, VPKError) as exc:
                    stats["files_failed"].append(f"{path}: {exc}")
                    continue
                if len(data) > _MAX_TEXT_BYTES:
                    stats["files_failed"].append(f"{path}: 文件过大跳过")
                    continue
                found.append((path, data))
        return found

    # ---- 本地化
    report("localization", "解析本地化文本（中英文名）…")
    tokens_en: dict[str, str] = {}
    tokens_zh: dict[str, str] = {}
    loc_bases = [b for b in by_base
                 if b.endswith(".txt")
                 and ("english" in b or "schinese" in b)
                 and ("addon" in b or "dota" in b
                      or "dark_carnival" in b
                      or b.startswith(("abilities_", "items_")))]
    # 活动名优先：dark_carnival/addon 先读、setdefault 先到先得，
    # abilities/dota/items 只补缺，不覆盖活动内的改名。
    def _loc_priority(base: str) -> tuple[int, str]:
        if "dark_carnival" in base:
            return (0, base)
        if "addon" in base:
            return (1, base)
        return (2, base)
    for path, data in read_preferred(sorted(loc_bases,
                                            key=_loc_priority)):
        try:
            tokens = localization_tokens(data)
        except KVError as exc:
            stats["files_failed"].append(f"{path}: {exc}")
            continue
        if not tokens:
            continue
        stats["files_parsed"].append(path)
        target = tokens_zh if "schinese" in path else tokens_en
        for key, value in tokens.items():
            target.setdefault(key, value)
            target.setdefault(key.lower(), value)
    stats["tokens_en"] = len(tokens_en)
    stats["tokens_zh"] = len(tokens_zh)

    # ---- 定义文件
    report("definitions", "解析装备/纪念品/强化定义…")
    items: dict[str, dict] = {}
    souvenirs: dict[str, dict] = {}
    augments: dict[str, dict] = {}
    definition_bases = sorted(
        b for b in by_base
        if b.endswith(".txt") and (
            b.startswith("npc_items") or b in ("items.txt",)
            or "affix" in b or b == "custom.txt"))
    for path, data in read_preferred(definition_bases):
        if "itembuilds/" in path or (path.startswith("dota_addons/")
                                      and not path.startswith("dota_addons/dark_carnival/")):
            continue
        base = path.rsplit("/", 1)[-1]
        try:
            parsed = parse_any_text(data)
        except KVError as exc:
            stats["files_failed"].append(f"{path}: {exc}")
            continue
        entries = _unwrap_entries(parsed)
        if not entries:
            continue
        stats["files_parsed"].append(path)
        is_affix_file = "affix" in base
        for internal, entry in entries.items():
            if not _INTERNAL_RE.match(internal):
                continue
            name_en, name_zh = _lookup_name(internal, entry,
                                            tokens_en, tokens_zh)
            record = {"internal": internal, "name_en": name_en,
                      "name_zh": name_zh, "source_file": path}
            if is_affix_file or "affix" in internal:
                record["kind"] = "souvenir_affix" \
                    if "souvenir" in base or "souvenir" in internal \
                    else "affix"
                augments.setdefault(internal, record)
            elif internal.startswith("item_dark_carnival_relic_"):
                record["heroes"] = []
                souvenirs.setdefault(internal, record)
            elif internal.startswith("item_"):
                record["cost"] = _first_int(
                    entry, ("itemcost", "cost", "itemprice", "price")) or 0
                options = _recipe_options(entry)
                record["recipe"] = options[0] if options else []
                if len(options) > 1:
                    record["recipe_options"] = options
                record["slots"] = _slots(entry)
                record["antique"] = "dark_carnival" in internal
                old = items.get(internal)
                if old is None or (not old.get("cost")
                                   and record["cost"]):
                    items[internal] = record
            elif base == "custom.txt" and any(
                    mark in internal for mark in
                    ("dark_carnival", "relic", "souvenir", "affix")):
                record["kind"] = "ability"
                augments.setdefault(internal, record)

    # ---- 英雄池（.vdata 编译 KV3）
    report("pool", "解析英雄池（item_pool vdata）…")
    pool: dict[str, set] = {}
    pool_status = "not_found"
    pool_bases = sorted(
        b for b in by_base
        if "item_pool" in b
        and (b.endswith(".vdata") or b.endswith(".vdata_c")))
    for path, data in read_preferred(pool_bases):
        try:
            parsed = parse_compiled_kv3(data)
        except KV3Error as exc:
            stats["files_failed"].append(f"{path}: KV3 {exc}")
            scanned = _pool_string_scan(data)
            if scanned and pool_status == "not_found":
                pool = scanned
                pool_status = "string_scan_fallback"
            continue
        stats["files_parsed"].append(path)
        before = sum(len(v) for v in pool.values())
        _pool_from_structure(parsed, pool)
        if sum(len(v) for v in pool.values()) > before:
            pool_status = "kv3_parsed"
    heroes: dict[str, dict] = {}
    for hero, members in pool.items():
        name_en = tokens_en.get(hero) or tokens_en.get(hero.lower(), "")
        name_zh = tokens_zh.get(hero) or tokens_zh.get(hero.lower(), "")
        heroes[hero] = {
            "internal": hero, "name_en": name_en, "name_zh": name_zh,
            "pool_items": sorted(m for m in members
                                 if m not in souvenirs),
            "pool_souvenirs": sorted(m for m in members
                                     if m in souvenirs),
        }
        for member in members:
            if member in souvenirs and \
                    hero not in souvenirs[member]["heroes"]:
                souvenirs[member]["heroes"].append(hero)
    stats["pool_status"] = pool_status
    stats["pool_heroes"] = len(heroes)
    stats["pool_entries"] = sum(len(v) for v in pool.values())

    if not (items or souvenirs or augments or heroes):
        raise ExtractError("未找到可用游戏数据，请检查游戏目录或更新 Dota 2")
    # ---- 图标模板（失败不拖垮目录：catalog 照常落盘）
    report("icons", "提取图标模板…")
    try:
        icon_stats = _extract_icons(sources, by_base, items, souvenirs,
                                    augments, heroes, out_dir, report)
    except Exception as exc:  # 图标阶段整体异常也保目录
        icon_stats = {"icons_ok": {}, "icons_failed": {},
                      "icons_total_ok": 0, "icon_formats": {},
                      "icon_fail_reasons": {f"图标阶段失败: {exc}"[:60]: 1},
                      "templates_dir": str(out_dir / "templates_extract")}
        stats["icon_stage_error"] = str(exc)
    stats.update(icon_stats)
    stats["items"] = len(items)
    stats["souvenirs"] = len(souvenirs)
    stats["augments"] = len(augments)
    stats["heroes"] = len(heroes)
    stats["items_with_cost"] = sum(1 for i in items.values()
                                   if i.get("cost"))
    stats["named_zh"] = sum(
        1 for group in (items, souvenirs, augments)
        for record in group.values() if record.get("name_zh"))

    pak = dota_root / "game" / "dota" / "pak01_dir.vpk"
    catalog = {
        "schema": CATALOG_SCHEMA, "extract_revision": EXTRACT_REVISION,
        "extracted_at": datetime.now().isoformat(timespec="seconds"),
        "dota_root": str(dota_root),
        "pak_mtime": (datetime.fromtimestamp(pak.stat().st_mtime)
                      .isoformat(timespec="seconds")
                      if pak.is_file() else ""),
        "stats": stats,
        "items": items, "souvenirs": souvenirs,
        "augments": augments, "heroes": heroes,
    }
    tmp = out_dir / "catalog.json.tmp"
    tmp.write_text(json.dumps(catalog, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(out_dir / "catalog.json")
    report("done", "提取完成")
    return stats


# 英文名 slug 猜的文件名只认这些目录，避免撞上同名肖像/背景图
_SLUG_DIRS = {"items", "spellicons", "dark_carnival"}


def _icon_candidates(internal: str,
                     name_en: str) -> list[tuple[str, bool]]:
    """候选图标文件名 (basename, 是否 slug 猜测)。"""
    short = internal[5:] if internal.startswith("item_") else internal
    stems = [(internal, False), (short, False)]
    if name_en:
        slug = re.sub(r"[^a-z0-9]+", "_", name_en.lower()).strip("_")
        if slug:
            stems.append((slug, True))
    bases: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for stem, is_slug in stems:
        for base in (f"{stem}_png.vtex_c", f"{stem}.vtex_c"):
            if base not in seen:
                seen.add(base)
                bases.append((base, is_slug))
    return bases


def _hero_abilities(sources, by_base, heroes):
    """用第一技能图标核对底栏选中的英雄，文件名仍用英雄 ID。"""
    abilities = {}
    for hero in heroes:
        path = f"scripts/npc/heroes/{hero}.txt"
        if path not in by_base.get(f"{hero}.txt", ()):
            continue
        try:
            data = parse_any_text(sources.read(path))
            ability = data["DOTAHeroes"][hero]["Ability1"]
        except (KVError, KeyError, TypeError, OSError, VPKError):
            continue
        if isinstance(ability, str) and _INTERNAL_RE.fullmatch(ability):
            abilities[hero] = {"ability": ability}
    return abilities


def _extract_icons(sources, by_base, items, souvenirs, augments,
                   heroes, out_dir: Path, report) -> dict:
    templates_root = out_dir / "templates_extract"
    groups = (("items", items), ("souvenirs", souvenirs),
              ("augments", augments), ("heroes", heroes),
              ("hero_abilities", _hero_abilities(sources, by_base, heroes)))
    total = sum(len(group) for _name, group in groups)
    done = 0
    ok = Counter()
    failed = Counter()
    formats = Counter()
    fail_reasons: Counter = Counter()
    aliases: dict[str, str] = {}
    manifest = []
    for category, group in groups:
        folder = templates_root / category
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            failed[category] += len(group)
            fail_reasons[f"模板目录不可写: {exc}"[:60]] += len(group)
            done += len(group)
            continue
        for internal, record in group.items():
            done += 1
            if done % 50 == 0:
                report("icons", f"图标 {done}/{total}", done, total)
            # 单个图标任何异常只计数，不中断其余图标与 catalog 落盘
            try:
                candidates: list[str] = []
                for base, is_slug in _icon_candidates(
                        record.get("ability", internal), record.get("name_en", "")):
                    for path in by_base.get(base, []):
                        if category == "hero_abilities" and not path.startswith(
                                "panorama/images/spellicons/"):
                            continue
                        if category == "items" and "/econ/" in path:
                            continue  # 同名英雄饰品不属于装备栏
                        if is_slug and not (
                                set(path.split("/")[:-1]) & _SLUG_DIRS):
                            continue
                        if path not in candidates:
                            candidates.append(path)
                if not candidates:
                    failed[category] += 1
                    fail_reasons["未找到图标文件"] += 1
                    continue
                candidates.sort(key=lambda p: (
                    0 if category in ("heroes", "items") and
                    p.rsplit("/", 1)[0] == f"panorama/images/{category}" else 1,
                    0 if "panorama/images" in p else 1,
                    0 if category.rstrip("s") in p
                    or "dark_carnival" in p else 1, p))
                decoded = None
                last_error = ""
                for path in candidates:  # 全部候选都试，不截断
                    try:
                        frame, fmt = decode_vtex(sources.read(path))
                        decoded = (frame, fmt, path)
                        break
                    except (VTexError, OSError, VPKError) as exc:
                        last_error = str(exc)
                        if isinstance(exc, VTexError) \
                                and exc.format_name:
                            formats[exc.format_name] += 1
                if decoded is None:
                    failed[category] += 1
                    fail_reasons[last_error[:60] or "解码失败"] += 1
                    continue
                frame, fmt, path = decoded
                if frame.width > 256 or frame.height > 256:
                    scale = 256 / max(frame.width, frame.height)
                    frame = frame.resize(
                        max(1, int(frame.width * scale)),
                        max(1, int(frame.height * scale)))
                frame.save_png(folder / f"{internal}.png")
                manifest.append(f"{category}/{internal}.png")
                formats[fmt] += 1
                record["icon"] = path
                ok[category] += 1
                if category in ("souvenirs", "augments") \
                        and record.get("name_zh"):
                    aliases[internal] = record["name_zh"]
            except Exception as exc:
                failed[category] += 1
                fail_reasons[f"{type(exc).__name__}: {exc}"[:60]] += 1
    try:
        (templates_root / "manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8")
    except OSError as exc:
        fail_reasons[f"manifest.json 写入失败: {exc}"[:60]] += 1
    try:
        (templates_root / "aliases.json").write_text(
            json.dumps(aliases, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError as exc:
        fail_reasons[f"aliases.json 写入失败: {exc}"[:60]] += 1
    return {
        "icons_ok": dict(ok), "icons_failed": dict(failed),
        "icons_total_ok": sum(ok.values()),
        "icon_formats": dict(formats),
        "icon_fail_reasons": dict(fail_reasons.most_common(8)),
        "templates_dir": str(templates_root),
    }


def load_catalog(path: str | Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != CATALOG_SCHEMA:
        return None
    return data


def catalog_status(out_dir: str | Path) -> dict:
    catalog = load_catalog(Path(out_dir) / "catalog.json")
    if catalog is None:
        return {"has_catalog": False}
    stats = catalog.get("stats", {})
    return {
        "has_catalog": True,
        "extract_revision": catalog.get("extract_revision", 1),
        "extracted_at": catalog.get("extracted_at", ""),
        "pak_mtime": catalog.get("pak_mtime", ""),
        "items": stats.get("items", 0),
        "souvenirs": stats.get("souvenirs", 0),
        "augments": stats.get("augments", 0),
        "heroes": stats.get("heroes", 0),
        "icons_total_ok": stats.get("icons_total_ok", 0),
        "pool_status": stats.get("pool_status", ""),
    }
