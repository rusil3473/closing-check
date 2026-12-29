"""Point your Twilio number at this app, in one command.

Usage:
    python connect_twilio.py            # show what would change, change nothing
    python connect_twilio.py --apply    # set the number's voice webhook to {PUBLIC_URL}/twilio/voice

Reads TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_NUMBER and PUBLIC_URL from the environment
or from .env next to this file. Never prints the auth token or the full account SID.
Run it again whenever the tunnel address changes.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import httpx

from app.settings import Settings, load_env_file

TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"


def mask_sid(sid: str) -> str:
    sid = (sid or "").strip()
    return "(unset)" if not sid else ("*" * len(sid) if len(sid) <= 4 else f"****{sid[-4:]}")


def normalise_number(raw: str) -> str:
    """'+1 (555) 010-0000' -> '+15550100000'."""
    raw = (raw or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    return f"+{digits}" if digits else ""


def connect(settings: Settings, *, apply: bool, client: Any | None = None, timeout: float = 10.0) -> tuple[bool, list[str]]:
    """Return (ok, lines to print). With apply=False only reads; with apply=True updates the number."""
    sid, token = settings.twilio_account_sid, settings.twilio_auth_token
    number = normalise_number(settings.twilio_number)
    base = (settings.public_url or "").strip().rstrip("/")
    missing = [name for name, value in (
        ("TWILIO_ACCOUNT_SID", sid), ("TWILIO_AUTH_TOKEN", token),
        ("TWILIO_NUMBER", number), ("PUBLIC_URL", base)) if not value]
    if missing:
        return False, [f"FAIL missing: {', '.join(missing)} (put them in .env; see .env.example)"]
    if not base.startswith("https://"):
        return False, ["FAIL PUBLIC_URL must start with https:// (the tunnel address)"]

    voice_url, status_url = f"{base}/twilio/voice", f"{base}/twilio/status"
    owns_client = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        try:
            resp = client.get(f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers.json",
                              params={"PhoneNumber": number}, auth=(sid, token))
        except httpx.HTTPError as exc:
            return False, [f"FAIL could not reach Twilio ({type(exc).__name__})"]
        if resp.status_code in (401, 403):
            return False, [f"FAIL Twilio rejected the credentials for account {mask_sid(sid)}"]
        if resp.status_code != 200:
            return False, [f"FAIL Twilio answered HTTP {resp.status_code} when listing numbers"]
        found = (resp.json() or {}).get("incoming_phone_numbers") or []
        if not found:
            return False, [f"FAIL {number} is not a number on account {mask_sid(sid)}"]
        entry = found[0]
        current = str(entry.get("voice_url") or "(none)")
        method = str(entry.get("voice_method") or "").upper()
        lines = [f"number   {number} on account {mask_sid(sid)}",
                 f"now      {current} ({method or '?'})",
                 f"wanted   {voice_url} (POST)"]
        if current == voice_url and method == "POST":
            return True, lines + ["OK       already connected; nothing to change"]
        if not apply:
            return True, lines + ["DRY RUN  run again with --apply to make the change"]
        try:
            upd = client.post(f"{TWILIO_API_BASE}/Accounts/{sid}/IncomingPhoneNumbers/{entry['sid']}.json",
                              data={"VoiceUrl": voice_url, "VoiceMethod": "POST",
                                    "StatusCallback": status_url, "StatusCallbackMethod": "POST"},
                              auth=(sid, token))
        except httpx.HTTPError as exc:
            return False, lines + [f"FAIL update failed ({type(exc).__name__})"]
        if upd.status_code != 200:
            return False, lines + [f"FAIL Twilio answered HTTP {upd.status_code} to the update"]
        return True, lines + ["OK       connected: calls to this number now reach the app"]
    finally:
        if owns_client:
            client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Point the Twilio number's voice webhook at this app.")
    parser.add_argument("--apply", action="store_true", help="make the change (default: dry run)")
    args = parser.parse_args(argv)
    load_env_file(Path(__file__).resolve().parent / ".env")
    ok, lines = connect(Settings.from_env(), apply=args.apply)
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
