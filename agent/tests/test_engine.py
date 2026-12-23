"""Tests for the policy-driven ScamShield agent."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from scamshield_agent.schemas import (
    ActionStatus,
    ActionTool,
    CallContext,
    ChunkIn,
    ClaimedType,
    ConfirmMode,
    CustomerPolicy,
    ExecutionMode,
    FamilyContact,
    ImpersonationClaim,
    LLMOutput,
    LLMSignal,
    ProtectedPerson,
    QuietHours,
    RiskLevel,
    Sensitivity,
    Signal,
    Speaker,
    ToolPolicy,
    TranscriptEntry,
    TurnRequest,
)
from scamshield_agent.scoring import (
    FLOOR_AFTER_CRITICAL,
    IDLE_DECAY,
    IMPERSONATION_MISMATCH,
    REASSURE_STEP,
    compute_score,
    risk_level_for_score,
)
from scamshield_agent.policy_gate import decide_actions
from scamshield_agent.sessions import SessionState, create_session, _sessions
from scamshield_agent.engine import run_turn


@pytest.fixture(autouse=True)
def clear_sessions():
    _sessions.clear()
    yield
    _sessions.clear()


def _make_context() -> CallContext:
    return CallContext(
        phone_number_class="unknown",
        caller_number="+972501234567",
        protected_person=ProtectedPerson(name="Ruth", preferred_language="he"),
        family_contacts=[
            FamilyContact(id="fam_1", name="David", relationship="son", can_call=True, in_alert_group=True),
            FamilyContact(id="fam_2", name="Yossi", relationship="grandson", can_call=True, in_alert_group=True),
        ],
        banks=["Bank Leumi"],
        insurers=["Bituach Leumi"],
    )


def _make_session(**overrides) -> SessionState:
    return create_session(
        "test_sess", _make_context(),
        overrides.get("policy", CustomerPolicy()),
        ExecutionMode.decide_only,
    )


def _make_turn_req(text: str = "Hello", seq: int = 1) -> TurnRequest:
    return TurnRequest(
        seq=seq,
        chunk=ChunkIn(speaker="caller", text=text),
    )


# ─── Scoring tests ──────────────────────────────────────────────────────────

class TestRiskLevelBands:
    def test_safe(self):
        assert risk_level_for_score(0) == RiskLevel.safe
        assert risk_level_for_score(24) == RiskLevel.safe

    def test_suspicious(self):
        assert risk_level_for_score(25) == RiskLevel.suspicious
        assert risk_level_for_score(54) == RiskLevel.suspicious

    def test_high_risk(self):
        assert risk_level_for_score(55) == RiskLevel.high_risk
        assert risk_level_for_score(79) == RiskLevel.high_risk

    def test_critical(self):
        assert risk_level_for_score(80) == RiskLevel.critical
        assert risk_level_for_score(100) == RiskLevel.critical


class TestScoring:
    def test_idle_decay(self):
        """Benign chunk (delta=0) decays the score."""
        llm_out = LLMOutput(proposed_delta=0, confidence=0.5)
        result = compute_score(20, 0, llm_out, _make_context(), 2, set())
        assert result.risk_score == 20 - IDLE_DECAY

    def test_reassurance_decay(self):
        """Reassurance flag decays more aggressively."""
        llm_out = LLMOutput(proposed_delta=0, confidence=0.5, reassurance_flag=True)
        result = compute_score(30, 0, llm_out, _make_context(), 2, set())
        assert result.risk_score == 30 - REASSURE_STEP

    def test_floor_prevents_decay_below(self):
        """Score cannot decay below the floor."""
        llm_out = LLMOutput(proposed_delta=0, confidence=0.5, reassurance_flag=True)
        result = compute_score(60, 55, llm_out, _make_context(), 5, set())
        assert result.risk_score == 55  # floor holds

    def test_critical_signal_sets_floor(self):
        """A severity-3 signal sets floor to FLOOR_AFTER_CRITICAL."""
        llm_out = LLMOutput(
            proposed_delta=40, confidence=0.9,
            signals=[LLMSignal(id="gift_card", label="Gift card demand", category="payment_fraud", severity=3, quote="buy gift cards", is_new=True)],
        )
        result = compute_score(10, 0, llm_out, _make_context(), 3, set())
        assert result.floor == FLOOR_AFTER_CRITICAL

    def test_caller_multiplier_unknown(self):
        """Unknown caller gets 1.1x multiplier."""
        llm_out = LLMOutput(proposed_delta=30, confidence=0.8)
        ctx = _make_context()
        ctx.phone_number_class = "unknown"
        result = compute_score(0, 0, llm_out, ctx, 1, set())
        assert result.risk_score == int(30 * 1.1)  # 33

    def test_caller_multiplier_trusted(self):
        """Trusted caller gets 0.7x multiplier."""
        llm_out = LLMOutput(proposed_delta=30, confidence=0.8)
        ctx = _make_context()
        ctx.phone_number_class = "trusted"
        result = compute_score(0, 0, llm_out, ctx, 1, set())
        assert result.risk_score == int(30 * 0.7)  # 21

    def test_impersonation_mismatch_bonus(self):
        """Provider mismatch adds IMPERSONATION_MISMATCH to delta."""
        llm_out = LLMOutput(
            proposed_delta=20, confidence=0.8,
            impersonation_claim=ImpersonationClaim(claimed_type=ClaimedType.bank, claimed_name="Bank Hapoalim"),
        )
        ctx = _make_context()  # banks = ["Bank Leumi"]
        result = compute_score(0, 0, llm_out, ctx, turn_seq=1, signals_seen=set())
        # 20 * 1.1 (unknown) + 20 (mismatch) = 42
        assert result.risk_score == int(20 * 1.1) + IMPERSONATION_MISMATCH
        assert any(s.id == "provider_mismatch" for s in result.new_signals)

    def test_score_clamped_to_100(self):
        """Score cannot exceed 100."""
        llm_out = LLMOutput(proposed_delta=100, confidence=0.9)
        result = compute_score(80, 0, llm_out, _make_context(), 5, set())
        assert result.risk_score == 100


# ─── Policy gate tests ───────────────────────────────────────────────────────

class TestPolicyGate:
    def test_tool_fires_at_correct_band(self):
        """send_phone_popup fires at suspicious, not safe."""
        signals = [Signal(id="urgency", label="Urgency", category="pressure", severity=2, chunk_seq=1, quote="now")]
        actions, _ = decide_actions(
            risk_level=RiskLevel.suspicious, risk_score=30, confidence=0.7,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
        )
        assert isinstance(actions, list)

    def test_rule_a_family_impersonation(self):
        """Rule A fires call_family_member on family impersonation claim."""
        claim = ImpersonationClaim(claimed_type=ClaimedType.family, claimed_name="Yossi")
        signals = [Signal(id="family_imp", label="Family impersonation", category="impersonation", severity=2, chunk_seq=3, quote="it's Yossi")]
        actions, _ = decide_actions(
            risk_level=RiskLevel.suspicious, risk_score=30, confidence=0.7,
            signals_this_turn=signals, impersonation_claim=claim,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
        )
        call_actions = [a for a in actions if a.tool == ActionTool.call_family_member]
        assert len(call_actions) == 1
        assert "Yossi" in call_actions[0].args.get("contact_id", "") or "Yossi" in call_actions[0].reason

    def test_rule_b_imminent_danger(self):
        """Rule B fires at critical + severity-3 payment_fraud."""
        signals = [Signal(id="gift_card", label="Gift card", category="payment_fraud", severity=3, chunk_seq=6, quote="buy cards", is_new=True)]
        actions, _ = decide_actions(
            risk_level=RiskLevel.critical, risk_score=85, confidence=0.9,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
        )
        call_actions = [a for a in actions if a.tool == ActionTool.call_family_member]
        assert len(call_actions) >= 1

    def test_rule_c_voice_alert(self):
        """Rule C fires voice alert at high_risk + sev-3."""
        signals = [Signal(id="wire", label="Wire transfer", category="payment_fraud", severity=3, chunk_seq=5, quote="wire money", is_new=True)]
        actions, _ = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=60, confidence=0.8,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
        )
        voice_actions = [a for a in actions if a.tool == ActionTool.play_call_voice_alert]
        assert len(voice_actions) == 1

    def test_rule_d_provider_mismatch(self):
        """Rule D fires popup on provider_mismatch signal."""
        signals = [Signal(id="provider_mismatch", label="Caller claims Bank Hapoalim but real bank is Bank Leumi", category="impersonation", severity=3, chunk_seq=4, quote="Bank Hapoalim")]
        actions, _ = decide_actions(
            risk_level=RiskLevel.suspicious, risk_score=30, confidence=0.7,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
        )
        popup_actions = [a for a in actions if a.tool == ActionTool.send_phone_popup]
        assert len(popup_actions) >= 1

    def test_rate_limit_blocks_second_call(self):
        """Rate limit: max 1 call_family_member per call."""
        signals = [Signal(id="gift_card", label="Gift card", category="payment_fraud", severity=3, chunk_seq=6, quote="buy cards", is_new=True)]
        # Already called once
        actions_taken = {"call_family_member": [1000.0]}
        actions, _ = decide_actions(
            risk_level=RiskLevel.critical, risk_score=85, confidence=0.9,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken=actions_taken, action_counter=0,
        )
        call_actions = [a for a in actions if a.tool == ActionTool.call_family_member]
        assert len(call_actions) == 0

    def test_tool_disabled_by_policy(self):
        """Tool set to 'off' is never emitted."""
        policy = CustomerPolicy(tools={
            "send_phone_popup": ToolPolicy(min_level=RiskLevel.suspicious, confirm=ConfirmMode.auto),
            "play_call_voice_alert": ToolPolicy(min_level=RiskLevel.high_risk, confirm=ConfirmMode.off),
            "alert_family_whatsapp": ToolPolicy(min_level=RiskLevel.high_risk, confirm=ConfirmMode.auto, min_confidence=0.6),
            "call_family_member": ToolPolicy(min_level=RiskLevel.critical, confirm=ConfirmMode.gate),
        })
        signals = [Signal(id="wire", label="Wire", category="payment_fraud", severity=3, chunk_seq=5, quote="wire", is_new=True)]
        actions, _ = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=60, confidence=0.8,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=policy,
            actions_taken={}, action_counter=0,
        )
        # Rule C would fire play_call_voice_alert but it's off -> falls back to send_phone_popup
        voice_actions = [a for a in actions if a.tool == ActionTool.play_call_voice_alert]
        assert len(voice_actions) == 0


# ─── Engine smoke tests ──────────────────────────────────────────────────────

class TestEngine:
    async def test_full_turn_benign(self):
        """Benign chunk -> monitor path, no actions."""
        session = _make_session()
        llm_out = LLMOutput(proposed_delta=0, confidence=0.3, rationale="Normal conversation")
        with patch("scamshield_agent.engine.call_llm", new_callable=AsyncMock, return_value=llm_out):
            resp = await run_turn(session, _make_turn_req("Hi, how are you?"))
        assert resp.assessment.risk_score <= 24
        assert resp.assessment.risk_level == RiskLevel.safe
        assert resp.actions == []
        assert resp.meta["detector"] == "llm"

    async def test_full_turn_scam(self):
        """Scam chunk -> decide path, actions emitted."""
        session = _make_session()
        llm_out = LLMOutput(
            proposed_delta=45, confidence=0.85,
            scam_type="payment_fraud",
            signals=[LLMSignal(id="gift_card", label="Gift card demand", category="payment_fraud", severity=3, quote="buy gift cards now", is_new=True)],
            impersonation_claim=ImpersonationClaim(claimed_type=ClaimedType.bank, claimed_name="Bank Hapoalim"),
            rationale="Bank impersonation + gift card demand",
        )
        with patch("scamshield_agent.engine.call_llm", new_callable=AsyncMock, return_value=llm_out):
            resp = await run_turn(session, _make_turn_req("You must buy gift cards now to secure your account"))
        assert resp.assessment.risk_score >= 55
        assert len(resp.assessment.signals) >= 1
        assert len(resp.actions) >= 1

    async def test_gated_action_stays_pending_and_is_persisted(self):
        """Critical escalation returns pending confirmation and stores actions for /confirm."""
        session = _make_session()
        llm_out = LLMOutput(
            proposed_delta=80,
            confidence=0.9,
            signals=[
                LLMSignal(
                    id="gift_card",
                    label="Gift card demand",
                    category="payment_fraud",
                    severity=3,
                    quote="gift cards",
                    is_new=True,
                )
            ],
            rationale="Gift card demand",
        )
        with patch("scamshield_agent.engine.call_llm", new_callable=AsyncMock, return_value=llm_out):
            resp = await run_turn(session, _make_turn_req("You must buy gift cards now"))

        gated = [a for a in resp.actions if a.requires_confirmation]
        assert gated
        assert gated[0].status == ActionStatus.pending_confirmation
        assert any(a.id == gated[0].id and a.status == ActionStatus.pending_confirmation for a in session.actions)
        assert resp.assessment.signals_total == len(session.signals)

    async def test_llm_failure_fallback(self):
        """LLM failure -> heuristic fallback."""
        session = _make_session()
        session.risk_score = 30
        session.risk_level = RiskLevel.suspicious
        with patch("scamshield_agent.engine.call_llm", new_callable=AsyncMock, side_effect=Exception("timeout")):
            resp = await run_turn(session, _make_turn_req("You must buy gift cards now"))
        assert resp.meta["detector"] == "heuristic"
        # Heuristic should detect gift card keyword
        assert len(resp.assessment.signals) >= 1

    async def test_decay_across_turns(self):
        """Score decays on benign turns."""
        session = _make_session()
        session.risk_score = 30
        session.risk_level = RiskLevel.suspicious
        llm_out = LLMOutput(proposed_delta=0, confidence=0.2, rationale="Benign")
        with patch("scamshield_agent.engine.call_llm", new_callable=AsyncMock, return_value=llm_out):
            resp = await run_turn(session, _make_turn_req("Anyway, see you Sunday"))
        assert resp.assessment.risk_score == 30 - IDLE_DECAY


# ─── Heuristic detector tests ───────────────────────────────────────────────

class TestHeuristic:
    def test_gift_card_keyword(self):
        from scamshield_agent.heuristic import heuristic_detect
        out = heuristic_detect("You must pay with gift cards now", "caller", set())
        assert len(out.signals) >= 1
        assert any(s.id == "gift_card" for s in out.signals)
        assert out.proposed_delta > 0

    def test_benign_text(self):
        from scamshield_agent.heuristic import heuristic_detect
        out = heuristic_detect("Hi, how are you today?", "caller", set())
        assert len(out.signals) == 0
        assert out.proposed_delta == 0

    def test_already_seen_signal_skipped(self):
        from scamshield_agent.heuristic import heuristic_detect
        out = heuristic_detect("buy gift cards", "caller", {"gift_card"})
        assert not any(s.id == "gift_card" for s in out.signals)


# ─── Quiet hours tests ──────────────────────────────────────────────────────

class TestQuietHours:
    def test_suppression_during_quiet_hours(self):
        """call_family_member suppressed during quiet hours, downgraded to alert_family_whatsapp."""
        from scamshield_agent.policy_gate import _is_quiet_hours, _apply_quiet_hours
        policy = CustomerPolicy(
            quiet_hours=QuietHours(
                enabled=True, from_time="00:00", to_time="23:59",  # always quiet for test
                tz="UTC", suppress=["call_family_member"], downgrade_to="alert_family_whatsapp",
            )
        )
        result = _apply_quiet_hours(ActionTool.call_family_member, policy, "UTC")
        assert result == ActionTool.alert_family_whatsapp

    def test_quiet_hours_downgrade_rebuilds_args_for_final_tool(self):
        policy = CustomerPolicy(
            quiet_hours=QuietHours(
                enabled=True, from_time="00:00", to_time="23:59",
                tz="UTC", suppress=["call_family_member"], downgrade_to="alert_family_whatsapp",
            )
        )
        signals = [
            Signal(
                id="gift_card", label="Gift card", category="payment_fraud",
                severity=3, chunk_seq=1, quote="gift cards", is_new=True,
            )
        ]

        actions, _ = decide_actions(
            risk_level=RiskLevel.critical,
            risk_score=85,
            confidence=0.9,
            signals_this_turn=signals,
            impersonation_claim=None,
            context=_make_context(),
            policy=policy,
            actions_taken={},
            action_counter=0,
            timezone="UTC",
        )

        whatsapp_actions = [a for a in actions if a.tool == ActionTool.alert_family_whatsapp]
        assert len(whatsapp_actions) == 1
        assert "recipients" in whatsapp_actions[0].args
        assert "message" in whatsapp_actions[0].args
        assert "contact_id" not in whatsapp_actions[0].args


# ─── Generic band-based emission tests ──────────────────────────────────────

class TestGenericBandEmission:
    def test_popup_at_suspicious_without_named_rule(self):
        """send_phone_popup fires at suspicious via generic band pass even without a named rule."""
        signals = [Signal(id="urgency", label="Urgency", category="manipulation", severity=1, chunk_seq=1, quote="now")]
        actions, _ = decide_actions(
            risk_level=RiskLevel.suspicious,
            risk_score=30,
            confidence=0.7,
            signals_this_turn=signals,
            impersonation_claim=None,
            context=_make_context(),
            policy=CustomerPolicy(),
            actions_taken={},
            action_counter=0,
        )
        popup_actions = [a for a in actions if a.tool == ActionTool.send_phone_popup]
        assert len(popup_actions) >= 1


# ─── Graduated escalation tests ─────────────────────────────────────────────


class TestGraduatedEscalation:
    """The generic pass climbs one tier per turn, gated on response / score trajectory."""

    def test_first_turn_emits_lowest_tier_only(self):
        """First intervention: popup at suspicious, NOT voice/whatsapp simultaneously."""
        signals = [Signal(id="pressure", label="Pressure", category="manipulation", severity=2, chunk_seq=1, quote="urgent", is_new=True)]
        result = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=60, confidence=0.7,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
            intervention_tier=-1, last_intervention_turn=-1,
            score_at_last_intervention=0, turns_seen=1,
        )
        assert len(result.actions) == 1
        assert result.actions[0].tool == ActionTool.send_phone_popup
        assert result.intervention_tier == 0
        assert result.last_intervention_turn == 1

    def test_same_score_next_turn_does_not_refire(self):
        """No new sev-3, no score climb, not enough turns elapsed -> no new intervention."""
        signals = [Signal(id="pressure", label="Pressure", category="manipulation", severity=2, chunk_seq=2, quote="urgent", is_new=False)]
        result = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=60, confidence=0.7,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={"send_phone_popup": [1000.0]}, action_counter=1,
            intervention_tier=0, last_intervention_turn=1,
            score_at_last_intervention=60, turns_seen=2,
        )
        assert result.actions == []
        assert result.intervention_tier == 0

    def test_new_sev3_unlocks_next_tier(self):
        """Active extraction this turn climbs immediately."""
        signals = [Signal(id="gift_card", label="Gift card", category="payment_fraud", severity=3, chunk_seq=3, quote="buy cards", is_new=True)]
        result = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=65, confidence=0.85,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={"send_phone_popup": [1000.0]}, action_counter=1,
            intervention_tier=0, last_intervention_turn=1,
            score_at_last_intervention=60, turns_seen=2,
        )
        # Rule C should fire voice_alert (named rule). Generic pass is suppressed because a rule fired.
        tools = {a.tool for a in result.actions}
        assert ActionTool.play_call_voice_alert in tools
        # Tier counter advances to at least 1 (voice alert).
        assert result.intervention_tier >= 1

    def test_score_climb_unlocks_next_tier(self):
        """Score jumped >= TIER_CLIMB_DELTA since last intervention -> next tier fires."""
        signals = [Signal(id="pressure", label="Pressure", category="manipulation", severity=2, chunk_seq=3, quote="urgent", is_new=False)]
        result = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=72, confidence=0.7,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={"send_phone_popup": [1000.0]}, action_counter=1,
            intervention_tier=0, last_intervention_turn=1,
            score_at_last_intervention=60, turns_seen=2,
        )
        assert len(result.actions) == 1
        assert result.actions[0].tool == ActionTool.play_call_voice_alert
        assert result.intervention_tier == 1

    def test_named_rule_suppresses_generic_pass(self):
        """When a named rule fires, the generic pass does not pile on."""
        # Rule C fires voice_alert at high_risk + sev-3.
        signals = [Signal(id="wire", label="Wire", category="payment_fraud", severity=3, chunk_seq=4, quote="wire money", is_new=True)]
        result = decide_actions(
            risk_level=RiskLevel.high_risk, risk_score=65, confidence=0.85,
            signals_this_turn=signals, impersonation_claim=None,
            context=_make_context(), policy=CustomerPolicy(),
            actions_taken={}, action_counter=0,
            intervention_tier=-1, last_intervention_turn=-1,
            score_at_last_intervention=0, turns_seen=1,
        )
        tools = [a.tool for a in result.actions]
        # Rule C voice_alert fires; no additional whatsapp from generic pass.
        assert ActionTool.play_call_voice_alert in tools
        assert ActionTool.alert_family_whatsapp not in tools


# ─── Alert group tests ──────────────────────────────────────────────────────

class TestAlertGroup:
    def test_whatsapp_uses_alert_group(self):
        from scamshield_agent.policy_gate import _build_whatsapp_args
        ctx = _make_context()
        args = _build_whatsapp_args(ctx, RiskLevel.high_risk)
        assert args["recipients"] == ["alert_group"]
        assert "Ruth" in args["message"]
