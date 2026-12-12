#requires -Version 7.0
<#
.SYNOPSIS
    自动同步/补录原版 KCPS 的 data\GameConstants.sqlite3 装备适性与分槽位限制规则。

.DESCRIPTION
    默认从 pertrial/KCPS-Toolkit 云端（jsDelivr CDN + GitHub Raw）拉取最新官服槽位禁用规则
    slot_exclusions.json（断网自动回退本地内置副本），也支持直接从本机缓存的 kcs2/js/main.js
    沙盒提取；结合本机 poi 实时接口或离线 data\Cache.json 中的 api_start2，幂等增量更新
    GameConstants.sqlite3。

.EXAMPLE
    pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "D:\Games\KanCollePlayerSimulatorKai" -DryRun

.EXAMPLE
    pwsh -ExecutionPolicy Bypass -File game-constants-sync/Sync-KcpsGameConstants.ps1 -KcpsRoot "D:\Games\KanCollePlayerSimulatorKai"
#>

[CmdletBinding()]
param(
    [string]$KcpsRoot = '',
    [switch]$DryRun,
    [switch]$OfflineOnly,
    [string]$MainJsPath = '',
    [string]$RulesJson = '',
    [string[]]$RulesUrl = @(),
    [string]$DbPath = '',
    [string]$BackupDir = '',
    [switch]$JsonOutput
)

$ErrorActionPreference = 'Stop'

$syncDir     = $PSScriptRoot
$repoRoot    = Split-Path -Parent $syncDir
$normalizePy = Join-Path $syncDir 'normalize_const.py'
$extractMjs  = Join-Path $syncDir 'extract_mainjs_rules.mjs'
$syncPy      = Join-Path $syncDir 'sync_game_constants.py'
$repoRules   = Join-Path $repoRoot 'data\slot_exclusions.json'

$defaultUrls = @(
    'https://cdn.jsdelivr.net/gh/pertrial/KCPS-Toolkit@main/data/slot_exclusions.json',
    'https://raw.githubusercontent.com/pertrial/KCPS-Toolkit/main/data/slot_exclusions.json'
)

foreach ($reqFile in @($normalizePy, $syncPy)) {
    if (-not (Test-Path -LiteralPath $reqFile)) { throw "缺少必要引擎文件: $reqFile" }
}

# 1. 定位 KcpsRoot 与 DbPath
if (-not $DbPath) {
    if ([string]::IsNullOrWhiteSpace($KcpsRoot)) {
        $probe = @((Get-Location).Path, $syncDir, $repoRoot) | Where-Object { Test-Path (Join-Path $_ 'data\GameConstants.sqlite3') } | Select-Object -First 1
        if ($probe) {
            $KcpsRoot = $probe
        } else {
            $KcpsRoot = Read-Host '请输入 KanCollePlayerSimulatorKai 根目录路径 (例如 D:\Games\KanCollePlayerSimulatorKai)'
        }
    }
    $KcpsRoot = $KcpsRoot.Trim().Trim('"')
    if ([string]::IsNullOrWhiteSpace($KcpsRoot) -or -not (Test-Path -LiteralPath $KcpsRoot -PathType Container)) {
        throw "KCPS 根目录不存在: $KcpsRoot"
    }
    $DbPath = Join-Path $KcpsRoot 'data\GameConstants.sqlite3'
} else {
    if ([string]::IsNullOrWhiteSpace($KcpsRoot)) {
        $parent = Split-Path -Parent (Resolve-Path $DbPath).Path
        $KcpsRoot = if ((Split-Path -Leaf $parent) -ieq 'data') { Split-Path -Parent $parent } else { $parent }
    }
}

if (-not (Test-Path -LiteralPath $DbPath -PathType Leaf)) {
    throw "未找到目标数据库: $DbPath"
}
if (-not $BackupDir) {
    $BackupDir = Join-Path (Split-Path -Parent $DbPath) 'backups'
}
$cachePath = Join-Path $KcpsRoot 'data\Cache.json'

