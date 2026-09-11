"""
Swappable LLM adapter.

Both backends return the SAME validated LeadTurn object, so the rest of the
app never knows or cares which model produced it. Flip LLM_BACKEND in .env
to A/B test GLM (HF Router) against Claude on JSON-validity and latency.
"""

import json
import os
import time
from typing import Optional, Tuple

from pydantic import ValidationError

from .schema import LeadTurn, TURN_JSON_SCHEMA

LLM_BACKEND = os.environ.get("LLM_BACKEND", "hf")  # "hf" | "anthropic"

HF_MODEL = os.environ.get("HF_MODEL", "zai-org/GLM-5.2:novita")
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001")


class LLMError(Exception):
    pass


# ---------------------------------------------------------------- HF Router

def _hf_client():
    from openai import OpenAI

    return OpenAI(
        base_url="https://router.huggingface.co/v1",
        api_key=os.environ["HF_TOKEN"],
    )


def _call_hf(system_prompt: str, transcript: str) -> str:
    client = _hf_client()

    # Try native structured output first. Not every HF provider supports
    # json_schema, so we fall back to json_object, then to plain prompting.
    attempts = [
        {
            "type": "json_schema",
            "json_schema": {"name": "lead_turn", "schema": TURN_JSON_SCHEMA, "strict": True},
        },
        {"type": "json_object"},
        None,
    ]

    last_err: Optional[Exception] = None
    for response_format in attempts:
        try:
            kwargs = dict(
                model=HF_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": transcript},
                ],
                temperature=0.4,
                max_tokens=800,
            )
            if response_format:
                kwargs["response_format"] = response_format
            completion = client.chat.completions.create(**kwargs)
            return completion.choices[0].message.content or ""
        except Exception as e:  # provider rejected the response_format, or transient
            last_err = e
            continue

    raise LLMError(f"HF call failed: {last_err}")


# ---------------------------------------------------------------- Anthropic

def _call_anthropic(system_prompt: str, transcript: str) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    # Forced tool-use is the most reliable way to get strict JSON out of Claude.
    resp = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=800,
        system=[
            {
                "type": "text",
                "text": system_prompt,
                "cache_control": {"type": "ephemeral"},  # prompt caching: system prompt is static
            }
        ],
        tools=[
            {
                "name": "record_turn",
                "description": "Record the reply and everything learned about this lead.",
                "input_schema": TURN_JSON_SCHEMA,
            }
        ],
        tool_choice={"type": "tool", "name": "record_turn"},
        messages=[{"role": "user", "content": transcript}],
    )

    for block in resp.content:
        if block.type == "tool_use":
            return json.dumps(block.input)

    raise LLMError("Anthropic returned no tool_use block")


# ---------------------------------------------------------------- public API

def _extract_json(raw: str) -> dict:
    """Models sometimes wrap JSON in prose or fences. Dig it out."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            return json.loads(raw[start : end + 1])
        raise


def run_turn(system_prompt: str, transcript: str) -> Tuple[LeadTurn, dict]:
    """
    Returns (validated_turn, telemetry).

    Raises LLMError if we cannot get schema-valid JSON after a retry — the
    caller MUST treat that as an escalation, never as 'send nothing and move on'.
    """
    caller = _call_hf if LLM_BACKEND == "hf" else _call_anthropic

    last_err: Optional[Exception] = None
    for attempt in (1, 2):
        started = time.monotonic()
        try:
            raw = caller(system_prompt, transcript)
            turn = LeadTurn.model_validate(_extract_json(raw))
            return turn, {
                "backend": LLM_BACKEND,
                "model": HF_MODEL if LLM_BACKEND == "hf" else ANTHROPIC_MODEL,
                "latency_s": round(time.monotonic() - started, 2),
                "attempts": attempt,
                "json_valid": True,
            }
        except (ValidationError, json.JSONDecodeError, LLMError) as e:
            last_err = e
            # On retry, nudge the model harder toward clean JSON.
            transcript = (
                transcript
                + "\n\n[SYSTEM] Your previous output was not valid against the required "
                "schema. Return ONLY the JSON object. No prose, no code fences."
            )

    raise LLMError(f"No schema-valid output after 2 attempts: {last_err}")
