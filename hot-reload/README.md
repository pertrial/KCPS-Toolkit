# KCPS 热重载守护（KCPS-HotReload）

为 **舰队收藏 肝帝模拟 改（KanCollePlayerSimulatorKai / KCPS）** 提供**进程内实时热重载**能力：
修改本地附加 Python 脚本（`*.py`）或配置组文件（`*.conf.json`）后，**保存即自动生效**，无需重启 KCPS，也无需手动删除旧配置再重新拖入。

---

## 核心特性与零依赖说明

- **零额外依赖**：完全运行在 KCPS 进程内部，直接复用 KCPS 自带的 **IronPython 3.4** 与 **.NET Desktop Runtime**。
  - 无需安装 Python
  - 无需安装 PowerShell 7（所有 `.bat` / `.ps1` 脚本均原生兼容 Windows 10/11 自带的 PowerShell 5.1）
  - 无需管理员权限（本地 HTTP 控制接口使用 loopback `TcpListener`，不改注册表、不改 KCPS 任何程序文件）
- **本地 `.py` 附加脚本热重载**：
  - 自动发现当前已加载配置中所有本地 `.py` 所在目录，无需手动逐个填写路径。
  - 重载前先调用 KCPS 同款 IronPython 引擎离线**预编译校验语法**，有语法错误直接拦截，不会破坏正在运行的任务。
  - 正在执行中的执行单元自动进入**空闲延迟队列**，等当前任务结束后自动补刷，并完整还原启用/禁用状态。
- **`.conf.json` 配置组热替换**：
  - 使用 KCPS 同款 `Newtonsoft.Json` 解析（兼容无引号键名和注释），格式错误直接拦截。
  - 默认只替换**当前 KCPS 中已经加载的同名配置组**，不会把未加载的新文件误导入污染列表。
  - 自动保留配置组在左侧列表中的**原有顺序**以及各个执行单元的**启用/禁用状态**。
  - 支持在导入、热替换或单独调用时**精准指定配置组的目标位置**（按 `insertIndex`、`insertBefore`、`insertAfter` 直接放进对应分类下，方便 AI 或脚本编排列表顺序）。
  - 默认自动忽略 `.work`、`backups`、`.git`、`temp` 等目录及 `.tmp`/`.bak` 临时文件，防止备份误触。
- **安全挂载（不阻断 `default.json` 自动保存）+ 本地 HTTP 接口**：
  - 使用 `MemoWorkflow` 挂载脚本且 `OnRenderUserControl()` 固定返回 `None`，彻底规避 KCPS 1.6.0.2 中 `CustomScriptWorkflow.UserControl` 未标记 `[JsonIgnore]` 导致后台保存 `default.json` 静默失败的缺陷。
  - 内置 `http://127.0.0.1:65519` 本机接口，可通过 `查看热重载状态.bat`、PowerShell 脚本、浏览器或 AI Agent 随时查看运行状态/日志并触发热重载与列表位置编排。

---

## 文件夹结构

```text
KCPS-HotReload/
├── README.md                    # 本使用说明
├── 热重载守护.py                 # 热重载核心本体（纯 KCPS 内置环境运行）
├── 热重载配置.json               # 守护配置文件（支持保存后自动热更新）
├── 热重载守护.conf.json          # KCPS 导入配置组文件
├── 一键生成导入配置.bat           # 双击自动绑定本机路径到 热重载守护.conf.json
├── 查看热重载状态.bat             # 双击查看当前守护运行状态与最近日志
├── Invoke-KcpsHotReload.ps1     # 命令行工具（兼容 Windows PowerShell 5.1 / 7+）
└── scripts/
    └── Setup-HotReload.ps1      # 供一键批处理调用的配置向导脚本
```

---

## 一分钟快速上手

整个 `KCPS-HotReload` 文件夹可以解压放在**电脑任意位置**（建议放在 KCPS 同级或子目录下，避免移动文件夹导致路径失效）。

### 方式一：一键安装（推荐）

