"""Everything specific to Twilio: request signatures, TwiML, and the messages sent over the Conversation Relay socket.

Two voices in one call (docs read 29 Dec 2026, websocket-messages page modified 18 Nov 2026): the TwiML declares one
<Language> per voice, and each spoken reply picks one with the text message's "lang" field. Copilot speaks en-US,
the simulated supplier en-GB. This is unproven on a real call: it is the first thing to test on day one.
"""
import base64
import hashlib
import hmac
import json
from typing import Dict, Optional
from xml.sax.saxutils import escape, quoteattr

HEAD = '<?xml version="1.0" encoding="UTF-8"?>'
LANG = {"copilot": "en-US", "supplier": "en-GB"}


def signature(token: str, url: str, params: Optional[dict] = None) -> str:
    text = url + "".join(k + v for k, v in sorted((params or {}).items()))
    return base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha1).digest()).decode()


def http_ok(token: str, url: str, params: dict, given: str) -> bool:
    return hmac.compare_digest(signature(token, url, params).encode(), (given or "").encode())


def socket_ok(token: str, url: str, given: str) -> bool:
    """The docs say only that the handshake is signed like a webhook, from the request URL. Every form tried here
    still needs our secret token to forge."""
    forms = [u + end for u in (url, url.replace("wss://", "https://", 1)) for end in ("", "/")]
    return any(hmac.compare_digest(signature(token, u).encode(), (given or "").encode()) for u in forms)


def ask_code(action: str, text: str) -> str:
    """Four digits, or # alone to go on without a screen."""
    return (f'{HEAD}<Response><Gather numDigits="4" finishOnKey="#" timeout="10" action={quoteattr(action)} method="POST">'
            f"<Say>{escape(text)}</Say></Gather><Redirect method=\"POST\">{escape(action)}</Redirect></Response>")


def goodbye(text: str) -> str:
    return f"{HEAD}<Response><Say>{escape(text)}</Say><Hangup/></Response>"


def relay_twiml(socket_url: str, params: Dict[str, str], tts: str, voices: Dict[str, str]) -> str:
    """voices: {"copilot": "Joanna-Neural", "supplier": "Brian-Neural"} for tts "Amazon"."""
    inner = "".join(f"<Language code={quoteattr(LANG[role])} ttsProvider={quoteattr(tts)} voice={quoteattr(voices[role])}/>"
                    for role in ("copilot", "supplier"))
    inner += "".join(f"<Parameter name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in params.items())
    return (f"{HEAD}<Response><Connect><ConversationRelay url={quoteattr(socket_url)} language=\"en-US\" "
            f"ttsProvider={quoteattr(tts)} voice={quoteattr(voices['copilot'])} interruptible=\"speech\" "
            f"dtmfDetection=\"true\">{inner}</ConversationRelay></Connect></Response>")


def say_message(role: str, text: str, interruptible: bool) -> str:
    """One whole reply in one voice."""
    return json.dumps({"type": "text", "token": text, "last": True, "lang": LANG[role], "interruptible": interruptible})


def end_message() -> str:
    return json.dumps({"type": "end"})
