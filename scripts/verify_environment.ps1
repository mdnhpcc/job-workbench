[CmdletBinding()]
param([string]$ManifestPath = '')

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if ([string]::IsNullOrWhiteSpace($ManifestPath)) { $ManifestPath = Join-Path $ProjectRoot 'config/environment-manifest.json' }
function Fail([string]$Category, [string]$Message) { [Console]::Error.WriteLine("$Category`: $Message"); exit 2 }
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
function Resolve-ProjectRelativePath([string]$RelativePath) {
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or [System.IO.Path]::IsPathRooted($RelativePath)) {
        Fail 'PATH_BOUNDARY' "manifest path is not project-relative: $RelativePath"
    }
    $Path = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $RelativePath))
    Assert-SafeProjectPath $Path
    $Path
}
function Hash([string]$Path) {
    Assert-SafeProjectPath $Path
    (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}
function Encode-Arguments([string[]]$Arguments) {
    $Json = ConvertTo-Json -InputObject @($Arguments) -Compress
    [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($Json))
}
Assert-SafeProjectPath $ManifestPath
if (-not (Test-Path -LiteralPath $ManifestPath)) { Fail 'ENV_NOT_READY' 'manifest is missing' }
$Manifest = Get-Content -Raw -LiteralPath $ManifestPath | ConvertFrom-Json
$Checks = @(
    @('pyproject.toml', $Manifest.locks.pyproject_sha256), @('uv.lock', $Manifest.locks.uv_lock_sha256),
    @('frontend/package.json', $Manifest.locks.package_json_sha256), @('frontend/package-lock.json', $Manifest.locks.package_lock_sha256),
    @($Manifest.uv.path, $Manifest.uv.executable_sha256), @($Manifest.python.base_path, $Manifest.python.base_executable_sha256),
    @($Manifest.python.venv_path, $Manifest.python.venv_executable_sha256),
    @($Manifest.node.path, $Manifest.node.executable_sha256), @($Manifest.playwright.executable_path, $Manifest.playwright.executable_sha256),
    @($Manifest.poppler.pdfinfo_path, $Manifest.poppler.pdfinfo_sha256), @($Manifest.poppler.pdftoppm_path, $Manifest.poppler.pdftoppm_sha256),
    @($Manifest.poppler.pdftotext_path, $Manifest.poppler.pdftotext_sha256),
    @($Manifest.fonts[0].path, $Manifest.fonts[0].sha256), @($Manifest.fonts[1].path, $Manifest.fonts[1].sha256)
)
foreach ($Check in $Checks) {
    $Path = Resolve-ProjectRelativePath $Check[0]
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { Fail 'ENV_NOT_READY' "missing $($Check[0])" }
    if ((Hash $Path) -ne $Check[1]) { Fail 'LOCK_DRIFT' "hash mismatch $($Check[0])" }
}
$PythonRunner = Join-Path $PSScriptRoot 'run_project_python.ps1'
$NodeRunner = Join-Path $PSScriptRoot 'run_project_node.ps1'
Assert-SafeProjectPath $PythonRunner
Assert-SafeProjectPath $NodeRunner
$PowerShellPath = Join-Path $PSHOME 'pwsh.exe'
$PythonFactsText = (& $PowerShellPath -NoProfile -File $PythonRunner -EncodedArguments (Encode-Arguments @('-c', "import importlib.metadata,json,platform,sqlite3; print(json.dumps({'python':platform.python_version(),'sqlite':sqlite3.sqlite_version,'sqlite_source_id':sqlite3.sqlite_version_info and sqlite3.connect(':memory:').execute('select sqlite_source_id()').fetchone()[0],'playwright':importlib.metadata.version('playwright')},separators=(',',':')))")) | Select-Object -Last 1).Trim()
if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'Python runner version check failed' }
$PythonFacts = $PythonFactsText | ConvertFrom-Json
$NodeVersion = (& $PowerShellPath -NoProfile -File $NodeRunner -Tool node -EncodedArguments (Encode-Arguments @('--version')) | Select-Object -Last 1).Trim().TrimStart('v')
if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'Node runner version check failed' }
$NpmVersion = (& $PowerShellPath -NoProfile -File $NodeRunner -Tool npm -EncodedArguments (Encode-Arguments @('--version')) | Select-Object -Last 1).Trim()
if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'npm runner version check failed' }
if ($PythonFacts.python -ne $Manifest.python.version) { Fail 'LOCK_DRIFT' 'Python version mismatch' }
if ($PythonFacts.sqlite -ne $Manifest.python.sqlite_version -or $PythonFacts.sqlite_source_id -ne $Manifest.python.sqlite_source_id) { Fail 'LOCK_DRIFT' 'SQLite build mismatch' }
if ($PythonFacts.playwright -ne $Manifest.playwright.version) { Fail 'LOCK_DRIFT' 'Playwright version mismatch' }
if ($NodeVersion -ne $Manifest.node.version) { Fail 'LOCK_DRIFT' 'Node version mismatch' }
if ($NpmVersion -ne $Manifest.node.npm_version) { Fail 'LOCK_DRIFT' 'npm version mismatch' }

$UvPath = Resolve-ProjectRelativePath $Manifest.uv.path
$VenvPython = Resolve-ProjectRelativePath $Manifest.python.venv_path
$env:UV_NO_CONFIG = '1'
$env:UV_NO_MANAGED_PYTHON = '1'
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:UV_OFFLINE = '1'
$env:UV_CACHE_DIR = Join-Path $ProjectRoot 'work/cache/uv'
$env:UV_PROJECT_ENVIRONMENT = Join-Path $ProjectRoot 'work/environment/venv'
$UvCheck = @(& $UvPath sync --locked --offline --check --no-python-downloads --project $ProjectRoot --python $VenvPython 2>&1 | ForEach-Object { $_.ToString() })
if ($LASTEXITCODE -ne 0) { Fail 'LOCK_DRIFT' "Python installed closure mismatch: $($UvCheck -join ' ')" }
$NpmCheck = @(& $PowerShellPath -NoProfile -File $NodeRunner -Tool npm -EncodedArguments (Encode-Arguments @('ls', '--all', '--json')) 2>&1 | ForEach-Object { $_.ToString() })
if ($LASTEXITCODE -ne 0) { Fail 'LOCK_DRIFT' "npm installed closure mismatch: $($NpmCheck -join ' ')" }
Write-Output 'environment-verify-ok'