1. 双击运行 **`一键生成导入配置.bat`**。
   - 脚本会自动把你当前电脑上 `热重载守护.py` 的真实路径写入 `热重载守护.conf.json`。
   - 如果你的 `.conf.json` 就在 KCPS 目录（或其子目录）里，直接按两次回车即可；如果你的配置文件放在 KCPS 目录之外，可按提示粘贴那个目录路径。
2. 打开 KCPS，点击左侧配置列表下方的 **「打开」** 按钮（或直接把 `热重载守护.conf.json` 拖进左侧列表）。
3. 导入后会出现配置组 **`【热重载守护】`** 并自动勾选启用。双击 **`查看热重载状态.bat`**（或浏览器打开 `http://127.0.0.1:65519/status`）确认 `running: true` 即可：
   ```text
   running: true
   [INFO] 监听 Python 目录: ...
   [INFO] 监听配置组目录: ...
   [INFO] 热重载守护已启动
   ```

> **提示**：以后只要不删除 `【热重载守护】` 配置组，每次启动 KCPS 时都会自动启动热重载守护。如果你之后移动了 `KCPS-HotReload` 文件夹的位置，重新双击一次 `一键生成导入配置.bat` 并重新导入即可。

### 方式二：纯手动导入（不运行批处理）

1. 在 KCPS 中打开/拖入 `热重载守护.conf.json`。
2. 选中 `【热重载守护】→ 热重载守护`，点击右侧 **「设置脚本」**，选择本目录下的 `热重载守护.py`。
3. 确认已勾选 **「使用附加Python脚本」** 与 **「载入时启用」**，然后勾选左侧启用复选框即可。

---

## 日常使用方法

### 1. 自动热重载（保存即生效）

- **修改 `.py` 脚本**：用任意编辑器修改并保存你正在使用的本地附加脚本（如远征调度、编成助手等），约 `0.5` 秒后 KCPS 会自动完成语法检查并重载所有引用该脚本的执行单元，日志栏会显示成功数量和变更行数（如 `+5/-2 行`）。
- **修改 `.conf.json` 配置**：修改并保存某个已在 KCPS 中加载的 `.conf.json` 文件，约 `0.5` 秒后 KCPS 会自动热替换同名配置组，保持列表原位和启用状态不变。

### 2. 在 KCPS 内快捷操作

- **立即重载全部本地 `.py`**：在 KCPS 中选中 `【热重载守护】→ 热重载守护`，点击右侧的 **「立即触发」** 即可手动全量重载全部本地附加脚本。
- **修改守护配置**：直接用记事本/编辑器修改 `热重载配置.json` 并保存，守护会自动检测并重新加载监听目录（也可通过 `Invoke-KcpsHotReload.ps1 -ReloadSettings` 触发）。
- **查看状态与实时日志**：双击 **`查看热重载状态.bat`**，或在浏览器打开 `http://127.0.0.1:65519/status`，同时所有日志也会同步写入 KCPS 官方日志文件（`data/logs/KCPS*.log`）。

### 3. 命令行与本地 HTTP 接口

可直接双击 **`查看热重载状态.bat`**，或在 PowerShell（5.1 或 7 均可）中运行 `Invoke-KcpsHotReload.ps1`：

