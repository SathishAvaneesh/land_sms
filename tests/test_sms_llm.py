"""
CLAUDE.md constraint #8: malformed JSON escalates, it never silently drops a
lead. run_turn() is the boundary that must turn "the model said something
weird" into a raised LLMError, which app.py then escalates instead of sending.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import json

import pytest

import sms.llm as llm
from sms.schema import LeadTurn

VALID_TURN = {
    "reply_text": "sounds good, does tomorrow at 2 work for a quick call?",
    "send_reply": True,
    "extracted": {"confirmed_owner": True},
    "sentiment": "warm",
    "likelihood_to_sell": 3,
    "ready_for_handoff": False,
    "escalate_to_human": False,
    "opt_out": False,
}


# ---------------------------------------------------------------- _extract_json

def test_extract_json_plain():
    assert llm._extract_json(json.dumps(VALID_TURN)) == VALID_TURN


def test_extract_json_fenced_with_language_tag():
    raw = "```json\n" + json.dumps(VALID_TURN) + "\n```"
    assert llm._extract_json(raw) == VALID_TURN


def test_extract_json_fenced_no_language_tag():
    raw = "```\n" + json.dumps(VALID_TURN) + "\n```"
    assert llm._extract_json(raw) == VALID_TURN


def test_extract_json_wrapped_in_prose():
    raw = f"Sure, here's the turn:\n{json.dumps(VALID_TURN)}\nLet me know if that works."
    assert llm._extract_json(raw) == VALID_TURN


def test_extract_json_garbage_raises():
    with pytest.raises(json.JSONDecodeError):
        llm._extract_json("not json at all, sorry")


# ---------------------------------------------------------------- run_turn

def test_run_turn_success_first_attempt(monkeypatch):
    monkeypatch.setattr(llm, "_call_hf", lambda system, transcript: json.dumps(VALID_TURN))
    turn, telemetry = llm.run_turn("system", "transcript")
    assert isinstance(turn, LeadTurn)
    assert turn.sentiment == "warm"
    assert telemetry["json_valid"] is True
    assert telemetry["attempts"] == 1


def test_run_turn_recovers_on_retry(monkeypatch):
    calls = {"n": 0}

    def flaky(system, transcript):
        calls["n"] += 1
        if calls["n"] == 1:
            return "not json"
        return json.dumps(VALID_TURN)

    monkeypatch.setattr(llm, "_call_hf", flaky)
    turn, telemetry = llm.run_turn("system", "transcript")
    assert isinstance(turn, LeadTurn)
    assert telemetry["attempts"] == 2


def test_run_turn_malformed_json_both_attempts_raises_llm_error(monkeypatch):
    monkeypatch.setattr(llm, "_call_hf", lambda system, transcript: "definitely not json")
    with pytest.raises(llm.LLMError):
        llm.run_turn("system", "transcript")


def test_run_turn_schema_invalid_both_attempts_raises_llm_error(monkeypatch):
    # Valid JSON, but fails LeadTurn validation (missing required fields).
    bad = json.dumps({"send_reply": True})
    monkeypatch.setattr(llm, "_call_hf", lambda system, transcript: bad)
    with pytest.raises(llm.LLMError):
        llm.run_turn("system", "transcript")


def test_run_turn_out_of_range_likelihood_is_rejected(monkeypatch):
    turn = dict(VALID_TURN, likelihood_to_sell=99)  # schema.py bounds this 1-5
    monkeypatch.setattr(llm, "_call_hf", lambda system, transcript: json.dumps(turn))
    with pytest.raises(llm.LLMError):
        llm.run_turn("system", "transcript")


def test_run_turn_uses_anthropic_backend_when_configured(monkeypatch):
    monkeypatch.setattr(llm, "LLM_BACKEND", "anthropic")
    monkeypatch.setattr(llm, "_call_anthropic", lambda system, transcript: json.dumps(VALID_TURN))
    turn, telemetry = llm.run_turn("system", "transcript")
    assert isinstance(turn, LeadTurn)
    assert telemetry["backend"] == "anthropic"
