# MidwayHud · 迷乱奇境实时攻略 HUD

Dota 2「迷乱奇境」（Midway of Madness）实时攻略助手，类似 Dota Plus：
**纯屏幕识别**——只看游戏画面像素，识别场景、商店货架、纪念品
三选一、装备栏、金币与英雄，实时推荐下一步装备与纪念品选择；
神秘洗牌（开箱子）小游戏集成现成的开源追踪工具，不重复造轮子。
不读游戏内存、不注入、不改游戏文件。

> 架构与取舍见 [docs/DESIGN.md](docs/DESIGN.md)，纯屏幕方案评估见
> [docs/SCREEN_ONLY_EVALUATION.md](docs/SCREEN_ONLY_EVALUATION.md)，
> 数据来源与许可见 [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)。

## 功能（v0.2，Phase 1）

- **屏幕识别状态层**：Windows GDI 抓游戏窗口客户区；场景互斥判定
  （战斗/商店/选纪念品/选强化/未知）；商店货架、纪念品三选一、
  装备栏 6+3、英雄头像走图标模板匹配（中心裁剪+灰度归一化），
  金币走数字模板逐位识别。认不出标「未知」不猜，置信度与未知项
  在仪表盘明示；多帧投票后才提交状态，防动画/遮挡单帧误认。
  战斗期低频、商店/选择界面高频的自适应采集间隔。
- **装备推荐**：按英雄路线计算进度，已拥有自动跳过；结合金币、
  章节、难度、剩余生命排序；商店当前有售的路线装置顶提示。
- **纪念品三选一**：识别候选后按英雄亲和、与已拥有纪念品的协同、
  局势权重打分并标 ★；识别不准可在仪表盘手动修正。
- **强化优先级**：按技能等级（手动补录）与大招权重排序，附镶嵌
  工具提示。强化三选一自动识别在 Phase 2。
