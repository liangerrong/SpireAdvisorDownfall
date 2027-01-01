<#
Build SpireAdvisorDownfall.dll and assemble a clean mod folder ready for local install or GitHub Release packaging.
Does NOT bundle copyrighted game DLLs, Mod PCKs, or trained .pt weights.
#>
param(
    [string]$Sts2GameDir = "C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $OutDir) {
    $OutDir = Join-Path $repoRoot "dist\SpireAdvisorDownfall"
}

Write-Host "[1/3] Building SpireAdvisorDownfall.dll..." -ForegroundColor Cyan
dotnet build (Join-Path $repoRoot "mod\SpireAdvisorDownfall.csproj") -c Release "-p:Sts2GameDir=$Sts2GameDir"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/3] Staging mod folder -> $OutDir" -ForegroundColor Cyan
if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
New-Item -ItemType Directory -Force -Path $OutDir, (Join-Path $OutDir "py_hook"), (Join-Path $OutDir "vocab") | Out-Null

Copy-Item (Join-Path $repoRoot "mod\bin\Release\net9.0\SpireAdvisorDownfall.dll") (Join-Path $OutDir "SpireAdvisorDownfall.dll") -Force
Copy-Item (Join-Path $repoRoot "mod\SpireAdvisorDownfall.json") (Join-Path $OutDir "SpireAdvisorDownfall.json") -Force
Copy-Item (Join-Path $repoRoot "mod\py_hook\sitecustomize.py") (Join-Path $OutDir "py_hook\sitecustomize.py") -Force
Copy-Item (Join-Path $repoRoot "mod\py_hook\hermit_mech.py") (Join-Path $OutDir "py_hook\hermit_mech.py") -Force
foreach ($f in @("vocab.json", "catalog.json", "removal-ratings.json")) {
    $src = Join-Path $repoRoot "mod\vocab\$f"
    if (-not (Test-Path $src)) {
        throw "Required vocab file missing: $src"
    }
    Copy-Item $src (Join-Path $OutDir "vocab\$f") -Force
}

Write-Host "[3/3] Done! To install locally, copy '$OutDir' into '$Sts2GameDir\mods\SpireAdvisorDownfall'." -ForegroundColor Green
Write-Host "      Remember to place trained .pt checkpoints into %LOCALAPPDATA%\SpireAdvisor\models\." -ForegroundColor Yellow
