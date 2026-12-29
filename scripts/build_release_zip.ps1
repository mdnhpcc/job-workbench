[CmdletBinding()]
param(
    [string]$OutputPath = '',
    [ValidateSet('windows', 'macos')][string]$TargetPlatform = 'windows',
    [switch]$IncludePortableRuntime,
    [switch]$IncludeLightweightPortable,
    [string]$LicenseAuditRoot = '',
    [string]$SourceRoot = '',
    [string]$RulesPath = '',
    [string]$AuditLightweightStagingDir = ''
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))

function Resolve-TargetPath([string]$RawPath, [string]$BaseDir) {
    if ([System.IO.Path]::IsPathRooted($RawPath)) {
        return [System.IO.Path]::GetFullPath($RawPath)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $BaseDir $RawPath))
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

function Ensure-Directory([string]$DirPath) {
    if (-not (Test-Path -LiteralPath $DirPath -PathType Container)) {
        New-Item -ItemType Directory -Path $DirPath -Force | Out-Null
    }
}

function Write-Utf8NoBom([string]$TargetPath, [string]$Text) {
    Ensure-Directory (Split-Path -Parent $TargetPath)
    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($TargetPath, $Text, $Utf8NoBom)
}

function Load-ExportRules([string]$FilePath) {
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        throw "PUBLIC_EXPORT_RULES_MISSING: missing rules file at $FilePath"
    }
    $RawJson = [System.IO.File]::ReadAllText($FilePath, [System.Text.Encoding]::UTF8)
    return ($RawJson | ConvertFrom-Json)
}

