"""Stages 3+4 — Gate & Decide: deterministic policy-driven action selection.

Named rules A-D, eligibility checks, rate limiting, quiet hours, fallback ladder.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .schemas import (
    ActionIntent,
    ActionStatus,
    ActionTool,
    CallContext,
    ClaimedType,
    ConfirmMode,
    CustomerPolicy,
    ImpersonationClaim,
    RiskLevel,
    Signal,
    ToolPolicy,
)

# ─── Risk level ordering for comparison ──────────────────────────────────────

_LEVEL_ORDER = {RiskLevel.safe: 0, RiskLevel.suspicious: 1, RiskLevel.high_risk: 2, RiskLevel.critical: 3}

# Fallback ladder: if preferred tool is disabled, try next
_FALLBACK_LADDER = {
    ActionTool.call_family_member: ActionTool.alert_family_whatsapp,
    ActionTool.alert_family_whatsapp: ActionTool.send_phone_popup,
    ActionTool.play_call_voice_alert: ActionTool.send_phone_popup,
}

# ─── Graduated escalation tier ladder ────────────────────────────────────────
# Generic band-based pass climbs this ladder one step at a time. Named rules
# can still emit their specific tool; the tier counter tracks the highest tier
# reached so far across both rule-driven and generic actions.
TIER_LADDER: list[ActionTool] = [
    ActionTool.send_phone_popup,        # tier 0 — silent on-device warning
    ActionTool.play_call_voice_alert,   # tier 1 — speak into the live call
    ActionTool.alert_family_whatsapp,   # tier 2 — loop family in silently
    ActionTool.call_family_member,      # tier 3 — ring a relative
]

_TOOL_TIER: dict[ActionTool, int] = {t: i for i, t in enumerate(TIER_LADDER)}

# Climb cooldown — number of turns the score must hold or rise before the next
# tier unlocks via the "elapsed turns" path (sev-3 and score-jump paths bypass).
TIER_HOLD_TURNS = 2
# Minimum score climb (vs. score at last intervention) that unlocks the next tier.
TIER_CLIMB_DELTA = 10


class DecideResult:
    """Outcome of the decide stage, including escalation-state updates."""

    __slots__ = (
        "actions",
        "action_counter",
        "intervention_tier",
        "last_intervention_turn",
        "score_at_last_intervention",
    )

    def __init__(
        self,
        actions: list[ActionIntent],
        action_counter: int,
        intervention_tier: int,
        last_intervention_turn: int,
        score_at_last_intervention: int,
    ):
        self.actions = actions
        self.action_counter = action_counter
        self.intervention_tier = intervention_tier
        self.last_intervention_turn = last_intervention_turn
        self.score_at_last_intervention = score_at_last_intervention

    def __iter__(self):
        # Backwards-compat with the old `actions, counter = decide_actions(...)` shape.
        yield self.actions
        yield self.action_counter


def decide_actions(
    risk_level: RiskLevel,
    risk_score: int,
    confidence: float,
    signals_this_turn: list[Signal],
    impersonation_claim: ImpersonationClaim | None,
    context: CallContext,
    policy: CustomerPolicy,
    actions_taken: dict[str, list[float]],  # tool -> list of timestamps
    action_counter: int,
    intervention_tier: int = -1,
    last_intervention_turn: int = -1,
    score_at_last_intervention: int = 0,
    turns_seen: int = 0,
    timezone: str | None = None,
) -> DecideResult:
    """Run gate + decide with graduated escalation.

    Named rules A-D still emit their specific tool. The generic pass emits AT MOST
    ONE additional tool, and only the next tier above the highest tier reached so
    far — gated by `_can_escalate` (sev-3 this turn, or score-climb ≥ TIER_CLIMB_DELTA
    since last intervention, or TIER_HOLD_TURNS turns elapsed without score drop).
    """
    now = datetime.now(UTC).timestamp()
    proposed: list[ActionIntent] = []

    # ── Named rules ──────────────────────────────────────────────────────
    rule_actions = _apply_named_rules(risk_level, confidence, signals_this_turn, impersonation_claim, context, policy)

    for requested_tool, args, reason, force_confirm, bypass_band in rule_actions:
        resolved_tool, confirm = _resolve_tool(
            requested_tool, risk_level, risk_score, confidence, policy,
            actions_taken, now, force_confirm, bypass_band, timezone,
        )
        if resolved_tool is None:
            continue
        if resolved_tool != requested_tool:
            args = _build_generic_args(resolved_tool, context, risk_level)
            if args is None:
                continue
        action_counter += 1
        proposed.append(ActionIntent(
            id=f"act_{action_counter}",
            tool=resolved_tool,
            args=args,
            reason=reason,
            requires_confirmation=(confirm == ConfirmMode.gate),
            status=ActionStatus.pending_confirmation if confirm == ConfirmMode.gate else ActionStatus.proposed,
        ))

    # Track the highest tier any rule-driven action reached this turn.
    tier_after_rules = max(
        [intervention_tier] + [_TOOL_TIER.get(a.tool, -1) for a in proposed],
    )

    # ── Generic band-based pass: one tier-up at most ────────────────────
    # Named rules count as THE intervention for this turn — they're intentional
    # fast-paths. If any fired, do not pile a generic-pass tool on top.
    rule_fired_this_turn = bool(proposed)
    can_escalate = (not rule_fired_this_turn) and _can_escalate(
        risk_score=risk_score,
        signals_this_turn=signals_this_turn,
        last_intervention_turn=last_intervention_turn,
        score_at_last_intervention=score_at_last_intervention,
        turns_seen=turns_seen,
    )

    generic_action: ActionIntent | None = None
    new_tier_from_generic = tier_after_rules

    if can_escalate:
        already_proposed_tools = {a.tool for a in proposed}
        # Walk the ladder starting one step above the highest tier reached.
        for tier_idx in range(tier_after_rules + 1, len(TIER_LADDER)):
            tool_enum = TIER_LADDER[tier_idx]
            if tool_enum in already_proposed_tools:
                continue
            tp = policy.tools.get(tool_enum.value)
            if tp is None or tp.confirm == ConfirmMode.off:
                continue
            if not _is_eligible(tool_enum, risk_level, risk_score, confidence, policy, actions_taken, now):
                continue
            tool_after_qh = _apply_quiet_hours(tool_enum, policy, timezone)
            if tool_after_qh is None:
                continue
            if tool_after_qh != tool_enum and not _is_eligible(
                tool_after_qh, risk_level, risk_score, confidence, policy, actions_taken, now,
            ):
                continue
            if tool_after_qh in already_proposed_tools:
                continue
            args = _build_generic_args(tool_after_qh, context, risk_level)
            if args is None:
                continue
            final_tp = policy.tools.get(tool_after_qh.value, tp)
            confirm = final_tp.confirm if final_tp else tp.confirm
            action_counter += 1
            generic_action = ActionIntent(
                id=f"act_{action_counter}",
                tool=tool_after_qh,
                args=args,
                reason=f"Graduated escalation: tier {tier_idx} ({tool_after_qh.value}) at {risk_level.value}",
                requires_confirmation=(confirm == ConfirmMode.gate),
                status=ActionStatus.pending_confirmation if confirm == ConfirmMode.gate else ActionStatus.proposed,
                result=None,
            )
            new_tier_from_generic = max(tier_after_rules, _TOOL_TIER.get(tool_after_qh, tier_idx))
            break

    if generic_action is not None:
        proposed.append(generic_action)

    # ── Update escalation state ──────────────────────────────────────────
    new_tier = max(tier_after_rules, new_tier_from_generic)
    if proposed:
        new_last_turn = turns_seen
        new_score_at_last = risk_score
    else:
        new_last_turn = last_intervention_turn
        new_score_at_last = score_at_last_intervention

    return DecideResult(
        actions=proposed,
        action_counter=action_counter,
        intervention_tier=new_tier,
        last_intervention_turn=new_last_turn,
        score_at_last_intervention=new_score_at_last,
    )


def _can_escalate(
    risk_score: int,
    signals_this_turn: list[Signal],
    last_intervention_turn: int,
    score_at_last_intervention: int,
    turns_seen: int,
) -> bool:
    """Decide whether the generic pass may climb to the next tier this turn.

    Always allow the very first intervention. After that, require ONE of:
    - a new severity-3 signal this turn (active extraction — fast climb)
    - the score has climbed by ≥ TIER_CLIMB_DELTA since the last intervention
    - at least TIER_HOLD_TURNS turns have elapsed without the score dropping
    """
    # First-ever intervention — let the gate decide based on band alone.
    if last_intervention_turn < 0:
        return True

    # Fast path: active extraction signal this turn.
    if any(s.severity == 3 and s.is_new for s in signals_this_turn):
        return True

    # Score climbed materially since the last intervention.
    if risk_score - score_at_last_intervention >= TIER_CLIMB_DELTA:
        return True

    # Enough turns have passed and the score is holding or rising.
    elapsed = turns_seen - last_intervention_turn
    if elapsed >= TIER_HOLD_TURNS and risk_score >= score_at_last_intervention:
        return True

    return False


def _apply_named_rules(
    risk_level: RiskLevel,
    confidence: float,
    signals_this_turn: list[Signal],
    impersonation_claim: ImpersonationClaim | None,
    context: CallContext,
    policy: CustomerPolicy,
) -> list[tuple[ActionTool, dict, str, ConfirmMode | None, bool]]:
    """Named rules A-D. Returns list of (tool, args, reason, force_confirm_override, bypass_band)."""
    results: list[tuple[ActionTool, dict, str, ConfirmMode | None, bool]] = []
    has_sev3 = any(s.severity == 3 and s.is_new for s in signals_this_turn)
    has_payment_or_cred = any(
        s.severity == 3 and s.is_new and s.category in ("payment_fraud", "credential_theft")
        for s in signals_this_turn
    )
    has_provider_mismatch = any(s.id == "provider_mismatch" for s in signals_this_turn)

    # Rule A — Family-impersonation verification (immediate, even at mid risk)
    if impersonation_claim and impersonation_claim.claimed_type == ClaimedType.family:
        contact = _find_callable_contact(impersonation_claim.claimed_name, context)
        if contact:
            results.append((
                ActionTool.call_family_member,
                {"contact_id": contact.id, "reason": f"Verify identity — caller claims to be {contact.name}"},
                f"Rule A: verify family impersonation claim ({contact.name})",
                ConfirmMode.auto,  # verification is time-sensitive, default auto
                True,  # bypass band gate — this is verification, not escalation
            ))

    # Rule B — Imminent-danger family escalation
    if risk_level == RiskLevel.critical and has_payment_or_cred:
        primary = _find_primary_callable(context)
        if primary:
            results.append((
                ActionTool.call_family_member,
                {"contact_id": primary.id, "reason": "Critical scam — active extraction in progress"},
                "Rule B: imminent danger escalation",
                None,  # use policy default
                False,
            ))

    # Rule C — Live voice alert during active extraction
    if _LEVEL_ORDER[risk_level] >= _LEVEL_ORDER[RiskLevel.high_risk] and has_sev3:
        results.append((
            ActionTool.play_call_voice_alert,
            {"message": "⚠️ Warning: this call may be a scam. Do not share personal information or make payments.", "interrupt_caller": True},
            "Rule C: voice alert during active extraction",
            None,
            False,
        ))

    # Rule D — Provider mismatch popup
    if has_provider_mismatch:
        mismatch_sig = next((s for s in signals_this_turn if s.id == "provider_mismatch"), None)
        if mismatch_sig:
            results.append((
                ActionTool.send_phone_popup,
                {"title": "⚠️ Identity mismatch", "body": mismatch_sig.label},
                "Rule D: provider mismatch warning",
                None,
                False,
            ))

    return results


def _resolve_tool(
    tool: ActionTool,
    risk_level: RiskLevel,
    risk_score: int,
    confidence: float,
    policy: CustomerPolicy,
    actions_taken: dict[str, list[float]],
    now: float,
    force_confirm: ConfirmMode | None,
    bypass_band: bool = False,
    timezone: str | None = None,
) -> tuple[ActionTool | None, ConfirmMode]:
    """Check eligibility, apply fallback ladder if needed. Returns (tool, confirm) or (None, _)."""
    candidate = tool
    while candidate is not None:
        if _is_eligible(candidate, risk_level, risk_score, confidence, policy, actions_taken, now, bypass_band=bypass_band):
            # Apply quiet-hours rewriting
            rewritten = _apply_quiet_hours(candidate, policy, timezone)
            if rewritten is None:
                return None, ConfirmMode.auto
            if rewritten != candidate and not _is_eligible(
                rewritten, risk_level, risk_score, confidence, policy,
                actions_taken, now, bypass_band=bypass_band,
            ):
                return None, ConfirmMode.auto
            tp = policy.tools.get(rewritten.value)
            confirm = force_confirm if force_confirm is not None else (tp.confirm if tp else ConfirmMode.auto)
            return rewritten, confirm
        candidate = _FALLBACK_LADDER.get(candidate)
    return None, ConfirmMode.auto


def _is_eligible(
    tool: ActionTool,
    risk_level: RiskLevel,
    risk_score: int,
    confidence: float,
    policy: CustomerPolicy,
    actions_taken: dict[str, list[float]],
    now: float,
    bypass_band: bool = False,
) -> bool:
    """Check all eligibility conditions for a tool."""
    tp = policy.tools.get(tool.value)
    if tp is None:
        return False
    if tp.confirm == ConfirmMode.off:
        return False

    # Band gate (score-based, sensitivity-adjusted) — skipped for verification rules
    if not bypass_band:
        from .scoring import band_min
        min_score = band_min(tp.min_level.value, policy.sensitivity.value)
        if risk_score < min_score:
            return False

    # Confidence gate
    if tp.min_confidence is not None and confidence < tp.min_confidence:
        return False

    # Rate limiting
    rl = policy.rate_limits.get(tool.value)
    if rl:
        tool_history = actions_taken.get(tool.value, [])
        if rl.max_per_call is not None and len(tool_history) >= rl.max_per_call:
            return False
        if rl.min_seconds_between is not None and tool_history:
            last = max(tool_history)
            if (now - last) < rl.min_seconds_between:
                return False

    return True


def _find_callable_contact(claimed_name: str | None, context: CallContext):
    """Find a family contact matching the claimed name who can be called."""
    if not claimed_name:
        # Return first callable contact
        return next((c for c in context.family_contacts if c.can_call), None)
    name_lower = claimed_name.lower()
    for c in context.family_contacts:
        if c.can_call and (name_lower in c.name.lower() or c.name.lower() in name_lower):
            return c
    # No name match — return first callable
    return next((c for c in context.family_contacts if c.can_call), None)


def _find_primary_callable(context: CallContext):
    """Find the primary callable family contact."""
    return next((c for c in context.family_contacts if c.can_call), None)


# ─── Quiet hours ─────────────────────────────────────────────────────────────

from zoneinfo import ZoneInfo
from datetime import time as dt_time


def _is_quiet_hours(policy: CustomerPolicy, timezone: str | None = None) -> bool:
    """Check if current time falls in the quiet hours window."""
    qh = policy.quiet_hours
    if not qh.enabled:
        return False
    try:
        tz = ZoneInfo(timezone or qh.tz)
    except Exception:
        return False  # invalid timezone -> not quiet
    now_local = datetime.now(tz).time()
    from_t = dt_time.fromisoformat(qh.from_time)
    to_t = dt_time.fromisoformat(qh.to_time)
    # Handle cross-midnight windows (e.g., 22:00-07:00)
    if from_t <= to_t:
        return from_t <= now_local <= to_t
    else:
        return now_local >= from_t or now_local <= to_t


def _apply_quiet_hours(
    tool: ActionTool, policy: CustomerPolicy, timezone: str | None
) -> ActionTool | None:
    """During quiet hours, suppress or downgrade loud actions."""
    if not _is_quiet_hours(policy, timezone):
        return tool
    qh = policy.quiet_hours
    if tool.value in qh.suppress:
        if qh.downgrade_to:
            try:
                return ActionTool(qh.downgrade_to)
            except ValueError:
                return None
        return None  # suppress entirely
    return tool


# ─── Generic band-based helpers ──────────────────────────────────────────────

def _build_generic_args(
    tool: ActionTool, context: CallContext, risk_level: RiskLevel
) -> dict | None:
    """Build default arguments for a tool when fired via generic band-based emission."""
    pp_name = "The protected person"
    if context.protected_person and context.protected_person.name:
        pp_name = context.protected_person.name

    if tool == ActionTool.send_phone_popup:
        severity = "danger" if _LEVEL_ORDER[risk_level] >= _LEVEL_ORDER[RiskLevel.high_risk] else "warning"
        return {
            "title": "Possible scam call",
            "body": "This call shows signs of a scam. Please be cautious.",
            "severity": severity,
            "dismissible": True,
        }
    elif tool == ActionTool.alert_family_whatsapp:
        return _build_whatsapp_args(context, risk_level)
    elif tool == ActionTool.play_call_voice_alert:
        return {
            "message": "Warning: this call may be a scam. Please be cautious.",
            "interrupt_caller": False,
        }
    elif tool == ActionTool.call_family_member:
        primary = _find_primary_callable(context)
        if not primary:
            return None
        urgency = _urgency_for_level(risk_level)
        return {
            "contact_id": primary.id,
            "reason": "Elevated scam risk detected",
            "urgency": urgency,
        }
    return None


def _build_whatsapp_args(context: CallContext, risk_level: RiskLevel) -> dict:
    """Build WhatsApp alert args using in_alert_group contacts."""
    alert_contacts = [c for c in context.family_contacts if c.in_alert_group]
    if alert_contacts:
        recipients = ["alert_group"]
    elif context.family_contacts:
        recipients = [context.family_contacts[0].id]
    else:
        recipients = []

    pp_name = "The protected person"
    if context.protected_person and context.protected_person.name:
        pp_name = context.protected_person.name

    return {
        "recipients": recipients,
        "message": f"{pp_name} may be on a scam call right now. Please check on them.",
        "urgency": _urgency_for_level(risk_level),
    }


def _urgency_for_level(risk_level: RiskLevel) -> str:
    """Map risk level to urgency string."""
    mapping = {
        RiskLevel.safe: "low",
        RiskLevel.suspicious: "medium",
        RiskLevel.high_risk: "high",
        RiskLevel.critical: "high",
    }
    return mapping.get(risk_level, "medium")
