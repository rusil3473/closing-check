# Plugging in your own voice agent

Closing Check speaks in two places, and they take voices differently:

| Where | Who makes the sound | Can your voice agent plug in? |
| --- | --- | --- |
| Browser call (web companion, rehearsal) | This app, via `app/voice.py` | Yes, through the HTTP contract below |
| Phone call (Twilio Conversation Relay) | Twilio's own text-to-speech | Not directly: see "Phone calls" |

## The HTTP contract (browser)

Your voice agent runs as a small web service. For every line the app says, the server sends one request:

```http
POST {VOICE_URL}
Content-Type: application/json

{"text": "I've just checked our warehouse. We only have 120 metric tons available.", "role": "supplier"}
```

- `role` is `"copilot"` (the buyer's assistant: calm, short questions) or `"supplier"` (Sam, the steel mill's sales manager). Give them two clearly different voices: listeners must tell them apart instantly.
- `text` is one to 400 characters of plain English. It contains digits and symbols to read naturally: `$480`, `150 tons`, `490 dollars per ton`, `48000 rupees per ton`.

Reply with the audio itself as the body:

- Status `200`, and a `Content-Type` the browser can play: `audio/mpeg` (best), `audio/wav`, `audio/ogg`, `audio/webm`, `audio/aac` or `audio/mp4`.
- Return the whole clip in one response. Streaming is not used.
- Aim for under 2 seconds per line. The app gives up after 15 seconds.

What the app does around it:

- Each `(role, text)` pair is cached, so a repeated line is fetched once.
- If the service fails (error status, empty body, timeout), the line still appears on screen and the page shows that the voice is unavailable. The call carries on.
- Requests come from the Closing Check server, not from the browser, so the voice agent can stay on `127.0.0.1` with no CORS setup.

## Testing it and switching it on

1. Start your voice agent.
2. Check it against the contract:

   ```powershell
   python check_voice_agent.py http://127.0.0.1:9000/speak --save sample
   ```

   This sends one real copilot line and one real supplier line, reports type, size and time, and saves the audio so you can listen.
3. In `.env`, set:

   ```text
   VOICE_PROVIDER=http
   VOICE_URL=http://127.0.0.1:9000/speak
   ```

4. Restart the server (`.\start.ps1`) and run `python preflight.py`: the `voice` line should be `OK`.

Note for this PC: if the voice agent runs on the GPU, it shares 8 GB with Ollama. Watch preflight's `ollama-shared` and `ollama-warm` lines, and keep replies fast for both.

## Phone calls

On the phone, Twilio's Conversation Relay turns the app's text into speech itself. The app only picks a provider and a voice per role (`TTS_PROVIDER`, `COPILOT_VOICE`, `SUPPLIER_VOICE`; see `.env.example`). It cannot send its own audio. So there are three ways for the team's voice to reach a real call:

1. **Pick a provider voice.** Choose an ElevenLabs, Google or Amazon voice that is closest to yours and set the two voice IDs. This needs no code change. Whether Conversation Relay accepts a custom voice from your own ElevenLabs account has not been checked: try it on the first real call.
2. **Replace Conversation Relay with Twilio Media Streams.** The app would then receive raw call audio and send its own. That means adding speech recognition, interruption handling and audio encoding. It is a large change and not something to start close to the deadline.
3. **Keep your voice for the browser** companion and the video's rehearsal scenes, and use a provider voice on the phone.

Option 1 or 3 is the safe path for the hackathon.
