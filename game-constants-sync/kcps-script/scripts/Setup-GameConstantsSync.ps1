<#
.SYNOPSIS
    一键生成当前电脑可用的 装备规则同步守护.conf.json（兼容 Windows 自带 PowerShell 5.1 与 PowerShell 7+）。
#>
[CmdletBinding()]
param(
    [switch]$NonInteractive
)

$ErrorActionPreference = 'Stop'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$pkgRoot  = Split-Path -Parent $PSScriptRoot
$daemonPy = Join-Path $pkgRoot '装备规则同步守护.py'
$confPath = Join-Path $pkgRoot '装备规则同步守护.conf.json'

if (-not (Test-Path -LiteralPath $daemonPy)) {
    Write-Host "[错误] 未找到守护脚本本体: $daemonPy" -ForegroundColor Red
    exit 1
}

Write-Host '==================================================' -ForegroundColor Cyan
Write-Host '  KCPS 装备规则同步守护 - 一键生成导入配置' -ForegroundColor Cyan
Write-Host '==================================================' -ForegroundColor Cyan
Write-Host "当前插件目录: $pkgRoot"
Write-Host "守护脚本本体: $daemonPy"
Write-Host ''

$confObj = @(
    [ordered]@{
        Name = '【装备规则同步守护】'
        List = @(
            [ordered]@{
                Type             = 'KancollePlayerSimulatorKai.MemoWorkflow, KancollePlayerSimulatorKai, Version=1.6.0.2, Culture=neutral, PublicKeyToken=null'
                Guid             = 'f4b28d19-6a3c-4e85-9f12-3c7e5a9b2001'
                Name             = '装备规则同步守护'
                EnableOnLoad     = $true
                Memo             = @(
                    '═══════════════════════════════════'
                    '  KCPS 装备规则自动同步守护'
                    '═══════════════════════════════════'
                    ''
                    '官服更新新改二 / 5槽舰 / 补强槽星级规则后，'
                    '无需重下 KCPS 整包、无需重启软件，自动补齐数据库并热生效。'
                    ''
                    '【工作原理】'
                    '1. 零外部依赖'
                    '   依托 KCPS 内置 IronPython 与 .NET 运行时，'
                    '   不依赖 Node.js / Python / Kanxy 或任何外部工具。'
                    ''
                    '2. 云端热拉取 + 离线兜底'
                    '   自动从 pertrial/KCPS-Toolkit 拉取 12 KB 最新槽位规则，'
                    '   合并进程内 GameState.LastConst（或离线 Cache.json）。'
                    ''
                    '3. 预检备份 + 即时热刷新'
                    '   先在临时副本跑外键与完整性双检，有变更才备份原库并增量写入，'
                    '   写入后自动刷新 FittingService 缓存，无需重启 KCPS。'
                    ''
                    '【快捷操作】'
                    '· 立即检查同步：点击上方「立即触发」'
                    '· 修改检查周期或镜像源：编辑同目录「装备规则同步配置.json」'
                ) -join "`r`n"
                EnableScript     = $true
                Script           = $daemonPy
                TriggerOnEnabled = $false
            }
        )
    }
)

$confJson = ConvertTo-Json -InputObject $confObj -Depth 6
[System.IO.File]::WriteAllText($confPath, $confJson + "`r`n", $utf8NoBom)
Write-Host "[成功] 已生成导入配置文件: $confPath" -ForegroundColor Green
Write-Host ''
Write-Host '接下来只需 2 步即可启用：' -ForegroundColor Cyan
Write-Host '  1. 打开 KCPS（舰队收藏 肝帝模拟 改），点击左侧底部「打开」按钮（或直接拖拽导入）。'
Write-Host "  2. 选择本目录下的: $confPath"
Write-Host '  3. 导入后【装备规则同步守护】会自动启用并在启动后自动同步；也可随时点击「立即触发」。'
Write-Host ''
