"""End-to-end tests for CallSession using the real extract/ledger/closing/supplier/drafts modules."""
from __future__ import annotations

import json

from app.extract import extract
from app.ledger import build
from app.model import Scenario
from app.session import WELCOME, CallSession


def _make_clock(step: float = 0.5):
    now = [100.0]

    def tick() -> float:
        val = now[0]
        now[0] += step
        return val

    return tick


def test_demo_call_auto_mode():
    s = CallSession("call-1", "4821", scenario=Scenario(), supplier_mode="auto", clock=_make_clock())
    assert s.phase == "waiting"
    assert s.hang_up is False
    assert s.end_reason is None
    assert s.approved_version is None

    out = s.start()
    assert s.phase == "live"
    assert len(out) == 1
    assert out[0].role == "copilot"
    assert out[0].text == WELCOME
    assert out[0].interruptible is False
    assert s.start() == []

    # Opening answer (no decision recorded)
    out = s.hear("buyer", "Yes.")
    assert len(out) == 1
    assert out[0].role == "supplier"
    assert out[0].text == "Good morning. What quantity of steel are you looking for?"
    assert s.decisions == []

    # Request and quote
    out = s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    assert len(out) == 1
    assert out[0].role == "supplier"
    assert out[0].text == "For 150 metric tons, I can offer 480 dollars per ton."

    # Availability shortage makes price stale
    out = s.hear("buyer", "Can you deliver the full quantity?")
    assert len(out) == 1
    assert out[0].role == "supplier"
    assert "120" in out[0].text
    assert s.ledger.price.status == "stale"

    # Premature closing triggers copilot question and supplier revised offer
    out = s.hear("buyer", "Okay, thanks. I think that's everything.")
    assert len(out) == 2
    assert out[0].role == "copilot"
    assert out[0].interruptible is True
    assert (
        out[0].text
        == "Before you finish, the $480 rate was for 150 tons. What rate applies to the 120 available?"
    )
    assert out[1].role == "supplier"
    assert out[1].text == "I can offer 120 metric tons at 490 dollars per ton."
    assert s.decisions[-1].assumed_total == 57600

    # Buyer accepts revised terms
    out = s.hear("buyer", "I accept 120 metric tons at 490 dollars per ton.")
    assert len(out) == 1
    assert out[0].role == "supplier"
    assert out[0].text == "Confirmed. Thank you."
    assert s.ledger.confirmed_total() == 58800

    # Real goodbye: copilot stays silent on decision, supplier says goodbye, copilot wraps up
    out = s.hear("buyer", "Thanks. Goodbye.")
    assert s.decisions[-1].speak is False
    assert s.decisions[-1].why_silent == "all terms agreed"
    assert len(out) == 2
    assert out[0].role == "supplier"
    assert out[0].text == "Thank you. Goodbye."
    assert out[1].role == "copilot"
    assert out[1].interruptible is False
    assert "$58,800" in out[1].text
    assert "4 8 2 1" in out[1].text
    assert s.hang_up is True
    assert s.phase == "ended"
    assert s.end_reason == "finished"

    snap = s.snapshot()
    assert snap["notes"]["outcome"] == "agreed"
    assert snap["notes"]["discrepancy"] == 1200
    assert snap["email"]["kind"] == "approval_request"
    assert snap["email_valid"] is True
    assert snap["scenario"] is not None
    assert snap["scenario"]["list_price"] == 480
    assert snap["latency_ms"] == {"last": None, "median": None, "count": 0}
    assert [u["id"] for u in snap["transcript"]] == [f"u{i}" for i in range(1, len(s.transcript) + 1)]


