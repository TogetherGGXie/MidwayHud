"""定位本机 Dota 2 安装（Steam app 570）。

顺序：配置手动指定 > 注册表 SteamPath > 常见 Steam 目录，
每个 Steam 根再读 libraryfolders.vdf 枚举所有库，
找 steamapps/common/dota 2 beta（或 appmanifest_570.acf 指向
的 installdir）。找不到返回 None 并给出尝试过的路径，
上层明确报错回退 seed，不猜。
"""
from __future__ import annotations

import os
from pathlib import Path

from .kv import KVError, decode_text, parse_kv1

DOTA_APP_ID = "570"
DOTA_DIR_NAMES = ("dota 2 beta", "dota 2")


def _is_dota_root(path: Path) -> bool:
    return (path / "game" / "dota" / "pak01_dir.vpk").is_file() or \
        (path / "game" / "dota").is_dir()


def _clean_path_text(path: str | Path) -> str:
    """去掉粘贴路径时常带的空白与成对引号。"""
    text = str(path).strip()
    while len(text) >= 2 and text[0] == text[-1] \
            and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    return text


def normalize_dota_path(path: str | Path) -> Path | None:
    """把用户给的任意层级路径归一到 dota 2 beta 根目录。"""
    p = Path(_clean_path_text(path)).expanduser()
    candidates = [p, p / "dota 2 beta",
                  p / "steamapps" / "common" / "dota 2 beta",
                  p / "common" / "dota 2 beta"]
    # 给到 game/dota 或 pak 文件时往上找
    if p.name == "pak01_dir.vpk":
        candidates.append(p.parent.parent.parent)
    if p.name == "dota" and p.parent.name == "game":
        candidates.append(p.parent.parent)
    if p.name == "game":
        candidates.append(p.parent)
    for candidate in candidates:
        if _is_dota_root(candidate):
            return candidate
    return None


def _registry_steam_paths() -> list[Path]:
    paths = []
    if os.name != "nt":
        return paths
    try:
        import winreg
    except ImportError:
        return paths
    for hive, key, value in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam",
             "InstallPath")):
        try:
            with winreg.OpenKey(hive, key) as handle:
                raw, _ = winreg.QueryValueEx(handle, value)
            if raw:
                paths.append(Path(str(raw)))
        except OSError:
            continue
    return paths


def _common_steam_paths() -> list[Path]:
    if os.name == "nt":
        roots = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.environ.get("ProgramFiles", r"C:\Program Files")]
        return [Path(r) / "Steam" for r in roots] + \
            [Path(r"C:\Steam"), Path(r"D:\Steam"), Path(r"E:\Steam")]
    home = Path.home()
    return [home / ".steam" / "steam", home / ".local" / "share" / "Steam",
            home / "Library" / "Application Support" / "Steam"]


def steam_libraries(steam_root: Path) -> list[Path]:
    """Steam 根 + libraryfolders.vdf 里登记的所有库。"""
    libraries = [steam_root]
    for vdf in (steam_root / "steamapps" / "libraryfolders.vdf",
                steam_root / "config" / "libraryfolders.vdf"):
        try:
            parsed = parse_kv1(decode_text(vdf.read_bytes()))
        except (OSError, KVError):
            continue
        folders = parsed.get("libraryfolders") or parsed
        if isinstance(folders, dict):
            for value in folders.values():
                if isinstance(value, dict) and value.get("path"):
                    libraries.append(Path(str(value["path"])))
                elif isinstance(value, str) and value:
                    libraries.append(Path(value))
    seen, unique = set(), []
    for lib in libraries:
        key = str(lib).lower()
        if key not in seen:
            seen.add(key)
            unique.append(lib)
    return unique


def _dota_in_library(library: Path) -> Path | None:
    steamapps = library / "steamapps"
    manifest = steamapps / f"appmanifest_{DOTA_APP_ID}.acf"
    if manifest.is_file():
        try:
            parsed = parse_kv1(decode_text(manifest.read_bytes()))
            installdir = (parsed.get("AppState") or {}).get("installdir")
            if installdir:
                root = normalize_dota_path(
                    steamapps / "common" / str(installdir))
                if root:
                    return root
        except (OSError, KVError):
            pass
    for name in DOTA_DIR_NAMES:
        root = normalize_dota_path(steamapps / "common" / name)
        if root:
            return root
    return None


def find_dota_install(manual_path: str = "") -> tuple[Path | None, list[str]]:
    """返回 (dota 根目录或 None, 尝试过的路径说明)。"""
    tried: list[str] = []
    manual_path = _clean_path_text(manual_path)
    if manual_path:
        root = normalize_dota_path(manual_path)
        tried.append(f"手动指定 {manual_path}")
        if root:
            return root, tried
        # 手动给的是 Steam 根时枚举其全部库（含 libraryfolders）
        manual = Path(manual_path).expanduser()
        if manual.is_dir():
            for library in steam_libraries(manual):
                root = _dota_in_library(library)
                if root:
                    return root, tried
        # 手动路径找不到不直接放弃：回退注册表/常见目录自动找
        tried.append("手动指定路径下没有找到 Dota 2，改自动查找")
    roots = _registry_steam_paths() + _common_steam_paths()
    seen = set()
    for steam_root in roots:
        key = str(steam_root).lower()
        if key in seen:
            continue
        seen.add(key)
        if not steam_root.is_dir():
            continue
        tried.append(f"Steam {steam_root}")
        # 手动路径也可能直接是 Steam 根
        direct = _dota_in_library(steam_root)
        if direct:
            return direct, tried
        for library in steam_libraries(steam_root):
            root = _dota_in_library(library)
            if root:
                return root, tried
    return None, tried
