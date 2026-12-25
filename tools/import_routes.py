"""把本地 Onyu1551 快照转换为个人攻略文件。只读取本地 JSON。"""
import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from midway_hud.community import FILENAME, apply_routes
from midway_hud.config import config_dir
from midway_hud.data_pack import DataPack, load_seed, merge_catalog


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def convert(stats, glossary):
    labels = {}
    for hero in glossary["heroes"]:
        for entry in hero["augments"]:
            effects = "、".join(row["label"] for row in entry["rows"])
            labels[entry["id"].lower()] = f"{entry['ability_cn']} · {effects}"
    for entry in glossary["generic_augments"]:
        labels[entry["id"].lower()] = entry["cn"]
    heroes = {k: v["builds"] for k, v in stats["heroes"].items()}
    used = {a for rows in heroes.values() for row in rows for a in row["augments"]}
    return {
        "schema": 1, "source": "https://github.com/Onyu1551/dota2-midway_helper/tree/data",
        "reports": "https://midwaymadness.org/zh/builds", "glossary": glossary["source"],
        "as_of": stats["meta"]["community"]["as_of"],
        "generated": stats["meta"]["generated"], "heroes": heroes,
        "labels": {a: labels["item_dark_carnival_affix_" + a.lower()] for a in sorted(used)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stats", type=Path)
    parser.add_argument("glossary", type=Path)
    args = parser.parse_args()
    root = config_dir()
    snapshot = convert(read(args.stats), read(args.glossary))
    pack = DataPack(merge_catalog(load_seed(), read(root / "catalog.json")))
    apply_routes(pack, snapshot)
    target = root / FILENAME
    if target.exists():
        backup = target.with_suffix(".json.bak")
        backup.write_bytes(target.read_bytes())
    with NamedTemporaryFile("w", encoding="utf-8", dir=root, delete=False) as out:
        json.dump(snapshot, out, ensure_ascii=False, indent=2)
    Path(out.name).replace(target)
    print(f"{snapshot['as_of']} · {len(pack.heroes)} 位英雄 × 5 套 · {target}")


if __name__ == "__main__":
    main()
