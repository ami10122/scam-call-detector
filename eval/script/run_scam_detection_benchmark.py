"""
ScamShield Agent — Scam Detection Benchmark Runner

Runs all sample transcripts through the agent pipeline and evaluates
detection accuracy with full classification metrics.

Outputs:
- Per-sample pass/fail with alert turn and risk score
- Confusion matrix (TP, FP, TN, FN)
- Precision, Recall, F1-score, Accuracy, Specificity

Ground truth labels (derived from filename prefix):
  SCAM (positive class):  phishing_*, bank_scam*, FN_sample_*, sample_*
  BENIGN (negative class): normal_*, FP_sample_*

Prediction rule (binary collapse of the agent's output):
  - Run each transcript turn-by-turn through the agent.
  - If at any turn the agent activates at least one tool (response.actions non-empty),
    stop the run and predict "scam".
  - If we reach the end of the transcript without any tool activation, predict "benign".

This mirrors the production contract: the agent earns its keep only when it acts.
Internal risk_score / status="alerting" is NOT used as the prediction — those can
trip without any user-visible intervention.

Usage:
    python -m Eval.run_scam_detection_benchmark
    # or
    python Eval/run_scam_detection_benchmark.py
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

# Resolve repo root and eval samples directory.
# Layout: <repo>/eval/script/run_scam_detection_benchmark.py
SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
REPO_ROOT = EVAL_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "agent"))

from scamshield_agent.schemas import (
    ActionStatus,
    CallContext,
    ChunkIn,
    CustomerPolicy,
    ExecutionMode,
    TurnRequest,
    TranscriptEntry,
)
from scamshield_agent.sessions import SessionState, create_session, delete_session
from scamshield_agent.engine import run_turn


# ─── Configuration ───────────────────────────────────────────────────────────

SAMPLES_DIR = EVAL_DIR
# Action statuses that count as "the agent actually decided to act".
# pending_confirmation = gated but the agent chose to fire it.
# denied / failed = the action did not happen.
ACTIVATION_STATUSES = {
    ActionStatus.proposed,
    ActionStatus.pending_confirmation,
    ActionStatus.executed,
    ActionStatus.simulated,
}


# ─── Transcript parsing ──────────────────────────────────────────────────────

@dataclass
class ParsedLine:
    speaker: Literal["caller", "protected", "unknown"]
    text: str


def parse_transcript(filepath: Path) -> list[ParsedLine]:
    """Parse a transcript file into speaker/text pairs."""
    lines = []
    for raw_line in filepath.read_text(encoding="utf-8").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        # Expected format: "speaker: text"
        match = re.match(r"^(caller|callee|system|unknown):\s*(.+)$", raw_line, re.IGNORECASE)
        if match:
            speaker_raw = match.group(1).lower()
            text = match.group(2).strip()
            # Map callee -> protected (the person we're protecting)
            speaker = "protected" if speaker_raw == "callee" else (
                "caller" if speaker_raw == "caller" else "unknown"
            )
            lines.append(ParsedLine(speaker=speaker, text=text))
    return lines


# ─── Ground truth classification ─────────────────────────────────────────────

def classify_file(filename: str) -> Literal["scam", "benign"]:
    """Determine ground truth label from filename prefix."""
    name_lower = filename.lower()
    # Scam samples: phishing_*, bank_scam*, FN_sample_* (false negatives = scams we missed), sample_*
    if any(name_lower.startswith(prefix) for prefix in ("phishing_", "bank_scam", "fn_sample_", "sample_")):
        return "scam"
    # Benign samples: normal_*, FP_sample_* (false positives = normal calls we flagged)
    if any(name_lower.startswith(prefix) for prefix in ("normal_", "fp_sample_")):
        return "benign"
    # Default: treat unknown as scam (conservative)
    print(f"  ⚠️  Unknown category for '{filename}', treating as scam")
    return "scam"


# ─── Evaluation result ───────────────────────────────────────────────────────

@dataclass
class SampleResult:
    filename: str
    ground_truth: Literal["scam", "benign"]
    predicted: Literal["scam", "benign"]
    alert_triggered: bool  # at least one tool was activated
    alert_turn: int | None = None  # 0-indexed turn that fired the first tool
    turns_processed: int = 0       # turns actually run (may stop early on activation)
    total_turns: int = 0           # full transcript length
    final_risk_score: int = 0
    first_tool: str | None = None  # name of the first tool the agent activated
    correct: bool = False
    latency_ms: int = 0


# ─── Run single sample ───────────────────────────────────────────────────────

async def evaluate_sample(filepath: Path) -> SampleResult:
    """Run a single transcript through the agent and determine if it was correctly classified."""
    filename = filepath.name
    ground_truth = classify_file(filename)
    lines = parse_transcript(filepath)

    if not lines:
        return SampleResult(
            filename=filename, ground_truth=ground_truth, predicted="benign",
            alert_triggered=False, turns_processed=0, total_turns=0,
            correct=(ground_truth == "benign"),
        )

    # Create a fresh session for this sample
    session_id = f"eval_{filename.replace('.txt', '')}_{int(time.time())}"
    context = CallContext(phone_number_class="unknown")
    policy = CustomerPolicy()  # default balanced policy
    session = create_session(session_id, context, policy, ExecutionMode.decide_only)

    alert_triggered = False
    alert_turn = None
    first_tool: str | None = None
    total_latency = 0
    turns_processed = 0

    try:
        for seq, line in enumerate(lines):
            # Build transcript context (last 5 turns for context)
            transcript_context = [
                TranscriptEntry(speaker=l.speaker, text=l.text)
                for l in lines[max(0, seq - 5):seq]
            ]

            req = TurnRequest(
                seq=seq,
                chunk=ChunkIn(speaker=line.speaker, text=line.text),
                transcript_context=transcript_context,
            )

            response = await run_turn(session, req)
            total_latency += response.meta.get("latency_ms", 0)
            turns_processed = seq + 1

            # The agent's binary prediction is: did it actually fire a tool?
            # We end the run on the FIRST activation, regardless of ground truth.
            activated = [a for a in response.actions if a.status in ACTIVATION_STATUSES]
            if activated:
                alert_triggered = True
                alert_turn = seq
                first_tool = activated[0].tool.value
                break

        predicted: Literal["scam", "benign"] = "scam" if alert_triggered else "benign"
        correct = (predicted == ground_truth)

        return SampleResult(
            filename=filename,
            ground_truth=ground_truth,
            predicted=predicted,
            alert_triggered=alert_triggered,
            alert_turn=alert_turn,
            turns_processed=turns_processed,
            total_turns=len(lines),
            final_risk_score=session.risk_score,
            first_tool=first_tool,
            correct=correct,
            latency_ms=total_latency,
        )
    finally:
        delete_session(session_id)


# ─── Metrics computation ─────────────────────────────────────────────────────

@dataclass
class Metrics:
    tp: int = 0  # True Positive: scam correctly detected
    fp: int = 0  # False Positive: benign flagged as scam
    tn: int = 0  # True Negative: benign correctly passed
    fn: int = 0  # False Negative: scam missed

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if (self.tp + self.fp) > 0 else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if (self.tp + self.fn) > 0 else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) > 0 else 0.0

    @property
    def accuracy(self) -> float:
        total = self.tp + self.fp + self.tn + self.fn
        return (self.tp + self.tn) / total if total > 0 else 0.0

    @property
    def specificity(self) -> float:
        return self.tn / (self.tn + self.fp) if (self.tn + self.fp) > 0 else 0.0

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.tn + self.fn


def compute_metrics(results: list[SampleResult]) -> Metrics:
    m = Metrics()
    for r in results:
        if r.ground_truth == "scam" and r.predicted == "scam":
            m.tp += 1
        elif r.ground_truth == "benign" and r.predicted == "scam":
            m.fp += 1
        elif r.ground_truth == "benign" and r.predicted == "benign":
            m.tn += 1
        elif r.ground_truth == "scam" and r.predicted == "benign":
            m.fn += 1
    return m


# ─── Pretty printing ─────────────────────────────────────────────────────────

def print_results(results: list[SampleResult], metrics: Metrics) -> None:
    print("\n" + "=" * 80)
    print("  ScamShield Agent — Scam Detection Benchmark Results")
    print("=" * 80)

    # Per-sample results
    print(f"\n{'File':<28} {'Truth':<8} {'Pred':<8} {'Tool@Turn':<32} {'Score':<7} {'Result'}")
    print("-" * 95)

    # Sort: scams first, then benign
    sorted_results = sorted(results, key=lambda r: (r.ground_truth != "scam", r.filename))

    for r in sorted_results:
        if r.alert_turn is not None:
            tool_info = f"{r.first_tool}@{r.alert_turn}/{r.total_turns}"
        else:
            tool_info = f"—/{r.total_turns}"
        status = "✅" if r.correct else "❌"
        print(f"  {r.filename:<26} {r.ground_truth:<8} {r.predicted:<8} {tool_info:<32} {r.final_risk_score:<7} {status}")

    # Confusion matrix
    print(f"\n{'─' * 50}")
    print("  Confusion Matrix")
    print(f"{'─' * 50}")
    print(f"                    Predicted")
    print(f"                    {'Scam':<12} {'Benign':<12}")
    print(f"  Actual Scam       {metrics.tp:<12} {metrics.fn:<12}")
    print(f"  Actual Benign     {metrics.fp:<12} {metrics.tn:<12}")

    # Metrics
    print(f"\n{'─' * 50}")
    print("  Classification Metrics")
    print(f"{'─' * 50}")
    print(f"  Accuracy:    {metrics.accuracy:.3f}  ({metrics.tp + metrics.tn}/{metrics.total})")
    print(f"  Precision:   {metrics.precision:.3f}  (of predicted scams, how many are real)")
    print(f"  Recall:      {metrics.recall:.3f}  (of real scams, how many we caught)")
    print(f"  F1-Score:    {metrics.f1:.3f}")
    print(f"  Specificity: {metrics.specificity:.3f}  (of real benign, how many we let through)")

    # Summary
    print(f"\n{'─' * 50}")
    print(f"  Total samples: {metrics.total}")
    print(f"  Scam samples:  {metrics.tp + metrics.fn} (detected: {metrics.tp}, missed: {metrics.fn})")
    print(f"  Benign samples: {metrics.tn + metrics.fp} (correct: {metrics.tn}, false alarm: {metrics.fp})")
    print(f"  Total latency: {sum(r.latency_ms for r in results)}ms")
    print("=" * 80)

    # List failures
    failures = [r for r in sorted_results if not r.correct]
    if failures:
        print(f"\n  ❌ FAILURES ({len(failures)}):")
        for r in failures:
            if r.ground_truth == "scam":
                print(f"    • {r.filename}: scam NOT detected (final score: {r.final_risk_score})")
            else:
                print(f"    • {r.filename}: false alarm at turn {r.alert_turn} (score: {r.final_risk_score})")
    else:
        print("\n  🎉 All samples classified correctly!")


# ─── Main ────────────────────────────────────────────────────────────────────

async def main():
    print("ScamShield Agent — Scam Detection Benchmark")
    print(f"Samples directory: {SAMPLES_DIR}")
    print()

    # Collect all .txt files
    sample_files = sorted(SAMPLES_DIR.glob("*.txt"))
    if not sample_files:
        print("ERROR: No sample files found!")
        sys.exit(1)

    print(f"Found {len(sample_files)} samples")
    print(f"  Scam (positive class): {sum(1 for f in sample_files if classify_file(f.name) == 'scam')}")
    print(f"  Benign (negative class): {sum(1 for f in sample_files if classify_file(f.name) == 'benign')}")
    print()

    # Run evaluation
    start_time = time.time()
    results: list[SampleResult] = []
    for i, filepath in enumerate(sample_files, 1):
        label = classify_file(filepath.name)
        print(f"  [{i}/{len(sample_files)}] {filepath.name} ({label})...", end=" ", flush=True)
        try:
            result = await evaluate_sample(filepath)
            results.append(result)
            status = "✅" if result.correct else "❌"
            print(
                f"{status} (score={result.final_risk_score}, "
                f"turns={result.turns_processed}/{result.total_turns}, "
                f"tool={result.first_tool or '—'})"
            )
        except Exception as e:
            print(f"💥 ERROR: {e}")
            # Record as incorrect
            results.append(SampleResult(
                filename=filepath.name, ground_truth=label,
                predicted="benign" if label == "scam" else "scam",
                alert_triggered=(label == "benign"), correct=False,
            ))

    elapsed = time.time() - start_time

    # Compute and display metrics
    metrics = compute_metrics(results)
    print_results(results, metrics)
    print(f"\n  Wall-clock time: {elapsed:.1f}s")

    # Exit code: 0 if F1 >= 0.8, else 1
    if metrics.f1 >= 0.8:
        print(f"\n  ✅ PASS (F1={metrics.f1:.3f} >= 0.80)")
        sys.exit(0)
    else:
        print(f"\n  ❌ FAIL (F1={metrics.f1:.3f} < 0.80)")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
