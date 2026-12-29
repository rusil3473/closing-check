import { extractErrorDetail } from "./format";
import type {
  ApiError,
  CreateSessionResponse,
  HealthResponse,
  Scenario,
  SessionSnapshot,
  SoundboardLine,
  SupplierMode,
} from "./types";

function makeApiError(status: number, detail: string): ApiError {
  const err = new Error(detail) as ApiError;
  err.status = status;
  err.detail = detail;
  return err;
}

async function readJsonSafe(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const res = await fetch("/api/health", { signal });
  if (!res.ok) {
    throw makeApiError(res.status, "Health check failed.");
  }
  return (await res.json()) as HealthResponse;
}

export async function createSession(
  scenario: Scenario,
  supplierMode: SupplierMode
): Promise<CreateSessionResponse> {
  const res = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      scenario,
      supplier_mode: supplierMode,
    }),
  });
  const payload = await readJsonSafe(res);
  if (!res.ok) {
    const fallback =
      res.status === 422
        ? "Please check the supplier numbers and try again."
        : res.status === 429
          ? "Too many sessions started. Please wait a moment and try again."
          : "Could not start the session. Please try again.";
    throw makeApiError(res.status, extractErrorDetail(payload, fallback));
  }
  return payload as CreateSessionResponse;
}

export async function fetchSession(
  sessionId: string,
  signal?: AbortSignal
): Promise<SessionSnapshot> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, { signal });
  const payload = await readJsonSafe(res);
  if (!res.ok) {
    throw makeApiError(res.status, extractErrorDetail(payload, "Session not found."));
  }
  return payload as SessionSnapshot;
}

export async function approveSession(
  sessionId: string,
  version: number
): Promise<{ approved: boolean }> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version }),
  });
  const payload = await readJsonSafe(res);
  if (!res.ok) {
    const fallback =
      res.status === 409
        ? "Terms changed. Use the new draft before approving."
        : "Approval failed. Please try again.";
    throw makeApiError(res.status, extractErrorDetail(payload, fallback));
  }
  return payload as { approved: boolean };
}

export async function fetchSoundboard(
  sessionId: string,
  signal?: AbortSignal
): Promise<{ lines: SoundboardLine[] }> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/soundboard`, {
    signal,
  });
  const payload = await readJsonSafe(res);
  if (!res.ok) {
    const fallback =
      res.status === 404 ? "Session not found." : "Could not load soundboard lines.";
    throw makeApiError(res.status, extractErrorDetail(payload, fallback));
  }
  return payload as { lines: SoundboardLine[] };
}

async function postSupplierPayload(
  sessionId: string,
  body: { line_id: string } | { text: string },
  notFoundFallback: string
): Promise<{ ok: boolean; sent: number }> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/supplier`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await readJsonSafe(res);
  if (!res.ok) {
    const fallback =
      res.status === 409
        ? "No call is live yet."
        : res.status === 429
          ? "Slow down a little."
          : res.status === 422
            ? "Please enter a line to send."
            : res.status === 404
              ? notFoundFallback
              : "Could not send line.";
    throw makeApiError(res.status, extractErrorDetail(payload, fallback));
  }
  return payload as { ok: boolean; sent: number };
}

export async function sendSupplierLine(
  sessionId: string,
  lineId: string
): Promise<{ ok: boolean; sent: number }> {
  return postSupplierPayload(
    sessionId,
    { line_id: lineId },
    "Session or line not found."
  );
}

export async function sendSupplierText(
  sessionId: string,
  text: string
): Promise<{ ok: boolean; sent: number }> {
  return postSupplierPayload(
    sessionId,
    { text },
    "Session not found or not in soundboard mode."
  );
}

export async function fetchTtsAudio(
  text: string,
  role: "copilot" | "supplier",
  signal?: AbortSignal
): Promise<Blob> {
  const res = await fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, role }),
    signal,
  });
  if (!res.ok) {
    throw makeApiError(res.status, "Voice unavailable");
  }
  const blob = await res.blob();
  if (!blob || blob.size === 0) {
    throw makeApiError(502, "Voice unavailable");
  }
  return blob;
}
