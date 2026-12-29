import type { Currency } from "./types";

export function formatTons(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  const n = Number(value);
  if (Number.isInteger(n)) {
    return n.toLocaleString("en-US", { maximumFractionDigits: 0 });
  }
  return n.toLocaleString("en-US", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
}

export function formatMoney(
  amount: number | null | undefined,
  currency?: Currency | string | null
): string {
  if (amount === null || amount === undefined || Number.isNaN(Number(amount))) {
    return "—";
  }
  const n = Number(amount);
  const sign = currency === "INR" ? "₹" : "$";
  const abs = Math.abs(n);
  const text = Number.isInteger(abs)
    ? abs.toLocaleString("en-US", { maximumFractionDigits: 0 })
    : abs.toLocaleString("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      });
  return (n < 0 ? "-" : "") + sign + text;
}

export function formatTime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) {
    return "";
  }
  const total = Math.max(0, Math.floor(Number(seconds)));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function speakerLabel(speaker: string | null | undefined): string {
  if (speaker === "buyer") return "Buyer";
  if (speaker === "supplier") return "Supplier";
  if (speaker === "copilot") return "Copilot";
  return speaker || "";
}

export function extractErrorDetail(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== "object") return fallback;
  const record = payload as { detail?: unknown };
  if (typeof record.detail === "string") return record.detail;
  if (Array.isArray(record.detail)) {
    return record.detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object" && "msg" in item) {
          return String((item as { msg: unknown }).msg);
        }
        return JSON.stringify(item);
      })
      .join("; ");
  }
  if (record.detail && typeof record.detail === "object") {
    return JSON.stringify(record.detail);
  }
  return fallback;
}
