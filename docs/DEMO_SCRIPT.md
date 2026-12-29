# Demo video script (under 3 minutes)

Rules from the hackathon: a real live call (no mock-ups, no pre-recorded audio), the call visible in the first 10–15 seconds, English, no third-party music or trademarks. Record the phone audio and the screen together. Cut dead air, never cut the copilot's timing.

## 0:00–0:12 — Open on the call
Screen: the live board, phone on speaker. The buyer (teammate A) is already talking.
- Buyer: "We need 150 metric tons. What's your best rate?"
- Supplier (teammate B on the second screen, or the simulated supplier): "For 150 metric tons, I can offer 480 dollars per ton."
Caption: "Closing Check listens on the buyer's side of a supplier call."

## 0:12–0:45 — The catch
- Buyer: "Can you deliver the full quantity?"
- Supplier: "We only have 120 metric tons available."
- Buyer: "Okay, thanks. I think that's everything."
- Copilot: "Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?"
Hold on the Closing check panel for 3 seconds: the ticks and crosses that made it speak.

## 0:45–1:05 — Settled
- Supplier: "For 120 metric tons, it's 490 dollars per ton."
- Buyer: "I accept 120 metric tons at 490 dollars per ton." / Supplier: "Confirmed." / Buyer: "Thanks, goodbye."
Copilot stays silent. Show: Assumed $57,600 · Confirmed $58,800 · Difference exposed $1,200. Say "exposed", never "saved".

## 1:05–1:35 — Silence is the feature
A second short call where the buyer asks "What's your rate for 120 tons?" before saying goodbye and settles it. The copilot never speaks. Caption: "When nothing is open, it says nothing."

## 1:35–2:10 — It is not a script
Show the blind challenge: set the supplier to 455 / 100 tons / 470. Call, negotiate freely ("Can you sharpen your pencil?"), end with something open. The copilot asks about the new numbers. After the call the hidden numbers are revealed on screen.

## 2:10–2:45 — How it works
Diagram: caller → Twilio number → Conversation Relay (speech, two voices, barge-in) → ledger and closing check (rules, no model at the trigger) ← supplier (local model, limits enforced by code) → live screen, notes, approval email.
One line on barge-in: interrupt the copilot mid-sentence on camera; the transcript shows the line cut off.

## 2:45–2:55 — Close
"Meeting assistants tell you what you missed after the call. Closing Check catches it while the supplier is still on the line. Call [NUMBER]."

Before recording: run `python preflight.py --call-ready`, warm the model (start the server a minute early), and do one full rehearsal call. Close every other app that uses Ollama (for example the Growvidence voice server): with two models on an 8 GB GPU, Ollama swaps them each turn and the supplier stalls into scripted lines. Preflight's `ollama-shared` line warns about this.
