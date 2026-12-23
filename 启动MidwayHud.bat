@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONPATH=%~dp0src
echo.
echo 正在启动 MidwayHud（纯屏幕识别，仪表盘 http://127.0.0.1:41906/）…
echo 请确认 Dota 2 显示模式为无边框窗口；首次使用请在仪表盘点「提取游戏数据」；识别异常时可在仪表盘一键存样本
python -m midway_hud --open
pause
