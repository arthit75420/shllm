#!/usr/bin/env python3
"""
Model Router for llama.cpp
Routes requests between Qwen3-Coder-30B (/v1/) and DeepSeek-R1-32B (/research/)
based on X-Model-Preference header set by nginx.

Handles:
- Model switching with serialized lock (no concurrent switches)
- Waits for active model's slot to be free before switching (SAFE mode)
- KV cache preserved automatically via --slot-save-path on each service
- Streaming (SSE) and non-streaming proxy
"""

import asyncio
import json
import subprocess
import time
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, Response

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model registry
# ---------------------------------------------------------------------------
MODELS: dict[str, dict] = {
    "qwen3-coder-30b": {
        "service":      "llama-server",
        "port":         18080,
        "load_timeout": 120,
        "aliases":      ["qwen3-coder-30b", "qwen3", "coder"],
    },
    "deepseek-r1-32b": {
        "service":      "llama-deepseek",
        "port":         18081,
        "load_timeout": 180,
        "aliases":      ["deepseek-r1-32b", "deepseek", "research", "r1"],
    },
}

DEFAULT_MODEL = "qwen3-coder-30b"

# canonical-name lookup from any alias
ALIAS_MAP: dict[str, str] = {}
for _name, _cfg in MODELS.items():
    for _alias in _cfg["aliases"]:
        ALIAS_MAP[_alias.lower()] = _name

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------
active_model: str = DEFAULT_MODEL
switch_lock = asyncio.Lock()

# ---------------------------------------------------------------------------
# Systemd helpers
# ---------------------------------------------------------------------------

def run_systemctl(action: str, service: str) -> bool:
    try:
        subprocess.run(
            ["sudo", "/usr/bin/systemctl", action, service],
            check=True, capture_output=True, timeout=30,
        )
        logger.info(f"systemctl {action} {service}: OK")
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        logger.error(f"systemctl {action} {service}: FAILED — {e}")
        return False


def service_is_active(service: str) -> bool:
    try:
        result = subprocess.run(
            ["sudo", "/usr/bin/systemctl", "is-active", "--quiet", service],
            timeout=5,
        )
        return result.returncode == 0
    except Exception:
        return False

# ---------------------------------------------------------------------------
# Async wait helpers
# ---------------------------------------------------------------------------

async def wait_for_slot_free(port: int, timeout: int = 600) -> bool:
    """Poll /slots until all slots report is_processing=False."""
    async with httpx.AsyncClient() as client:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                resp = await client.get(f"http://127.0.0.1:{port}/slots", timeout=5.0)
                if resp.status_code == 200:
                    slots = resp.json()
                    if all(not s.get("is_processing", False) for s in slots):
                        logger.info(f"[port {port}] all slots are free")
                        return True
            except Exception:
                pass
            await asyncio.sleep(2)
    logger.warning(f"[port {port}] timeout waiting for free slot")
    return False


async def wait_for_ready(port: int, timeout: int = 180) -> bool:
    """Poll /health until status=ok."""
    async with httpx.AsyncClient() as client:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                resp = await client.get(f"http://127.0.0.1:{port}/health", timeout=5.0)
                if resp.status_code == 200 and resp.json().get("status") == "ok":
                    logger.info(f"[port {port}] ready")
                    return True
            except Exception:
                pass
            await asyncio.sleep(3)
    logger.error(f"[port {port}] did not become ready within {timeout}s")
    return False


