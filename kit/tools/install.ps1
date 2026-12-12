# Install the kit's skills and agents into every supported AI harness on this
# Windows machine (Claude Code, Gemini/Antigravity, OpenCode, and ~/.agents).
# Skills are directory junctions (no admin needed); agents are copied, so rerun
# this after `git pull`.
$ErrorActionPreference = 'Stop'
$Kit = Split-Path -Parent $PSScriptRoot
$Claude = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Join-Path $HOME '.claude' }
$Gemini = if ($env:GEMINI_CONFIG_DIR) { $env:GEMINI_CONFIG_DIR } else { Join-Path $HOME '.gemini\config' }
$OpenCode = if ($env:OPENCODE_CONFIG_DIR) { $env:OPENCODE_CONFIG_DIR } else { Join-Path $HOME '.config\opencode' }
$Universal = if ($env:AGENTS_CONFIG_DIR) { $env:AGENTS_CONFIG_DIR } else { Join-Path $HOME '.agents' }

$SkillTargets = @(
    (Join-Path $Claude 'skills'),
    (Join-Path $Gemini 'skills'),
    (Join-Path $OpenCode 'skills'),
    (Join-Path $Universal 'skills')
)
$AgentTargets = @(
    (Join-Path $Claude 'agents'),
    (Join-Path $OpenCode 'agents'),
    (Join-Path $Universal 'agents')
)

foreach ($dir in ($SkillTargets + $AgentTargets)) {
    New-Item -ItemType Directory -Force $dir | Out-Null
}

foreach ($target in $SkillTargets) {
    foreach ($d in Get-ChildItem (Join-Path $Kit 'skills') -Directory) {
        $dest = Join-Path $target $d.Name
        $item = Get-Item $dest -ErrorAction SilentlyContinue
        if ($item -and -not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Write-Host "skip  $dest (exists and is not a kit link)"; continue
        }
        if ($item) { $item.Delete() }
        New-Item -ItemType Junction -Path $dest -Target $d.FullName | Out-Null
        Write-Host "link  $dest -> $($d.FullName)"
    }
}

$marker = '<!-- claude-gamedev-kit -->'
$current = (Get-ChildItem (Join-Path $Kit 'agents') -Filter *.md).Name
foreach ($target in $AgentTargets) {
    foreach ($f in Get-ChildItem (Join-Path $Kit 'agents') -Filter *.md) {
        $dest = Join-Path $target $f.Name
        if ((Test-Path $dest) -and -not (Select-String -Path $dest -SimpleMatch $marker -Quiet)) {
            Write-Host "skip  $dest (exists and is not from the kit)"; continue
        }
        (Get-Content $f.FullName -Raw) + "`n$marker`n" | Set-Content -Path $dest -Encoding utf8 -NoNewline
        Write-Host "copy  $dest"
    }
    # Remove kit copies of agents the kit no longer has (renamed or retired).
    foreach ($f in Get-ChildItem $target -Filter *.md) {
        if (($current -notcontains $f.Name) -and (Select-String -Path $f.FullName -SimpleMatch $marker -Quiet)) {
            Remove-Item $f.FullName; Write-Host "remove $($f.FullName) (no longer in the kit)"
        }
    }
}

Write-Host ''
$godot = $env:GODOT
if (-not $godot) {
    $godot = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\GodotEngine.GodotEngine_*\Godot_v*_console.exe" -ErrorAction SilentlyContinue |
        Sort-Object Name | Select-Object -Last 1 -ExpandProperty FullName
}
$blender = $env:BLENDER
if (-not $blender) {
    $blender = Get-ChildItem 'C:\Program Files\Blender Foundation\*\blender.exe' -ErrorAction SilentlyContinue |
        Sort-Object FullName | Select-Object -Last 1 -ExpandProperty FullName
}
Write-Host "godot   $(if ($godot) { $godot } else { 'not found' })"
Write-Host "blender $(if ($blender) { $blender } else { 'not found' })"
foreach ($pair in @(@('GODOT', $godot), @('BLENDER', $blender))) {
    if ($pair[1] -and -not [Environment]::GetEnvironmentVariable($pair[0], 'User')) {
        [Environment]::SetEnvironmentVariable($pair[0], $pair[1], 'User')
        Write-Host "set user env $($pair[0])=$($pair[1]) (new terminals)"
    }
}
Write-Host "Kit: $Kit"
