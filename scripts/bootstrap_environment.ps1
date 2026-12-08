[CmdletBinding()]
param(
    [string]$AssetDirectory = '',
    [switch]$SkipBrowserInstall
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$TaskRoot = Join-Path $ProjectRoot 'work/job-workbench-stage1-foundation-20260919-resume3'
$TempRoot = Join-Path $TaskRoot 'bootstrap-temp'
$EnvironmentRoot = Join-Path $ProjectRoot 'work/environment'
$UvPath = Join-Path $EnvironmentRoot 'uv/uv.exe'
$PythonInstallRoot = Join-Path $EnvironmentRoot 'python'
$PythonPath = Join-Path $PythonInstallRoot 'cpython-3.13.15-windows-x86_64-none/python.exe'
$VenvRoot = Join-Path $EnvironmentRoot 'venv'
$NodeRoot = Join-Path $EnvironmentRoot 'node/node-v24.21.0-win-x64'
$NodePath = Join-Path $NodeRoot 'node.exe'
$NpmCli = Join-Path $NodeRoot 'node_modules/npm/bin/npm-cli.js'
$UvwPath = Join-Path $EnvironmentRoot 'uv/uvw.exe'
$UvxPath = Join-Path $EnvironmentRoot 'uv/uvx.exe'
$BrowserRoot = Join-Path $EnvironmentRoot 'browsers'
$NpmConfigRoot = Join-Path $TaskRoot 'npm-config'
$EvidenceRoot = Join-Path $TaskRoot 'evidence'
$PythonBinRoot = Join-Path $EnvironmentRoot 'python-bin-disabled'
$UvCacheRoot = Join-Path $ProjectRoot 'work/cache/uv'
$NpmCacheRoot = Join-Path $ProjectRoot 'work/cache/npm'
$FrontendRoot = Join-Path $ProjectRoot 'frontend'
$PopplerRoot = Join-Path $EnvironmentRoot 'poppler'
$PopplerInstallRoot = Join-Path $PopplerRoot 'poppler-26.09.0'
$PdfInfo = Join-Path $PopplerRoot 'poppler-26.09.0/Library/bin/pdfinfo.exe'
$FontRoot = Join-Path $EnvironmentRoot 'fonts'
$RegularFont = Join-Path $FontRoot 'NotoSansCJKsc-Regular.otf'
$BoldFont = Join-Path $FontRoot 'NotoSansCJKsc-Bold.otf'
$ExtractedFontLicense = Join-Path $FontRoot 'LICENSE'
$FontLicense = Join-Path $FontRoot 'LICENSE.txt'

function Fail([string]$Category, [string]$Message) { throw "$Category`: $Message" }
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
function Hash([string]$Path) {
    Assert-SafeProjectPath $Path
    (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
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
function Invoke-CheckedNpm([string[]]$Arguments, [string]$FailureMessage, [switch]$PassThru) {
    Push-Location $FrontendRoot
    try {
        $Output = @(& $NodePath $NpmCli --prefix $FrontendRoot @Arguments 2>&1 | ForEach-Object { $_.ToString() })
        $ExitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    $HasNpmError = @($Output | Where-Object { $_ -match '^npm error(?:\s|$)' }).Count -gt 0
    if ($ExitCode -ne 0 -or $HasNpmError) { Fail 'LOCK_DRIFT' $FailureMessage }
    if ($PassThru) { $Output } else { $Output | Write-Output }
}
function Encode-Arguments([string[]]$Arguments) {
    $Json = ConvertTo-Json -InputObject @($Arguments) -Compress
    [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($Json))
}
function Write-EnvironmentManifest {
    $ManifestPath = Join-Path $ProjectRoot 'config/environment-manifest.json'
    function Rel([string]$Path) { [System.IO.Path]::GetRelativePath($ProjectRoot, $Path).Replace('\','/') }

    $PythonBase = Join-Path $EnvironmentRoot 'python/cpython-3.13.15-windows-x86_64-none/python.exe'
    $PythonBuild = Join-Path $EnvironmentRoot 'python/cpython-3.13.15-windows-x86_64-none/BUILD'
    $Python3Dll = Join-Path $EnvironmentRoot 'python/cpython-3.13.15-windows-x86_64-none/python3.dll'
    $Python313Dll = Join-Path $EnvironmentRoot 'python/cpython-3.13.15-windows-x86_64-none/python313.dll'
    $VenvPython = Join-Path $EnvironmentRoot 'venv/Scripts/python.exe'
    $PdfInfo = Join-Path $EnvironmentRoot 'poppler/poppler-26.09.0/Library/bin/pdfinfo.exe'
    $PdfToPpm = Join-Path $EnvironmentRoot 'poppler/poppler-26.09.0/Library/bin/pdftoppm.exe'
    $PdfToText = Join-Path $EnvironmentRoot 'poppler/poppler-26.09.0/Library/bin/pdftotext.exe'
    $RegularFont = Join-Path $EnvironmentRoot 'fonts/NotoSansCJKsc-Regular.otf'
    $BoldFont = Join-Path $EnvironmentRoot 'fonts/NotoSansCJKsc-Bold.otf'
    $ChromiumPath = Join-Path $BrowserRoot 'chromium-1243/chrome-win64/chrome.exe'
    $PythonRunner = Join-Path $PSScriptRoot 'run_project_python.ps1'
    foreach ($Path in @($BrowserRoot, $UvPath, $PythonBase, $PythonBuild, $Python3Dll, $Python313Dll, $VenvPython, $NodePath, $NpmCli, $PdfInfo, $PdfToPpm, $PdfToText, $RegularFont, $BoldFont, $ChromiumPath, $PythonRunner, $ManifestPath)) {
        Assert-SafeProjectPath $Path
    }
    if (-not (Test-Path -LiteralPath $ChromiumPath -PathType Leaf)) { Fail 'ENV_NOT_READY' 'Chromium revision 1243 is missing' }

    $PowerShellPath = Join-Path $PSHOME 'pwsh.exe'
    $PythonProbe = "import json,platform,sqlite3; print(json.dumps({'version':platform.python_version(),'sqlite_version':sqlite3.sqlite_version,'sqlite_source_id':sqlite3.connect(':memory:').execute('select sqlite_source_id()').fetchone()[0]}))"
    $PythonFacts = & $PowerShellPath -NoProfile -File $PythonRunner -Bootstrap -EncodedArguments (Encode-Arguments @('-c', $PythonProbe))
    if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'Python environment inspection failed' }
    $PythonJson = $PythonFacts | Select-Object -Last 1 | ConvertFrom-Json
    $UvVersion = (& $UvPath --version).Trim().Split(' ')[1]
    if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'uv version inspection failed' }
    $NodeVersion = (& $NodePath --version).TrimStart('v')
    if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'Node version inspection failed' }
    $NpmVersion = (Invoke-CheckedNpm -Arguments @('--version') -FailureMessage 'npm version inspection failed' -PassThru | Select-Object -Last 1).Trim()
    $PdfVersionLine = (& $PdfInfo -v 2>&1 | Select-Object -First 1).ToString()
    if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'Poppler version inspection failed' }

    $Manifest = [ordered]@{
        schema = 'job-workbench-environment-v1'
        platform = [ordered]@{ os = 'windows'; architecture = 'x86_64'; powershell = $PSVersionTable.PSVersion.ToString() }
        uv = [ordered]@{ version = $UvVersion; path = Rel $UvPath; executable_sha256 = Hash $UvPath; source_asset = 'uv-x86_64-pc-windows-msvc.zip'; source_asset_sha256 = 'f730454bf09019754e5e5abd71a8aa18683cb739cba0d9c720bac2e7c901160f'; authenticity = 'downloaded SHA256 recorded; no upstream signature verified' }
        python = [ordered]@{ version = $PythonJson.version; build = 'cpython-3.13.15-windows-x86_64-none'; python_build_standalone_release = '20260901'; source_asset = 'cpython-3.13.15+20260901-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'; source_url = 'https://github.com/astral-sh/python-build-standalone/releases/download/20260901/cpython-3.13.15%2B20260901-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'; source_asset_sha256 = '63d263ab0162f34a241a56dc5b283c22d6e131f5516117e6a921350c69ba7d4f'; source_asset_bytes = 21936514; build_marker_path = Rel $PythonBuild; build_marker = (Get-Content -LiteralPath $PythonBuild -Raw).Trim(); build_marker_sha256 = Hash $PythonBuild; base_path = Rel $PythonBase; base_executable_sha256 = Hash $PythonBase; python3_dll_sha256 = Hash $Python3Dll; python313_dll_sha256 = Hash $Python313Dll; venv_path = Rel $VenvPython; venv_executable_sha256 = Hash $VenvPython; sqlite_version = $PythonJson.sqlite_version; sqlite_source_id = $PythonJson.sqlite_source_id; source = 'uv-managed astral-sh/python-build-standalone asset'; authenticity = 'approved archive rehashed against the pinned official GitHub release SHA256; installed critical binaries matched the archive' }
        node = [ordered]@{ version = $NodeVersion; npm_version = $NpmVersion; path = Rel $NodePath; executable_sha256 = Hash $NodePath; source_asset = 'node-v24.21.0-win-x64.zip'; source_asset_sha256 = '158f7685b44de51f6c0df1d153526cbcd3e1bc739a8dfc607721cef75de9e541' }
        playwright = [ordered]@{ version = '1.63.0'; chromium_version = '153.0.8010.12'; chromium_revision = '1243'; executable_path = Rel $ChromiumPath; executable_sha256 = Hash $ChromiumPath; browser_family = @('chromium','chromium-headless-shell','ffmpeg','winldd') }
        poppler = [ordered]@{ version = '26.09.0'; reported = $PdfVersionLine; pdfinfo_path = Rel $PdfInfo; pdfinfo_sha256 = Hash $PdfInfo; pdftoppm_path = Rel $PdfToPpm; pdftoppm_sha256 = Hash $PdfToPpm; pdftotext_path = Rel $PdfToText; pdftotext_sha256 = Hash $PdfToText; source_asset = 'Release-26.09.0-0.zip'; source_asset_sha256 = '7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0'; packaging = 'oschwartz10612 Windows build of Poppler' }
        fonts = @(
            [ordered]@{ name = 'Noto Sans CJK SC Regular'; version = '2.004'; path = Rel $RegularFont; sha256 = Hash $RegularFont; license = 'SIL Open Font License 1.1' },
            [ordered]@{ name = 'Noto Sans CJK SC Bold'; version = '2.004'; path = Rel $BoldFont; sha256 = Hash $BoldFont; license = 'SIL Open Font License 1.1' }
        )
        font_source = [ordered]@{ source_asset = '08_NotoSansCJKsc.zip'; source_asset_sha256 = 'a927e56f53bd6c3b920bc139c0b94aa36c7d9ad0cf009b159437a1a003581140'; authenticity = 'GitHub release URL and post-download SHA256 recorded; no upstream signature verified' }
        locks = [ordered]@{ pyproject_sha256 = Hash (Join-Path $ProjectRoot 'pyproject.toml'); uv_lock_sha256 = Hash (Join-Path $ProjectRoot 'uv.lock'); package_json_sha256 = Hash (Join-Path $ProjectRoot 'frontend/package.json'); package_lock_sha256 = Hash (Join-Path $ProjectRoot 'frontend/package-lock.json') }
        render = [ordered]@{ page = 'A4'; width_mm = 210; height_mm = 297; tolerance_mm = 1; body_font_px = 12.6; minimum_body_font_px = 12; maximum_pages = 2; pixel_identical_after_font_change = $false }
    }
    Ensure-Directory (Split-Path $ManifestPath -Parent)
    $Manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $ManifestPath -Encoding utf8NoBOM
}

if (-not $IsWindows -or [Environment]::Is64BitOperatingSystem -ne $true) { Fail 'ENV_NOT_READY' 'Windows x64 is required' }
foreach ($Path in @($UvPath, $UvwPath, $UvxPath, $PythonInstallRoot, $PythonPath, $VenvRoot, $NodeRoot, $NodePath, $NpmCli, $BrowserRoot, $PythonBinRoot, $UvCacheRoot, $NpmCacheRoot, $FrontendRoot, $PopplerRoot, $PopplerInstallRoot, $PdfInfo, $FontRoot, $RegularFont, $BoldFont, $ExtractedFontLicense, $FontLicense)) {
    Assert-SafeProjectPath $Path
}
foreach ($Path in @($TaskRoot, $TempRoot, $EnvironmentRoot, $NpmConfigRoot, $EvidenceRoot, $PythonBinRoot, $UvCacheRoot, $NpmCacheRoot)) { Ensure-Directory $Path }

if ($AssetDirectory) {
    $Assets = [System.IO.Path]::GetFullPath($AssetDirectory)
    Assert-SafeProjectPath $Assets
    $AssetHashes = [ordered]@{
        'uv-x86_64-pc-windows-msvc.zip' = 'f730454bf09019754e5e5abd71a8aa18683cb739cba0d9c720bac2e7c901160f'
        'node-v24.21.0-win-x64.zip' = '158f7685b44de51f6c0df1d153526cbcd3e1bc739a8dfc607721cef75de9e541'
        'Release-26.09.0-0.zip' = '7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0'
        '08_NotoSansCJKsc.zip' = 'a927e56f53bd6c3b920bc139c0b94aa36c7d9ad0cf009b159437a1a003581140'
    }
    foreach ($AssetName in $AssetHashes.Keys) {
        $AssetPath = Join-Path $Assets $AssetName
        Assert-SafeProjectPath $AssetPath
        if (-not (Test-Path -LiteralPath $AssetPath -PathType Leaf)) { Fail 'ENV_NOT_READY' "missing fixed asset: $AssetName" }
        $ActualHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $AssetPath).Hash.ToLowerInvariant()
        if ($ActualHash -ne $AssetHashes[$AssetName]) { Fail 'LOCK_DRIFT' "fixed asset hash mismatch: $AssetName" }
    }
    if (-not (Test-Path -LiteralPath $UvPath)) {
        Ensure-Directory (Split-Path $UvPath -Parent)
        tar -xf (Join-Path $Assets 'uv-x86_64-pc-windows-msvc.zip') -C (Split-Path $UvPath -Parent) 'uv.exe' 'uvw.exe' 'uvx.exe'
        if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'uv asset extraction failed' }
    }
    if (-not (Test-Path -LiteralPath $NodePath)) {
        if (Test-Path -LiteralPath $NodeRoot) { Fail 'ENV_NOT_READY' 'partial Node target exists' }
        Ensure-Directory (Split-Path $NodeRoot -Parent)
        Expand-Archive -LiteralPath (Join-Path $Assets 'node-v24.21.0-win-x64.zip') -DestinationPath (Split-Path $NodeRoot -Parent)
    }
    if (-not (Test-Path -LiteralPath $PdfInfo)) {
        if (Test-Path -LiteralPath $PopplerInstallRoot) { Fail 'ENV_NOT_READY' 'partial Poppler target exists' }
        Ensure-Directory $PopplerRoot
        Expand-Archive -LiteralPath (Join-Path $Assets 'Release-26.09.0-0.zip') -DestinationPath $PopplerRoot
    }
    if (-not (Test-Path -LiteralPath $RegularFont)) {
        Ensure-Directory $FontRoot
        tar -xf (Join-Path $Assets '08_NotoSansCJKsc.zip') -C $FontRoot 'NotoSansCJKsc-Regular.otf' 'NotoSansCJKsc-Bold.otf' 'LICENSE'
        if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'font asset extraction failed' }
        Move-Item -LiteralPath $ExtractedFontLicense -Destination $FontLicense
    }
}

