import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { fetchSoundboard, sendSupplierLine, sendSupplierText } from "../api";
import { useSession } from "../hooks/useSession";
import type { ApiError, SoundboardLine, Utterance } from "../types";
import { MicIcon } from "./Icons";
import Transcript from "./Transcript";

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0?: { transcript?: string };
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionErrorEventLike {
  error?: string;
}

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onstart: (() => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition || win.webkitSpeechRecognition || null;
}

interface StatusMessage {
  text: string;
  kind: "" | "success" | "error";
}

function formatSupplierError(err: unknown, notFoundFallback: string): string {
  const apiErr = err as Partial<ApiError>;
  if (apiErr.status === 409) {
    return "No call is live yet.";
  }
  if (apiErr.status === 429) {
    return "Slow down a little.";
  }
  if (apiErr.status === 404) {
    return apiErr.detail || notFoundFallback;
  }
  if (apiErr.status === 422) {
    return apiErr.detail || "Please enter a line to send.";
  }
  if (apiErr.status) {
    return apiErr.detail || "Could not send line.";
  }
  return "Could not reach the server. Please try again.";
}

export default function Soundboard() {
  const [sessionId] = useState<string | null>(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get("id");
  });
  const [lines, setLines] = useState<SoundboardLine[]>([]);
  const [loadingLines, setLoadingLines] = useState(Boolean(sessionId));
  const [busyLineId, setBusyLineId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [sendingText, setSendingText] = useState(false);
  const [localSays, setLocalSays] = useState<Utterance[]>([]);
  const [listening, setListening] = useState(false);
  const [micSupported] = useState(() => getSpeechRecognitionCtor() !== null);

  const [lineStatus, setLineStatus] = useState<StatusMessage>(() =>
    sessionId
      ? { text: "", kind: "" }
      : { text: "No session id found in the URL.", kind: "error" }
  );
  const [sayStatus, setSayStatus] = useState<StatusMessage>({ text: "", kind: "" });

  const mountedRef = useRef(true);
  const sessionIdRef = useRef<string | null>(sessionId);
  sessionIdRef.current = sessionId;
  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const listeningRef = useRef(false);

  const { snapshot } = useSession(sessionId);

  const appendLocalSupplierLine = useCallback((text: string) => {
    const cleaned = text.trim();
    if (!cleaned) return;
    setLocalSays((prev) => [
      ...prev,
      {
        id: `sb-local-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        speaker: "supplier",
        text: cleaned,
        at: null,
        interrupted: false,
      },
    ]);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    setLocalSays([]);
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    setLoadingLines(true);
    fetchSoundboard(sessionId, controller.signal)
      .then((res) => {
        setLines(res.lines || []);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        const apiErr = err as Partial<ApiError>;
        if (apiErr.status === 404) {
          setLineStatus({ text: "Session not found.", kind: "error" });
        } else if (apiErr.status) {
          setLineStatus({ text: "Could not load soundboard lines.", kind: "error" });
        } else {
          setLineStatus({
            text: "Could not reach the server to load lines.",
            kind: "error",
          });
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingLines(false);
        }
      });

    return () => controller.abort();
  }, [sessionId]);

  const sendCustomText = useCallback(
    async (rawText: string, clearDraft: boolean): Promise<boolean> => {
      const sid = sessionIdRef.current;
      const text = rawText.trim();
      if (!sid) {
        setSayStatus({ text: "No session id found in the URL.", kind: "error" });
        return false;
      }
      if (!text) return false;

      if (clearDraft) setSendingText(true);
      try {
        await sendSupplierText(sid, text);
        if (!mountedRef.current) return true;
        appendLocalSupplierLine(text);
        if (clearDraft) setDraft("");
        setSayStatus({ text: `Sent: "${text}"`, kind: "success" });
        return true;
      } catch (err) {
        if (mountedRef.current) {
          setSayStatus({
            text: formatSupplierError(
              err,
              "Session not found or not in soundboard mode."
            ),
            kind: "error",
          });
        }
        return false;
      } finally {
        if (clearDraft && mountedRef.current) {
          setSendingText(false);
        }
      }
    },
    [appendLocalSupplierLine]
  );

  // Web Speech API setup (en-US, final results only; sends each final result immediately).
  useEffect(() => {
    const SpeechRec = getSpeechRecognitionCtor();
    if (!SpeechRec) return;

    const rec = new SpeechRec();
    rec.lang = "en-US";
    rec.continuous = false;
    rec.interimResults = false;

    rec.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        const transcript = res && res.isFinal ? res[0]?.transcript : "";
        if (transcript && transcript.trim()) {
          void sendCustomText(transcript, false);
        }
      }
    };

    rec.onstart = () => {
      listeningRef.current = true;
      if (mountedRef.current) {
        setListening(true);
        setSayStatus({ text: "Listening… speak your line.", kind: "" });
      }
    };

    rec.onerror = (event) => {
      listeningRef.current = false;
      if (mountedRef.current) {
        setListening(false);
        if (event?.error === "aborted") return;
        const msg =
          event?.error === "no-speech"
            ? "No speech heard. Try again or type your line below."
            : event?.error === "not-allowed"
              ? "Microphone permission was denied. You can type your line instead."
              : "Microphone error. You can type your line instead.";
        setSayStatus({ text: msg, kind: "error" });
      }
    };

    rec.onend = () => {
      listeningRef.current = false;
      if (mountedRef.current) {
        setListening(false);
      }
    };

    recRef.current = rec;
    return () => {
      rec.onresult = null;
      rec.onstart = null;
      rec.onerror = null;
      rec.onend = null;
      if (listeningRef.current) {
        try {
          rec.stop();
        } catch {
          // ignore
        }
      }
      listeningRef.current = false;
      recRef.current = null;
    };
  }, [sendCustomText]);

  const handleToggleMic = () => {
    const rec = recRef.current;
    if (!rec) return;
    if (listeningRef.current) {
      try {
        rec.stop();
      } catch {
        // ignore
      }
      return;
    }
    if (!sessionId) {
      setSayStatus({ text: "No session id found in the URL.", kind: "error" });
      return;
    }
    try {
      rec.start();
    } catch {
      setSayStatus({ text: "Could not start microphone.", kind: "error" });
    }
  };

  const handleSubmitText = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (sendingText || !draft.trim()) return;
    void sendCustomText(draft, true);
  };

  const handleSendLine = async (line: SoundboardLine) => {
    if (!sessionId || busyLineId) return;
    setBusyLineId(line.id);
    try {
      await sendSupplierLine(sessionId, line.id);
      if (line.text) {
        appendLocalSupplierLine(line.text);
      }
      setLineStatus({ text: `Sent: ${line.label}`, kind: "success" });
    } catch (err) {
      setLineStatus({
        text: formatSupplierError(err, "Session or line not found."),
        kind: "error",
      });
    } finally {
      setBusyLineId(null);
    }
  };

  const phaseBadge = !sessionId
    ? { cls: "chip-stale", label: "Missing session" }
    : snapshot?.phase === "live"
      ? { cls: "chip-agreed", label: "Live" }
      : snapshot?.phase === "ended"
        ? { cls: "chip-open", label: "Call ended" }
        : { cls: "chip-proposed", label: "Waiting for call" };

  return (
    <div className="sb-shell">
      <header className="sb-header">
        <div>
          <div className="topbar-brand">
            <span className="brand-mark" aria-hidden="true" />
            <h1 className="sb-title">Supplier Console</h1>
          </div>
          <p className="sb-subtitle">
            {sessionId
              ? `Session ${sessionId}`
              : "Open this page from the link inside an active session."}
          </p>
        </div>
        <span className={`chip ${phaseBadge.cls}`}>
          {snapshot?.phase === "live" && (
            <span className="live-dot" aria-hidden="true" />
          )}
          {phaseBadge.label}
        </span>
      </header>

      <p className="sb-intro">
        You are the supplier. Speak naturally; the buyer hears your words in the
        supplier&apos;s voice. The copilot listens to both of you and only speaks before
        the buyer hangs up with something unresolved.
      </p>

      <main className="sb-layout">
        <div className="sb-console">
          <section className="card" aria-labelledby="sb-say-heading">
            <div className="card-head">
              <h2 className="card-title" id="sb-say-heading">
                Say it yourself
              </h2>
            </div>

            <form onSubmit={handleSubmitText} className="sb-say-form" noValidate>
              <div className="sb-say-controls">
                {micSupported && (
                  <button
                    type="button"
                    className={`btn ${listening ? "btn-recording" : "btn-secondary"}`}
                    aria-pressed={listening}
                    disabled={!sessionId}
                    onClick={handleToggleMic}
                  >
                    <MicIcon />
                    <span>{listening ? "Listening…" : "Speak"}</span>
                  </button>
                )}
                <input
                  id="sb-say-input"
                  type="text"
                  className="input sb-say-input"
                  aria-label="Supplier message"
                  placeholder="Type what you want to say as the supplier..."
                  autoComplete="off"
                  value={draft}
                  disabled={!sessionId}
                  onChange={(e) => setDraft(e.target.value)}
                />
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={!sessionId || sendingText || !draft.trim()}
                >
                  {sendingText ? "Sending…" : "Send"}
                </button>
              </div>

              {!micSupported && (
                <p className="sb-mic-note">
                  Voice input isn&apos;t supported in this browser. Type your line above
                  instead.
                </p>
              )}
            </form>

            {sayStatus.text && (
              <p
                className={`sb-status sb-say-status ${sayStatus.kind ? `is-${sayStatus.kind}` : ""}`}
                role={sayStatus.kind === "error" ? "alert" : "status"}
                aria-live="polite"
              >
                {sayStatus.text}
              </p>
            )}
          </section>

          <section className="card" aria-labelledby="sb-lines-heading">
            <div className="card-head">
              <h2 className="card-title" id="sb-lines-heading">
                Lines
              </h2>
            </div>

            {lineStatus.text && (
              <p
                className={`sb-status ${lineStatus.kind ? `is-${lineStatus.kind}` : ""}`}
                role={lineStatus.kind === "error" ? "alert" : "status"}
                aria-live="polite"
              >
                {lineStatus.text}
              </p>
            )}

            {loadingLines ? (
              <p className="empty-state">Loading lines...</p>
            ) : lines.length === 0 ? (
              sessionId ? (
                <p className="empty-state">No lines available for this session.</p>
              ) : null
            ) : (
              <div className="sb-lines">
                {lines.map((line) => (
                  <button
                    key={line.id}
                    type="button"
                    className="sb-line-btn"
                    disabled={busyLineId === line.id}
                    onClick={() => void handleSendLine(line)}
                  >
                    <span className="sb-line-label">{line.label || line.id}</span>
                    <span className="sb-line-text">{line.text || ""}</span>
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>

        <Transcript
          title="Live transcript"
          serverItems={snapshot?.transcript || []}
          localSays={localSays}
          thinking={Boolean(snapshot?.thinking)}
          maxHeight={560}
        />
      </main>
    </div>
  );
}
