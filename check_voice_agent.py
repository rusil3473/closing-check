"""Check a voice agent against the contract in docs/VOICE_AGENT.md before plugging it in.

Usage:
    python check_voice_agent.py http://127.0.0.1:9000/speak
    python check_voice_agent.py http://127.0.0.1:9000/speak --save out    # also writes out-copilot.*, out-supplier.*

Sends one real line per role, the way the app does, and reports status, audio type, size and time.
Exit code 0 when both roles pass.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

# Lines the app really says, one per role.
SAMPLES = {
    "copilot": "Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?",
    "supplier": "I've just checked our warehouse. We only have 120 metric tons available.",
}
PLAYABLE = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav", "audio/x-wav": "wav",
            "audio/wave": "wav", "audio/ogg": "ogg", "audio/webm": "webm", "audio/aac": "aac", "audio/mp4": "m4a"}
SLOW_SECONDS = 2.0
TIMEOUT_SECONDS = 15.0  # the app's HttpVoice gives up after this


def check(url: str, *, save: str | None = None, client: httpx.Client | None = None) -> tuple[bool, list[str]]:
    lines: list[str] = []
    ok_all = True
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
    try:
        for role, text in SAMPLES.items():
            start = time.perf_counter()
            try:
                resp = client.post(url, json={"text": text, "role": role})
            except httpx.HTTPError as exc:
                lines.append(f"FAIL {role}: request failed ({type(exc).__name__})")
                ok_all = False
                continue
            took = time.perf_counter() - start
            mime = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            size = len(resp.content)
            if not 200 <= resp.status_code < 300:
                lines.append(f"FAIL {role}: HTTP {resp.status_code}")
                ok_all = False
                continue
            if size == 0:
                lines.append(f"FAIL {role}: empty body")
                ok_all = False
                continue
            if mime not in PLAYABLE:
                lines.append(f"FAIL {role}: content-type {mime or '(none)'} is not one the browser can play "
                             f"(use one of: {', '.join(sorted(set(PLAYABLE)))})")
                ok_all = False
                continue
            status = "WARN" if took > SLOW_SECONDS else "OK  "
            note = f" (slower than {SLOW_SECONDS:.0f}s: the call will feel laggy)" if took > SLOW_SECONDS else ""
            lines.append(f"{status} {role}: {mime}, {size} bytes, {took:.2f}s{note}")
            if save:
                out = Path(f"{save}-{role}.{PLAYABLE[mime]}")
                out.write_bytes(resp.content)
                lines.append(f"     saved {out}")
    finally:
        if own:
            client.close()
    return ok_all, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a voice agent against the Closing Check voice contract.")
    parser.add_argument("url", help="the voice agent's endpoint, e.g. http://127.0.0.1:9000/speak")
    parser.add_argument("--save", metavar="PREFIX", help="write the returned audio to PREFIX-<role>.<ext>")
    args = parser.parse_args(argv)
    ok, lines = check(args.url, save=args.save)
    print("\n".join(lines))
    if ok:
        print(f"Passed. To use it: set VOICE_PROVIDER=http and VOICE_URL={args.url} in .env, then restart.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
