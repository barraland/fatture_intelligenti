# rebuild.ps1
# Rebuilda FatturaSmart.exe da zero.
# Uso: .\rebuild.ps1

$ErrorActionPreference = "Stop"

Write-Host "=== FatturaSmart Build Script ===" -ForegroundColor Cyan
Write-Host ""

# 1. Sblocca esecuzione script per questa sessione
Write-Host "[1/4] Sblocco execution policy per la sessione..." -ForegroundColor Yellow
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force

# 2. Verifica esistenza venv
$venvPath = ".\.venv\Scripts\Activate.ps1"
if (-not (Test-Path $venvPath)) {
    Write-Host "ERRORE: venv non trovato in .\.venv\" -ForegroundColor Red
    Write-Host "Creane uno con: py -3.10 -m venv .venv" -ForegroundColor Red
    exit 1
}

# 3. Attiva venv
Write-Host "[2/4] Attivazione venv..." -ForegroundColor Yellow
& $venvPath

# 4. Verifica Python version
$pyVersion = python --version 2>&1
Write-Host "       Python attivo: $pyVersion" -ForegroundColor Gray

# 5. Verifica pywebview installato
Write-Host "[3/4] Verifica dipendenze..." -ForegroundColor Yellow
$pywebviewCheck = python -c "import webview; print('OK')" 2>&1
if ($pywebviewCheck -notmatch "OK") {
    Write-Host "ERRORE: pywebview non installato nel venv." -ForegroundColor Red
    Write-Host "Esegui: pip install -r requirements.txt" -ForegroundColor Red
    exit 1
}
Write-Host "       Dipendenze OK" -ForegroundColor Gray

# 6. Pulisci output precedente
Write-Host "[4/4] Pulizia output precedente..." -ForegroundColor Yellow
if (Test-Path ".\build") { Remove-Item -Recurse -Force ".\build" }
if (Test-Path ".\dist") { Remove-Item -Recurse -Force ".\dist" }

# 7. Lancia build
Write-Host ""
Write-Host "=== Avvio build PyInstaller ===" -ForegroundColor Cyan
Write-Host ""
python build_windows.py

if ($LASTEXITCODE -eq 0) {
    Write-Host ""
    Write-Host "=== BUILD COMPLETATO ===" -ForegroundColor Green
    
    $exePath = ".\dist\FatturaSmart.exe"
    if (Test-Path $exePath) {
        $sizeMB = [math]::Round((Get-Item $exePath).Length / 1MB, 1)
        Write-Host "Output: $exePath ($sizeMB MB)" -ForegroundColor Green
    }
} else {
    Write-Host ""
    Write-Host "=== BUILD FALLITO ===" -ForegroundColor Red
    Write-Host "Exit code: $LASTEXITCODE" -ForegroundColor Red
    exit $LASTEXITCODE
}