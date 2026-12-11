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

function Ensure-SafeSkillJunction {
    param(
        [string]$LinkPath,
        [string]$TargetPath
    )
    $ExpectedSuffix = "docs\round2\zcode-candidate-skill"
    if (Test-Path $LinkPath) {
        $item = Get-Item $LinkPath -Force
        if ($item.LinkType -eq "Junction" -or $item.LinkType -eq "SymbolicLink") {
            $curTarget = ($item.Target | Select-Object -First 1)
            if ($curTarget -like "*$ExpectedSuffix" -or $curTarget -like "*adaptive-cascade-runner") {
                return
            }
            throw "Refusing to overwrite unrelated link at $LinkPath -> $curTarget"
        }
        throw "Refusing to overwrite existing non-project directory/file at $LinkPath"
    }
    New-Item -ItemType Junction -Path $LinkPath -Target $TargetPath | Out-Null
}

$SkillSrc = Join-Path $RepoRoot "docs\round2\zcode-candidate-skill"
$CandDir = Join-Path $env:USERPROFILE ".agents\skills-candidates"
New-Item -ItemType Directory -Force -Path $CandDir | Out-Null
$CandTarget = Join-Path $CandDir "adaptive-cascade-runner"
Ensure-SafeSkillJunction -LinkPath $CandTarget -TargetPath $SkillSrc
Write-Host "[cascade-install] Staged candidate skill: $CandTarget -> $SkillSrc"

if ($EnableProduction) {
    $GateFile = Join-Path $RepoRoot "config\release-gate.json"
    if (-not (Test-Path $GateFile)) {
        throw "Missing release gate file: $GateFile"
    }
    $Gate = Get-Content $GateFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if (($Gate.production_approved -ne $true) -or ($Gate.independent_review_verdict -ne "GO")) {
        throw "Production activation blocked by release gate (verdict=$($Gate.independent_review_verdict), production_approved=$($Gate.production_approved))."
    }
    $HeadSha = (git -C $RepoRoot rev-parse HEAD).Trim()
    if ($Gate.approved_commit -ne $HeadSha) {
        throw "Release gate approved_commit ($($Gate.approved_commit)) != HEAD ($HeadSha)."
    }
    $Dirty = (git -C $RepoRoot status --porcelain)
    if ($Dirty) {
        throw "Refusing production activation on a dirty git working tree."
    }

    $AgentsSkillDir = Join-Path $env:USERPROFILE ".agents\skills"
    $ZCodeSkillDir = Join-Path $env:USERPROFILE ".zcode\skills"
    New-Item -ItemType Directory -Force -Path $AgentsSkillDir | Out-Null
    New-Item -ItemType Directory -Force -Path $ZCodeSkillDir | Out-Null
    $ProdTarget = Join-Path $AgentsSkillDir "adaptive-cascade-runner"
    Ensure-SafeSkillJunction -LinkPath $ProdTarget -TargetPath $SkillSrc
    $ZCodeTarget = Join-Path $ZCodeSkillDir "adaptive-cascade-runner"
    Ensure-SafeSkillJunction -LinkPath $ZCodeTarget -TargetPath $ProdTarget
    Write-Host "[cascade-install] Enabled production skill links (verified release-gate.json)."
} else {
    Write-Host "[cascade-install] Production skill NOT auto-enabled (isolated mode)."
}

$env:PYTHONPATH = Join-Path $RepoRoot "scripts"
$env:PYTHONUTF8 = "1"
python -m unittest `
    (Join-Path $RepoRoot "tests\unit\test_cascade_controller.py") `
    (Join-Path $RepoRoot "tests\unit\test_cascade_cross_platform.py") `
    (Join-Path $RepoRoot "tests\unit\test_cascade_r3_security.py")

Write-Host "[cascade-install] Windows setup complete."
