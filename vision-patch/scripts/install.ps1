#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Install KCPS Bilingual Vision Patch (Plan B) into a KanCollePlayerSimulatorKai directory.

.DESCRIPTION
    Verifies patch integrity against patch/manifest.json (unless -SkipVerify is set),
    automatically backs up the existing data/patterns.json and overwritten images into
    <KcpsRoot>\backup_bilingual_patch_<yyyyMMdd_HHmmss>\ with restore_meta.json,
    and applies the patched patterns.json and PNG templates.

.PARAMETER KcpsRoot
    Path to the KanCollePlayerSimulatorKai root directory (must contain data\patterns.json and data\images\).
    If omitted, the script prompts interactively.

.PARAMETER DryRun
    Preview all validation and file operations without creating backups or modifying any files.

.PARAMETER SkipVerify
    Skip SHA-256 integrity verification of patch files before installation (not recommended).
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$KcpsRoot,

    [switch]$DryRun,

    [switch]$SkipVerify
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-FileSha256Lower {
    param([Parameter(Mandatory)][string]$Path)
    return (Get-FileHash -Path $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# 1. Resolve repository & patch paths
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$patchDir = Join-Path $repoRoot 'patch'
$manifestPath = Join-Path $patchDir 'manifest.json'
$patchPatternsPath = Join-Path $patchDir 'data' 'patterns.json'
$patchSimplePagesPath = Join-Path $patchDir 'data' 'SimplePages.json'
$patchImagesDir = Join-Path $patchDir 'data' 'images'

if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    throw "Patch manifest not found: $manifestPath"
}
if (-not (Test-Path -LiteralPath $patchPatternsPath -PathType Leaf)) {
    throw "Patch patterns.json not found: $patchPatternsPath"
}
if (-not (Test-Path -LiteralPath $patchImagesDir -PathType Container)) {
    throw "Patch images directory not found: $patchImagesDir"
}

$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$hasSimplePagesPatch = ($null -ne $manifest.PSObject.Properties['simple_pages']) -and (Test-Path -LiteralPath $patchSimplePagesPath -PathType Leaf)

# 2. Prompt or validate KcpsRoot
if ([string]::IsNullOrWhiteSpace($KcpsRoot)) {
    $KcpsRoot = Read-Host '请输入 KanCollePlayerSimulatorKai 根目录路径 (例如 D:\Games\KanCollePlayerSimulatorKai)'
}
if ([string]::IsNullOrWhiteSpace($KcpsRoot)) {
    throw '未提供 KcpsRoot 路径，安装已取消。'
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

if (-not (Test-Path -LiteralPath $targetPatternsPath -PathType Leaf)) {
    throw "目标目录缺少 data\patterns.json，请确认路径为原版 KCPS 根目录: $resolvedKcpsRoot"
}
if ($hasSimplePagesPatch -and -not (Test-Path -LiteralPath $targetSimplePagesPath -PathType Leaf)) {
    throw "目标目录缺少 data\SimplePages.json，请确认路径为原版 KCPS 根目录: $resolvedKcpsRoot"
}
if (-not (Test-Path -LiteralPath $targetImagesDir -PathType Container)) {
    throw "目标目录缺少 data\images\，请确认路径为原版 KCPS 根目录: $resolvedKcpsRoot"
}

Write-Host "=== KCPS Bilingual Vision Patch Installer ($($manifest.version)) ===" -ForegroundColor Cyan
Write-Host "目标目录: $resolvedKcpsRoot"
if ($DryRun) {
    Write-Host "运行模式: DRY-RUN (仅预演，不写入任何文件)" -ForegroundColor Yellow
}

# 3. Verify patch SHA-256 integrity
$imageEntries = @($manifest.images.files)
if (-not $SkipVerify) {
    Write-Host "[1/4] 正在校验补丁包 SHA-256 完整性 ($($imageEntries.Count) 张图片 + patterns.json)..."
    $actualPatHash = Get-FileSha256Lower -Path $patchPatternsPath
    $expectedPatHash = ([string]$manifest.patterns.sha256).ToLowerInvariant()
    if ($actualPatHash -ne $expectedPatHash) {
        throw "patterns.json SHA-256 校验失败: 期望 $expectedPatHash, 实际 $actualPatHash"
    }

    if ($hasSimplePagesPatch) {
        $actualSpHash = Get-FileSha256Lower -Path $patchSimplePagesPath
        $expectedSpHash = ([string]$manifest.simple_pages.sha256).ToLowerInvariant()
        if ($actualSpHash -ne $expectedSpHash) {
            throw "SimplePages.json SHA-256 校验失败: 期望 $expectedSpHash, 实际 $actualSpHash"
        }
    }

    $verifiedCount = 0
    foreach ($entry in $imageEntries) {
        $fileName = [string]$entry.file
        $srcImgPath = Join-Path $patchImagesDir $fileName
        if (-not (Test-Path -LiteralPath $srcImgPath -PathType Leaf)) {
            throw "补丁图片缺失: $srcImgPath"
        }
        $actualSize = (Get-Item -LiteralPath $srcImgPath).Length
        if ($actualSize -ne [int64]$entry.bytes) {
            throw "图片大小不匹配 ($fileName): 期望 $($entry.bytes), 实际 $actualSize"
        }
        $actualHash = Get-FileSha256Lower -Path $srcImgPath
        $expectedHash = ([string]$entry.sha256).ToLowerInvariant()
        if ($actualHash -ne $expectedHash) {
            throw "图片 SHA-256 校验失败 ($fileName): 期望 $expectedHash, 实际 $actualHash"
        }
        $verifiedCount++
    }
    Write-Host "      校验通过: patterns.json + $verifiedCount 张 PNG 全部匹配。" -ForegroundColor Green
} else {
    Write-Host "[1/4] 已按 -SkipVerify 跳过 SHA-256 完整性校验。" -ForegroundColor Yellow
}

# 4. Plan overwritten vs newly added images
$overwrittenImages = New-Object System.Collections.Generic.List[string]
$addedImages = New-Object System.Collections.Generic.List[string]

foreach ($entry in $imageEntries) {
    $fileName = [string]$entry.file
    $dstImgPath = Join-Path $targetImagesDir $fileName
    if (Test-Path -LiteralPath $dstImgPath -PathType Leaf) {
        $overwrittenImages.Add($fileName)
    } else {
        $addedImages.Add($fileName)
    }
}

$timestamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backupDirName = "backup_bilingual_patch_$timestamp"
$backupDirPath = Join-Path $resolvedKcpsRoot $backupDirName
$backupImagesDir = Join-Path $backupDirPath 'images'

$spSummary = if ($hasSimplePagesPatch) { ', 覆盖 SimplePages.json (1 个)' } else { '' }
Write-Host "[2/4] 变更计划: 覆盖 patterns.json (1 个)$spSummary, 覆盖已有图片 ($($overwrittenImages.Count) 张), 新增图片 ($($addedImages.Count) 张)"

if ($DryRun) {
    Write-Host "[3/4] [DryRun] 将创建备份目录: $backupDirPath"
    Write-Host "      [DryRun] 将备份 data\patterns.json$(if ($hasSimplePagesPatch) { '、data\SimplePages.json' }) 与 $($overwrittenImages.Count) 张原版图片，并写入 restore_meta.json"
    Write-Host "[4/4] [DryRun] 将写入补丁 data\patterns.json$(if ($hasSimplePagesPatch) { '、data\SimplePages.json' }) 与 $($imageEntries.Count) 张模板图片"
    Write-Host ""
    Write-Host "DryRun 预演完成：未修改任何目标文件。" -ForegroundColor Green
    exit 0
}

# 5. Mandatory automatic backup before writing
Write-Host "[3/4] 正在自动备份原版文件至: $backupDirPath"
New-Item -ItemType Directory -Path $backupImagesDir -Force | Out-Null
Copy-Item -LiteralPath $targetPatternsPath -Destination (Join-Path $backupDirPath 'patterns.json') -Force
if ($hasSimplePagesPatch) {
    Copy-Item -LiteralPath $targetSimplePagesPath -Destination (Join-Path $backupDirPath 'SimplePages.json') -Force
}

foreach ($fileName in $overwrittenImages) {
    $origImgPath = Join-Path $targetImagesDir $fileName
    $bakImgPath = Join-Path $backupImagesDir $fileName
    Copy-Item -LiteralPath $origImgPath -Destination $bakImgPath -Force
}

$restoreMeta = [ordered]@{
    schema_version         = 1
    patch_name             = [string]$manifest.patch_name
    patch_version          = [string]$manifest.version
    installed_at           = (Get-Date).ToString('o')
    backup_dir_name        = $backupDirName
    patterns_backed_up     = $true
    simple_pages_backed_up = [bool]$hasSimplePagesPatch
    overwritten_images     = @($overwrittenImages)
    added_images           = @($addedImages)
}
$restoreMetaPath = Join-Path $backupDirPath 'restore_meta.json'
$restoreMetaJson = ($restoreMeta | ConvertTo-Json -Depth 4) + "`n"
[System.IO.File]::WriteAllText($restoreMetaPath, $restoreMetaJson, [System.Text.UTF8Encoding]::new($false))
Write-Host "      备份完成: patterns.json$(if ($hasSimplePagesPatch) { ' + SimplePages.json' }) + $($overwrittenImages.Count) 张原版图片 + restore_meta.json" -ForegroundColor Green

# 6. Apply patch files
Write-Host "[4/4] 正在写入双语视觉补丁文件..."
Copy-Item -LiteralPath $patchPatternsPath -Destination $targetPatternsPath -Force
if ($hasSimplePagesPatch) {
    Copy-Item -LiteralPath $patchSimplePagesPath -Destination $targetSimplePagesPath -Force
}
foreach ($entry in $imageEntries) {
    $fileName = [string]$entry.file
    Copy-Item -LiteralPath (Join-Path $patchImagesDir $fileName) -Destination (Join-Path $targetImagesDir $fileName) -Force
}

Write-Host ""
Write-Host "安装完成！已写入 patterns.json$(if ($hasSimplePagesPatch) { '、SimplePages.json' }) 及 $($imageEntries.Count) 张补丁模板图片。" -ForegroundColor Green
Write-Host "备份位置: $backupDirPath" -ForegroundColor Cyan
Write-Host ""
Write-Host "========================================================================" -ForegroundColor Yellow
Write-Host "【重要提示】原版 KCPS 启动时会将视觉模板加载进内存 / CUDA 显存，" -ForegroundColor Yellow
Write-Host "必须完全关闭并重新启动 KCPS 后，双语补丁才会生效！" -ForegroundColor Yellow
Write-Host "如需无损回滚，请运行: pwsh -File scripts/restore.ps1 -KcpsRoot `"$resolvedKcpsRoot`"" -ForegroundColor Yellow
Write-Host "========================================================================" -ForegroundColor Yellow
