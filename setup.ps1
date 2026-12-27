# Setup CapCut_Auto_Engine on Windows (PowerShell)
$ErrorActionPreference = "Stop"

Write-Host "=== CapCut_Auto_Engine Setup (Windows) ===" -ForegroundColor Cyan

# 1. Check Python 3.12+
python --version
if (-not (Test-Path ".venv")) {
    Write-Host "Creating isolated .venv ..."
    python -m venv .venv
}

# 2. Install core offline packages
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Check FFmpeg
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "Chưa thấy FFmpeg trong PATH! Cài nhanh bằng: winget install Gyan.FFmpeg"
} else {
    ffmpeg -version | Select-Object -First 1
}

# 4. Verify environment
Write-Host "`n--- Kiểm tra môi trường ---" -ForegroundColor Green
& .\.venv\Scripts\python.exe cli.py check
Write-Host "`nLưu ý: Nếu muốn clone giọng tiếng Việt offline 0 đồng (VieNeu-TTS), chạy thêm:" -ForegroundColor Yellow
Write-Host "  .\.venv\Scripts\pip.exe install -r requirements-tts.txt"
