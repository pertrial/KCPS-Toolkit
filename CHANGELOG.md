# Changelog

本文件记录 **KCPS Bilingual Vision Patch（Plan B）** 从原版基线至 `v1.2.0-planB-v11` 的全部演进与实机修复记录。

---

## [v1.2.0-planB-v11] - 2026-12-12

### Plan B v11（2026-12-12）— 活动海域 + 纯日文/中文双语对称全量实机回归修复
- **双语实机回归覆盖**：在独立沙盒环境下对纯日文与中文汉化两套界面采集 132 张 1200×720 实图（覆盖母港、编成、改装含补强槽、补给、入渠、工厂含大建警告/大建实页/开发/解体/废弃、明石改修菜单、任务、演习、远征、1-1、6-5 陆航及活动海域全流程），并对全部 506 条规则执行双语对称扫描与官方/汉化图集交叉核验，修复所有单边失效项后达到 **123 项双语同时命中、0 项单边失效、0 误判**。
- **模板图片（18 张：新增 7 张 + 精修 11 张）**：
  - **活动海域难度标识（4 张）**：`Sortie_SeaEvent_PlanA / PlanB / PlanC / PlanD.png` 改用横幅右侧中日 0 像素差异的「甲 / 乙 / 丙 / 丁」红色印章（约 500px，实图命中 `< 0.08`，4×4 交叉间距 `≥ 76.6`）；
  - **活动海域界面与翻页（8 张）**：基于双语实图差分精修 `Sortie_SeaEvent_AreaDetail.png`、`Sortie_SeaEvent_ChangePlanAvailable.png`、`Sortie_SeaEvent_SelectPlan.png`、`Sortie_SeaEvent_ConfirmPlan.png`、`Sortie_SeaEvent_SelectPlan_ANotAvailable.png`，并基于官方/汉化图集精确交集重建 `Sortie_SeaEvent_Page2/3/4Avaliable.png`；
  - **纯日文 / 中文日常对称修复（6 张）**：剔除 `Factory_Development.png`、`Factory_ScrapShip_ShipSelector.png`、`Factory_Construction_Dock2_Idle.png`、`Home_OrganizeButton_Normal.png`、`Sortie_Detail.png`、`Supply_ResupplyFuelAndBulletButtonDisabled.png` 中的中日差异像素。
- **规则调优（10 条）**：
  - `Home_Sortie`：`200.0 → 450.0`（适配母港不同时段背景透色，最低负样本 `8158.4`）；
  - `Refit_EquipmentSelector_Page_1`：`2.0 → 3.5`；`Organize_ShipSelector_Page_1`：`2.5 → 5.0`；`Refit_StrikingForce_Available`：`6.5 → 15.0`；
  - `Sortie_SeaEvent_SelectPlan`：`101.0 → 50.0`；`Sortie_SeaEvent_ConfirmPlan`：`195.0 → 150.0`；`Sortie_SeaEvent_SelectPlan_ANotAvailable`：`6.9 → 25.0`；`Sortie_SeaEvent_PlanA / PlanB / PlanD`：`→ 20.0`。

---

## [v1.1.0-planB-v10] - 2026-12-12

### Plan B v10（2026-12-12）— 明石改修、陆航残余与活动/游击全量去文字化
- **模板图片（17 张）**：
  - **明石改修（1 张）**：`EquipmentUpdate.png`（擦除齿轮中心繁体「帰」，保留青色外环）。
  - **陆航残余（4 张）**：`Sortie_LandBasedAirCorps_Send_Left_Cancel.png`、`Sortie_LandBasedAirCorps_Send_Right_Cancel.png`（擦除「止」留红菱边框）、`Sortie_SelectFleet_StartButton_LandBasedAirCorpsEnabled_Disabled.png`（擦除「出撃開始!!」留按钮左右灰边）、`Sortie_LandBasedAirCorps_Confirm.png`（擦除繁简异体字，仅保留中日同形部分并切换灰度匹配）。
  - **活动海域与游击/联合舰队（12 张）**：`Home_CombinedFleetDisband.png`、`Organize/Refit/Supply_StrikingForce_Available.png`、`Sortie_SeaEvent_ChangePlanAvailable.png`、`Sortie_SeaEvent_ConfirmPlan.png`、`Sortie_SeaEvent_E1Reminder.png`、`Sortie_SeaEvent_SelectPlan.png`、`Sortie_SeaEvent_SelectPlan_ANotAvailable.png`、`Sortie_SeaEvent_Page2/3/4Avaliable.png`。
- **规则调优（17 条）**：按掩码像素比例重标定上述 17 条阈值（其中 `Sortie_LandBasedAirCorps_Confirm` 切换 `Gray: true`），全部通过 44 张官服实图 0 误判验证。
- **审计确认**：大建全部 16 张模板（`Factory_Construction_LargeShip*`）及活动海域/联合舰队其余 50 余张模板均为纯图标、数字或底色纹理，天生中日文通用无需改动。

### Plan B v9（2026-12-12）— 6-5 基地航空队全链路实机修复
- **模板图片（2 张）**：更新 `Sortie_LandBasedAirCorps_Send_Left.png`、`Sortie_LandBasedAirCorps_Send_Right.png`，擦除下半段日文繁体「撃」，仅保留上半段中日同形木牌顶钉与「出」字。
- **规则调优（15 条）**：
  - 陆航行动木牌全部 10 项（`Standby / Mission / AirDefense / TakeCover / Rest` × `Normal / Highlighted`）：阈值统一调至 `24.0`（官服实机 5×2 全态实测 10/10 唯一命中，0 串扰）；
  - `Sortie_LandBasedAirCorps_Avaliable_Routine`：`60.0 → 100.0`；
  - `Sortie_LandBasedAirCorps_Send_Left / Right`：`12.0 → 18.0`；
  - `Sortie_Sea6_Area5_Normal / Highlighted`：`220.0 → 900.0` / `35.0 → 180.0`。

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

- `patch/data/patterns.json`：506 条总规则中变更 **229 条**。
- `patch/data/images/`：共变更 **170 张 PNG**（总计 2,424,377 字节 / 约 2.31 MB）。
