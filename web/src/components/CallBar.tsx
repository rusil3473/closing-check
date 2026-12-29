import { useState, type FormEvent } from "react";
import type { SupplierMode } from "../types";
import { MicIcon, PhoneIcon } from "./Icons";

interface CallBarProps {
  sessionId: string;
  phoneNumber: string | null;
  phoneReady: boolean;
  code: string;
  supplierMode: SupplierMode;
  micSupported: boolean;
  listening: boolean;
  browserStatus: string;
  voiceUnavailable: boolean;
  onSendText: (text: string) => void;
  onToggleMic: () => void;
  onCheckNow: () => void;
}

export default function CallBar({
  sessionId,
  phoneNumber,
  phoneReady,
  code,
  supplierMode,
  micSupported,
  listening,
  browserStatus,
  voiceUnavailable,
  onSendText,
  onToggleMic,
  onCheckNow,
}: CallBarProps) {
  const [draft, setDraft] = useState("");
  const soundboardHref = `/soundboard?id=${encodeURIComponent(sessionId)}`;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed) return;
    setDraft("");
    onSendText(trimmed);
  };

  return (
    <section className="call-bar card" aria-label="Call controls">
      <div className="call-bar-top">
        {phoneNumber ? (
          <div className="call-dial">
            <span className="call-dial-item">
              <PhoneIcon />
              <span className="call-label">Call</span>
              <span className="call-phone num">{phoneNumber}</span>
            </span>
            <span className="call-dial-divider" aria-hidden="true" />
            <span className="call-dial-item">
              <span className="call-label">then enter code</span>
              <span className="code-digits num" aria-label={`Code ${code.split("").join(" ")}`}>
                {code}
              </span>
            </span>
          </div>
        ) : (
          <div className="call-missing">
            {phoneReady
              ? "Phone line ready."
              : "Phone line not configured. Use the browser version below."}
          </div>
        )}

        {phoneNumber && !phoneReady && (
          <div className="call-missing-note">
            Phone line not configured. Use the browser version below.
          </div>
        )}

        {supplierMode === "soundboard" && (
          <div className="soundboard-pill">
            <a
              href={soundboardHref}
              target="_blank"
              rel="noopener noreferrer"
              className="soundboard-anchor"
            >
              Open supplier soundboard
            </a>
            <span className="soundboard-note">
              Open this on a second screen for the person playing the supplier.
            </span>
          </div>
        )}
      </div>

      <form onSubmit={handleSubmit} className="browser-form" noValidate>
        <label htmlFor="buyer-input" className="browser-label">
          Try in the browser
        </label>
        <div className="browser-controls">
          <input
            id="buyer-input"
            type="text"
            className="input browser-input"
            placeholder="Say what you need, counter a price, or try ending the call..."
            autoComplete="off"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <button type="submit" className="btn btn-primary">
            Send
          </button>
          {micSupported && (
            <button
              type="button"
              className={`btn ${listening ? "btn-recording" : "btn-secondary"}`}
              aria-pressed={listening}
              onClick={onToggleMic}
            >
              <MicIcon />
              <span>{listening ? "Stop" : "Speak"}</span>
            </button>
          )}
          <button type="button" className="btn btn-secondary" onClick={onCheckNow}>
            Check now
          </button>
        </div>
      </form>

      {(browserStatus || voiceUnavailable) && (
        <div className="browser-meta">
          {browserStatus && (
            <p className="browser-status" aria-live="polite">
              {browserStatus}
            </p>
          )}
          {voiceUnavailable && (
            <p className="voice-note" aria-live="polite">
              Voice unavailable
            </p>
          )}
        </div>
      )}
    </section>
  );
}
