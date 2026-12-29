import { useCallback, useEffect, useRef, useState } from "react";
import { fetchTtsAudio } from "../api";
import type { BrowserSayMessage, BrowserServerMessage, Utterance } from "../types";

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0?: { transcript?: string };
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onspeechstart: (() => void) | null;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onstart: (() => void) | null;
  onerror: (() => void) | null;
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

interface ActiveAudio {
  role: "copilot" | "supplier";
  text: string;
  audio: HTMLAudioElement;
  url: string;
}

interface QueueItem {
  role: "copilot" | "supplier";
  text: string;
  audioPromise: Promise<Blob | null>;
  controller: AbortController;
}

function getHeardWords(text: string, currentTime: number, duration: number): string {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "";
  if (!Number.isFinite(duration) || duration <= 0) return "";
  const ratio = Math.min(1, Math.max(0, currentTime / duration));
  const count = Math.min(words.length, Math.max(0, Math.round(words.length * ratio)));
  return words.slice(0, count).join(" ");
}

export interface BrowserCallState {
  localSays: Utterance[];
  browserStatus: string;
  voiceUnavailable: boolean;
  isCopilotSpeaking: boolean;
  listening: boolean;
  micSupported: boolean;
  sendBuyerText: (rawText: string) => void;
  checkNow: () => void;
  toggleMic: () => void;
}

