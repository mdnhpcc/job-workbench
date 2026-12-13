[CmdletBinding()]
param(
    [string]$OutputPath = '',
    [switch]$IncludePortableRuntime,
    [string]$LicenseAuditRoot = '',
    [string]$SourceRoot = '',
    [string]$RulesPath = ''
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

function Test-ExcludedRelativePath([string]$RelUnix, [string]$RepoRelUnix, $Rules) {
    $Norm = $RelUnix.TrimStart('/').Replace('\', '/')
    if (-not $Norm) { return $false }
    if (Test-StrippedByRules $RepoRelUnix $Rules) {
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

function Copy-FilteredTree([string]$SourceDir, [string]$DestDir, [string]$RepoPrefixUnix, $Rules) {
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
        if (Test-ExcludedRelativePath $RelUnix $RepoRelUnix $Rules) { continue }

        $Target = Join-Path $DestDir $Rel
        if ($Item.PSIsContainer) {
            Ensure-Directory $Target
        } else {
            Ensure-Directory (Split-Path -Parent $Target)
            Copy-Item -LiteralPath $Item.FullName -Destination $Target -Force
        }
    }
}

function Copy-FileItem([string]$RelPath, [string]$BaseRoot, [string]$StagingRoot, $Rules) {
    $RelUnix = $RelPath.Replace('\', '/').TrimStart('/')
    if (Test-StrippedByRules $RelUnix $Rules) {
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

$ResolvedSourceRoot = if ([string]::IsNullOrWhiteSpace($SourceRoot)) { $ProjectRoot } else { Resolve-TargetPath $SourceRoot $ProjectRoot }
$ResolvedRulesPath = if ([string]::IsNullOrWhiteSpace($RulesPath)) { Join-Path $ResolvedSourceRoot 'config\public_export_rules.json' } else { Resolve-TargetPath $RulesPath $ProjectRoot }
$Rules = Load-ExportRules $ResolvedRulesPath

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $ResolvedOutput = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\release\job-workbench-win64-release.zip'))
} else {
    $ResolvedOutput = Resolve-TargetPath $OutputPath $ProjectRoot
}

if ($IncludePortableRuntime) {
    $NoticeRoot = if ([string]::IsNullOrWhiteSpace($LicenseAuditRoot)) { $ResolvedSourceRoot } else { Resolve-TargetPath $LicenseAuditRoot $ProjectRoot }
    Assert-PortableLicenseNotices $NoticeRoot
}

$ReleaseTempParent = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work\release'))
Ensure-Directory $ReleaseTempParent
$StagingRoot = Join-Path $ReleaseTempParent ('staging-' + [guid]::NewGuid().ToString('N').Substring(0, 12))

try {
    Ensure-Directory $StagingRoot

    foreach ($RootFile in @($Rules.release_zip.root_files)) {
        Copy-FileItem ([string]$RootFile) $ResolvedSourceRoot $StagingRoot $Rules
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
        Copy-FilteredTree (Join-Path $ResolvedSourceRoot $TreeWin) (Join-Path $StagingRoot $TreeWin) $TreeUnix $Rules
    }

    foreach ($RelFile in @($Rules.release_zip.include_files)) {
        Copy-FileItem ([string]$RelFile) $ResolvedSourceRoot $StagingRoot $Rules
    }

    if ($IncludePortableRuntime) {
        foreach ($EnvSub in @('python', 'venv', 'node', 'browsers', 'poppler', 'fonts', 'uv')) {
            $EnvSrc = Join-Path $ResolvedSourceRoot ("work\environment\" + $EnvSub)
            if (Test-Path -LiteralPath $EnvSrc -PathType Container) {
                Copy-FilteredTree $EnvSrc (Join-Path $StagingRoot ("work\environment\" + $EnvSub)) ("work/environment/" + $EnvSub) $Rules
            }
        }
    }

    Assert-DesensitizedTree $StagingRoot $Rules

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
