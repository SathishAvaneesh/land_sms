"""
schema.py keeps a hand-written TURN_JSON_SCHEMA next to the LeadTurn/Extracted
pydantic models because both LLM backends need a plain JSON Schema dict, not a
pydantic model. The two are edited by hand and can drift silently — this is
that guard.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sms.schema import Extracted, LeadTurn, TURN_JSON_SCHEMA


def test_top_level_schema_properties_match_leadturn_fields():
    assert set(TURN_JSON_SCHEMA["properties"].keys()) == set(LeadTurn.model_fields.keys())


def test_extracted_schema_properties_match_extracted_fields():
    extracted_schema = TURN_JSON_SCHEMA["properties"]["extracted"]["properties"]
    assert set(extracted_schema.keys()) == set(Extracted.model_fields.keys())


def test_schema_required_covers_every_field_pydantic_cannot_default():
    # The JSON Schema's "required" is allowed to be a SUPERSET of pydantic's
    # required fields -- ready_for_handoff/escalate_to_human/opt_out have a
    # Python default (False) but are still marked required in the schema on
    # purpose, so a strict-mode LLM must explicitly decide them rather than
    # silently omitting a safety-relevant flag. What must never happen is the
    # reverse: a field pydantic truly requires (no default) missing from the
    # schema's required list, which would let a provider omit it legally.
    required_in_pydantic = {
        name for name, field in LeadTurn.model_fields.items() if field.is_required()
    }
    assert required_in_pydantic <= set(TURN_JSON_SCHEMA["required"])


def test_sentiment_enum_matches_the_literal_type():
    import typing

    literal_values = set(typing.get_args(LeadTurn.model_fields["sentiment"].annotation))
    assert literal_values == set(TURN_JSON_SCHEMA["properties"]["sentiment"]["enum"])


def test_a_valid_leadturn_instance_has_no_extra_keys_beyond_the_schema():
    # additionalProperties: False means the schema is the ceiling on what a
    # model can return -- make sure LeadTurn itself doesn't exceed it.
    turn = LeadTurn(
        reply_text="ok",
        send_reply=True,
        sentiment="warm",
        likelihood_to_sell=3,
    )
    dumped = turn.model_dump()
    assert set(dumped.keys()) <= set(TURN_JSON_SCHEMA["properties"].keys())
