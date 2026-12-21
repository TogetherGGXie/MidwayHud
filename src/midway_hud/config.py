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
    data_feed_url: str = ""       # 授权馈送，默认空=关闭
    overlay_opacity: float = 0.92
    overlay_x: int = 24
    overlay_y: int = 120

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or (config_dir() / "config.json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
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
           放 exe 旁边即可，双击运行 cwd 不可控，不能依赖 cwd）；
        3. 当前工作目录/templates（源码运行，仓库根启动）；
        4. 配置目录/templates（兜底，校准工具可往里写）。
        """
        if self.templates_dir:
            return Path(self.templates_dir)
        if getattr(sys, "frozen", False):
            exe_local = Path(sys.executable).resolve().parent / "templates"
            if exe_local.is_dir():
                return exe_local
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
