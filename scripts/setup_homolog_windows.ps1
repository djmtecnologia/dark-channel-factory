# ============================================================
# Dark Channel Factory v2.7.6 — Setup Isolado Windows (Python 3.11 64-bit)
# ============================================================
$ErrorActionPreference = "Stop"

Write-Host "[1/5] Validando Python 3.11 64-bit..." -ForegroundColor Cyan
$pyVersion = $null
try {
    $pyVersion = & py -3.11 -c "import sys, struct; bits = struct.calcsize('P')*8; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}-{bits}bit')" 2>$null
} catch {
    $pyVersion = $null
}
if (-not $pyVersion -or ($pyVersion -notmatch "^3\.11\.\d+-64bit$")) {
    Write-Host "[ERRO] Python 3.11 64-bit nao encontrado (obtido: '$pyVersion'). Instale Python 3.11 64-bit antes de continuar." -ForegroundColor Red
    exit 1
}
Write-Host "      Encontrado: Python $pyVersion" -ForegroundColor Green

if (-not (Test-Path ".venv_homolog\Scripts\python.exe")) {
    Write-Host "[2/5] Criando ambiente virtual isolado .venv_homolog (Python 3.11)..." -ForegroundColor Cyan
    & py -3.11 -m venv .venv_homolog
} else {
    Write-Host "[2/5] Ambiente virtual .venv_homolog ja existe." -ForegroundColor Yellow
}

$venvPy = ".\.venv_homolog\Scripts\python.exe"
$venvCheck = & $venvPy -c "import sys, struct; bits = struct.calcsize('P')*8; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}-{bits}bit')"
if ($venvCheck -notmatch "^3\.11\.\d+-64bit$") {
    Write-Host "[ERRO] .venv_homolog nao esta usando Python 3.11 64-bit ($venvCheck). Remova .venv_homolog e execute novamente." -ForegroundColor Red
    exit 1
}

Write-Host "[3/5] Instalando dependencias obrigatorias e pytest em .venv_homolog..." -ForegroundColor Cyan
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install pytest python-dotenv pydantic requests sqlmodel fastapi rich --quiet

Write-Host "[4/5] Criando estrutura isolada homolog_data/..." -ForegroundColor Cyan
$dirs = @("homolog_data", "homolog_data\logs", "homolog_data\credentials", "homolog_data\output", "homolog_data\chrome_profiles")
foreach ($d in $dirs) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}

if (-not (Test-Path ".env.homolog")) {
    Copy-Item ".env.homolog.example" ".env.homolog"
    Write-Host "      Criado .env.homolog a partir de .env.homolog.example" -ForegroundColor Green
}

Write-Host "[5/5] Executando diagnostico Windows em .venv_homolog..." -ForegroundColor Cyan
$env:FACTORY_ENV = "homologation"
& $venvPy scripts\windows_diagnostics.py --mode homologation --env-file .env.homolog --check-network
exit $LASTEXITCODE