async def backend_is_ready(port: int) -> bool:
    """Return whether the selected inference server is ready to accept requests."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(f"http://127.0.0.1:{port}/health")
        payload = response.json()
        return response.status_code == 200 and isinstance(payload, dict) and payload.get("status") == "ok"
    except (httpx.RequestError, ValueError):
        return False

# ---------------------------------------------------------------------------
# Model switching
# ---------------------------------------------------------------------------

async def switch_to(model_name: str) -> bool:
    """Switch active model. Caller MUST hold switch_lock."""
    global active_model

    if active_model == model_name:
        return True

    logger.info(f"=== SWITCH: {active_model} → {model_name} ===")
    current_cfg = MODELS[active_model]
    target_cfg  = MODELS[model_name]

    # 1. Wait for current model to finish (SAFE mode)
    logger.info(f"Waiting for {active_model} to finish current request...")
    await wait_for_slot_free(current_cfg["port"], timeout=600)

    # 2. Stop current model
    if not run_systemctl("stop", current_cfg["service"]):
        logger.error("Failed to stop current service — aborting switch")
        return False

    await asyncio.sleep(3)   # allow GPU VRAM to be released

    # 3. Start target model
    if not run_systemctl("start", target_cfg["service"]):
        logger.error("Failed to start target service — recovering")
        run_systemctl("start", current_cfg["service"])
        await wait_for_ready(current_cfg["port"], current_cfg["load_timeout"])
        return False

    # 4. Wait for target to be ready
    if not await wait_for_ready(target_cfg["port"], target_cfg["load_timeout"]):
        logger.error("Target never became ready — recovering")
        run_systemctl("stop",  target_cfg["service"])
        run_systemctl("start", current_cfg["service"])
        await wait_for_ready(current_cfg["port"], current_cfg["load_timeout"])
        return False

    active_model = model_name
    logger.info(f"=== SWITCHED to {model_name} ===")
    return True

# ---------------------------------------------------------------------------
# Request model resolution
# ---------------------------------------------------------------------------

def resolve_model(header_pref: str | None, body_bytes: bytes) -> str:
    # 1. Trust nginx X-Model-Preference header (set from URL path)
    if header_pref:
        canonical = ALIAS_MAP.get(header_pref.lower())
        if canonical:
            return canonical

    # 2. Fallback: model field in JSON body
    if body_bytes:
        try:
            data = json.loads(body_bytes)
            model_field = str(data.get("model", "")).lower()
            canonical = ALIAS_MAP.get(model_field)
            if canonical:
                return canonical
        except Exception:
            pass

    return DEFAULT_MODEL

# ---------------------------------------------------------------------------
# App lifecycle
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    global active_model
    # Detect which model is currently running at startup
    for name, cfg in MODELS.items():
        if service_is_active(cfg["service"]):
            logger.info(f"Startup: detected active model = {name}")
            active_model = name
            break
    else:
        logger.warning("Startup: no model service detected as active")
    yield

app = FastAPI(lifespan=lifespan)

# ---------------------------------------------------------------------------
# Proxy helpers
# ---------------------------------------------------------------------------

STRIP_REQ_HEADERS  = {"host", "content-length", "transfer-encoding"}
STRIP_RESP_HEADERS = {"transfer-encoding", "content-encoding", "content-length"}


def build_forward_headers(request: Request) -> dict[str, str]:
    return {
        k: v for k, v in request.headers.items()
        if k.lower() not in STRIP_REQ_HEADERS
    }

# ---------------------------------------------------------------------------
# Main proxy route  —  handles /v1/* (from Cline) and /v1/* (from /research/)
# ---------------------------------------------------------------------------

@app.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def llm_proxy(request: Request, path: str):
    body = await request.body()

    header_pref = request.headers.get("X-Model-Preference")
    requested   = resolve_model(header_pref, body if request.method == "POST" else b"")

    # Switch model if needed (serialized — no concurrent switches)
    if active_model != requested or switch_lock.locked():
        async with switch_lock:
            ok = await switch_to(requested)
            if not ok:
                return Response(
                    content='{"error":{"message":"Model switch failed","type":"server_error","code":503}}',
                    status_code=503,
                    media_type="application/json",
                )

    port = MODELS[requested]["port"]

    if not await backend_is_ready(port):
        logger.error(f"[port {port}] inference backend unavailable; refusing CPU fallback")
        return Response(
            content='{"error":{"message":"GPU inference backend is unavailable or not ready; CPU fallback is disabled.","type":"server_error","code":503}}',
            status_code=503,
            media_type="application/json",
        )

    # Build target URL (preserve query string)
    query = str(request.url.query)
    target_url = f"http://127.0.0.1:{port}/v1/{path}"
    if query:
        target_url += f"?{query}"

    fwd_headers = build_forward_headers(request)

    # Detect streaming
    is_stream = False
    if body:
        try:
            is_stream = bool(json.loads(body).get("stream", False))
        except Exception:
            pass

    if is_stream:
        async def stream_gen():
            async with httpx.AsyncClient(timeout=httpx.Timeout(3600.0)) as client:
                async with client.stream(
                    request.method, target_url,
                    headers=fwd_headers, content=body,
                ) as resp:
                    async for chunk in resp.aiter_bytes(chunk_size=512):
                        yield chunk

        return StreamingResponse(
            stream_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async with httpx.AsyncClient(timeout=httpx.Timeout(3600.0)) as client:
        resp = await client.request(
            request.method, target_url,
            headers=fwd_headers, content=body,
        )

    resp_headers = {
        k: v for k, v in resp.headers.items()
        if k.lower() not in STRIP_RESP_HEADERS
    }
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=resp_headers,
    )

# ---------------------------------------------------------------------------
# Monitoring endpoints  —  forward to whichever model is active
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    port = MODELS[active_model]["port"]
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"http://127.0.0.1:{port}/health")
            return {"status": resp.json().get("status", "unknown"), "active_model": active_model}
    except Exception:
        return {"status": "error", "active_model": active_model}


@app.get("/slots")
async def slots():
    port = MODELS[active_model]["port"]
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"http://127.0.0.1:{port}/slots")
            return resp.json()
    except Exception:
        return []


@app.get("/status")
async def status():
    port = MODELS[active_model]["port"]
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            s = await client.get(f"http://127.0.0.1:{port}/slots", timeout=5.0)
            slots_data = s.json()
    except Exception:
        slots_data = []
    return {
        "active_model": active_model,
        "port":         port,
        "switching":    switch_lock.locked(),
        "slots":        slots_data,
    }
