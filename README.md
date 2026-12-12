# KCPS Bilingual Vision Patch（原版 KCPS 中日文双语视觉补丁 · Plan B）

面向 **KanCollePlayerSimulatorKai（肝帝模拟 改 / KCPS）** 的中日文双语图像识别模板补丁（Plan B）。

通过 **Alpha 通道掩码去文字化**、**灰度匹配（`Gray: true`）切换** 与 **差异阈值（`DifferenceThreshold`）调优**，解决在启用简体中文汉化插件（如 Kanxy / `poi-plugin-kancolle-chs`）时原版日文视觉模板识别失败或流程卡死的问题，同时尽量保留对日文原版游戏界面的兼容设计。

> 本仓库**仅包含**双语视觉模板补丁资产与安装/回滚/校验脚本，**不包含** KCPS 主程序及任何个人账号或运行配置数据。

---

## 补丁内容与统计

当前版本：**`v1.0.0-planB-v8`**（基于原版 KCPS `data/patterns.json` 与 `data/images/` 的最小白名单差量抽取）：

| 资产类型 | 路径 | 数量 / 统计 | 说明 |
| --- | --- | --- | --- |
| 规则配置 | `patch/data/patterns.json` | 共 **506** 条规则，其中修改 **207** 条（新增 0 / 删除 0），约 **87.7 KB** | 保留 KCPS 原生 JSON 格式（UTF-8 BOM），包含 `Gray` 与 `DifferenceThreshold` 调优 |
| 模板图片 | `patch/data/images/*.png` | 修改 **144** 张 PNG（新增 0 张），共 **1,686,841 字节（约 1.61 MB）** | 仅收录发生实际变更的模板，其余 370 张未变更原版 PNG 保持不动 |
| 校验清单 | `patch/manifest.json` | 全量 SHA-256 与版本细化标注 | 记录 `patterns.json` 与全部 144 张 PNG 的精确大小、哈希及 v4–v8 细化项 |

<details>
<summary>按界面模块展开变更分布</summary>

- **修改 PNG（144 张）**：工厂 `Factory` (51)、出击 `Sortie` (34)、远征 `Expedition` (15)、编成 `Organize` (14)、入渠 `Docking` (9)、改装 `Refit` (8)、母港 `Home` (3)、演习 `Exercise` (2)、启动 `GameStart` (2)、补给 `Supply` (2)、获取 `Get` (1)、奖励 `GetReward` (1)、网络错误 `NetworkError` (1)、任务 `Quest` (1)。
- **修改规则（207 条）**：出击 `Sortie` (56)、工厂 `Factory` (55)、编成 `Organize` (32)、远征 `Expedition` (23)、入渠 `Docking` (11)、改装 `Refit` (10)、母港 `Home` (6)、补给 `Supply` (5)、演习 `Exercise` (3)、启动 `GameStart` (2)、获取 / 奖励 / 网络错误 / 任务各 1 条。其中 142 条伴随模板图片修改，65 条为纯 `Gray` / `DifferenceThreshold` 参数调优。

</details>

---

## 实测覆盖状态

本补丁的验证状态如实说明如下，未覆盖场景欢迎通过 Issue / PR 反馈：

- **已在官服简中汉化环境实测通过（对应 Plan B v1–v8）**：
  - 母港主界面与日常循环
  - 远征出发与远征返航结算（含继续标识与评价界面）
  - 编成（舰队切换、选船与排序/筛选）
  - 改装（含普通装备槽及**补强增设槽**选装界面）
  - 入渠（选船、高速修复勾选与入渠确认）
  - 补给与工厂拆船
  - 常规海域出击（海图选择、罗盘与弹窗、夜战确认、战果结算与继续标识等）
- **尚未完成全流程实测（欢迎社区反馈）**：
  - 关闭汉化插件后的**纯日文官服**全套端到端回归测试
  - 活动海域（限时地图、多阶段血条与锁船全流程）
  - 基地航空队（陆航配置与出击）
  - 明石改修工厂
  - 大型舰建造等低频界面

---

## 快速安装指南

### 方式一：一键 PowerShell 脚本安装（推荐）

需要 PowerShell 7（`pwsh`）或 Windows PowerShell，无需任何第三方依赖。

1. **先做 Dry-Run 预演**（仅校验补丁 SHA-256 与检查目标路径，不写入任何文件）：

```powershell
pwsh -ExecutionPolicy Bypass -File scripts/install.ps1 -KcpsRoot "D:\Games\KanCollePlayerSimulatorKai" -DryRun
```

