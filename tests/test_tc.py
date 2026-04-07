#!/usr/bin/env python3
"""
End-to-end test: two-question conversation that was failing.
Q1: Who is the current PM of Thailand?
Q2: We're in 2026, why did you give a 2024 answer?
"""
import json, urllib.request, time, sys

BASE = "http://127.0.0.1/agent"

def stream_chat(messages, label):
    payload = json.dumps({
        "model": "deepseek-r1-32b",
        "messages": messages,
        "stream": True,
        "temperature": 0.6,
    }).encode()
    req = urllib.request.Request(
        f"{BASE}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    print(f"\n{'='*60}")
    print(f"TEST: {label}")
    print('='*60)
    t0 = time.time()
    full = ""
    tool_calls_seen = []
    think_chars = 0
    content_chars = 0
    searched = []

    with urllib.request.urlopen(req, timeout=300) as resp:
        buf = b""
        for raw in resp:
            buf += raw
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data: "):
                    continue
                p = line[6:].strip()
                if p == "[DONE]":
                    break
                try:
                    d = json.loads(p)
                    tok = d["choices"][0]["delta"].get("content") or ""
                    if tok:
                        full += tok
                except:
                    pass

    elapsed = time.time() - t0

    # Parse what we got
    import re
    think_content = re.findall(r'<think>([\s\S]*?)</think>', full, re.IGNORECASE)
    think_chars = sum(len(t) for t in think_content)
    content_without_think = re.sub(r'<think>[\s\S]*?</think>', '', full, flags=re.IGNORECASE)
    # Find tool calls in output
    tool_banners = re.findall(r'🔍 \*\*(\w+)\*\*.*?`([^`]*)`', content_without_think)

    print(f"Time: {elapsed:.1f}s")
    print(f"Think chars: {think_chars}")
    print(f"Tool calls: {tool_banners}")
    print(f"Final answer (first 400 chars):")
    clean = content_without_think.replace('📋 **Result**', '[RESULT]')
    clean = re.sub(r'---\n\[RESULT\].*?---\n\n', '[...search result...]\n\n', clean, flags=re.DOTALL)
    print(clean[:400])
    return full, tool_banners

# Q1: current PM
history = [{"role": "user", "content": "นายกรัฐมนตรีของประเทศไทยในปัจจุบันชื่ออะไร"}]
ans1, tools1 = stream_chat(history, "Q1: PM of Thailand (should search)")

# Build Q2 with full context
assistant_ans1 = ans1  # keep full answer including think blocks
history.append({"role": "assistant", "content": assistant_ans1})
history.append({"role": "user", "content": "ปัจจุบันคือปี 2026 ทำไมเอานายกปี 2024 มาตอบผม"})

ans2, tools2 = stream_chat(history, "Q2: Correction (should search with better query, NOT literal complaint)")

print("\n" + "="*60)
print("ANALYSIS")
print("="*60)
print(f"Q1 tool calls: {tools1}  (should contain web_search)")
print(f"Q2 tool calls: {tools2}  (should contain web_search with '2026' query, not literal complaint)")

# Check if Q2 searched with a good query (should NOT be the literal complaint text)
ok_q2 = tools2 and not any("ทำไม" in q or "2024 มา" in q for _, q in tools2)
literal_search = any("ทำไม" in q or "เอา" in q for _, q in tools2)
print(f"Q1 searched: {'✓' if tools1 else '✗'}")
print(f"Q2 searched with reformulated query (not literal): {'✓' if ok_q2 else '✗'}")
print(f"Q2 searched with literal complaint text: {'✗ BAD' if literal_search else '✓ Good'}")
