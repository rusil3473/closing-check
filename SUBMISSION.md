# Closing Check — submission draft (Devpost, Track 1: Voice AI Agent)

> Draft for the team. Replace the bracketed items before submitting. Every claim below matches what the code does today; keep it that way.

## Tagline
Meeting assistants tell you what you missed after the call. Closing Check catches it while the supplier is still on the line.

## Inspiration
Buyers in steel, packaging and raw materials settle orders on the phone. The expensive mistakes are small ones made at the end of the call: a rate quoted for one quantity is carried forward after the quantity changed, or "we have 120 tons in stock" is heard as "we agreed 120 tons". Notes tools find these after the call, when the supplier has hung up and the order is already being typed.

## What it does
Call [PHONE NUMBER] and negotiate a steel order with a simulated supplier. Closing Check listens on the buyer's side and keeps a live ledger of what each side has proposed, offered and actually accepted. It stays silent while you negotiate. When you start to end the call with a term still open, it asks one short question before you hang up:

> "Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?"

The supplier answers, you settle it, and the call ends with:
- a ledger showing what was agreed by both sides (and what only one side said);
- the facts behind the decision to speak (closing intent detected, the quote applied to 150 tons, only 120 available, no valid price for 120, no mutual acceptance);
- the difference it exposed: assumed $57,600 versus confirmed $58,800;
- editable call notes and an approval email that is disabled automatically if the terms change after it was drafted.

If you settle everything yourself before saying goodbye, it says nothing. That silence is the point: it speaks only when there is something to catch.

**Blind challenge.** Before calling, set the supplier's hidden numbers (first rate, stock, rate for the smaller quantity, lowest rate). The copilot never sees them; it only hears what is said. They are revealed on screen after the call.

**A real person can play the supplier.** A second screen lets a teammate speak or type as the supplier; their words are spoken on the call in the supplier's voice and read into the ledger like any other line.

## How we built it
- **Twilio Conversation Relay** carries the call: speech recognition, two text-to-speech voices on one call (copilot and supplier, chosen per reply), and barge-in. When the caller talks over the agent, Relay reports exactly how much was spoken, and only that part counts; a price cut off before it was said is not in the ledger.
- **Deterministic commercial logic** (Python): a reader turns each turn into term events (request, offer, availability, acceptance, correction, condition); a ledger applies them under one rule: a term is agreed only when the other side explicitly accepts the same value. Availability is never agreement; a quantity change makes the earlier price stale; a number that cannot be read blocks an acceptance instead of being guessed. The closing check recognises a real goodbye (and ignores "before we wrap up, what about delivery?"), picks the most important open item, and speaks a question that was prepared before the goodbye arrived. No model is called at the moment of the decision.
- **A local AI model** (qwen3.5 4B via Ollama) plays the supplier and helps read free speech. Code chooses the supplier's moves and numbers from the hidden scenario; the model classifies what the buyer is doing and words the reply. Any reply that changes a number, breaks a limit or invents a term is replaced by a scripted line. When the rules cannot read the buyer, the model proposes term events and code keeps only those whose words and numbers were actually said.
- **React + TypeScript** (Vite) for the live screen; FastAPI with server-sent events.
- **Tests:** 287 automated tests, and a scorecard of 33 recorded conversations covering false goodbyes, corrections, availability that is not agreement, fabricated commitments and conditional offers; all 33 pass (SCORECARD.md).

## Challenges
- Getting "agreed" right. Early versions accepted the supplier's $475 when the buyer said "let's go with 470", because the bare 470 was not read. Now an unreadable number blocks the acceptance.
- A small local model confuses roles ("is 480 dollars competitive?" said by the seller). Letting code own the moves and the model own only the words fixed it.
- Speed on Windows: calling the model at "localhost" added 2.4 s per request; 127.0.0.1 removed it.

## What's next
Two-human calls with each side on its own phone leg; quote expiry and payment terms in the ledger; export to purchase-order systems.

## Built with
twilio-conversation-relay, python, fastapi, react, typescript, vite, ollama, qwen

## Testing access
Phone: [PHONE NUMBER] (US). Web screen: [PUBLIC URL]. Start a session on the page, call the number and type the 4-digit code, or press # to call without a screen. No login. Limits per call: 4 minutes.

Code: https://github.com/rusil3473/closing-check (MIT licence). Without a phone: `python simulate_call.py --script` plays a whole call through the same phone code path.
