"""Execute the runner's source-refresh/dispatch block with an offline GitHub stub."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize('fetch_exit', [0, 1])
def test_local_dispatch_runs_even_when_source_refresh_fails(tmp_path, fetch_exit):
    shell = shutil.which('pwsh') or shutil.which('powershell')
    if not shell:
        pytest.skip('PowerShell is required for the Windows runner')
    source = (Path(__file__).resolve().parents[1] / 'scripts/run_strategist.ps1').read_text()
    block = source.split('$Failed = @()', 1)[1].split('# Dashboard restart', 1)[0]
    script = tmp_path / 'offline.ps1'
    script.write_text('''
$ErrorActionPreference = 'Stop'
$script:Calls = @()
$Failed = @()
$Py = 'test-python'
function Write-Log($Text) {}
function Finish($Code, $Text) { throw $Text }
function Invoke-Logged($Exe, $Arguments) {
    $script:Calls += "$Exe $($Arguments -join ' ')"
    if ($Arguments[0] -eq 'fetch') { return FETCH_EXIT }
    return 0
}
''' .replace('FETCH_EXIT', str(fetch_exit)) + block + '''
if (@($script:Calls | Where-Object { $_ -eq 'test-python scripts\\dispatch.py' }).Count -ne 1) {
    throw 'Local dispatch did not run exactly once'
}
if (FETCH_EXIT -ne 0 -and @($script:Calls | Where-Object { $_ -like '*reset*' }).Count -ne 0) {
    throw 'Failed fetch must retain the last checkout'
}
'''.replace('FETCH_EXIT', str(fetch_exit)), encoding='utf-8')
    result = subprocess.run([shell, '-NoProfile', '-File', str(script)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