export function useBrowserCall(
  sessionId: string | null,
  enabled: boolean
): BrowserCallState {
  const [localSays, setLocalSays] = useState<Utterance[]>([]);
  const [browserStatus, setBrowserStatus] = useState("");
  const [voiceUnavailable, setVoiceUnavailable] = useState(false);
  const [isCopilotSpeaking, setIsCopilotSpeaking] = useState(false);
  const [listening, setListening] = useState(false);
  const [micSupported] = useState(() => getSpeechRecognitionCtor() !== null);

  const wsRef = useRef<WebSocket | null>(null);
  const wsReadyRef = useRef(false);
  const wsPendingRef = useRef<Array<Record<string, unknown>>>([]);
  const endedRef = useRef(false);
  const mountedRef = useRef(true);
  const sessionIdRef = useRef<string | null>(sessionId);
  sessionIdRef.current = sessionId;

  const queueRef = useRef<QueueItem[]>([]);
  const activeRef = useRef<ActiveAudio | null>(null);
  const pumpingRef = useRef(false);
  const playbackEpochRef = useRef(0);
  const voiceFailedRef = useRef(false);
  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const listeningRef = useRef(false);

  const stopPlayback = useCallback((reportInterrupt: boolean) => {
    playbackEpochRef.current += 1;

    let shouldSendInterrupt = false;
    let heard = "";

    const active = activeRef.current;
    if (active) {
      shouldSendInterrupt = reportInterrupt;
      if (reportInterrupt) {
        heard = getHeardWords(
          active.text,
          active.audio.currentTime || 0,
          active.audio.duration
        );
      }
      activeRef.current = null;
      try {
        active.audio.onended = null;
        active.audio.onerror = null;
        active.audio.pause();
        active.audio.src = "";
      } catch {
        // ignore audio stop errors
      }
      URL.revokeObjectURL(active.url);
    }

    const pending = queueRef.current;
    queueRef.current = [];
    for (const item of pending) {
      item.controller.abort();
    }
    pumpingRef.current = false;

    if (mountedRef.current) {
      setIsCopilotSpeaking(false);
    }

    if (shouldSendInterrupt && wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "interrupt", heard }));
    }
  }, []);

  const pumpQueue = useCallback(async () => {
    if (pumpingRef.current || activeRef.current || queueRef.current.length === 0) {
      return;
    }
    pumpingRef.current = true;
    const epoch = playbackEpochRef.current;

    while (queueRef.current.length > 0) {
      if (epoch !== playbackEpochRef.current) {
        pumpingRef.current = false;
        return;
      }
      const next = queueRef.current.shift();
      if (!next) continue;

      const blob = await next.audioPromise;
      if (epoch !== playbackEpochRef.current) {
        pumpingRef.current = false;
        return;
      }
      if (!blob) {
        continue;
      }

      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      const entry: ActiveAudio = {
        role: next.role,
        text: next.text,
        audio,
        url,
      };
      activeRef.current = entry;

      if (mountedRef.current) {
        setIsCopilotSpeaking(next.role === "copilot");
      }

      await new Promise<void>((resolve) => {
        let settled = false;
        const finish = (failed: boolean) => {
          if (settled) return;
          settled = true;
          audio.onended = null;
          audio.onerror = null;
          if (activeRef.current === entry) {
            activeRef.current = null;
            URL.revokeObjectURL(url);
          }
          if (failed && !voiceFailedRef.current && epoch === playbackEpochRef.current) {
            voiceFailedRef.current = true;
            if (mountedRef.current) {
              setVoiceUnavailable(true);
            }
          }
          resolve();
        };
        audio.onended = () => finish(false);
        audio.onerror = () => finish(true);
        const playPromise = audio.play();
        if (playPromise && typeof playPromise.catch === "function") {
          playPromise.catch(() => finish(true));
        }
      });

      if (mountedRef.current && epoch === playbackEpochRef.current) {
        setIsCopilotSpeaking(false);
      }
    }

    pumpingRef.current = false;
  }, []);

  const enqueueSay = useCallback(
    (msg: BrowserSayMessage) => {
      const text = msg.text || "";
      const role = msg.role || "supplier";
      setLocalSays((prev) => [
        ...prev,
        {
          id: `local-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          speaker: role,
          text,
          at: null,
          interrupted: false,
        },
      ]);

      if (!text.trim() || voiceFailedRef.current) {
        return;
      }

      const controller = new AbortController();
      const audioPromise = fetchTtsAudio(text, role, controller.signal).catch(() => {
        if (!controller.signal.aborted && !voiceFailedRef.current && mountedRef.current) {
          voiceFailedRef.current = true;
          setVoiceUnavailable(true);
        }
        return null;
      });

      queueRef.current.push({ role, text, audioPromise, controller });
      void pumpQueue();
    },
    [pumpQueue]
  );

  const ensureSocket = useCallback(() => {
    const sid = sessionIdRef.current;
    if (!sid || endedRef.current) return;
    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN ||
        wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/api/sessions/${encodeURIComponent(sid)}/browser`;
    const ws = new WebSocket(url);
    wsRef.current = ws;
    wsReadyRef.current = false;

    ws.onopen = () => {
      if (wsRef.current !== ws) return;
      wsReadyRef.current = true;
      ws.send(JSON.stringify({ type: "start" }));
      const pending = wsPendingRef.current.splice(0, wsPendingRef.current.length);
      for (const msg of pending) {
        ws.send(JSON.stringify(msg));
      }
    };

    ws.onmessage = (event) => {
      if (wsRef.current !== ws || !event.data) return;
      let msg: BrowserServerMessage | null = null;
      try {
        msg = JSON.parse(String(event.data)) as BrowserServerMessage;
      } catch {
        return;
      }
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "say") {
        enqueueSay(msg);
      } else if (msg.type === "end") {
        endedRef.current = true;
        if (mountedRef.current) {
          setBrowserStatus("Browser call ended.");
        }
        try {
          ws.close();
        } catch {
          // ignore close error
        }
      }
    };

    ws.onerror = () => {
      if (wsRef.current !== ws || !mountedRef.current) return;
      setBrowserStatus("Browser audio connection interrupted.");
    };

    ws.onclose = () => {
      if (wsRef.current !== ws) return;
      wsReadyRef.current = false;
      wsRef.current = null;
    };
  }, [enqueueSay]);

  const sendWsMessage = useCallback(
    (msg: Record<string, unknown>) => {
      if (!sessionIdRef.current) return;
      if (endedRef.current) {
        setBrowserStatus("The call has ended. Start a new session to talk again.");
        return;
      }
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN && wsReadyRef.current) {
        wsRef.current.send(JSON.stringify(msg));
      } else {
        wsPendingRef.current.push(msg);
        ensureSocket();
      }
    },
    [ensureSocket]
  );

  // Typed lines stop local playback but NEVER send an interrupt.
  const sendBuyerText = useCallback(
    (rawText: string) => {
      const text = rawText.trim();
      if (!text) return;
      stopPlayback(false);
      sendWsMessage({ type: "buyer", text });
      setBrowserStatus("");
    },
    [sendWsMessage, stopPlayback]
  );

  const checkNow = useCallback(() => {
    sendWsMessage({ type: "check" });
    setBrowserStatus("Checking open terms...");
  }, [sendWsMessage]);

  const sendVoiceText = useCallback(
    (rawText: string) => {
      const text = rawText.trim();
      if (!text) return;
      stopPlayback(true);
      sendWsMessage({ type: "buyer", text });
      setBrowserStatus("");
    },
    [sendWsMessage, stopPlayback]
  );

  // Lifecycle: reset state when session changes, auto-open WS when enabled (phone not ready).
  useEffect(() => {
    mountedRef.current = true;
    endedRef.current = false;
    voiceFailedRef.current = false;
    wsPendingRef.current = [];
    setLocalSays([]);
    setBrowserStatus("");
    setVoiceUnavailable(false);
    setIsCopilotSpeaking(false);

    if (sessionId && enabled) {
      ensureSocket();
    }

    return () => {
      stopPlayback(false);
      if (recRef.current && listeningRef.current) {
        try {
          recRef.current.stop();
        } catch {
          // ignore
        }
      }
      listeningRef.current = false;
      setListening(false);
      if (wsRef.current) {
        const ws = wsRef.current;
        wsRef.current = null;
        wsReadyRef.current = false;
        try {
          ws.close();
        } catch {
          // ignore
        }
      }
    };
  }, [sessionId, enabled, ensureSocket, stopPlayback]);

  // Web Speech API setup (final results only, en-US).
  useEffect(() => {
    const SpeechRec = getSpeechRecognitionCtor();
    if (!SpeechRec) return;

    const rec = new SpeechRec();
    rec.lang = "en-US";
    rec.continuous = false;
    rec.interimResults = false;

    rec.onspeechstart = () => {
      stopPlayback(true);
    };

    rec.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        const transcript = res && res.isFinal ? res[0]?.transcript : "";
        if (transcript) {
          sendVoiceText(transcript);
        }
      }
    };

    rec.onstart = () => {
      listeningRef.current = true;
      if (mountedRef.current) {
        setListening(true);
        setBrowserStatus("Listening...");
      }
    };

    rec.onerror = () => {
      listeningRef.current = false;
      if (mountedRef.current) {
        setListening(false);
        setBrowserStatus("Microphone error. You can type your line instead.");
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
      rec.onspeechstart = null;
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
      recRef.current = null;
    };
  }, [sendVoiceText, stopPlayback]);

  useEffect(() => {
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const toggleMic = useCallback(() => {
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
    stopPlayback(true);
    try {
      rec.start();
    } catch {
      setBrowserStatus("Could not start microphone.");
    }
  }, [stopPlayback]);

  return {
    localSays,
    browserStatus,
    voiceUnavailable,
    isCopilotSpeaking,
    listening,
    micSupported,
    sendBuyerText,
    checkNow,
    toggleMic,
  };
}
