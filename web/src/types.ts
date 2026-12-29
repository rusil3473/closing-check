export type Speaker = "buyer" | "supplier" | "copilot";
export type Party = "buyer" | "supplier";
export type Currency = "USD" | "INR";
export type SupplierMode = "auto" | "soundboard";
export type SupplierSource = "ai" | "scripted" | "person";
export type SessionPhase = "waiting" | "live" | "ended";
export type TermStatus = "open" | "proposed" | "agreed" | "stale";
export type Issue =
  | "price_basis_changed"
  | "quantity_not_agreed"
  | "price_not_agreed"
  | "condition_open";
export type Cue = "closing" | "false_goodbye" | "none";

export interface Utterance {
  id: string;
  speaker: Speaker;
  text: string;
  at: number | null;
  interrupted?: boolean;
}

export interface PreviousValue {
  value: number;
  by: Party;
  utterance_id: string;
  why: "corrected" | "superseded" | "countered";
}

export interface TermEntry {
  term: "quantity" | "price";
  status: TermStatus;
  value: number | null;
  currency: Currency | null;
  by: Party | null;
  basis_tons: number | null;
  accepted_by: Party[];
  tentative: boolean;
  evidence: string[];
  previous: PreviousValue[];
}

export interface Condition {
  text: string;
  by: Party;
  utterance_id: string;
  accepted: boolean;
}

export interface Ledger {
  version: number;
  requested_tons: number | null;
  available_tons: number | null;
  quantity: TermEntry;
  price: TermEntry;
  conditions: Condition[];
  uncertain: string[];
  live_tons: number | null;
  assumed_total: number | null;
  confirmed_total: number | null;
}

export interface CheckItem {
  label: string;
  ok: boolean;
}

export interface Decision {
  utterance_id: string;
  cue: Cue;
  speak: boolean;
  issue: Issue | null;
  question: string | null;
  checks: CheckItem[];
  assumed_total: number | null;
  currency: Currency | null;
  why_silent: string | null;
}

export interface Scenario {
  product?: string;
  currency: Currency;
  list_price: number;
  available_tons: number | null;
  reduced_price: number;
  floor_price: number;
}

export interface NoteTerm {
  label: string;
  value: string;
  status: string;
  quote: string;
  at: number | null;
}

export interface CallNotes {
  call_id: string;
  ledger_version: number;
  outcome: "agreed" | "open_items";
  terms: NoteTerm[];
  open_items: string[];
  conditions: string[];
  uncertain: string[];
  currency: Currency | null;
  assumed_total: number | null;
  confirmed_total: number | null;
  discrepancy: number | null;
  intervention: string | null;
  label: string;
}

export interface EmailDraft {
  kind: "approval_request" | "open_items";
  subject: string;
  body: string;
  ledger_version: number;
}

export interface LatencyStats {
  last: number | null;
  median: number | null;
  count: number;
}

export interface SessionSnapshot {
  id: string;
  code: string;
  phase: SessionPhase;
  supplier_mode: SupplierMode;
  supplier_source?: SupplierSource;
  end_reason: string | null;
  transcript: Utterance[];
  ledger: Ledger;
  prepared: Decision | null;
  decisions: Decision[];
  last_decision: Decision | null;
  notes: CallNotes | null;
  email: EmailDraft | null;
  approved_version: number | null;
  email_valid: boolean;
  latency_ms: LatencyStats | null;
  scenario: Scenario | null;
  thinking?: boolean;
}

export interface CreateSessionResponse {
  id: string;
  code: string;
  phone_number: string | null;
  phone_ready: boolean;
}

export interface HealthResponse {
  ok: boolean;
  phone_ready: boolean;
  ai_supplier?: boolean;
  voice?: boolean;
}

export interface SoundboardLine {
  id: string;
  label: string;
  text: string;
}

export interface BrowserSayMessage {
  type: "say";
  role: "copilot" | "supplier";
  text: string;
  interruptible?: boolean;
}

export interface BrowserEndMessage {
  type: "end";
}

export type BrowserServerMessage = BrowserSayMessage | BrowserEndMessage;

export interface ApiError extends Error {
  status: number;
  detail: string;
}