def test_negative_control_buyer_resolves_themselves():
    s = CallSession("call-2", "1122", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    s.hear("buyer", "Can you deliver the full quantity?")

    out = s.hear("buyer", "What's your rate for 120 metric tons?")
    assert len(out) == 1
    assert out[0].role == "supplier"
    assert "490" in out[0].text

    out = s.hear("buyer", "I accept 120 metric tons at 490 dollars per ton.")
    assert out[0].role == "supplier"

    out = s.hear("buyer", "Thanks, goodbye.")
    assert all(not d.speak for d in s.decisions)
    assert out[0].role == "supplier"
    assert out[1].role == "copilot"
    assert "$58,800" in out[1].text
    assert s.hang_up is True
    assert s.phase == "ended"


def test_false_goodbye_stays_silent():
    s = CallSession("call-3", "3344", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    s.hear("buyer", "Can you deliver the full quantity?")

    out = s.hear("buyer", "Before we wrap up, what about delivery?")
    assert s.decisions[-1].cue == "false_goodbye"
    assert s.decisions[-1].speak is False
    assert all(line.role != "copilot" for line in out)


def test_dismissal_prevents_second_question_in_soundboard_mode():
    s = CallSession("call-4", "5566", supplier_mode="soundboard", clock=_make_clock())
    s.start()
    assert s.hear("buyer", "Yes.") == []
    assert s.supplier_line("open")[0].role == "supplier"
    assert s.hear("buyer", "We need 150 metric tons.") == []
    assert s.supplier_line("quote")[0].role == "supplier"
    assert s.supplier_line("stock")[0].role == "supplier"

    out = s.hear("buyer", "Okay, thanks. I think that's everything.")
    assert len(out) == 1
    assert out[0].role == "copilot"

    assert s.hear("buyer", "That's fine, we'll sort it out later.") == []
    assert s.hear("buyer", "Goodbye.") == []
    assert s.decisions[-1].speak is False
    assert s.decisions[-1].why_silent == "buyer chose to leave it open"
    assert sum(1 for d in s.decisions if d.speak) == 1


def test_interruption_truncates_question_and_drops_queued_supplier_answer():
    s = CallSession("call-5", "7788", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    s.hear("buyer", "Can you deliver the full quantity?")

    out = s.hear("buyer", "Okay, thanks. I think that's everything.")
    assert len(out) == 2
    assert out[0].role == "copilot"
    assert out[1].role == "supplier"

    # Interrupt mid-question with different casing/spacing
    s.interrupted("  before you FINISH, the  $480 rate ")
    assert s.transcript[-1].speaker == "copilot"
    assert s.transcript[-1].text == "before you FINISH, the  $480 rate"
    assert s.transcript[-1].interrupted is True
    assert s.ledger.price.status == "stale"
    assert s.ledger.price.value == 480


def test_interrupted_supplier_price_removed_from_ledger():
    s = CallSession("call-6", "9900", supplier_mode="soundboard", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.supplier_line("quote")
    assert s.ledger.price.value == 480
    assert s.ledger.price.status == "proposed"

    s.interrupted("For 150 metric tons, I can offer")
    assert s.transcript[-1].text == "For 150 metric tons, I can offer"
    assert s.transcript[-1].interrupted is True
    assert s.ledger.price.status == "open"
    assert s.ledger.price.value is None


def test_interrupted_empty_removes_utterance_and_reverts_bye():
    s = CallSession("call-6b", "9911", supplier_mode="soundboard", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    before_len = len(s.transcript)
    out = s.supplier_line("bye")
    assert len(out) == 2
    assert s.hang_up is True
    assert s.phase == "ended"

    s.interrupted("")
    assert len(s.transcript) == before_len
    assert s.hang_up is False
    assert s.phase == "live"
    assert s.end_reason is None


def test_copilot_words_never_enter_ledger():
    s = CallSession("call-7", "2468", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    s.hear("buyer", "Can you deliver the full quantity?")
    s.hear("buyer", "Okay, thanks. I think that's everything.")

    expected = build([extract(u) for u in s.transcript if u.speaker in ("buyer", "supplier")])
    assert s.ledger == expected


def test_hidden_scenario_never_leaks_while_live():
    s = CallSession("call-8", "1357", scenario=Scenario(list_price=455), clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    snap = s.snapshot()
    assert snap["scenario"] is None
    assert "455" not in json.dumps(snap)

    s.end("hangup")
    ended_snap = s.snapshot()
    assert ended_snap["scenario"] is not None
    assert ended_snap["scenario"]["list_price"] == 455


def test_approve_validation():
    s = CallSession("call-9", "8642", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    s.hear("buyer", "Can you deliver the full quantity?")

    # Open items call cannot be approved even with the matching version
    assert s.approve(s.ledger.version) is False
    assert s.approved_version is None

    s.hear("buyer", "Okay, thanks. I think that's everything.")
    s.hear("buyer", "I accept 120 metric tons at 490 dollars per ton.")
    assert s.ledger.confirmed_total() == 58800

    # Wrong version fails
    assert s.approve(s.ledger.version - 1) is False
    assert s.approved_version is None

    # Matching version after agreement succeeds
    assert s.approve(s.ledger.version) is True
    assert s.approved_version == s.ledger.version
    assert s.snapshot()["approved_version"] == s.ledger.version


def test_manual_check_and_ended_session_behaviour():
    s = CallSession("call-10", "5050", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons. What's your best rate?")
    s.hear("buyer", "Can you deliver the full quantity?")

    expected_q = s.prepared.question
    assert expected_q is not None
    out = s.manual_check()
    assert len(out) == 1
    assert out[0].role == "copilot"
    assert out[0].text == expected_q
    assert s.transcript[-1].speaker == "copilot"
    assert s.transcript[-1].text == expected_q

    # Manual check did not consume the issue or count as an intervention
    follow = s.hear("buyer", "Okay, thanks. I think that's everything.")
    assert follow[0].role == "copilot"
    assert follow[0].text == expected_q

    s.end("user_hangup")
    s.end("second_reason")
    assert s.phase == "ended"
    assert s.end_reason == "user_hangup"
    assert s.hear("buyer", "Hello?") == []
    assert s.hear("supplier", "Hello?") == []
    assert s.supplier_line("open") == []
    assert s.manual_check() == []


def test_empty_input_ignored_and_latency_stats():
    s = CallSession("call-11", "6060", supplier_mode="soundboard", clock=_make_clock())
    s.start()
    assert s.hear("buyer", "") == []
    assert s.hear("buyer", "   \t  ") == []
    assert len(s.transcript) == 1
    assert s.supplier_line("unknown_id") == []
    assert s.hear("supplier", "For 150 metric tons, I can offer 480 dollars per ton.") == []
    assert s.ledger.price.value == 480

    s.note_latency(100.0)
    s.note_latency(300.0)
    s.note_latency(200.0)
    assert s.snapshot()["latency_ms"] == {"last": 200.0, "median": 200.0, "count": 3}


def test_soundboard_wrap_up_open_items_and_human_mode_isolation():
    s = CallSession("call-12", "7070", supplier_mode="soundboard", clock=_make_clock())
    s.start()
    s.hear("buyer", "Yes.")
    s.hear("buyer", "We need 150 metric tons.")
    s.supplier_line("quote")
    s.supplier_line("stock")
    out = s.supplier_line("bye")
    assert len(out) == 2
    assert out[0].role == "supplier"
    assert out[1].role == "copilot"
    assert out[1].interruptible is False
    assert "Before this goes anywhere:" in out[1].text
    assert "7 0 7 0" in out[1].text
    assert s.hang_up is True
    assert s.phase == "ended"
    assert s.snapshot()["notes"]["outcome"] == "open_items"
    assert s.snapshot()["email"]["kind"] == "open_items"


def test_auto_mode_ignores_supplier_line_and_interrupted_no_match():
    s = CallSession("call-13", "8080", supplier_mode="auto", clock=_make_clock())
    s.start()
    assert s.supplier_line("open") == []
    s.hear("buyer", "Yes.")
    before = [u.model_dump() for u in s.transcript]
    s.interrupted("something completely different")
    assert [u.model_dump() for u in s.transcript] == before


def test_supplier_says_records_extracts_and_returns_say():
    class _FailLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("LLM must not be called for supplier speech")

    s = CallSession("call-14", "1414", supplier_mode="soundboard", clock=_make_clock(), llm=_FailLLM())
    assert s.supplier_says("We only have 120 metric tons available.") == []
    s.start()
    s.hear("buyer", "We need 150 metric tons.")

    out = s.supplier_says("  We only have 120 metric tons available.  ")
    assert len(out) == 1
    assert out[0].role == "supplier"
    assert out[0].text == "We only have 120 metric tons available."
    assert s.transcript[-1].speaker == "supplier"
    assert s.transcript[-1].text == "We only have 120 metric tons available."
    assert s.ledger.available_tons == 120
    assert s.prepared.issue == "quantity_not_agreed"


def test_supplier_says_guards_and_truncation():
    auto = CallSession("call-15a", "1515", supplier_mode="auto", clock=_make_clock())
    auto.start()
    assert auto.supplier_says("We only have 120 metric tons available.") == []
    assert auto.ledger.available_tons is None

    sb = CallSession("call-15b", "1516", supplier_mode="soundboard", clock=_make_clock())
    sb.start()
    before_len = len(sb.transcript)
    assert sb.supplier_says("") == []
    assert sb.supplier_says("   \t\n  ") == []
    assert len(sb.transcript) == before_len

    long_text = " ".join(["word"] * 80)  # 399 chars
    assert len(long_text) > 300
    out = sb.supplier_says(long_text)
    assert len(out) == 1
    assert len(out[0].text) <= 300
    expected_cut = long_text[:long_text.rfind(" ", 0, 300)].rstrip()
    assert out[0].text == expected_cut
    assert out[0].text == sb.transcript[-1].text
    assert out[0].text.endswith("word")

    no_space = "a" * 350
    out_ns = sb.supplier_says(no_space)
    assert len(out_ns) == 1
    assert len(out_ns[0].text) == 300


def test_supplier_says_goodbye_ends_call_with_wrap_up():
    s = CallSession("call-16", "1616", supplier_mode="soundboard", clock=_make_clock())
    s.start()
    s.hear("buyer", "We need 150 metric tons.")
    s.supplier_says("For 150 metric tons, I can offer 480 dollars per ton.")
    out = s.supplier_says("Thanks, goodbye.")
    assert len(out) == 2
    assert out[0].role == "supplier"
    assert out[0].text == "Thanks, goodbye."
    assert out[1].role == "copilot"
    assert out[1].interruptible is False
    assert "1 6 1 6" in out[1].text
    assert s.hang_up is True
    assert s.phase == "ended"
    assert s.end_reason == "finished"
    assert s.supplier_says("Wait, one more thing.") == []


def test_snapshot_supplier_source_values():
    class _DummyLLM:
        pass

    sb_no_llm = CallSession("call-17a", "1701", supplier_mode="soundboard", clock=_make_clock())
    sb_with_llm = CallSession("call-17b", "1702", supplier_mode="soundboard", clock=_make_clock(), llm=_DummyLLM())
    auto_no_llm = CallSession("call-17c", "1703", supplier_mode="auto", clock=_make_clock())
    auto_with_llm = CallSession("call-17d", "1704", supplier_mode="auto", clock=_make_clock(), llm=_DummyLLM())

    assert sb_no_llm.snapshot()["supplier_source"] == "person"
    assert sb_with_llm.snapshot()["supplier_source"] == "person"
    assert auto_no_llm.snapshot()["supplier_source"] == "scripted"
    assert auto_with_llm.snapshot()["supplier_source"] == "ai"
