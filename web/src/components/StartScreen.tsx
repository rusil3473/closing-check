import { useEffect, useState, type FormEvent } from "react";
import { createSession, fetchHealth } from "../api";
import type {
  ApiError,
  CreateSessionResponse,
  Currency,
  HealthResponse,
  Scenario,
  SupplierMode,
} from "../types";
import { ChevronIcon } from "./Icons";

interface StartScreenProps {
  onStarted: (created: CreateSessionResponse, supplierMode: SupplierMode) => void;
}

const STEPS = [
  {
    num: "01",
    title: "Start the call",
    body: "Dial the number with your 4-digit code, or speak right in the browser.",
  },
  {
    num: "02",
    title: "Watch terms lock in",
    body: "The live ledger tracks requested, available, agreed, and stale terms as you talk.",
  },
  {
    num: "03",
    title: "Catch it before goodbye",
    body: "Try ending the call with a gap open. Closing Check asks one short question while they are still on the line.",
  },
];

export default function StartScreen({ onStarted }: StartScreenProps) {
  const [supplierMode, setSupplierMode] = useState<SupplierMode>("auto");
  const [listPrice, setListPrice] = useState("480");
  const [availableTons, setAvailableTons] = useState("120");
  const [reducedPrice, setReducedPrice] = useState("490");
  const [floorPrice, setFloorPrice] = useState("470");
  const [currency, setCurrency] = useState<Currency>("USD");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal)
      .then((data) => setHealth(data))
      .catch(() => {
        // Keep status hidden if health endpoint cannot be reached.
      });
    return () => controller.abort();
  }, []);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);

    const parseNum = (raw: string, allowEmpty: boolean): number | null => {
      const trimmed = raw.trim();
      if (trimmed === "") return allowEmpty ? null : Number.NaN;
      return Number(trimmed);
    };

    const scenario: Scenario = {
      currency,
      list_price: parseNum(listPrice, false) as number,
      available_tons: parseNum(availableTons, true),
      reduced_price: parseNum(reducedPrice, false) as number,
      floor_price: parseNum(floorPrice, false) as number,
    };

    setSubmitting(true);
    try {
      const created = await createSession(scenario, supplierMode);
      onStarted(created, supplierMode);
    } catch (err) {
      const apiErr = err as Partial<ApiError>;
      if (apiErr.status) {
        setError(apiErr.detail || "Could not start the session. Please try again.");
      } else {
        setError("Could not reach the server. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="start-view" aria-labelledby="start-title">
      <div className="start-hero">
        <div className="start-intro">
          <div className="brand-lockup">
            <span className="brand-mark" aria-hidden="true" />
            <span className="brand-eyebrow">Live Negotiation Review</span>
          </div>

          <h1 className="start-title" id="start-title">
            Closing Check
          </h1>
          <p className="start-lead">
            Meeting assistants tell you what you missed after the call. This one catches it
            while the supplier is still on the line.
          </p>
          <p className="start-sub">
            You are the buyer. The supplier is simulated. Negotiate a steel order, then try to
            end the call.
          </p>

          <ol className="how-steps" aria-label="How it works">
            {STEPS.map((step) => (
              <li key={step.num} className="how-step">
                <span className="how-step-num num" aria-hidden="true">
                  {step.num}
                </span>
                <div>
                  <div className="how-step-title">{step.title}</div>
                  <div className="how-step-body">{step.body}</div>
                </div>
              </li>
            ))}
          </ol>

          {health && (
            <div className="health-strip" aria-label="Service status">
              <span className="health-item">
                <span
                  className={`health-dot ${health.phone_ready ? "is-ready" : "is-muted"}`}
                  aria-hidden="true"
                />
                {health.phone_ready
                  ? "Phone line ready"
                  : "Phone line not configured — use the browser"}
              </span>
              <span className="health-item">
                <span className="health-dot is-accent" aria-hidden="true" />
                {health.ai_supplier
                  ? "Supplier: AI (local model)"
                  : "Supplier: scripted lines"}
              </span>
            </div>
          )}
        </div>

        <div className="start-card card card-active">
          <form onSubmit={handleSubmit} className="start-form" noValidate>
            <fieldset className="mode-fieldset">
              <legend className="field-label">Supplier</legend>
              <div className="mode-grid">
                <label
                  className={`mode-card ${supplierMode === "auto" ? "is-selected" : ""}`}
                  htmlFor="mode-auto"
                >
                  <input
                    id="mode-auto"
                    type="radio"
                    name="supplier_mode"
                    value="auto"
                    checked={supplierMode === "auto"}
                    onChange={() => setSupplierMode("auto")}
                  />
                  <span className="mode-card-body">
                    <span className="mode-card-title">Simulated (auto)</span>
                    <span className="mode-card-desc">
                      Responds automatically during the negotiation.
                    </span>
                  </span>
                </label>

                <label
                  className={`mode-card ${supplierMode === "soundboard" ? "is-selected" : ""}`}
                  htmlFor="mode-soundboard"
                >
                  <input
                    id="mode-soundboard"
                    type="radio"
                    name="supplier_mode"
                    value="soundboard"
                    checked={supplierMode === "soundboard"}
                    onChange={() => setSupplierMode("soundboard")}
                  />
                  <span className="mode-card-body">
                    <span className="mode-card-title">Played by a second person (soundboard)</span>
                    <span className="mode-card-desc">
                      Trigger supplier lines from a second screen.
                    </span>
                  </span>
                </label>
              </div>
            </fieldset>

            <details className="challenge-details">
              <summary className="challenge-summary">
                <ChevronIcon />
                <span>Blind challenge: set the supplier&apos;s hidden numbers</span>
              </summary>
              <div className="challenge-grid">
                <div className="field">
                  <label htmlFor="sc-list-price" className="field-label">
                    First rate per ton
                  </label>
                  <input
                    id="sc-list-price"
                    type="number"
                    step="any"
                    min="0"
                    value={listPrice}
                    onChange={(e) => setListPrice(e.target.value)}
                    className="input num"
                  />
                </div>
                <div className="field">
                  <label htmlFor="sc-available-tons" className="field-label">
                    Tons in stock (leave empty for unlimited)
                  </label>
                  <input
                    id="sc-available-tons"
                    type="number"
                    step="any"
                    min="0"
                    value={availableTons}
                    onChange={(e) => setAvailableTons(e.target.value)}
                    className="input num"
                  />
                </div>
                <div className="field">
                  <label htmlFor="sc-reduced-price" className="field-label">
                    Rate for the smaller quantity
                  </label>
                  <input
                    id="sc-reduced-price"
                    type="number"
                    step="any"
                    min="0"
                    value={reducedPrice}
                    onChange={(e) => setReducedPrice(e.target.value)}
                    className="input num"
                  />
                </div>
                <div className="field">
                  <label htmlFor="sc-floor-price" className="field-label">
                    Lowest rate the supplier accepts
                  </label>
                  <input
                    id="sc-floor-price"
                    type="number"
                    step="any"
                    min="0"
                    value={floorPrice}
                    onChange={(e) => setFloorPrice(e.target.value)}
                    className="input num"
                  />
                </div>
                <div className="field field-span">
                  <label htmlFor="sc-currency" className="field-label">
                    Currency
                  </label>
                  <select
                    id="sc-currency"
                    value={currency}
                    onChange={(e) => setCurrency(e.target.value as Currency)}
                    className="input"
                  >
                    <option value="USD">USD</option>
                    <option value="INR">INR</option>
                  </select>
                </div>
              </div>
              <p className="field-note">
                The copilot never sees these. It only hears what is said.
              </p>
            </details>

            <button
              type="submit"
              className="btn btn-primary btn-lg btn-full"
              disabled={submitting}
            >
              {submitting ? "Starting..." : "Start a session"}
            </button>

            {error && (
              <p className="inline-error" role="alert">
                {error}
              </p>
            )}
          </form>
        </div>
      </div>
    </section>
  );
}
