import { useEffect, useRef } from "react";
import { formatTime, speakerLabel } from "../format";
import type { LatencyStats, Utterance } from "../types";

interface TranscriptProps {
  serverItems: Utterance[];
  localSays?: Utterance[];
  thinking?: boolean;
  latency?: LatencyStats | null;
  maxHeight?: number;
  title?: string;
}

export default function Transcript({
  serverItems,
  localSays = [],
  thinking = false,
  latency = null,
  maxHeight,
  title = "Transcript",
}: TranscriptProps) {
  const listRef = useRef<HTMLDivElement | null>(null);
  const prevCountRef = useRef(0);

  const pendingLocals = localSays.filter(
    (loc) =>
      !serverItems.some(
        (srv) => srv.speaker === loc.speaker && srv.text === loc.text
      )
  );
  const combined = [...serverItems, ...pendingLocals];
  const displayCount = combined.length + (thinking ? 1 : 0);

  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const nearBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 40;
    if (nearBottom || displayCount > prevCountRef.current) {
      el.scrollTop = el.scrollHeight;
    }
    prevCountRef.current = displayCount;
  }, [displayCount]);

  return (
    <section className="card transcript-card" aria-labelledby="transcript-heading">
      <div className="card-head">
        <h2 className="card-title" id="transcript-heading">
          {title}
        </h2>
        {latency && latency.count > 0 && latency.median !== null && (
          <span className="latency-note num">
            Response time {Math.round(Number(latency.median))} ms
          </span>
        )}
      </div>

      <div
        ref={listRef}
        className="transcript-list"
        style={maxHeight ? { maxHeight } : undefined}
        aria-live="polite"
      >
        {combined.length === 0 && !thinking ? (
          <p className="empty-state">No speech recorded yet.</p>
        ) : (
          <>
            {combined.map((u) => (
              <div key={u.id} className={`utterance-row role-${u.speaker || "buyer"}`}>
                <div className="utterance-head">
                  <span className="utterance-speaker">{speakerLabel(u.speaker)}</span>
                  <span className="utterance-time num">
                    {u.at !== null && u.at !== undefined ? formatTime(u.at) : ""}
                  </span>
                </div>
                <p className="utterance-text">
                  {u.text}
                  {u.interrupted && (
                    <span className="utterance-cutoff"> — cut off</span>
                  )}
                </p>
              </div>
            ))}

            {thinking && (
              <div className="utterance-row role-supplier utterance-thinking">
                <div className="utterance-head">
                  <span className="utterance-speaker">Supplier</span>
                </div>
                <p className="utterance-text thinking-inline">
                  <span>Supplier is thinking…</span>
                  <span className="thinking-dots" aria-hidden="true">
                    <span />
                    <span />
                    <span />
                  </span>
                </p>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
