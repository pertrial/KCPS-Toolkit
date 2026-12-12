# KCPS 装备与槽位规则自动同步（GameConstants Sync）

解决每次官服更新新改二 / 5 槽舰（如北上改三第 4/5 槽限制、各改二補/改二偵）或补强槽改修星级门槛后，原版 KCPS 因 `data\GameConstants.sqlite3` 缺少隐式规则而算错换装页码、在末页死循环超时的问题。

提供 **3 种使用形态**（共用同一份云端 `data/slot_exclusions.json`）：

---

## 一、KCPS 内置守护脚本（最推荐：零依赖 + 零重启即时热生效）

目录：[`kcps-script/`](kcps-script/)（仅依赖 KCPS 自带 IronPython 3.4 与 .NET 运行时，与 `hot-reload/` 同样用法）：

1. 将 `kcps-script/` 复制到你的 KCPS 目录（如 `KCPS根目录\KCPS-GameConstantsSync\`）；
2. 双击 `一键生成导入配置.bat` 生成绑定到当前路径的 `装备规则同步守护.conf.json`；
3. 在 KCPS 中点击左下角「打开」导入该配置组并保持启用：
   - 每次启动 KCPS 后自动检查云端最新规则（默认 jsDelivr CDN → GitHub Raw → 本地缓存兜底），之后默认每 6 小时静默复查；
   - 直接读取进程内 `GameState.LastConst`（未进游戏时自动回退 `data\Cache.json`）；
   - 先在临时副本校验外键与 SQLite 完整性，有变更时自动备份原库至 `data\backups\` 并单事务增量写入；
   - 写入完成后直接调用进程内 `FittingService.ResetAsync()` + `InvalidateAllCachesAsync()`，**无需重启 KCPS 即可当场热生效**；
   - 可随时点击执行单元上方「立即触发」手动同步，或在同目录 `装备规则同步配置.json` 调整周期与镜像源。

---

## 二、普通用户：单文件双击更新器（不导入配置组时使用）

`updater-go/` 可编译为单个纯 Go 静态可执行文件 **`KCPS装备规则同步.exe`**（零 Node.js / 零 Python / 零 .NET / 零 Kanxy 依赖）：

1. 将 `KCPS装备规则同步.exe` 放入 KCPS 根目录（或任意子目录）并**双击运行**；
2. 程序会自动：
   - 向上探测 `data\GameConstants.sqlite3`；
   - 读取 `config.json` 优先连接本机 `poi` 实时接口，未开 `poi` 时自动回退至 `data\Cache.json`；
   - 默认按顺序从 `pertrial/KCPS-Toolkit` 的 **jsDelivr CDN → GitHub Raw** 热拉取最新 [`data/slot_exclusions.json`](../data/slot_exclusions.json)，断网时无缝回退至程序内置快照；
   - 在临时副本完成增量更新与 `PRAGMA foreign_key_check` + `PRAGMA integrity_check` 双重自检；
   - 有实际变更时先自动备份原库至 `data\backups\GameConstants_YYYYMMDD_HHMMSS.sqlite3`，再原子写回（无变更不写盘、不刷冗余备份）。
3. 写入完成后**重启 KCPS** 生效。

### 自行编译单文件 `.exe`（Go 1.24+）

```powershell
cd game-constants-sync/updater-go
$env:CGO_ENABLED = "0"
$env:GOOS = "windows"
$env:GOARCH = "amd64"
go build -trimpath -ldflags="-s -w" -o KCPS装备规则同步.exe .
```

### 常用命令行参数

- `--dry-run`：仅预演不修改数据库
- `--offline`：纯离线模式（只读 `Cache.json` 与内置/本地规则）
- `--rules-url <URL>`：指定自定义远程 `slot_exclusions.json`（可重复传多个）
- `--rules-json <路径>`：指定本地 `slot_exclusions.json`
- `--db <路径>`：手动指定 `GameConstants.sqlite3` 路径
- `--json`：输出 JSON 格式报告

---

## 二、PowerShell 脚本方式

```powershell
# 预演（默认自动拉取本仓库云端规则 + poi/Cache.json）
pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "你的KCPS目录" -DryRun

# 正式写入
pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "你的KCPS目录"

# 直接从本机缓存的官服 kcs2/js/main.js 沙盒提取并同步
pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "你的KCPS目录" -MainJsPath "你的main.js路径"
```

---

## 三、云端自动维护原理

- [`.github/workflows/update-slot-exclusions.yml`](../.github/workflows/update-slot-exclusions.yml) 每日定时（也支持手动触发）从官服静态服务器下载最新 `kcs2/js/main.js`，运行 `extract_mainjs_rules.mjs --scan-max 1500` 在隔离 Node `vm` 中直接执行官服原版 `SlotUtil.excludeEquipList` 提取全部舰船槽位禁用规则，自动更新 [`data/slot_exclusions.json`](../data/slot_exclusions.json) 与 `updater-go/slot_exclusions.json`。
