#!/usr/bin/env python3
"""
Automated test for research-agent classifier + response quality.
Tests 4 cases and prints pass/fail with key metrics.
"""
import json, re, sys, time
import urllib.request, urllib.error

BASE = "http://127.0.0.1:19001"

CASES = [
    {
        "id": "T1_search_thai",
        "desc": "Thai current-events query → expect: search + Thai answer",
        "messages": [{"role": "user", "content": "นายกรัฐมนตรีประเทศไทยปัจจุบันชื่ออะไร"}],
        "expect_search": True,
        "expect_lang":   "th",
        "timeout":       90,
    },
    {
        "id": "T2_followup",
        "desc": "Follow-up summary → expect: NO search, Thai answer",
        "messages": [
            {"role": "user",      "content": "อธิบายเรื่อง Python list comprehension"},
            {"role": "assistant", "content": "List comprehension เป็น syntax สั้นๆสำหรับสร้าง list ใน Python เช่น [x*2 for x in range(10)]"},
            {"role": "user",      "content": "สรุปสั้นๆอีกครั้ง"},
        ],
        "expect_search": False,
        "expect_lang":   "th",
        "timeout":       45,
    },
    {
        "id": "T3_direct_code",
        "desc": "Coding question → expect: NO search, direct answer",
        "messages": [{"role": "user", "content": "เขียน Python function ที่รับ list แล้ว return ค่า median"}],
        "expect_search": False,
        "expect_lang":   "th",
        "timeout":       60,
    },
    {
        "id": "T4_search_english",
        "desc": "English current-events query → expect: search + English answer",
        "messages": [{"role": "user", "content": "Who is the current Prime Minister of Thailand in 2026?"}],
        "expect_search": True,
        "expect_lang":   "en",
        "timeout":       90,
    },
]

def stream_response(messages, timeout=90):
    """Call /v1/chat/completions (agent mode) and collect full streamed text."""
    body = json.dumps({
        "model": "deepseek-r1-32b",
        "messages": messages,
        "stream": True,
        "temperature": 0.6,
    }).encode()
    req = urllib.request.Request(
        f"{BASE}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    full = ""
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            buf = b""
            for chunk in resp:
                buf += chunk
                lines = buf.split(b"\n")
                buf = lines[-1]
                for line in lines[:-1]:
                    line = line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        delta = json.loads(payload)["choices"][0]["delta"].get("content", "")
                        full += delta
                    except Exception:
                        pass
    except Exception as e:
        full += f"\n[ERROR: {e}]"
    elapsed = time.time() - t0
    return full, elapsed

def check_thai(text):
    clean = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE)
    clean = re.sub(r"```[\s\S]*?```", "", clean)
    # Check final answer part only
    final_match = re.search(r"Final Answer:\s*([\s\S]+)", clean, re.IGNORECASE)
    section = final_match.group(1) if final_match else clean
    # Count Thai vs Latin chars
    thai_chars = len(re.findall(r"[\u0e00-\u0e7f]", section))
    latin_words = len(re.findall(r"\b[a-zA-Z]{4,}\b", section))
    return thai_chars, latin_words

def check_html(text):
    return bool(re.search(r"<a\s+href|target=\"_blank\"|</a>", text))

results = []
for case in CASES:
    print(f"\n{'='*60}")
    print(f"[{case['id']}] {case['desc']}")
    print(f"{'='*60}")

    t0 = time.time()
    full, elapsed = stream_response(case["messages"], case["timeout"])
    elapsed = time.time() - t0

    # Checks
    has_search  = "web_search" in full
    has_html    = check_html(full)
    thai_chars, latin_words = check_thai(full)
    lang_detected = "th" if thai_chars > (latin_words * 3) else "en"

    search_ok = (has_search == case["expect_search"])
    lang_ok   = (lang_detected == case["expect_lang"])
    html_ok   = not has_html
    no_loop   = full.count("Please continue") < 3

    passed = search_ok and lang_ok and html_ok and no_loop

    print(f"Time: {elapsed:.1f}s")
    print(f"Search triggered: {has_search}  (expected:{case['expect_search']})  {'✓' if search_ok else '✗'}")
    print(f"Language: {lang_detected}  (expected:{case['expect_lang']})  {'✓' if lang_ok else '✗'}  [Thai chars:{thai_chars} Latin words:{latin_words}]")
    print(f"No HTML tags: {'✓' if html_ok else '✗ HTML FOUND'}")
    print(f"No loop: {'✓' if no_loop else '✗ LOOP DETECTED'}")
    print(f"Result: {'PASS ✓' if passed else 'FAIL ✗'}")

    # Show last 500 chars of response
    clean_preview = re.sub(r"<think>[\s\S]*?</think>", "[thinking...]", full)
    print(f"\n--- Response preview (last 500 chars) ---")
    print(clean_preview[-500:])

    results.append({"id": case["id"], "passed": passed})

print(f"\n{'='*60}")
print("SUMMARY")
print(f"{'='*60}")
for r in results:
    print(f"  {'PASS ✓' if r['passed'] else 'FAIL ✗'}  {r['id']}")
passed_count = sum(1 for r in results if r["passed"])
print(f"\n{passed_count}/{len(results)} tests passed")
sys.exit(0 if passed_count == len(results) else 1)
