# ScamMeIfYouCan — Guardian Agent

Real-time phishing-call protection for elderly users.

## Architecture

```
┌─────────────────────────────────────────┐
│  Listening Agent (external)             │
│  – transcribes the live phone call      │
│  – streams text to the backend          │
└───────────────┬─────────────────────────┘
                │  POST /calls/{id}/message
                ▼
┌─────────────────────────────────────────┐
│  FastAPI Backend  (Python)              │
│  – risk_engine.py  → score 0-100        │
│  – broadcasts via WebSocket             │
│  – fires family alerts at thresholds   │
└──────┬──────────────────────┬───────────┘
       │ WebSocket            │ REST
       ▼                      ▼
┌──────────────┐   ┌─────────────────────┐
│ Call Monitor │   │  Family Dashboard   │
│ (React)      │   │  (React)            │
│              │   │                     │
│ • Chat view  │   │ • Alert feed        │
│ • Risk bar   │   │ • Caller history    │
│ • Triggers   │   │ • Member notifs     │
└──────────────┘   └─────────────────────┘
```

## Quick start

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Starts on port 8000 if free, otherwise falls back to the next available port (8001, 8002, …). The chosen port is written to `.backend-port` at the repo root, which the Vite dev server reads to set its proxy target.

Interactive docs: http://localhost:8000/docs (or whatever port the backend printed on startup)

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173

## API reference

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/calls/start` | Start monitoring a new call |
| `POST` | `/calls/{id}/message` | Push transcript line, get risk + agent response |
| `POST` | `/calls/{id}/end` | End a call |
| `GET`  | `/calls/{id}` | Current call state |
| `GET`  | `/calls/{id}/messages` | Full transcript |
| `GET`  | `/calls/{id}/risk` | Latest risk assessment |
| `GET`  | `/alerts` | All family alerts (filter by `?call_id=`) |
| `POST` | `/alerts/{id}/ack` | Acknowledge an alert |
| `GET`  | `/caller/{phone}` | Caller profile & history |
| `WS`   | `/ws/{call_id}` | Real-time updates |

## Risk engine

`risk_engine.py` scores each caller utterance with weighted regex patterns:

| Trigger category | Score delta |
|-----------------|------------|
| Urgency language | +12 |
| Authority impersonation | +10 |
| Threat language | +14 |
| Credential request | +25 |
| Payment request | +20 |
| Secrecy instruction | +18 |
| Fear tactic | +10 |
| Prize scam | +15 |
| Known scam number | +15 |

- **< 30** → LOW — monitoring only  
- **30–59** → MODERATE — increase monitoring  
- **60–79** → HIGH — warn the elder  
- **≥ 80** → CRITICAL — alert family + agent interrupts the call  

Swap `analyze()` in `risk_engine.py` with an LLM call for production-grade scoring.
