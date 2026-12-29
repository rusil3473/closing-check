"""Environment-backed configuration for the Closing Check server."""
from __future__ import annotations

import os
from pydantic import BaseModel, Field, field_validator


DEFAULT_TTS_PROVIDER = "ElevenLabs"
DEFAULT_COPILOT_VOICE = "UgBBYS2sOqTuMpoF3BR0-flash_v2_5"
DEFAULT_SUPPLIER_VOICE = "Fahco4VZzobUeiPqni1S-flash_v2_5"
DEFAULT_VOICE_PROVIDER = "edge"
DEFAULT_WEB_COPILOT_VOICE = "en-US-AndrewNeural"
DEFAULT_WEB_SUPPLIER_VOICE = "en-GB-RyanNeural"
DEFAULT_LLM_PROVIDER = "ollama"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen3.5:4b"


def load_env_file(path: str | os.PathLike[str] = ".env") -> list[str]:
    """Load KEY=VALUE lines from a .env file into os.environ.

    Variables already set in the environment win. Blank lines and # comments are skipped;
    surrounding quotes are removed. Returns the names that were set (never the values).
    A missing file is not an error.
    """
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return []
    loaded: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()  # inline comment after an unquoted value
        if not key or key in os.environ or not value:
            continue
        os.environ[key] = value
        loaded.append(key)
    return loaded


def _env_str(name: str, default: str) -> str:
    return os.environ.get(name, default).strip() or default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return int(raw)


class Settings(BaseModel):
    public_url: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = Field(default="", repr=False)
    twilio_number: str = ""
    tts_provider: str = DEFAULT_TTS_PROVIDER
    copilot_voice: str = DEFAULT_COPILOT_VOICE
    supplier_voice: str = DEFAULT_SUPPLIER_VOICE
    voice_provider: str = DEFAULT_VOICE_PROVIDER
    web_copilot_voice: str = DEFAULT_WEB_COPILOT_VOICE
    web_supplier_voice: str = DEFAULT_WEB_SUPPLIER_VOICE
    voice_url: str = ""
    llm_provider: str = DEFAULT_LLM_PROVIDER
    ollama_host: str = DEFAULT_OLLAMA_HOST
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    tts_per_ip_hour: int = 600
    max_call_seconds: int = 240
    max_live_calls: int = 3
    daily_calls: int = 150
    caller_daily_calls: int = 5
    sessions_per_ip_hour: int = 30
    session_ttl_seconds: int = 3600

    @field_validator("public_url")
    @classmethod
    def _strip_public_url(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @field_validator("twilio_account_sid", "twilio_auth_token", "twilio_number")
    @classmethod
    def _strip_twilio_field(cls, value: str) -> str:
        return value.strip()

    @property
    def phone_ready(self) -> bool:
        return bool(
            self.twilio_account_sid
            and self.twilio_auth_token
            and self.twilio_number
            and self.public_url
        )

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            public_url=os.environ.get("PUBLIC_URL", ""),
            twilio_account_sid=os.environ.get("TWILIO_ACCOUNT_SID", ""),
            twilio_auth_token=os.environ.get("TWILIO_AUTH_TOKEN", ""),
            twilio_number=os.environ.get("TWILIO_NUMBER", ""),
            tts_provider=_env_str("TTS_PROVIDER", DEFAULT_TTS_PROVIDER),
            copilot_voice=_env_str("COPILOT_VOICE", DEFAULT_COPILOT_VOICE),
            supplier_voice=_env_str("SUPPLIER_VOICE", DEFAULT_SUPPLIER_VOICE),
            voice_provider=_env_str("VOICE_PROVIDER", DEFAULT_VOICE_PROVIDER),
            web_copilot_voice=_env_str("WEB_COPILOT_VOICE", DEFAULT_WEB_COPILOT_VOICE),
            web_supplier_voice=_env_str("WEB_SUPPLIER_VOICE", DEFAULT_WEB_SUPPLIER_VOICE),
            voice_url=os.environ.get("VOICE_URL", "").strip(),
            llm_provider=_env_str("LLM_PROVIDER", DEFAULT_LLM_PROVIDER),
            ollama_host=_env_str("OLLAMA_HOST", DEFAULT_OLLAMA_HOST),
            ollama_model=_env_str("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL),
            tts_per_ip_hour=_env_int("TTS_PER_IP_HOUR", 600),
            max_call_seconds=_env_int("MAX_CALL_SECONDS", 240),
            max_live_calls=_env_int("MAX_LIVE_CALLS", 3),
            daily_calls=_env_int("DAILY_CALLS", 150),
            caller_daily_calls=_env_int("CALLER_DAILY_CALLS", 5),
            sessions_per_ip_hour=_env_int("SESSIONS_PER_IP_HOUR", 30),
            session_ttl_seconds=_env_int("SESSION_TTL_SECONDS", 3600),
        )
