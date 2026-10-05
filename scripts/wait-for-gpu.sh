#!/usr/bin/env bash
set -euo pipefail

LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-/home/san-pc/llama.cpp/build-rocm/bin/llama-server}"

if [[ ! -x "$LLAMA_SERVER_BIN" ]]; then
    echo "GPU preflight failed: llama-server binary not executable: $LLAMA_SERVER_BIN" >&2
    exit 1
fi

if ! devices=$("$LLAMA_SERVER_BIN" --list-devices 2>&1); then
    echo "GPU preflight failed: llama.cpp could not enumerate GPU devices" >&2
    printf '%s\n' "$devices" >&2
    exit 1
fi

if ! grep -Eq '^[[:space:]]*ROCm[0-9]+:.*Radeon' <<<"$devices"; then
    echo "GPU preflight failed: no ROCm Radeon device available; CPU fallback is disabled" >&2
    printf '%s\n' "$devices" >&2
    exit 1
fi

grep -E '^[[:space:]]*ROCm[0-9]+:.*Radeon' <<<"$devices"