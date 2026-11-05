"""Probe which Groq models on this account support tool calling and what their per-minute
token budget is. One tiny request per model; prints the x-ratelimit headers Groq returns.

    python -m scripts.probe_groq_models            # all active chat models
    python -m scripts.probe_groq_models llama qwen  # only names containing these substrings

Used on 2026-11-05 to choose a model after telemetry showed gpt-oss-120b's 8k TPM free-tier
limit was the main source of 1-2 minute agent turns.
"""
from __future__ import annotations

import sys
import time

from groq import Groq

from agent import config

SKIP = ("whisper", "guard", "tts", "embedding", "allam", "compound")

TOOL = {
    "type": "function",
    "function": {
        "name": "lookup_employee_profile",
        "description": "Look up an employee by employee_id.",
        "parameters": {"type": "object", "properties": {"employee_id": {"type": "string"}}, "required": ["employee_id"]},
    },
}


def main() -> None:
    filters = [a.lower() for a in sys.argv[1:]]
    client = Groq(api_key=config.GROQ_API_KEY, max_retries=0)
    models = sorted(m.id for m in client.models.list().data if getattr(m, "active", True))
    print(f"{'model':48s} {'tools':6s} {'tpm':>7s} {'rpm':>6s} {'rpd':>7s} {'latency':>8s}  note")
    for mid in models:
        low = mid.lower()
        if any(s in low for s in SKIP) or (filters and not any(f in low for f in filters)):
            continue
        t0 = time.time()
        try:
            raw = client.chat.completions.with_raw_response.create(
                model=mid,
                messages=[{"role": "user", "content": "Look up employee EMP-1001."}],
                tools=[TOOL],
                tool_choice="auto",
                max_tokens=64,
                temperature=0,
            )
            h = raw.headers
            msg = raw.parse().choices[0].message
            called = bool(getattr(msg, "tool_calls", None))
            print(
                f"{mid:48s} {('yes' if called else 'no'):6s} {h.get('x-ratelimit-limit-tokens', '?'):>7s} "
                f"{h.get('x-ratelimit-limit-requests', '?'):>6s} {h.get('x-ratelimit-limit-requests-day', h.get('x-ratelimit-limit-requests', '?')):>7s} "
                f"{time.time() - t0:7.1f}s"
            )
        except Exception as exc:  # 400 = no tool support / deprecated; 429 = throttled right now
            print(f"{mid:48s} {'-':6s} {'':>7s} {'':>6s} {'':>7s} {time.time() - t0:7.1f}s  {type(exc).__name__}: {str(exc)[:90]}")
        time.sleep(1.5)


if __name__ == "__main__":
    main()
