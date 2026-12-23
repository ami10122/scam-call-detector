# ScamShield Agent

Real-time scam detection agent for protecting elderly people during phone calls.

**Architecture:** LLM detects evidence → deterministic code scores → policy gates decide actions.

## Setup

```bash
cd agent
pip install -e ".[dev]"
cp .env.example .env
# Edit .env with your Anthropic API key
```

## Run

```bash
uvicorn scamshield_agent.service:app --port 8088
```

## Test

```bash
pytest tests/ -v
```

## Architecture

```
chunk → [LLM: Detect] → [Code: Score] → [Code: Gate] → [Code: Decide] → actions
         signals+δ        risk_score      eligible?       which tools
```

The LLM only detects (signals, delta, impersonation claims). It never decides actions.
Deterministic code handles scoring (decay, floor, multipliers) and action selection (policy gates, named rules, rate limits).

Built as a LangGraph graph: `analyze → route → monitor|decide → execute|approval_gate`

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/v1/healthz` | Health check |
| POST | `/v1/sessions` | Open session with CallContext + CustomerPolicy |
| POST | `/v1/sessions/{id}/turns` | Process a transcript chunk |
| POST | `/v1/sessions/{id}/actions/{id}/confirm` | Confirm/deny a gated action |
| POST | `/v1/sessions/{id}/close` | Close session, get summary |

## Key Concepts

- **CustomerPolicy** — per-customer config: sensitivity (cautious/balanced/aggressive), per-tool min_level + confirm mode, rate limits, quiet hours
- **Named Rules** — A: family impersonation verification, B: imminent danger escalation, C: voice alert during extraction, D: provider mismatch popup
- **Floor ratchet** — once a critical signal appears, score can never decay below 55
- **Caller multipliers** — flagged ×1.4, unknown ×1.1, contact ×0.9, trusted ×0.7
- **Impersonation cross-check** — code compares claimed identity against known providers

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | — | Required |
| `CLAUDE_MODEL` | `claude-haiku-4-5-20251001` | Model to use |
| `PORT` | `8088` | Server port |
