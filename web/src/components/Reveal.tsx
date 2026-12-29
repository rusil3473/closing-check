import { formatMoney, formatTons } from "../format";
import type { Scenario } from "../types";

interface RevealProps {
  scenario: Scenario | null;
  visible: boolean;
}

export default function Reveal({ scenario, visible }: RevealProps) {
  if (!visible || !scenario) return null;

  const curr = scenario.currency || "USD";
  const stock =
    scenario.available_tons !== null && scenario.available_tons !== undefined
      ? `${formatTons(scenario.available_tons)} MT`
      : "unlimited";

  return (
    <div className="scenario-reveal card" role="region" aria-label="Blind challenge revealed">
      <span className="extra-label">Blind challenge revealed:</span>
      <span className="num">
        The supplier&apos;s hidden numbers were: first rate{" "}
        {formatMoney(scenario.list_price, curr)}/MT, stock {stock}, rate for smaller quantity{" "}
        {formatMoney(scenario.reduced_price, curr)}/MT, lowest accepted rate{" "}
        {formatMoney(scenario.floor_price, curr)}/MT.
      </span>
    </div>
  );
}
