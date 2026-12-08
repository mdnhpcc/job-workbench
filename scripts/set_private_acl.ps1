[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Directory,
    [Parameter(Mandatory = $true)][string]$AllowedRoot
)

$ErrorActionPreference = 'Stop'
function Fail([string]$Message) { [Console]::Error.WriteLine("KEY_ACL_FAILED: $Message"); exit 2 }

$Allowed = [System.IO.Path]::GetFullPath($AllowedRoot)
$Target = [System.IO.Path]::GetFullPath($Directory)
$Prefix = $Allowed.TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
if ($Target -eq $Allowed -or -not $Target.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    Fail 'target is outside the authorized synthetic test root'
}
$Current = $Allowed
foreach ($Segment in ($Target.Substring($Prefix.Length) -split '[\\/]')) {
    if (-not $Segment -or $Segment -eq '.') { continue }
    $Current = Join-Path $Current $Segment
    if (-not (Test-Path -LiteralPath $Current)) { break }
    if ((Get-Item -LiteralPath $Current -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        Fail "reparse point rejected: $Current"
    }
}
if (-not (Test-Path -LiteralPath $Target -PathType Container)) { Fail 'target directory does not exist' }

try {
    $Identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $UserSid = $Identity.User
    if (-not $UserSid) { Fail 'current Windows SID is unavailable' }
    $SystemSid = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    $Allow = [System.Security.AccessControl.AccessControlType]::Allow
    $AclOutput = & icacls.exe $Target /inheritance:r /grant:r "*$($UserSid.Value):(OI)(CI)F" "*$($SystemSid.Value):(OI)(CI)F" 2>&1
    if ($LASTEXITCODE -ne 0) { Fail ($AclOutput -join ' ') }
    if ($PSVersionTable.PSVersion.Major -lt 6) {
        $Actual = [System.IO.Directory]::GetAccessControl($Target)
    } else {
        $Actual = Get-Acl -LiteralPath $Target
    }
    if (-not $Actual.AreAccessRulesProtected) { Fail 'inheritance remains enabled' }
    $AllowedSids = @($UserSid.Value, $SystemSid.Value)
    $Rules = @($Actual.GetAccessRules($true, $false, [System.Security.Principal.SecurityIdentifier]))
    if ($Rules.Count -ne 2) { Fail 'unexpected ACL entry count' }
    foreach ($Rule in $Rules) {
        if ($Rule.AccessControlType -ne $Allow -or $Rule.IdentityReference.Value -notin $AllowedSids -or ($Rule.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::FullControl) -ne [System.Security.AccessControl.FileSystemRights]::FullControl) {
            Fail 'unexpected ACL entry'
        }
    }
    Write-Output "private-acl-ok sid=$($UserSid.Value) entries=$($Rules.Count)"
} catch {
    Fail $_.Exception.Message
}
