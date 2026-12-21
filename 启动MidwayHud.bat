@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONPATH=%~dp0src
python -m midway_hud --check
echo.
echo 正在启动 MidwayHud（纯屏幕识别，仪表盘 http://127.0.0.1:41906/）…
echo 请确认 Dota 2 显示模式为无边框窗口；首次使用先按 README 校准流程建模板库
python -m midway_hud --open
pause
