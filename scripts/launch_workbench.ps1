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
$MinPythonMajor = 3
$MinPythonMinor = 11
$MaxPythonExclusiveMinor = 15
$MirrorPyPiIndex = 'https://pypi.tuna.tsinghua.edu.cn/simple'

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

function Test-PythonVersion([string]$Executable, [string[]]$PrefixArgs) {
    $ProbeArgs = @()
    if ($null -ne $PrefixArgs -and $PrefixArgs.Count -gt 0) {
        $ProbeArgs += $PrefixArgs
    }
    $ProbeArgs += @('-c', "import sys; print('%d.%d.%d' % sys.version_info[:3])")
    try {
        $Output = & $Executable @ProbeArgs 2>$null
        $ExitCode = $LASTEXITCODE
    } catch {
        return @{ found = $false; supported = $false; version = '' }
    }
    if ($ExitCode -ne 0) {
        return @{ found = $false; supported = $false; version = '' }
    }
    $VersionLine = ''
    foreach ($Line in @($Output)) {
        $Trimmed = ([string]$Line).Trim()
        if ($Trimmed -match '^(\d+)\.(\d+)\.(\d+)$') {
            $VersionLine = $Trimmed
            $Major = [int]$Matches[1]
            $Minor = [int]$Matches[2]
            $Supported = ($Major -eq $MinPythonMajor) -and ($Minor -ge $MinPythonMinor) -and ($Minor -lt $MaxPythonExclusiveMinor)
            return @{
                found = $true
                supported = $Supported
                version = $VersionLine
                major = $Major
                minor = $Minor
            }
        }
    }
    return @{ found = $false; supported = $false; version = '' }
}

