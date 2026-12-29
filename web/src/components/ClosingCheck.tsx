import { formatMoney } from "../format";
import type { Currency, Decision } from "../types";
import { AlertIcon, CheckIcon, CrossIcon } from "./Icons";

interface ClosingCheckProps {
  lastDecision: Decision | null;
  prepared: Decision | null;
  ledgerCurrency?: Currency | null;
  isCopilotSpeaking: boolean;
}

export default function ClosingCheck({
  lastDecision,
  prepared,
  ledgerCurrency,
  isCopilotSpeaking,
}: ClosingCheckProps) {
  const isClosingLast = Boolean(lastDecision && lastDecision.cue && lastDecision.cue !== "none");
  const active = isClosingLast ? lastDecision : prepared;
  const checks = active?.checks ?? [];
  const shouldSpeak = Boolean(active?.speak && active.question);
  const spokenDecision = lastDecision?.speak ? lastDecision : null;
  const showCounterfactual =
    spokenDecision !== null &&
    spokenDecision.assumed_total !== null &&
    spokenDecision.assumed_total !== undefined;

  const cfCurrency = spokenDecision?.currency || ledgerCurrency || "USD";

  return (
    <section
      className={`card board-card closing-card ${isCopilotSpeaking ? "is-copilot-speaking card-active" : ""}`}
      aria-labelledby="closing-heading"
      aria-live="polite"
    >
      <div className="card-head">
        <h2 className="card-title" id="closing-heading">
          Closing check
        </h2>
        <span className={`chip ${isCopilotSpeaking ? "chip-accent" : "chip-open"}`}>
          {isCopilotSpeaking ? "Speaking" : "Monitoring"}
        </span>
      </div>

      <ul className="checks-list">
        {checks.length === 0 ? (
          <li className="check-empty">Waiting for the first term to be discussed.</li>
        ) : (
          checks.map((chk, idx) => (
            <li
              key={`${chk.label}-${idx}`}
              className={`check-item ${chk.ok ? "check-ok" : "check-fail"}`}
            >
              <span className="check-icon">{chk.ok ? <CheckIcon /> : <CrossIcon />}</span>
              <span>{chk.label}</span>
            </li>
          ))
        )}
      </ul>

      <div className={`decision-action ${shouldSpeak ? "is-ask" : "is-silent"}`}>
        <span className="action-label">{shouldSpeak ? "Ask" : "Stay silent"}</span>
        <span className="action-body">
          {shouldSpeak
            ? ` — ${active?.question}`
            : active
              ? active.why_silent
                ? ` — ${active.why_silent}`
                : " — all terms agreed"
              : " — waiting for call activity"}
        </span>
      </div>

      {showCounterfactual && spokenDecision && (
        <div className="decision-counterfactual" role="status">
          <AlertIcon />
          <span>
            {spokenDecision.issue === "price_basis_changed"
              ? "Carrying forward the old rate would create an unconfirmed"
              : "Hanging up now would leave an unconfirmed"}{" "}
            <strong className="num">
              {formatMoney(spokenDecision.assumed_total, cfCurrency)}
            </strong>{" "}
            order.
          </span>
        </div>
      )}

      {prepared?.question && !(shouldSpeak && prepared.question === active?.question) && (
        <p className="prepared-note">
          {spokenDecision ? "If they try to end the call again: " : "Ready to ask: "}
          {prepared.question}
        </p>
      )}
    </section>
  );
}
