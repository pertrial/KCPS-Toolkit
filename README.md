# KCPS-Toolkit

适用于 **KanCollePlayerSimulatorKai（肝帝模拟 改 / KCPS）** 的一站式开源增强套件，整合三大独立模块：

| 模块 | 目录 | 解决的问题 |
|---|---|---|
| **1. 中日文双语图像识别补丁（Plan B）** | [`vision-patch/`](vision-patch/) | 移除模板文字干扰并调优参数，解决开启中文汉化插件时识别失败或卡住，同时完全兼容日文原版界面 |
| **2. 热重载守护（KCPS-HotReload）** | [`hot-reload/`](hot-reload/) | 监听自建 `.conf.json` 配置组与附加 `.py` 脚本改动并安全热重载，附带本地 HTTP 控制接口与状态查询，无需反复手动重启 KCPS |
| **3. 装备与槽位规则自动同步** | [`game-constants-sync/`](game-constants-sync/) | 每次官服实装新改二 / 5 槽舰（如北上改三第 4/5 槽限制）或新补强槽星级门槛时，自动增量更新 `data\GameConstants.sqlite3`，告别“一更新就换装翻页越界卡死、被迫重下整包” |

---

## 快速上手

### 模块一：中日文双语图像识别补丁（[`vision-patch/`](vision-patch/)）

```powershell
# 安装（覆盖前自动备份原 data\patterns.json、data\SimplePages.json 与 data\images\）
pwsh -ExecutionPolicy Bypass -File vision-patch/scripts/install.ps1 -KcpsRoot "你的KCPS目录"

# 还原
pwsh -ExecutionPolicy Bypass -File vision-patch/scripts/restore.ps1 -KcpsRoot "你的KCPS目录"
```

- 详细说明、双语实机回归覆盖面与手动覆盖步骤见 [`vision-patch/README.md`](vision-patch/README.md)。

---

### 模块二：热重载守护（[`hot-reload/`](hot-reload/)）

1. 将 [`hot-reload/`](hot-reload/) 复制到 KCPS 目录（如 `KCPS根目录\KCPS-HotReload\`）；
2. 双击 `一键生成导入配置.bat` 生成并导入 `热重载守护.conf.json`，启用【热重载守护】；
3. 之后修改自建配置组或附加 Python 脚本会自动防抖热重载，也可双击 `查看热重载状态.bat` 或调用 `Invoke-KcpsHotReload.ps1 -Status` 查看状态。

- 详细配置项、HTTP API 与脚本说明见 [`hot-reload/README.md`](hot-reload/README.md)。

---

### 模块三：装备与槽位规则自动同步（[`game-constants-sync/`](game-constants-sync/)）

- 本仓库通过 GitHub Actions（[`.github/workflows/update-slot-exclusions.yml`](.github/workflows/update-slot-exclusions.yml)）每日自动从官服静态前端 `kcs2/js/main.js` 零登录提取最新全舰船分槽位禁用规则，发布至 [`data/slot_exclusions.json`](data/slot_exclusions.json)（约 12 KB）。
- **方式 A · KCPS 内置守护脚本（推荐，零依赖且无需重启 KCPS）**：
  1. 将 [`game-constants-sync/kcps-script/`](game-constants-sync/kcps-script/) 复制到 KCPS 目录（如 `KCPS根目录\KCPS-GameConstantsSync\`）；
  2. 双击 `一键生成导入配置.bat` 生成 `装备规则同步守护.conf.json` 并导入 KCPS；
  3. 启用后启动自动同步 + 每 6 小时静默检查，写入后直接热刷新内存中的 `FittingService` 缓存，**零外部依赖、免重启 KCPS 即时生效**（也可随时点「立即触发」）。
- **方式 B · 单文件双击 `.exe`**：将编译好的 `KCPS装备规则同步.exe`（内置本仓库 jsDelivr CDN + GitHub Raw 热更源与离线快照）放到 KCPS 根目录双击运行（免 Kanxy / 免 Node / 免 Python）。
- **方式 C · PowerShell 命令行**：

```powershell
# 预演检查（自动拉取云端最新 slot_exclusions.json + 读取 poi 或离线 Cache.json）
pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "你的KCPS目录" -DryRun

# 正式备份并同步写入
pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "你的KCPS目录"
```

- 详细说明、自行编译单文件 `.exe` 与高级参数见 [`game-constants-sync/README.md`](game-constants-sync/README.md)。

---

## 目录结构

```text
KCPS-Toolkit/
├── .github/workflows/
│   └── update-slot-exclusions.yml   # 自动从官服 main.js 提取更新 data/slot_exclusions.json
├── data/
│   └── slot_exclusions.json         # 云端静态规则快照（jsDelivr CDN 加速）
├── vision-patch/                    # 模块一：中日文双语图像识别补丁（Plan B）
│   ├── patch/                       #   patterns.json、SimplePages.json、images/、manifest.json
│   └── scripts/                     #   install.ps1、restore.ps1、verify_patch.py
├── hot-reload/                      # 模块二：KCPS-HotReload 热重载守护套件
└── game-constants-sync/             # 模块三：GameConstants.sqlite3 自动同步工具与 Go 单文件源码
    └── updater-go/                  #   纯 Go 零依赖单文件 exe 源码（内置云端地址与快照）
```

## 更新记录

详见 [`CHANGELOG.md`](CHANGELOG.md)。

## 声明

本仓库仅包含图像补丁、参数文件、规则数据与辅助工具，不包含 KCPS 主程序及任何个人账号数据。脚本、工具与文档采用 [MIT License](LICENSE)，游戏相关素材版权归原权利人所有，仅供学习与兼容研究使用。
