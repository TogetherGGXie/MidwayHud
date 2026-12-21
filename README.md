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
  v0.2.4 起悬浮窗每 500ms 重新断言置顶（修进游戏被压下去看不到），
  `Ctrl+Alt+H` 显示/隐藏；按场景显示纪念品/强化候选、商店在售
  （★路线内+价格+买得起标记）、装备 top5（价格/还差金/理由）、
  已拥有、队伍缺口与识别新鲜度（停滞 >3s 警告）。
- **路线锁定 / 章节购买顺序 / 强化栏**（v0.2.5，借鉴局内助手
  的功能概念，数据仍为自有种子包）：仪表盘可锁定英雄路线
  （开局纪念品命中热门纪念品时自动建议锁定，一键确认），锁定后
  路线内装备/热门纪念品加权、路线外降权并注明理由；路线 6 件
  按 2/2/2 拆成三章购买顺序，仪表盘完整清单打勾、悬浮窗常驻
  当前章进度（章节未填时按已拥有件数推断并标注）；强化栏记录
  已镶嵌强化——识别候选需在仪表盘一键确认加入（不自动确认
  选了哪张），悬浮窗常驻一行，同名候选会提示重复收益递减。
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
- **模板库**：v0.2.3 起 exe 内置实机校准模板，开箱可用；
  把自有 `templates\` 放在 exe **同目录**可覆盖内置（空目录不遮蔽）。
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

## 实机校准结论（v0.2.3，2026-12-21）

按用户 4K 无边框（3840×2160、150% 缩放）四张实机样本
（战斗/商店/选纪念品/选强化）校准：

- **DPI 修复**：旧版无 DPI 感知，捕获只有 2560×1440 逻辑像素；
  现声明 Per-Monitor DPI 感知，捕获 3840×2160 原生帧
  （真实 4K 原生帧尚未实机验证，样本为 2560×1440）。
- **真实布局**：本模式无底部 HUD（无小地图/装备栏/金币常驻区）；
  英雄头像在顶部队伍栏第一格。商店为右侧大面板：3 列目标装备
  + 每列组件行（展开行会下推后续行，组件槽位为近似定位）。
  选纪念品/选强化为底部绿卡面板，样本均为 2 张卡；强化面板
  更靠右、图标为橙色齿轮，靠颜色特征与纪念品徽章区分。
- **场景判定**：绿卡面板/商店暗紫面板/橙色齿轮颜色特征 +
  模板内容命中，四张样本 scene 全部判对，槽位模板自匹配
  置信度 0.85–1.0。
- **内置模板**（样本裁剪，随 exe 打包）：装备 11 件
  （漩涡/蝴蝶/相位鞋及组件）、纪念品 2 件、强化 2 件、
  英雄矮人直升机 1 个。覆盖有限，未见过的图标仍标未知。
- **未校准项**：装备栏/金币在样本中不可见，ROI 为旧估算、
  结果不可信；数字模板无样本，金币未知；第 3 张选择卡
  位置未实测（兼容保留槽）。

## 校准流程（补充样本时）

游戏显示模式改「无边框窗口」。启动 MidwayHud 后打开仪表盘
`http://127.0.0.1:41906/`，在「校准样本」区点对应按钮后**立刻
切回游戏**停留在对应界面，4 秒后自动保存到 exe 同目录
`samples/`。把整个 `samples` 文件夹发回即可扩模板/调 ROI；
也可手动 `--extract-template` 裁图标进 `templates/<类别>/`
（items/souvenirs/heroes/digits/augments，文件名即内部名），
再用 `--recognize-image` 验证。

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
