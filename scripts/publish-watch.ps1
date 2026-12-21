$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONUTF8 = "1"
python scripts/watch.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }
python scripts/build_app.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }
node tests/regwatch.mjs
if ($LASTEXITCODE) { exit $LASTEXITCODE }
npx.cmd --yes vercel deploy --prod --yes --archive=tgz
exit $LASTEXITCODE