```powershell
# 查看守护状态、监听目录、已加载配置组与最近日志
.\Invoke-KcpsHotReload.ps1 -Status

# 手动重载全部本地 .py 脚本
.\Invoke-KcpsHotReload.ps1 -AllScripts

# 手动重载单个指定 .py 脚本
.\Invoke-KcpsHotReload.ps1 -ScriptPath 'C:\KCPS\脚本\远征调度.py'

# 手动热替换指定 .conf.json（仅替换已加载的同名组）
.\Invoke-KcpsHotReload.ps1 -ConfigPath 'C:\KCPS\配置\我的出击.conf.json'

# 如果该 .conf.json 尚未加载到 KCPS，加上 -ImportIfMissing 主动导入，并直接放到目标位置
.\Invoke-KcpsHotReload.ps1 -ConfigPath 'C:\KCPS\配置\新配置.conf.json' -ImportIfMissing -InsertBefore '【热重载守护】'
.\Invoke-KcpsHotReload.ps1 -ConfigPath 'C:\KCPS\配置\新配置.conf.json' -ImportIfMissing -InsertAfter '【自动出击扩展海域】'
.\Invoke-KcpsHotReload.ps1 -ConfigPath 'C:\KCPS\配置\新配置.conf.json' -ImportIfMissing -InsertIndex 0

# 直接调整 KCPS 中已加载配置组的位置（支持单个或多个按相对顺序一起移动，支持上移和下移）
.\Invoke-KcpsHotReload.ps1 -MoveGroup '我的配置组' -InsertAfter '【自动出击扩展海域】'
.\Invoke-KcpsHotReload.ps1 -MoveGroup '配置A','配置B' -InsertBefore '【热重载守护】'
.\Invoke-KcpsHotReload.ps1 -MoveGroup '我的配置组' -InsertIndex 0

# 强制忽略“正在执行中”检查（慎用）
.\Invoke-KcpsHotReload.ps1 -ScriptPath 'C:\KCPS\脚本\测试.py' -Force

# 让守护重新读取 热重载配置.json
.\Invoke-KcpsHotReload.ps1 -ReloadSettings
```

也支持任何语言/工具（或 AI Agent）直接请求本机 HTTP 接口（默认 `http://127.0.0.1:65519`）：

| 方法与路径 | 说明 | 请求体示例 (JSON) |
|---|---|---|
| `GET /status` | 查询状态、监听目录、所有已加载配置组（含 0-based `index`）和日志 | 无 |
| `POST /reload-script` | 重载指定或全部本地 `.py` | `{"path": "C:\\...\\demo.py", "force": false}`（`path` 为 `null` 则重载全部） |
| `POST /reload-config` | 热替换/导入 `.conf.json`，并可选直接定位到目标位置 | `{"path": "C:\\...\\a.conf.json", "importIfMissing": true, "insertBefore": "【热重载守护】"}`（支持 `insertIndex` / `insertBefore` / `insertAfter`） |
| `POST /move-group` | 将已加载的指定配置组移动到目标位置（支持上移/下移与批量保序） | `{"names": ["配置A", "配置B"], "after": "【自动出击扩展海域】"}`（支持 `index` / `before` / `after`，`-1` 表示末尾） |
| `POST /reload-settings` | 重新加载 `热重载配置.json` 并重建监听 | `{}` |

> **AI 编排典型用法**：先调 `GET /status` 读取当前列表的 `groups`（每个组都有 `index` 和 `name`），再直接调用 `POST /reload-config`（带 `insertAfter` / `insertBefore` / `insertIndex`）或 `POST /move-group`，即可把生成/修改的配置组一步放到准确位置。

### 4. 通过 KCPS 内置事件触发

在 KCPS 的其他执行单元中发送 `UserEvent` 消息也可以触发热重载：

- `HotReload:Scripts`：重载全部本地 `.py`
- `HotReload:Script:<绝对路径>`：重载指定 `.py`
- `HotReload:Config:<绝对路径>`：热替换指定 `.conf.json`

---

## `热重载配置.json` 配置说明

`热重载配置.json` 位于 `热重载守护.py` 同目录下，修改保存后会自动生效。路径中支持占位符：
- `{KCPS_DIR}`：自动解析为当前运行的 KCPS 根目录
- `{SCRIPT_DIR}`：自动解析为 `热重载守护.py` 所在目录
- 支持环境变量（如 `%USERPROFILE%`）和相对路径

