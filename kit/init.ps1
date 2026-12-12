# Make your own copy of the Claude game dev starter kit (Windows).
#
#   powershell -ExecutionPolicy Bypass -File kit\init.ps1 [DEST] [-Force]
#   powershell -ExecutionPolicy Bypass -File kit\init.ps1 -Diff [DEST] [-Full]
#
# Copies kit\ to DEST (default $HOME\claude-gamedev-kit) as plain files you
# own and writes DEST\.kit-origin; -Diff (run from a newer kit) shows what
# changed upstream since your copy. Then run DEST\tools\install.ps1.
# Needs Python 3.10+ (py, python3 or python on PATH).
param(
    [Parameter(Position = 0)][string]$Dest = (Join-Path $HOME 'claude-gamedev-kit'),
    [switch]$Force,
    [switch]$Diff,
    [switch]$Full
)
$ErrorActionPreference = 'Stop'
$py = $null
foreach ($c in @('py', 'python3', 'python')) {
    if (Get-Command $c -ErrorAction SilentlyContinue) { $py = $c; break }
}
if (-not $py) {
    Write-Output 'KIT-INIT: FAIL (Python not found; the kit''s tools need Python 3.10+)'
    exit 1
}
$tool = Join-Path $PSScriptRoot 'tools\kit_origin.py'
$a = @()
if ($py -eq 'py') { $a += '-3' }
$a += $tool
if ($Diff) { $a += @('diff', $Dest); if ($Full) { $a += '--full' } }
else { $a += @('init', $Dest); if ($Force) { $a += '--force' } }
& $py @a
exit $LASTEXITCODE
