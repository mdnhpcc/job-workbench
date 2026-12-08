"""Run the actual path preflight AST only; never start services or stop processes."""
import base64
import json
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]


def preflight(script, task, runtime=""):
    # Extract the production expressions and guards without lifecycle mutations.
    code = r'''
param($ProjectRoot,$SourcePath,$TaskRoot,$RuntimeRoot)
$ErrorActionPreference='Stop'
[Environment]::CurrentDirectory=(Join-Path $ProjectRoot 'frontend')
Set-Location -LiteralPath $ProjectRoot
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($SourcePath,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'PARSE_FAILED'}
$statements=$ast.EndBlock.Statements
foreach($statement in $statements){
    $text=$statement.Extent.Text
    if($text.StartsWith('$TaskRoot = [System.IO.Path]::GetFullPath') -or $text.StartsWith('$RuntimeRoot = [System.IO.Path]::GetFullPath')){Invoke-Expression $text}
    if($statement -is [Management.Automation.Language.FunctionDefinitionAst] -and $statement.Name -in @('Fail','Assert-SafeProjectPath')){Invoke-Expression $text}
}
Assert-SafeProjectPath $TaskRoot
if($RuntimeRoot){Assert-SafeProjectPath $RuntimeRoot}
$source=[IO.File]::ReadAllText($SourcePath)
if($RuntimeRoot){
    $begin=$source.IndexOf('    $WorkPrefix =')
    $end=$source.IndexOf('    Ensure-Directory $LifecycleRoot',$begin)
    Invoke-Expression $source.Substring($begin,$end-$begin)
}else{
    $begin=$source.IndexOf('$WorkPrefix =')
    $end=$source.IndexOf('if (-not (Test-Path -LiteralPath $StatePath',$begin)
    Invoke-Expression $source.Substring($begin,$end-$begin)
}
@{task=$TaskRoot;runtime=$RuntimeRoot;dotnet=[Environment]::CurrentDirectory;ps=(Get-Location).Path}|ConvertTo-Json -Compress
'''
    args = [str(ROOT), str(ROOT / "scripts" / script), task, runtime]
    encoded_values = base64.b64encode(json.dumps(args).encode()).decode()
    invocation = "$values=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + encoded_values + "'))|ConvertFrom-Json; & {" + code + "} @values"
    encoded = base64.b64encode(invocation.encode("utf-16le")).decode()
    return subprocess.run(["pwsh", "-NoProfile", "-EncodedCommand", encoded], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("script", ["start_project.ps1", "stop_project.ps1"])
def test_project_relative_and_absolute_paths_ignore_dotnet_cwd(tmp_path, absolute, script):
    # tmp_path comes from this run's task-owned --basetemp.
    task = str(tmp_path) if absolute else os.path.relpath(tmp_path, ROOT)
    runtime = str(tmp_path / "tests" / "runtime") if absolute else os.path.relpath(tmp_path / "tests" / "runtime", ROOT)
    result = preflight(script, task, runtime if script.startswith("start") else "")
    assert result.returncode == 0, result.stdout + result.stderr
    paths = json.loads(result.stdout)
    assert Path(paths["task"]) == tmp_path
    if script.startswith("start"): assert Path(paths["runtime"]) == tmp_path / "tests" / "runtime"
    assert Path(paths["dotnet"]) == ROOT / "frontend" and Path(paths["ps"]) == ROOT


@pytest.mark.parametrize("script", ["start_project.ps1", "stop_project.ps1"])
def test_task_outside_work_is_rejected_before_lifecycle(script):
    result = preflight(script, "docs", "docs/tests/runtime" if script.startswith("start") else "")
    assert result.returncode != 0 and "PATH_BOUNDARY" in result.stderr


def test_runtime_outside_task_tests_is_rejected(tmp_path):
    result = preflight("start_project.ps1", str(tmp_path), str(tmp_path / "generator"))
    assert result.returncode != 0 and "PATH_BOUNDARY" in result.stderr


@pytest.mark.parametrize("script", ["start_project.ps1", "stop_project.ps1"])
def test_reparse_and_project_escape_guards_are_retained(script):
    text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
    assert "[System.IO.FileAttributes]::ReparsePoint" in text
    assert "path escapes project root" in text and "reparse point in project path" in text
