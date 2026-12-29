import { formatMoney, formatTime } from "../format";
import type { CallNotes, Currency } from "../types";

interface NotesProps {
  notes: CallNotes | null;
  fallbackCurrency?: Currency | null;
}

export default function Notes({ notes, fallbackCurrency }: NotesProps) {
  const currency: Currency = notes?.currency || fallbackCurrency || "USD";
  const hasBothTotals =
    notes !== null &&
    notes.assumed_total !== null &&
    notes.assumed_total !== undefined &&
    notes.confirmed_total !== null &&
    notes.confirmed_total !== undefined;

  const diff = hasBothTotals && notes
    ? notes.discrepancy !== null && notes.discrepancy !== undefined
      ? notes.discrepancy
      : (notes.confirmed_total ?? 0) - (notes.assumed_total ?? 0)
    : null;

  const outcomeClass = !notes
    ? "chip-open"
    : notes.outcome === "agreed"
      ? "chip-agreed"
      : "chip-proposed";
  const outcomeText = !notes
    ? "Pending"
    : notes.outcome === "agreed"
      ? "Agreed"
      : "Open items";

  return (
    <section className="card after-card" aria-labelledby="notes-heading">
      <div className="card-head">
        <h2 className="card-title" id="notes-heading">
          Call notes
        </h2>
        <span className={`chip ${outcomeClass}`}>{outcomeText}</span>
      </div>

      <div className="table-wrap">
        <table className="notes-table">
          <thead>
            <tr>
              <th scope="col">Term</th>
              <th scope="col">Value</th>
              <th scope="col">Status</th>
              <th scope="col">Time</th>
            </tr>
          </thead>
          <tbody>
            {!notes ? (
              <tr>
                <td colSpan={4} className="empty-state">
                  Notes appear once terms are captured.
                </td>
              </tr>
            ) : notes.terms.length === 0 ? (
              <tr>
                <td colSpan={4} className="empty-state">
                  No terms recorded yet.
                </td>
              </tr>
            ) : (
              notes.terms.map((term, idx) => (
                <tr key={`${term.label}-${idx}`}>
                  <td>{term.label}</td>
                  <td className="num">
                    <span>{term.value}</span>
                    {term.quote && (
                      <span className="notes-quote">&ldquo;{term.quote}&rdquo;</span>
                    )}
                  </td>
                  <td>{term.status}</td>
                  <td className="num">
                    {term.at !== null && term.at !== undefined ? formatTime(term.at) : ""}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {hasBothTotals && notes && diff !== null && (
        <div className="figures-strip" aria-label="Totals comparison">
          <div className="figure-item">
            <span className="figure-label">Assumed total</span>
            <span className="figure-value num">
              {formatMoney(notes.assumed_total, currency)}
            </span>
          </div>
          <div className="figure-item">
            <span className="figure-label">Confirmed total</span>
            <span className="figure-value num">
              {formatMoney(notes.confirmed_total, currency)}
            </span>
          </div>
          <div className="figure-item is-highlight">
            <span className="figure-label">Difference exposed</span>
            <span className="figure-value num">
              {diff > 0 ? "+" : ""}
              {formatMoney(diff, currency)}
            </span>
          </div>
        </div>
      )}

      {notes && notes.open_items.length > 0 && (
        <div className="notes-section">
          <h3 className="notes-subheading">Open items</h3>
          <ul className="notes-list">
            {notes.open_items.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      {notes && notes.conditions.length > 0 && (
        <div className="notes-section">
          <h3 className="notes-subheading">Conditions</h3>
          <ul className="notes-list">
            {notes.conditions.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      {notes && notes.uncertain.length > 0 && (
        <div className="notes-section">
          <h3 className="notes-subheading">Uncertain numbers</h3>
          <ul className="notes-list">
            {notes.uncertain.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      <p className="notes-footnote">
        {notes?.label ||
          "Subject to contract. Draft notes for review, not a binding record."}
      </p>
    </section>
  );
}
