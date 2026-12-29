"""Preflight checks for Closing Check before running locally or taking real phone calls.

Usage:
    python preflight.py
    python preflight.py --call-ready

Prints one line per check (OK / WARN / FAIL + a plain fix) and exits 1 if any check fails.
Never prints TWILIO_AUTH_TOKEN or full Twilio account SIDs.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import urlparse

import httpx

from app import llm as llm_module
from app import voice as voice_module
from app.settings import Settings, load_env_file

REQUIRED_PACKAGES = ("fastapi", "uvicorn", "websockets", "python_multipart", "httpx", "edge_tts")
DEFAULT_STATIC_INDEX = Path(__file__).resolve().parent / "app" / "static" / "index.html"
DEFAULT_HTTP_TIMEOUT = 5.0
DEFAULT_WARM_TIMEOUT = 15.0
DEFAULT_VOICE_TIMEOUT = 10.0
WARM_SLOW_SECONDS = 3.0
TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"
LOCALHOST_NOTE = "use 127.0.0.1, not localhost"


@dataclass(frozen=True)
class CheckResult:
    status: Literal["OK", "WARN", "FAIL"]
    name: str
    message: str
    fix: str = ""

    def format_line(self) -> str:
        line = f"{self.status:<4} {self.name}: {self.message}"
        if self.fix:
            return f"{line} | Fix: {self.fix}"
        return line


def mask_sid(sid: str) -> str:
    """Return a masked Twilio SID keeping only the last 4 characters."""
    cleaned = (sid or "").strip()
    if not cleaned:
        return "(unset)"
    if len(cleaned) <= 4:
        return "*" * len(cleaned)
    return f"****{cleaned[-4:]}"


def _uses_localhost(url: str) -> bool:
    return "localhost" in (url or "").lower()


def _model_listed(models: Any, wanted: str) -> bool:
    target = wanted.strip()
    if not target or not isinstance(models, list):
        return False
    accepted = {target}
    if ":" not in target:
        accepted.add(f"{target}:latest")
    for entry in models:
        if not isinstance(entry, dict):
            continue
        for key in ("name", "model"):
            val = entry.get(key)
            if isinstance(val, str) and val.strip() in accepted:
                return True
    return False


def _http_get(
    url: str,
    *,
    client: Any | None,
    timeout: float,
    params: dict[str, str] | None = None,
    auth: tuple[str, str] | None = None,
) -> Any:
    kwargs: dict[str, Any] = {"timeout": timeout}
    if params is not None:
        kwargs["params"] = params
    if auth is not None:
        kwargs["auth"] = auth
    if client is not None:
        return client.get(url, **kwargs)
    with httpx.Client() as owned:
        return owned.get(url, **kwargs)


def check_packages(
    packages: tuple[str, ...] = REQUIRED_PACKAGES,
    import_fn: Callable[[str], Any] = importlib.import_module,
) -> CheckResult:
    missing: list[str] = []
    for pkg in packages:
        try:
            import_fn(pkg)
        except Exception:
            missing.append(pkg)
    if missing:
        return CheckResult(
            "FAIL",
            "packages",
            f"missing Python packages: {', '.join(missing)}",
            "pip install -r requirements.txt edge-tts",
        )
    return CheckResult("OK", "packages", f"{', '.join(packages)} importable")


def check_static_page(index_path: Path = DEFAULT_STATIC_INDEX) -> CheckResult:
    if Path(index_path).is_file():
        return CheckResult("OK", "static-page", "app/static/index.html found")
    return CheckResult(
        "FAIL",
        "static-page",
        "app/static/index.html is missing",
        "npm --prefix web run build",
    )


def check_ollama_model(
    host: str,
    model: str,
    *,
    client: Any | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> CheckResult:
    base = (host or "").strip().rstrip("/")
    target_model = (model or "").strip()
    localhost_hint = f" ({LOCALHOST_NOTE})" if _uses_localhost(base) else ""
    url = f"{base}/api/tags"
    try:
        resp = _http_get(url, client=client, timeout=timeout)
        status_code = getattr(resp, "status_code", 0)
        if status_code < 200 or status_code >= 300:
            return CheckResult(
                "FAIL",
                "ollama",
                f"Ollama at {base} returned HTTP {status_code}",
                f"start Ollama and verify OLLAMA_HOST={base}{localhost_hint}",
            )
        data = resp.json()
    except Exception as exc:
        return CheckResult(
            "FAIL",
            "ollama",
            f"cannot reach Ollama at {base} ({type(exc).__name__})",
            f"start Ollama (ollama serve) and check OLLAMA_HOST{localhost_hint}",
        )

    models = data.get("models") if isinstance(data, dict) else None
    if not _model_listed(models, target_model):
        return CheckResult(
            "FAIL",
            "ollama",
            f"model {target_model} is not listed by {url}",
            f"ollama pull {target_model}",
        )

    msg = f"{target_model} available at {base}"
    if localhost_hint:
        return CheckResult("WARN", "ollama", f"{msg}{localhost_hint}", LOCALHOST_NOTE)
    return CheckResult("OK", "ollama", msg)


def check_ollama_others(
    host: str,
    model: str,
    *,
    client: Any | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> CheckResult:
    """Warn when another app keeps a different model loaded: on a small GPU Ollama then swaps
    models on every turn, replies take seconds, and the supplier falls back to scripted lines."""
    base = (host or "").strip().rstrip("/")
    target = (model or "").strip()
    try:
        resp = _http_get(f"{base}/api/ps", client=client, timeout=timeout)
        if getattr(resp, "status_code", 0) != 200:
            return CheckResult("OK", "ollama-shared", "loaded-model list unavailable; skipped")
        loaded = [str(m.get("name") or m.get("model") or "") for m in (resp.json() or {}).get("models") or []]
    except Exception:
        return CheckResult("OK", "ollama-shared", "loaded-model list unavailable; skipped")
    others = sorted({name for name in loaded if name and name != target})
    if not others:
        return CheckResult("OK", "ollama-shared", "no other model loaded")
    return CheckResult(
        "WARN",
        "ollama-shared",
        f"another app has {', '.join(others)} loaded; Ollama may swap models each turn and the supplier will stall",
        "close the other app (or set OLLAMA_MAX_LOADED_MODELS=2 if the GPU has room) before a demo or call",
    )


def check_ollama_warm(
    host: str,
    model: str,
    *,
    client: Any | None = None,
    timeout: float = DEFAULT_WARM_TIMEOUT,
    slow_seconds: float = WARM_SLOW_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> CheckResult:
    base = (host or "").strip().rstrip("/")
    target_model = (model or "").strip()
    localhost_hint = _uses_localhost(base)
    llm = llm_module.OllamaLLM(host=base, model=target_model, client=client)
    t0 = clock()
    try:
        llm.chat(
            [{"role": "user", "content": "hi"}],
            max_tokens=1,
            temperature=0.0,
            timeout=timeout,
        )
    except Exception as exc:
        fix = f"retry after model finishes loading ({LOCALHOST_NOTE})" if localhost_hint else "retry after model finishes loading or check Ollama logs"
        return CheckResult(
            "WARN",
            "ollama-warm",
            f"warm request failed ({type(exc).__name__})",
            fix,
        )
    elapsed = max(0.0, clock() - t0)
    if elapsed >= slow_seconds:
        fix = f"keep the model loaded with keep_alive and {LOCALHOST_NOTE}" if localhost_hint else "keep the model loaded or try a smaller model"
        return CheckResult(
            "WARN",
            "ollama-warm",
            f"warm request took {elapsed:.2f}s (target < {slow_seconds:.1f}s)",
            fix,
        )
    if localhost_hint:
        return CheckResult(
            "OK",
            "ollama-warm",
            f"warm request took {elapsed:.2f}s ({LOCALHOST_NOTE})",
            LOCALHOST_NOTE,
        )
    return CheckResult("OK", "ollama-warm", f"warm request took {elapsed:.2f}s")


def check_voice(
    voice_factory: Callable[[], Any] | None = None,
    *,
    timeout: float = DEFAULT_VOICE_TIMEOUT,
) -> CheckResult:
    factory = voice_factory if voice_factory is not None else voice_module.from_env
    try:
        synth = factory()
    except Exception as exc:
        return CheckResult(
            "WARN",
            "voice",
            f"voice setup failed ({type(exc).__name__}); browser mode will show text only",
            "check VOICE_PROVIDER and VOICE_URL",
        )
    if synth is None:
        return CheckResult(
            "WARN",
            "voice",
            "voice is disabled (VOICE_PROVIDER=none); browser mode will show text only",
            "set VOICE_PROVIDER=edge for browser speech",
        )

    async def _run() -> tuple[bytes, str]:
        return await asyncio.wait_for(synth.synthesize("Testing.", "copilot"), timeout=timeout)

    try:
        audio, mime = asyncio.run(_run())
    except Exception as exc:
        return CheckResult(
            "WARN",
            "voice",
            f"synthesis failed ({type(exc).__name__}); browser mode will show text only",
            "check internet access for edge-tts or configure VOICE_PROVIDER=http",
        )
    if not audio:
        return CheckResult(
            "WARN",
            "voice",
            "synthesis returned empty audio; browser mode will show text only",
            "check internet access for edge-tts or configure VOICE_PROVIDER=http",
        )
    return CheckResult("OK", "voice", f"synthesized {len(audio)} bytes ({mime})")


def _is_valid_https_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    return parsed.scheme == "https" and bool(parsed.netloc)


def check_public_health(
    public_url: str,
    *,
    client: Any | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> CheckResult:
    base = (public_url or "").strip().rstrip("/")
    if not base:
        return CheckResult(
            "FAIL",
            "public-health",
            "PUBLIC_URL is not set",
            "start cloudflared/ngrok and set PUBLIC_URL to the https:// tunnel address",
        )
    if not _is_valid_https_url(base):
        return CheckResult(
            "FAIL",
            "public-health",
            "PUBLIC_URL must be a valid https:// URL",
            "set PUBLIC_URL to your https:// tunnel address (no trailing path)",
        )
    health_url = f"{base}/api/health"
    try:
        resp = _http_get(health_url, client=client, timeout=timeout)
        status_code = getattr(resp, "status_code", 0)
        if status_code < 200 or status_code >= 300:
            return CheckResult(
                "FAIL",
                "public-health",
                f"GET {health_url} returned HTTP {status_code}",
                "confirm python run.py and your HTTPS tunnel are running",
            )
        data = resp.json()
    except Exception as exc:
        return CheckResult(
            "FAIL",
            "public-health",
            f"GET {health_url} failed ({type(exc).__name__})",
            "confirm python run.py and your HTTPS tunnel are running",
        )
    if not isinstance(data, dict) or data.get("ok") is not True:
        return CheckResult(
            "FAIL",
            "public-health",
            f"GET {health_url} did not return ok=true",
            "check the tunnel forwards to the Closing Check server",
        )
    return CheckResult("OK", "public-health", f"{health_url} returned ok")


def check_twilio_env(sid: str, token: str, number: str) -> CheckResult:
    missing: list[str] = []
    if not (sid or "").strip():
        missing.append("TWILIO_ACCOUNT_SID")
    if not (token or "").strip():
        missing.append("TWILIO_AUTH_TOKEN")
    if not (number or "").strip():
        missing.append("TWILIO_NUMBER")
    if missing:
        return CheckResult(
            "FAIL",
            "twilio-env",
            f"missing environment variables: {', '.join(missing)}",
            f"set {', '.join(missing)} in your shell before starting the server",
        )
    return CheckResult(
        "OK",
        "twilio-env",
        f"SID {mask_sid(sid)}, token set, number {number.strip()}",
    )


def check_twilio_webhook(
    sid: str,
    token: str,
    number: str,
    public_url: str,
    *,
    client: Any | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> CheckResult:
    cleaned_sid = (sid or "").strip()
    cleaned_token = (token or "").strip()
    cleaned_number = (number or "").strip()
    base = (public_url or "").strip().rstrip("/")
    masked = mask_sid(cleaned_sid)

    if not cleaned_sid or not cleaned_token or not cleaned_number:
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            "Twilio credentials or number missing",
            "set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_NUMBER",
        )
    if not _is_valid_https_url(base):
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            "PUBLIC_URL is not a valid https:// URL",
            "set PUBLIC_URL to the https:// tunnel URL first",
        )

    expected_url = f"{base}/twilio/voice"
    api_url = f"{TWILIO_API_BASE}/Accounts/{cleaned_sid}/IncomingPhoneNumbers.json"
    try:
        resp = _http_get(
            api_url,
            client=client,
            timeout=timeout,
            params={"PhoneNumber": cleaned_number},
            auth=(cleaned_sid, cleaned_token),
        )
        status_code = getattr(resp, "status_code", 0)
    except Exception as exc:
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            f"Twilio API request failed ({type(exc).__name__}) for SID {masked}",
            "check internet access and Twilio credentials",
        )

    if status_code in (401, 403):
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            f"Twilio rejected credentials (HTTP {status_code}) for SID {masked}",
            "verify TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in the Twilio Console",
        )
    if status_code < 200 or status_code >= 300:
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            f"Twilio API returned HTTP {status_code} for SID {masked}",
            "verify your Twilio account status and retry",
        )

    try:
        data = resp.json()
    except Exception:
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            f"Twilio API returned invalid JSON for SID {masked}",
            "retry the check or verify the webhook in the Twilio Console",
        )

    numbers = data.get("incoming_phone_numbers") if isinstance(data, dict) else None
    if not isinstance(numbers, list) or not numbers:
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            f"number {cleaned_number} not found in Twilio account {masked}",
            "buy a US local number in Twilio or check TWILIO_NUMBER in E.164 format (+1...)",
        )

    matched = next(
        (n for n in numbers if isinstance(n, dict) and n.get("phone_number") == cleaned_number),
        numbers[0],
    )
    actual_url = str(matched.get("voice_url") or "").strip() if isinstance(matched, dict) else ""
    if actual_url != expected_url:
        shown = actual_url or "(empty)"
        return CheckResult(
            "FAIL",
            "twilio-webhook",
            f"{cleaned_number} voice_url is {shown}, expected {expected_url}",
            f"in Twilio Console set Voice webhook (HTTP POST) to: {expected_url}",
        )

    voice_method = matched.get("voice_method") if isinstance(matched, dict) else None
    if isinstance(voice_method, str) and voice_method.strip() and voice_method.strip().upper() != "POST":
        return CheckResult(
            "WARN",
            "twilio-webhook",
            f"{cleaned_number} voice_url matches but HTTP method is {voice_method}",
            f"change Voice webhook method to HTTP POST for {expected_url}",
        )

    return CheckResult("OK", "twilio-webhook", f"{cleaned_number} voice_url matches {expected_url}")


def run_checks(
    *,
    call_ready: bool = False,
    settings: Settings | None = None,
    static_index: Path = DEFAULT_STATIC_INDEX,
    http_client: Any | None = None,
    voice_factory: Callable[[], Any] | None = None,
    import_fn: Callable[[str], Any] = importlib.import_module,
    clock: Callable[[], float] = time.monotonic,
) -> list[CheckResult]:
    cfg = settings if settings is not None else Settings.from_env()
    results: list[CheckResult] = [
        check_packages(import_fn=import_fn),
        check_static_page(static_index),
    ]

    if cfg.llm_provider.strip().lower() == "none":
        results.append(
            CheckResult(
                "WARN",
                "ollama",
                "LLM_PROVIDER=none; scripted supplier will be used",
                "set LLM_PROVIDER=ollama to enable the local AI supplier",
            )
        )
    else:
        ollama_res = check_ollama_model(cfg.ollama_host, cfg.ollama_model, client=http_client)
        results.append(ollama_res)
        if ollama_res.status != "FAIL":
            results.append(check_ollama_others(cfg.ollama_host, cfg.ollama_model, client=http_client))
            results.append(
                check_ollama_warm(cfg.ollama_host, cfg.ollama_model, client=http_client, clock=clock)
            )
        else:
            results.append(
                CheckResult(
                    "WARN",
                    "ollama-warm",
                    "skipped because Ollama/model check failed",
                    ollama_res.fix,
                )
            )

    results.append(check_voice(voice_factory=voice_factory))

    if call_ready:
        results.append(check_public_health(cfg.public_url, client=http_client))
        env_res = check_twilio_env(cfg.twilio_account_sid, cfg.twilio_auth_token, cfg.twilio_number)
        results.append(env_res)
        if env_res.status == "OK" and _is_valid_https_url(cfg.public_url):
            results.append(
                check_twilio_webhook(
                    cfg.twilio_account_sid,
                    cfg.twilio_auth_token,
                    cfg.twilio_number,
                    cfg.public_url,
                    client=http_client,
                )
            )
        else:
            results.append(
                CheckResult(
                    "FAIL",
                    "twilio-webhook",
                    "skipped until PUBLIC_URL (https) and Twilio env vars are set",
                    "set PUBLIC_URL, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_NUMBER",
                )
            )

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preflight checks for Closing Check.")
    parser.add_argument(
        "--call-ready",
        action="store_true",
        help="Also verify tunnel health, Twilio env vars, and Twilio webhook configuration.",
    )
    args = parser.parse_args(argv)
    load_env_file(Path(__file__).resolve().parent / ".env")
    results = run_checks(call_ready=args.call_ready)
    for res in results:
        print(res.format_line())
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
