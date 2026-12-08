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
    $AccessSection = [System.Security.AccessControl.AccessControlSections]::Access
    $DirInfo = $null
    if ($PSVersionTable.PSVersion.Major -lt 6) {
        $Acl = [System.IO.Directory]::GetAccessControl($Target, $AccessSection)
    } else {
        $DirInfo = [System.IO.DirectoryInfo]::new($Target)
        $Acl = [System.IO.FileSystemAclExtensions]::GetAccessControl($DirInfo, $AccessSection)
    }
    $Acl.SetAccessRuleProtection($true, $false)
    foreach ($Existing in @($Acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))) {
        $Acl.PurgeAccessRules($Existing.IdentityReference)
    }
    $FullControl = [System.Security.AccessControl.FileSystemRights]::FullControl
    $Inheritance = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit
    $Propagation = [System.Security.AccessControl.PropagationFlags]::None
    $Acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($UserSid, $FullControl, $Inheritance, $Propagation, $Allow))
    $AllowedSids = @($UserSid.Value)
    if ($UserSid.Value -ne $SystemSid.Value) {
        $Acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($SystemSid, $FullControl, $Inheritance, $Propagation, $Allow))
        $AllowedSids += $SystemSid.Value
    }
    if ($PSVersionTable.PSVersion.Major -lt 6) {
        [System.IO.Directory]::SetAccessControl($Target, $Acl)
        $Actual = [System.IO.Directory]::GetAccessControl($Target)
    } else {
        [System.IO.FileSystemAclExtensions]::SetAccessControl($DirInfo, $Acl)
        $Actual = [System.IO.FileSystemAclExtensions]::GetAccessControl($DirInfo)
    }
    if (-not $Actual.AreAccessRulesProtected) { Fail 'inheritance remains enabled' }
    $Rules = @($Actual.GetAccessRules($true, $false, [System.Security.Principal.SecurityIdentifier]))
    if ($Rules.Count -ne $AllowedSids.Count) {
        Fail "unexpected ACL entry count ($($Rules.Count) vs $($AllowedSids.Count))"
    }
    $SeenSids = @{}
    foreach ($Rule in $Rules) {
        if ($Rule.AccessControlType -ne $Allow -or $Rule.IdentityReference.Value -notin $AllowedSids -or ($Rule.FileSystemRights -band $FullControl) -ne $FullControl) {
            Fail 'unexpected ACL entry'
        }
        $SeenSids[$Rule.IdentityReference.Value] = $true
    }
    foreach ($ExpectedSid in $AllowedSids) {
        if (-not $SeenSids.ContainsKey($ExpectedSid)) {
            Fail "missing expected ACL entry for $ExpectedSid"
        }
    }
    Write-Output "private-acl-ok sid=$($UserSid.Value) entries=$($Rules.Count)"
} catch {
    Fail $_.Exception.Message
}
