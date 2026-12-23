"""Anthropic LLM client — Stage 1 (Detect only). No action decisions."""

from __future__ import annotations

import anthropic

from .config import ANTHROPIC_API_KEY, CLAUDE_MODEL
from .schemas import LLMOutput

# The tool schema forces structured detection output — no actions
RESPOND_TOOL = {
    "name": "respond",
    "description": "Provide scam detection evidence for this transcript chunk.",
    "input_schema": {
        "type": "object",
        "required": ["signals", "proposed_delta", "confidence", "reassurance_flag", "rationale"],
        "properties": {
            "signals": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "label", "category", "severity", "quote", "is_new"],
                    "properties": {
                        "id": {"type": "string"},
                        "label": {"type": "string"},
                        "category": {"type": "string"},
                        "severity": {"type": "integer", "minimum": 1, "maximum": 3},
                        "quote": {"type": "string"},
                        "is_new": {"type": "boolean"},
                    },
                },
            },
            "proposed_delta": {"type": "integer", "minimum": 0, "maximum": 100},
            "scam_type": {
                "type": ["string", "null"],
                "enum": [
                    "government_impersonation", "tech_support",
                    "payment_fraud", "credential_theft",
                    "grandparent", "prize_lottery", "manipulation",
                    None,
                ],
            },
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reassurance_flag": {"type": "boolean"},
            "impersonation_claim": {
                "type": ["object", "null"],
                "properties": {
                    "claimed_type": {"type": "string", "enum": ["bank", "credit_card", "insurer", "telecom", "family", "government", "other"]},
                    "claimed_name": {"type": ["string", "null"]},
                },
                "required": ["claimed_type"],
            },
            "rationale": {"type": "string"},
        },
    },
}

_client: anthropic.AsyncAnthropic | None = None


def _get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
    return _client


async def call_llm(system_prompt: str, user_content: str) -> LLMOutput:
    """Call Claude with forced tool_use. Returns validated LLMOutput (detection only)."""
    client = _get_client()
    response = await client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=1024,
        system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user_content}],
        tools=[RESPOND_TOOL],
        tool_choice={"type": "tool", "name": "respond"},
    )

    tool_block = next(
        (b for b in response.content if b.type == "tool_use" and b.name == "respond"),
        None,
    )
    if tool_block is None:
        raise ValueError("LLM did not return a respond tool_use block")

    return LLMOutput.model_validate(tool_block.input)
