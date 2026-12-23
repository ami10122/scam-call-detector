# CLAP AI-voice / phishing audio detector (standalone)

A self-contained script that detects **synthetic / AI-generated voices** and **phishing cues**
in an audio file using [CLAP](https://github.com/LAION-AI/CLAP) (Contrastive Language-Audio
Pretraining).

## How it works

1. Loads the audio at 48 kHz mono and splits it into fixed-length chunks (8 s by default).
2. Embeds each chunk with `laion/clap-htsat-unfused` (HuggingFace `transformers`).
3. Compares each chunk against curated **positive/negative prompt pairs** (cosine similarity):
   - `synthetic_voice` — "an AI-generated synthetic voice" vs "a natural human voice"
   - `phishing_scam` — "a phishing scam phone call ..." vs "a normal friendly phone conversation"
   - `manipulation_urgency` — "an urgent threatening demand for money" vs "a calm casual conversation"
4. For each category it computes `gap = neg_sim - pos_sim`. A chunk is **flagged** when the gap
   exceeds `--gap-threshold` (i.e. it looks more malicious than benign).
5. Writes a human-readable text report (per-chunk scores + summary + overall verdict).

The prompt pairs are hardcoded in `detect_clap.py` (`PROMPT_PAIRS`) — edit them freely; text
embeddings are recomputed on every run.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r clap/requirements.txt
```

The first run downloads the CLAP model weights from HuggingFace.

## Run

```bash
python clap/detect_clap.py path/to/audio.wav
# -> writes path/to/audio.wav.clap.txt
```

Options:

```
python clap/detect_clap.py <audio_file> \
    [-o output.txt] \
    [--chunk-seconds 8] \
    [--model laion/clap-htsat-unfused] \
    [--gap-threshold 0.0]
```

## Notes

- Runs on CPU by default; uses CUDA automatically if available.
- This is a standalone tool. Wiring its output into the backend transcript / agent pipeline
  is a separate, later step.
