# 数据来源与许可

## midwaymadness.org（重要）

用户最初希望以 https://midwaymadness.org/zh/best-heroes 为数据源。
核查结果（2026-12-21）：

- `robots.txt` 允许普通页面，但禁止 `/api/` 与 `/data/`；
- 站点条款（/terms）明确禁止：未经事先书面许可，使用脚本、爬虫、
  无头浏览器或定时任务自动抓取、同步、批量导出或镜像其玩家构筑库、
  战报、排行榜、局内助手（Run Advisor）指南、`/data/game/*`
  结构化数据与 `/api/*` 接口，并喂给第三方聚合工具/竞品站点；
- 条款允许个人非商业地浏览、分享规划链接、参考其攻略讨论。

因此 MidwayHud **不抓取该站数据**。当前做法：

1. 内置自有校准数据包 `src/midway_hud/data/seed.json`
   （英雄、路线、纪念品亲和为初始校准值，标注版本日期）；
2. HUD/仪表盘提供直达该站英雄页、局内助手、神秘洗牌追踪器的链接，
   供人工对照；
3. 预留授权馈送适配器（`data_pack.load_feed`）：若站方书面许可并
   提供 JSON 馈送，在配置中填入地址即可热更新数据包；
4. 许可申请邮件草稿见 `docs/PERMISSION_REQUEST.md`，发送前需
   仓库所有者确认。

## 开箱小游戏开源工具（集成，不复制）

| 项目 | 许可 | 形态 | 本项目用法 |
| --- | --- | --- | --- |
| wilfredting/midway-shuffle-helper | MIT | C# 独立悬浮窗，自动识别窗口 | 默认集成：检测/启动/停止/下载指引 |
| kayadibi1/dota-mystery-shuffle | MIT | Python，显示全部奖励 | 备选集成，同上 |

两者都只读屏幕像素、不读内存。MidwayHud 不复制其代码、不分发其
二进制；用户从原仓库 Releases 下载。手动棋盘兜底为本项目独立实现。

## 其他参考（仅思路，未复制代码）

- Onyu1551/dota2-midway_helper（MIT）：商店画框 + 纪念品角标读屏，
  其 meta_stats 每日热更新管线是 v0.3 数据更新的参考形态；
- JOA0O/midway-of-madness（MIT）：OCR + 原位星标 HUD。

## 游戏数据

英雄/物品/纪念品名称为 Valve 游戏内名称；本项目与 Valve、
midwaymadness.org 均无隶属关系。推荐数据为社区经验校准，
随版本变化可能过时，数据包带 `patch` 与 `generated_at` 字段，
HUD 会显示数据版本。
