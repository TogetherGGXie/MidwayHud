@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONPATH=%~dp0src
echo.
echo 正在启动 MidwayHud（完整仪表盘悬浮窗，http://127.0.0.1:41906/）…
echo 请确认 Dota 2 显示模式为无边框窗口；首次启动会自动提取游戏数据；识别异常时可在悬浮窗一键存样本
python -c "import webview" >nul 2>nul
if errorlevel 1 python -m pip install .
python -m midway_hud
pause
