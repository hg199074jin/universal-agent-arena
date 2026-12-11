<#
.SYNOPSIS
Idempotent Windows installer for Adaptive Model Cascade (isolated candidate mode by default).
#>
param(
    [switch]$EnableProduction
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Write-Host "[cascade-install] Repo root: $RepoRoot"

foreach ($cmd in @("python", "git", "magpie", "opencode")) {
    $found = Get-Command $cmd -ErrorAction SilentlyContinue
    if (-not $found) {
        throw "Missing required tool '$cmd'"
    }
    Write-Host "[cascade-install] Found ${cmd}: $($found.Source)"
}

$CfgDir = Join-Path $env:USERPROFILE ".config\arena-cascade"
$HostId = $env:COMPUTERNAME
$LogDir = Join-Path $CfgDir "logs\$HostId"
New-Item -ItemType Directory -Force -Path $CfgDir | Out-Null
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$CfgFile = Join-Path $CfgDir "config.json"
if (-not (Test-Path $CfgFile)) {
    $ExamplePath = Join-Path $RepoRoot "config\cascade.example.json"
    $Obj = Get-Content $ExamplePath -Raw -Encoding UTF8 | ConvertFrom-Json
    $Obj.PSObject.Properties.Remove("_comment")
    $Obj.device_id = $HostId
    $Obj.log_dir = $LogDir
    $Obj.PSObject.Properties.Remove("keychain_service")
    $Obj | ConvertTo-Json -Depth 10 | Set-Content -Path $CfgFile -Encoding UTF8
    Write-Host "[cascade-install] Created local config: $CfgFile"
} else {
    Write-Host "[cascade-install] Preserved existing local config: $CfgFile"
}

$SkillSrc = Join-Path $RepoRoot "docs\round2\zcode-candidate-skill"
$CandDir = Join-Path $env:USERPROFILE ".agents\skills-candidates"
New-Item -ItemType Directory -Force -Path $CandDir | Out-Null
$CandTarget = Join-Path $CandDir "adaptive-cascade-runner"
if (-not (Test-Path $CandTarget)) {
    New-Item -ItemType Junction -Path $CandTarget -Target $SkillSrc | Out-Null
}
Write-Host "[cascade-install] Staged candidate skill: $CandTarget -> $SkillSrc"

if ($EnableProduction) {
    $AgentsSkillDir = Join-Path $env:USERPROFILE ".agents\skills"
    $ZCodeSkillDir = Join-Path $env:USERPROFILE ".zcode\skills"
    New-Item -ItemType Directory -Force -Path $AgentsSkillDir | Out-Null
    New-Item -ItemType Directory -Force -Path $ZCodeSkillDir | Out-Null
    $ProdTarget = Join-Path $AgentsSkillDir "adaptive-cascade-runner"
    if (-not (Test-Path $ProdTarget)) {
        New-Item -ItemType Junction -Path $ProdTarget -Target $SkillSrc | Out-Null
    }
    $ZCodeTarget = Join-Path $ZCodeSkillDir "adaptive-cascade-runner"
    if (-not (Test-Path $ZCodeTarget)) {
        New-Item -ItemType Junction -Path $ZCodeTarget -Target $ProdTarget | Out-Null
    }
    Write-Host "[cascade-install] Enabled production skill links (-EnableProduction)."
} else {
    Write-Host "[cascade-install] Production skill NOT auto-enabled (isolated mode)."
}

$env:PYTHONPATH = Join-Path $RepoRoot "scripts"
$env:PYTHONUTF8 = "1"
python -m unittest `
    (Join-Path $RepoRoot "tests\unit\test_cascade_controller.py") `
    (Join-Path $RepoRoot "tests\unit\test_cascade_cross_platform.py")

Write-Host "[cascade-install] Windows setup complete."
