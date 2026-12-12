<#
.SYNOPSIS
    向运行中的 KCPS 热重载守护发送状态查询、热重载或配置组位置调整指令（兼容 Windows 自带 PowerShell 5.1 与 PowerShell 7+，零额外依赖）。
.EXAMPLE
    .\Invoke-KcpsHotReload.ps1 -Status
.EXAMPLE
    .\Invoke-KcpsHotReload.ps1 -AllScripts
.EXAMPLE
    .\Invoke-KcpsHotReload.ps1 -ScriptPath 'C:\KCPS\scripts\demo.py'
.EXAMPLE
    .\Invoke-KcpsHotReload.ps1 -ConfigPath 'C:\KCPS\configs\my.conf.json' -ImportIfMissing -InsertBefore '【热重载守护】'
.EXAMPLE
    .\Invoke-KcpsHotReload.ps1 -MoveGroup '我的配置组' -InsertAfter '【自动出击扩展海域】'
.EXAMPLE
    .\Invoke-KcpsHotReload.ps1 -MoveGroup '配置A','配置B' -InsertIndex 0
#>
[CmdletBinding(DefaultParameterSetName = 'Status')]
param(
    [Parameter(ParameterSetName = 'Status')]
    [switch]$Status,

    [Parameter(ParameterSetName = 'Script', Mandatory = $true)]
    [string]$ScriptPath,

    [Parameter(ParameterSetName = 'AllScripts', Mandatory = $true)]
    [switch]$AllScripts,

    [Parameter(ParameterSetName = 'Config', Mandatory = $true)]
    [string]$ConfigPath,

    [Parameter(ParameterSetName = 'Config')]
    [switch]$ImportIfMissing,

    [Parameter(ParameterSetName = 'Config')]
    [switch]$NoRestoreEnabled,

    [Parameter(ParameterSetName = 'Config')]
    [switch]$NoPreserveOrder,

    [Parameter(ParameterSetName = 'Move', Mandatory = $true)]
    [string[]]$MoveGroup,

    [Parameter(ParameterSetName = 'Config')]
    [Parameter(ParameterSetName = 'Move')]
    [Nullable[int]]$InsertIndex = $null,

    [Parameter(ParameterSetName = 'Config')]
    [Parameter(ParameterSetName = 'Move')]
    [string]$InsertBefore = '',

    [Parameter(ParameterSetName = 'Config')]
    [Parameter(ParameterSetName = 'Move')]
    [string]$InsertAfter = '',

    [Parameter(ParameterSetName = 'ReloadSettings', Mandatory = $true)]
    [switch]$ReloadSettings,

    [switch]$Force,

    [int]$Port = 65519,

    [int]$TimeoutSec = 30
)

$ErrorActionPreference = 'Stop'
$baseUrl = "http://127.0.0.1:$Port"

function Invoke-DaemonApi {
    param(
        [Parameter(Mandatory = $true)][string]$Method,
        [Parameter(Mandatory = $true)][string]$Route,
        [hashtable]$Body = $null
    )
    $uri = "$baseUrl$Route"
    $params = @{
        Uri         = $uri
        Method      = $Method
        TimeoutSec  = $TimeoutSec
        ErrorAction = 'Stop'
    }
    if ($null -ne $Body) {
        $jsonBody = $Body | ConvertTo-Json -Depth 6 -Compress
        $params['ContentType'] = 'application/json; charset=utf-8'
        $params['Body'] = [System.Text.Encoding]::UTF8.GetBytes($jsonBody)
    }
    try {
        # 兼容 PowerShell 5.1 与 PowerShell 7 的 UTF-8 响应解析
        $webResp = Invoke-WebRequest @params -UseBasicParsing
        $rawText = ''
        if ($webResp.RawContentStream -and $webResp.RawContentStream.Length -gt 0) {
            $webResp.RawContentStream.Position = 0
            $reader = New-Object System.IO.StreamReader($webResp.RawContentStream, [System.Text.Encoding]::UTF8)
            $rawText = $reader.ReadToEnd()
            $reader.Dispose()
        } else {
            $rawText = [string]$webResp.Content
        }
        return ($rawText | ConvertFrom-Json)
    } catch {
        $msg = $_.Exception.Message
        if ($_.ErrorDetails -and $_.ErrorDetails.Message) {
            $msg = $_.ErrorDetails.Message
        } elseif ($_.Exception.Response) {
            try {
                $stream = $_.Exception.Response.GetResponseStream()
                if ($stream) {
                    $sr = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
                    $detail = $sr.ReadToEnd()
                    $sr.Dispose()
                    if ($detail) { $msg = $detail }
                }
            } catch {}
        }
        throw "无法调用 KCPS 热重载接口 ($uri)。请确认已在 KCPS 中导入并启用【热重载守护】执行单元。详情: $msg"
    }
}

switch ($PSCmdlet.ParameterSetName) {
    'Status' {
        $res = Invoke-DaemonApi -Method 'GET' -Route '/status'
        $res | ConvertTo-Json -Depth 6
    }
    'Script' {
        $full = [System.IO.Path]::GetFullPath($ScriptPath)
        $res = Invoke-DaemonApi -Method 'POST' -Route '/reload-script' -Body @{
            path  = $full
            force = [bool]$Force
        }
        $res | ConvertTo-Json -Depth 6
    }
    'AllScripts' {
        $res = Invoke-DaemonApi -Method 'POST' -Route '/reload-script' -Body @{
            path  = $null
            force = [bool]$Force
        }
        $res | ConvertTo-Json -Depth 6
    }
    'Config' {
        $full = [System.IO.Path]::GetFullPath($ConfigPath)
        $body = @{
            path            = $full
            importIfMissing = [bool]$ImportIfMissing
            restoreEnabled  = (-not $NoRestoreEnabled)
            preserveOrder   = (-not $NoPreserveOrder)
            force           = [bool]$Force
        }
        if ($null -ne $InsertIndex) { $body['insertIndex'] = [int]$InsertIndex }
        if ($InsertBefore) { $body['insertBefore'] = $InsertBefore }
        if ($InsertAfter) { $body['insertAfter'] = $InsertAfter }
        $res = Invoke-DaemonApi -Method 'POST' -Route '/reload-config' -Body $body
        $res | ConvertTo-Json -Depth 6
    }
    'Move' {
        $body = @{
            names = @($MoveGroup)
        }
        if ($null -ne $InsertIndex) { $body['index'] = [int]$InsertIndex }
        if ($InsertBefore) { $body['before'] = $InsertBefore }
        if ($InsertAfter) { $body['after'] = $InsertAfter }
        $res = Invoke-DaemonApi -Method 'POST' -Route '/move-group' -Body $body
        $res | ConvertTo-Json -Depth 6
    }
    'ReloadSettings' {
        $res = Invoke-DaemonApi -Method 'POST' -Route '/reload-settings' -Body @{}
        $res | ConvertTo-Json -Depth 6
    }
}
