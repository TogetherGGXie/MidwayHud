"""纯屏幕识别层：捕获 / ROI 布局 / 模板匹配 / 场景与状态识别。

只读可见画面像素，不读游戏内存、不注入、不改游戏文件。
"""
from .capture import CaptureUnavailable, capture_available, capture_frame
from .collector import ScreenCollector
from .frame import Frame, ImageError, decode_image, load_image
from .layout import ROI, build_layout, default_layout
from .recognize import Observation, ObservationFilter, Recognizer
from .templates import MatchResult, TemplateLibrary

__all__ = [
    "CaptureUnavailable", "capture_available", "capture_frame",
    "ScreenCollector", "Frame", "ImageError", "decode_image", "load_image",
    "ROI", "build_layout", "default_layout",
    "Observation", "ObservationFilter", "Recognizer",
    "MatchResult", "TemplateLibrary",
]
