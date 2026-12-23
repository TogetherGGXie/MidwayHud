# -*- mode: python ; coding: utf-8 -*-
"""MidwayHud 单文件 exe 打包（PyInstaller onefile）。

构建（仓库根目录）：
    pyinstaller packaging/MidwayHud.spec --noconfirm
产物：dist/MidwayHud.exe（Windows）/ dist/MidwayHud（Linux，仅验证用）

设计取舍：
- onefile：双击即用，不用解压目录；代价是启动时解包到临时目录，
  首次启动慢几秒。
- console=True：保留日志与校准 CLI 输出（--check/--capture-sample
  等需要看终端）；悬浮窗与仪表盘照常工作。
- upx=False：UPX 压缩显著增加杀软误报率，宁可文件大一点。
- datas 把 seed.json / index.html 放到与源码相同的包内相对位置
  （midway_hud/data、midway_hud/web），data_pack.SEED_PATH 与
  server.INDEX_HTML 用 __file__ 定位，onefile 下 __file__ 在
  _MEIPASS 解包目录内，映射后可达，无需改代码。
"""
from pathlib import Path

# spec 位于 packaging/，仓库根为其父目录；全部相对计算，不写死绝对路径。
ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = [
    (str(SRC / "midway_hud" / "data" / "seed.json"), "midway_hud/data"),
    (str(SRC / "midway_hud" / "web" / "index.html"), "midway_hud/web"),
    (str(ROOT / "templates" / "README.md"), "templates"),
]
# 内置实机校准模板（templates/<类别>/*.png|bmp|ppm，存在才打包；
# 样本原图不在 templates/ 下，不会误打包）
for _img in sorted((ROOT / "templates").rglob("*")):
    if _img.is_file() and _img.suffix.lower() in (".png", ".bmp", ".ppm"):
        datas.append((str(_img), str(Path("templates") / _img.parent.name)))

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    # tkinter 在 overlay.py 里是函数内延迟导入，显式声明防漏打；
    # 其余均为标准库常规导入，PyInstaller 静态分析可达。
    hiddenimports=["tkinter"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numpy"],  # NumPy 仅源码可选加速，不进 exe（体积）
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MidwayHud",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
