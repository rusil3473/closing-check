import { useEffect, useRef, useState } from "react";
import { formatMoney, formatTons } from "../format";
import type { Currency, Ledger as LedgerData, PreviousValue, TermEntry } from "../types";

interface LedgerProps {
  ledger: LedgerData | null;
  fallbackCurrency?: Currency | null;
}

type RowKey = "requested" | "available" | "quantity" | "price" | "total";

function statusMeta(
  entry: TermEntry | undefined,
  ledger: LedgerData,
  isPrice: boolean
): { cls: string; label: string } {
  if (!entry || entry.status === "open") {
    return { cls: "chip-open", label: "Not discussed" };
  }
  if (entry.status === "agreed") {
    return { cls: "chip-agreed", label: "Agreed by both" };
  }
  if (entry.status === "proposed") {
    return {
      cls: "chip-proposed",
      label: entry.by ? `Proposed by ${entry.by}` : "Proposed",
    };
  }
  if (entry.status === "stale") {
    if (isPrice) {
      const basis =
        entry.basis_tons !== null && entry.basis_tons !== undefined
          ? `${formatTons(entry.basis_tons)} MT`
          : "different qty";
      return { cls: "chip-stale", label: `Stale: quoted for ${basis}` };
    }
    const avail =
      ledger.available_tons !== null && ledger.available_tons !== undefined
        ? `${formatTons(ledger.available_tons)} MT`
        : "less";
    return { cls: "chip-stale", label: `Stale: only ${avail} available` };
  }
  return { cls: "chip-open", label: entry.status };
}

function PreviousValues({
  items,
  formatFn,
}: {
  items: PreviousValue[];
  formatFn: (value: number) => string;
}) {
  if (!items.length) return null;
  return (
    <>
      {items.map((prev, idx) => (
        <s key={`${prev.utterance_id}-${idx}`} className="prev-val">
          {formatFn(prev.value)}
        </s>
      ))}
    </>
  );
}

