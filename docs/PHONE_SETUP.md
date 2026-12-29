# Phone Setup Guide (Closing Check)

Closing Check runs on your team's Windows PC so the local Ollama supplier model stays on this machine.
Judges' real phone calls reach your PC through a public HTTPS tunnel connected to Twilio Conversation Relay.

## 1. Twilio account and promo code

1. Create or sign in to a Twilio account.
2. Request the hackathon's **$25 Twilio promo code by 22 Jan 2027**.
3. Redeem the code before it expires on **25 Jan 2027**.
4. Keep your test access free and ready through **16 Feb 2027**.

## 2. Buy a US local number

1. In the Twilio Console, go to **Phone Numbers -> Manage -> Buy a number**.
2. Filter for a **US** **Local** number with **Voice** capability enabled.
3. Buy the number and copy it in E.164 format (starting with `+1`, no spaces or dashes).

## 3. Environment variables

Copy `.env.example` to `.env` in the project folder and fill in the values; `run.py`, `preflight.py` and
`connect_twilio.py` read it. `.env` is git-ignored: never commit real values to git or docs. Variables set in
the PowerShell window override the file.

Before you have an account, `python simulate_call.py --script` plays a whole call through the same phone code
path (signed webhooks, access code, Conversation Relay messages) with throwaway test credentials.

| Variable | Purpose |
| --- | --- |
| `PUBLIC_URL` | Your active public `https://` tunnel URL with no trailing path. Used for Twilio webhook verification and Conversation Relay WebSocket URLs. |
| `TWILIO_ACCOUNT_SID` | Your Twilio Account SID from the Console dashboard. |
| `TWILIO_AUTH_TOKEN` | Your Twilio Auth Token (secret; never share, log, or paste into code). |
| `TWILIO_NUMBER` | The US local Twilio phone number in E.164 format. |
| `PORT` | Local server port (defaults to `8000`). |
| `OLLAMA_HOST` | Local Ollama endpoint (defaults to `http://127.0.0.1:11434`; use `127.0.0.1`, not `localhost`, on Windows to avoid IPv6 delay). |
| `OLLAMA_MODEL` | Ollama model name for the simulated supplier (defaults to `qwen3.5:4b`). |
| `LLM_PROVIDER` | Supplier LLM backend (`ollama` by default, or `none` for scripted-only mode). |
| `VOICE_PROVIDER` | Browser-mode TTS provider (`edge` by default, `http` for a custom endpoint, or `none`). |
| `VOICE_URL` | Endpoint URL used only when `VOICE_PROVIDER=http` (contract: docs/VOICE_AGENT.md). |
| `WEB_COPILOT_VOICE` | Browser-mode voice name for the copilot role. |
| `WEB_SUPPLIER_VOICE` | Browser-mode voice name for the supplier role. |
| `TTS_PROVIDER` | Twilio Conversation Relay TTS provider (defaults to ElevenLabs). |
| `COPILOT_VOICE` | Twilio Conversation Relay voice ID for the copilot (`en-US`). |
| `SUPPLIER_VOICE` | Twilio Conversation Relay voice ID for the supplier (`en-GB`). |
| `MAX_CALL_SECONDS` | Maximum length of one call in seconds (default `240`). |
| `MAX_LIVE_CALLS` | Maximum simultaneous live phone calls (default `3`). |
| `DAILY_CALLS` | Maximum total phone calls accepted per day (default `150`). |
| `CALLER_DAILY_CALLS` | Maximum phone calls accepted per caller per day (default `5`). |
| `TTS_PER_IP_HOUR` | Rate limit for browser TTS requests per IP per hour. |
| `SESSIONS_PER_IP_HOUR` | Rate limit for new sessions per IP per hour. |
| `SESSION_TTL_SECONDS` | Lifetime of an idle session in seconds. |

## 4. Start the server and the HTTPS tunnel

1. Make sure Ollama is running and the model is pulled (`ollama pull qwen3.5:4b`).
2. Run the startup script from the project root:
   ```powershell
   .\start.ps1
   ```
   This checks Ollama, builds `app/static/index.html` if missing, defaults `PORT` to `8000`, prints reminders, and runs `python run.py`.
3. In a **second** PowerShell window, start a public HTTPS tunnel to your local server:
   - **Cloudflare Tunnel**:
     ```powershell
     cloudflared tunnel --url http://localhost:8000
     ```
   - **ngrok**:
     ```powershell
     ngrok http 8000
     ```
