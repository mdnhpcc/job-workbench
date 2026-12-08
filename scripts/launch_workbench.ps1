[CmdletBinding()]
param(
    [int]$Port = 8000,
    [int]$MaxPortAttempts = 20,
    [switch]$NoBrowser,
    [string]$TaskRoot = '',
    [string]$RuntimeRoot = '',
    [ValidateSet('production', 'fixture', 'disabled')][string]$AdapterMode = 'production',
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))

function Fail([string]$Category, [string]$Message) {
    [Console]::Error.WriteLine("$Category`: $Message")
    exit 2
}

function Resolve-ProjectPath([string]$RawPath) {
    if ([System.IO.Path]::IsPathRooted($RawPath)) {
        return [System.IO.Path]::GetFullPath($RawPath)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $RawPath))
}

function Get-RelativeSubPath([string]$BaseDir, [string]$TargetPath) {
    $BaseFull = [System.IO.Path]::GetFullPath($BaseDir).TrimEnd([char[]]@('\', '/'))
    $TargetFull = [System.IO.Path]::GetFullPath($TargetPath)
    if ($TargetFull.Equals($BaseFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        return '.'
    }
    $Prefix = $BaseFull + [System.IO.Path]::DirectorySeparatorChar
    if ($TargetFull.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $TargetFull.Substring($Prefix.Length)
    }
    return $null
}

function Assert-SafeSubPath([string]$BaseDir, [string]$TargetPath, [string]$Label) {
    $Rel = Get-RelativeSubPath $BaseDir $TargetPath
    if ($null -eq $Rel -or $Rel -eq '.') {
        Fail 'PATH_BOUNDARY' "$Label 必须位于 $BaseDir 目录内：$TargetPath"
    }
    $Current = [System.IO.Path]::GetFullPath($BaseDir).TrimEnd([char[]]@('\', '/'))
    if (Test-Path -LiteralPath $Current) {
        if ((Get-Item -LiteralPath $Current -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            Fail 'PATH_BOUNDARY' "路径包含符号链接或重解析点：$Current"
        }
    }
    foreach ($Segment in ($Rel -split '[\\/]')) {
        if (-not $Segment -or $Segment -eq '.') { continue }
        $Current = Join-Path $Current $Segment
        if (-not (Test-Path -LiteralPath $Current)) { break }
        if ((Get-Item -LiteralPath $Current -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            Fail 'PATH_BOUNDARY' "路径包含符号链接或重解析点：$Current"
        }
    }
}

function Ensure-Directory([string]$BaseDir, [string]$DirPath, [string]$Label) {
    Assert-SafeSubPath $BaseDir $DirPath $Label
    if (Test-Path -LiteralPath $DirPath) {
        if (-not (Test-Path -LiteralPath $DirPath -PathType Container)) {
            Fail 'PATH_BOUNDARY' "$Label 不是有效目录：$DirPath"
        }
        return
    }
    New-Item -ItemType Directory -Path $DirPath -Force | Out-Null
}

if ($Port -lt 1 -or $Port -gt 65535) {
    Fail 'VALIDATION_ERROR' "无效端口号：$Port（允许范围 1-65535）"
}
if ($MaxPortAttempts -lt 1 -or $MaxPortAttempts -gt 200) {
    Fail 'VALIDATION_ERROR' "无效端口探测次数：$MaxPortAttempts"
}

$WorkRoot = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work'))
if (-not (Test-Path -LiteralPath $WorkRoot)) {
    New-Item -ItemType Directory -Path $WorkRoot -Force | Out-Null
}

if ([string]::IsNullOrWhiteSpace($TaskRoot)) {
    $ResolvedTaskRoot = [System.IO.Path]::GetFullPath((Join-Path $WorkRoot 'local-workbench'))
} else {
    $ResolvedTaskRoot = Resolve-ProjectPath $TaskRoot
}

if ([string]::IsNullOrWhiteSpace($RuntimeRoot)) {
    $ResolvedRuntimeRoot = [System.IO.Path]::GetFullPath((Join-Path $ResolvedTaskRoot 'runtime'))
} else {
    $ResolvedRuntimeRoot = Resolve-ProjectPath $RuntimeRoot
}

Ensure-Directory $WorkRoot $ResolvedTaskRoot 'TaskRoot'
Ensure-Directory $ResolvedTaskRoot $ResolvedRuntimeRoot 'RuntimeRoot'

$FrontendDistIndex = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'frontend\dist\index.html'))
if (-not (Test-Path -LiteralPath $FrontendDistIndex -PathType Leaf)) {
    Fail 'FRONTEND_DIST_MISSING' '未找到前端页面构建产物（frontend/dist/index.html）。请先构建前端页面或使用已包含 frontend/dist 的 Release 包。'
}

$PythonRunnerKind = ''
$PythonCommand = ''
$PythonPrefixArgs = @()

$BundledVenvPython = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\environment\venv\Scripts\python.exe'))
$LocalVenvPython = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot '.venv\Scripts\python.exe'))
$PyProjectPath = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'pyproject.toml'))

if (Test-Path -LiteralPath $BundledVenvPython -PathType Leaf) {
    $PythonRunnerKind = 'bundled-venv'
    $PythonCommand = $BundledVenvPython
} elseif (Test-Path -LiteralPath $LocalVenvPython -PathType Leaf) {
    $PythonRunnerKind = 'local-venv'
    $PythonCommand = $LocalVenvPython
} else {
    $UvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($null -ne $UvCmd -and (Test-Path -LiteralPath $PyProjectPath -PathType Leaf)) {
        $PythonRunnerKind = 'uv'
        $PythonCommand = $UvCmd.Source
        $PythonPrefixArgs = @('run', 'python')
    } else {
        $SysPython = Get-Command python -ErrorAction SilentlyContinue
        if ($null -ne $SysPython) {
            $PythonRunnerKind = 'system-python'
            $PythonCommand = $SysPython.Source
        } else {
            $BootstrapScript = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'scripts\bootstrap_environment.ps1'))
            $Hint = "未检测到可用的 Python 运行环境（已依次检查 work/environment/venv、.venv、uv 与系统 python）。请根据 pyproject.toml 安装依赖"
            if (Test-Path -LiteralPath $BootstrapScript -PathType Leaf) {
                $Hint = "$Hint，或运行 scripts\bootstrap_environment.ps1 初始化离线环境。"
            } else {
                $Hint = "$Hint（例如执行 uv sync 或创建 .venv 后重试）。"
            }
            Fail 'ENV_NOT_READY' $Hint
        }
    }
}

