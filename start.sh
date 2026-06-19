#!/bin/bash
# Meeting Insight — 一鍵啟動腳本
# 用法: ./start.sh [port]

set -e
cd "$(dirname "$0")"

PORT="${1:-8550}"

# Check venv
if [ ! -d ".venv" ]; then
    echo "建立虛擬環境..."
    python3 -m venv .venv
fi

source .venv/bin/activate

# Check dependencies
if ! python -c "import fastapi" 2>/dev/null; then
    echo "安裝依賴..."
    pip install -r requirements.txt
    pip install fastapi uvicorn python-multipart
fi

# Ensure data dirs
mkdir -p data/input data/intermediate data/output data/meetings

echo ""
echo "  Meeting Insight"
echo "  http://127.0.0.1:${PORT}"
echo ""
echo "  按 Ctrl+C 停止"
echo ""

python web/server.py
