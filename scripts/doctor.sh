#!/usr/bin/env bash
# ============================================================================
# LLM Stack — Doctor (Health Check)
# ============================================================================
# Checks all components of the LLM stack and reports status.
# Usage:  bash scripts/doctor.sh
# ============================================================================
set -uo pipefail

BOLD="\033[1m"
GREEN="\033[32m"
RED="\033[31m"
YELLOW="\033[33m"
CYAN="\033[36m"
RESET="\033[0m"

pass=0
fail=0
warn_count=0

check() {
    local name="$1" result="$2" detail="${3:-}"
    if [[ "$result" == "ok" ]]; then
        echo -e "  ${GREEN}✓${RESET} $name ${detail:+— $detail}"
        ((pass++))
    elif [[ "$result" == "warn" ]]; then
        echo -e "  ${YELLOW}⚠${RESET} $name ${detail:+— $detail}"
        ((warn_count++))
    else
        echo -e "  ${RED}✗${RESET} $name ${detail:+— $detail}"
        ((fail++))
    fi
}

echo -e "${BOLD}${CYAN}╔══════════════════════════════════════════════════╗${RESET}"
echo -e "${BOLD}${CYAN}║          LLM Stack — Doctor Health Check        ║${RESET}"
echo -e "${BOLD}${CYAN}╚══════════════════════════════════════════════════╝${RESET}"

# ── System ──────────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ System ]${RESET}"

gpu_info=""
if command -v nvidia-smi &>/dev/null; then
    gpu_info=$(nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | head -1)
fi

if [[ -n "$gpu_info" ]]; then
    check "GPU" "ok" "NVIDIA — $gpu_info"
elif command -v rocminfo &>/dev/null; then
    gpu_info=$(rocminfo 2>/dev/null | awk '/Marketing Name:/ && /Radeon/ {sub(/^[^:]*:[[:space:]]*/, ""); print; exit}')
    if [[ -n "$gpu_info" ]]; then
        check "GPU" "ok" "AMD ROCm — $gpu_info"
    else
        check "GPU" "fail" "rocminfo found no Radeon GPU"
    fi
else
    check "GPU" "fail" "no working NVIDIA or AMD ROCm tools found"
fi

if command -v python3 &>/dev/null; then
    py_ver=$(python3 --version 2>&1)
    check "Python" "ok" "$py_ver"
else
    check "Python" "fail" "python3 not found"
fi

if [[ -x "$HOME/llama.cpp/build/bin/llama-server" ]]; then
    check "llama-server binary" "ok" "$HOME/llama.cpp/build/bin/llama-server"
else
    check "llama-server binary" "fail" "not found at ~/llama.cpp/build/bin/llama-server"
fi

# ── Models ──────────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Models ]${RESET}"

for model_file in \
    "$HOME/models/Qwen3-Coder-30B-A3B-Instruct-Q5_K_M.gguf" \
    "$HOME/models/DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf"; do
    name=$(basename "$model_file")
    if [[ -f "$model_file" ]]; then
        size=$(du -h "$model_file" | awk '{print $1}')
        check "$name" "ok" "$size"
    else
        check "$name" "fail" "not found"
    fi
done

# ── Services ────────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Services ]${RESET}"

for svc in llama-server llama-deepseek model-router research-agent nginx; do
    status=$(systemctl is-active "$svc" 2>/dev/null) || true
    status="${status:-unknown}"
    if [[ "$status" == "active" ]]; then
        check "$svc" "ok" "active"
    elif [[ "$status" == "inactive" && "$svc" == "llama-deepseek" ]]; then
        check "$svc" "warn" "inactive (standby — normal when Qwen is active)"
    else
        check "$svc" "fail" "$status"
    fi
done

# ── Endpoints ───────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Endpoints ]${RESET}"

