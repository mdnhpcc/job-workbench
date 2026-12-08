[CmdletBinding(PositionalBinding = $false)]
param(
    [switch]$Bootstrap,
    [string]$TaskRoot = '',
    [string]$RuntimeRoot = '',
    [string]$EncodedArguments = '',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PythonArgs
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$PythonPath = Join-Path $ProjectRoot 'work/environment/venv/Scripts/python.exe'
$ManifestPath = Join-Path $ProjectRoot 'config/environment-manifest.json'
$DefaultTaskRoot = Join-Path $ProjectRoot 'work/job-workbench-stage2-candidate-config-20260919'
if ([string]::IsNullOrWhiteSpace($TaskRoot)) { $TaskRoot = $DefaultTaskRoot }
if ([string]::IsNullOrWhiteSpace($RuntimeRoot)) { $RuntimeRoot = Join-Path $TaskRoot 'tests/runtime' }
$TaskRoot = [System.IO.Path]::GetFullPath($TaskRoot)
$RuntimeRoot = [System.IO.Path]::GetFullPath($RuntimeRoot)
$TempRoot = Join-Path $TaskRoot 'temp/python'
$BrowserRoot = Join-Path $ProjectRoot 'work/environment/browsers'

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

if ($EncodedArguments) {
    try {
        $DecodedJson = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($EncodedArguments))
        $PythonArgs = @($DecodedJson | ConvertFrom-Json)
    } catch {
        Fail 'ENV_NOT_READY' 'invalid encoded Python arguments'
    }
}

Assert-SafeProjectPath $PythonPath
Assert-SafeProjectPath $BrowserRoot
Assert-SafeProjectPath $TaskRoot
Assert-SafeProjectPath $RuntimeRoot
$WorkRoot = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work'))
$WorkPrefix = $WorkRoot.TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
$TaskPrefix = $TaskRoot.TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
if (-not $TaskRoot.StartsWith($WorkPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'task root must be inside project work' }
if (-not $RuntimeRoot.StartsWith($TaskPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'runtime root must be inside task root' }
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    Fail 'ENV_NOT_READY' 'project virtual environment is missing'
}
if ((Get-Item -LiteralPath $PythonPath).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    Fail 'ENV_NOT_READY' 'project interpreter is a reparse point'
}

if (-not $Bootstrap) {
    Assert-SafeProjectPath $ManifestPath
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
        Fail 'ENV_NOT_READY' 'environment manifest is missing'
    }
    $Manifest = Get-Content -Raw -LiteralPath $ManifestPath | ConvertFrom-Json
    foreach ($Entry in @(
        @('pyproject.toml', $Manifest.locks.pyproject_sha256),
        @('uv.lock', $Manifest.locks.uv_lock_sha256)
    )) {
        $LockPath = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Entry[0]))
        Assert-SafeProjectPath $LockPath
        $Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $LockPath).Hash.ToLowerInvariant()
        if ($Actual -ne $Entry[1]) { Fail 'LOCK_DRIFT' "$($Entry[0]) does not match the manifest" }
    }
    $ActualPython = (Get-FileHash -Algorithm SHA256 -LiteralPath $PythonPath).Hash.ToLowerInvariant()
    if ($ActualPython -ne $Manifest.python.venv_executable_sha256) {
        Fail 'LOCK_DRIFT' 'project interpreter does not match the manifest'
    }
}

Ensure-Directory $TempRoot
$env:PLAYWRIGHT_BROWSERS_PATH = $BrowserRoot
$env:TEMP = $TempRoot
$env:TMP = $TempRoot
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:JOB_WORKBENCH_TASK_ROOT = $TaskRoot
$env:JOB_WORKBENCH_RUNTIME_ROOT = $RuntimeRoot
& $PythonPath @PythonArgs
exit $LASTEXITCODE
