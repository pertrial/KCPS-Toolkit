# Changelog

本文件记录 **KCPS Bilingual Vision Patch（Plan B）** 从原版基线至 `v1.0.0-planB-v8` 的全部演进与官服实机修复记录。

---

## [v1.0.0-planB-v8] - 2026-12-12

### Plan B v8（2026-12-12）— 改装补强增设槽选装修复
- **模板图片（1 张）**：更新 `Refit_EquipmentSelector.png`，通过 Alpha 掩码移除右侧/顶部装备筛选图标区域的干扰像素，解决改装界面在点击**补强增设槽**打开装备选择列表时与普通装备槽筛选按钮差异导致的识别失败问题（`Refit_EquipmentSelector` 规则保持 `DifferenceThreshold: 120.0`、`Gray: false`）。

### Plan B v7（2026-12-10）— 战果结算与终点提示调优
- **模板图片（2 张）**：更新 `Sortie_Report_Content_Six.png`、`Sortie_Report_ContinueMark.png`，适配简中汉化下的战果结算界面文字与右下角继续标识。
- **规则调优（3 条）**：
  - `Sortie_EndPoint_1`：`DifferenceThreshold` `7.0 → 15.0`（`Gray: false`）
  - `Sortie_Report_Content_Six`：`DifferenceThreshold` `60.0 → 40.4`（`Gray: false`）
  - `Sortie_Report_ContinueMark`：`DifferenceThreshold` `60.0 → 89.9`（`Gray: false`）

### Plan B v6（2026-12-10）— 海域通关弹窗与夜战确认修复
- **模板图片（5 张）**：更新 `Sortie_EventMapClear.png`、`Sortie_EventPhaseClear.png`、`Sortie_Map16_Clear.png`、`Sortie_Midnight.png`、`Sortie_UnlockMap.png`。
- **规则调优（5 条）**：
  - `Sortie_Midnight`：切换至灰度匹配 `Gray: true`，`DifferenceThreshold` `80.0 → 35.0`
  - `Sortie_EventMapClear`：`7.0 → 12.0`（`Gray: false`）
  - `Sortie_EventPhaseClear`：`6.0 → 21.6`（`Gray: false`）
  - `Sortie_Map16_Clear`：`9.0 → 12.0`（`Gray: false`）
  - `Sortie_UnlockMap`：`5.0 → 22.0`（`Gray: false`）

### Plan B v5（2026-12-10）— 远征返航继续标识修复
- **模板图片（1 张）**：更新 `Home_ExpeditionReturned_ContinueMark.png`，去除汉化文本及舰娘立绘背景干扰区域。
- **规则调优（1 条）**：
  - `Home_ExpeditionReturned_ContinueMark`：`DifferenceThreshold` `50.0 → 25.0`（`Gray: false`）

### Plan B v4（2026-12-10）— 出击罗盘、海图高亮与演习灰度匹配优化
- **规则调优（24 条，纯 `patterns.json` 参数优化）**：
  - 将出击罗盘及弹窗（`Sortie_Compass`、`Sortie_Compass_Dialog`）、战果标题（`Sortie_Report_Caption`）、演习选舰队/对手（`Exercise_SelectFleet`、`Exercise_SelectOpponent`）、工厂建造警告（`Factory_Construction_Warning`）以及 1–7 海域 11 项海域高亮模板切换至 `Gray: true` 并收紧阈值；
  - 放宽 `Home_ExpeditionReturned_Rank`（`150.0 → 220.0`）、`Organize_SelectFleet`（`50.0 → 75.0`）、`Sortie_Report_Content_Six`（`35.0 → 60.0`）、`Sortie_EndPoint_2`（`8.0 → 15.0`）以及出击 2/3/4 舰队选中状态阈值。

### Plan B v1–v3（2026-12-10）— 初始全量双语去文字化适配
- **全量视觉模板改造**：以原版 KCPS 视觉模板（514 张 PNG、506 条规则）为基线，对存在中日文字差异的核心 UI 模板批量执行 Alpha 掩码去文字化与阈值重标定，累计覆盖母港、远征、编成、改装、补给、入渠、工厂、演习、出击、任务、奖励与网络异常弹窗等界面。
- **v2 / v3 细化**：
  - 补全入渠页码/排序按钮、编成活动锁船筛选、工厂建造渠状态与拆船按钮、远征评价与旗帜标识、大破回港/损管确认与护卫退避等界面模板的掩码清理与阈值收敛（v3 补充调整 16 张 PNG 与 20 条规则）。

---

## 汇总统计（相较原版基线）

- `patch/data/patterns.json`：506 条总规则中变更 **207 条**（其中 v4–v8 细化涉及 32 条去重规则）。
- `patch/data/images/`：共变更 **144 张 PNG**（新增 0 张，总计 1,686,841 字节 / 约 1.61 MB）。
