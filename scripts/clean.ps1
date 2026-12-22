# Remove everything that can be regenerated, leaving only source (~4 MB).
#   scripts\clean.ps1          dependencies + caches
#   scripts\clean.ps1 -All     also the built UI and local data (lb_data)
param([switch]$All)
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$targets = @(".venv", "apps\web\node_modules", "apps\api\.pytest_cache", "apps\api\build", "apps\api\litebricks.egg-info")
if ($All) { $targets += @("apps\api\litebricks\ui\static", "lb_data", "apps\api\lb_data") }

foreach ($t in $targets) {
    if (Test-Path $t) {
        cmd /c "rmdir /s /q `"$t`""        # handles long Windows paths in node_modules
        Write-Host "removed $t"
    }
}
Get-ChildItem -Recurse -Force -Directory -Filter __pycache__ -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-Item -Recurse -Force $_.FullName }

$mb = [math]::Round(((Get-ChildItem -Recurse -Force -File | Measure-Object Length -Sum).Sum) / 1MB, 2)
Write-Host "project size now: $mb MB"
if ($All) { Write-Host "NOTE: -All removed lb_data. Back up lb_data\secret.key and lb_data\metastore.db first if they hold real data." }