- **神秘洗牌**：一键启动/停止开源追踪器
  [wilfredting/midway-shuffle-helper](https://github.com/wilfredting/midway-shuffle-helper)
  （MIT，只读屏幕像素）；未安装时给下载指引。另有手动 4×6 棋盘兜底。
- **双界面**：Windows 置顶悬浮窗（可拖动、不抢焦点、排除出屏幕
  捕获防自污染）+ 本地网页仪表盘 `http://127.0.0.1:41906/`。
- **数据包可更新**：内置 31 英雄 / 69 纪念品初始校准数据
  （7.42a，2026-12-21）；支持 `--data` 导入与授权馈送适配器。

## exe 版（免装 Python）

不想装 Python 就用单文件 exe：

- **下载**：GitHub Releases 里下载 `MidwayHud.exe`（打 `v*` tag 时
  自动构建发布）；或在仓库 Actions 页手动运行 `build-exe`
  workflow，下载 artifact 里的 exe。
- **自己构建**：Windows 上双击仓库根目录的 `构建exe.bat`
  （自动装 PyInstaller 并打包，产物 `dist\MidwayHud.exe`）。
- **运行**：双击 `MidwayHud.exe` 即启动（带控制台窗口看日志，
  悬浮窗 + 仪表盘照常）。首次启动要解包，慢几秒属正常。
- **模板库**：把 `templates\` 文件夹放在 exe **同目录**，
  程序优先读这里（校准流程同下，命令换成 exe 即可）。
- **SmartScreen 提示**：exe 未做代码签名，Windows 可能弹
  「Windows 已保护你的电脑」，点「更多信息」→「仍要运行」。
  这是未签名程序的常规提示，不代表有毒；介意的话自己构建。
- **校准命令**（在 exe 所在目录开终端）：

```powershell
.\MidwayHud.exe --check
.\MidwayHud.exe --capture-sample samples\combat.bmp
.\MidwayHud.exe --recognize-image samples\combat.bmp
.\MidwayHud.exe --extract-template samples\combat.bmp --roi x,y,w,h --out templates\items\item_x.bmp
```

## 诚实标注：校准是必需步骤

**ROI 坐标与模板库尚未在真实游戏画面上验证。** 代码里的 ROI 是
16:9 默认 HUD 的初始估算值；模板库默认是空的——没有模板，
识别结果全部为「未知」（仪表盘会明示，不会假装认出）。
首次使用必须走下面的校准流程，或放入现成图标包。

## 校准流程（Windows 实机第一步）

需要 Python 3.10+（勾选 Add python.exe to PATH），零第三方依赖。
游戏显示模式改「无边框窗口」。

1. **一键存图（推荐，不用敲命令）**：启动 MidwayHud 后打开仪表盘
   `http://127.0.0.1:41906/`，在「校准样本」区点对应按钮后**立刻
   切回游戏**并停留在战斗 / 商店 / 选纪念品 / 选强化界面，4 秒后
   自动保存切回后的画面（延迟是为了不把浏览器窗口一起存进去）。
   画面会存到 exe 同目录
   （源码运行为当前目录）的 `samples/`，每张图附同名 JSON 记录当时
   识别状态；仪表盘有四种界面的样本进度清单。把整个 `samples`
   文件夹发回即可校准 ROI 与模板库。
   命令行兜底：`python -m midway_hud --capture-sample samples/combat.bmp`
   （源码运行先 `set PYTHONPATH=src`，bat 已处理。）
2. 打开截图确认抓到的是游戏画面；对照各区域位置，若 ROI 偏了，
   在配置目录 `config.json` 的 `roi_overrides` 里按相对坐标
   `[x, y, w, h]` 调整（ROI 名见 `src/midway_hud/vision/layout.py`）。
3. 裁图标建模板库，文件名即内部名：
   - 英雄：`--extract-template samples/combat.bmp --roi <头像ROI> --out templates/heroes/npc_dota_hero_sniper.bmp`
   - 装备：`templates/items/item_greater_crit.bmp` 等
   - 纪念品：`templates/souvenirs/弹鼓.bmp` 等（中文名或英文名）
   - 数字：`templates/digits/0.bmp` … `9.bmp`（金币逐位识别）
   - 场景锚点（可选）：`templates/anchors/shop.bmp` / `souvenir.bmp` / `augment.bmp`
   在商店、选纪念品界面各存一张样本图再裁对应图标。也可以把
   现成图标包按上述目录结构放进 `templates/`。
4. 验证：`python -m midway_hud --recognize-image samples/combat.bmp`
   看 JSON 输出的 scene/hero/gold/confidences/unknowns 是否正确；
   不对就调 ROI 或换更清晰的模板图。
5. 双击 `启动MidwayHud.bat` 正式运行；副屏打开仪表盘看识别状态。

## 命令行

```powershell
python -m midway_hud --check                  # 自检：数据包/模板/捕获可用性
python -m midway_hud --demo                   # 模拟一局打印推荐（无需游戏）
python -m midway_hud --capture-sample [路径]  # 抓一帧存 BMP（校准）
python -m midway_hud --recognize-image 图.bmp # 对图片识别输出 JSON
python -m midway_hud --extract-template 图.bmp --roi x,y,w,h --out templates/items/item_x.bmp
python -m midway_hud --no-screen              # 不采集，只开仪表盘（手动修正）
python -m midway_hud --no-overlay             # 只开网页仪表盘
python -m unittest discover -s tests -v
```

## 数据说明（重要）

最初计划以 midwaymadness.org 为数据源。核查发现其条款禁止未经
书面许可自动抓取/同步其数据喂给第三方工具。因此本项目**不抓取
该站**：内置自有校准数据包，界面提供直达链接供人工对照，并预留
授权馈送适配器；许可申请草稿在
[docs/PERMISSION_REQUEST.md](docs/PERMISSION_REQUEST.md)。

## 合规与风险

- 只读可见画面像素 + 手动修正；不读内存、不注入、不改游戏文件、
  不自动点击/开箱。Valve 未发布第三方工具白名单，屏幕识别属于
  灰色地带，「VAC 安全」是社区作者自述而非官方保证，是否使用
  由你决定。开箱追踪默认不自动启动。
- 分辨率/HUD 缩放/语言/游戏改版都会影响识别，需重新校准。
- 推荐为社区经验校准，不保证胜率；数据包标注版本与日期。

## 路线图

- Phase 2：强化三选一识别、章节/难度/生命识别、已拥有纪念品累积追踪
- Phase 3：校准向导、多分辨率样本回归、置信度可视化
- 古董配方树与散件级购买建议；授权数据馈送热更新
- ~~PyInstaller 单文件 exe 发布~~（已完成：`构建exe.bat` / CI `build-exe`）

## 许可

MIT。Dota 2 及相关名称为 Valve 商标；本项目与 Valve、
midwaymadness.org 无隶属关系。集成的开源追踪器版权归其作者，
本仓库不包含其代码与二进制，也不分发游戏图标素材。
