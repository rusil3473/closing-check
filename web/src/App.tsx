import { useEffect, useState } from "react";
import { formatTime } from "./format";
import { useBrowserCall } from "./hooks/useBrowserCall";
import { useSession } from "./hooks/useSession";
import type { CreateSessionResponse, SessionPhase, SupplierMode } from "./types";
import CallBar from "./components/CallBar";
import ClosingCheck from "./components/ClosingCheck";
import EmailDraft from "./components/EmailDraft";
import Ledger from "./components/Ledger";
import Notes from "./components/Notes";
import Participants from "./components/Participants";
import Reveal from "./components/Reveal";
import Soundboard from "./components/Soundboard";
import StartScreen from "./components/StartScreen";
import Transcript from "./components/Transcript";

interface ActiveSession {
  id: string;
  code: string;
  phoneNumber: string | null;
  phoneReady: boolean;
  supplierMode: SupplierMode;
}

function isSoundboardPath(): boolean {
  const path = window.location.pathname;
  return path === "/soundboard" || path === "/soundboard/";
}

function phaseMeta(phase: SessionPhase): { cls: string; label: string; pulsing: boolean } {
  if (phase === "live") {
    return { cls: "chip-agreed", label: "Live", pulsing: true };
  }
  if (phase === "ended") {
    return { cls: "chip-open", label: "Call ended", pulsing: false };
  }
  return { cls: "chip-proposed", label: "Waiting for call", pulsing: false };
}

function MainApp() {
  const [session, setSession] = useState<ActiveSession | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);

  const { snapshot } = useSession(session?.id ?? null);
  const browserCall = useBrowserCall(
    session?.id ?? null,
    Boolean(session && !session.phoneReady)
  );

  const phase: SessionPhase = snapshot?.phase ?? "waiting";
  const effectiveSupplierMode: SupplierMode =
    snapshot?.supplier_mode ?? session?.supplierMode ?? "auto";

  useEffect(() => {
    if (!session) {
      setElapsedSec(0);
      return;
    }
    if (phase !== "live") {
      return;
    }
    const timer = window.setInterval(() => {
      setElapsedSec((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [session, phase]);

  const handleStarted = (created: CreateSessionResponse, supplierMode: SupplierMode) => {
    setElapsedSec(0);
    setSession({
      id: created.id,
      code: created.code || "",
      phoneNumber: created.phone_number || null,
      phoneReady: Boolean(created.phone_ready),
      supplierMode,
    });
  };

  const handleReset = () => {
    setSession(null);
    setElapsedSec(0);
  };

  if (!session) {
    return (
      <div className="app-shell">
        <main>
          <StartScreen onStarted={handleStarted} />
        </main>
      </div>
    );
  }

  const badge = phaseMeta(phase);
  const fallbackCurrency = snapshot?.notes?.currency || snapshot?.ledger?.price?.currency || "USD";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-brand">
          <span className="brand-mark" aria-hidden="true" />
          <span className="brand-name">Closing Check</span>
          <span className={`chip ${badge.cls}`}>
            {badge.pulsing && <span className="live-dot" aria-hidden="true" />}
            {badge.label}
          </span>
        </div>

        <div className="topbar-actions">
          <span className="call-timer num" aria-label="Call duration">
            {formatTime(elapsedSec)}
          </span>
          <button type="button" className="btn btn-secondary btn-sm" onClick={handleReset}>
            New session
          </button>
        </div>
      </header>

      <main className="session-view">
        <CallBar
          sessionId={session.id}
          phoneNumber={session.phoneNumber}
          phoneReady={session.phoneReady}
          code={session.code}
          supplierMode={effectiveSupplierMode}
          micSupported={browserCall.micSupported}
          listening={browserCall.listening}
          browserStatus={browserCall.browserStatus}
          voiceUnavailable={browserCall.voiceUnavailable}
          onSendText={browserCall.sendBuyerText}
          onToggleMic={browserCall.toggleMic}
          onCheckNow={browserCall.checkNow}
        />

        <Participants
          supplierMode={effectiveSupplierMode}
          isCopilotSpeaking={browserCall.isCopilotSpeaking}
          thinking={Boolean(snapshot?.thinking)}
        />

        <div className="live-board">
          <Ledger
            ledger={snapshot?.ledger ?? null}
            fallbackCurrency={fallbackCurrency}
          />
          <ClosingCheck
            lastDecision={snapshot?.last_decision ?? null}
            prepared={snapshot?.prepared ?? null}
            ledgerCurrency={fallbackCurrency}
            isCopilotSpeaking={browserCall.isCopilotSpeaking}
          />
        </div>

        <Transcript
          serverItems={snapshot?.transcript ?? []}
          localSays={browserCall.localSays}
          thinking={Boolean(snapshot?.thinking)}
          latency={snapshot?.latency_ms ?? null}
          maxHeight={300}
        />

        <section className="after-panel" aria-label="Call notes and email draft">
          <Reveal
            scenario={snapshot?.scenario ?? null}
            visible={phase === "ended" && Boolean(snapshot?.scenario)}
          />
          <div className="after-grid">
            <Notes notes={snapshot?.notes ?? null} fallbackCurrency={fallbackCurrency} />
            <EmailDraft
              sessionId={session.id}
              email={snapshot?.email ?? null}
              phase={phase}
              approvedVersion={snapshot?.approved_version ?? null}
            />
          </div>
        </section>
      </main>
    </div>
  );
}

export default function App() {
  if (isSoundboardPath()) {
    return <Soundboard />;
  }
  return <MainApp />;
}
