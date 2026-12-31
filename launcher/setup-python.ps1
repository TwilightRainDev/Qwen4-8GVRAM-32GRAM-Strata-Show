# Rebuild bench\venv-win on this PC when it is missing or its base Python is not here.
# The venv is never copied between PCs: this script asks the local py launcher or PATH
# for Python 3.11-3.13, creates the venv, and installs bench\strata-terminal\requirements.txt.
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Venv = Join-Path $Root "bench\venv-win"
$Cfg  = Join-Path $Venv "pyvenv.cfg"
$Req  = Join-Path $Root "bench\strata-terminal\requirements.txt"

function Get-BasePython {
    if (-not (Test-Path $Cfg)) { return $null }
    $line = Get-Content $Cfg -Encoding UTF8 | Where-Object { $_ -match '^\s*executable\s*=' } | Select-Object -First 1
    if (-not $line) { return $null }
    $path = ($line -replace '^\s*executable\s*=\s*', '').Trim()
    if ($path -and (Test-Path $path)) { return $path }
    return $null
}

if (Get-BasePython) {
    Write-Host "venv 已指向本机可用的 Python，无需重建。"
    Write-Host ("要重建就删掉 " + $Venv + " 后再运行本脚本。")
    exit 0
}

$candidates = @(
    @("py", "-3.12"),
    @("py", "-3.11"),
    @("py", "-3.13"),
    @("python")
)
$py = $null
foreach ($c in $candidates) {
    $exe = $c[0]
    $pre = @($c | Select-Object -Skip 1)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    $ver = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not ($ver -match '^3\.(\d+)$')) { continue }
    $minor = [int]$Matches[1]
    if ($minor -ge 11 -and $minor -le 13) {
        $py = @{ Exe = $exe; Pre = $pre; Ver = ($ver.Trim()) }
        break
    }
}
if (-not $py) {
    Write-Host "找不到 Python 3.11/3.12/3.13。请先安装一个（建议 3.12），再运行本脚本。" -ForegroundColor Red
    exit 1
}

if (Test-Path $Venv) {
    Write-Host "现有 venv 指向的 Python 不在这台机器上，先删掉重建..."
    Remove-Item -Recurse -Force $Venv
}

Write-Host ("用 Python " + $py.Ver + " 创建 " + $Venv + " ...")
& $py.Exe @($py.Pre) -m venv $Venv
if ($LASTEXITCODE -ne 0) { Write-Host "创建 venv 失败。" -ForegroundColor Red; exit 1 }

Write-Host "安装 bench\strata-terminal\requirements.txt 里的包（需要联网）..."
& (Join-Path $Venv "Scripts\python.exe") -m pip install --disable-pip-version-check -r $Req
if ($LASTEXITCODE -ne 0) { Write-Host "安装依赖失败。" -ForegroundColor Red; exit 1 }

Write-Host "venv 已就绪。" -ForegroundColor Green
exit 0
