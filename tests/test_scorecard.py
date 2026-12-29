"""Executable pytest gate for the Closing Check regression scorecard."""
from __future__ import annotations

import scorecard


def test_scorecard_scenarios() -> None:
    results = scorecard.run_all()
    assert len(results) >= 30, f"Expected at least 30 scenarios, found {len(results)}"

    unexpected = [r for r in results if not r.passed and not r.known_gap]
    known_gaps = [r for r in results if not r.passed and r.known_gap]
    passed = [r for r in results if r.passed]

    print()
    print(scorecard.format_table(results))
    if known_gaps:
        print(f"Skipped {len(known_gaps)} known gap(s) out of {len(results)} scenario(s).")
    print(f"Passed {len(passed)}/{len(results) - len(known_gaps)} active scenario(s).")

    assert not unexpected, "Unexpected scorecard failures:\n" + "\n".join(
        f"  - [{r.category}] {r.name}: {'; '.join(r.reasons)}" for r in unexpected
    )
