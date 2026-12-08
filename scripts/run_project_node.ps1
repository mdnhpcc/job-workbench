[CmdletBinding(PositionalBinding = $false)]
param(
    [ValidateSet('node', 'npm')]
    [string]$Tool = 'node',
    [switch]$Bootstrap,
    [string]$TaskRoot = '',
    [string]$RuntimeRoot = '',
    [string]$EncodedArguments = '',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ToolArgs
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$NodeRoot = Join-Path $ProjectRoot 'work/environment/node/node-v24.21.0-win-x64'
$NodePath = Join-Path $NodeRoot 'node.exe'
$NpmCli = Join-Path $NodeRoot 'node_modules/npm/bin/npm-cli.js'
$ManifestPath = Join-Path $ProjectRoot 'config/environment-manifest.json'
$FrontendRoot = Join-Path $ProjectRoot 'frontend'
$DefaultTaskRoot = Join-Path $ProjectRoot 'work/job-workbench-stage2-candidate-config-20260919'
if ([string]::IsNullOrWhiteSpace($TaskRoot)) { $TaskRoot = $DefaultTaskRoot }
if ([string]::IsNullOrWhiteSpace($RuntimeRoot)) { $RuntimeRoot = Join-Path $TaskRoot 'tests/runtime' }
$TaskRoot = [System.IO.Path]::GetFullPath($TaskRoot)
$RuntimeRoot = [System.IO.Path]::GetFullPath($RuntimeRoot)
$NodeRuntimeRoot = Join-Path $TaskRoot 'node-runner'
$NpmConfigRoot = Join-Path $NodeRuntimeRoot 'npm-config'
$TempRoot = Join-Path $NodeRuntimeRoot 'temp'
$NpmCacheRoot = Join-Path $ProjectRoot 'work/cache/npm'
$EmptyUserConfig = Join-Path $NpmConfigRoot 'empty-user.npmrc'
$EmptyGlobalConfig = Join-Path $NpmConfigRoot 'empty-global.npmrc'

function Fail([string]$Category, [string]$Message) {
    [Console]::Error.WriteLine("$Category`: $Message")
    exit 2
}
function Assert-SafeProjectPath([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { Fail 'PATH_BOUNDARY' 'empty project path' }
    $FullPath = [System.IO.Path]::GetFullPath($Path)
    $Root = $ProjectRoot.TrimEnd([char[]]@('\', '/'))
    $RootPrefix = $Root + [System.IO.Path]::DirectorySeparatorChar
    if ($FullPath -ne $Root -and -not $FullPath.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        Fail 'PATH_BOUNDARY' "path escapes project root: $FullPath"
    }
    if ((Get-Item -LiteralPath $Root -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        Fail 'PATH_BOUNDARY' "project root is a reparse point: $Root"
    }
    $Current = $Root
    foreach ($Segment in ([System.IO.Path]::GetRelativePath($Root, $FullPath) -split '[\\/]')) {
        if (-not $Segment -or $Segment -eq '.') { continue }
        $Current = Join-Path $Current $Segment
        if (-not (Test-Path -LiteralPath $Current)) { break }
        if ((Get-Item -LiteralPath $Current -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            Fail 'PATH_BOUNDARY' "reparse point in project path: $Current"
        }
    }
}
function Ensure-Directory([string]$Path) {
    Assert-SafeProjectPath $Path
    if (Test-Path -LiteralPath $Path) {
        if (-not (Test-Path -LiteralPath $Path -PathType Container)) { Fail 'PATH_BOUNDARY' "directory path is not a directory: $Path" }
        return
    }
    New-Item -ItemType Directory -Path $Path | Out-Null
}
function Ensure-EmptyConfig([string]$Path) {
    Assert-SafeProjectPath $Path
    if (Test-Path -LiteralPath $Path) {
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { Fail 'PATH_BOUNDARY' "npm config path is not a file: $Path" }
        if ((Get-Item -LiteralPath $Path).Length -ne 0) { Fail 'LOCK_DRIFT' "npm config is not empty: $Path" }
        return
    }
    New-Item -ItemType File -Path $Path | Out-Null
}

if ($EncodedArguments) {
    try {
        $DecodedJson = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($EncodedArguments))
        $ToolArgs = @($DecodedJson | ConvertFrom-Json)
    } catch {
        Fail 'ENV_NOT_READY' 'invalid encoded Node arguments'
    }
}

foreach ($Path in @($NodePath, $ManifestPath, $FrontendRoot, $NpmCli, $NpmConfigRoot, $TempRoot, $NpmCacheRoot, $EmptyUserConfig, $EmptyGlobalConfig)) {
    Assert-SafeProjectPath $Path
}
Assert-SafeProjectPath $TaskRoot
Assert-SafeProjectPath $RuntimeRoot
$WorkPrefix = ([System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work'))).TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
$TaskPrefix = $TaskRoot.TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
if (-not $TaskRoot.StartsWith($WorkPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'task root must be inside project work' }
if (-not $RuntimeRoot.StartsWith($TaskPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'runtime root must be inside task root' }
if (-not (Test-Path -LiteralPath $NodePath -PathType Leaf)) { Fail 'ENV_NOT_READY' 'project Node is missing' }
if (-not $Bootstrap) {
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) { Fail 'ENV_NOT_READY' 'environment manifest is missing' }
    $Manifest = Get-Content -Raw -LiteralPath $ManifestPath | ConvertFrom-Json
    foreach ($Entry in @(
        @('frontend/package.json', $Manifest.locks.package_json_sha256),
        @('frontend/package-lock.json', $Manifest.locks.package_lock_sha256)
    )) {
        $LockPath = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Entry[0]))
        Assert-SafeProjectPath $LockPath
        $Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $LockPath).Hash.ToLowerInvariant()
        if ($Actual -ne $Entry[1]) { Fail 'LOCK_DRIFT' "$($Entry[0]) does not match the manifest" }
    }
    $ActualNode = (Get-FileHash -Algorithm SHA256 -LiteralPath $NodePath).Hash.ToLowerInvariant()
    if ($ActualNode -ne $Manifest.node.executable_sha256) { Fail 'LOCK_DRIFT' 'project Node does not match the manifest' }
}

Ensure-Directory $NpmConfigRoot
Ensure-Directory $TempRoot
Ensure-Directory $NpmCacheRoot
Ensure-EmptyConfig $EmptyUserConfig
Ensure-EmptyConfig $EmptyGlobalConfig
$env:NPM_CONFIG_USERCONFIG = $EmptyUserConfig
$env:NPM_CONFIG_GLOBALCONFIG = $EmptyGlobalConfig
$env:NPM_CONFIG_CACHE = $NpmCacheRoot
$env:NPM_CONFIG_AUDIT = 'false'
$env:NPM_CONFIG_FUND = 'false'
$env:NPM_CONFIG_UPDATE_NOTIFIER = 'false'
$env:TEMP = $TempRoot
$env:TMP = $TempRoot
$env:JOB_WORKBENCH_TASK_ROOT = $TaskRoot
$env:JOB_WORKBENCH_RUNTIME_ROOT = $RuntimeRoot

Push-Location $FrontendRoot
try {
    if ($Tool -eq 'npm') {
        if (-not (Test-Path -LiteralPath $NpmCli -PathType Leaf)) { Fail 'ENV_NOT_READY' 'project npm CLI is missing' }
        $ToolOutput = @(& $NodePath $NpmCli --prefix $FrontendRoot @ToolArgs 2>&1 | ForEach-Object { $_.ToString() })
        $ToolExitCode = $LASTEXITCODE
        $HasNpmError = @($ToolOutput | Where-Object { $_ -match '^npm error(?:\s|$)' }).Count -gt 0
        $ToolOutput | Write-Output
        if ($ToolExitCode -ne 0 -or $HasNpmError) { Fail 'LOCK_DRIFT' 'npm command failed' }
    } else {
        & $NodePath @ToolArgs
        $ToolExitCode = $LASTEXITCODE
    }
} finally {
    Pop-Location
}
exit $ToolExitCode