# 2. 解析 config.json 中的 poi 连接配置（兼容无引号键名）
function Get-PoiConnFromConfig([string]$root) {
    $cfgFile = Join-Path $root 'config.json'
    if (-not (Test-Path -LiteralPath $cfgFile)) { return $null }
    $raw = Get-Content -LiteralPath $cfgFile -Raw -Encoding UTF8
    $pm = [regex]::Match($raw, '(?m)["'']?Port["'']?\s*:\s*(\d+)')
    if (-not $pm.Success) { return $null }
    $hm = [regex]::Match($raw, '(?m)["'']?Host["'']?\s*:\s*"([^"]+)"')
    $tm = [regex]::Match($raw, '(?m)["'']?Token["'']?\s*:\s*"([^"]*)"')
    return @{
        Host  = if ($hm.Success -and $hm.Groups[1].Value) { $hm.Groups[1].Value } else { '127.0.0.1' }
        Port  = [int]$pm.Groups[1].Value
        Token = if ($tm.Success) { $tm.Groups[1].Value } else { '' }
    }
}

$tmpDir = Join-Path ([IO.Path]::GetTempPath()) ("kcps_gc_sync_" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null

try {
    $rawConstPath   = Join-Path $tmpDir 'raw_const.json'
    $normConstPath  = Join-Path $tmpDir 'norm_const.json'
    $shipsForJsPath = Join-Path $tmpDir 'ships_for_mainjs.json'
    $mainJsOutPath  = Join-Path $tmpDir 'mainjs_rules.json'
    $reportPath     = Join-Path $tmpDir 'sync_report.json'

    # 3. 获取 api_start2（优先 poi-live，失败或 -OfflineOnly 时回退 Cache.json）
    $dataSource = ''
    $dataSourceTime = ''
    if (-not $OfflineOnly) {
        $conn = Get-PoiConnFromConfig $KcpsRoot
        if ($conn) {
            try {
                $uri = "http://$($conn.Host):$($conn.Port)/data?type=const"
                if ($conn.Token) { $uri += '&token=' + [uri]::EscapeDataString($conn.Token) }
                Invoke-WebRequest -Uri $uri -OutFile $rawConstPath -TimeoutSec 5 -ErrorAction Stop | Out-Null
                $dataSource = "poi-live (http://$($conn.Host):$($conn.Port))"
                $dataSourceTime = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + ' CST'
            } catch {
                if (-not $JsonOutput) { Write-Warning "poi 实时接口暂不可用，将回退至离线 Cache.json: $($_.Exception.Message)" }
            }
        }
    }

    if (-not $dataSource) {
        if (-not (Test-Path -LiteralPath $cachePath)) {
            throw "poi 实时接口不可用且未找到离线缓存: $cachePath"
        }
        $rawConstPath = $cachePath
        $dataSource = 'Cache.json (离线回退)'
        $dataSourceTime = (Get-Item -LiteralPath $cachePath).LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') + ' CST'
    }

    # 4. 标准化 const
    & python $normalizePy --input $rawConstPath --out-const $normConstPath --out-ships $shipsForJsPath
    if ($LASTEXITCODE -ne 0) { throw "normalize_const.py 执行失败 (exit=$LASTEXITCODE)" }

    # 5. 准备槽位规则源
    $pyArgs = @(
        $syncPy,
        '--db', $DbPath,
        '--const-json', $normConstPath,
        '--backup-dir', $BackupDir,
        '--report-out', $reportPath
    )

    if ($MainJsPath) {
        if (-not (Test-Path -LiteralPath $MainJsPath)) { throw "指定的 main.js 不存在: $MainJsPath" }
        & node $extractMjs --main-js $MainJsPath --ships-json $shipsForJsPath --out $mainJsOutPath
        if ($LASTEXITCODE -ne 0) { throw "extract_mainjs_rules.mjs 执行失败 (exit=$LASTEXITCODE)" }
        $pyArgs += @('--rules-json', $mainJsOutPath)
    } else {
        $fallbackJson = if ($RulesJson) { $RulesJson } elseif (Test-Path -LiteralPath $repoRules) { $repoRules } else { '' }
        if ($fallbackJson) { $pyArgs += @('--rules-json', $fallbackJson) }

        if (-not $OfflineOnly -and -not $RulesJson) {
            $urlsToTry = if ($RulesUrl.Count -gt 0) { $RulesUrl } else { $defaultUrls }
            foreach ($u in $urlsToTry) {
                if ($u) { $pyArgs += @('--rules-url', $u) }
            }
        }
    }

    if ($DryRun) { $pyArgs += '--dry-run' }

    $null = & python @pyArgs
    if ($LASTEXITCODE -ne 0) { throw "sync_game_constants.py 执行失败 (exit=$LASTEXITCODE)" }

    $report = Get-Content -LiteralPath $reportPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $kcpsRunning = @(Get-Process -Name 'KancollePlayerSimulatorKaiDesktop' -ErrorAction SilentlyContinue).Count -gt 0

    $finalOutput = [ordered]@{
        mode           = if ($DryRun) { 'DryRun' } else { 'Apply' }
        dataSource     = $dataSource
        dataSourceTime = $dataSourceTime
        rulesSource    = $report.rulesSource
        kcpsRunning    = $kcpsRunning
        sync           = $report
    }

    if ($JsonOutput) {
        $finalOutput | ConvertTo-Json -Depth 10
        return
    }

    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host (" KCPS GameConstants 自动同步 [{0}]" -f $(if ($DryRun) { '预演 DryRun' } else { '正式写入 Apply' })) -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "数据来源 : $dataSource ($dataSourceTime)"
    Write-Host "规则来源 : $($report.rulesSource)"
    Write-Host "目标库   : $DbPath"
    if ($report.backupPath) { Write-Host "自动备份 : $($report.backupPath)" -ForegroundColor Green }
    Write-Host ("总变更数 : {0} | 外键检查: {1} | 完整性检查: {2}" -f $report.totalChanges, $report.foreignKeyCheck, $report.integrityCheck) -ForegroundColor $(if ($report.totalChanges -gt 0) { 'Yellow' } else { 'Green' })

    if ($report.totalChanges -eq 0) {
        Write-Host "`n数据库已是最新状态，无需修改。" -ForegroundColor Green
    } else {
        if ($report.slotExclusions.Count -gt 0) {
            Write-Host "`n[分槽位禁用规则 ExclusiveFittings ($($report.slotExclusions.Count))]:" -ForegroundColor Yellow
            foreach ($item in $report.slotExclusions) {
                if ($item.action -eq 'added') {
                    Write-Host ("    + [{0}] {1} Slot{2} -> 禁用类型: {3}" -f $item.shipId, $item.shipName, $item.slot, ($item.excludedTypes -join ','))
                } else {
                    Write-Host ("    ~ [{0}] {1} Slot{2} -> +{3} / -{4}" -f $item.shipId, $item.shipName, $item.slot, ($item.addedTypes -join ','), ($item.removedTypes -join ','))
                }
            }
        }
        if ($report.exSlotMinLevels.Count -gt 0) {
            Write-Host "`n[补强槽星级门槛 AcceptedEquipmentMinLevels ($($report.exSlotMinLevels.Count))]:" -ForegroundColor Yellow
            foreach ($item in $report.exSlotMinLevels) {
                Write-Host ("    + {0} : [{1}]{2} >= ★{3}" -f $item.scope, $item.equipId, $item.equipName, $item.minLevel)
            }
        }
    }

    if (-not $DryRun -and $report.totalChanges -gt 0 -and $kcpsRunning) {
        Write-Host "`n[提示] 检测到 KCPS 主程序正在运行，请重启 KCPS 以使新规则生效。" -ForegroundColor Cyan
    }
}
finally {
    if (Test-Path -LiteralPath $tmpDir) {
        Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
