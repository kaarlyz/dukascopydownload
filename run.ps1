$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunPy = Join-Path $ScriptDir "run.py"
if (Get-Command py -ErrorAction SilentlyContinue) {
  & py -3 $RunPy @args
  exit $LASTEXITCODE
}
if (Get-Command python -ErrorAction SilentlyContinue) {
  & python $RunPy @args
  exit $LASTEXITCODE
}
Write-Error "Python 3.10+ is required."
exit 1
