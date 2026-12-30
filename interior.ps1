$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:INTERIOR_STUDIO_ROOT = $Root
$env:MI_DEFAULT_VARIANT = "scalar_rgb"
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPy) {
    & $VenvPy (Join-Path $Root "tools\interior.py") @args
} else {
    python (Join-Path $Root "tools\interior.py") @args
}
exit $LASTEXITCODE
