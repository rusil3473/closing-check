import type { SupplierMode, SupplierSource } from "../types";

interface ParticipantsProps {
  supplierMode: SupplierMode;
  supplierSource?: SupplierSource;
  isCopilotSpeaking: boolean;
  thinking: boolean;
}

function supplierLabel(
  supplierMode: SupplierMode,
  supplierSource?: SupplierSource
): string {
  if (supplierSource === "ai") return "Supplier · AI";
  if (supplierSource === "scripted") return "Supplier · scripted";
  if (supplierSource === "person") return "Supplier · played by a person";
  return supplierMode === "soundboard"
    ? "Supplier · played by a person"
    : "Supplier · simulated";
}

export default function Participants({
  supplierMode,
  supplierSource,
  isCopilotSpeaking,
  thinking,
}: ParticipantsProps) {
  return (
    <div className="participants" aria-label="Call participants">
      <span className="participant">
        <span className="dot dot-ink" aria-hidden="true" />
        <span>Buyer · you</span>
      </span>

      <span className="participant">
        <span className="dot dot-muted" aria-hidden="true" />
        <span>{supplierLabel(supplierMode, supplierSource)}</span>
        {thinking && (
          <span className="thinking-inline" aria-live="polite">
            <span>Supplier is thinking…</span>
            <span className="thinking-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
          </span>
        )}
      </span>

      <span
        className={`participant participant-copilot ${isCopilotSpeaking ? "is-speaking" : ""}`}
      >
        <span className="dot dot-accent" aria-hidden="true" />
        <span>
          {isCopilotSpeaking ? "Copilot · speaking" : "Copilot · listening, mic muted"}
        </span>
      </span>
    </div>
  );
}
