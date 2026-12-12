# KCPS Bilingual Vision Patch

适用于 **KanCollePlayerSimulatorKai（肝帝模拟 改 / KCPS）** 的中日文通用图像识别补丁。

通过移除模板中的文字干扰并配套调优匹配参数，解决开启中文汉化插件时 KCPS 识别失败或卡住的问题，同时兼容日文原版界面。

---

## 使用方法

> **注意**：`patch/data/patterns.json` 与 `patch/data/images/` **必须配套覆盖**（只换图片不换参数无法正常识别）。覆盖完成后请**完全关闭并重启 KCPS** 生效。

### 方式一：一键脚本（自动备份）

```powershell
# 安装（覆盖前会自动备份原文件）
pwsh -ExecutionPolicy Bypass -File scripts/install.ps1 -KcpsRoot "你的KCPS目录"

# 需要还原时
pwsh -ExecutionPolicy Bypass -File scripts/restore.ps1 -KcpsRoot "你的KCPS目录"
```

### 方式二：手动覆盖

1. 备份你原 KCPS 目录下的 `data\patterns.json` 和 `data\images\`；
2. 将本仓库 `patch/data/patterns.json` 覆盖到 KCPS 的 `data\patterns.json`；
3. 将 `patch/data/images/` 内的图片覆盖到 KCPS 的 `data\images\`（**不要清空原文件夹**，保留其余未改动原图）；
4. 重启 KCPS。

---

## 说明

- **已双语实机实测（纯日文 + 中文汉化）**：
  - 官服中文汉化高频与陆航流程：母港、远征、编成、改装（含补强增设槽）、入渠、补给、拆船、常规出击与结算、6-5 基地航空队 5×2 全 10 态木牌与航空队/飞机选择、常规与远征活动不可用标识；
  - 沙盒纯日文 vs 中文汉化双语对称回归（132 张双语实图，506 条规则全量扫描：**123 项双语同时命中，0 项单边失效，0 误判**）：覆盖母港、编成、改装、补给、入渠、工厂（普通建造、大型舰建造警告与实页、开发、解体、废弃）、明石改修菜单、任务、演习、远征、常规出击、6-5 陆航，以及**活动海域（含大淀提示、作战详报、甲/乙/丙/丁难度标识、更改作战计划、难度选择、难度确认与活动陆航）**。
- **已三端图集交叉验证（官方日文 vs 汉化图集）**：活动海域翻页箭头（Page 2/3/4）、甲难度不可选提示、游击部队标识及解除联合舰队弹窗模板。
- 详细更新记录见 [CHANGELOG.md](CHANGELOG.md)。

## 声明

本仓库仅包含图像补丁、参数文件与辅助脚本，不包含 KCPS 主程序及任何个人数据。脚本与文档采用 [MIT License](LICENSE)，游戏相关素材版权归原权利人所有，仅供学习与兼容研究使用。
