import { useEffect, useRef, useState } from "react";
import { approveSession } from "../api";
import type { ApiError, EmailDraft as EmailDraftData, SessionPhase } from "../types";
import { AlertIcon, CopyIcon } from "./Icons";

interface EmailDraftProps {
  sessionId: string;
  email: EmailDraftData | null;
  phase: SessionPhase;
  approvedVersion: number | null;
}

export default function EmailDraft({
  sessionId,
  email,
  phase,
  approvedVersion,
}: EmailDraftProps) {
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [draftVersion, setDraftVersion] = useState<number | null>(null);
  const [edited, setEdited] = useState(false);
  const [stale, setStale] = useState(false);
  const [approving, setApproving] = useState(false);
  const [localApprovedVersion, setLocalApprovedVersion] = useState<number | null>(null);
  const [status, setStatus] = useState<{ text: string; kind: "" | "success" | "error" }>({
    text: "",
    kind: "",
  });

  const lastPhaseRef = useRef<SessionPhase>(phase);

  useEffect(() => {
    setSubject("");
    setBody("");
    setDraftVersion(null);
    setEdited(false);
    setStale(false);
    setApproving(false);
    setLocalApprovedVersion(null);
    setStatus({ text: "", kind: "" });
  }, [sessionId]);

  useEffect(() => {
    if (!email) {
      lastPhaseRef.current = phase;
      return;
    }

    if (draftVersion === null) {
      setSubject(email.subject || "");
      setBody(email.body || "");
      setDraftVersion(email.ledger_version);
      setEdited(false);
      setStale(false);
    } else if (email.ledger_version !== draftVersion) {
      if (edited || lastPhaseRef.current === "ended" || phase === "ended") {
        setStale(true);
      } else {
        setSubject(email.subject || "");
        setBody(email.body || "");
        setDraftVersion(email.ledger_version);
        setEdited(false);
        setStale(false);
      }
    }

    lastPhaseRef.current = phase;
  }, [email, draftVersion, edited, phase]);

  const effectiveApproved =
    approvedVersion !== null && approvedVersion !== undefined
      ? approvedVersion
      : localApprovedVersion;

  useEffect(() => {
    if (
      approvedVersion !== null &&
      approvedVersion !== undefined &&
      localApprovedVersion !== approvedVersion
    ) {
      setLocalApprovedVersion(approvedVersion);
      setStatus({
        text: `Approved at version ${approvedVersion}`,
        kind: "success",
      });
    }
  }, [approvedVersion, localApprovedVersion]);

  const alreadyApproved =
    effectiveApproved !== null &&
    draftVersion !== null &&
    effectiveApproved === draftVersion;

  const handleUseNewDraft = () => {
    if (!email) return;
    setSubject(email.subject || "");
    setBody(email.body || "");
    setDraftVersion(email.ledger_version);
    setEdited(false);
    setStale(false);
    setStatus({ text: "Updated to the latest draft.", kind: "" });
  };

  const handleApprove = async () => {
    if (draftVersion === null || stale || approving) return;
    setApproving(true);
    setStatus({ text: "Approving...", kind: "" });
    try {
      await approveSession(sessionId, draftVersion);
      setLocalApprovedVersion(draftVersion);
      setStatus({ text: `Approved at version ${draftVersion}`, kind: "success" });
    } catch (err) {
      const apiErr = err as Partial<ApiError>;
      if (apiErr.status === 409) {
        setStatus({
          text: apiErr.detail || "Terms changed. Use the new draft before approving.",
          kind: "error",
        });
      } else if (apiErr.status) {
        setStatus({
          text: apiErr.detail || "Approval failed. Please try again.",
          kind: "error",
        });
      } else {
        setStatus({
          text: "Could not reach the server. Please try again.",
          kind: "error",
        });
      }
    } finally {
      setApproving(false);
    }
  };

  const handleCopy = () => {
    const combined = `Subject: ${subject}\n\n${body}`;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard
        .writeText(combined)
        .then(() => {
          setStatus({ text: "Copied email to clipboard.", kind: "success" });
        })
        .catch(() => {
          setStatus({
            text: "Could not copy automatically. Select the text and copy.",
            kind: "error",
          });
        });
    } else {
      setStatus({
        text: "Clipboard not available in this browser. Select the text and copy.",
        kind: "error",
      });
    }
  };

  return (
    <section className="card after-card" aria-labelledby="email-heading">
      <div className="card-head">
        <h2 className="card-title" id="email-heading">
          Email draft
        </h2>
        {alreadyApproved && (
          <span className="chip chip-agreed">Approved</span>
        )}
      </div>

      {stale && (
        <div className="stale-banner" role="alert">
          <span className="stale-banner-text">
            <AlertIcon />
            <span>The terms changed after this draft.</span>
          </span>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={handleUseNewDraft}
          >
            Use the new draft
          </button>
        </div>
      )}

      <div className="field">
        <label htmlFor="email-subject" className="field-label">
          Subject
        </label>
        <input
          id="email-subject"
          type="text"
          className="input"
          value={subject}
          onChange={(e) => {
            setSubject(e.target.value);
            setEdited(true);
          }}
        />
      </div>

      <div className="field">
        <label htmlFor="email-body" className="field-label">
          Message
        </label>
        <textarea
          id="email-body"
          rows={10}
          className="input textarea"
          value={body}
          onChange={(e) => {
            setBody(e.target.value);
            setEdited(true);
          }}
        />
      </div>

      <div className="email-actions">
        {email?.kind === "approval_request" && (
          <button
            type="button"
            className="btn btn-primary"
            disabled={stale || alreadyApproved || approving}
            onClick={handleApprove}
          >
            Approve
          </button>
        )}
        <button type="button" className="btn btn-secondary" onClick={handleCopy}>
          <CopyIcon />
          <span>Copy email</span>
        </button>
      </div>

      {status.text && (
        <p
          className={`email-status ${status.kind ? `is-${status.kind}` : ""}`}
          aria-live="polite"
        >
          {status.text}
        </p>
      )}
    </section>
  );
}
