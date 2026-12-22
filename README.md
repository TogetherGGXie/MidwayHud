# MidwayHud · 迷乱奇境实时攻略 HUD

MidwayHud 是 Windows 本地 Dota 2「迷乱奇境」辅助工具。它从前台游戏窗口读取像素，识别场景、英雄、商店货架、纪念品候选和装备栏，并给出装备路线与纪念品建议。程序不读游戏内存、不注入、不修改游戏文件，也不会上传截图或对局数据。

## 0.4.0 改进

- 首次启动自动在后台查找 Steam 库并提取本机游戏目录，提取完成后热加载目录和图标模板。
- 模板匹配支持 NumPy 加速和纯 Python 回退，未知或相似度不足时保留未知，不强行猜测。
- 推荐优先当前在售、买得起且属于英雄路线的装备，显示散件和替换原因。装备、纪念品、强化都支持手动确认。
- 仪表盘保留输入草稿，只提交发生变化的字段。购买建议、场景状态和提取进度集中在第一屏，纪念品推荐提供确认按钮。
- 悬浮 HUD 默认紧凑显示，支持切换详细模式、隐藏、路线下一件快捷标记和三选一卡片快捷确认。
- 本地 HTTP 服务只监听 `127.0.0.1`，请求字段做范围校验，程序使用单实例端口。

## 快速开始

### 直接运行

双击仓库根目录的 `启动MidwayHud.bat`，或运行 `dist/MidwayHud.exe`。首次启动会自动提取本机 Dota 2 数据，状态可在仪表盘查看。默认地址是 `http://127.0.0.1:41906/`。

请让 Dota 2 使用无边框或窗口化模式并置于前台。快捷键如下。

| 快捷键 | 操作 |
| --- | --- |
| `Ctrl+Alt+H` | 显示或隐藏 HUD |
| `Ctrl+Alt+B` | 标记路线下一件已购买 |
| `Ctrl+Alt+L` | 接受路线锁定建议，或解除失效路线 |
| `Ctrl+Alt+1/2/3` | 确认当前场景第 N 张纪念品或强化卡 |

关闭启动窗口即可停止程序。命令行还支持 `--no-screen`、`--no-overlay`、`--no-auto-extract`、`--check`、`--demo` 和 `--extract`。

### 从源码运行

需要 Python 3.10 或更高版本。NumPy 是可选加速依赖，安装项目依赖后即可使用。

```powershell
python -m pip install -e .
python -m midway_hud
python -m midway_hud --check
python -m unittest discover -s tests -q
```

### 自己打包 EXE

在 Windows 上运行 `构建exe.bat`，产物为 `dist\MidwayHud.exe`。也可以直接执行：

```powershell
python -m PyInstaller packaging\MidwayHud.spec --noconfirm --clean --log-level WARN
```

## 本机提取与校准

提取器读取本机 Dota 2 游戏文件，生成 `catalog.json` 和 `templates_extract/` 到 `%LOCALAPPDATA%\MidwayHud`。这些文件只在本机使用，仓库不包含游戏图标素材。游戏更新后可在仪表盘点「提取游戏数据」，或运行 `python -m midway_hud --extract`。

ROI 与模板仍需按你的分辨率和界面版本校准。仪表盘的「校准样本」按钮会延迟四秒保存当前游戏画面到 `samples/`，避免把网页窗口保存进去。也可使用：

```powershell
python -m midway_hud --capture-sample samples\combat.bmp
python -m midway_hud --recognize-image samples\combat.bmp
python -m midway_hud --extract-template samples\combat.bmp --roi x,y,w,h --out templates\items\item_x.bmp
```

## 已知限制

仓库测试覆盖识别、路线替换、推荐排序、HTTP 接口、HUD 文本和无 NumPy 回退。当前没有把真实对局画面作为自动化测试条件。金币数字和强化候选在缺少对应模板时会显示未知，程序不会用默认值冒充识别结果。ROI 初始值不是每个分辨率的最终校准值，独占全屏也可能无法通过 GDI 捕获。

## 数据与许可

路线、评分和中文名来自仓库自有种子包及用户本机提取结果，不抓取 midwaymadness.org 的数据。项目代码使用 MIT License，见 [LICENSE](LICENSE)。架构说明见 [docs/DESIGN.md](docs/DESIGN.md)，模板目录说明见 [templates/README.md](templates/README.md)。
