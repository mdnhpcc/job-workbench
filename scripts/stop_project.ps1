[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$TaskRoot)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$TaskRoot = [System.IO.Path]::GetFullPath($TaskRoot, $ProjectRoot)
$StatePath = Join-Path $TaskRoot 'lifecycle/owned-processes.json'

function Fail([string]$Category, [string]$Message) {
    [Console]::Error.WriteLine("$Category`: $Message")
    exit 2
}
function Assert-SafeProjectPath([string]$Path) {
    $FullPath = [System.IO.Path]::GetFullPath($Path)
    $Root = $ProjectRoot.TrimEnd([char[]]@('\', '/'))
    $RootPrefix = $Root + [System.IO.Path]::DirectorySeparatorChar
    if ($FullPath -ne $Root -and -not $FullPath.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        Fail 'PATH_BOUNDARY' "path escapes project root: $FullPath"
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

Assert-SafeProjectPath $StatePath
Assert-SafeProjectPath $TaskRoot
$WorkPrefix = ([System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work'))).TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
if (-not $TaskRoot.StartsWith($WorkPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'task root must be inside project work' }
if (-not (Test-Path -LiteralPath $StatePath -PathType Leaf)) {
    Write-Output 'project-already-stopped'
    exit 0
}
$State = Get-Content -Raw -LiteralPath $StatePath | ConvertFrom-Json
if ($State.Schema -ne 'job-workbench-process-state-v1' -or [string]::IsNullOrWhiteSpace($State.InstanceId)) {
    Fail 'STOP_INCOMPLETE' 'invalid owned process state'
}

$Validated = @()
$Problems = @()
foreach ($Record in @($State.Processes)) {
    $Process = Get-Process -Id ([int]$Record.Pid) -ErrorAction SilentlyContinue
    if (-not $Process) { continue }
    $ActualStart = $Process.StartTime.ToUniversalTime().ToString('o')
    $RecordedStart = if ($Record.StartTimeUtc -is [datetime]) {
        $Record.StartTimeUtc.ToUniversalTime().ToString('o')
    } else {
        [string]$Record.StartTimeUtc
    }
    $ActualPath = $Process.Path
    if ($Record.InstanceId -ne $State.InstanceId -or $ActualStart -ne $RecordedStart -or -not [string]::Equals($ActualPath, $Record.ExecutablePath, [System.StringComparison]::OrdinalIgnoreCase)) {
        $Problems += "ownership mismatch for pid $($Record.Pid)"
        continue
    }
    $Validated += $Process
}
if ($Problems.Count -gt 0) { Fail 'STOP_INCOMPLETE' ($Problems -join '; ') }

foreach ($Process in $Validated) {
    try {
        $Process.Kill($true)
    } catch {
        Fail 'STOP_INCOMPLETE' "failed to stop owned process tree $($Process.Id): $($_.Exception.Message)"
    }
}
$Deadline = [DateTime]::UtcNow.AddSeconds(10)
do {
    $Alive = @($Validated | Where-Object { Get-Process -Id $_.Id -ErrorAction SilentlyContinue })
    if ($Alive.Count -eq 0) { break }
    Start-Sleep -Milliseconds 200
} while ([DateTime]::UtcNow -lt $Deadline)
if ($Alive.Count -gt 0) { Fail 'STOP_INCOMPLETE' "owned pids still alive: $(($Alive.Id) -join ',')" }

try {
    $Health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 1
    if ($Health.instance_id -eq $State.InstanceId) { Fail 'STOP_INCOMPLETE' 'owned backend instance is still reachable' }
} catch {
    if ($_.Exception.Message -like 'STOP_INCOMPLETE:*') { throw }
}
Write-Output "project-stop-ok instance_id=$($State.InstanceId)"
