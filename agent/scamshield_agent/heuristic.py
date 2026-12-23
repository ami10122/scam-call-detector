"""Keyword-based heuristic detector -- fallback when the LLM is unavailable.

Returns the same LLMOutput shape so the scoring pipeline is unchanged.
meta.detector should be set to "heuristic" by the caller.
"""
from __future__ import annotations

import re

from .schemas import LLMOutput, LLMSignal


# (compiled_pattern, signal_id, label, category, severity)
_KEYWORD_RULES: list[tuple[re.Pattern, str, str, str, int]] = [
    (re.compile(r"gift\s*card", re.I),
     "gift_card", "Gift card demand", "payment_fraud", 3),
    (re.compile(r"wire\s*transfer|money\s*transfer|bank\s*transfer", re.I),
     "wire_transfer", "Wire/money transfer request", "payment_fraud", 3),
    (re.compile(r"\b(OTP|PIN|password|verification\s*code)\b", re.I),
     "credential_request", "Credential/OTP request", "credential_theft", 3),
    (re.compile(r"(TeamViewer|AnyDesk|remote\s*access|screen\s*share)", re.I),
     "remote_access", "Remote access request", "credential_theft", 3),
    (re.compile(r"(arrest|police|warrant|legal\s*action)", re.I),
     "legal_threat", "Legal/arrest threat", "government_impersonation", 2),
    (re.compile(r"(tax\s*office|IRS|government|ministry|authority)", re.I),
     "gov_claim", "Government authority claim", "government_impersonation", 2),
    (re.compile(r"(don'?t\s*tell|keep\s*(it\s*)?secret|between\s*us)", re.I),
     "secrecy_demand", "Secrecy demand", "manipulation", 2),
    (re.compile(r"(hurry|immediately|right\s*now|urgent|act\s*fast)", re.I),
     "urgency", "Urgency pressure", "manipulation", 1),
    (re.compile(r"(prize|lottery|winner|congratulations.*won)", re.I),
     "prize_claim", "Prize/lottery claim", "prize_lottery", 2),
    (re.compile(r"(grandma|grandpa|grandson|granddaughter|it'?s\s*me)", re.I),
     "family_claim", "Family identity claim", "grandparent", 2),
]


def heuristic_detect(chunk_text: str, speaker: str, signals_seen: set[str]) -> LLMOutput:
    """Run keyword detection on a single chunk. Returns valid LLMOutput."""
    signals: list[LLMSignal] = []
    max_severity = 0

    for pattern, sig_id, label, category, severity in _KEYWORD_RULES:
        match = pattern.search(chunk_text)
        if match and sig_id not in signals_seen:
            signals.append(LLMSignal(
                id=sig_id,
                label=label,
                category=category,
                severity=severity,
                quote=match.group(0),
                is_new=True,
            ))
            max_severity = max(max_severity, severity)

    # Coarse delta based on max severity
    delta_map = {0: 0, 1: 8, 2: 20, 3: 40}
    delta = delta_map.get(max_severity, 0)

    # Infer scam type from the most frequent category
    scam_type = None
    if signals:
        categories = [s.category for s in signals]
        scam_type = max(set(categories), key=categories.count)

    return LLMOutput(
        signals=signals,
        proposed_delta=min(delta, 100),
        scam_type=scam_type,
        confidence=0.3,  # low confidence for heuristic
        reassurance_flag=False,
        impersonation_claim=None,
        rationale=(
            f"Heuristic: {len(signals)} keyword match(es)"
            if signals
            else "Heuristic: no keyword matches"
        ),
    )