function Test-StrippedByRules([string]$RepoRelUnix, $Rules) {
    $Norm = $RepoRelUnix.TrimStart('/').Replace('\', '/')
    if (-not $Norm) { return $false }

    foreach ($Exact in @($Rules.strip_exact_files)) {
        if ($Norm.Equals(([string]$Exact).Replace('\', '/').TrimStart('/'), [System.StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    foreach ($Prefix in @($Rules.strip_prefixes)) {
        $P = ([string]$Prefix).Replace('\', '/').Trim('/')
        if ($Norm -eq $P -or $Norm.StartsWith($P + '/', [System.StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    $Segments = $Norm -split '/'
    $Leaf = $Segments[$Segments.Length - 1]
    foreach ($Glob in @($Rules.strip_globs)) {
        $G = ([string]$Glob).Replace('\', '/').TrimStart('/')
        $Wildcard = New-Object System.Management.Automation.WildcardPattern($G, [System.Management.Automation.WildcardOptions]::IgnoreCase)
        if ($G.Contains('/')) {
            if ($Wildcard.IsMatch($Norm)) { return $true }
        } else {
            if ($Wildcard.IsMatch($Leaf)) { return $true }
        }
    }
    return $false
}

function Test-MatchesAnyGlob([string]$RepoRelUnix, [string[]]$Globs) {
    if ($null -eq $Globs -or $Globs.Count -eq 0) { return $false }
    $Norm = $RepoRelUnix.TrimStart('/').Replace('\', '/')
    if (-not $Norm) { return $false }
    $Segments = $Norm -split '/'
    $Leaf = $Segments[$Segments.Length - 1]
    foreach ($Glob in $Globs) {
        $G = ([string]$Glob).Replace('\', '/').TrimStart('/')
        if (-not $G) { continue }
        $Wildcard = New-Object System.Management.Automation.WildcardPattern($G, [System.Management.Automation.WildcardOptions]::IgnoreCase)
        if ($G.Contains('/')) {
            if ($Wildcard.IsMatch($Norm)) { return $true }
        } else {
            if ($Wildcard.IsMatch($Leaf)) { return $true }
        }
    }
    return $false
}

function Test-ExcludedByPlatformProfile([string]$RepoRelUnix, $PlatformProfile) {
    if ($null -eq $PlatformProfile) { return $false }
    $Norm = $RepoRelUnix.TrimStart('/').Replace('\', '/')
    if (-not $Norm) { return $false }
    foreach ($RelPath in @($PlatformProfile.exclude_rel_paths)) {
        if (-not $RelPath) { continue }
        if ($Norm.Equals(([string]$RelPath).Replace('\', '/').TrimStart('/'), [System.StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    if (Test-MatchesAnyGlob $Norm @($PlatformProfile.exclude_file_globs)) {
        return $true
    }
    return $false
}

function Test-ExcludedRelativePath([string]$RelUnix, [string]$RepoRelUnix, $Rules, $PlatformProfile) {
    $Norm = $RelUnix.TrimStart('/').Replace('\', '/')
    if (-not $Norm) { return $false }
    if (Test-StrippedByRules $RepoRelUnix $Rules) {
        return $true
    }
    if (Test-ExcludedByPlatformProfile $RepoRelUnix $PlatformProfile) {
        return $true
    }
    $Segments = $Norm -split '/'
    $ExcludedDirs = @($Rules.release_zip.excluded_dir_names)
    foreach ($Seg in $Segments) {
        if ($ExcludedDirs -contains $Seg) {
            return $true
        }
    }
    $Leaf = $Segments[$Segments.Length - 1]
    foreach ($Pattern in @($Rules.release_zip.excluded_file_globs)) {
        if ($Leaf -like [string]$Pattern) {
            return $true
        }
    }
    foreach ($ExactName in @($Rules.release_zip.excluded_exact_names)) {
        if ($Leaf.Equals([string]$ExactName, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    return $false
}

function Copy-FilteredTree([string]$SourceDir, [string]$DestDir, [string]$RepoPrefixUnix, $Rules, $PlatformProfile) {
    if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) {
        return
    }
    Ensure-Directory $DestDir
    $Items = Get-ChildItem -LiteralPath $SourceDir -Recurse -Force
    foreach ($Item in $Items) {
        $Rel = Get-RelativeSubPath $SourceDir $Item.FullName
        if ($null -eq $Rel -or $Rel -eq '.') { continue }
        $RelUnix = $Rel.Replace('\', '/')
        $RepoRelUnix = if ($RepoPrefixUnix) { "$RepoPrefixUnix/$RelUnix" } else { $RelUnix }
        if (Test-ExcludedRelativePath $RelUnix $RepoRelUnix $Rules $PlatformProfile) { continue }

        $Target = Join-Path $DestDir $Rel
        if ($Item.PSIsContainer) {
            Ensure-Directory $Target
        } else {
            Ensure-Directory (Split-Path -Parent $Target)
            Copy-Item -LiteralPath $Item.FullName -Destination $Target -Force
        }
    }
}

function Copy-FileItem([string]$RelPath, [string]$BaseRoot, [string]$StagingRoot, $Rules, $PlatformProfile) {
    $RelUnix = $RelPath.Replace('\', '/').TrimStart('/')
    if (Test-StrippedByRules $RelUnix $Rules) {
        return
    }
    if (Test-ExcludedByPlatformProfile $RelUnix $PlatformProfile) {
        return
    }
    $Src = Join-Path $BaseRoot ($RelUnix.Replace('/', '\'))
    if (-not (Test-Path -LiteralPath $Src -PathType Leaf)) {
        return
    }
    $Dst = Join-Path $StagingRoot ($RelUnix.Replace('/', '\'))
    Ensure-Directory (Split-Path -Parent $Dst)
    Copy-Item -LiteralPath $Src -Destination $Dst -Force
}

function Sanitize-ReadmeForRelease([string]$RawReadme, $Rules) {
    $StartRegex = [string]$Rules.readme_sanitization.strip_block_start_regex
    $EndRegex = [string]$Rules.readme_sanitization.strip_block_end_regex
    $LineRegexes = @($Rules.readme_sanitization.strip_line_regexes)

    $Lines = [regex]::Split($RawReadme, '\r?\n')
    $Kept = New-Object System.Collections.Generic.List[string]
    $SkipBlock = $false
    foreach ($Line in $Lines) {
        if ($StartRegex -and ($Line -match $StartRegex)) {
            $SkipBlock = $true
            while ($Kept.Count -gt 0 -and ([string]::IsNullOrWhiteSpace($Kept[$Kept.Count - 1]) -or $Kept[$Kept.Count - 1] -match '^\s*##\s+')) {
                $WasHeading = $Kept[$Kept.Count - 1] -match '^\s*##\s+'
                $Kept.RemoveAt($Kept.Count - 1)
                if ($WasHeading) { break }
            }
            continue
        }
        if ($SkipBlock) {
            if ($EndRegex -and ($Line -match $EndRegex)) {
                $SkipBlock = $false
            }
            continue
        }
        $StripLine = $false
        foreach ($Pat in $LineRegexes) {
            if ($Pat -and ($Line -match [string]$Pat)) {
                $StripLine = $true
                break
            }
        }
        if ($StripLine) {
            while ($Kept.Count -gt 0 -and [string]::IsNullOrWhiteSpace($Kept[$Kept.Count - 1])) {
                $Kept.RemoveAt($Kept.Count - 1)
            }
            if ($Kept.Count -gt 0 -and $Kept[$Kept.Count - 1] -match '^\s*##\s+') {
                $Kept.RemoveAt($Kept.Count - 1)
            }
            continue
        }
        $Kept.Add($Line)
    }
    while ($Kept.Count -gt 0 -and [string]::IsNullOrWhiteSpace($Kept[$Kept.Count - 1])) {
        $Kept.RemoveAt($Kept.Count - 1)
    }
    $SanitizedBody = ($Kept.ToArray()) -join "`n"
    if ($Kept.Count -eq 0 -or [string]::IsNullOrWhiteSpace($SanitizedBody)) {
        throw 'README_SANITIZATION_EMPTY: 清洗后的 README.md 内容为空，已中止打包'
    }
    if ([regex]::IsMatch($RawReadme, '(?m)^\s*#\s+\S') -and (-not [regex]::IsMatch($SanitizedBody, '(?m)^\s*#\s+\S'))) {
        throw 'README_SANITIZATION_EMPTY: 清洗后的 README.md 丢失主标题，已中止打包'
    }
    return $SanitizedBody + "`n"
}

function Assert-DesensitizedTree([string]$TreeRoot, $Rules) {
    $SkipExts = @($Rules.desensitization_scan.skip_extensions | ForEach-Object { ([string]$_).ToLowerInvariant() })
    $Placeholders = @($Rules.desensitization_scan.allowed_placeholders | ForEach-Object { ([string]$_).ToLowerInvariant() })
    $PatternEntries = @($Rules.desensitization_scan.patterns.PSObject.Properties)

    $Files = Get-ChildItem -LiteralPath $TreeRoot -Recurse -File -Force
    foreach ($File in $Files) {
        $Rel = Get-RelativeSubPath $TreeRoot $File.FullName
        if ($null -eq $Rel -or $Rel -eq '.') { continue }
        $RelUnix = $Rel.Replace('\', '/')
        if ($RelUnix.StartsWith('work/environment/', [System.StringComparison]::OrdinalIgnoreCase)) {
            continue
        }
        $Ext = [System.IO.Path]::GetExtension($File.Name).ToLowerInvariant()
        if ($SkipExts -contains $Ext) {
            continue
        }
        $Bytes = [System.IO.File]::ReadAllBytes($File.FullName)
        $ProbeLen = [Math]::Min($Bytes.Length, 4096)
        if ($ProbeLen -gt 0 -and [Array]::IndexOf($Bytes, [byte]0, 0, $ProbeLen) -ge 0) {
            continue
        }
        $Text = [System.Text.Encoding]::UTF8.GetString($Bytes)
        foreach ($Prop in $PatternEntries) {
            $PatName = [string]$Prop.Name
            $PatExpr = [string]$Prop.Value
            $Matches = [regex]::Matches($Text, $PatExpr)
            foreach ($M in $Matches) {
                $LowerVal = $M.Value.ToLowerInvariant()
                $IsPlaceholder = $false
                foreach ($Ph in $Placeholders) {
                    if ($LowerVal.Contains($Ph)) {
                        $IsPlaceholder = $true
                        break
                    }
                }
                if (-not $IsPlaceholder) {
                    throw "DESENSITIZATION_VIOLATION: $RelUnix ($PatName)"
                }
            }
        }
    }
}

function Assert-PortableLicenseNotices([string]$NoticeRoot) {
    $NoticesPath = Join-Path $NoticeRoot 'docs\third-party-notices.md'
    if (-not (Test-Path -LiteralPath $NoticesPath -PathType Leaf)) {
        throw "LICENSE_NOTICE_MISSING: missing docs/third-party-notices.md in $NoticeRoot"
    }
    $NoticesText = [System.IO.File]::ReadAllText($NoticesPath, [System.Text.Encoding]::UTF8)
    if ($NoticesText -notmatch 'SIL Open Font License 1\.1') {
        throw 'LICENSE_NOTICE_MISSING: docs/third-party-notices.md must document SIL Open Font License 1.1 for Noto Sans CJK SC'
    }
    if ($NoticesText -notmatch 'GPL-2\.0' -or $NoticesText -notmatch 'https://') {
        throw 'LICENSE_NOTICE_MISSING: docs/third-party-notices.md must document Poppler GPL-2.0 notice and upstream source URL'
    }
    if ($NoticesText -notmatch 'Chromium') {
        throw 'LICENSE_NOTICE_MISSING: docs/third-party-notices.md must document Chromium license notice'
    }

    $FontsDir = Join-Path $NoticeRoot 'work\environment\fonts'
    if (-not (Test-Path -LiteralPath $FontsDir -PathType Container)) {
        throw 'LICENSE_NOTICE_MISSING: missing work/environment/fonts directory'
    }
    $FontLicenseExists = (Test-Path -LiteralPath (Join-Path $FontsDir 'LICENSE') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $FontsDir 'LICENSE.txt') -PathType Leaf)
    if (-not $FontLicenseExists) {
        throw 'LICENSE_NOTICE_MISSING: missing Noto Sans CJK SC LICENSE or LICENSE.txt in work/environment/fonts'
    }

    $PopplerDir = Join-Path $NoticeRoot 'work\environment\poppler'
    if (-not (Test-Path -LiteralPath $PopplerDir -PathType Container)) {
        throw 'LICENSE_NOTICE_MISSING: missing work/environment/poppler directory'
    }
    $PopplerLicenses = Get-ChildItem -LiteralPath $PopplerDir -Recurse -File -ErrorAction SilentlyContinue | Where-Object {
        $_.Name -like 'COPYING*' -or $_.Name -like 'LICENSE*'
    }
    if (-not $PopplerLicenses -or $PopplerLicenses.Count -eq 0) {
        throw 'LICENSE_NOTICE_MISSING: missing Poppler COPYING/LICENSE notice files in work/environment/poppler'
    }

    $BrowsersDir = Join-Path $NoticeRoot 'work\environment\browsers'
    if (-not (Test-Path -LiteralPath $BrowsersDir -PathType Container)) {
        throw 'LICENSE_NOTICE_MISSING: missing work/environment/browsers directory'
    }
}

function Assert-LightweightPortableNotices([string]$NoticeRoot) {
    $NoticesPath = Join-Path $NoticeRoot 'docs\third-party-notices.md'
    if (-not (Test-Path -LiteralPath $NoticesPath -PathType Leaf)) {
        throw "LIGHTWEIGHT_LICENSE_NOTICE_MISSING: missing docs/third-party-notices.md in $NoticeRoot"
    }
    $NoticesText = [System.IO.File]::ReadAllText($NoticesPath, [System.Text.Encoding]::UTF8)
    $RequiredPatterns = @(
        @{ Label = 'python-build-standalone'; Regex = 'python-build-standalone' },
        @{ Label = 'CPython'; Regex = 'CPython' },
        @{ Label = 'pypdfium2'; Regex = 'pypdfium2' },
        @{ Label = 'PDFium'; Regex = 'PDFium' },
        @{ Label = 'Playwright'; Regex = 'Playwright' },
        @{ Label = 'Node.js'; Regex = 'Node\.js' },
        @{ Label = 'pdfminer.six'; Regex = 'pdfminer\.six' }
    )
    foreach ($Check in $RequiredPatterns) {
        if ($NoticesText -notmatch $Check.Regex) {
            throw "LIGHTWEIGHT_LICENSE_NOTICE_MISSING: docs/third-party-notices.md 缺少轻量免装绿包必需声明标记：$($Check.Label)"
        }
    }
}

function Resolve-ManagedStandalonePython([string]$BaseRoot) {
    $ManifestPath = Join-Path $BaseRoot 'config\environment-manifest.json'
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
        throw "LIGHTWEIGHT_PORTABLE_RUNTIME_MISSING: 缺少环境清单 $ManifestPath"
    }
    $Manifest = ([System.IO.File]::ReadAllText($ManifestPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json)
    if ($null -eq $Manifest.python -or [string]::IsNullOrWhiteSpace([string]$Manifest.python.base_path)) {
        throw 'LIGHTWEIGHT_PORTABLE_RUNTIME_MISSING: config/environment-manifest.json 缺少 python.base_path 配置'
    }
    $PyExeRel = ([string]$Manifest.python.base_path).Replace('/', '\')
    $PyExeFull = Resolve-TargetPath $PyExeRel $BaseRoot
    $PyBaseDir = Split-Path -Parent $PyExeFull
    if (-not (Test-Path -LiteralPath $PyBaseDir -PathType Container)) {
        throw "LIGHTWEIGHT_PORTABLE_RUNTIME_MISSING: 受管 python-build-standalone 目录不存在：$PyBaseDir"
    }
    foreach ($ReqFile in @('python.exe', 'python313.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt')) {
        $Full = Join-Path $PyBaseDir $ReqFile
        if (-not (Test-Path -LiteralPath $Full -PathType Leaf)) {
            throw "LIGHTWEIGHT_PORTABLE_RUNTIME_MISSING: 缺少必要 Python 运行时文件：$Full"
        }
    }
    foreach ($ReqDir in @('DLLs', 'Lib')) {
        $FullDir = Join-Path $PyBaseDir $ReqDir
        if (-not (Test-Path -LiteralPath $FullDir -PathType Container)) {
            throw "LIGHTWEIGHT_PORTABLE_RUNTIME_MISSING: 缺少必要 Python 运行时目录：$FullDir"
        }
    }
    $UvRel = if ($null -ne $Manifest.uv -and -not [string]::IsNullOrWhiteSpace([string]$Manifest.uv.path)) {
        ([string]$Manifest.uv.path).Replace('/', '\')
    } else {
        'work\environment\uv\uv.exe'
    }
    $UvExeFull = Resolve-TargetPath $UvRel $BaseRoot
    if (-not (Test-Path -LiteralPath $UvExeFull -PathType Leaf)) {
        throw "LIGHTWEIGHT_PORTABLE_UV_MISSING: 缺少项目受管 uv 可执行文件：$UvExeFull"
    }
    return @{
        PythonBaseDir = $PyBaseDir
        UvExe = $UvExeFull
    }
}

function Copy-TrimmedStandalonePython([string]$SourcePyDir, [string]$DestPyDir) {
    Ensure-Directory $DestPyDir
    Ensure-Directory (Join-Path $DestPyDir 'Lib\site-packages')

    $ExcludedTopDirs = @('tcl', 'tcl8.6', 'tk8.6', 'include', 'libs', 'scripts', 'tools', 'doc', '__pycache__')
    $ExcludedTopFiles = @('pythonw.exe', 'pyvenv.cfg', 'build')
    $ExcludedLibSubDirs = @('ensurepip', 'tkinter', 'idlelib', 'turtledemo', 'test', 'venv', 'site-packages')
    $ExcludedDllFiles = @('tcl86t.dll', 'tk86t.dll', '_tkinter.pyd', '_ctypes_test.pyd')

    $Items = Get-ChildItem -LiteralPath $SourcePyDir -Recurse -Force
    foreach ($Item in $Items) {
        $Rel = Get-RelativeSubPath $SourcePyDir $Item.FullName
        if ($null -eq $Rel -or $Rel -eq '.') { continue }
        $RelUnix = $Rel.Replace('\', '/')
        $Segments = $RelUnix -split '/'
        $TopLower = $Segments[0].ToLowerInvariant()
        $LeafLower = $Segments[$Segments.Length - 1].ToLowerInvariant()

        if ($Segments.Length -eq 1 -and (-not $Item.PSIsContainer)) {
            if ($ExcludedTopFiles -contains $LeafLower) { continue }
        }
        if ($ExcludedTopDirs -contains $TopLower) { continue }

        $SkipSeg = $false
        foreach ($Seg in $Segments) {
            if ($Seg.ToLowerInvariant() -eq '__pycache__') {
                $SkipSeg = $true
                break
            }
        }
        if ($SkipSeg) { continue }

        if ($TopLower -eq 'lib' -and $Segments.Length -ge 2) {
            $LibChildLower = $Segments[1].ToLowerInvariant()
            if ($ExcludedLibSubDirs -contains $LibChildLower) { continue }
        }
        if ($TopLower -eq 'dlls' -and (-not $Item.PSIsContainer)) {
            if ($ExcludedDllFiles -contains $LeafLower -or $LeafLower -like '_test*.pyd') { continue }
        }
        if (-not $Item.PSIsContainer) {
            $Ext = [System.IO.Path]::GetExtension($Item.Name).ToLowerInvariant()
            if ($Ext -in @('.pyc', '.pyo', '.pdb', '.ttf', '.ttc', '.otf')) { continue }
        }

        $Target = Join-Path $DestPyDir $Rel
        if ($Item.PSIsContainer) {
            Ensure-Directory $Target
        } else {
            Ensure-Directory (Split-Path -Parent $Target)
            Copy-Item -LiteralPath $Item.FullName -Destination $Target -Force
        }
    }
}

function Get-LocalUvCacheCandidates([string]$BaseRoot) {
    $Seen = @{}
    $List = New-Object System.Collections.Generic.List[string]
    $AddCache = {
        param([string]$Candidate)
        if ([string]::IsNullOrWhiteSpace($Candidate)) { return }
        if (-not (Test-Path -LiteralPath $Candidate -PathType Container)) { return }
        $Full = [System.IO.Path]::GetFullPath($Candidate)
        $Key = $Full.ToLowerInvariant()
        if (-not $Seen.ContainsKey($Key)) {
            $Seen[$Key] = $true
            $List.Add($Full)
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($env:UV_CACHE_DIR)) {
        & $AddCache $env:UV_CACHE_DIR
    }
    & $AddCache (Join-Path $BaseRoot 'work\cache\uv')

    $WorkDir = Join-Path $BaseRoot 'work'
    if (Test-Path -LiteralPath $WorkDir -PathType Container) {
        $TopDirs = Get-ChildItem -LiteralPath $WorkDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name
        foreach ($Top in $TopDirs) {
            $DirectCache = Join-Path $Top.FullName 'uv-cache'
            if (Test-Path -LiteralPath (Join-Path $DirectCache 'wheels-v6') -PathType Container) {
                & $AddCache $DirectCache
            }
            $NestedCache = Join-Path $Top.FullName 'runtime\uv-cache'
            if (Test-Path -LiteralPath (Join-Path $NestedCache 'wheels-v6') -PathType Container) {
                & $AddCache $NestedCache
            }
        }
    }
    if ($env:JOB_WORKBENCH_OFFLINE_ONLY -ne '1') {
        $List.Add('')
    }
    return $List.ToArray()
}

function Invoke-UvCaptured([string]$UvExe, [string[]]$UvArgs) {
    $PrevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $Output = @(& $UvExe @UvArgs 2>&1 | ForEach-Object { $_.ToString() })
        $Code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $PrevEap
    }
    return @{
        ExitCode = $Code
        Output = ($Output -join ' ')
    }
}

function Install-LightweightProductionDeps([string]$UvExe, [string]$BaseRoot, [string]$TargetPythonExe, [string]$TargetSitePackages, [string]$TempDir) {
    $PyProjectFile = Join-Path $BaseRoot 'pyproject.toml'
    $UvLockFile = Join-Path $BaseRoot 'uv.lock'
    if (-not (Test-Path -LiteralPath $PyProjectFile -PathType Leaf) -or (-not (Test-Path -LiteralPath $UvLockFile -PathType Leaf))) {
        throw "LIGHTWEIGHT_PORTABLE_DEPS_INSTALL_FAILED: 缺少 pyproject.toml 或 uv.lock：$BaseRoot"
    }
    Ensure-Directory $TempDir
    Ensure-Directory $TargetSitePackages
    $ReqFile = Join-Path $TempDir 'requirements-prod.txt'

    $PrevNoBytecode = $env:PYTHONDONTWRITEBYTECODE
    $env:PYTHONDONTWRITEBYTECODE = '1'
    Push-Location $BaseRoot
    try {
        $ExportRes = Invoke-UvCaptured $UvExe @('export', '--frozen', '--no-dev', '--no-hashes', '--no-emit-project', '--no-header', '--no-annotate', '-o', $ReqFile)
        if ($ExportRes.ExitCode -ne 0 -or (-not (Test-Path -LiteralPath $ReqFile -PathType Leaf))) {
            throw "LIGHTWEIGHT_PORTABLE_DEPS_INSTALL_FAILED: uv export 失败（exit=$($ExportRes.ExitCode)）：$($ExportRes.Output)"
        }
        $ReqLines = @(Get-Content -LiteralPath $ReqFile -Encoding UTF8 | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        if ($ReqLines.Count -eq 0) {
            throw 'LIGHTWEIGHT_PORTABLE_DEPS_INSTALL_FAILED: uv export 导出的生产依赖列表为空'
        }

        $CacheCandidates = Get-LocalUvCacheCandidates $BaseRoot
        $AllInstalled = $false
        foreach ($CacheDir in $CacheCandidates) {
            $UvArgs = @('pip', 'install', '--quiet', '--target', $TargetSitePackages, '--python', $TargetPythonExe, '--no-deps', '--offline', '--link-mode', 'copy', '-r', $ReqFile)
            if (-not [string]::IsNullOrWhiteSpace($CacheDir)) {
                $UvArgs += @('--cache-dir', $CacheDir)
            }
            $BatchRes = Invoke-UvCaptured $UvExe $UvArgs
            if ($BatchRes.ExitCode -eq 0) {
                $AllInstalled = $true
                break
            }
        }

        if (-not $AllInstalled) {
            $MissingLines = New-Object System.Collections.Generic.List[string]
            $OneReqFile = Join-Path $TempDir 'requirement-one.txt'
            foreach ($ReqLine in $ReqLines) {
                Write-Utf8NoBom $OneReqFile ($ReqLine + "`n")
                $LineInstalled = $false
                foreach ($CacheDir in $CacheCandidates) {
                    $UvArgs = @('pip', 'install', '--quiet', '--target', $TargetSitePackages, '--python', $TargetPythonExe, '--no-deps', '--offline', '--link-mode', 'copy', '-r', $OneReqFile)
                    if (-not [string]::IsNullOrWhiteSpace($CacheDir)) {
                        $UvArgs += @('--cache-dir', $CacheDir)
                    }
                    $OneRes = Invoke-UvCaptured $UvExe $UvArgs
                    if ($OneRes.ExitCode -eq 0) {
                        $LineInstalled = $true
                        break
                    }
                }
                if (-not $LineInstalled) {
                    $MissingLines.Add($ReqLine)
                }
            }

            if ($MissingLines.Count -gt 0) {
                if ($env:JOB_WORKBENCH_OFFLINE_ONLY -eq '1') {
                    throw "LIGHTWEIGHT_PORTABLE_DEPS_INSTALL_FAILED: 离线缓存缺少以下锁定依赖：$($MissingLines -join '; ')"
                }
                $MissingReqFile = Join-Path $TempDir 'requirements-missing.txt'
                Write-Utf8NoBom $MissingReqFile (($MissingLines.ToArray() -join "`n") + "`n")
                $ProjCacheDir = Join-Path $BaseRoot 'work\cache\uv'
                $FallbackArgs = @('pip', 'install', '--quiet', '--target', $TargetSitePackages, '--python', $TargetPythonExe, '--no-deps', '--link-mode', 'copy', '-r', $MissingReqFile)
                if (Test-Path -LiteralPath $ProjCacheDir -PathType Container) {
                    $FallbackArgs += @('--cache-dir', $ProjCacheDir)
                }
                $FallbackRes = Invoke-UvCaptured $UvExe $FallbackArgs
                if ($FallbackRes.ExitCode -ne 0) {
                    throw "LIGHTWEIGHT_PORTABLE_DEPS_INSTALL_FAILED: 安装锁定生产依赖失败（exit=$($FallbackRes.ExitCode)）：$($FallbackRes.Output)"
                }
            }
        }
    } finally {
        Pop-Location
        if ($null -eq $PrevNoBytecode) {
            Remove-Item Env:PYTHONDONTWRITEBYTECODE -ErrorAction SilentlyContinue
        } else {
            $env:PYTHONDONTWRITEBYTECODE = $PrevNoBytecode
        }
    }
}

function Clean-LightweightPortableRuntime([string]$RuntimePyDir) {
    $RemoveDirs = @(
        (Join-Path $RuntimePyDir 'Scripts'),
        (Join-Path $RuntimePyDir 'Lib\site-packages\bin'),
        (Join-Path $RuntimePyDir 'Lib\site-packages\playwright\driver\package\lib\tools\skills')
    )
    foreach ($DirPath in $RemoveDirs) {
        if (Test-Path -LiteralPath $DirPath) {
            Remove-Item -LiteralPath $DirPath -Recurse -Force
        }
    }

    $PyCacheDirs = @(Get-ChildItem -LiteralPath $RuntimePyDir -Recurse -Directory -Force -ErrorAction SilentlyContinue | Where-Object {
        $_.Name.Equals('__pycache__', [System.StringComparison]::OrdinalIgnoreCase)
    })
    foreach ($CacheDir in $PyCacheDirs) {
        if (Test-Path -LiteralPath $CacheDir.FullName) {
            Remove-Item -LiteralPath $CacheDir.FullName -Recurse -Force
        }
    }

    $AllowedExes = @(
        'python.exe',
        'lib/site-packages/playwright/driver/node.exe'
    )
    $AllFiles = @(Get-ChildItem -LiteralPath $RuntimePyDir -Recurse -File -Force -ErrorAction SilentlyContinue)
    foreach ($File in $AllFiles) {
        $Rel = Get-RelativeSubPath $RuntimePyDir $File.FullName
        if ($null -eq $Rel -or $Rel -eq '.') { continue }
        $RelLower = $Rel.Replace('\', '/').ToLowerInvariant()
        $NameLower = $File.Name.ToLowerInvariant()
        $Ext = [System.IO.Path]::GetExtension($File.Name).ToLowerInvariant()

        if ($Ext -in @('.pyc', '.pyo', '.pdb', '.ttf', '.ttc', '.otf')) {
            Remove-Item -LiteralPath $File.FullName -Force
            continue
        }
        if ($NameLower -in @('direct_url.json', 'pyvenv.cfg')) {
            Remove-Item -LiteralPath $File.FullName -Force
            continue
        }
        if ($Ext -eq '.exe' -and (-not ($AllowedExes -contains $RelLower))) {
            Remove-Item -LiteralPath $File.FullName -Force
            continue
        }
    }
}

function Assert-LightweightPortableStaging([string]$StagingRoot, [string]$RuntimeRelUnix, $Rules) {
    $NormRuntime = $RuntimeRelUnix.Replace('\', '/').Trim('/')
    if ([string]::IsNullOrWhiteSpace($NormRuntime)) {
        $NormRuntime = 'runtime/py'
    }
    $MaxRelPathLen = 160

    $RequiredFiles = @(
        'LICENSE',
        'README.md',
        '启动工作台.bat',
        'config/environment-manifest.json',
        'scripts/launch_workbench.ps1',
        'scripts/set_private_acl.ps1',
        'frontend/dist/index.html',
        "$NormRuntime/python.exe",
        "$NormRuntime/python313.dll",
        "$NormRuntime/vcruntime140.dll",
        "$NormRuntime/vcruntime140_1.dll",
        "$NormRuntime/LICENSE.txt",
        "$NormRuntime/Lib/site-packages/playwright/driver/node.exe",
        "$NormRuntime/Lib/site-packages/playwright/driver/LICENSE"
    )
    foreach ($ReqRel in $RequiredFiles) {
        $ReqFull = Join-Path $StagingRoot ($ReqRel.Replace('/', '\'))
        if (-not (Test-Path -LiteralPath $ReqFull -PathType Leaf)) {
            throw "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED: 缺少必需文件：$ReqRel"
        }
    }

    $SitePackagesDir = Join-Path $StagingRoot (($NormRuntime + '/Lib/site-packages').Replace('/', '\'))
    $PypdfiumDistInfos = @(Get-ChildItem -LiteralPath $SitePackagesDir -Directory -Filter 'pypdfium2-*.dist-info' -ErrorAction SilentlyContinue)
    $PypdfiumLicenses = @()
    foreach ($DistInfo in $PypdfiumDistInfos) {
        $LicDir = Join-Path $DistInfo.FullName 'licenses'
        if (Test-Path -LiteralPath $LicDir -PathType Container) {
            $PypdfiumLicenses += @(Get-ChildItem -LiteralPath $LicDir -Recurse -File -ErrorAction SilentlyContinue)
        }
    }
    if ($PypdfiumLicenses.Count -eq 0) {
        throw 'LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED: 缺少 pypdfium2*.dist-info/licenses/ 许可证文件'
    }

    $AllowedExeRelPaths = @(
        "$NormRuntime/python.exe".ToLowerInvariant(),
        "$NormRuntime/lib/site-packages/playwright/driver/node.exe".ToLowerInvariant()
    )
    $ForbiddenDevPrefixes = @(
        'pytest', 'httpx', 'httpcore', 'pypdf', 'pluggy', 'iniconfig',
        'packaging', 'pygments', 'colorama', 'certifi', 'pip', 'setuptools', 'wheel'
    )
    $AllowedLightweightScripts = @(
        'scripts/launch_workbench.ps1',
        'scripts/set_private_acl.ps1'
    )
    $AllowedLightweightConfigs = @(
        'config/environment-manifest.json'
    )
    $ForbiddenLightweightRootFiles = @(
        'pyproject.toml',
        'uv.lock',
        '.gitignore',
        '.gitattributes'
    )
    $SitePackagesPrefixLower = ($NormRuntime + '/lib/site-packages/').ToLowerInvariant()
    $RuntimePrefixLower = ($NormRuntime + '/').ToLowerInvariant()

    $AllFiles = @(Get-ChildItem -LiteralPath $StagingRoot -Recurse -File -Force)
    foreach ($File in $AllFiles) {
        $Rel = Get-RelativeSubPath $StagingRoot $File.FullName
        if ($null -eq $Rel -or $Rel -eq '.') { continue }
        $RelUnix = $Rel.Replace('\', '/')
        $RelLower = $RelUnix.ToLowerInvariant()
        $LeafLower = $File.Name.ToLowerInvariant()
        $Ext = [System.IO.Path]::GetExtension($File.Name).ToLowerInvariant()

        if ($RelUnix.Length -ge $MaxRelPathLen) {
            throw "LIGHTWEIGHT_PORTABLE_PATH_TOO_LONG: $RelUnix (len=$($RelUnix.Length), limit<$MaxRelPathLen)"
        }
        if ($RelLower.StartsWith('tests/')) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的测试目录文件：$RelUnix"
        }
        if ($RelLower.StartsWith('frontend/') -and (-not $RelLower.StartsWith('frontend/dist/'))) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的前端源码或构建配置文件：$RelUnix"
        }
        if ($RelLower.StartsWith('scripts/') -and (-not ($AllowedLightweightScripts -contains $RelLower))) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到非运行态脚本文件：$RelUnix"
        }
        if ($RelLower.StartsWith('config/') -and (-not ($AllowedLightweightConfigs -contains $RelLower))) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到非运行态配置文件：$RelUnix"
        }
        if ($ForbiddenLightweightRootFiles -contains $RelLower) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的根目录工程文件：$RelUnix"
        }
        if ($RelLower -match '(^|/)poppler(/|$)' -or $LeafLower -in @('pdftoppm.exe', 'pdftotext.exe', 'pdfinfo.exe')) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的 Poppler 产物：$RelUnix"
        }
        if ($RelLower -match '(^|/)(ms-playwright|chrome-headless-shell|chromium-[^/]+)(/|$)' -or $RelLower.StartsWith('work/environment/')) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的内置浏览器或 work/environment 产物：$RelUnix"
        }
        if ($Ext -in @('.ttf', '.ttc', '.otf')) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的字体文件：$RelUnix"
        }
        if (('/' + $RelLower) -like '*/__pycache__/*' -or $Ext -in @('.pyc', '.pyo', '.pdb') -or $LeafLower -in @('direct_url.json', 'pyvenv.cfg')) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的字节码或构建残留：$RelUnix"
        }
        if ($RelLower.StartsWith($RuntimePrefixLower + 'scripts/') -or $RelLower.StartsWith($SitePackagesPrefixLower + 'bin/')) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到禁用的 Scripts/bin 残留：$RelUnix"
        }
        if ($Ext -eq '.exe' -and (-not ($AllowedExeRelPaths -contains $RelLower))) {
            throw "LIGHTWEIGHT_PORTABLE_FORBIDDEN_FILE: 检测到非白名单可执行文件：$RelUnix"
        }
        if ($RelLower.StartsWith($SitePackagesPrefixLower)) {
            $SpRel = $RelLower.Substring($SitePackagesPrefixLower.Length)
            $TopEntry = ($SpRel -split '/')[0]
            foreach ($DevName in $ForbiddenDevPrefixes) {
                if ($TopEntry -eq $DevName -or $TopEntry.StartsWith($DevName + '-') -or $TopEntry.StartsWith($DevName + '.')) {
                    throw "LIGHTWEIGHT_PORTABLE_DEV_DEP_LEAK: 检测到禁用的开发依赖或包管理器：$RelUnix"
                }
            }
        }
    }

    Assert-DesensitizedTree $StagingRoot $Rules
}

function Write-NormalizedZip([string]$SourceRootDir, [string]$ZipPath) {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $FileStream = [System.IO.File]::Open($ZipPath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
    try {
        $Archive = New-Object System.IO.Compression.ZipArchive($FileStream, [System.IO.Compression.ZipArchiveMode]::Create, $false, [System.Text.Encoding]::UTF8)
        try {
            $StagedFiles = Get-ChildItem -LiteralPath $SourceRootDir -Recurse -File -Force | Sort-Object {
                (Get-RelativeSubPath $SourceRootDir $_.FullName).Replace('\', '/')
            }
            foreach ($StagedFile in $StagedFiles) {
                $Rel = Get-RelativeSubPath $SourceRootDir $StagedFile.FullName
                if ($null -eq $Rel -or $Rel -eq '.') { continue }
                $EntryName = $Rel.Replace('\', '/')
                [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                    $Archive,
                    $StagedFile.FullName,
                    $EntryName,
                    [System.IO.Compression.CompressionLevel]::Optimal
                )
            }
        } finally {
            $Archive.Dispose()
        }
    } finally {
        $FileStream.Dispose()
    }
}

function Set-ZipUnixPermissions([string]$ZipPath, [string[]]$ExecutableGlobs) {
    $Stream = [System.IO.File]::Open($ZipPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
    try {
        $FileLen = $Stream.Length
        if ($FileLen -lt 22) {
            throw "ZIP_UNIX_ATTR_FAILED: ZIP 文件过小，无法定位 EOCD（len=$FileLen）"
        }
        $TailLen = [int][Math]::Min($FileLen, [int64]65557)
        $TailBuf = New-Object byte[] $TailLen
        $TailStart = $FileLen - $TailLen
        $null = $Stream.Seek($TailStart, [System.IO.SeekOrigin]::Begin)
        $ReadTail = 0
        while ($ReadTail -lt $TailLen) {
            $Chunk = $Stream.Read($TailBuf, $ReadTail, $TailLen - $ReadTail)
            if ($Chunk -le 0) { break }
            $ReadTail += $Chunk
        }
        if ($ReadTail -ne $TailLen) {
            throw 'ZIP_UNIX_ATTR_FAILED: 读取 ZIP 尾部字节不完整'
        }

        $EocdRel = -1
        for ($i = $TailLen - 22; $i -ge 0; $i--) {
            if ($TailBuf[$i] -eq 0x50 -and $TailBuf[$i + 1] -eq 0x4B -and $TailBuf[$i + 2] -eq 0x05 -and $TailBuf[$i + 3] -eq 0x06) {
                $CommentLen = [System.BitConverter]::ToUInt16($TailBuf, $i + 20)
                if (($i + 22 + $CommentLen) -eq $TailLen) {
                    $EocdRel = $i
                    break
                }
            }
        }
        if ($EocdRel -lt 0) {
            throw 'ZIP_UNIX_ATTR_FAILED: 未找到合法的 ZIP End of Central Directory 记录'
        }

        $EntryCount = [System.BitConverter]::ToUInt16($TailBuf, $EocdRel + 10)
        $CdSize = [System.BitConverter]::ToUInt32($TailBuf, $EocdRel + 12)
        $CdOffset = [System.BitConverter]::ToUInt32($TailBuf, $EocdRel + 16)
        if ($EntryCount -eq 0xFFFF -or $CdSize -eq 0xFFFFFFFF -or $CdOffset -eq 0xFFFFFFFF) {
            throw 'ZIP_UNIX_ATTR_FAILED: 暂不支持 ZIP64 Central Directory 权限修补'
        }
        if (([int64]$CdOffset + [int64]$CdSize) -gt $FileLen) {
            throw 'ZIP_UNIX_ATTR_FAILED: Central Directory 范围越界'
        }

        $CdBuf = New-Object byte[] ([int]$CdSize)
        $null = $Stream.Seek([int64]$CdOffset, [System.IO.SeekOrigin]::Begin)
        $ReadCd = 0
        while ($ReadCd -lt $CdBuf.Length) {
            $Chunk = $Stream.Read($CdBuf, $ReadCd, $CdBuf.Length - $ReadCd)
            if ($Chunk -le 0) { break }
            $ReadCd += $Chunk
        }
        if ($ReadCd -ne $CdBuf.Length) {
            throw 'ZIP_UNIX_ATTR_FAILED: 读取 Central Directory 字节不完整'
        }

        $Pos = 0
        for ($Idx = 0; $Idx -lt $EntryCount; $Idx++) {
            if (($Pos + 46) -gt $CdBuf.Length) {
                throw "ZIP_UNIX_ATTR_FAILED: Central Directory 条目 $Idx 头部截断"
            }
            if ($CdBuf[$Pos] -ne 0x50 -or $CdBuf[$Pos + 1] -ne 0x4B -or $CdBuf[$Pos + 2] -ne 0x01 -or $CdBuf[$Pos + 3] -ne 0x02) {
                throw "ZIP_UNIX_ATTR_FAILED: Central Directory 条目 $Idx 签名无效"
            }
            $NameLen = [int][System.BitConverter]::ToUInt16($CdBuf, $Pos + 28)
            $ExtraLen = [int][System.BitConverter]::ToUInt16($CdBuf, $Pos + 30)
            $CommentLen = [int][System.BitConverter]::ToUInt16($CdBuf, $Pos + 32)
            $NextPos = $Pos + 46 + $NameLen + $ExtraLen + $CommentLen
            if ($NextPos -gt $CdBuf.Length) {
                throw "ZIP_UNIX_ATTR_FAILED: Central Directory 条目 $Idx 长度越界"
            }

            $EntryName = [System.Text.Encoding]::UTF8.GetString($CdBuf, $Pos + 46, $NameLen)
            # version_made_by high byte (create_system) = 3 (Unix)
            $CdBuf[$Pos + 5] = [byte]3
            # external_file_attributes: 0o100755 << 16 (0x81ED0000) or 0o100644 << 16 (0x81A40000)
            if (Test-MatchesAnyGlob $EntryName $ExecutableGlobs) {
                $CdBuf[$Pos + 38] = [byte]0x00
                $CdBuf[$Pos + 39] = [byte]0x00
                $CdBuf[$Pos + 40] = [byte]0xED
                $CdBuf[$Pos + 41] = [byte]0x81
            } else {
                $CdBuf[$Pos + 38] = [byte]0x00
                $CdBuf[$Pos + 39] = [byte]0x00
                $CdBuf[$Pos + 40] = [byte]0xA4
                $CdBuf[$Pos + 41] = [byte]0x81
            }
            $Pos = $NextPos
        }
        if ($Pos -ne $CdBuf.Length) {
            throw "ZIP_UNIX_ATTR_FAILED: Central Directory 尾偏移不匹配（actual=$Pos expected=$($CdBuf.Length)）"
        }

        $null = $Stream.Seek([int64]$CdOffset, [System.IO.SeekOrigin]::Begin)
        $Stream.Write($CdBuf, 0, $CdBuf.Length)
        $Stream.Flush()
    } finally {
        $Stream.Dispose()
    }
}

if ($IncludeLightweightPortable -and $IncludePortableRuntime) {
    throw 'PORTABLE_MODE_CONFLICT: -IncludeLightweightPortable 与 -IncludePortableRuntime 互斥，不能同时指定。'
}
if ($TargetPlatform -eq 'macos' -and $IncludePortableRuntime) {
    throw 'PORTABLE_RUNTIME_UNSUPPORTED_PLATFORM: macOS Release 包不支持 -IncludePortableRuntime（离线便携环境仅支持 Windows）。'
}
if ($TargetPlatform -eq 'macos' -and $IncludeLightweightPortable) {
    throw 'LIGHTWEIGHT_PORTABLE_UNSUPPORTED_PLATFORM: macOS Release 包不支持 -IncludeLightweightPortable（轻量免装绿包仅支持 Windows）。'
}

$ResolvedSourceRoot = if ([string]::IsNullOrWhiteSpace($SourceRoot)) { $ProjectRoot } else { Resolve-TargetPath $SourceRoot $ProjectRoot }
$ResolvedRulesPath = if ([string]::IsNullOrWhiteSpace($RulesPath)) { Join-Path $ResolvedSourceRoot 'config\public_export_rules.json' } else { Resolve-TargetPath $RulesPath $ProjectRoot }
$Rules = Load-ExportRules $ResolvedRulesPath

$PlatformProfile = $null
if ($null -ne $Rules.release_zip.platform_profiles) {
    $PlatformProfile = $Rules.release_zip.platform_profiles.$TargetPlatform
}
if ($null -eq $PlatformProfile) {
    throw "PLATFORM_PROFILE_MISSING: config/public_export_rules.json 缺少 release_zip.platform_profiles.$TargetPlatform 配置"
}

$LightweightRuntimeRelUnix = 'runtime/py'
if ($null -ne $PlatformProfile.lightweight_portable_python_rel_dir -and (-not [string]::IsNullOrWhiteSpace([string]$PlatformProfile.lightweight_portable_python_rel_dir))) {
    $LightweightRuntimeRelUnix = ([string]$PlatformProfile.lightweight_portable_python_rel_dir).Replace('\', '/').Trim('/')
}

if (-not [string]::IsNullOrWhiteSpace($AuditLightweightStagingDir)) {
    $AuditDirFull = Resolve-TargetPath $AuditLightweightStagingDir $ProjectRoot
    if (-not (Test-Path -LiteralPath $AuditDirFull -PathType Container)) {
        throw "LIGHTWEIGHT_PORTABLE_MISSING_REQUIRED: 审计目录不存在：$AuditDirFull"
    }
    Assert-LightweightPortableStaging $AuditDirFull $LightweightRuntimeRelUnix $Rules
    Write-Output "lightweight-audit-ok dir=$AuditDirFull"
    exit 0
}

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    if ($IncludeLightweightPortable) {
        $LightweightZipName = [string]$PlatformProfile.lightweight_portable_zip_name
        if ([string]::IsNullOrWhiteSpace($LightweightZipName)) {
            $LightweightZipName = 'job-workbench-win64-portable.zip'
        }
        $ResolvedOutput = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot (Join-Path 'outputs\releases' $LightweightZipName)))
    } else {
        $DefaultZipName = [string]$PlatformProfile.default_zip_name
        if ([string]::IsNullOrWhiteSpace($DefaultZipName)) {
            $DefaultZipName = if ($TargetPlatform -eq 'macos') { 'job-workbench-macos-release.zip' } else { 'job-workbench-win64-release.zip' }
        }
        $ResolvedOutput = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot (Join-Path 'work\release' $DefaultZipName)))
    }
} else {
    $ResolvedOutput = Resolve-TargetPath $OutputPath $ProjectRoot
}

if ($IncludePortableRuntime) {
    $NoticeRoot = if ([string]::IsNullOrWhiteSpace($LicenseAuditRoot)) { $ResolvedSourceRoot } else { Resolve-TargetPath $LicenseAuditRoot $ProjectRoot }
    Assert-PortableLicenseNotices $NoticeRoot
}
if ($IncludeLightweightPortable) {
    $NoticeRoot = if ([string]::IsNullOrWhiteSpace($LicenseAuditRoot)) { $ResolvedSourceRoot } else { Resolve-TargetPath $LicenseAuditRoot $ProjectRoot }
    Assert-LightweightPortableNotices $NoticeRoot
    $ManagedPortable = Resolve-ManagedStandalonePython $ResolvedSourceRoot
}

$ReleaseTempParent = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\release'))
Ensure-Directory $ReleaseTempParent
$StagingRoot = Join-Path $ReleaseTempParent ('staging-' + [guid]::NewGuid().ToString('N').Substring(0, 12))
$AuxTempDir = Join-Path $ReleaseTempParent ('aux-' + [guid]::NewGuid().ToString('N').Substring(0, 12))
$TempZipPath = ''

try {
    Ensure-Directory $StagingRoot

    if ($IncludeLightweightPortable) {
        Copy-FileItem 'LICENSE' $ResolvedSourceRoot $StagingRoot $Rules $PlatformProfile
        foreach ($PlatformRootFile in @($PlatformProfile.root_files)) {
            Copy-FileItem ([string]$PlatformRootFile) $ResolvedSourceRoot $StagingRoot $Rules $PlatformProfile
        }

        $ReadmeSrc = Join-Path $ResolvedSourceRoot 'README.md'
        if (Test-Path -LiteralPath $ReadmeSrc -PathType Leaf) {
            $RawReadme = [System.IO.File]::ReadAllText($ReadmeSrc, [System.Text.Encoding]::UTF8)
            $Sanitized = Sanitize-ReadmeForRelease $RawReadme $Rules
            Write-Utf8NoBom (Join-Path $StagingRoot 'README.md') $Sanitized
        }

        foreach ($TreeRel in @('backend', 'templates', 'docs', 'frontend/dist')) {
            $TreeUnix = ([string]$TreeRel).Replace('\', '/').Trim('/')
            $TreeWin = $TreeUnix.Replace('/', '\')
            Copy-FilteredTree (Join-Path $ResolvedSourceRoot $TreeWin) (Join-Path $StagingRoot $TreeWin) $TreeUnix $Rules $PlatformProfile
        }

        foreach ($RelFile in @('config/environment-manifest.json', 'scripts/launch_workbench.ps1', 'scripts/set_private_acl.ps1')) {
            Copy-FileItem ([string]$RelFile) $ResolvedSourceRoot $StagingRoot $Rules $PlatformProfile
        }
    } else {
        foreach ($RootFile in @($Rules.release_zip.root_files)) {
            Copy-FileItem ([string]$RootFile) $ResolvedSourceRoot $StagingRoot $Rules $PlatformProfile
        }
        foreach ($PlatformRootFile in @($PlatformProfile.root_files)) {
            Copy-FileItem ([string]$PlatformRootFile) $ResolvedSourceRoot $StagingRoot $Rules $PlatformProfile
        }

        $ReadmeSrc = Join-Path $ResolvedSourceRoot 'README.md'
        if (Test-Path -LiteralPath $ReadmeSrc -PathType Leaf) {
            $RawReadme = [System.IO.File]::ReadAllText($ReadmeSrc, [System.Text.Encoding]::UTF8)
            $Sanitized = Sanitize-ReadmeForRelease $RawReadme $Rules
            Write-Utf8NoBom (Join-Path $StagingRoot 'README.md') $Sanitized
        }

        foreach ($TreeRel in @($Rules.release_zip.include_trees)) {
            $TreeUnix = ([string]$TreeRel).Replace('\', '/').Trim('/')
            $TreeWin = $TreeUnix.Replace('/', '\')
            Copy-FilteredTree (Join-Path $ResolvedSourceRoot $TreeWin) (Join-Path $StagingRoot $TreeWin) $TreeUnix $Rules $PlatformProfile
        }

        foreach ($RelFile in @($Rules.release_zip.include_files)) {
            Copy-FileItem ([string]$RelFile) $ResolvedSourceRoot $StagingRoot $Rules $PlatformProfile
        }
    }

    if ($IncludePortableRuntime) {
        foreach ($EnvSub in @('python', 'venv', 'node', 'browsers', 'poppler', 'fonts', 'uv')) {
            $EnvSrc = Join-Path $ResolvedSourceRoot ("work\environment\" + $EnvSub)
            if (Test-Path -LiteralPath $EnvSrc -PathType Container) {
                Copy-FilteredTree $EnvSrc (Join-Path $StagingRoot ("work\environment\" + $EnvSub)) ("work/environment/" + $EnvSub) $Rules $PlatformProfile
            }
        }
    }

    if ($IncludeLightweightPortable) {
        $StagingRuntimePyDir = Join-Path $StagingRoot ($LightweightRuntimeRelUnix.Replace('/', '\'))
        Copy-TrimmedStandalonePython $ManagedPortable.PythonBaseDir $StagingRuntimePyDir
        $TargetPyExe = Join-Path $StagingRuntimePyDir 'python.exe'
        $TargetSitePackages = Join-Path $StagingRuntimePyDir 'Lib\site-packages'
        Install-LightweightProductionDeps $ManagedPortable.UvExe $ResolvedSourceRoot $TargetPyExe $TargetSitePackages $AuxTempDir
        Clean-LightweightPortableRuntime $StagingRuntimePyDir
        Assert-LightweightPortableStaging $StagingRoot $LightweightRuntimeRelUnix $Rules
    } else {
        Assert-DesensitizedTree $StagingRoot $Rules
    }

    $OutputParent = Split-Path -Parent $ResolvedOutput
    Ensure-Directory $OutputParent
    $TempZipPath = "$ResolvedOutput.tmp-" + [guid]::NewGuid().ToString('N').Substring(0, 12)
    Write-NormalizedZip $StagingRoot $TempZipPath
    if ($TargetPlatform -eq 'macos') {
        $ExecGlobs = @($PlatformProfile.unix_executable_globs | ForEach-Object { [string]$_ })
        Set-ZipUnixPermissions $TempZipPath $ExecGlobs
    }
    if (Test-Path -LiteralPath $ResolvedOutput -PathType Leaf) {
        [System.IO.File]::Replace($TempZipPath, $ResolvedOutput, [NullString]::Value)
    } else {
        [System.IO.File]::Move($TempZipPath, $ResolvedOutput)
    }
    $TempZipPath = ''
    Write-Output "release-zip-ok path=$ResolvedOutput target=$TargetPlatform portable=$([bool]$IncludePortableRuntime) lightweight=$([bool]$IncludeLightweightPortable)"
} finally {
    if (-not [string]::IsNullOrWhiteSpace($TempZipPath) -and (Test-Path -LiteralPath $TempZipPath)) {
        Remove-Item -LiteralPath $TempZipPath -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $AuxTempDir) {
        Remove-Item -LiteralPath $AuxTempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $StagingRoot) {
        Remove-Item -LiteralPath $StagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