function Test-RuntimeDepsReady([string]$PythonExe, [string[]]$PrefixArgs) {
    $ProbeArgs = @()
    if ($null -ne $PrefixArgs -and $PrefixArgs.Count -gt 0) {
        $ProbeArgs += $PrefixArgs
    }
    $ProbeArgs += @('-c', 'import fastapi, uvicorn, pydantic, playwright, pdfminer, pypdfium2, PIL')
    try {
        $null = & $PythonExe @ProbeArgs 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Get-ProjectRuntimeDependencies([string]$PyProjectFile) {
    if (-not (Test-Path -LiteralPath $PyProjectFile -PathType Leaf)) {
        Fail 'ENV_NOT_READY' "未找到依赖声明文件：$PyProjectFile"
    }
    $Raw = Get-Content -Raw -LiteralPath $PyProjectFile -Encoding UTF8
    $BlockMatch = [System.Text.RegularExpressions.Regex]::Match(
        $Raw,
        '(?ms)^dependencies\s*=\s*\[(?<body>.*?)\]'
    )
    if (-not $BlockMatch.Success) {
        Fail 'ENV_NOT_READY' "无法从 pyproject.toml 解析运行依赖列表。"
    }
    $Deps = @()
    foreach ($ItemMatch in [System.Text.RegularExpressions.Regex]::Matches($BlockMatch.Groups['body'].Value, '"([^"]+)"')) {
        $Val = $ItemMatch.Groups[1].Value.Trim()
        if (-not [string]::IsNullOrWhiteSpace($Val)) {
            $Deps += $Val
        }
    }
    if ($Deps.Count -eq 0) {
        Fail 'ENV_NOT_READY' "pyproject.toml 中的运行依赖列表为空。"
    }
    return $Deps
}

function Find-SystemPython() {
    $Candidates = @()
    foreach ($Name in @('python', 'python3')) {
        $Cmd = Get-Command $Name -ErrorAction SilentlyContinue
        if ($null -ne $Cmd -and -not [string]::IsNullOrWhiteSpace($Cmd.Source)) {
            $Candidates += @{ exe = $Cmd.Source; prefix = @() }
        }
    }
    $PyLauncher = Get-Command 'py' -ErrorAction SilentlyContinue
    if ($null -ne $PyLauncher -and -not [string]::IsNullOrWhiteSpace($PyLauncher.Source)) {
        foreach ($Tag in @('-3.14', '-3.13', '-3.12', '-3.11', '-3')) {
            $Candidates += @{ exe = $PyLauncher.Source; prefix = @($Tag) }
        }
    }

    $UnsupportedVersion = ''
    foreach ($Candidate in $Candidates) {
        $Info = Test-PythonVersion $Candidate.exe $Candidate.prefix
        if (-not $Info.found) { continue }
        if ($Info.supported) {
            return @{
                found = $true
                supported = $true
                exe = $Candidate.exe
                prefix = $Candidate.prefix
                version = $Info.version
            }
        }
        if ([string]::IsNullOrWhiteSpace($UnsupportedVersion)) {
            $UnsupportedVersion = $Info.version
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($UnsupportedVersion)) {
        return @{
            found = $true
            supported = $false
            exe = ''
            prefix = @()
            version = $UnsupportedVersion
        }
    }
    return @{ found = $false; supported = $false; exe = ''; prefix = @(); version = '' }
}

function Sync-EnvWithUv([string]$UvExe, [string]$LockFile, [string]$CleanupDirOnFail = '') {
    $SyncArgs = @('sync', '--no-dev')
    if (Test-Path -LiteralPath $LockFile -PathType Leaf) {
        $SyncArgs = @('sync', '--frozen', '--no-dev')
    }
    Write-Output "首次启动或依赖更新：正在通过 uv 按锁文件同步项目独立环境 .venv，请耐心等待..."
    Push-Location $ProjectRoot
    try {
        & $UvExe @SyncArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Output "官方 PyPI 源同步失败，正在自动切换清华镜像源重试..."
            $MirrorSyncArgs = @($SyncArgs + @('--default-index', $MirrorPyPiIndex))
            & $UvExe @MirrorSyncArgs
            if ($LASTEXITCODE -ne 0) {
                $ExitCode = $LASTEXITCODE
                if (-not [string]::IsNullOrWhiteSpace($CleanupDirOnFail) -and (Test-Path -LiteralPath $CleanupDirOnFail)) {
                    Remove-Item -LiteralPath $CleanupDirOnFail -Recurse -Force -ErrorAction SilentlyContinue
                }
                Fail 'ENV_BOOTSTRAP_FAILED' "通过 uv 同步运行依赖失败（官方源与清华镜像源均失败，退出码 $ExitCode）。请检查网络连接后重试，或在终端手动执行：uv $($SyncArgs -join ' ') --default-index $MirrorPyPiIndex"
            }
        }
    } finally {
        Pop-Location
    }
}

function Install-DepsIntoVenv([string]$VenvPython, [string]$PyProjectFile, [string]$CleanupDirOnFail = '') {
    $RuntimeDeps = Get-ProjectRuntimeDependencies $PyProjectFile
    Write-Output "正在向项目独立环境 .venv 安装运行依赖（官方 PyPI 源），预计需要 1-3 分钟，请耐心等待..."
    & $VenvPython -m pip install --disable-pip-version-check @RuntimeDeps
    if ($LASTEXITCODE -ne 0) {
        Write-Output "官方 PyPI 源下载失败，正在自动切换清华镜像源重试..."
        & $VenvPython -m pip install --disable-pip-version-check -i $MirrorPyPiIndex @RuntimeDeps
        if ($LASTEXITCODE -ne 0) {
            $ExitCode = $LASTEXITCODE
            $ManualCmd = ".venv\Scripts\python.exe -m pip install -i $MirrorPyPiIndex $($RuntimeDeps -join ' ')"
            if (-not [string]::IsNullOrWhiteSpace($CleanupDirOnFail) -and (Test-Path -LiteralPath $CleanupDirOnFail)) {
                Remove-Item -LiteralPath $CleanupDirOnFail -Recurse -Force -ErrorAction SilentlyContinue
                $ManualCmd = "python -m venv .venv ; $ManualCmd"
            }
            Fail 'ENV_BOOTSTRAP_FAILED' "向 .venv 安装 Python 依赖失败（官方源与清华镜像源均失败，退出码 $ExitCode）。请检查网络后重试，或手动执行：$ManualCmd"
        }
    }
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

# Set interpreter isolation env vars BEFORE probing dependencies so host env or user site-packages cannot interfere.
Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue
Remove-Item Env:VIRTUAL_ENV -ErrorAction SilentlyContinue
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = $ProjectRoot

$PythonRunnerKind = ''
$PythonCommand = ''
$PythonPrefixArgs = @()
$PythonVersionText = ''
$NeedsBootstrap = $false

$PortablePython = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'runtime\py\python.exe'))
$BundledVenvPython = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\environment\venv\Scripts\python.exe'))
$LocalVenvDir = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot '.venv'))
$LocalVenvPython = [System.IO.Path]::GetFullPath((Join-Path $LocalVenvDir 'Scripts\python.exe'))
$PyProjectPath = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'pyproject.toml'))
$UvLockPath = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'uv.lock'))
$UvCmd = Get-Command uv -ErrorAction SilentlyContinue