2. **执行正式安装**（会自动校验 SHA-256，并在覆盖前强制备份原版文件）：

```powershell
pwsh -ExecutionPolicy Bypass -File scripts/install.ps1 -KcpsRoot "D:\Games\KanCollePlayerSimulatorKai"
```

安装脚本会自动完成以下操作：
- 校验 `patch/data/patterns.json` 与全部 144 张 PNG 的 SHA-256 哈希；
- 将目标目录原有的 `data/patterns.json` 与将被覆盖的原版图片备份至 `<KcpsRoot>\backup_bilingual_patch_<yyyyMMdd_HHmmss>\`，并生成 `restore_meta.json`；
- 覆盖写入补丁版 `patterns.json` 与 144 张模板图片。

> [!IMPORTANT]
> **必须重启 KCPS 才能生效**：原版 KCPS 在启动阶段会将视觉模板一次性加载至内存 / CUDA 显存中。覆盖文件后，请**完全关闭并重新启动 KCPS**，新的双语模板才会生效。

### 方式二：手动安装

1. 手动备份 `<KcpsRoot>\data\patterns.json` 及 `<KcpsRoot>\data\images\` 文件夹；
2. 将本仓库 `patch/data/patterns.json` 覆盖到 `<KcpsRoot>\data\patterns.json`；
3. 将本仓库 `patch/data/images/` 下的 144 张 PNG 覆盖到 `<KcpsRoot>\data\images/`（**切勿清空原 `images` 目录**，其余 370 张未变更的原版图片仍需保留）；
4. 完全关闭并重新启动 KCPS。

---

## 一键回滚指南

如需还原至安装前的原版模板，可直接运行回滚脚本（默认自动定位最新的 `backup_bilingual_patch_*` 备份目录）：

```powershell
# 预演回滚（不修改文件）
pwsh -ExecutionPolicy Bypass -File scripts/restore.ps1 -KcpsRoot "D:\Games\KanCollePlayerSimulatorKai" -DryRun

# 执行无损回滚
pwsh -ExecutionPolicy Bypass -File scripts/restore.ps1 -KcpsRoot "D:\Games\KanCollePlayerSimulatorKai"
```

如需指定历史备份目录，可附加 `-BackupDir "backup_bilingual_patch_20261212_120000"`。回滚完成后同样需要**重启 KCPS**。

---

## 补丁完整性自检

仓库内置零依赖 Python 校验脚本（仅使用 Python 标准库），可用于核对 `patch/manifest.json`、`patterns.json`、全部 144 张 PNG 的 SHA-256 以及全仓隐私/本机路径卫生检查：

```powershell
python scripts/verify_patch.py
```

---

## 仓库目录结构

```text
KCPS-Bilingual-Vision-Patch/
├── patch/
│   ├── manifest.json          # 补丁版本、规则变更摘要与全量 SHA-256 清单
│   └── data/
│       ├── patterns.json      # 调优后的双语视觉匹配规则（506 条，变更 207 条）
│       └── images/            # 144 张修改后的双语视觉模板 PNG
├── scripts/
│   ├── install.ps1            # 一键校验、自动备份与安装脚本（支持 -DryRun）
│   ├── restore.ps1            # 一键无损回滚脚本（支持 -DryRun）
│   └── verify_patch.py        # 补丁完整性与隐私卫生自检脚本
├── CHANGELOG.md               # Plan B v1–v8 演进与官服实机修复记录
├── LICENSE                    # MIT 协议（适用于脚本与文档）
└── README.md
```

---

## 开源协议与版权免责声明

- **脚本与文档协议**：本仓库中的脚本（`scripts/`）与文档（`README.md`、`CHANGELOG.md` 等）采用 [MIT License](LICENSE) 开源。
- **不包含主程序与私人数据**：本仓库不分发 KanCollePlayerSimulatorKai 主程序，不包含任何账号信息、Cookie/Token、代理配置、缓存或日志文件。
- **素材与版权声明**：`patch/data/` 中的视觉模板补丁基于原版 KCPS 视觉模板进行二次适配（Alpha 掩码去文字化与匹配阈值调优）。《舰队 Collection（艦隊これくしょん -艦これ-）》游戏界面与美术素材版权归原权利人（C2Praparat / KADOKAWA / DMM GAMES）所有，原版 KCPS 相关权益归其原作者所有。本补丁仅限个人学习与多语言界面兼容性研究使用，请遵守游戏服务条款并自行承担使用风险。
