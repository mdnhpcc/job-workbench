[CmdletBinding()]
param(
    [string]$OutputPath = '',
    [switch]$IncludePortableRuntime,
    [string]$LicenseAuditRoot = ''
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))

function Resolve-TargetPath([string]$RawPath) {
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

function Test-ExcludedRelativePath([string]$RelUnix) {
    $Norm = $RelUnix.TrimStart('/').Replace('\', '/')
    if (-not $Norm) { return $false }
    $Segments = $Norm -split '/'
    foreach ($Seg in $Segments) {
        if ($Seg -in @('__pycache__', '.pytest_cache', 'node_modules', '.git')) {
            return $true
        }
    }
    $Leaf = $Segments[$Segments.Length - 1]
    if ($Leaf -like '*.pyc' -or $Leaf -like '*.pyo' -or $Leaf -like '*.db' -or $Leaf -like '*.sqlite*' -or $Leaf -like '*.ttf' -or $Leaf -like '*.ttc') {
        return $true
    }
    if ($Leaf -eq 'provider-api-key.json') {
        return $true
    }
    return $false
}

function Copy-FilteredTree([string]$SourceRoot, [string]$DestRoot, [string[]]$ExcludedRelPrefixes = @(), [string[]]$ExcludedExactRel = @(), [string[]]$ExcludedWildcards = @()) {
    if (-not (Test-Path -LiteralPath $SourceRoot -PathType Container)) {
        return
    }
    Ensure-Directory $DestRoot
    $Items = Get-ChildItem -LiteralPath $SourceRoot -Recurse -Force
    foreach ($Item in $Items) {
        $Rel = Get-RelativeSubPath $SourceRoot $Item.FullName
        if ($null -eq $Rel -or $Rel -eq '.') { continue }
        $RelUnix = $Rel.Replace('\', '/')
        if (Test-ExcludedRelativePath $RelUnix) { continue }

        $Skip = $false
        foreach ($Prefix in $ExcludedRelPrefixes) {
            $P = $Prefix.TrimEnd('/').Replace('\', '/')
            if ($RelUnix -eq $P -or $RelUnix.StartsWith($P + '/', [System.StringComparison]::OrdinalIgnoreCase)) {
                $Skip = $true
                break
            }
        }
        if ($Skip) { continue }

        foreach ($Exact in $ExcludedExactRel) {
            if ($RelUnix.Equals($Exact.Replace('\', '/'), [System.StringComparison]::OrdinalIgnoreCase)) {
                $Skip = $true
                break
            }
        }
        if ($Skip) { continue }

        foreach ($Pattern in $ExcludedWildcards) {
            if ($Item.Name -like $Pattern) {
                $Skip = $true
                break
            }
        }
        if ($Skip) { continue }

        $Target = Join-Path $DestRoot $Rel
        if ($Item.PSIsContainer) {
            Ensure-Directory $Target
        } else {
            Ensure-Directory (Split-Path -Parent $Target)
            Copy-Item -LiteralPath $Item.FullName -Destination $Target -Force
        }
    }
}

function Copy-FileItem([string]$RelPath, [string]$StagingRoot) {
    $Src = Join-Path $ProjectRoot $RelPath
    if (-not (Test-Path -LiteralPath $Src -PathType Leaf)) {
        return
    }
    $Dst = Join-Path $StagingRoot $RelPath
    Ensure-Directory (Split-Path -Parent $Dst)
    Copy-Item -LiteralPath $Src -Destination $Dst -Force
}

function Sanitize-ReadmeForRelease([string]$RawReadme) {
    $Lines = $RawReadme -split "`r?`n", -1
    $Kept = New-Object System.Collections.Generic.List[string]
    $SkipBlock = $false
    foreach ($Line in $Lines) {
        if ($Line -match '<!--\s*release-strip-start\s*-->') {
            $SkipBlock = $true
            while ($Kept.Count -gt 0 -and ([string]::IsNullOrWhiteSpace($Kept[$Kept.Count - 1]) -or $Kept[$Kept.Count - 1] -match '^\s*##\s+')) {
                $WasHeading = $Kept[$Kept.Count - 1] -match '^\s*##\s+'
                $Kept.RemoveAt($Kept.Count - 1)
                if ($WasHeading) { break }
            }
            continue
        }
        if ($SkipBlock) {
            if ($Line -match '<!--\s*release-strip-end\s*-->') {
                $SkipBlock = $false
            }
            continue
        }
        if ($Line -match 'AGENTS\.md') {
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
    return (($Kept.ToArray()) -join "`n") + "`n"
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

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $ResolvedOutput = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\release\job-workbench-win64-release.zip'))
} else {
    $ResolvedOutput = Resolve-TargetPath $OutputPath
}

if ($IncludePortableRuntime) {
    $NoticeRoot = if ([string]::IsNullOrWhiteSpace($LicenseAuditRoot)) { $ProjectRoot } else { Resolve-TargetPath $LicenseAuditRoot }
    Assert-PortableLicenseNotices $NoticeRoot
}

$ReleaseTempParent = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\release'))
Ensure-Directory $ReleaseTempParent
$StagingRoot = Join-Path $ReleaseTempParent ('staging-' + [guid]::NewGuid().ToString('N').Substring(0, 12))

try {
    Ensure-Directory $StagingRoot

    foreach ($RootFile in @('LICENSE', 'pyproject.toml', 'uv.lock', '.gitignore', '.gitattributes', '.python-version', '启动工作台.bat')) {
        Copy-FileItem $RootFile $StagingRoot
    }

    $ReadmeSrc = Join-Path $ProjectRoot 'README.md'
    if (Test-Path -LiteralPath $ReadmeSrc -PathType Leaf) {
        $RawReadme = [System.IO.File]::ReadAllText($ReadmeSrc, [System.Text.Encoding]::UTF8)
        $Sanitized = Sanitize-ReadmeForRelease $RawReadme
        Write-Utf8NoBom (Join-Path $StagingRoot 'README.md') $Sanitized
    }

    Copy-FilteredTree (Join-Path $ProjectRoot 'backend') (Join-Path $StagingRoot 'backend')
    Copy-FilteredTree (Join-Path $ProjectRoot 'templates') (Join-Path $StagingRoot 'templates')
    Copy-FilteredTree (Join-Path $ProjectRoot 'docs') (Join-Path $StagingRoot 'docs') -ExcludedRelPrefixes @('harness', 'archive')
    Copy-FilteredTree (Join-Path $ProjectRoot 'scripts') (Join-Path $StagingRoot 'scripts') -ExcludedExactRel @('ag_harness.py')
    Copy-FilteredTree (Join-Path $ProjectRoot 'tests') (Join-Path $StagingRoot 'tests') -ExcludedWildcards @('test_ag_harness*.py')
    Copy-FileItem 'config\environment-manifest.json' $StagingRoot

    Copy-FilteredTree (Join-Path $ProjectRoot 'frontend\dist') (Join-Path $StagingRoot 'frontend\dist')
    Copy-FilteredTree (Join-Path $ProjectRoot 'frontend\src') (Join-Path $StagingRoot 'frontend\src')
    Copy-FilteredTree (Join-Path $ProjectRoot 'frontend\test-support') (Join-Path $StagingRoot 'frontend\test-support')
    foreach ($FrontendFile in @(
        'frontend\index.html',
        'frontend\package.json',
        'frontend\package-lock.json',
        'frontend\tsconfig.json',
        'frontend\vite.config.mjs',
        'frontend\vitest.config.mjs',
        'frontend\eslint.config.mjs',
        'frontend\.prettierrc.json',
        'frontend\.prettierignore',
        'frontend\.npmrc'
    )) {
        Copy-FileItem $FrontendFile $StagingRoot
    }

    if ($IncludePortableRuntime) {
        foreach ($EnvSub in @('python', 'venv', 'node', 'browsers', 'poppler', 'fonts', 'uv')) {
            $EnvSrc = Join-Path $ProjectRoot ("work\environment\" + $EnvSub)
            if (Test-Path -LiteralPath $EnvSrc -PathType Container) {
                Copy-FilteredTree $EnvSrc (Join-Path $StagingRoot ("work\environment\" + $EnvSub))
            }
        }
    }

    Ensure-Directory (Split-Path -Parent $ResolvedOutput)
    if (Test-Path -LiteralPath $ResolvedOutput) {
        Remove-Item -LiteralPath $ResolvedOutput -Force
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory($StagingRoot, $ResolvedOutput, [System.IO.Compression.CompressionLevel]::Optimal, $false)
    Write-Output "release-zip-ok path=$ResolvedOutput portable=$([bool]$IncludePortableRuntime)"
} finally {
    if (Test-Path -LiteralPath $StagingRoot) {
        Remove-Item -LiteralPath $StagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
