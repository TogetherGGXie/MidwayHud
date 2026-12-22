@echo off
chcp 65001 >nul
cd /d %~dp0
echo === MidwayHud exe 构建 ===
where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 python，请先安装 Python 3.10+ 并勾选 Add python.exe to PATH
  pause
  exit /b 1
)
python --version
echo 正在安装/升级 PyInstaller（仅构建机需要，exe 本身零依赖）…
python -m pip install --upgrade pyinstaller
if not errorlevel 1 python -m pip install "numpy>=1.24"
if errorlevel 1 (
  echo [错误] PyInstaller 安装失败，请检查网络后重试
  pause
  exit /b 1
)
echo 正在打包（onefile，首次构建约 1-3 分钟）…
python -m PyInstaller packaging\MidwayHud.spec --noconfirm --clean
if errorlevel 1 (
  echo [错误] 打包失败，请把上面的报错发给维护者
  pause
  exit /b 1
)
echo.
echo 构建完成: %~dp0dist\MidwayHud.exe
echo 用法: 双击运行；校准命令如 MidwayHud.exe --capture-sample samples\combat.bmp
echo 模板库放 exe 同目录的 templates\ 文件夹（见 templates\README.md）
pause