export default function Ledger({ ledger, fallbackCurrency }: LedgerProps) {
  const prevSigsRef = useRef<Partial<Record<RowKey, string>>>({});
  const [flashing, setFlashing] = useState<Partial<Record<RowKey, number>>>({});

  const currency: Currency =
    ledger?.price?.currency || fallbackCurrency || "USD";

  const reqVal =
    ledger && ledger.requested_tons !== null && ledger.requested_tons !== undefined
      ? `${formatTons(ledger.requested_tons)} MT`
      : "—";
  const availVal =
    ledger && ledger.available_tons !== null && ledger.available_tons !== undefined
      ? `${formatTons(ledger.available_tons)} MT`
      : "—";
  const qtyVal =
    ledger?.quantity && ledger.quantity.value !== null && ledger.quantity.value !== undefined
      ? `${formatTons(ledger.quantity.value)} MT`
      : "—";
  const priceVal =
    ledger?.price && ledger.price.value !== null && ledger.price.value !== undefined
      ? formatMoney(ledger.price.value, currency)
      : "—";

  const qtyMeta = ledger
    ? statusMeta(ledger.quantity, ledger, false)
    : { cls: "chip-open", label: "Not discussed" };
  const priceMeta = ledger
    ? statusMeta(ledger.price, ledger, true)
    : { cls: "chip-open", label: "Not discussed" };

  const confirmedTotal =
    ledger && ledger.confirmed_total !== null && ledger.confirmed_total !== undefined
      ? formatMoney(ledger.confirmed_total, currency)
      : null;
  const assumedTotal =
    ledger && ledger.assumed_total !== null && ledger.assumed_total !== undefined
      ? formatMoney(ledger.assumed_total, currency)
      : null;

  useEffect(() => {
    if (!ledger) {
      prevSigsRef.current = {};
      return;
    }

    const nextSigs: Record<RowKey, string> = {
      requested: reqVal,
      available: availVal,
      quantity: JSON.stringify([qtyVal, qtyMeta.label, ledger.quantity.previous]),
      price: JSON.stringify([priceVal, priceMeta.label, ledger.price.previous]),
      total: confirmedTotal
        ? `confirmed:${confirmedTotal}`
        : assumedTotal
          ? `assumed:${assumedTotal}`
          : "none",
    };

    const changed: RowKey[] = [];
    (Object.keys(nextSigs) as RowKey[]).forEach((key) => {
      const prev = prevSigsRef.current[key];
      prevSigsRef.current[key] = nextSigs[key];
      if (prev !== undefined && prev !== nextSigs[key]) {
        changed.push(key);
      }
    });

    if (changed.length > 0) {
      const stamp = Date.now();
      setFlashing((prev) => {
        const next = { ...prev };
        for (const key of changed) {
          next[key] = stamp;
        }
        return next;
      });
    }
  }, [
    ledger,
    reqVal,
    availVal,
    qtyVal,
    qtyMeta.label,
    priceVal,
    priceMeta.label,
    confirmedTotal,
    assumedTotal,
  ]);

  const rowClass = (key: RowKey, base?: string) => {
    const token = flashing[key];
    if (!token) return base || "";
    return `${base ? base + " " : ""}row-flash`;
  };

  const hasConditions = Boolean(ledger && ledger.conditions.length > 0);
  const hasUncertain = Boolean(ledger && ledger.uncertain.length > 0);

  return (
    <section className="card board-card" aria-labelledby="ledger-heading">
      <div className="card-head">
        <h2 className="card-title" id="ledger-heading">
          Live ledger
        </h2>
        {ledger && ledger.version > 0 && (
          <span className="card-meta num">Rev {ledger.version}</span>
        )}
      </div>

      <div className="table-wrap">
        <table className="ledger-table">
          <thead>
            <tr>
              <th scope="col">Term</th>
              <th scope="col">Value</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            <tr key={`req-${flashing.requested || 0}`} className={rowClass("requested")}>
              <th scope="row">Requested</th>
              <td className="num">{reqVal}</td>
              <td>
                <span className="chip chip-open">
                  {ledger?.requested_tons !== null && ledger?.requested_tons !== undefined
                    ? "Stated by buyer"
                    : "Not discussed"}
                </span>
              </td>
            </tr>

            <tr key={`avail-${flashing.available || 0}`} className={rowClass("available")}>
              <th scope="row">Available</th>
              <td className="num">{availVal}</td>
              <td>
                <span className="chip chip-open">
                  {ledger?.available_tons !== null && ledger?.available_tons !== undefined
                    ? "Stated by supplier"
                    : "Not discussed"}
                </span>
              </td>
            </tr>

            <tr key={`qty-${flashing.quantity || 0}`} className={rowClass("quantity")}>
              <th scope="row">Quantity</th>
              <td className="num">
                <PreviousValues
                  items={ledger?.quantity.previous || []}
                  formatFn={(v) => `${formatTons(v)} MT`}
                />
                <span>{qtyVal}</span>
              </td>
              <td>
                <span className={`chip ${qtyMeta.cls}`}>{qtyMeta.label}</span>
              </td>
            </tr>

            <tr key={`price-${flashing.price || 0}`} className={rowClass("price")}>
              <th scope="row">Unit price</th>
              <td className="num">
                <PreviousValues
                  items={ledger?.price.previous || []}
                  formatFn={(v) => formatMoney(v, currency)}
                />
                <span>{priceVal}</span>
              </td>
              <td>
                <span className={`chip ${priceMeta.cls}`}>{priceMeta.label}</span>
              </td>
            </tr>

            <tr
              key={`total-${flashing.total || 0}`}
              className={rowClass("total", "row-total")}
            >
              <th scope="row">Total</th>
              <td className="num">
                {confirmedTotal ? (
                  <span className="total-confirmed">{confirmedTotal}</span>
                ) : (
                  <>
                    <span className="total-pending">Not confirmed</span>
                    {assumedTotal && (
                      <span className="assumed-sub num">
                        If you hung up now: {assumedTotal}
                      </span>
                    )}
                  </>
                )}
              </td>
              <td>
                <span className={`chip ${confirmedTotal ? "chip-agreed" : "chip-open"}`}>
                  {confirmedTotal ? "Agreed by both" : "Not confirmed"}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      {(hasConditions || hasUncertain) && ledger && (
        <div className="ledger-extras">
          {hasConditions && (
            <div className="ledger-extra">
              <span className="extra-label">Conditions:</span>
              <span>
                {ledger.conditions
                  .map((c) => `${c.text} (${c.accepted ? "accepted" : "open"})`)
                  .join("; ")}
              </span>
            </div>
          )}
          {hasUncertain && (
            <div className="ledger-extra">
              <span className="extra-label">Uncertain numbers:</span>
              <span>{ledger.uncertain.join("; ")}</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
