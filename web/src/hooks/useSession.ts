import { useEffect, useState } from "react";
import { fetchSession } from "../api";
import type { SessionSnapshot } from "../types";

export function useSession(sessionId: string | null): {
  snapshot: SessionSnapshot | null;
  error: string | null;
} {
  const [snapshot, setSnapshot] = useState<SessionSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSnapshot(null);
    setError(null);
    if (!sessionId) return;

    let cancelled = false;
    let pollTimer: number | null = null;
    let es: EventSource | null = null;

    const startPolling = () => {
      if (pollTimer !== null || cancelled) return;
      const pollOnce = async () => {
        if (cancelled) return;
        try {
          const next = await fetchSession(sessionId);
          if (!cancelled) {
            setSnapshot(next);
            setError(null);
          }
        } catch {
          if (!cancelled) {
            setError("Could not reach the server.");
          }
        }
      };
      void pollOnce();
      pollTimer = window.setInterval(pollOnce, 2000);
    };

    if (typeof EventSource === "undefined") {
      startPolling();
    } else {
      es = new EventSource(`/api/sessions/${encodeURIComponent(sessionId)}/stream`);
      es.onmessage = (event) => {
        if (!event.data || cancelled) return;
        try {
          const next = JSON.parse(event.data) as SessionSnapshot;
          setSnapshot(next);
          setError(null);
        } catch {
          // ignore malformed chunk
        }
      };
      es.onerror = () => {
        if (es) {
          es.close();
          es = null;
        }
        startPolling();
      };
    }

    return () => {
      cancelled = true;
      if (es) {
        es.close();
      }
      if (pollTimer !== null) {
        window.clearInterval(pollTimer);
      }
    };
  }, [sessionId]);

  return { snapshot, error };
}
