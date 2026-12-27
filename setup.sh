#!/usr/bin/env bash
set -euo pipefail

echo "=== CapCut_Auto_Engine Setup (macOS / Linux) ==="

python3 --version
if [ ! -d ".venv" ]; then
    echo "Creating isolated .venv ..."
    python3 -m venv .venv
fi

.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "[WARNING] Chưa thấy FFmpeg! Cài trên macOS: brew install ffmpeg | Ubuntu: sudo apt install ffmpeg"
else
    ffmpeg -version | head -n 1
fi

echo ""
echo "--- Kiểm tra môi trường ---"
.venv/bin/python cli.py check
echo ""
echo "Nếu muốn clone giọng tiếng Việt offline 0 đồng (VieNeu-TTS), chạy thêm:"
echo "  .venv/bin/pip install -r requirements-tts.txt"