4. Copy the generated `https://...` URL and set `$env:PUBLIC_URL` in the server terminal (restart `.\start.ps1` if you changed it).
   Every time a free quick tunnel restarts with a new URL, update `PUBLIC_URL` and the Twilio webhook below.

## 5. Configure the Twilio voice webhook

Quickest: with `.env` filled in and the tunnel running,

```powershell
python connect_twilio.py           # shows the current and wanted webhook, changes nothing
python connect_twilio.py --apply   # sets VoiceUrl {PUBLIC_URL}/twilio/voice (POST) and the status callback
```

Or by hand:

1. In the Twilio Console, open your US local number's **Voice Configuration**.
2. Under **A call comes in**, choose **Webhook**.
3. Set the URL to:
   ```text
   {PUBLIC_URL}/twilio/voice
   ```
4. Set the HTTP method to **`POST`** and click **Save configuration**.

The server derives `/twilio/code`, `/twilio/status`, and the WebSocket `/twilio/relay` URLs automatically from `PUBLIC_URL`.

## 6. Run preflight checks

- Local check (Ollama, model, warm speed, built page, browser voice):
  ```powershell
  python preflight.py
  ```
- Full phone-ready check (also verifies `PUBLIC_URL`, `/api/health` through the tunnel, Twilio env vars, and that the number's `voice_url` matches `{PUBLIC_URL}/twilio/voice`):
  ```powershell
  python preflight.py --call-ready
  ```

`preflight.py` masks your Account SID (showing only the last 4 characters) and never prints `TWILIO_AUTH_TOKEN`. Fix every `FAIL` line until the command exits `0`.

## 7. Call limits

Built-in demo guardrails (defaults in `app/settings.py`):

- `MAX_CALL_SECONDS`: **240** (4 minutes per call)
- `MAX_LIVE_CALLS`: **3** simultaneous phone calls
- `DAILY_CALLS`: **150** phone calls per day
- `CALLER_DAILY_CALLS`: **5** phone calls per caller per day

## 8. First-call checklist

Place a real call to your Twilio number. Enter the 4-digit code shown on the web page and press `#`, or press `#` alone if testing without a screen. Confirm by ear and stopwatch:

- [ ] **Two voices are distinct**: copilot and supplier use different voices. The defaults are Twilio's ElevenLabs `en-US` (copilot) and `en-GB` (supplier) voices; **confirm gender and accent by ear**.
- [ ] **Interruption works**: speaking while a reply plays stops the speech within **0.5 seconds**.
- [ ] **Closing question speed**: the check question arrives within **1.5 seconds** of the goodbye.
- [ ] **Keypad repeat works**: pressing **`1`** repeats the question.

## 9. Keep test access free until 16 Feb 2027

Leave the test phone line and free-tier tunnel setup available (keeping the promo credits applied and `PUBLIC_URL` + webhook in sync whenever the PC/tunnel restarts) so judges and the team can test freely until **16 Feb 2027**.

**For the judging period, use a tunnel with a fixed address** (a named Cloudflare tunnel on a domain you control, or a reserved ngrok domain). A quick tunnel gets a new address every time it restarts, and every new address silently breaks the Twilio webhook until someone updates it. If this PC cannot stay on until 16 Feb 2027, the same app can run on any host with `LLM_PROVIDER=none` (scripted supplier, same closing check); say so in the submission text.

## 10. Hosting in a container (no PC needed)

The `Dockerfile` builds the whole app (page included) into one image that runs as a non-root user and listens on `$PORT` (default 8000). In the container the supplier is scripted (`LLM_PROVIDER=none`), because a host has no Ollama. Set `OLLAMA_HOST` and `LLM_PROVIDER=ollama` if you have a reachable Ollama.

```powershell
docker build -t closing-check .
docker run -d --name closing-check -p 8000:8000 --env-file .env -e LLM_PROVIDER=none closing-check
```

On a container host (Render, Fly.io, Railway, Google Cloud Run and similar), point it at this repository or image, set the variables from `.env.example` in the host's settings (never in the image), and use the host's https address as `PUBLIC_URL`. The host must allow WebSockets, because Conversation Relay connects to `/twilio/relay`. Then run `python connect_twilio.py --apply` once from your PC with the same `.env`.

Tested locally: the image builds, health, page, both voices and signature checks work, and the full test suite and a simulated signed call pass inside a fresh container. Not yet tested on a real host.