if (Test-Path -LiteralPath $PortablePython -PathType Leaf) {
    $PythonRunnerKind = 'portable-python'
    $PythonCommand = $PortablePython
    $PortableInfo = Test-PythonVersion $PortablePython @()
    if ($PortableInfo.found) {
        $PythonVersionText = $PortableInfo.version
    }
} elseif (Test-Path -LiteralPath $BundledVenvPython -PathType Leaf) {
    $PythonRunnerKind = 'bundled-venv'
    $PythonCommand = $BundledVenvPython
    $BundledInfo = Test-PythonVersion $BundledVenvPython @()
    if ($BundledInfo.found) {
        $PythonVersionText = $BundledInfo.version
    }
} elseif (Test-Path -LiteralPath $LocalVenvPython -PathType Leaf) {
    $LocalInfo = Test-PythonVersion $LocalVenvPython @()
    if ($LocalInfo.found -and (-not $LocalInfo.supported)) {
        Fail 'PYTHON_VERSION_UNSUPPORTED' "检测到项目 .venv 使用的 Python 版本为 $($LocalInfo.version)，本项目需要 Python 3.11–3.14。请删除 .venv 目录后重新双击启动。"
    }
    $PythonRunnerKind = 'local-venv'
    $PythonCommand = $LocalVenvPython
    if ($LocalInfo.found) {
        $PythonVersionText = $LocalInfo.version
    }
    if (-not (Test-RuntimeDepsReady $LocalVenvPython @())) {
        $NeedsBootstrap = $true
    }
} elseif ($null -ne $UvCmd -and (Test-Path -LiteralPath $PyProjectPath -PathType Leaf)) {
    $PythonRunnerKind = 'uv'
    $PythonCommand = $UvCmd.Source
    $PythonPrefixArgs = @('run', '--no-dev', 'python')
    $NeedsBootstrap = $true
} else {
    $SysPy = Find-SystemPython
    if ($SysPy.found -and $SysPy.supported) {
        $PythonRunnerKind = 'system-python'
        $PythonCommand = $SysPy.exe
        $PythonPrefixArgs = $SysPy.prefix
        $PythonVersionText = $SysPy.version
        if (-not (Test-RuntimeDepsReady $SysPy.exe $SysPy.prefix)) {
            $NeedsBootstrap = $true
        }
    } elseif ($SysPy.found -and (-not $SysPy.supported)) {
        Fail 'PYTHON_VERSION_UNSUPPORTED' "检测到本机 Python 版本为 $($SysPy.version)，本项目需要 Python 3.11–3.14（或安装 uv 自动管理 Python：winget install astral-sh.uv）。请升级 Python 或安装 uv 后重试。"
    } else {
        $BootstrapScript = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'scripts\bootstrap_environment.ps1'))
        $Hint = '未检测到可用的 Python 3.11–3.14 或 uv 运行环境（已依次检查 work/environment/venv、.venv、uv 与系统 python）。请先安装 uv（推荐：winget install astral-sh.uv）或安装 Python 3.11–3.14 后重新双击启动'
        if (Test-Path -LiteralPath $BootstrapScript -PathType Leaf) {
            $Hint = "$Hint，或运行 scripts\bootstrap_environment.ps1 初始化离线环境。"
        } else {
            $Hint = "$Hint。"
        }
        Fail 'ENV_NOT_READY' $Hint
    }
}

