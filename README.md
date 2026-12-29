# Closing Check

A voice agent for supplier negotiation calls. It listens on the buyer's side, keeps a live ledger of quantity and
price, and when the buyer starts to end the call while a term is unresolved, it asks one short question:
"Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?"

Meeting assistants tell you what you missed after the call. This one catches it while the supplier is still on the line.

[![checks](https://github.com/rusil3473/closing-check/actions/workflows/ci.yml/badge.svg)](https://github.com/rusil3473/closing-check/actions/workflows/ci.yml)

![A browser call: the supplier quotes $480 for 150 tons, then has only 120; the buyer says goodbye and the copilot asks what rate applies to the 120](docs/images/call.gif)

| The catch | After the call |
| --- | --- |
| ![Live ledger with the quantity and price marked stale, and the copilot's question](docs/images/catch.png) | ![Call notes with open items and a ready-to-send email](docs/images/after.png) |

Try it without a phone: `python simulate_call.py --script` plays a whole call through the Twilio code path, or run the server and use the browser page.

## How it decides
Deterministic rules, no AI model at the trigger (`app/`):
- `extract.py` reads each turn into term events (request, offer, available, accept, correct, condition...). A number it cannot read blocks an acceptance.
- `ledger.py` folds events into the ledger. A term is agreed only when the other side explicitly accepts the same value. Availability is never agreement; a quantity change makes the old price stale.
- `closing.py` detects a real goodbye (not "before we wrap up, what about delivery?"), picks the most important open item and its prepared question, and lists the facts behind the decision.
- `supplier.py` is the simulated supplier; its numbers come from the judge's hidden "blind challenge" and never reach the ledger or the closing check.
- `drafts.py` writes the notes and the approval or open-items email. `session.py` runs the call; `server.py` serves the page, the browser mode and Twilio Conversation Relay.

## The supplier and the voice
- The supplier is played by a local model through Ollama (`OLLAMA_MODEL`, default qwen3.5:4b; `LLM_PROVIDER=none` for the scripted supplier). Code picks every move and number from the hidden scenario; the model classifies the buyer's intent and rephrases the line, and any reply that changes a number, breaks a limit or invents a term is replaced by the scripted line. On Windows use 127.0.0.1, not localhost (2.4 s slower per request).
- The buyer's free speech is read by rules first; when they miss something, the model proposes term events and code keeps only those whose words and numbers were actually said.
- Browser voice: `app/voice.py`. Default Microsoft neural voices (edge-tts). To plug in another voice agent, run it as an HTTP service taking `{"text", "role"}` and returning audio, then set `VOICE_PROVIDER=http` and `VOICE_URL`. Contract, checker (`python check_voice_agent.py URL`) and what this means for phone calls: docs/VOICE_AGENT.md.
- Phone voice: Twilio Conversation Relay with ElevenLabs (`COPILOT_VOICE`, `SUPPLIER_VOICE`; Twilio's en-US and en-GB defaults).

## Run locally
    pip install -r requirements.txt
    npm --prefix web install && npm --prefix web run build   # React page, built into app/static
    python -m pytest -q
    python run.py                # http://localhost:8000 (ollama must be running for the AI supplier)
    npm --prefix web run dev     # optional: live-reloading page on :5173, proxied to :8000

## A person as the supplier
Choose "Played by a second person" on the start screen and open the supplier console link on a second screen. The person can click ready-made lines or speak/type their own; their words are spoken on the call in the supplier voice and read into the ledger like any other line.

## Checks and scorecard
    python scorecard.py          # replays 33 recorded conversations (scenarios/), writes SCORECARD.md
    python preflight.py          # model, voice, page; add --call-ready before phone calls
    .\start.ps1                  # Windows: checks, builds the page if needed, starts the server
    python simulate_call.py      # the whole phone path with no Twilio account (--script, --rules)

## Phone (Twilio)
Step by step: docs/PHONE_SETUP.md (section 10: hosting with the Dockerfile). Demo video plan: docs/DEMO_SCRIPT.md. Submission text draft: SUBMISSION.md.

Copy .env.example to .env and fill in PUBLIC_URL (https, public), TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and
TWILIO_NUMBER (.env is git-ignored). Then `python connect_twilio.py --apply` points the number's voice webhook at
POST {PUBLIC_URL}/twilio/voice; run it again whenever the tunnel address changes. Callers type the 4-digit code from the page, or # for a call with no screen.
Limits: MAX_CALL_SECONDS (240), MAX_LIVE_CALLS (3), DAILY_CALLS (150), CALLER_DAILY_CALLS (5).

Not yet tested on a real call: the two voices (en-US copilot, en-GB supplier, chosen per reply with "lang"),
latency, and interruption timing.
