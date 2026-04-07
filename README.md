# LLM Stack

Local LLM inference stack with dual-model auto-switching, ReAct research agent, and ChatGPT-like web UI.

Runs **Qwen3-Coder-30B** and **DeepSeek-R1-32B** on a single GPU with automatic model switching, KV cache preservation, and OpenAI-compatible API.

## Features

- **Dual-model auto-switching** — single GPU runs 2 models, switches automatically based on request path
- **KV cache preservation** — model switching doesn't lose context (`--slot-save-path`)
- **Smart model router** — serialized switching with slot-free detection, health monitoring
- **ReAct research agent** — real-time DuckDuckGo + arXiv search, chain-of-thought reasoning
- **Intent classifier** — automatically determines if a query needs web search or direct answer
- **ChatGPT-like UI** — edit messages, retry, copy, syntax highlighting, think blocks, model selector
- **Persistent chat history** — SQLite backend with full conversation management
- **Rate limiting** — nginx rate limiting for Cline/IDE requests (30 req/min per IP)
- **OpenAI-compatible API** — works with Cline, Continue, Open Interpreter out of the box

## Architecture

```
                    ┌─────────────────────────────────┐
                    │       Nginx (Port 80)            │
                    │   Rate limiting + routing        │
                    └─────┬─────┬──────┬──────┬───────┘
                          │     │      │      │
                       /v1/  /research /agent /history
                          │     │      │      │
                    ┌─────┴─────┤      └──────┤
                    │           │             │
              ┌─────▼──────┐        ┌────────▼───────────┐
              │Model Router│        │  Research Agent     │
              │ Port 19000 │        │  Port 19001         │
              │ Auto-switch│        │  ReAct + Web Search │
              └──┬──────┬──┘        └────────────────────┘
                 │      │
          ┌──────▼┐  ┌──▼──────────┐
          │Qwen3  │  │DeepSeek-R1  │
          │:18080 │  │:18081       │
          │65K ctx│  │32K ctx      │
          └───┬───┘  └──────┬──────┘
              └──────┬──────┘
                 NVIDIA GPU
```

## Prerequisites

- Ubuntu 22.04+ / Debian 12+
- NVIDIA GPU with ≥24 GB VRAM (RTX 3090/4090)
- CUDA toolkit + nvidia-driver
- Python 3.10+

## Quick Start

```bash
# 1. Install system packages
sudo apt update
sudo apt install -y build-essential cmake python3-venv python3-pip nginx git curl

# 2. Build llama.cpp
cd ~
git clone https://github.com/ggerganov/llama.cpp.git
cd llama.cpp
cmake -B build -DGGML_CUDA=ON
cmake --build build -j$(nproc) --target llama-server

# 3. Download models
mkdir -p ~/models && cd ~/models
huggingface-cli download Qwen/Qwen3-Coder-30B-A3B-Instruct-GGUF \
    Qwen3-Coder-30B-A3B-Instruct-Q5_K_M.gguf --local-dir .
huggingface-cli download bartowski/DeepSeek-R1-Distill-Qwen-32B-GGUF \
    DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf --local-dir .

# 4. Clone & setup
cd ~
git clone https://github.com/YOUR_USERNAME/llm-stack.git
cd llm-stack
bash scripts/setup.sh

# 5. Verify
bash scripts/doctor.sh
```

## Usage

| URL | Purpose |
|-----|---------|
| `http://YOUR_IP/chat` | Web chat UI |
| `http://YOUR_IP/doctor` | Setup guide & health check |
| `http://YOUR_IP/v1/chat/completions` | OpenAI API → Qwen3-Coder (for Cline/IDE) |
| `http://YOUR_IP/agent/v1/chat/completions` | Research agent (web search + reasoning) |
| `http://YOUR_IP/research/v1/chat/completions` | Direct DeepSeek-R1 access |
| `http://YOUR_IP/status` | Active model & slot status |

### Use with Cline / VS Code

Set your API base URL to:
```
http://YOUR_IP/v1
```
Model name: `qwen3-coder-30b`

### Use with curl

```bash
curl http://YOUR_IP/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen3-coder-30b",
    "messages": [{"role": "user", "content": "Hello!"}],
    "stream": true
  }'
```

## File Structure

```
llm-stack/
├── model-router/
│   ├── router.py              # Smart model switcher (FastAPI)
│   └── requirements.txt
├── research-agent/
│   ├── agent.py               # ReAct agent + history API (FastAPI)
│   └── requirements.txt
├── web/
│   ├── chat.html              # ChatGPT-like chat interface
│   └── doctor.html            # Setup guide & health check page
├── config/
│   ├── nginx/llama-proxy      # Nginx reverse proxy config
│   └── systemd/               # Systemd service files
│       ├── llama-server.service
│       ├── llama-deepseek.service
│       ├── model-router.service
│       └── research-agent.service
├── scripts/
│   ├── setup.sh               # Full auto-setup (run once)
│   └── doctor.sh              # CLI health check
├── tests/
│   ├── test_agent.py          # Agent regression tests
│   └── test_tc.py             # Query reformulation tests
├── .gitignore
└── README.md
```

## Services

| Service | Port | Systemd Unit | Description |
|---------|------|-------------|-------------|
| Qwen3-Coder | 18080 | `llama-server` | Primary coding model (Q5_K_M, 65K ctx) |
| DeepSeek-R1 | 18081 | `llama-deepseek` | Reasoning model (Q4_K_M, 32K ctx, standby) |
| Model Router | 19000 | `model-router` | Smart auto-switch between models |
| Research Agent | 19001 | `research-agent` | ReAct loop + DuckDuckGo + arXiv |
| Nginx | 80 | `nginx` | Reverse proxy + rate limiting |

## Health Check

```bash
# CLI
bash scripts/doctor.sh

# Web
open http://YOUR_IP/doctor
```

## License

MIT
