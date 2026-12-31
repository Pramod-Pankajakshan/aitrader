#!/usr/bin/env bash
# start_dashboard.sh — Start the SimpleBot live dashboard + MCP container
# =========================================================================
# Run this on Mint. Dashboard available at:
#   http://localhost:8080        (local)
#   http://<mint-ip>:8080        (LAN — phone, Mac, any device)
#
# To find Mint's LAN IP:  hostname -I | awk '{print $1}'
# To run in background:   nohup ./start_dashboard.sh > dashboard.log 2>&1 &
# =========================================================================

BOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MCP_DIR="$BOT_DIR/llm/mcp"

# ── Install Flask if missing ──────────────────────────────────────────────────
if ! python3 -c "import flask" 2>/dev/null; then
    echo "Installing Flask..."
    pip3 install flask --break-system-packages -q
fi

# ── Start Binance LLM MCP Docker container ───────────────────────────────────
echo ""
echo "🐳 Checking MCP container (Binance LLM MCP)..."

if ! command -v docker-compose &>/dev/null && ! docker compose version &>/dev/null 2>&1; then
    echo "   ⚠  Docker Compose not found — skipping MCP container"
else
    # Check if already running
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -q "binance_llm_mcp\|binance-mcp"; then
        echo "   ✅ MCP container already running"
    else
        echo "   ▶  Starting MCP container..."
        cd "$MCP_DIR" || { echo "   ❌ MCP dir not found: $MCP_DIR"; }
        # Try docker-compose (V1) first, fall back to docker compose (V2 plugin)
        if command -v docker-compose &>/dev/null; then
            docker-compose up -d 2>&1 | sed 's/^/   /'
        else
            docker compose up -d 2>&1 | sed 's/^/   /'
        fi
        # Wait up to 10s for SSE endpoint to be ready
        echo "   ⏳ Waiting for MCP SSE endpoint (port 8002)..."
        for i in $(seq 1 10); do
            if curl -sf http://localhost:8002/sse -o /dev/null --max-time 1 2>/dev/null; then
                echo "   ✅ MCP ready on http://localhost:8002/sse"
                break
            fi
            sleep 1
            if [ "$i" -eq 10 ]; then
                echo "   ⚠  MCP did not respond in 10s — dashboard will start anyway"
                echo "      (chat will work for greetings/RAG; portfolio/buy need MCP)"
            fi
        done
        cd "$BOT_DIR"
    fi
fi

# ── Launch dashboard ──────────────────────────────────────────────────────────
MINT_IP="$(hostname -I | awk '{print $1}')"
echo ""
echo "⚡ Starting SimpleBot Dashboard"
echo "   Local:  http://localhost:8080"
echo "   LAN:    http://$MINT_IP:8080"
echo ""

python3 "$BOT_DIR/bot_server.py" --host 0.0.0.0 --port 8080
