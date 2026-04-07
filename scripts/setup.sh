#!/usr/bin/env bash
# ============================================================================
# LLM Stack — Full Setup Script
# ============================================================================
# Prerequisites:
#   - Ubuntu 22.04+ / Debian 12+
#   - NVIDIA GPU + CUDA toolkit (nvidia-smi must work)
#   - llama.cpp compiled at ~/llama.cpp/build/bin/llama-server
#   - Models downloaded to ~/models/
#
# Usage:
#   bash scripts/setup.sh
#
# What this does:
#   1. Creates Python venvs + installs deps for model-router & research-agent
#   2. Creates KV cache directories
#   3. Installs systemd service files (templated with your $USER and $HOME)
#   4. Sets up sudoers rules for password-less model switching
#   5. Installs nginx config
#   6. Deploys the web chat UI
#   7. Enables and starts all services
# ============================================================================
set -euo pipefail

# ── Config ──────────────────────────────────────────────────────────────────
STACK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LLAMA_BIN="$HOME/llama.cpp/build/bin/llama-server"
MODELS_DIR="$HOME/models"
CACHE_QWEN="$HOME/llama-cache"
CACHE_R1="$HOME/llama-cache-r1"
WEB_DIR="/var/www/llama-chat"
CURRENT_USER="$(whoami)"

# Model files (adjust if you have different quant levels)
QWEN_MODEL="Qwen3-Coder-30B-A3B-Instruct-Q5_K_M.gguf"
DEEPSEEK_MODEL="DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf"

BOLD="\033[1m"
GREEN="\033[32m"
RED="\033[31m"
YELLOW="\033[33m"
RESET="\033[0m"

ok()   { echo -e "  ${GREEN}✓${RESET} $1"; }
fail() { echo -e "  ${RED}✗${RESET} $1"; }
warn() { echo -e "  ${YELLOW}⚠${RESET} $1"; }
step() { echo -e "\n${BOLD}=== $1 ===${RESET}"; }

# ── Pre-flight checks ──────────────────────────────────────────────────────
step "0/8  Pre-flight checks"

if ! command -v nvidia-smi &>/dev/null; then
    fail "nvidia-smi not found — install NVIDIA drivers + CUDA first"
    exit 1
fi
ok "nvidia-smi found"

if [[ ! -x "$LLAMA_BIN" ]]; then
    fail "llama-server not found at $LLAMA_BIN"
    echo "       Build llama.cpp first: cd ~/llama.cpp && cmake -B build -DGGML_CUDA=ON && cmake --build build -j --target llama-server"
    exit 1
fi
ok "llama-server binary found"

if [[ ! -f "$MODELS_DIR/$QWEN_MODEL" ]]; then
    fail "Qwen model not found at $MODELS_DIR/$QWEN_MODEL"
    exit 1
fi
ok "Qwen3-Coder model found"

if [[ ! -f "$MODELS_DIR/$DEEPSEEK_MODEL" ]]; then
    fail "DeepSeek-R1 model not found at $MODELS_DIR/$DEEPSEEK_MODEL"
    exit 1
fi
ok "DeepSeek-R1 model found"

if ! command -v python3 &>/dev/null; then
    fail "python3 not found"
    exit 1
fi
ok "python3 found"

if ! command -v nginx &>/dev/null; then
    warn "nginx not installed — will attempt to install"
    sudo apt-get update -qq && sudo apt-get install -y -qq nginx
fi
ok "nginx found"

# ── 1. Python venvs ────────────────────────────────────────────────────────
step "1/8  Python virtual environments"

for component in model-router research-agent; do
    echo "  Setting up $component..."
    python3 -m venv "$STACK_DIR/$component/venv"
    "$STACK_DIR/$component/venv/bin/pip" install -q --upgrade pip
    "$STACK_DIR/$component/venv/bin/pip" install -q -r "$STACK_DIR/$component/requirements.txt"
    ok "$component venv ready"
done

# ── 2. Cache directories ───────────────────────────────────────────────────
step "2/8  KV cache directories"
mkdir -p "$CACHE_QWEN" "$CACHE_R1"
ok "Created $CACHE_QWEN"
ok "Created $CACHE_R1"

# ── 3. Systemd services (templated) ────────────────────────────────────────
step "3/8  Systemd service files"

