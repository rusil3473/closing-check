"""FastAPI server for Closing Check: web API, SSE, browser test socket, and Twilio webhooks/relay."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import importlib.util
import json
import logging
import secrets
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Optional

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import twilio
from app.limits import Limits
from app.model import Currency, Say, Scenario
from app.settings import Settings
from app.supplier import soundboard_lines

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
BUSY_LINE = (
    "All demo lines are busy right now. Please try the browser version on the page, or call again later."
)
ASK_CODE_LINE = (
    "Welcome to Closing Check. Enter the four digit code on your screen, then press pound. "
    "No screen? Just press pound."
)
RETRY_CODE_LINE = (
    "Sorry, I didn't find that code. Enter the four digit code on your screen, then press pound. "
    "No screen? Just press pound."
)
TIMEOUT_LINE = "Time's up for this demo. Your notes are on screen."
MAX_BUYER_TEXT_LEN = 500
MAX_SUPPLIER_TEXT_LEN = 300
SUPPLIER_LINES_PER_MINUTE = 60
MAX_CODE_ATTEMPTS = 2
SETUP_TIMEOUT_SECONDS = 10.0
SSE_PING_SECONDS = 15.0
SSE_END_GRACE_SECONDS = 10.0
THINKING_DELAY_SECONDS = 1.2
TTS_CACHE_MAX = 200
PAGE_NOT_BUILT_TEXT = "The page has not been built yet. Run: npm --prefix web run build"
ONE_MINUTE_SECONDS = 60.0
ONE_HOUR_SECONDS = 3600.0
ONE_DAY_SECONDS = 86400.0


class ScenarioInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product: str = Field(default="steel", min_length=1, max_length=100)
    currency: Currency = "USD"
    list_price: float = Field(default=480, ge=1, le=1_000_000)
    available_tons: Optional[float] = Field(default=120, ge=0.001, le=1_000_000)
    reduced_price: float = Field(default=490, ge=1, le=1_000_000)
    floor_price: float = Field(default=470, ge=1, le=1_000_000)

    @model_validator(mode="after")
    def _check_price_bounds(self) -> ScenarioInput:
        if self.floor_price > self.list_price:
            raise ValueError("floor_price must be <= list_price")
        if self.reduced_price < self.floor_price:
            raise ValueError("reduced_price must be >= floor_price")
        return self


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: Optional[ScenarioInput] = None
    supplier_mode: Literal["auto", "soundboard"] = "auto"


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int


class SupplierLineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    text: Optional[str] = Field(default=None, min_length=1, max_length=MAX_SUPPLIER_TEXT_LEN)

    @model_validator(mode="after")
    def _check_exactly_one(self) -> SupplierLineRequest:
        if (self.line_id is None) == (self.text is None):
            raise ValueError("Provide exactly one of line_id or text.")
        return self


class TtsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=400)
    role: Literal["copilot", "supplier"]


@dataclass
class _CallTransport:
    kind: Literal["browser", "phone"]
    speak: Callable[..., Awaitable[bool]]


def _make_pass(token: str, session_id: str, call_sid: str) -> str:
    return hmac.new(token.encode(), (session_id + call_sid).encode(), hashlib.sha256).hexdigest()


def _caller_key(from_number: str) -> str:
    digest = hashlib.sha256((from_number or "").encode()).hexdigest()[:16]
    return f"caller:{digest}"


def _relay_wss_url(public_url: str) -> str:
    if public_url.startswith("https://"):
        base = "wss://" + public_url[len("https://"):]
    elif public_url.startswith("http://"):
        base = "ws://" + public_url[len("http://"):]
    else:
        base = public_url
    return base + "/twilio/relay"


def _twiml_response(xml: str) -> Response:
    return Response(content=xml, media_type="application/xml")


async def _form_params(request: Request) -> dict[str, str]:
    form = await request.form()
    return {k: str(v) for k, v in form.items()}


def _default_session_factory() -> Any:
    from app.session import CallSession

    return CallSession


def _default_llm() -> Any:
    try:
        from app import llm as llm_module

        return llm_module.from_env()
    except Exception as exc:
        logger.warning("LLM is unavailable: %s", exc)
        return None


def _default_voice() -> Any:
    try:
        from app import voice as voice_module

        return voice_module.from_env()
    except Exception as exc:
        logger.warning("Voice is unavailable: %s", exc)
        return None


def create_app(
    settings: Settings | None = None,
    session_factory: Any = None,
    clock: Callable[[], float] = time.monotonic,
    llm_factory: Any = None,
    voice_factory: Any = None,
    static_dir: Path | None = None,
) -> FastAPI:
    cfg = settings if settings is not None else Settings.from_env()
    factory = session_factory if session_factory is not None else _default_session_factory()
    resolved_static_dir = Path(static_dir) if static_dir is not None else STATIC_DIR
    limits = Limits(max_live=cfg.max_live_calls, clock=clock)

    sessions: dict[str, Any] = {}
    by_code: dict[str, str] = {}
    created_at: dict[str, float] = {}
    subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
    active_calls: dict[str, _CallTransport] = {}
    code_attempts: dict[str, int] = {}
    session_locks: dict[str, asyncio.Lock] = {}
    session_thinking: dict[str, bool] = {}
    tts_cache: OrderedDict[tuple[str, str], tuple[bytes, str]] = OrderedDict()

    @asynccontextmanager
    async def lifespan(the_app: FastAPI):
        llm = the_app.state.llm
        warm_task: asyncio.Task[None] | None = None
        if llm is not None and callable(getattr(llm, "warm", None)):
            async def _warm_llm() -> None:
                try:
                    ready = await asyncio.to_thread(llm.warm)
                    the_app.state.llm_ready = bool(ready)
                except Exception as exc:
                    logger.warning("LLM warm-up failed: %s", exc)
                    the_app.state.llm_ready = False

            warm_task = asyncio.create_task(_warm_llm())
        yield
        if warm_task is not None and not warm_task.done():
            warm_task.cancel()

    app = FastAPI(title="Closing Check", lifespan=lifespan)
    app.state.llm = (llm_factory if llm_factory is not None else _default_llm)()
    app.state.llm_ready = False
    app.state.voice = (voice_factory if voice_factory is not None else _default_voice)()
    app.state.session_thinking = session_thinking
    app.mount("/static", StaticFiles(directory=str(resolved_static_dir), check_dir=False), name="static")

    def session_lock(sid: str) -> asyncio.Lock:
        lock = session_locks.get(sid)
        if lock is None:
            lock = asyncio.Lock()
            session_locks[sid] = lock
        return lock

    def snapshot_for(sess: Any) -> dict[str, Any]:
        snap = dict(sess.snapshot())
        snap["thinking"] = bool(session_thinking.get(sess.id, False))
        return snap

    def notify(sid: str) -> None:
        subs = list(subscribers.get(sid, ()))
        for loop, ev in subs:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    def prune_expired() -> None:
        now = clock()
        expired = [sid for sid, ts in created_at.items() if now - ts > cfg.session_ttl_seconds]
        for sid in expired:
            sess = sessions.pop(sid, None)
            created_at.pop(sid, None)
            subscribers.pop(sid, None)
            active_calls.pop(sid, None)
            session_locks.pop(sid, None)
            session_thinking.pop(sid, None)
            if sess is not None and by_code.get(sess.code) == sid:
                by_code.pop(sess.code, None)

    def new_code() -> str:
        if len(by_code) >= 10000:
            raise HTTPException(status_code=503, detail="No session codes available.")
        while True:
            code = f"{secrets.randbelow(10000):04d}"
            if code not in by_code:
                return code

    def create_session(
        scenario: Optional[Scenario],
        supplier_mode: Literal["auto", "soundboard"],
        register_code: bool,
    ) -> Any:
        prune_expired()
        sid = secrets.token_urlsafe(16)
        code = new_code()
        sess = factory(
            id=sid,
            code=code,
            scenario=scenario,
            supplier_mode=supplier_mode,
            clock=clock,
            llm=app.state.llm,
        )
        sessions[sid] = sess
        created_at[sid] = clock()
        session_thinking[sid] = False
        if register_code:
            by_code[code] = sid
        return sess

    def get_session(sid: str) -> Any:
        sess = sessions.get(sid)
        if sess is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        return sess

    def release_code(sess: Any) -> None:
        if by_code.get(sess.code) == sess.id:
            by_code.pop(sess.code, None)

    def require_phone_ready() -> None:
        if not cfg.phone_ready:
            raise HTTPException(status_code=503, detail="Phone line is not configured.")

    async def validate_twilio_post(request: Request, path: str) -> dict[str, str]:
        require_phone_ready()
        params = await _form_params(request)
        sig = request.headers.get("X-Twilio-Signature", "")
        if not twilio.http_ok(cfg.twilio_auth_token, cfg.public_url + path, params, sig):
            raise HTTPException(status_code=403, detail="Invalid Twilio signature.")
        return params

    def _serve_spa() -> Response:
        index_file = resolved_static_dir / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file))
        return PlainTextResponse(PAGE_NOT_BUILT_TEXT, status_code=503)

    @app.get("/")
    async def index() -> Response:
        return _serve_spa()

    @app.get("/soundboard")
    async def soundboard_page() -> Response:
        return _serve_spa()

    @app.get("/api/health")
    async def health() -> dict[str, bool]:
        return {
            "ok": True,
            "phone_ready": cfg.phone_ready,
            "ai_supplier": bool(app.state.llm) and bool(app.state.llm_ready),
            "voice": app.state.voice is not None,
        }

    @app.post("/api/tts")
    async def tts_route(request: Request, body: TtsRequest) -> Response:
        client_ip = request.client.host if request.client else "unknown"
        if not limits.allow(f"tts:{client_ip}", cfg.tts_per_ip_hour, ONE_HOUR_SECONDS):
            raise HTTPException(
                status_code=429,
                detail="Too many voice requests from this address. Try again in an hour.",
            )
        voice = app.state.voice
        if voice is None:
            raise HTTPException(status_code=503, detail="Voice is not available.")
        cache_key = (body.role, body.text)
        cached = tts_cache.get(cache_key)
        if cached is not None:
            tts_cache.move_to_end(cache_key)
            audio, mime = cached
            return Response(
                content=audio,
                media_type=mime,
                headers={"Cache-Control": "private, max-age=3600"},
            )
        try:
            audio, mime = await voice.synthesize(body.text, body.role)
        except Exception as exc:
            logger.warning("TTS synthesis failed: %s", exc)
            raise HTTPException(status_code=503, detail="Voice is not available.")
        tts_cache[cache_key] = (audio, mime)
        tts_cache.move_to_end(cache_key)
        while len(tts_cache) > TTS_CACHE_MAX:
            tts_cache.popitem(last=False)
        return Response(
            content=audio,
            media_type=mime,
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @app.post("/api/sessions")
    async def create_session_route(request: Request, body: CreateSessionRequest) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        if not limits.allow(f"ip:{client_ip}", cfg.sessions_per_ip_hour, ONE_HOUR_SECONDS):
            raise HTTPException(
                status_code=429,
                detail="Too many sessions from this address. Try again in an hour.",
            )
        scenario = Scenario(**body.scenario.model_dump()) if body.scenario is not None else None
        sess = create_session(scenario=scenario, supplier_mode=body.supplier_mode, register_code=True)
        return {
            "id": sess.id,
            "code": sess.code,
            "phone_number": cfg.twilio_number or None,
            "phone_ready": cfg.phone_ready,
        }

    @app.get("/api/sessions/{sid}")
    async def get_session_route(sid: str) -> dict[str, Any]:
        return snapshot_for(get_session(sid))

    @app.get("/api/sessions/{sid}/stream")
    async def stream_session(sid: str, request: Request) -> StreamingResponse:
        sess = get_session(sid)

        async def events():
            loop = asyncio.get_running_loop()
            ev = asyncio.Event()
            sub = (loop, ev)
            subscribers.setdefault(sid, []).append(sub)
            ended_at: Optional[float] = None
            try:
                while True:
                    snap = snapshot_for(sess)
                    yield f"data: {json.dumps(snap)}\n\n"
                    if sess.phase == "ended" and ended_at is None:
                        ended_at = loop.time()
                    if ended_at is not None and loop.time() - ended_at >= SSE_END_GRACE_SECONDS:
                        break
                    if await request.is_disconnected():
                        break
                    ev.clear()
                    wait_s = SSE_PING_SECONDS
                    if ended_at is not None:
                        wait_s = min(wait_s, max(0.0, SSE_END_GRACE_SECONDS - (loop.time() - ended_at)))
                    try:
                        await asyncio.wait_for(ev.wait(), timeout=wait_s)
                    except asyncio.TimeoutError:
                        if await request.is_disconnected():
                            break
                        if ended_at is not None and loop.time() - ended_at >= SSE_END_GRACE_SECONDS:
                            break
                        yield ": ping\n\n"
            finally:
                subs = subscribers.get(sid)
                if subs is not None and sub in subs:
                    subs.remove(sub)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/sessions/{sid}/approve")
    async def approve_route(sid: str, body: ApproveRequest) -> dict[str, bool]:
        sess = get_session(sid)
        if sess.approve(body.version):
            notify(sid)
            return {"approved": True}
        raise HTTPException(
            status_code=409,
            detail="The terms changed after this draft. Review the new draft.",
        )

    @app.get("/api/sessions/{sid}/soundboard")
    async def soundboard_route(sid: str) -> dict[str, list[dict[str, str]]]:
        sess = get_session(sid)
        if sess.supplier_mode != "soundboard":
            raise HTTPException(status_code=404, detail="Soundboard is not enabled for this session.")
        scenario = sess.scenario if sess.scenario is not None else Scenario()
        return {"lines": soundboard_lines(scenario)}

    @app.post("/api/sessions/{sid}/supplier")
    async def supplier_route(sid: str, body: SupplierLineRequest) -> dict[str, Any]:
        sess = get_session(sid)
        if sess.supplier_mode != "soundboard":
            raise HTTPException(status_code=404, detail="Soundboard is not enabled for this session.")
        transport = active_calls.get(sid)
        if transport is None or sess.phase != "live":
            raise HTTPException(status_code=409, detail="No live call for this session.")
        if not limits.allow(f"supplier:{sid}", SUPPLIER_LINES_PER_MINUTE, ONE_MINUTE_SECONDS):
            raise HTTPException(
                status_code=429,
                detail="Too many supplier lines for this session. Try again in a minute.",
            )
        async with session_lock(sid):
            if body.text is not None:
                says = await asyncio.to_thread(sess.supplier_says, body.text)
            else:
                says = await asyncio.to_thread(sess.supplier_line, body.line_id)
        await transport.speak(says)
        notify(sid)
        return {"ok": True, "sent": len(says)}

    @app.websocket("/api/sessions/{sid}/browser")
    async def browser_ws(websocket: WebSocket, sid: str) -> None:
        sess = sessions.get(sid)
        if sess is None or sid in active_calls or sess.phase == "ended":
            await websocket.close(code=1008)
            return

        await websocket.accept()
        release_code(sess)
        speak_lock = asyncio.Lock()
        closing = False
        end_reason = "disconnect"
        timeout_task: Optional[asyncio.Task[None]] = None

        async def speak(
            says: list[Say],
            on_first: Optional[Callable[[], None]] = None,
            force_end: bool = False,
        ) -> bool:
            nonlocal closing
            first_sent = False
            async with speak_lock:
                for say in says:
                    await websocket.send_json({
                        "type": "say",
                        "role": say.role,
                        "text": say.text,
                        "interruptible": say.interruptible,
                    })
                    if not first_sent:
                        first_sent = True
                        if on_first is not None:
                            on_first()
                if (sess.hang_up or force_end) and not closing:
                    closing = True
                    await websocket.send_json({"type": "end"})
            return first_sent

        async def call_timeout() -> None:
            nonlocal end_reason
            await asyncio.sleep(cfg.max_call_seconds)
            end_reason = "timeout"
            await speak(
                [Say(role="copilot", text=TIMEOUT_LINE, interruptible=False)],
                force_end=True,
            )
            if sess.phase != "ended":
                sess.end("timeout")
            notify(sid)
            try:
                await websocket.close()
            except Exception:
                pass

        active_calls[sid] = _CallTransport(kind="browser", speak=speak)
        timeout_task = asyncio.create_task(call_timeout())
        notify(sid)
        try:
            while not closing:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                if mtype == "start":
                    async with session_lock(sid):
                        says = await asyncio.to_thread(sess.start)
                    await speak(says)
                    notify(sid)
                elif mtype == "buyer":
                    raw_text = msg.get("text")
                    if not isinstance(raw_text, str):
                        continue
                    text = raw_text[:MAX_BUYER_TEXT_LEN]
                    if not text.strip():
                        continue
                    t0 = clock()
                    async with session_lock(sid):
                        says = await asyncio.to_thread(sess.hear, "buyer", text)
                    await speak(says, on_first=lambda: sess.note_latency((clock() - t0) * 1000.0))
                    notify(sid)
                elif mtype == "interrupt":
                    heard = msg.get("heard")
                    async with session_lock(sid):
                        await asyncio.to_thread(sess.interrupted, str(heard) if heard is not None else "")
                    notify(sid)
                elif mtype == "check":
                    async with session_lock(sid):
                        says = await asyncio.to_thread(sess.manual_check)
                    await speak(says)
                    notify(sid)
                if closing:
                    end_reason = "hang_up"
                    break
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.warning("Browser WebSocket error for session %s", sid)
            end_reason = "error"
        finally:
            if timeout_task is not None and not timeout_task.done():
                timeout_task.cancel()
            if active_calls.get(sid) is not None and active_calls[sid].kind == "browser":
                active_calls.pop(sid, None)
            if sess.phase != "ended":
                sess.end(end_reason)
            notify(sid)

    @app.post("/twilio/voice")
    async def twilio_voice(request: Request) -> Response:
        params = await validate_twilio_post(request, "/twilio/voice")
        caller = _caller_key(params.get("From", ""))
        if not limits.allow(caller, cfg.caller_daily_calls, ONE_DAY_SECONDS):
            return _twiml_response(twilio.goodbye(BUSY_LINE))
        if not limits.allow("calls", cfg.daily_calls, ONE_DAY_SECONDS):
            return _twiml_response(twilio.goodbye(BUSY_LINE))
        return _twiml_response(twilio.ask_code(cfg.public_url + "/twilio/code", ASK_CODE_LINE))

    @app.post("/twilio/code")
    async def twilio_code(request: Request) -> Response:
        params = await validate_twilio_post(request, "/twilio/code")
        call_sid = params.get("CallSid", "")
        digits = params.get("Digits", "").strip()
        sess = None

        if digits == "":
            code_attempts.pop(call_sid, None)
            sess = create_session(scenario=Scenario(), supplier_mode="auto", register_code=False)
        else:
            matched_sid = by_code.get(digits)
            candidate = sessions.get(matched_sid) if matched_sid is not None else None
            if candidate is not None and candidate.phase == "waiting":
                by_code.pop(digits, None)
                code_attempts.pop(call_sid, None)
                sess = candidate
            else:
                attempts = code_attempts.get(call_sid, 0) + 1
                if attempts < MAX_CODE_ATTEMPTS:
                    code_attempts[call_sid] = attempts
                    return _twiml_response(twilio.ask_code(cfg.public_url + "/twilio/code", RETRY_CODE_LINE))
                code_attempts.pop(call_sid, None)
                sess = create_session(scenario=Scenario(), supplier_mode="auto", register_code=False)

        wss_url = _relay_wss_url(cfg.public_url)
        token_pass = _make_pass(cfg.twilio_auth_token, sess.id, call_sid)
        twiml = twilio.relay_twiml(
            wss_url,
            {"s": sess.id, "pass": token_pass},
            cfg.tts_provider,
            {"copilot": cfg.copilot_voice, "supplier": cfg.supplier_voice},
        )
        notify(sess.id)
        return _twiml_response(twiml)

    @app.websocket("/twilio/relay")
    async def twilio_relay(websocket: WebSocket) -> None:
        if not cfg.phone_ready:
            await websocket.close(code=1008)
            return

        wss_url = _relay_wss_url(cfg.public_url)
        sig = websocket.headers.get("X-Twilio-Signature", "")
        if not twilio.socket_ok(cfg.twilio_auth_token, wss_url, sig):
            await websocket.close(code=1008)
            return

        await websocket.accept()
        sess: Any = None
        sid = ""
        call_sid = ""
        entered = False
        registered = False
        closing = False
        end_reason = "disconnect"
        timeout_task: Optional[asyncio.Task[None]] = None
        speak_lock = asyncio.Lock()

        async def send_and_hang_up(says: list[Say]) -> None:
            words = sum(len(s.text.split()) for s in says)
            await asyncio.sleep(words / 2.5 + 1.0)
            await websocket.send_text(twilio.end_message())
            try:
                await websocket.close()
            except Exception:
                pass

        async def speak(
            says: list[Say],
            on_first: Optional[Callable[[], None]] = None,
            force_end: bool = False,
        ) -> bool:
            nonlocal closing
            first_sent = False
            async with speak_lock:
                for say in says:
                    await websocket.send_text(twilio.say_message(say.role, say.text, say.interruptible))
                    if not first_sent:
                        first_sent = True
                        if on_first is not None:
                            on_first()
                if (sess.hang_up or force_end) and not closing:
                    closing = True
                    await send_and_hang_up(says)
            return first_sent

        async def call_timeout() -> None:
            nonlocal end_reason
            await asyncio.sleep(cfg.max_call_seconds)
            end_reason = "timeout"
            await speak(
                [Say(role="copilot", text=TIMEOUT_LINE, interruptible=False)],
                force_end=True,
            )
            if sess is not None and sess.phase != "ended":
                sess.end("timeout")
            if sid:
                notify(sid)

        try:
            try:
                raw_setup = await asyncio.wait_for(websocket.receive_text(), timeout=SETUP_TIMEOUT_SECONDS)
                setup = json.loads(raw_setup)
            except (asyncio.TimeoutError, json.JSONDecodeError, ValueError):
                await websocket.close(code=1008)
                return

            if not isinstance(setup, dict) or setup.get("type") != "setup":
                await websocket.close(code=1008)
                return
            if setup.get("accountSid") != cfg.twilio_account_sid:
                await websocket.close(code=1008)
                return

            call_sid = str(setup.get("callSid") or "")
            custom = setup.get("customParameters")
            if not isinstance(custom, dict) or not call_sid:
                await websocket.close(code=1008)
                return

            sid = str(custom.get("s") or "")
            given_pass = str(custom.get("pass") or "")
            expected_pass = _make_pass(cfg.twilio_auth_token, sid, call_sid)
            if not sid or not hmac.compare_digest(expected_pass.encode(), given_pass.encode()):
                await websocket.close(code=1008)
                return

            sess = sessions.get(sid)
            if sess is None or sess.phase in ("live", "ended") or sid in active_calls:
                await websocket.close(code=1008)
                return

            if not limits.enter(call_sid):
                busy = Say(role="copilot", text=BUSY_LINE, interruptible=False)
                await websocket.send_text(twilio.say_message(busy.role, busy.text, busy.interruptible))
                end_reason = "busy"
                closing = True
                await send_and_hang_up([busy])
                return

            entered = True
            release_code(sess)
            active_calls[sid] = _CallTransport(kind="phone", speak=speak)
            registered = True
            timeout_task = asyncio.create_task(call_timeout())

            async with session_lock(sid):
                start_says = await asyncio.to_thread(sess.start)
            await speak(start_says)
            notify(sid)
            if closing:
                end_reason = "hang_up"

            async def _thinking_watch(done_ev: asyncio.Event) -> None:
                try:
                    await asyncio.wait_for(done_ev.wait(), timeout=THINKING_DELAY_SECONDS)
                except asyncio.TimeoutError:
                    session_thinking[sid] = True
                    notify(sid)

            while not closing:
                raw_msg = await websocket.receive_text()
                try:
                    msg = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                if mtype == "prompt":
                    voice_prompt = msg.get("voicePrompt")
                    if msg.get("last") is True and isinstance(voice_prompt, str) and voice_prompt.strip():
                        t0 = clock()
                        done_ev = asyncio.Event()
                        watch_task = asyncio.create_task(_thinking_watch(done_ev))
                        try:
                            async with session_lock(sid):
                                says = await asyncio.to_thread(sess.hear, "buyer", voice_prompt)
                        finally:
                            done_ev.set()
                            if not watch_task.done():
                                watch_task.cancel()
                            try:
                                await watch_task
                            except (asyncio.CancelledError, Exception):
                                pass
                            session_thinking[sid] = False
                        await speak(says, on_first=lambda: sess.note_latency((clock() - t0) * 1000.0))
                        notify(sid)
                elif mtype == "interrupt":
                    heard = msg.get("utteranceUntilInterrupt")
                    async with session_lock(sid):
                        await asyncio.to_thread(sess.interrupted, str(heard) if heard is not None else "")
                    notify(sid)
                elif mtype == "dtmf":
                    if str(msg.get("digit") or "") == "1":
                        async with session_lock(sid):
                            says = await asyncio.to_thread(sess.manual_check)
                        await speak(says)
                        notify(sid)
                elif mtype == "error":
                    desc = str(msg.get("description") or msg.get("error") or "unknown relay error")
                    logger.warning("Twilio relay error: %s", desc[:300])
                if closing:
                    end_reason = "hang_up"
                    break
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.warning("Twilio relay handler error")
            end_reason = "error"
        finally:
            if timeout_task is not None and not timeout_task.done():
                timeout_task.cancel()
            if sid:
                session_thinking[sid] = False
            if registered and active_calls.get(sid) is not None and active_calls[sid].kind == "phone":
                active_calls.pop(sid, None)
            if entered:
                limits.leave(call_sid)
            if sess is not None and sess.phase != "ended":
                sess.end(end_reason)
            if sid:
                notify(sid)

    @app.post("/twilio/status")
    async def twilio_status(request: Request) -> Response:
        await validate_twilio_post(request, "/twilio/status")
        return Response(status_code=204)

    return app


app = create_app() if importlib.util.find_spec("app.session") is not None else None
