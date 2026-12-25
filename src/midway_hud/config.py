"""本地配置：端口、模板目录、ROI 覆盖、识别阈值、追踪器路径。

配置存放在用户目录，不进仓库。roi_overrides 键为 ROI 名
（见 vision/layout.py），值为 [x, y, w, h] 相对坐标，校准时改这里。
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, asdict, field
from pathlib import Path

DEFAULT_PORT = 41906


def _has_template_images(root: Path) -> bool:
    try:
        return root.is_dir() and any(
            f.suffix.lower() in (".png", ".bmp", ".ppm")
            for f in root.rglob("*") if f.is_file())
    except OSError:
        return False


def config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        return base / "MidwayHud"
    return Path.home() / ".config" / "midway-hud"


@dataclass
class Config:
    port: int = DEFAULT_PORT
    templates_dir: str = ""       # 空=自动找 ./templates 或配置目录/templates
    roi_overrides: dict = field(default_factory=dict)
    match_threshold: float = 0.75
    vote_frames: int = 3
    shuffle_exe: str = ""
    dota_path: str = ""           # 手动指定 Dota 2 目录，空=自动找 Steam 库
    auto_extract: bool = True      # 首次启动自动提取；失败后 24h 退避，可关闭
    adapt_routes: bool = True      # 路线装不在英雄池时自动替换（可关）
    data_feed_url: str = ""       # 授权馈送，默认空=关闭
    compact_hud: bool = True
    overlay_opacity: float = 0.92
    overlay_x: int = 24
    overlay_y: int = 120
    overlay_sizes: dict = field(default_factory=dict)  # 各模式手动调整后的逻辑宽高

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or (config_dir() / "config.json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        # 逐字段类型校验（v0.2.9）：手改 config.json 写错类型
        # （如 port 写成字符串）回退默认，不启动崩
        defaults = cls()
        known = {}
        for k, v in data.items():
            if k not in cls.__dataclass_fields__:
                continue
            cur = getattr(defaults, k)
            if type(v) is type(cur):
                known[k] = v
            elif isinstance(cur, float) and isinstance(v, int) \
                    and not isinstance(v, bool):
                known[k] = float(v)
            elif type(cur) is int and isinstance(v, float) \
                    and v.is_integer():
                known[k] = int(v)
        return cls(**known)

    def save(self, path: Path | None = None) -> Path:
        path = path or (config_dir() / "config.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return path

    def resolve_templates_dir(self) -> Path:
        """模板目录解析顺序：
        1. 配置显式指定 templates_dir；
        2. exe 同目录/templates（PyInstaller frozen 时，用户把模板
           放 exe 旁边即可；但空目录不算，避免遮蔽内置模板）；
        3. exe 内置 templates（_MEIPASS，v0.2.3 起自带实机模板）；
        4. 当前工作目录/templates（源码运行，仓库根启动）；
        5. 配置目录/templates（兜底，校准工具可往里写）。
        """
        if self.templates_dir:
            return Path(self.templates_dir)
        if getattr(sys, "frozen", False):
            exe_local = Path(sys.executable).resolve().parent / "templates"
            if _has_template_images(exe_local):
                return exe_local
            builtin = Path(getattr(sys, "_MEIPASS", "")) / "templates"
            if _has_template_images(builtin):
                return builtin
        local = Path.cwd() / "templates"
        if local.is_dir():
            return local
        return config_dir() / "templates"

    def resolve_samples_dir(self) -> Path:
        """校准样本目录：exe 同目录/samples（frozen），否则 cwd/samples。

        与 templates 同放一处，用户把整个 samples 文件夹发回即可，
        不需要知道配置目录在哪。目录在保存时才创建。
        """
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent / "samples"
        return Path.cwd() / "samples"