install_service() {
    local src="$1"
    local name
    name="$(basename "$src")"
    # Template: replace /home/san-pc with actual $HOME, san-pc with $USER
    sed \
        -e "s|/home/san-pc|$HOME|g" \
        -e "s|User=san-pc|User=$CURRENT_USER|g" \
        -e "s|Group=san-pc|Group=$CURRENT_USER|g" \
        "$src" | sudo tee "/etc/systemd/system/$name" > /dev/null
    ok "$name installed"
}

for svc in "$STACK_DIR"/config/systemd/*.service; do
    install_service "$svc"
done

sudo systemctl daemon-reload
ok "systemd daemon reloaded"

# ── 4. Sudoers rules ───────────────────────────────────────────────────────
step "4/8  Sudoers rules (password-less model switching)"

sudo tee /etc/sudoers.d/model-router > /dev/null << EOF
# Allow $CURRENT_USER to switch LLM services without password
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl stop llama-server
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl start llama-server
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl stop llama-deepseek
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl start llama-deepseek
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl is-active --quiet llama-server
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl is-active --quiet llama-deepseek
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart research-agent
$CURRENT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart model-router
EOF
sudo chmod 440 /etc/sudoers.d/model-router
ok "Sudoers rules installed"

# ── 5. Nginx config ────────────────────────────────────────────────────────
step "5/8  Nginx configuration"

sudo cp "$STACK_DIR/config/nginx/llama-proxy" /etc/nginx/sites-available/llama-proxy
sudo ln -sf /etc/nginx/sites-available/llama-proxy /etc/nginx/sites-enabled/llama-proxy
# Remove default if it exists
sudo rm -f /etc/nginx/sites-enabled/default

if sudo nginx -t 2>/dev/null; then
    ok "Nginx config valid"
else
    fail "Nginx config test FAILED — check /etc/nginx/sites-available/llama-proxy"
    exit 1
fi

# ── 6. Web UI ──────────────────────────────────────────────────────────────
step "6/8  Web chat UI"

sudo mkdir -p "$WEB_DIR"
sudo cp "$STACK_DIR/web/chat.html" "$WEB_DIR/chat.html"
sudo cp "$STACK_DIR/web/doctor.html" "$WEB_DIR/doctor.html" 2>/dev/null || true
ok "Chat UI deployed to $WEB_DIR"

# ── 7. Enable & start services ─────────────────────────────────────────────
step "7/8  Enable & start services"

# Start Qwen (primary model) first
sudo systemctl enable llama-server
sudo systemctl start llama-server
ok "llama-server (Qwen3-Coder) started"

# Wait for Qwen to be ready
echo "  Waiting for Qwen3 to load (this takes ~60s)..."
for i in $(seq 1 60); do
    if curl -sf http://127.0.0.1:18080/health | grep -q '"status":"ok"' 2>/dev/null; then
        ok "Qwen3-Coder ready on port 18080"
        break
    fi
    sleep 2
done

# Model router + research agent
sudo systemctl enable model-router research-agent
sudo systemctl start model-router
sleep 2
sudo systemctl start research-agent
ok "model-router started on port 19000"
ok "research-agent started on port 19001"

# Nginx
sudo systemctl enable nginx
sudo systemctl reload nginx
ok "Nginx reloaded"

# ── 8. Verify ──────────────────────────────────────────────────────────────
step "8/8  Quick verification"

sleep 3

check_endpoint() {
    local name="$1" url="$2"
    if curl -sf "$url" --max-time 5 > /dev/null 2>&1; then
        ok "$name → OK"
    else
        warn "$name → not responding yet (may still be loading)"
    fi
}

check_endpoint "llama-server (Qwen3)" "http://127.0.0.1:18080/health"
check_endpoint "model-router"         "http://127.0.0.1:19000/health"
check_endpoint "research-agent"       "http://127.0.0.1:19001/health"
check_endpoint "Nginx proxy"          "http://127.0.0.1/health"

LOCAL_IP=$(hostname -I | awk '{print $1}')
echo ""
echo -e "${BOLD}${GREEN}🎉 Setup complete!${RESET}"
echo ""
echo "  Chat UI:    http://${LOCAL_IP}/chat"
echo "  Doctor:     http://${LOCAL_IP}/doctor"
echo "  API (code): http://${LOCAL_IP}/v1/chat/completions"
echo "  API (R1):   http://${LOCAL_IP}/agent/v1/chat/completions"
echo "  Status:     http://${LOCAL_IP}/status"
echo ""
echo "  To check health:  bash scripts/doctor.sh"
