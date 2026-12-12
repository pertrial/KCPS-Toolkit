<#
.SYNOPSIS
    一键生成当前电脑可用的 热重载守护.conf.json（兼容 Windows 自带 PowerShell 5.1 与 PowerShell 7+）。
#>
[CmdletBinding()]
param(
    [switch]$NonInteractive,
    [string]$ExtraConfigDir = '',
    [string]$ExtraScriptDir = ''
)

$ErrorActionPreference = 'Stop'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$pkgRoot = Split-Path -Parent $PSScriptRoot
$daemonPy = Join-Path $pkgRoot '热重载守护.py'
$confPath = Join-Path $pkgRoot '热重载守护.conf.json'
$settingsPath = Join-Path $pkgRoot '热重载配置.json'

if (-not (Test-Path -LiteralPath $daemonPy)) {
    Write-Host "[错误] 未找到热重载本体文件: $daemonPy" -ForegroundColor Red
    exit 1
}

Write-Host '==================================================' -ForegroundColor Cyan
Write-Host '  KCPS 热重载守护 - 一键生成导入配置' -ForegroundColor Cyan
Write-Host '==================================================' -ForegroundColor Cyan
Write-Host "当前插件目录: $pkgRoot"
Write-Host "热重载本体  : $daemonPy"
Write-Host ''

# 1. 生成绑定到当前本机路径的 热重载守护.conf.json
$confObj = @(
    [ordered]@{
        Name = '【热重载守护】'
        List = @(
            [ordered]@{
                Type             = 'KancollePlayerSimulatorKai.MemoWorkflow, KancollePlayerSimulatorKai, Version=1.6.0.2, Culture=neutral, PublicKeyToken=null'
                Guid             = 'c7a93e41-2d84-4f6a-9b1e-8f4d2c6a1001'
                Name             = '热重载守护'
                EnableOnLoad     = $true
                Memo             = @(
                    '═══════════════════════════════════'
                    '  KCPS 热重载引擎 · Live Hot-Reload'
                    '═══════════════════════════════════'
                    ''
                    '无需重启软件、无需手动删旧重导，'
                    '修改本地脚本与配置文件后保存即生效。'
                    ''
                    '【实现原理】'
                    '1. 原生进程内常驻'
                    '   依托 KCPS 内置引擎无感运行，零外部依赖，'
                    '   不改动软件本体，不影响配置自动保存。'
                    ''
                    '2. 实时监听 + 预检防崩'
                    '   后台持续感知本地 .py 与 .conf.json 变更，'
                    '   重载前自动做语法与格式体检，有错直接拦截。'
                    ''
                    '3. 安全无损热替换'
                    '   出击或任务执行中自动排队等空闲，绝不打断；'
                    '   替换完成后自动还原列表顺序与启用状态。'
                    ''
                    '4. 本机控制桥接（支持 AI / 脚本联动）'
                    '   内置仅限本机访问的轻量接口，可直接查状态、'
                    '   触发重载，并精准调整配置组所在位置。'
                    ''
                    '【快捷操作】'
                    '· 状态与日志：双击「查看热重载状态.bat」'
                    '  或访问 http://127.0.0.1:65519/status'
                    '· 手动刷脚本：点击上方「立即触发」重载全部 .py'
                    '· 改监听目录：编辑同目录「热重载配置.json」保存即生效'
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
Write-Host "[成功] 已更新导入配置文件: $confPath" -ForegroundColor Green

# 2. 检查/可选追加自定义监听目录到 热重载配置.json
if (Test-Path -LiteralPath $settingsPath) {
    $rawSettings = [System.IO.File]::ReadAllText($settingsPath, [System.Text.Encoding]::UTF8)
    $settings = $rawSettings | ConvertFrom-Json

    $changed = $false
    if (-not $NonInteractive) {
        Write-Host ''
        Write-Host '默认监听规则（通常直接回车跳过即可）：' -ForegroundColor Yellow
        Write-Host '  - .py 脚本   : 自动发现 KCPS 已加载配置中所有本地 .py 所在目录 + 当前文件夹'
        Write-Host '  - .conf.json : 自动监听 KCPS 安装目录 ({KCPS_DIR}) 及其子目录（自动忽略备份/临时目录）'
        Write-Host ''
        $inConf = Read-Host '如果你的 .conf.json 放在 KCPS 目录之外，可在此粘贴额外目录路径（否则直接回车）'
        if ($inConf) { $ExtraConfigDir = $inConf.Trim().Trim('"') }
        $inPy = Read-Host '如果你有额外的 .py 脚本目录，可在此粘贴目录路径（否则直接回车）'
        if ($inPy) { $ExtraScriptDir = $inPy.Trim().Trim('"') }
    }

    if ($ExtraConfigDir) {
        $list = @($settings.watchConfigDirs)
        if ($list -notcontains $ExtraConfigDir) {
            $list += $ExtraConfigDir
            $settings.watchConfigDirs = $list
            $changed = $true
        }
    }
    if ($ExtraScriptDir) {
        $list = @($settings.watchScriptDirs)
        if ($list -notcontains $ExtraScriptDir) {
            $list += $ExtraScriptDir
            $settings.watchScriptDirs = $list
            $changed = $true
        }
    }
    if ($changed) {
        $newJson = ConvertTo-Json -InputObject $settings -Depth 6
        [System.IO.File]::WriteAllText($settingsPath, $newJson + "`r`n", $utf8NoBom)
        Write-Host "[成功] 已追加自定义监听目录到: $settingsPath" -ForegroundColor Green
    }
}

Write-Host ''
Write-Host '接下来只需 2 步即可启用：' -ForegroundColor Cyan
Write-Host '  1. 打开 KCPS（舰队收藏 肝帝模拟 改），点击左侧底部「打开」按钮（或直接拖拽导入）。'
Write-Host "  2. 选择本目录下的: $confPath"
Write-Host '  3. 导入后【热重载守护】会自动启用，可运行 查看热重载状态.bat 或访问 http://127.0.0.1:65519/status 查看状态。'
Write-Host ''
