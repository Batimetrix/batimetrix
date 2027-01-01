# Tirion: put the newest x*.zip from Downloads into this repository, commit it and push it to main.
#
#   powershell -ExecutionPolicy Bypass -File tools\yukle.ps1
#
# Only the files inside the zip are added (never "git add ."), and files that must never be
# committed are refused before anything changes. The commit message is COMMIT_MSG.txt in the zip.
# The same zip is never applied twice, and a zip older than 2 days is refused, so an old zip
# cannot overwrite newer work. After the push, GitHub waits for Render's deploy and runs the
# checks by itself (.github/workflows/after_deploy.yml).

$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repo

function Stop-With($text) {
    if ($script:tmp -and (Test-Path -LiteralPath $script:tmp)) { Remove-Item -LiteralPath $script:tmp -Recurse -Force }
    Write-Host $text -ForegroundColor Red
    exit 1
}

$dl = Join-Path $env:USERPROFILE "Downloads"
$zip = Get-ChildItem -LiteralPath $dl -Filter "x*.zip" -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $zip) { Stop-With "No x*.zip found in Downloads." }
Write-Host ("Zip: " + $zip.Name + "  (" + $zip.LastWriteTime + ")")
if (((Get-Date) - $zip.LastWriteTime).TotalDays -gt 2) { Stop-With "This zip is more than 2 days old: download the new one first." }

$hash = (Get-FileHash -LiteralPath $zip.FullName -Algorithm SHA256).Hash
$seen = Join-Path $repo ".git\tirion_zips.txt"
if ((Test-Path -LiteralPath $seen) -and ((Get-Content -LiteralPath $seen) -contains $hash)) {
    Stop-With "This zip was already applied. Nothing to do."
}

$script:tmp = Join-Path $env:TEMP ("tirion_" + [guid]::NewGuid().ToString("N"))
Expand-Archive -LiteralPath $zip.FullName -DestinationPath $script:tmp -Force -ErrorAction Stop
$base = (Get-Item -LiteralPath $script:tmp).FullName
$msg = Join-Path $base "COMMIT_MSG.txt"
if (-not (Test-Path -LiteralPath $msg)) { Stop-With "The zip has no COMMIT_MSG.txt: nothing was changed." }

$never = @("patch_token.py", ".dodsrc", "waves_blacksea.json", "eca_preview.html", "history_report.html",
           "verify_live.py", "history_routes.py", "portwatch_research.json", ".env", "settings.local.json")
$neverLike = @("test_ais*.py", "diag_*.py", "audit*", "*.png", "app2_backup_*.py", "offshore_*", "patch_*",
               "*.xlsx", "*.nc", "*.env")
$neverDir = @("hist_cache", "fuelcast", ".claude", ".git")

$files = @()
foreach ($f in Get-ChildItem -LiteralPath $base -Recurse -File) {
    if ($f.FullName -eq $msg) { continue }
    $rel = $f.FullName.Substring($base.Length + 1)
    $parts = @($rel -split "[\\/]")
    $leaf = $parts[$parts.Length - 1]
    $bad = $never -contains $leaf
    foreach ($pat in $neverLike) { if ($leaf -like $pat) { $bad = $true } }
    if ($parts.Length -gt 1) {
        foreach ($dir in $parts[0..($parts.Length - 2)]) { if ($neverDir -contains $dir) { $bad = $true } }
    }
    if ($bad) { Stop-With ("Refused: " + $rel + " must never be committed. Nothing was changed.") }
    $files += $rel
}
if ($files.Count -eq 0) { Stop-With "The zip holds no files." }

git checkout -- waves_blacksea.json
foreach ($rel in $files) {
    $dst = Join-Path $repo $rel
    $dstDir = Split-Path -Parent $dst
    if (-not (Test-Path -LiteralPath $dstDir)) { New-Item -ItemType Directory -Path $dstDir -Force | Out-Null }
    Copy-Item -LiteralPath (Join-Path $base $rel) -Destination $dst -Force
    Write-Host ("  " + $rel)
}

$gitPaths = @($files | ForEach-Object { $_ -replace "\\", "/" })
git add -- $gitPaths
if ($LASTEXITCODE -ne 0) { Stop-With "git add failed." }
git diff --cached --quiet
if ($LASTEXITCODE -eq 0) {
    Write-Host "These files are already committed as they are." -ForegroundColor Yellow
} else {
    git commit -q -F $msg
    if ($LASTEXITCODE -ne 0) { Stop-With "git commit failed." }
}
Remove-Item -LiteralPath $script:tmp -Recurse -Force
$script:tmp = $null

git fetch -q origin
git rebase --autostash origin/main
if ($LASTEXITCODE -ne 0) { Stop-With "The rebase stopped on a conflict. Run: git rebase --abort   and send me the output." }
git push -q origin master:main
if ($LASTEXITCODE -ne 0) { Stop-With "The push failed. Send me the output." }

Add-Content -LiteralPath $seen -Value $hash
Write-Host ("Pushed: " + (git log -1 --format="%h %s")) -ForegroundColor Green
Write-Host "Render deploys in about 7 minutes; GitHub then runs the checks by itself." -ForegroundColor Green
