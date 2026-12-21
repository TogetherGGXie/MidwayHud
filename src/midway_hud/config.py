"""本地配置：端口、模板目录、ROI 覆盖、识别阈值、追踪器路径。

配置存放在用户目录，不进仓库。roi_overrides 键为 ROI 名
（见 vision/layout.py），值为 [x, y, w, h] 相对坐标，校准时改这里。
"""
from __future__ import annotations

import json
import os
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
        if self.templates_dir:
            return Path(self.templates_dir)
        local = Path.cwd() / "templates"
        if local.is_dir():
            return local
        return config_dir() / "templates"