check_endpoint() {
    local name="$1" url="$2" expect="${3:-}"
    local resp
    resp=$(curl -sf "$url" --max-time 5 2>/dev/null) || resp=""
    if [[ -n "$resp" ]]; then
        if [[ -n "$expect" ]]; then
            if echo "$resp" | grep -q "$expect"; then
                check "$name" "ok" "$url"
            else
                check "$name" "warn" "responding but unexpected content"
            fi
        else
            check "$name" "ok" "$url"
        fi
    else
        check "$name" "fail" "$url — no response"
    fi
}

check_endpoint "llama-server (Qwen3)"  "http://127.0.0.1:18080/health" '"status"'
check_endpoint "model-router"          "http://127.0.0.1:19000/health" '"status"'
check_endpoint "research-agent"        "http://127.0.0.1:19001/health" '"status"'
check_endpoint "Nginx → /health"       "http://127.0.0.1/health"       '"status"'
check_endpoint "Nginx → /status"       "http://127.0.0.1/status"       '"active_model"'

# ── Nginx config ────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Nginx Config ]${RESET}"

if sudo nginx -t 2>/dev/null; then
    check "nginx config syntax" "ok"
else
    check "nginx config syntax" "fail"
fi

if [[ -L /etc/nginx/sites-enabled/llama-proxy ]]; then
    check "llama-proxy symlink" "ok"
else
    check "llama-proxy symlink" "fail" "not enabled in sites-enabled"
fi

# ── Web UI ──────────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Web UI ]${RESET}"

if [[ -f /var/www/llama-chat/chat.html ]]; then
    check "chat.html" "ok" "/var/www/llama-chat/chat.html"
else
    check "chat.html" "fail" "not deployed"
fi

resp_code=$(curl -sf -o /dev/null -w "%{http_code}" "http://127.0.0.1/chat" --max-time 5 2>/dev/null || echo "000")
if [[ "$resp_code" == "200" ]]; then
    check "http://localhost/chat" "ok" "HTTP $resp_code"
else
    check "http://localhost/chat" "fail" "HTTP $resp_code"
fi

# ── Python Dependencies ────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Python Venvs ]${RESET}"

STACK_DIR="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)" || STACK_DIR="$HOME/llm-stack"

for component in model-router research-agent; do
    venv_pip="$STACK_DIR/$component/venv/bin/pip"
    if [[ -x "$venv_pip" ]]; then
        check "$component venv" "ok"
    else
        # Check original location too
        alt_pip="$HOME/$component/venv/bin/pip"
        if [[ -x "$alt_pip" ]]; then
            check "$component venv" "ok" "(at $HOME/$component)"
        else
            check "$component venv" "fail" "venv not created — run: python3 -m venv $component/venv"
        fi
    fi
done

# ── Sudoers ─────────────────────────────────────────────────────────────────
echo -e "\n${BOLD}[ Sudoers ]${RESET}"

if [[ -f /etc/sudoers.d/model-router ]]; then
    check "model-router sudoers" "ok"
else
    check "model-router sudoers" "fail" "not configured — model switching won't work"
fi

# ── Summary ─────────────────────────────────────────────────────────────────
total=$((pass + fail + warn_count))
echo ""
echo -e "${BOLD}─────────────────────────────────────────────────${RESET}"
if [[ $fail -eq 0 ]]; then
    echo -e "${GREEN}${BOLD}  All checks passed!  ${pass}/${total} OK${RESET}${warn_count:+, ${YELLOW}${warn_count} warnings${RESET}}"
else
    echo -e "${RED}${BOLD}  ${fail} FAILED${RESET}, ${GREEN}${pass} passed${RESET}${warn_count:+, ${YELLOW}${warn_count} warnings${RESET}}  (total: ${total})"
fi
echo -e "${BOLD}─────────────────────────────────────────────────${RESET}"

LOCAL_IP=$(hostname -I | awk '{print $1}')
echo ""
echo "  Chat:    http://${LOCAL_IP}/chat"
echo "  Doctor:  http://${LOCAL_IP}/doctor"
echo "  Status:  http://${LOCAL_IP}/status"
echo ""

exit $fail
