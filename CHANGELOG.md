# Changelog

本文件记录 **KCPS-Toolkit**（原 `KCPS-Bilingual-Vision-Patch`）的全部演进与实机修复记录。

---

## [v2.0.2 / v1.2.2-planB-v11-formation-fix] - 2026-12-26

### 阵型选择界面双语彻底根治与灰度穿透修复（`vision-patch`）
- **根因修复**：`Sortie_Formation_Abstract` 原先依赖 `Sortie_Formation.png`（仍包含日文「陣形を選択してください。」白字像素且阈值 `120.0`），汉化界面显示「请选择阵型。」时平方差达 `618.13 >> 120.0`，导致卡在阵型选择界面。
- **页面规则（新增随补丁下发 `data/SimplePages.json`，共 211 页）**：
  - 将 `Sortie_Formation_Abstract` 的 `PatternExpression` 改为 4 个无文字纯绿点阵型模板的逻辑或：`Sortie_Formation_Six_NoAlert | Sortie_Formation_Six_Alert | Sortie_Formation_Seven_Alert | Sortie_Formation_Combined`，彻底脱离中日文对话文字依赖。
- **规则调优（3 条，显式切换 `Gray: false` 防纯色/白闪转场穿透）**：
  - `Sortie_Formation_Six_Alert`（`Gray: false`, `1.2 → 3.6`）
  - `Sortie_Formation_Seven_Alert`（`Gray: false`, `0.18 → 2.0`）
  - `Sortie_Formation_Combined`（`Gray: false`, `6.0 → 18.0`）
- **安装/回滚/校验脚本升级**：`install.ps1`、`restore.ps1`、`verify_patch.py` 支持 `SimplePages.json` 的 SHA-256 校验、自动备份与还原（兼容旧备份目录）。
- **验证**：汉化官服 1-3 实机重启确认正常识别并选阵；70 帧纯灰阶/纯色/海图/战斗负样本压测 0 误判。

---

## [v2.0.1 / v1.2.1-planB-v11-hotfix] - 2026-12-12

### 官服 7-4 陆航与全库 506 规则灰度误判清零（`vision-patch` 热修复）
- **根因修复**：核验原版 `KancollePlayerSimulatorKaiCore` 中 `PatternArchive.Gray` 默认值为 `true`（灰度匹配）；Plan B v10/v11 批量去文字化后，若干仅剩纯色底块或彩色边框的模板因未显式声明 `Gray: false`，在官服 7-4 陆航选点、战斗蓝屏、秋刀鱼 `GET!` 前白闪转场等场景下发生灰度误判。
- **规则调优（16 条，全部显式切换 `Gray: false` 并按官服实机正/负样本校准彩色阈值）**：
  - **带陆航海域出击与陆航选点（7 条）**：`Sortie_SelectFleet_StartButton_LandBasedAirCorpsEnabled_Disabled`（`8.9 → 30.0`）、`Sortie_LandBasedAirCorps_Send_Left / Right`（`18.0 → 12.0`）、`Sortie_LandBasedAirCorps_Send_Left / Right_Cancel`（`12.0 → 30.0`）、`Sortie_LandBasedAirCorps_Confirm`（`16.0 → 18.0`）、`Sortie_LandBasedAirCorps_Corps2_Selected`（还原 `Gray: false`, `4.0`）；
  - **防战斗/转场误命中非出击页（9 条）**：`EquipmentUpdate`（`25.0`，根治战斗蓝屏误判为明石改修）、`Sortie_SeaEvent_E1Reminder`（`179.8 → 40.0`）、`Sortie_SeaEvent_ConfirmPlan`（`150.0 → 45.0`，根治白闪转场中断出击）、`Sortie_SeaEvent_SelectPlan`（`50.0 → 30.0`，根治暗场转场误触发）、`Sortie_SeaEvent_SelectPlan_ANotAvailable`（`25.0 → 15.0`）、`Sortie_SeaEvent_ChangePlanAvailable`（`24.3 → 22.0`）、`Organize / Refit / Supply_StrikingForce_Available`（`8.0 / 15.0 / 15.0`）。
- **模板图片（4 张）**：
  - `Sortie_LandBasedAirCorps_Send_Left.png` / `Send_Right.png`：基于官方日文与汉化实机图逐像素交集重建为 327 px 纯木牌顶钉与木框掩码，彻底消除中日「出」字字体笔画差异；
  - `Sortie_LandBasedAirCorps_Send_Left_Cancel.png` / `Send_Right_Cancel.png`：恢复完整 352 px 红菱「止」按钮（中日图集实测 0 像素差异），配合 `Gray: false` 将正负分离度提升至 35 倍以上。
- **回归验证**：通过全库 506 条规则四维体检（纯平块灰度穿透检测 + 18 档黑/灰/白/海图/战斗单色转场压测 + 官服 7-4 陆航选点/航行/战斗/秋刀鱼掉落/母港全链路实机验证，0 非出击页误触发）。

---

## [v2.0.0] - 2026-12-12

### 仓库升级与三大模块整合（`KCPS-Bilingual-Vision-Patch` → `KCPS-Toolkit`）
- **目录重整**：重构为三大平级独立模块：`vision-patch/`（双语图像识别补丁）、`hot-reload/`（热重载守护套件）、`game-constants-sync/`（装备与槽位规则自动同步）+ 根目录 `data/slot_exclusions.json` 与自动化工作流。
- **新增模块：KCPS 热重载守护（`hot-reload/`）**：收录自建配置组与附加 Python 脚本监听热重载守护、本地 HTTP 控制接口、`Invoke-KcpsHotReload.ps1` 与一键生成/状态查询批处理脚本。
- **新增模块：装备与槽位规则自动同步（`game-constants-sync/`）**：
  - 提供抗混淆沙盒提取器 `extract_mainjs_rules.mjs`（支持无登录 `--scan-max` 独立扫描官服 `kcs2/js/main.js` 全部 `SlotUtil.excludeEquipList` 分槽位禁用规则）；
  - 新增 GitHub Actions（`.github/workflows/update-slot-exclusions.yml`）每日自动同步官服最新槽位规则至 `data/slot_exclusions.json`（含北上改三 Slot4/5、各改二補/改二偵等全部 34 条规则）；
  - 提供纯 Go 零依赖单文件更新器源码 `updater-go/`（默认内置本仓库 jsDelivr CDN + GitHub Raw 热更源与离线快照兜底，全量外键与完整性自检后原子写回 `GameConstants.sqlite3`）及 PowerShell 同步脚本；
  - 新增 KCPS 进程内零依赖 IronPython 守护套件 `game-constants-sync/kcps-script/`（`装备规则同步守护.py` + 一键生成配置 `.bat`），启动及定时拉取云端规则增量更新数据库，并通过 `FittingService.ResetAsync()` + `InvalidateAllCachesAsync()` 实现**免重启 KCPS 即时热生效**。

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

- `patch/data/patterns.json`：506 条总规则中变更 **232 条**。
- `patch/data/SimplePages.json`：211 条页面中变更 **1 条**（`Sortie_Formation_Abstract`）。
- `patch/data/images/`：共变更 **170 张 PNG**（总计 2,420,991 字节 / 约 2.31 MB）。