| 字段 | 默认值 | 说明 |
|---|---|---|
| `watchScriptDirs` | `["{SCRIPT_DIR}"]` | 额外监听的 `.py` 目录列表 |
| `watchConfigDirs` | `["{KCPS_DIR}"]` | 监听的 `.conf.json` 目录列表（配置放在 KCPS 目录外时请加到这里） |
| `autoDiscoverScriptDirs` | `true` | 是否自动扫描 KCPS 当前已加载配置中所有本地 `.py` 所在目录并加入监听 |
| `autoReloadScripts` | `true` | 是否开启 `.py` 文件保存自动热重载 |
| `autoReloadConfigs` | `true` | 是否开启 `.conf.json` 文件保存自动热替换 |
| `autoLoadNewConfigFiles` | `false` | 监听到未加载的新 `.conf.json` 时是否自动导入（默认关闭，防误导入） |
| `includeSubdirectories` | `true` | 是否递归监听子目录 |
| `debounceMs` | `450` | 文件保存防抖毫秒数（合并编辑器连续写入） |
| `httpEnabled` | `true` | 是否启动本机 HTTP 控制接口 |
| `httpPort` | `65519` | 本机 HTTP 接口端口（仅绑定 `127.0.0.1`） |
| `restoreEnabledState` | `true` | 热替换 `.conf.json` 后是否还原原启用/禁用状态 |
| `preserveGroupOrder` | `true` | 热替换已加载的 `.conf.json` 后是否还原原位置；同一文件内新增的配置组会自动按文件内顺序紧邻同文件组落位（若本次请求显式传入 `insertIndex`/`insertBefore`/`insertAfter` 则以显式位置为准） |
| `newGroupInsertIndex` | `null` | 可选：新导入配置组的默认 0-based 位置索引（`null` 表示不干预，追加到末尾；`-1` 表示末尾） |
| `newGroupInsertBefore` | `null` | 可选：新导入配置组默认插入到指定名称配置组之前（优先级高于 `After` 与 `Index`） |
| `newGroupInsertAfter` | `null` | 可选：新导入配置组默认插入到指定名称配置组之后 |
| `skipExecutingWaitSeconds` | `300` | 目标正在执行时，在延迟队列中最多等待补刷的秒数 |
| `ignoreDirNames` | `[".work", "backups", ".git", ...]` | 监听根目录下的忽略子目录名列表 |
| `ignoreFileNames` | `["热重载守护.py", "default.json", ...]` | 忽略的文件名列表 |

---

## 注意事项与安全边界

1. **不会热重载守护自身**：为防止自杀式卸载，`热重载守护.py` 与 `热重载守护.conf.json` 均在忽略列表中。如未来需要升级 `热重载守护.py` 本体，在 KCPS 中先取消勾选启用再重新勾选（或删除配置组后重新导入）即可。
2. **远程脚本不参与本地监听**：引用 `https://...` 的在线脚本不在本地文件监听范围内，仅对本地 `.py` 生效。
3. **运行中保护**：若某个脚本或配置组正在执行出击/远征/改装，热重载不会强行打断，而是放入延迟队列，每 2 秒检查一次，等它空闲后自动完成重载。
4. **配置组匹配规则**：`.conf.json` 热替换按配置组的 **`Name`** 匹配。如果你把文件里的配置组改名了，原同名组不会被匹配到；此时可用命令行 `-ImportIfMissing` 主动导入新组，或在 KCPS 里手动删旧导新。

---

## 常见问题排查

- **改完 `.conf.json` 没反应？**
  1. 先运行 **`查看热重载状态.bat`** 查看 `watchedConfigDirs` 是否包含你的文件所在路径；若配置放在 KCPS 目录之外，编辑 `热重载配置.json` 把它加到 `watchConfigDirs` 并保存。
  2. 确认该配置组已经先导入到 KCPS 中，且配置组 `Name` 与文件中的一致。
  3. 确认文件不在 `.work` / `backups` 等被忽略的子目录中。
- **改完 `.py` 没反应？**
  1. 确认该脚本已经在某个执行单元中被引用为**本地路径**（且勾选了「使用附加Python脚本」）。
  2. 若是刚刚新加的脚本目录，运行 `.\Invoke-KcpsHotReload.ps1 -ReloadSettings` 触发一次自动发现。
  3. 通过 **`查看热重载状态.bat`** 查看 `logs` 是否报了 **「Python 语法预编译失败」**——修复语法后重新保存即可自动生效。
- **HTTP 端口 `65519` 启动失败？**
  - 说明本机该端口被其他程序占用（或重复导入了两个 `【热重载守护】` 配置组）。删除多余的配置组，或在 `热重载配置.json` 中把 `httpPort` 改为其他端口（如 `65520`）后重启守护即可。
