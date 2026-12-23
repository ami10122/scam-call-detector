# ScamMeIfYouCan - Real-Time Scam Call Protection

A guardian agent that listens to a phone call as it happens, spots scam attempts, and protects elderly users: it warns them during the call and alerts a family member when the risk gets high.

Built by a team of four at the HUJI Hackathon 2026. This repository is my personal copy of the project, which I continue to develop on my own. The original hackathon version is kept unchanged on the branch [`hackathon-version`](../../tree/hackathon-version).

## How it works

```
Live call transcript
        │
        ▼
┌──────────────────────────────┐
│  Agent (Python)              │
│  LLM detects scam signals →  │
│  code scores the risk →      │
│  policy gates pick actions   │
└──────────────┬───────────────┘
               │ in-process
               ▼
┌──────────────────────────────┐        WebSocket       ┌────────────────────────────┐
│  FastAPI backend             │ ─────────────────────▶ │  React + TypeScript app    │
│  calls, transcripts, alerts  │                        │  phone-call screen,        │
│  family notifications        │ ◀───────────────────── │  risk bar, interventions,  │
└──────────────────────────────┘          REST          │  agent reasoning           │
                                                        └────────────────────────────┘
```

- **Detection, not decisions, by the LLM.** The language model only detects evidence in each part of the call: urgency, impersonation of a bank or authority, requests for codes or payments, demands for secrecy. Deterministic code turns that evidence into a 0-100 risk score, and policy rules decide which actions to take, such as warning the user, alerting family or interrupting the call. This keeps the system's behaviour predictable and testable.
- **Real-time app.** A web app designed for mobile shows the call as a phone screen, with a live risk bar, the interventions the agent triggered and its reasoning, updated over WebSocket.
- **Audio check (standalone).** `clap/` contains an experiment that uses the CLAP audio-language model to flag AI-generated voices and scam cues straight from an audio file.
- **Benchmark.** `eval/` holds labelled scam and normal call transcripts and a script that runs them through the agent and reports precision, recall, F1 and accuracy.

## Repository structure

| Path | What it is |
|---|---|
| `agent/` | The scam-detection agent: LLM detection, risk scoring, policy gates, tests |
| `backend/` | FastAPI server: call sessions, transcripts, alerts, WebSocket updates |
| `frontend/` | React + TypeScript app (Vite): phone-call view, risk bar, interventions and reasoning windows |
| `clap/` | Standalone audio detector based on CLAP |
| `eval/` | Benchmark transcripts and the benchmark runner |
| `sample_transcripts/` | Example calls for demos, including prompt-injection attempts |
| `API_CONTRACT.md`, `DECISION_LOGIC.md`, `REVIEW.md` | API contract, scoring and decision rules, architecture review |

## Running locally

Requirements: Python 3.11+, Node.js, and an Anthropic API key for the agent.

```bash
# Agent and backend
pip install -e agent
pip install -r backend/requirements.txt
cp agent/.env.example agent/.env      # then put your API key in agent/.env
cd backend && python main.py          # starts on port 8000, or the next free port

# Frontend (in a second terminal)
cd frontend
npm install
npm run dev                           # open http://localhost:5173
```

Agent tests: `cd agent && pytest tests/ -v`

## Team

Built at the HUJI Hackathon 2026 by Aminadav Eliyahu, Maayan Sonnenfeld, Yoel Weiss and Itay Kapon.

My part: co-designing the system architecture, and building the phone-call UI and the call-state handling that drives the triggered actions.
