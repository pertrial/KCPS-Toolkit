#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Restore original KCPS vision templates from a backup created by install.ps1.

.DESCRIPTION
    Restores data/patterns.json and all backed-up original PNG images from
    backup_bilingual_patch_<timestamp> (automatically selecting the latest backup
    unless -BackupDir is specified), and removes any images that were newly added
    by the patch according to restore_meta.json.

.PARAMETER KcpsRoot
    Path to the KanCollePlayerSimulatorKai root directory. If omitted, prompts interactively.

.PARAMETER BackupDir
    Optional path or folder name of a specific backup directory under KcpsRoot.
    Defaults to the latest backup_bilingual_patch_* directory.

.PARAMETER DryRun
    Preview restore actions without modifying or deleting any files.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$KcpsRoot,

    [Parameter(Position = 1)]
    [string]$BackupDir,

    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# 1. Prompt or validate KcpsRoot
if ([string]::IsNullOrWhiteSpace($KcpsRoot)) {
    $KcpsRoot = Read-Host '请输入 KanCollePlayerSimulatorKai 根目录路径 (例如 D:\Games\KanCollePlayerSimulatorKai)'
}
if ([string]::IsNullOrWhiteSpace($KcpsRoot)) {
    throw '未提供 KcpsRoot 路径，回滚已取消。'
}

$KcpsRoot = $KcpsRoot.Trim().Trim('"')
if (-not (Test-Path -LiteralPath $KcpsRoot -PathType Container)) {
    throw "目标目录不存在: $KcpsRoot"
}
$resolvedKcpsRoot = (Resolve-Path -LiteralPath $KcpsRoot).Path
$targetDataDir = Join-Path $resolvedKcpsRoot 'data'
$targetPatternsPath = Join-Path $targetDataDir 'patterns.json'
$targetSimplePagesPath = Join-Path $targetDataDir 'SimplePages.json'
$targetImagesDir = Join-Path $targetDataDir 'images'

if (-not (Test-Path -LiteralPath $targetDataDir -PathType Container) -or
    -not (Test-Path -LiteralPath $targetImagesDir -PathType Container)) {
    throw "目标目录缺少 data\images\，请确认路径为原版 KCPS 根目录: $resolvedKcpsRoot"
}

# 2. Locate backup directory
$resolvedBackupDir = $null
if ([string]::IsNullOrWhiteSpace($BackupDir)) {
    $candidates = @(
        Get-ChildItem -LiteralPath $resolvedKcpsRoot -Directory -Filter 'backup_bilingual_patch_*' |
            Sort-Object -Property Name -Descending
    )
    if ($candidates.Count -eq 0) {
        throw "在 $resolvedKcpsRoot 下未找到任何 backup_bilingual_patch_* 备份目录。"
    }
    $resolvedBackupDir = $candidates[0].FullName
} else {
    $candidatePath = $BackupDir.Trim().Trim('"')
    if (-not [System.IO.Path]::IsPathRooted($candidatePath)) {
        $candidatePath = Join-Path $resolvedKcpsRoot $candidatePath
    }
    if (-not (Test-Path -LiteralPath $candidatePath -PathType Container)) {
        throw "指定的备份目录不存在: $candidatePath"
    }
    $resolvedBackupDir = (Resolve-Path -LiteralPath $candidatePath).Path
}

$backupPatternsPath = Join-Path $resolvedBackupDir 'patterns.json'
$backupSimplePagesPath = Join-Path $resolvedBackupDir 'SimplePages.json'
$hasBackupSimplePages = Test-Path -LiteralPath $backupSimplePagesPath -PathType Leaf
$backupImagesDir = Join-Path $resolvedBackupDir 'images'
$restoreMetaPath = Join-Path $resolvedBackupDir 'restore_meta.json'

if (-not (Test-Path -LiteralPath $backupPatternsPath -PathType Leaf)) {
    throw "备份目录缺少 patterns.json: $backupPatternsPath"
}

Write-Host "=== KCPS Bilingual Vision Patch Restore ===" -ForegroundColor Cyan
Write-Host "目标目录: $resolvedKcpsRoot"
Write-Host "使用备份: $resolvedBackupDir"
if ($DryRun) {
    Write-Host "运行模式: DRY-RUN (仅预演，不修改任何文件)" -ForegroundColor Yellow
}

# 3. Determine files to restore and newly added files to remove
$overwrittenImages = @()
$addedImages = @()

if (Test-Path -LiteralPath $restoreMetaPath -PathType Leaf) {
    $meta = Get-Content -LiteralPath $restoreMetaPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($null -ne $meta.overwritten_images) {
        $overwrittenImages = @($meta.overwritten_images | ForEach-Object { [string]$_ })
    }
    if ($null -ne $meta.added_images) {
        $addedImages = @($meta.added_images | ForEach-Object { [string]$_ })
    }
    Write-Host "已读取 restore_meta.json (补丁版本: $($meta.patch_version), 安装时间: $($meta.installed_at))"
} else {
    Write-Host "警告: 备份目录中未找到 restore_meta.json，将按备份目录现有文件执行还原，无法自动清理补丁纯新增文件。" -ForegroundColor Yellow
    if (Test-Path -LiteralPath $backupImagesDir -PathType Container) {
        $overwrittenImages = @(
            Get-ChildItem -LiteralPath $backupImagesDir -File -Filter '*.png' |
                ForEach-Object { $_.Name }
        )
    }
}

# Validate all expected backup images exist
foreach ($fileName in $overwrittenImages) {
    $bakImgPath = Join-Path $backupImagesDir $fileName
    if (-not (Test-Path -LiteralPath $bakImgPath -PathType Leaf)) {
        throw "备份图片缺失，已中止回滚以防数据不一致: $bakImgPath"
    }
}

$spRestoreNote = if ($hasBackupSimplePages) { ', 还原 SimplePages.json (1 个)' } else { '' }
Write-Host "回滚计划: 还原 patterns.json (1 个)$spRestoreNote, 还原原版图片 ($($overwrittenImages.Count) 张), 清理补丁新增图片 ($($addedImages.Count) 张)"

if ($DryRun) {
    Write-Host ""
    Write-Host "DryRun 预演完成：未修改或删除任何文件。" -ForegroundColor Green
    exit 0
}

# 4. Execute restore
Copy-Item -LiteralPath $backupPatternsPath -Destination $targetPatternsPath -Force
if ($hasBackupSimplePages) {
    Copy-Item -LiteralPath $backupSimplePagesPath -Destination $targetSimplePagesPath -Force
}

foreach ($fileName in $overwrittenImages) {
    $bakImgPath = Join-Path $backupImagesDir $fileName
    $dstImgPath = Join-Path $targetImagesDir $fileName
    Copy-Item -LiteralPath $bakImgPath -Destination $dstImgPath -Force
}

$removedCount = 0
foreach ($fileName in $addedImages) {
    $addedImgPath = Join-Path $targetImagesDir $fileName
    if (Test-Path -LiteralPath $addedImgPath -PathType Leaf) {
        Remove-Item -LiteralPath $addedImgPath -Force
        $removedCount++
    }
}

Write-Host ""
Write-Host "回滚完成！已还原 patterns.json$(if ($hasBackupSimplePages) { '、SimplePages.json' }) 与 $($overwrittenImages.Count) 张原版图片，并清理 $removedCount 张补丁新增图片。" -ForegroundColor Green
Write-Host "备份目录已保留（未自动删除）: $resolvedBackupDir" -ForegroundColor Cyan
Write-Host ""
Write-Host "【提示】请完全关闭并重新启动 KCPS，使原版模板重新加载生效。" -ForegroundColor Yellow
