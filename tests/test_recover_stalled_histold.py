"""Exercise the recovery script against process stubs and real temporary lock files."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize('case, succeeds', [
    ('gone', True), ('exited_handle', True), ('delayed_exit', True),
    ('still_running', False), ('other_runner', False), ('newer_lock', False),
])
def test_recovery_waits_for_exit_and_can_be_repeated(tmp_path, case, succeeds):
    shell = shutil.which('pwsh') or shutil.which('powershell')
    if not shell:
        pytest.skip('PowerShell is required')
    control = tmp_path / 'control'
    control.mkdir()
    started = datetime.now(timezone.utc) - timedelta(hours=8)
    (control / 'local-publish-status.json').write_text(json.dumps({
        'root': str(tmp_path), 'started': started.isoformat(),
        'kind': 'publish (made ahead)', 'slot': '2026-12-06T23',
    }))
    lock = control / 'local-publish.lock'
    lock.touch()
    stamp = (started + timedelta(seconds=1 if case == 'newer_lock' else -1)).timestamp()
    os.utime(lock, (stamp, stamp))
    source = (Path(__file__).resolve().parents[1] / 'scripts/recover_stalled_histold.ps1').read_text()
    # The test never elevates or stops real processes. Only the privilege check is replaced;
    # the actual selection, waiting, status and lock guards execute unchanged.
    source = '\n'.join('$Admin = $true' if line.startswith('$Admin = ') else line for line in source.splitlines())
    script = tmp_path / 'recovery.ps1'
    script.write_text(source, encoding='utf-8')
    wrapper = tmp_path / 'test.ps1'
    wrapper.write_text('''
param($Recovery, $Fixture, $Case)
$ErrorActionPreference = 'Stop'
$global:Rows = @()
if ($Case -ne 'gone') {
    $Status = Get-Content (Join-Path $Fixture 'control/local-publish-status.json') -Raw | ConvertFrom-Json
    $global:Rows = @([pscustomobject]@{
        Name = 'python.exe'; ProcessId = 777777; ParentProcessId = 0
        CommandLine = (Join-Path $Fixture 'scripts\\run_local_publish.py') + ' --ahead --slot 2026-12-06T23'
        CreationDate = [datetimeoffset]::Parse($Status.started).UtcDateTime
    })
    if ($Case -eq 'other_runner') { $global:Rows[0].CommandLine += ' other'; $global:Rows[0].CreationDate = Get-Date }
}
$global:FakeProcess = [pscustomobject]@{HasExited = ($Case -eq 'exited_handle')}
$global:ExitResult = $Case -ne 'still_running'
$global:FakeProcess | Add-Member ScriptMethod WaitForExit { param($Timeout) return $global:ExitResult }
function Get-CimInstance { param($ClassName) return $global:Rows }
function Get-Process { [CmdletBinding()]param($Id) return $global:FakeProcess }
function taskkill.exe { $global:LASTEXITCODE = 0 }
& $Recovery -HomeDir $Fixture
''', encoding='utf-8')
    result = subprocess.run([shell, '-NoProfile', '-File', str(wrapper), str(script), str(tmp_path), case],
                            capture_output=True, text=True, timeout=20)
    assert (result.returncode == 0) == succeeds, result.stdout + result.stderr
    assert lock.exists() != succeeds
    assert bool(list(control.glob('local-publish.lock.recovered-*'))) == succeeds
