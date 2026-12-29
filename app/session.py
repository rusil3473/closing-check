"""Call pipeline joining extract, ledger, closing, supplier, and drafts.

No network, no I/O, no threads. The phone server and browser test page drive
CallSession directly.
"""
from __future__ import annotations

import statistics
import time
from typing import Callable, Literal

from app.closing import closing_cue, decide, dismisses, prepare
from app.drafts import email as build_email
from app.drafts import notes as build_notes
from app.extract import extract
from app.ledger import build
from app.model import (
    Decision,
    Extraction,
    Issue,
    Ledger,
    Say,
    Scenario,
    Speaker,
    Utterance,
    fmt_money,
    fmt_tons,
)
from app.extract_ai import extract_ai
from app.supplier import Supplier, soundboard_lines
from app.supplier_ai import AISupplier

WELCOME = (
    "Welcome. You're the buyer in a simulated steel negotiation, and the supplier is simulated too. "
    "I'm your copilot: I'll listen, and flag anything unresolved before you finish. Shall we begin?"
)
MAX_SUPPLIER_TEXT_LEN = 300


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


class CallSession:
    def __init__(
        self,
        id: str,
        code: str,
        scenario: Scenario | None = None,
        supplier_mode: Literal["auto", "soundboard"] = "auto",
        clock: Callable[[], float] = time.monotonic,
        llm=None,
    ) -> None:
        self.id = id
        self.code = code
        self.scenario = scenario if scenario is not None else Scenario()
        self.supplier_mode: str = supplier_mode
        self._clock = clock
        self._t0: float | None = None
        self._next_id: int = 1
        # With a model, the supplier is dynamic (its limits still enforced by code) and buyer speech the rules
        # cannot read gets a grounded second reading. Without one, the scripted supplier and the rules alone.
        self._llm = llm
        self._supplier = AISupplier(self.scenario, llm, Supplier(self.scenario)) if llm is not None else Supplier(self.scenario)
        self._extractions: dict[str, Extraction] = {}
        self._asked: list[Issue] = []
        self._interventions: int = 0
        self._dismissed: bool = False
        self._opening_done: bool = False
        self._question_ids: set[str] = set()
        self._bye_utterance_id: str | None = None

        self.phase: Literal["waiting", "live", "ended"] = "waiting"
        self.transcript: list[Utterance] = []
        self.ledger: Ledger = build([])
        self.prepared: Decision = prepare(self.ledger)
        self.decisions: list[Decision] = []
        self.hang_up: bool = False
        self.end_reason: str | None = None
        self.latencies_ms: list[float] = []
        self.approved_version: int | None = None

    def _elapsed(self) -> float:
        if self._t0 is None:
            return 0.0
        val = round(self._clock() - self._t0, 1)
        return 0.0 if val == 0 else val

    def _record(self, speaker: Speaker, text: str) -> Utterance:
        u = Utterance(
            id=f"u{self._next_id}",
            speaker=speaker,
            text=text,
            at=self._elapsed(),
        )
        self._next_id += 1
        self.transcript.append(u)
        return u

    def _rebuild_ledger(self) -> None:
        extractions = [
            self._extractions[u.id]
            for u in self.transcript
            if u.speaker != "copilot" and u.id in self._extractions
        ]
        self.ledger = build(extractions)
        self.prepared = prepare(self.ledger)

    def _record_party(self, speaker: Literal["buyer", "supplier"], text: str) -> tuple[Utterance, Extraction]:
        u = self._record(speaker, text)
        ex = extract(u)
        if self._llm is not None and speaker == "buyer":
            context = [x for x in self.transcript[:-1] if x.speaker != "copilot"][-6:]
            ex = extract_ai(u, ex, self._llm, context)
        self._extractions[u.id] = ex
        self._rebuild_ledger()
        return u, ex

    def _previous_non_supplier_is_question(self) -> bool:
        for u in reversed(self.transcript):
            if u.speaker != "supplier":
                return u.speaker == "copilot" and u.id in self._question_ids
        return False

    def _spaced_code(self) -> str:
        return " ".join("".join(self.code.split()))

    def _wrap_up(self) -> str:
        spaced = self._spaced_code()
        total = self.ledger.confirmed_total()
        if total is not None and self.ledger.quantity.value is not None and self.ledger.price.value is not None:
            cur = self.ledger.price.currency or "USD"
            tons = fmt_tons(self.ledger.quantity.value)
            price = fmt_money(self.ledger.price.value, cur)
            total_str = fmt_money(total, cur)
            return (
                f"Copilot here. Agreed: {tons} tons at {price} per ton, {total_str} in total. "
                f"Your notes and the approval email are on screen, code {spaced}. Goodbye."
            )
        return f"Copilot here. Before this goes anywhere: {self._open_point()} It's in your notes, code {spaced}. Goodbye."

    def _open_point(self) -> str:
        """The most important open item, said the way a colleague would."""
        q, p, led = self.ledger.quantity, self.ledger.price, self.ledger
        cur = p.currency or "USD"
        tons = lambda v: f"{fmt_tons(v)} tons"  # noqa: E731
        if p.status == "stale" and p.value is not None and p.basis_tons is not None:
            live = led.live_tons()
            return (f"the {fmt_money(p.value, cur)} rate was quoted for {tons(p.basis_tons)}, "
                    f"and no rate was agreed for {tons(live) if live is not None else 'the new quantity'}.")
        if q.status == "stale" and q.value is not None and led.available_tons is not None:
            return f"only {tons(led.available_tons)} are available, and no final quantity was agreed."
        if q.value is not None and p.value is not None and (q.status != "agreed" or p.status != "agreed"):
            return f"{tons(q.value)} at {fmt_money(p.value, cur)} a ton was never accepted by both sides."
        if q.status != "agreed":
            return "no quantity was agreed."
        if p.status != "agreed":
            return "no price was agreed."
        for c in led.conditions:
            if not c.accepted:
                return f'the condition "{c.text}" was never accepted.'
        return "some terms are still open."

    def _finish_with_wrap_up(self, out: list[Say]) -> None:
        wrap = self._wrap_up()
        self._record("copilot", wrap)
        out.append(Say(role="copilot", text=wrap, interruptible=False))
        self.hang_up = True
        self.end("finished")

    def start(self) -> list[Say]:
        if self.phase != "waiting":
            return []
        self._t0 = self._clock()
        self.phase = "live"
        self._record("copilot", WELCOME)
        return [Say(role="copilot", text=WELCOME, interruptible=False)]

    def hear(self, speaker: Literal["buyer", "supplier"], text: str) -> list[Say]:
        if self.phase != "live":
            return []
        cleaned = text.strip()
        if not cleaned:
            return []

        if speaker == "supplier":
            self._record_party("supplier", cleaned)
            return []

        # Remember whether the previous non-supplier turn was a copilot question
        # before appending this buyer utterance.
        after_question = self._previous_non_supplier_is_question()
        u, ex = self._record_party("buyer", cleaned)

        if not self._opening_done:
            self._opening_done = True
            if self.supplier_mode == "auto":
                opening_text = self._supplier.opening()
                self._record_party("supplier", opening_text)
                return [Say(role="supplier", text=opening_text)]
            return []

        if after_question and dismisses(cleaned):
            self._dismissed = True

        d = decide(u, self.ledger, self._asked, self._interventions, self._dismissed)
        self.decisions.append(d)

        if d.speak:
            if d.issue is not None:
                self._asked.append(d.issue)
            self._interventions += 1
            question = d.question or ""
            q_utt = self._record("copilot", question)
            self._question_ids.add(q_utt.id)
            out = [Say(role="copilot", text=question, interruptible=True)]
            if self.supplier_mode == "auto" and d.issue is not None:
                if isinstance(self._supplier, AISupplier):
                    ans = self._supplier.answer_copilot(d.issue, question, self.ledger, list(self.transcript))
                else:
                    ans = self._supplier.answer_copilot(d.issue, self.ledger)
                if ans:
                    self._record_party("supplier", ans)
                    out.append(Say(role="supplier", text=ans))
            return out

        if self.supplier_mode == "auto":
            if isinstance(self._supplier, AISupplier):
                reply = self._supplier.respond(u, ex, self.ledger, list(self.transcript))
            else:
                reply = self._supplier.respond(u, ex, self.ledger)
            out = []
            if reply:
                sup_utt, _ = self._record_party("supplier", reply)
                out.append(Say(role="supplier", text=reply))
                if self._supplier.done:
                    self._bye_utterance_id = sup_utt.id
            if self._supplier.done:
                self._finish_with_wrap_up(out)
            return out

        return []

    def supplier_line(self, line_id: str) -> list[Say]:
        if self.phase != "live" or self.supplier_mode != "soundboard":
            return []
        line = next((item for item in soundboard_lines(self.scenario) if item["id"] == line_id), None)
        if line is None:
            return []
        text = line["text"]
        sup_utt, _ = self._record_party("supplier", text)
        out = [Say(role="supplier", text=text)]
        if line_id == "bye":
            self._bye_utterance_id = sup_utt.id
            self._finish_with_wrap_up(out)
        return out

    def supplier_says(self, text: str) -> list[Say]:
        if self.phase != "live" or self.supplier_mode != "soundboard":
            return []
        cleaned = text.strip()
        if not cleaned:
            return []
        if len(cleaned) > MAX_SUPPLIER_TEXT_LEN:
            idx = cleaned.rfind(" ", 0, MAX_SUPPLIER_TEXT_LEN)
            cleaned = cleaned[:idx].rstrip() if idx > 0 else cleaned[:MAX_SUPPLIER_TEXT_LEN]
        sup_utt, _ = self._record_party("supplier", cleaned)
        out = [Say(role="supplier", text=cleaned)]
        if closing_cue(cleaned) == "closing":
            self._bye_utterance_id = sup_utt.id
            self._finish_with_wrap_up(out)
        return out

    def interrupted(self, heard: str) -> None:
        start_idx = 0
        for i in range(len(self.transcript) - 1, -1, -1):
            if self.transcript[i].speaker == "buyer":
                start_idx = i + 1
                break

        norm_heard = _normalize(heard)
        match_idx: int | None = None
        for i in range(start_idx, len(self.transcript)):
            u = self.transcript[i]
            if u.speaker not in ("copilot", "supplier"):
                continue
            norm_u = _normalize(u.text)
            if norm_u.startswith(norm_heard) and len(norm_u) > len(norm_heard):
                match_idx = i
                break

        if match_idx is None:
            return

        target = self.transcript[match_idx]
        if norm_heard == "":
            removed = self.transcript[match_idx:]
            del self.transcript[match_idx:]
            truncated_id: str | None = None
        else:
            target.text = heard.strip()
            target.interrupted = True
            removed = self.transcript[match_idx + 1:]
            del self.transcript[match_idx + 1:]
            truncated_id = target.id

        removed_ids = {r.id for r in removed}
        for rid in removed_ids:
            self._extractions.pop(rid, None)
            self._question_ids.discard(rid)

        if truncated_id is not None and target.speaker == "supplier":
            self._extractions[truncated_id] = extract(target)

        if self._bye_utterance_id is not None and self._bye_utterance_id in removed_ids:
            self._bye_utterance_id = None
            self._supplier.done = False
            self.hang_up = False
            self.phase = "live"
            self.end_reason = None

        self._rebuild_ledger()

    def manual_check(self) -> list[Say]:
        if self.phase != "live":
            return []
        text = self.prepared.question or "Copilot here. Everything is agreed so far."
        self._record("copilot", text)
        return [Say(role="copilot", text=text)]

    def end(self, reason: str) -> None:
        if self.end_reason is None:
            self.end_reason = reason
        self.phase = "ended"

    def approve(self, version: int) -> bool:
        if version != self.ledger.version:
            return False
        call_notes = build_notes(self.id, self.ledger, self.transcript, self.decisions)
        draft = build_email(call_notes, self.ledger, self.scenario.product)
        if draft.kind != "approval_request":
            return False
        self.approved_version = version
        return True

    def note_latency(self, ms: float) -> None:
        self.latencies_ms.append(float(ms))

    def snapshot(self) -> dict:
        call_notes = build_notes(self.id, self.ledger, self.transcript, self.decisions)
        draft = build_email(call_notes, self.ledger, self.scenario.product)
        ledger_dump = self.ledger.model_dump(mode="json")
        ledger_dump["live_tons"] = self.ledger.live_tons()
        ledger_dump["assumed_total"] = self.ledger.assumed_total()
        ledger_dump["confirmed_total"] = self.ledger.confirmed_total()
        if self.latencies_ms:
            latency_ms = {
                "last": self.latencies_ms[-1],
                "median": statistics.median(self.latencies_ms),
                "count": len(self.latencies_ms),
            }
        else:
            latency_ms = {"last": None, "median": None, "count": 0}
        if self.supplier_mode == "soundboard":
            supplier_source = "person"
        elif isinstance(self._supplier, AISupplier):
            supplier_source = "ai"
        else:
            supplier_source = "scripted"
        return {
            "id": self.id,
            "code": self.code,
            "phase": self.phase,
            "supplier_mode": self.supplier_mode,
            "supplier_source": supplier_source,
            "end_reason": self.end_reason,
            "transcript": [u.model_dump(mode="json") for u in self.transcript],
            "ledger": ledger_dump,
            "prepared": self.prepared.model_dump(mode="json"),
            "decisions": [d.model_dump(mode="json") for d in self.decisions],
            "last_decision": self.decisions[-1].model_dump(mode="json") if self.decisions else None,
            "notes": call_notes.model_dump(mode="json"),
            "email": draft.model_dump(mode="json"),
            "approved_version": self.approved_version,
            "email_valid": draft.ledger_version == self.ledger.version,
            "latency_ms": latency_ms,
            "scenario": self.scenario.model_dump(mode="json") if self.phase == "ended" else None,
        }
