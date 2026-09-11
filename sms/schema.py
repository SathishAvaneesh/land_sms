"""The contract between the model and the rest of the system."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Extracted(BaseModel):
    confirmed_owner: Optional[bool] = None
    asking_price: Optional[float] = None
    price_flexible: Optional[bool] = None
    back_taxes_or_liens: Optional[str] = None
    road_access: Optional[str] = None
    wetlands_or_flood: Optional[str] = None
    utilities: Optional[str] = None
    acreage: Optional[float] = None
    apn_or_address: Optional[str] = None
    timeline: Optional[str] = None
    motivation: Optional[str] = None
    callback_time: Optional[str] = None


class LeadTurn(BaseModel):
    reply_text: Optional[str] = None
    send_reply: bool
    extracted: Extracted = Field(default_factory=Extracted)
    sentiment: Literal["hot", "warm", "cold", "dead"]
    likelihood_to_sell: int = Field(ge=1, le=5)
    ready_for_handoff: bool = False
    escalate_to_human: bool = False
    escalation_reason: Optional[str] = None
    opt_out: bool = False


# Hand-written JSON Schema (both HF json_schema mode and Anthropic tool-use want this).
# Kept in sync with the models above by the test in tests_smoke.py.
TURN_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "reply_text": {
            "type": ["string", "null"],
            "description": "The SMS to send. Null if send_reply is false.",
        },
        "send_reply": {"type": "boolean"},
        "extracted": {
            "type": "object",
            "properties": {
                "confirmed_owner": {"type": ["boolean", "null"]},
                "asking_price": {"type": ["number", "null"]},
                "price_flexible": {"type": ["boolean", "null"]},
                "back_taxes_or_liens": {"type": ["string", "null"]},
                "road_access": {"type": ["string", "null"]},
                "wetlands_or_flood": {"type": ["string", "null"]},
                "utilities": {"type": ["string", "null"]},
                "acreage": {"type": ["number", "null"]},
                "apn_or_address": {"type": ["string", "null"]},
                "timeline": {"type": ["string", "null"]},
                "motivation": {"type": ["string", "null"]},
                "callback_time": {
                    "type": ["string", "null"],
                    "description": "Specific callback time the seller agreed to, ISO8601 if possible.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        "sentiment": {"type": "string", "enum": ["hot", "warm", "cold", "dead"]},
        "likelihood_to_sell": {"type": "integer", "minimum": 1, "maximum": 5},
        "ready_for_handoff": {"type": "boolean"},
        "escalate_to_human": {"type": "boolean"},
        "escalation_reason": {"type": ["string", "null"]},
        "opt_out": {"type": "boolean"},
    },
    "required": [
        "send_reply",
        "sentiment",
        "likelihood_to_sell",
        "ready_for_handoff",
        "escalate_to_human",
        "opt_out",
    ],
    "additionalProperties": False,
}
