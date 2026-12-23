# MidwayHud · 迷乱奇境实时攻略 HUD

MidwayHud 是 Windows 本地 Dota 2「迷乱奇境」辅助工具。它从前台游戏窗口读取像素，识别场景、英雄、商店货架、纪念品候选和装备栏，并给出装备路线与纪念品建议。程序不读游戏内存、不注入、不修改游戏文件，也不会上传截图或对局数据。

## 0.4.1 改进

- 本地提取全量目录+图标模板（首次启动自动提取，失败 24h 退避；config `auto_extract=false` 可关闭）。
- 模板匹配先场景门控决定槽位，源码可选 NumPy 矩阵加速；exe 为纯 Python+门控（NumPy 不进 exe）。未知不强行猜测。
- 推荐优先当前在售、买得起且属于英雄路线的装备，显示散件和替换原因。装备、纪念品、强化都支持手动确认。
- 仪表盘保留输入草稿，只提交发生变化的字段。购买建议、场景状态和提取进度集中在第一屏，纪念品推荐提供确认按钮。
- 悬浮 HUD 默认紧凑显示，支持切换详细模式、隐藏、路线下一件快捷标记和三选一卡片快捷确认。
- 本地 HTTP 服务只监听 `127.0.0.1`，请求字段做范围校验，程序使用单实例端口。

## 快速开始

### 直接运行

双击仓库根目录的 `启动MidwayHud.bat`，或运行 `dist/MidwayHud.exe`。首次启动会在后台生成本机目录和模板，仪表盘会显示进度，也可以手动点击「提取游戏数据」。exe 未签名，SmartScreen 弹「Windows 已保护你的电脑」时点「更多信息」→「仍要运行」。默认地址是 `http://127.0.0.1:41906/`。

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
python -m midway_hud --extract                # 从本机 Dota 2 提取全量目录+图标模板
python -m midway_hud --extract --dota-path "D:\SteamLibrary\steamapps\common\dota 2 beta"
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

v0.3.0 起全量目录来自**用户本机游戏文件**的本地提取（只读
pak 索引与所需文件，不改游戏文件），提取产物只存本机、不随
仓库/Release 分发；路线与评分仍为自有种子数据。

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
