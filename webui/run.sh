#!/bin/bash
# Launch AutoCEO Web UI
# Usage:
#   ./run.sh          # Real mode (requires API key or Claude Code)
#   MOCK=1 ./run.sh   # Mock mode for UI testing

set -e
cd "$(dirname "$0")"

echo ""
echo "  ╔══════════════════════════════════════╗"
echo "  ║   🏢 AutoCEO Web UI                 ║"
echo "  ║   http://localhost:8765              ║"
echo "  ╚══════════════════════════════════════╝"
echo ""

# Install dependencies if needed
if ! python3 -c "import fastapi" 2>/dev/null; then
    echo "📦 Installing dependencies..."
    pip install fastapi uvicorn websockets 2>/dev/null || pip3 install fastapi uvicorn websockets
fi

if ! python3 -c "import pydantic" 2>/dev/null; then
    pip install pydantic 2>/dev/null || pip3 install pydantic
fi

if [ "${MOCK:-0}" = "1" ]; then
    echo "  🧪 Running in MOCK mode (no LLM calls)"
    echo ""
fi

exec python3 server.py
