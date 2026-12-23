#!/usr/bin/env python3
"""Standalone CLAP-based AI-voice / phishing audio detector.

Takes a single audio file, splits it into fixed-length chunks, embeds each chunk
with CLAP (Contrastive Language-Audio Pretraining), and compares it against a set
of curated positive/negative text-prompt pairs. If a chunk's embedding is much
more similar to the *negative* prompt (e.g. "an AI-generated synthetic voice")
than to the *positive* one (e.g. "a natural human voice"), that's a signal of a
synthetic voice / phishing attempt.

This is intentionally standalone: it reads an audio file and writes a text report.
Integration into the backend transcript pipeline is a separate, later step.

Usage:
    python detect_clap.py <audio_file> [-o output.txt] [--chunk-seconds 8]
                          [--model laion/clap-htsat-unfused] [--gap-threshold 0.0]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# CLAP operates on 48 kHz mono audio.
SAMPLE_RATE = 48_000
# Drop a trailing chunk shorter than this (seconds) -- too little signal to embed meaningfully.
MIN_CHUNK_SECONDS = 1.0
DEFAULT_MODEL = "laion/clap-htsat-unfused"


@dataclass
class PromptPair:
    """A detection category with negative (malicious) and positive (benign) phrasings.

    Each side may hold several phrasings; their similarities are averaged for robustness.
    """

    name: str
    negative: list[str]  # phrasings describing the malicious / suspicious case
    positive: list[str]  # phrasings describing the benign / natural case


# Hardcoded prompt pairs, grouped by category. Edit freely -- text embeddings are
# (re)computed on every run, so changes take effect immediately.
PROMPT_PAIRS: list[PromptPair] = [
    PromptPair(
        name="synthetic_voice",
        negative=[
            "an AI-generated synthetic voice",
            "a robotic computer-generated voice",
            "a deepfake cloned voice",
        ],
        positive=[
            "a natural human voice",
            "a real person speaking naturally",
        ],
    ),
    PromptPair(
        name="phishing_scam",
        negative=[
            "a phishing scam phone call asking for personal information",
            "a fraudulent call pretending to be from a bank",
        ],
        positive=[
            "a normal friendly phone conversation",
            "a casual everyday chat between people",
        ],
    ),
    PromptPair(
        name="manipulation_urgency",
        negative=[
            "an urgent threatening demand for money",
            "a high-pressure manipulative sales pitch",
        ],
        positive=[
            "a calm casual conversation",
            "a relaxed friendly discussion",
        ],
    ),
]


@dataclass
class CategoryScore:
    """Per-chunk score for one category."""

    name: str
    pos_sim: float
    neg_sim: float

    @property
    def gap(self) -> float:
        """How much more 'malicious' than 'benign' this chunk looks (>0 == leaning malicious)."""
        return self.neg_sim - self.pos_sim


@dataclass
class ChunkResult:
    index: int
    start_s: float
    end_s: float
    scores: list[CategoryScore] = field(default_factory=list)


def load_audio(path: Path) -> np.ndarray:
    """Load audio as 48 kHz mono float32 waveform."""
    import librosa

    waveform, _ = librosa.load(str(path), sr=SAMPLE_RATE, mono=True)
    return waveform.astype(np.float32)


def chunk_audio(waveform: np.ndarray, chunk_seconds: float) -> list[tuple[float, float, np.ndarray]]:
    """Split waveform into non-overlapping windows.

    Returns a list of (start_s, end_s, samples). A trailing chunk shorter than
    MIN_CHUNK_SECONDS is dropped (unless it is the only chunk).
    """
    chunk_len = int(round(chunk_seconds * SAMPLE_RATE))
    if chunk_len <= 0:
        raise ValueError("chunk_seconds must be positive")

    chunks: list[tuple[float, float, np.ndarray]] = []
    total = len(waveform)
    for start in range(0, total, chunk_len):
        end = min(start + chunk_len, total)
        samples = waveform[start:end]
        duration = len(samples) / SAMPLE_RATE
        is_only_chunk = start == 0 and end == total
        if duration < MIN_CHUNK_SECONDS and not is_only_chunk:
            continue
        chunks.append((start / SAMPLE_RATE, end / SAMPLE_RATE, samples))
    return chunks


def l2_normalize(matrix: np.ndarray) -> np.ndarray:
    """L2-normalize rows; guards against divide-by-zero."""
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    norms = np.clip(norms, a_min=1e-12, a_max=None)
    return matrix / norms


class ClapScorer:
    """Wraps the CLAP model; embeds text prompts once and scores audio chunks against them."""

    def __init__(self, model_name: str) -> None:
        import torch
        from transformers import ClapModel, ClapProcessor

        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = ClapModel.from_pretrained(model_name).to(self.device)
        self.model.eval()
        self.processor = ClapProcessor.from_pretrained(model_name)

        # Flatten all prompt phrasings into one list, remembering each one's (category, side).
        self._prompt_texts: list[str] = []
        self._prompt_index: dict[tuple[str, str], list[int]] = {}
        for pair in PROMPT_PAIRS:
            for side, phrasings in (("neg", pair.negative), ("pos", pair.positive)):
                idxs = []
                for text in phrasings:
                    idxs.append(len(self._prompt_texts))
                    self._prompt_texts.append(text)
                self._prompt_index[(pair.name, side)] = idxs

        self._text_features = self._embed_texts(self._prompt_texts)

    @staticmethod
    def _features_tensor(output):
        """Extract the projected-feature tensor from get_*_features output.

        transformers >= 5 returns a BaseModelOutputWithPooling (features in
        `.pooler_output`); older versions returned the tensor directly.
        """
        return getattr(output, "pooler_output", output)

    def _embed_texts(self, texts: list[str]) -> np.ndarray:
        inputs = self.processor(text=texts, return_tensors="pt", padding=True).to(self.device)
        with self.torch.no_grad():
            feats = self._features_tensor(self.model.get_text_features(**inputs))
        return l2_normalize(feats.cpu().numpy())

    def _embed_audio(self, samples: np.ndarray) -> np.ndarray:
        # transformers >= 5 expects `audio=`; older versions used `audios=`.
        try:
            inputs = self.processor(
                audio=samples, sampling_rate=SAMPLE_RATE, return_tensors="pt"
            )
        except (TypeError, ValueError):
            inputs = self.processor(
                audios=samples, sampling_rate=SAMPLE_RATE, return_tensors="pt"
            )
        inputs = inputs.to(self.device)
        with self.torch.no_grad():
            feats = self._features_tensor(self.model.get_audio_features(**inputs))
        return l2_normalize(feats.cpu().numpy())[0]

    def score_chunk(self, samples: np.ndarray) -> list[CategoryScore]:
        audio_feat = self._embed_audio(samples)
        # Cosine similarity == dot product of L2-normalized vectors.
        sims = self._text_features @ audio_feat  # shape: (num_prompts,)
        scores: list[CategoryScore] = []
        for pair in PROMPT_PAIRS:
            neg_idxs = self._prompt_index[(pair.name, "neg")]
            pos_idxs = self._prompt_index[(pair.name, "pos")]
            neg_sim = float(np.mean(sims[neg_idxs]))
            pos_sim = float(np.mean(sims[pos_idxs]))
            scores.append(CategoryScore(name=pair.name, pos_sim=pos_sim, neg_sim=neg_sim))
        return scores


def build_report(
    audio_path: Path,
    duration_s: float,
    model_name: str,
    gap_threshold: float,
    chunk_seconds: float,
    results: list[ChunkResult],
) -> str:
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("CLAP AI-VOICE / PHISHING DETECTION REPORT")
    lines.append("=" * 72)
    lines.append(f"File:            {audio_path}")
    lines.append(f"Duration:        {duration_s:.2f} s")
    lines.append(f"Sample rate:     {SAMPLE_RATE} Hz (mono)")
    lines.append(f"Model:           {model_name}")
    lines.append(f"Chunk length:    {chunk_seconds:g} s")
    lines.append(f"Chunks analyzed: {len(results)}")
    lines.append(f"Gap threshold:   {gap_threshold:+.3f}  (gap = neg_sim - pos_sim; flagged if gap > threshold)")
    lines.append("")

    category_names = [p.name for p in PROMPT_PAIRS]
    flagged_counts = {name: 0 for name in category_names}
    max_gap = {name: float("-inf") for name in category_names}

    lines.append("-" * 72)
    lines.append("PER-CHUNK SCORES")
    lines.append("-" * 72)
    for chunk in results:
        lines.append(f"[chunk {chunk.index:>3}]  {chunk.start_s:7.2f}s -> {chunk.end_s:7.2f}s")
        for score in chunk.scores:
            flagged = score.gap > gap_threshold
            if flagged:
                flagged_counts[score.name] += 1
            max_gap[score.name] = max(max_gap[score.name], score.gap)
            marker = "FLAG" if flagged else " ok "
            lines.append(
                f"    [{marker}] {score.name:<22} "
                f"pos={score.pos_sim:+.4f}  neg={score.neg_sim:+.4f}  gap={score.gap:+.4f}"
            )
        lines.append("")

    lines.append("-" * 72)
    lines.append("SUMMARY")
    lines.append("-" * 72)
    total = len(results)
    overall_flag_fraction = 0.0
    for name in category_names:
        count = flagged_counts[name]
        frac = count / total if total else 0.0
        overall_flag_fraction = max(overall_flag_fraction, frac)
        gap = max_gap[name] if max_gap[name] != float("-inf") else 0.0
        lines.append(
            f"  {name:<22} flagged {count:>3}/{total} chunks ({frac:5.1%})  max_gap={gap:+.4f}"
        )
    lines.append("")

    # Overall verdict: based on the category with the largest fraction of flagged chunks.
    if overall_flag_fraction >= 0.5:
        verdict = "LIKELY SYNTHETIC / PHISHING"
    elif overall_flag_fraction >= 0.2:
        verdict = "SUSPICIOUS -- some chunks lean malicious"
    else:
        verdict = "LOOKS NATURAL"
    lines.append(f"  OVERALL VERDICT: {verdict}")
    lines.append(f"  (max flagged-chunk fraction across categories: {overall_flag_fraction:.1%})")
    lines.append("=" * 72)
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detect AI-generated voices / phishing cues in an audio file using CLAP."
    )
    parser.add_argument("audio_file", type=Path, help="Path to the input audio file (.wav, .mp3, ...)")
    parser.add_argument(
        "-o", "--output", type=Path, default=None,
        help="Output text report path (default: <audio>.clap.txt next to the input)",
    )
    parser.add_argument(
        "--chunk-seconds", type=float, default=8.0,
        help="Chunk length in seconds (default: 8)",
    )
    parser.add_argument(
        "--model", default=DEFAULT_MODEL,
        help=f"HuggingFace CLAP model id (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--gap-threshold", type=float, default=0.0,
        help="Flag a chunk when (neg_sim - pos_sim) exceeds this value (default: 0.0)",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    if not args.audio_file.exists():
        print(f"error: audio file not found: {args.audio_file}", file=sys.stderr)
        return 1

    output_path = args.output or args.audio_file.with_suffix(args.audio_file.suffix + ".clap.txt")

    print(f"Loading audio: {args.audio_file}", file=sys.stderr)
    waveform = load_audio(args.audio_file)
    duration_s = len(waveform) / SAMPLE_RATE
    if len(waveform) == 0:
        print("error: audio file is empty", file=sys.stderr)
        return 1

    chunks = chunk_audio(waveform, args.chunk_seconds)
    print(f"Split into {len(chunks)} chunk(s) of up to {args.chunk_seconds:g}s.", file=sys.stderr)

    print(f"Loading CLAP model: {args.model} (first run downloads weights)...", file=sys.stderr)
    scorer = ClapScorer(args.model)
    print(f"Using device: {scorer.device}", file=sys.stderr)

    results: list[ChunkResult] = []
    for i, (start_s, end_s, samples) in enumerate(chunks):
        print(f"  scoring chunk {i + 1}/{len(chunks)} ({start_s:.1f}s-{end_s:.1f}s)...", file=sys.stderr)
        scores = scorer.score_chunk(samples)
        results.append(ChunkResult(index=i, start_s=start_s, end_s=end_s, scores=scores))

    report = build_report(
        audio_path=args.audio_file,
        duration_s=duration_s,
        model_name=args.model,
        gap_threshold=args.gap_threshold,
        chunk_seconds=args.chunk_seconds,
        results=results,
    )
    output_path.write_text(report, encoding="utf-8")
    print(f"\nReport written to: {output_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
