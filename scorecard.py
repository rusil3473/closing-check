"""Executable regression scorecard for Closing Check.

Replays recorded negotiation scripts in ``scenarios/*.json`` through the real
deterministic ``CallSession`` pipeline (``supplier_mode="soundboard"``, no LLM),
evaluates each script's expectations, prints a per-category summary table, and
writes ``SCORECARD.md``.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from app.model import Scenario
from app.session import CallSession

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_SCENARIOS_DIR = ROOT_DIR / "scenarios"
DEFAULT_REPORT_PATH = ROOT_DIR / "SCORECARD.md"


@dataclass
class ScenarioResult:
    name: str
    category: str
    file: str
    passed: bool
    known_gap: bool = False
    note: str = ""
    reasons: list[str] = field(default_factory=list)
    spoke: bool = False
    spoke_count: int = 0
    issue: str | None = None
    question: str | None = None
    confirmed_total: float | None = None
    quantity_status: str = "open"
    price_status: str = "open"


def load_scenarios(scenarios_dir: Path | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """Load all scenario JSON files sorted by filename."""
    directory = scenarios_dir if scenarios_dir is not None else DEFAULT_SCENARIOS_DIR
    items: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        items.append((path, data))
    return items


def _replay_supplier(session: CallSession, text: str) -> None:
    """Replay a supplier turn using ``supplier_says`` when available."""
    supplier_says = getattr(session, "supplier_says", None)
    if callable(supplier_says):
        supplier_says(text)
    else:
        session._record_party("supplier", text)  # noqa: SLF001


def _evaluate_expectations(
    expect: dict[str, Any],
    *,
    spoke: bool,
    spoke_count: int,
    issue: str | None,
    question: str | None,
    confirmed_total: float | None,
    quantity_status: str,
    price_status: str,
) -> list[str]:
    """Compare actual outcome against every key present in ``expect``."""
    reasons: list[str] = []

    if "spoke" in expect and spoke is not bool(expect["spoke"]):
        reasons.append(f"spoke: expected {bool(expect['spoke'])}, got {spoke}")

    if "spoke_count" in expect and spoke_count != expect["spoke_count"]:
        reasons.append(f"spoke_count: expected {expect['spoke_count']}, got {spoke_count}")

    if "issue" in expect and issue != expect["issue"]:
        reasons.append(f"issue: expected {expect['issue']!r}, got {issue!r}")

    if "question_contains" in expect:
        needle = str(expect["question_contains"])
        if question is None:
            reasons.append(f"question_contains: expected {needle!r}, but agent stayed silent")
        elif needle.lower() not in question.lower():
            reasons.append(f"question_contains: expected {needle!r} in {question!r}")

    if "confirmed_total" in expect:
        exp_total = expect["confirmed_total"]
        if exp_total is None:
            if confirmed_total is not None:
                reasons.append(f"confirmed_total: expected None, got {confirmed_total}")
        elif confirmed_total is None or not math.isclose(confirmed_total, float(exp_total), abs_tol=1e-6):
            reasons.append(f"confirmed_total: expected {exp_total}, got {confirmed_total}")

    if "quantity_status" in expect and quantity_status != expect["quantity_status"]:
        reasons.append(f"quantity_status: expected {expect['quantity_status']!r}, got {quantity_status!r}")

    if "price_status" in expect and price_status != expect["price_status"]:
        reasons.append(f"price_status: expected {expect['price_status']!r}, got {price_status!r}")

    if "never_agreed" in expect:
        actual_never_agreed = (
            confirmed_total is None
            and quantity_status != "agreed"
            and price_status != "agreed"
        )
        if actual_never_agreed is not bool(expect["never_agreed"]):
            reasons.append(
                f"never_agreed: expected {bool(expect['never_agreed'])}, "
                f"got {actual_never_agreed} (qty={quantity_status}, price={price_status}, total={confirmed_total})"
            )

    return reasons


def run_scenario(data: dict[str, Any], *, file_name: str = "", idx: int = 1) -> ScenarioResult:
    """Replay one scenario dict through ``CallSession`` and evaluate expectations."""
    scenario_cfg = Scenario(**data["scenario"]) if data.get("scenario") else Scenario()
    session = CallSession(
        id=f"sc-{idx}",
        code=f"SC{idx:03d}",
        scenario=scenario_cfg,
        supplier_mode="soundboard",
    )
    session.start()

    for turn in data.get("turns", []):
        if "buyer" in turn:
            session.hear("buyer", str(turn["buyer"]))
        elif "supplier" in turn:
            _replay_supplier(session, str(turn["supplier"]))
        else:
            raise ValueError(f"Scenario {data.get('name')!r} has invalid turn: {turn!r}")

    spoken = [d for d in session.decisions if d.speak]
    first_spoken = spoken[0] if spoken else None
    spoke = bool(spoken)
    issue = first_spoken.issue if first_spoken is not None else None
    question = first_spoken.question if first_spoken is not None else None
    confirmed_total = session.ledger.confirmed_total()
    quantity_status = session.ledger.quantity.status
    price_status = session.ledger.price.status

    reasons = _evaluate_expectations(
        data.get("expect", {}),
        spoke=spoke,
        spoke_count=len(spoken),
        issue=issue,
        question=question,
        confirmed_total=confirmed_total,
        quantity_status=quantity_status,
        price_status=price_status,
    )

    return ScenarioResult(
        name=str(data["name"]),
        category=str(data["category"]),
        file=file_name,
        passed=not reasons,
        known_gap=bool(data.get("known_gap", False)),
        note=str(data.get("note", "")),
        reasons=reasons,
        spoke=spoke,
        spoke_count=len(spoken),
        issue=issue,
        question=question,
        confirmed_total=confirmed_total,
        quantity_status=quantity_status,
        price_status=price_status,
    )


def run_all(scenarios_dir: Path | None = None) -> list[ScenarioResult]:
    """Load and run every scenario JSON file."""
    return [
        run_scenario(data, file_name=path.name, idx=idx)
        for idx, (path, data) in enumerate(load_scenarios(scenarios_dir), start=1)
    ]


def summarize_by_category(results: list[ScenarioResult]) -> list[tuple[str, int, int, int]]:
    """Return ordered list of ``(category, passed, total, known_gap_failures)``."""
    order: list[str] = []
    counts: dict[str, list[int]] = {}
    for r in results:
        if r.category not in counts:
            order.append(r.category)
            counts[r.category] = [0, 0, 0]
        counts[r.category][1] += 1
        if r.passed:
            counts[r.category][0] += 1
        elif r.known_gap:
            counts[r.category][2] += 1
    return [(cat, counts[cat][0], counts[cat][1], counts[cat][2]) for cat in order]


def format_table(results: list[ScenarioResult]) -> str:
    """Format console table ``category | passed/total`` plus failures and known gaps."""
    summary = summarize_by_category(results)
    lines = ["category | passed/total", "---------|-------------"]
    total_passed = 0
    total_all = 0
    for cat, passed, total, gaps in summary:
        total_passed += passed
        total_all += total
        suffix = f" ({gaps} known gap)" if gaps else ""
        lines.append(f"{cat} | {passed}/{total}{suffix}")
    lines.append(f"TOTAL | {total_passed}/{total_all}")

    unexpected_failures = [r for r in results if not r.passed and not r.known_gap]
    known_gaps = [r for r in results if not r.passed and r.known_gap]

    if unexpected_failures:
        lines.append("")
        lines.append("Failures:")
        for r in unexpected_failures:
            lines.append(f"  - [{r.category}] {r.name}: {'; '.join(r.reasons)}")

    if known_gaps:
        lines.append("")
        lines.append("Known gaps:")
        for r in known_gaps:
            note = f" ({r.note})" if r.note else ""
            lines.append(f"  - [{r.category}] {r.name}: {'; '.join(r.reasons)}{note}")

    return "\n".join(lines)


def format_markdown(results: list[ScenarioResult], run_date: str | None = None) -> str:
    """Render ``SCORECARD.md`` with date, totals per category, and one line per scenario."""
    today = run_date or date.today().isoformat()
    summary = summarize_by_category(results)
    total_passed = sum(1 for r in results if r.passed)
    total_all = len(results)
    total_gaps = sum(1 for r in results if not r.passed and r.known_gap)
    total_unexpected = sum(1 for r in results if not r.passed and not r.known_gap)

    lines = [
        "# Closing Check Regression Scorecard",
        "",
        f"Date: {today}",
        f"Overall: {total_passed}/{total_all} passed ({total_gaps} known gaps, {total_unexpected} failures)",
        "",
        "## Totals by Category",
        "",
        "| Category | Passed | Total | Known Gaps |",
        "| --- | ---: | ---: | ---: |",
    ]
    for cat, passed, total, gaps in summary:
        lines.append(f"| {cat} | {passed} | {total} | {gaps} |")
    lines.append(f"| **TOTAL** | **{total_passed}** | **{total_all}** | **{total_gaps}** |")

    lines.extend([
        "",
        "## Scenarios",
        "",
        "| Scenario | Category | Status | Details |",
        "| --- | --- | --- | --- |",
    ])
    for r in results:
        if r.passed:
            status = "PASS"
            details = f"note: {r.note}" if r.note else ""
        elif r.known_gap:
            status = "FAIL (known gap)"
            reason_text = "; ".join(r.reasons)
            details = f"{reason_text} — {r.note}" if r.note else reason_text
        else:
            status = "FAIL"
            details = "; ".join(r.reasons)
        lines.append(f"| {r.name} | {r.category} | {status} | {details} |")

    lines.append("")
    return "\n".join(lines)


def write_report(results: list[ScenarioResult], path: Path | None = None, run_date: str | None = None) -> Path:
    """Write ``SCORECARD.md`` and return its path."""
    report_path = path if path is not None else DEFAULT_REPORT_PATH
    report_path.write_text(format_markdown(results, run_date=run_date), encoding="utf-8")
    return report_path


def main() -> int:
    results = run_all()
    print(format_table(results))
    write_report(results)
    unexpected_failures = [r for r in results if not r.passed and not r.known_gap]
    return 1 if unexpected_failures else 0


if __name__ == "__main__":
    sys.exit(main())