$env:JOB_WORKBENCH_TASK_ROOT = $ResolvedTaskRoot
$env:JOB_WORKBENCH_RUNTIME_ROOT = $ResolvedRuntimeRoot
$env:JOB_WORKBENCH_ADAPTER_MODE = $AdapterMode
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
        python_version = $PythonVersionText
        needs_bootstrap = $NeedsBootstrap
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

if ($NeedsBootstrap) {
    if ($PythonRunnerKind -eq 'uv') {
        Sync-EnvWithUv $UvCmd.Source $UvLockPath $LocalVenvDir
        if (Test-Path -LiteralPath $LocalVenvPython -PathType Leaf) {
            $PythonRunnerKind = 'local-venv'
            $PythonCommand = $LocalVenvPython
            $PythonPrefixArgs = @()
        }
    } elseif ($PythonRunnerKind -eq 'local-venv') {
        if ($null -ne $UvCmd -and (Test-Path -LiteralPath $PyProjectPath -PathType Leaf)) {
            Sync-EnvWithUv $UvCmd.Source $UvLockPath
        } else {
            Install-DepsIntoVenv $LocalVenvPython $PyProjectPath
        }
        if (-not (Test-RuntimeDepsReady $LocalVenvPython @())) {
            Fail 'ENV_BOOTSTRAP_FAILED' '独立环境 .venv 依赖同步完成但导入校验仍未通过，请删除 .venv 后重新双击启动。'
        }
    } elseif ($PythonRunnerKind -eq 'system-python') {
        Write-Output "首次启动：正在使用本机 Python $PythonVersionText 在项目目录创建独立环境 .venv..."
        $VenvArgs = @()
        if ($PythonPrefixArgs.Count -gt 0) {
            $VenvArgs += $PythonPrefixArgs
        }
        $VenvArgs += @('-m', 'venv', $LocalVenvDir)
        & $PythonCommand @VenvArgs
        if ($LASTEXITCODE -ne 0 -or (-not (Test-Path -LiteralPath $LocalVenvPython -PathType Leaf))) {
            if (Test-Path -LiteralPath $LocalVenvDir) {
                Remove-Item -LiteralPath $LocalVenvDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            Fail 'ENV_BOOTSTRAP_FAILED' "创建项目独立环境 .venv 失败（退出码 $LASTEXITCODE）。请确认当前 Python 安装包含 venv 与 pip 模块，或改用 uv 启动。"
        }
        Install-DepsIntoVenv $LocalVenvPython $PyProjectPath $LocalVenvDir
        if (-not (Test-RuntimeDepsReady $LocalVenvPython @())) {
            if (Test-Path -LiteralPath $LocalVenvDir) {
                Remove-Item -LiteralPath $LocalVenvDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            Fail 'ENV_BOOTSTRAP_FAILED' '独立环境 .venv 依赖安装完成后校验未通过，请检查上方输出。'
        }
        $PythonRunnerKind = 'local-venv'
        $PythonCommand = $LocalVenvPython
        $PythonPrefixArgs = @()
    }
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
