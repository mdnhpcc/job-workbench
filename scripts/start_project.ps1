[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$TaskRoot,
    [Parameter(Mandatory = $true)][string]$RuntimeRoot,
    [switch]$NoWait,
    [ValidateSet('None', 'BackendExit', 'FrontendExit', 'HealthTimeout')]
    [string]$ValidationScenario = 'None',
    [ValidateRange(1, 120)]
    [int]$HealthTimeoutSeconds = 30
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$TaskRoot = [System.IO.Path]::GetFullPath($TaskRoot, $ProjectRoot)
$RuntimeRoot = [System.IO.Path]::GetFullPath($RuntimeRoot, $ProjectRoot)
$LifecycleRoot = Join-Path $TaskRoot 'lifecycle'
$StatePath = Join-Path $LifecycleRoot 'owned-processes.json'
$PythonRunner = Join-Path $PSScriptRoot 'run_project_python.ps1'
$NodeRunner = Join-Path $PSScriptRoot 'run_project_node.ps1'
$StopScript = Join-Path $PSScriptRoot 'stop_project.ps1'
$PowerShellPath = Join-Path $PSHOME 'pwsh.exe'
$ViteEntry = Join-Path $ProjectRoot 'frontend/node_modules/vite/bin/vite.js'
$BackendOut = Join-Path $LifecycleRoot 'backend.stdout.log'
$BackendErr = Join-Path $LifecycleRoot 'backend.stderr.log'
$FrontendOut = Join-Path $LifecycleRoot 'frontend.stdout.log'
$FrontendErr = Join-Path $LifecycleRoot 'frontend.stderr.log'
$InstanceId = [guid]::NewGuid().ToString('D')
$Started = @()
$InterruptHandlerEnabled = $false

function Fail([string]$Category, [string]$Message) { throw "$Category`: $Message" }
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
function Ensure-Directory([string]$Path) {
    Assert-SafeProjectPath $Path
    if (Test-Path -LiteralPath $Path) {
        if (-not (Test-Path -LiteralPath $Path -PathType Container)) { Fail 'PATH_BOUNDARY' "not a directory: $Path" }
        return
    }
    New-Item -ItemType Directory -Path $Path | Out-Null
}
function Assert-PortFree([int]$Port) {
    if ([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port) {
        Fail 'PORT_IN_USE' "127.0.0.1:$Port is already in use"
    }
}
function Encode-Arguments([string[]]$Arguments) {
    $Json = ConvertTo-Json -InputObject @($Arguments) -Compress
    [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($Json))
}
function Save-State {
    $Records = @($Started | ForEach-Object {
        [ordered]@{
            Role = $_.Role
            Pid = $_.Process.Id
            StartTimeUtc = $_.Process.StartTime.ToUniversalTime().ToString('o')
            ExecutablePath = $PowerShellPath
            InstanceId = $InstanceId
        }
    })
    [ordered]@{ Schema = 'job-workbench-process-state-v1'; InstanceId = $InstanceId; Processes = $Records } |
        ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $StatePath -Encoding utf8NoBOM
}
function Stop-OwnedAfterFailure {
    if (Test-Path -LiteralPath $StatePath -PathType Leaf) {
        $StopOutput = & $PowerShellPath -NoProfile -File $StopScript -TaskRoot $TaskRoot 2>&1
        $StopExitCode = $LASTEXITCODE
        $StopOutput | Write-Output
        if ($StopExitCode -ne 0) { Fail 'STOP_INCOMPLETE' "stop_project.ps1 exited $StopExitCode" }
    }
}
function Enable-ConsoleInterruptHandler {
    $HandlerTemp = Join-Path $LifecycleRoot 'console-handler-temp'
    Ensure-Directory $HandlerTemp
    $PriorTemp = $env:TEMP
    $PriorTmp = $env:TMP
    try {
        $env:TEMP = $HandlerTemp
        $env:TMP = $HandlerTemp
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

public static class JobWorkbenchConsoleInterrupt
{
    private delegate bool HandlerRoutine(uint controlType);
    private static readonly HandlerRoutine Handler = Handle;
    private static volatile bool requested;

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetConsoleCtrlHandler(HandlerRoutine handler, bool add);

    public static bool Requested { get { return requested; } }

    public static void Enable()
    {
        requested = false;
        if (!SetConsoleCtrlHandler(Handler, true))
            throw new Win32Exception(Marshal.GetLastWin32Error(), "SetConsoleCtrlHandler(add)");
    }

    public static bool Disable()
    {
        return SetConsoleCtrlHandler(Handler, false);
    }

    private static bool Handle(uint controlType)
    {
        if (controlType != 0) return false;
        requested = true;
        return true;
    }
}
'@ -ErrorAction Stop
    } finally {
        $env:TEMP = $PriorTemp
        $env:TMP = $PriorTmp
    }
    [JobWorkbenchConsoleInterrupt]::Enable()
    $script:InterruptHandlerEnabled = $true
}
function Test-InterruptRequested {
    $InterruptHandlerEnabled -and [JobWorkbenchConsoleInterrupt]::Requested
}

try {
    if (-not $NoWait) { Enable-ConsoleInterruptHandler }
    if ($ValidationScenario -ne 'None' -and $env:JOB_WORKBENCH_LIFECYCLE_VALIDATION -ne '1') {
        Fail 'ENV_NOT_READY' 'validation scenarios require JOB_WORKBENCH_LIFECYCLE_VALIDATION=1'
    }
    foreach ($Path in @($LifecycleRoot, $StatePath, $PythonRunner, $NodeRunner, $StopScript, $ViteEntry, $BackendOut, $BackendErr, $FrontendOut, $FrontendErr)) {
        Assert-SafeProjectPath $Path
    }
    Assert-SafeProjectPath $TaskRoot
    Assert-SafeProjectPath $RuntimeRoot
    $WorkPrefix = ([System.IO.Path]::GetFullPath((Join-Path $ProjectRoot 'work'))).TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
    $TestsPrefix = ([System.IO.Path]::GetFullPath((Join-Path $TaskRoot 'tests'))).TrimEnd([char[]]@('\','/')) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $TaskRoot.StartsWith($WorkPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'task root must be inside project work' }
    if (-not $RuntimeRoot.StartsWith($TestsPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { Fail 'PATH_BOUNDARY' 'runtime root must be inside task tests' }
    Ensure-Directory $LifecycleRoot
    foreach ($Required in @($PythonRunner, $NodeRunner, $StopScript, $ViteEntry)) {
        if (-not (Test-Path -LiteralPath $Required -PathType Leaf)) { Fail 'ENV_NOT_READY' "missing required entry: $Required" }
    }
    Assert-PortFree 8000
    Assert-PortFree 5173

    $env:JOB_WORKBENCH_INSTANCE_ID = $InstanceId
    $BackendToolArgs = if ($ValidationScenario -eq 'BackendExit') {
        @('-c', 'raise(SystemExit(7))')
    } elseif ($ValidationScenario -eq 'HealthTimeout') {
        @('-c', 'import time;time.sleep(60)')
    } else {
        @('-m', 'uvicorn', 'backend.app:app', '--host', '127.0.0.1', '--port', '8000')
    }
    $BackendArgs = "-NoProfile -File `"$PythonRunner`" -TaskRoot `"$TaskRoot`" -RuntimeRoot `"$RuntimeRoot`" -EncodedArguments $(Encode-Arguments $BackendToolArgs)"
    $BackendProcess = Start-Process -FilePath $PowerShellPath -ArgumentList $BackendArgs -WorkingDirectory $ProjectRoot -WindowStyle Hidden -RedirectStandardOutput $BackendOut -RedirectStandardError $BackendErr -PassThru
    $Started += [pscustomobject]@{ Role = 'backend'; Process = $BackendProcess }
    Save-State
    if (Test-InterruptRequested) { throw [System.OperationCanceledException]::new('CTRL_C_EVENT received during startup') }

    $FrontendToolArgs = if ($ValidationScenario -eq 'FrontendExit') {
        @('-e', 'process.exit(9)')
    } else {
        @($ViteEntry, '--configLoader', 'native', '--host', '127.0.0.1', '--port', '5173', '--strictPort')
    }
    $FrontendArgs = "-NoProfile -File `"$NodeRunner`" -Tool node -TaskRoot `"$TaskRoot`" -RuntimeRoot `"$RuntimeRoot`" -EncodedArguments $(Encode-Arguments $FrontendToolArgs)"
    $FrontendProcess = Start-Process -FilePath $PowerShellPath -ArgumentList $FrontendArgs -WorkingDirectory $ProjectRoot -WindowStyle Hidden -Environment @{ CI = '1' } -RedirectStandardOutput $FrontendOut -RedirectStandardError $FrontendErr -PassThru
    $Started += [pscustomobject]@{ Role = 'frontend'; Process = $FrontendProcess }
    Save-State
    if (Test-InterruptRequested) { throw [System.OperationCanceledException]::new('CTRL_C_EVENT received during startup') }

    $Deadline = [DateTime]::UtcNow.AddSeconds($HealthTimeoutSeconds)
    $BackendReady = $false
    $FrontendReady = $false
    while ([DateTime]::UtcNow -lt $Deadline) {
        if (Test-InterruptRequested) { throw [System.OperationCanceledException]::new('CTRL_C_EVENT received during startup') }
        if ($BackendProcess.HasExited -or $FrontendProcess.HasExited) { break }
        try {
            $Health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 1
            $BackendReady = $Health.status -eq 'ok' -and $Health.instance_id -eq $InstanceId
        } catch { $BackendReady = $false }
        try {
            $Response = Invoke-WebRequest -Uri 'http://127.0.0.1:5173/' -TimeoutSec 1 -UseBasicParsing
            $FrontendReady = $Response.StatusCode -eq 200
        } catch { $FrontendReady = $false }
        if ($BackendReady -and $FrontendReady) { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not ($BackendReady -and $FrontendReady)) { Fail 'START_TIMEOUT' 'backend and frontend did not become healthy' }

    Write-Output "project-start-ok instance_id=$InstanceId"
    if (-not $NoWait) {
        try {
            while (-not $BackendProcess.HasExited -and -not $FrontendProcess.HasExited) {
                if (Test-InterruptRequested) {
                    Write-Output 'project-interrupt-received'
                    return
                }
                Start-Sleep -Milliseconds 200
            }
            Fail 'START_TIMEOUT' 'an owned service exited unexpectedly'
        } finally {
            Stop-OwnedAfterFailure
        }
    }
} catch {
    $WasInterrupted = Test-InterruptRequested
    if ($Started.Count -gt 0) { Stop-OwnedAfterFailure }
    if ($WasInterrupted) {
        Write-Output 'project-interrupt-received'
        exit 0
    }
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 2
} finally {
    if ($InterruptHandlerEnabled -and -not [JobWorkbenchConsoleInterrupt]::Disable()) {
        [Console]::Error.WriteLine('STOP_INCOMPLETE: failed to unregister console control handler')
        exit 2
    }
}
