# -*- mode: python ; coding: utf-8 -*-
"""MidwayHud 单文件 exe 打包（PyInstaller onefile）。

构建（仓库根目录）：
    pyinstaller packaging/MidwayHud.spec --noconfirm
产物：dist/MidwayHud.exe（Windows）/ dist/MidwayHud（Linux，仅验证用）

设计取舍：
- onefile：双击即用，不用解压目录；代价是启动时解包到临时目录，
  首次启动慢几秒。
- Windows GUI 子系统：双击只显示悬浮窗，日志由 entry.py 写入用户目录。
- upx=False：UPX 压缩显著增加杀软误报率，宁可文件大一点。
- datas 把 seed.json / index.html 放到与源码相同的包内相对位置
  （midway_hud/data、midway_hud/web），data_pack.SEED_PATH 与
  server.INDEX_HTML 用 __file__ 定位，onefile 下 __file__ 在
  _MEIPASS 解包目录内，映射后可达，无需改代码。
"""
from pathlib import Path
from PyInstaller.compat import is_win

# spec 位于 packaging/，仓库根为其父目录；全部相对计算，不写死绝对路径。
ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = [
    (str(SRC / "midway_hud" / "data" / "seed.json"), "midway_hud/data"),
    (str(SRC / "midway_hud" / "web" / "index.html"), "midway_hud/web"),
    (str(ROOT / "templates" / "README.md"), "templates"),
]
# pywebview 自带的 PyInstaller hook 收集 js 和 WebView2 的 DLL。
if is_win:
    import webview  # 缺依赖时让构建失败，防止静默产出只有文字 HUD 的包
    from PyInstaller.utils.win32 import versioninfo as vi
    from runpy import run_path

    version = run_path(str(SRC / "midway_hud" / "__init__.py"))["__version__"]
    numbers = tuple(map(int, version.split("."))) + (0,)
    fields = {"FileDescription": "MidwayHud · 迷乱奇境实时攻略",
              "ProductName": "MidwayHud", "OriginalFilename": "MidwayHud.exe",
              "ProductVersion": version, "FileVersion": version}
    metadata = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=numbers, prodvers=numbers, fileType=1, OS=0x40004),
        kids=[vi.StringFileInfo([vi.StringTable("080404B0", [
            vi.StringStruct(k, v) for k, v in fields.items()])]),
              vi.VarFileInfo([vi.VarStruct("Translation", [2052, 1200])])])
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
    hiddenimports=["tkinter"] + (["webview.platforms.winforms", "clr"] if is_win else []),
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
    console=not is_win,
    icon=str(ROOT / "packaging" / "MidwayHud.ico") if is_win else None,
    version=metadata if is_win else None,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
