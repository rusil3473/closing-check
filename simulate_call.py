"""Test the whole phone path with no Twilio account.

Plays Twilio's part of a call: signed webhooks, the access-code step, then the Conversation
Relay WebSocket. You type what the buyer says; it prints what the caller would hear and in
which voice. Uses throwaway test credentials inside this process only.

Usage:
    python simulate_call.py              # you type the buyer's lines; empty line or Ctrl+C hangs up
    python simulate_call.py --script     # plays the demo lines from docs/DEMO_SCRIPT.md
    python simulate_call.py --rules      # scripted supplier (no Ollama needed)

Special lines: "#1" presses key 1 (repeat the copilot's question), "#2" presses key 2 (skip it).
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import threading
import time

FAKE = {
    "PUBLIC_URL": "https://simulated-call.example.com",
    "TWILIO_ACCOUNT_SID": "ACsimulated000000000000000000000000",
    "TWILIO_AUTH_TOKEN": "simulated-token",
    "TWILIO_NUMBER": "+15550100000",
}
DEMO_LINES = [
    "Sure.",
    "Morning! What can you do on 150 tons of TMT bars?",
    "Can you ship all of it this month?",
    "Okay great, that's everything, thanks.",
]
VOICE = {"en-US": "copilot ", "en-GB": "supplier"}


def run(lines: list[str] | None, *, rules: bool, quiet_s: float = 6.0) -> int:
    os.environ.update(FAKE)  # this process only; real .env is never read here
    if rules:
        os.environ["LLM_PROVIDER"] = "none"
    from fastapi.testclient import TestClient

    from app import twilio
    from app.server import create_app
    from app.settings import Settings

    token = FAKE["TWILIO_AUTH_TOKEN"]
    with TestClient(create_app(Settings.from_env())) as c:
        settings = Settings.from_env()
        who = "scripted rules" if settings.llm_provider == "none" else f"AI ({settings.ollama_model}), rules as fallback"
        print(f"[server] supplier: {who}")

        def signed(path: str, form: dict) -> str:
            sig = twilio.signature(token, FAKE["PUBLIC_URL"] + path, form)
            r = c.post(path, data=form, headers={"X-Twilio-Signature": sig})
            r.raise_for_status()
            return r.text

        caller = {"CallSid": "CAsimulated", "From": "+15550002222"}
        signed("/twilio/voice", caller)
        twiml = signed("/twilio/code", {**caller, "Digits": ""})
        sid = re.search(r'name="s" value="([^"]+)"', twiml).group(1)
        pw = re.search(r'name="pass" value="([^"]+)"', twiml).group(1)
        print(f"[call]   connected; the web companion would show session {sid}")

        relay = FAKE["PUBLIC_URL"].replace("https://", "wss://") + "/twilio/relay"
        heard: queue.Queue = queue.Queue()
        with c.websocket_connect("/twilio/relay", headers={"X-Twilio-Signature": twilio.signature(token, relay)}) as ws:
            def reader() -> None:
                try:
                    while True:
                        heard.put(json.loads(ws.receive_text()))
                except Exception:
                    heard.put({"type": "closed"})

            ws.send_json({"type": "setup", "accountSid": FAKE["TWILIO_ACCOUNT_SID"], "callSid": "CAsimulated",
                          "customParameters": {"s": sid, "pass": pw}})
            threading.Thread(target=reader, daemon=True).start()
            sent_at = time.time()

            def drain(wait_first: float) -> bool:
                """Print what the caller hears until it goes quiet. False once the call has ended."""
                deadline = time.time() + wait_first
                while True:
                    try:
                        m = heard.get(timeout=max(0.05, deadline - time.time()))
                    except queue.Empty:
                        return True
                    if m.get("type") in ("end", "closed"):
                        print("[call]   ended by the app")
                        return False
                    if m.get("type") == "text":
                        print(f"  {VOICE.get(m.get('lang'), m.get('lang'))} ({time.time() - sent_at:4.1f}s): {m['token']}")
                        deadline = time.time() + 1.5  # more may follow (e.g. the supplier after the copilot)

            alive = drain(quiet_s)
            feed = iter(lines) if lines is not None else None
            while alive:
                if feed is not None:
                    line = next(feed, "")
                    if line:
                        print(f"  buyer   : {line}")
                else:
                    try:
                        line = input("  buyer   > ").strip()
                    except (EOFError, KeyboardInterrupt):
                        line = ""
                if not line:
                    print("[call]   you hung up")
                    break
                sent_at = time.time()
                if line in ("#1", "#2"):
                    ws.send_json({"type": "dtmf", "digit": line[1]})
                else:
                    ws.send_json({"type": "prompt", "voicePrompt": line, "lang": "en-US", "last": True})
                alive = drain(quiet_s)

        snap = c.get(f"/api/sessions/{sid}").json()
        asked = [d["issue"] for d in snap.get("decisions", []) if d.get("speak")]
        lat = snap.get("latency_ms") or {}
        print(f"[result] phase {snap.get('phase')}, supplier {snap.get('supplier_source')}, "
              f"copilot asked about {asked or 'nothing'}, median reply {lat.get('median') or 0:.0f} ms")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulate a phone call through the Twilio path, no account needed.")
    parser.add_argument("--script", action="store_true", help="play the demo lines instead of typing")
    parser.add_argument("--rules", action="store_true", help="use the scripted supplier (no Ollama)")
    args = parser.parse_args(argv)
    return run(DEMO_LINES if args.script else None, rules=args.rules)


if __name__ == "__main__":
    raise SystemExit(main())