$env:JOB_WORKBENCH_TASK_ROOT = $ResolvedTaskRoot
$env:JOB_WORKBENCH_RUNTIME_ROOT = $ResolvedRuntimeRoot
$env:JOB_WORKBENCH_ADAPTER_MODE = $AdapterMode
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = $ProjectRoot

$BrowsersDir = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\environment\browsers'))
if (Test-Path -LiteralPath $BrowsersDir -PathType Container) {
    $env:PLAYWRIGHT_BROWSERS_PATH = $BrowsersDir
}

$BundledEnvVars = @{
    'JOB_WORKBENCH_PDFTOTEXT' = 'work\environment\poppler\poppler-26.09.0\Library\bin\pdftotext.exe'
    'JOB_WORKBENCH_PDFINFO' = 'work\environment\poppler\poppler-26.09.0\Library\bin\pdfinfo.exe'
    'JOB_WORKBENCH_PDFTOPPM' = 'work\environment\poppler\poppler-26.09.0\Library\bin\pdftoppm.exe'
    'JOB_WORKBENCH_REGULAR_FONT' = 'work\environment\fonts\NotoSansCJKsc-Regular.otf'
    'JOB_WORKBENCH_BOLD_FONT' = 'work\environment\fonts\NotoSansCJKsc-Bold.otf'
}
foreach ($Pair in $BundledEnvVars.GetEnumerator()) {
    $Candidate = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Pair.Value))
    if (Test-Path -LiteralPath $Candidate -PathType Leaf) {
        [System.Environment]::SetEnvironmentVariable($Pair.Key, $Candidate, 'Process')
    }
}

if ($CheckOnly) {
    $Summary = [ordered]@{
        status = 'ok'
        python_kind = $PythonRunnerKind
        python = $PythonCommand
        task_root = $ResolvedTaskRoot
        runtime_root = $ResolvedRuntimeRoot
        frontend_dist = $FrontendDistIndex
        port = $Port
        max_port_attempts = $MaxPortAttempts
        adapter_mode = $AdapterMode
    }
    Write-Output ("launch-check-ok " + ($Summary | ConvertTo-Json -Compress))
    exit 0
}

$ServerArgs = @()
if ($PythonPrefixArgs.Count -gt 0) {
    $ServerArgs += $PythonPrefixArgs
}
$ServerArgs += @('-m', 'backend.server', '--host', '127.0.0.1', '--port', [string]$Port, '--max-port-attempts', [string]$MaxPortAttempts)
if (-not $NoBrowser) {
    $ServerArgs += '--open-browser'
}

Write-Output "正在启动求职工作台（首选地址 http://127.0.0.1:$Port，按 Ctrl+C 可安全停止）..."
Push-Location $ProjectRoot
try {
    & $PythonCommand @ServerArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