foreach ($Required in @($UvPath, $NodePath)) {
    Assert-SafeProjectPath $Required
    if (-not (Test-Path -LiteralPath $Required -PathType Leaf)) { Fail 'ENV_NOT_READY' "missing fixed tool: $Required" }
}

$env:UV_PYTHON_INSTALL_DIR = $PythonInstallRoot
$env:UV_PYTHON_BIN_DIR = $PythonBinRoot
$env:UV_PROJECT_ENVIRONMENT = $VenvRoot
$env:UV_CACHE_DIR = $UvCacheRoot
$env:PLAYWRIGHT_BROWSERS_PATH = $BrowserRoot
$env:TEMP = $TempRoot
$env:TMP = $TempRoot
$env:UV_NO_CONFIG = '1'
$env:PYTHONNOUSERSITE = '1'

if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    Assert-SafeProjectPath $PythonPath
    & $UvPath --no-config python install 3.13.15 --no-bin --install-dir $PythonInstallRoot
    if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'fixed Python installation failed' }
}

& $UvPath --no-config sync --locked --project $ProjectRoot --python $PythonPath --no-install-project
if ($LASTEXITCODE -ne 0) { Fail 'LOCK_DRIFT' 'uv sync --locked failed' }

$EmptyUserConfig = Join-Path $NpmConfigRoot 'empty-user.npmrc'
$EmptyGlobalConfig = Join-Path $NpmConfigRoot 'empty-global.npmrc'
Ensure-EmptyConfig $EmptyUserConfig
Ensure-EmptyConfig $EmptyGlobalConfig
$env:NPM_CONFIG_USERCONFIG = $EmptyUserConfig
$env:NPM_CONFIG_GLOBALCONFIG = $EmptyGlobalConfig
$env:NPM_CONFIG_CACHE = $NpmCacheRoot
$env:NPM_CONFIG_AUDIT = 'false'
$env:NPM_CONFIG_FUND = 'false'
$env:NPM_CONFIG_UPDATE_NOTIFIER = 'false'
Invoke-CheckedNpm -Arguments @('ci', '--ignore-scripts') -FailureMessage 'npm ci failed'

if (-not $SkipBrowserInstall) {
    $PythonRunner = Join-Path $PSScriptRoot 'run_project_python.ps1'
    Assert-SafeProjectPath $PythonRunner
    $PowerShellPath = Join-Path $PSHOME 'pwsh.exe'
    & $PowerShellPath -NoProfile -File $PythonRunner -Bootstrap -EncodedArguments (Encode-Arguments @('-m', 'playwright', 'install', 'chromium'))
    if ($LASTEXITCODE -ne 0) { Fail 'ENV_NOT_READY' 'Playwright Chromium installation failed' }
}

Write-EnvironmentManifest
Write-Output 'environment-bootstrap-ok'
