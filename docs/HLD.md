# High-Level Design (HLD) — Personal AI Twin

This document defines the High-Level Design for **Abhishek's Personal AI Twin**, a real-time, voice-capable AI telephone representative grounded strictly in the owner's synced **Gmail** and **Google Calendar** records.

> Related docs: [PRD.md](./PRD.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [GCP_DEPLOYMENT.md](./GCP_DEPLOYMENT.md) · [README.md](../README.md)

---

## 1. System Goals & Non-Functional Requirements

| Goal | Mechanism |
| :--- | :--- |
| **Strict Grounding (Zero Hallucination)** | Every personal claim is verified against stored `email_messages` / `calendar_events` by `evidence_validation_node`; unsupported queries trigger polite abstention. |
| **Read-Only Privacy & Safety** | Read-only Google OAuth scopes (`gmail.readonly`, `calendar.readonly`), Fernet-encrypted tokens at rest, and regex/policy filtering in `supervisor_node` and `safety_agent_node`. |
| **Low-Latency Voice & Barge-In** | Per-call `CallSession` manages cancellable `asyncio.Task` turns, and a WebSocket (`/api/v1/voice/ws/{call_id}`) carries text both ways. Speech is handled on the laptop by `phone_assistant`. |
| **Graceful Degradation** | Automatic fallbacks for Redis (in-memory `_memory_locks`), PostgreSQL (local SQLite `personal_ai_twin.db`), and Gemini LLM (deterministic DB-template Case 5). |
| **No Raw Audio/Transcript Retention** | Call audio stays in the laptop's memory and `chat_history` in the backend's, only during the call; `call_logs` keeps a summary, any message from the caller, and cited source IDs. |

---

## 2. High-Level System Architecture

```mermaid
flowchart TB
    subgraph Clients["Callers & Web Client"]
        Caller["Caller on the phone"]
        Dashboard["React 18 + Vite Dashboard (localhost:3000)"]
    end

    subgraph Edge["FastAPI API & Real-Time Transport (Port 8000)"]
        REST["REST Endpoints (/api/v1/*)"]
        WS["Voice WebSocket (/api/v1/voice/ws/{call_id})"]
    end

    subgraph Laptop["phone_assistant (Windows)"]
        PL["Phone Link + Bluetooth\n(Accept / End)"]
        STT["Silero + Parakeet\n(speech to text)"]
        TTS["Piper + VB-CABLE\n(text to speech)"]
    end

    subgraph VoiceCore["Voice Session & Barge-In Layer"]
        SessionMgr["_active_sessions: Dict[call_id, CallSession]"]
    end

    subgraph AgentEngine["LangGraph Multi-Agent Pipeline (personal_ai_graph)"]
        Sup["01 Supervisor Agent\n(Intent + Injection Filter)"]
        Cal["02 Calendar Agent\n(Time Window & Free/Busy)"]
        Gmail["03 Gmail Agent\n(Category & Keyword Search)"]
        EvVal["04 Evidence Validator\n(Anti-Hallucination Gate)"]
        Safety["05 Safety & Policy Agent\n(PII / Write-Action Guard)"]
        Resp["06 Response Agent\n(Gemini 3.5 Flash + Case 5 Fallback)"]
    end

    subgraph Storage["Persistence & Coordination"]
        DB[("PostgreSQL 16 (Docker)\nor SQLite (Local)")]
        Redis[("Redis 7\nLock + Celery Broker\n(In-Memory Fallback)")]
    end

    subgraph Ingestion["Background Data Ingestion"]
        CeleryBeat["Celery Beat (Every 15m)"]
        CeleryWorker["Celery Worker"]
        SyncMgr["SyncManager + DistributedSyncLock"]
        EmailIng["EmailIngestionService (history_id / 30d)"]
        CalIng["CalendarIngestionService (sync_token / 410)"]
        GoogleAPI["Google Gmail v1 & Calendar v3"]
    end

    Caller <-->|Phone call| PL
    PL --> STT
    STT -->|Text| WS
    Dashboard <-->|HTTP /api/v1| REST
    Dashboard <-->|WS + Barge-In| WS

    WS --> SessionMgr

    SessionMgr --> Sup
    Sup -->|message| Resp
    Sup -->|calendar| Cal
    Sup -->|gmail| Gmail
    Sup -->|both| Cal
    Cal -->|both| Gmail
    Sup -->|direct| EvVal
    Sup -->|safety_block| Safety
    Cal --> EvVal
    Gmail --> EvVal
    EvVal --> Safety
    Safety --> Resp
    Resp --> SessionMgr
    WS -->|Answer text| TTS
    TTS --> PL

    Cal --> DB
    Gmail --> DB
    SessionMgr -->|End Call Summary| DB
    REST --> DB

    CeleryBeat -->|Queue Task| Redis
    Redis --> CeleryWorker
    CeleryWorker --> SyncMgr
    REST -->|POST /sync/all| SyncMgr
    REST -->|POST /sync/incoming_call| CeleryWorker
    SyncMgr <-->|SET NX EX 600| Redis
    SyncMgr --> EmailIng
    SyncMgr --> CalIng
    EmailIng <--> GoogleAPI
    CalIng <--> GoogleAPI
    EmailIng --> DB
    CalIng --> DB
```

---

## 3. Core Subsystems

### 3.1 Data Ingestion & Synchronization Engine
- **OAuth 2.0 (`app/services/google_oauth.py`):** Authorizes read-only Google scopes and encrypts `access_token` and `refresh_token` using Fernet (`TOKEN_ENCRYPTION_KEY`) before persisting to `oauth_tokens`. Automatically refreshes expired access tokens when a valid refresh token is present.
- **Incremental Sync & Self-Healing Fallbacks:**
  - **Gmail (`EmailIngestionService`):** Uses `sync_states.history_id` for incremental delta sync. If `history_id` is absent or invalidated by Gmail, it falls back to a 30-day windowed fetch (`after:YYYY/MM/DD`, capped at 50 recent messages per initial batch) and commits every 5 records.
  - **Calendar (`CalendarIngestionService`):** Uses `sync_states.sync_token`. If Google returns `410 Gone` (expired token), it clears the token and executes a full `-30` to `+90` day window sync, storing the new `nextSyncToken`.
- **Concurrency & Service Isolation (`SyncManager` + `DistributedSyncLock`):**
  - Acquires Redis mutex `lock:sync:user:{user_id}` via atomic `SET key val NX EX 600` (10-minute safety TTL; released immediately in `__aexit__`). Falls back to `_memory_locks` if Redis is unavailable.
  - Wraps Gmail and Calendar syncs in independent `try/except` blocks so a failure in one service never blocks the other.
- **Scheduling:** Celery Beat (`app/workers.py`) triggers `task_scheduled_sync_all` every `AUTO_SYNC_INTERVAL_MINUTES` (default `15`), while `POST /api/v1/sync/all` (dashboard **Sync Now**) triggers immediate background ingestion. When the phone rings, `phone_assistant` calls `POST /api/v1/sync/incoming_call`, which queues an incremental sync in the Celery worker without delaying the call.

### 3.2 LangGraph Multi-Agent Pipeline
`personal_ai_graph` (`app/agent/graph.py`) processes a shared `AgentState` (`app/agent/state.py`) in Python RAM per turn:
1. **`supervisor_node`:** Checks `INJECTION_PATTERNS` for jailbreak attempts (`safety_block`), classifies intent (`calendar`, `gmail`, `both`, `direct` greeting, `small_talk`, or `message` when the caller wants something passed on).
2. **`calendar_agent_node`:** Parses temporal phrases (`today`, `tomorrow`, `yesterday`, clock times like `4 PM`, or a 90-day forward window) and queries `calendar_events`. Works out free or busy itself for a given time. For schedule questions, falls back to the full time window if keyword filtering returns 0 rows.
3. **`gmail_agent_node`:** Maps category hints (`Assessment`, `Interview`, `Career`) and search keywords to query `email_messages`.
4. **`evidence_validation_node`:** Formats matched records into `evidence_summary` and `sources_used`. Marks `evidence_valid = False` if no matching records exist (exempting basic greetings).
5. **`safety_agent_node`:** Enforces `RESTRICTED_QUERY_PATTERNS` (blocks passwords, OTPs, bank/salary queries, write actions like cancelling meetings/sending emails, and legal commitments) and `INDIRECT_INJECTION_PATTERNS` inside retrieved email bodies.
6. **`response_agent_node`:**
   - **Case 1–3:** Safety refusals, greeting delivery, or grounded abstention when `evidence_valid` is `False`.
   - **Case 4 (Gemini LLM):** Calls `gemini-3.5-flash-lite` (fallback `gemini-3.5-flash`, `gemini-flash-latest`) with the current time in `OWNER_TIMEZONE`, recent `chat_history` (up to 8 turns, honoring `[interrupted]` tags), and `evidence_summary` with a wait of at most 3s for free/busy questions and 6s for others.
   - **Case 5 (Deterministic Fallback):** Formats a grounded 1-sentence template directly from `retrieved_evidence` if Gemini is unavailable or times out, keeping the live call uninterrupted.

### 3.3 Real-Time Voice, WebSockets & Barge-In Architecture
- **Session Lifecycle (`CallSession` in `app/voice/session.py`):**
  - Active sessions live in RAM inside `_active_sessions: Dict[str, CallSession]` keyed by `call_id`.
  - `chat_history` is bounded to `MAX_CHAT_HISTORY_MESSAGES = 40` entries to prevent unbounded memory growth on long calls.
- **Barge-In / Interruption Handling:**
  - Each turn runs inside a tracked `asyncio.Task` (`_active_turn_task`) guarded by `_active_turn_id`.
  - When a caller interrupts—via `WS /api/v1/voice/ws/{call_id}` (`{"type": "barge_in", "spoken_text": "..."}`), `POST /api/v1/voice/barge_in`, or sending a new utterance mid-turn—`handle_barge_in()` cancels `_active_turn_task`, increments `interruption_count`, and marks the partial/last assistant turn with `[interrupted]` so prior context is preserved without repeating the cut-off reply.
- **Real calls (`phone_assistant/`, runs on Windows):**
  - `phone_link.py` finds the incoming call in Phone Link and presses Accept and End. `windows_audio.py` makes VB-CABLE the call's microphone while the assistant runs, then puts the owner's own microphone back.
  - `audio.py` and `speech.py` hear the caller from the laptop's speaker output, find speech with Silero, write it down with Parakeet, and speak with Piper.
  - `conversation.py` sends text over the WebSocket, stops speaking when the caller interrupts, asks if they are still there after a silence, and says goodbye.

### 3.4 Frontend Dashboard (`frontend/`)
- React 18 + TypeScript + Vite SPA proxying `/api` (HTTP + WebSocket `ws: true`) to `http://127.0.0.1:8000`.
- Views: **Desk Overview** (`OverviewPage`), **Calendar** (`CalendarPage`), **Inbox Archive** (`EmailsPage`), **Call Log** (`CallHistoryPage`), **Agent & Runtime** (`AgentMonitorPage`), **Connections** (`SettingsPage`), and the **Voice Call Simulator** (`VoiceModal`) supporting WebSocket streaming, browser `speechSynthesis` playback, optional `SpeechRecognition` mic input, and live **Interrupt** barge-in.

---

## 4. Data Model & Storage Strategy

```mermaid
erDiagram
    users ||--o{ oauth_tokens : owns
    users ||--o{ email_messages : owns
    users ||--o{ calendar_events : owns
    users ||--o{ sync_states : tracks
    users ||--o{ call_logs : logs

    users {
        int id PK
        string email UK
        string name
        bool is_active
        bool is_owner
    }
    oauth_tokens {
        int id PK
        int user_id FK
        string provider
        text encrypted_access_token
        text encrypted_refresh_token
        text scopes
        datetime expires_at
    }
    email_messages {
        int id PK
        int user_id FK
        string message_id
        string sender_email
        text subject
        text snippet
        text body_text
        datetime received_at
        string category
    }
    calendar_events {
        int id PK
        int user_id FK
        string event_id
        string summary
        datetime start_time
        datetime end_time
        string status
    }
    sync_states {
        int id PK
        int user_id FK
        string service_name
        string sync_token
        string history_id
        string sync_status
        int items_synced
    }
    call_logs {
        int id PK
        int user_id FK
        string call_id UK
        string caller_number
        datetime call_start_time
        int duration_seconds
        string call_status
        int turn_count
        text agent_execution_summary
        text evidence_source_references
    }
```

### RAM vs. Persistent Database Placement
- **In-Process Python RAM (Transient):** `_active_sessions` (`CallSession` objects & bounded `chat_history`), LangGraph `AgentState` during a turn, `@lru_cache` config (`get_settings()`), `metrics_collector` counters/latencies, and `_memory_locks` (when Redis is offline).
- **Redis 7:** Distributed sync mutex (`lock:sync:user:{id}`) and Celery task queue/results.
- **PostgreSQL 16 / SQLite:** Durable user profile, Fernet-encrypted OAuth credentials, synced emails/calendar snapshots, `sync_states` checkpoints (`history_id`, `sync_token`), and post-call metadata in `call_logs`.

---

## 5. API Surface Overview

| Endpoint | Protocol | Purpose |
| :--- | :--- | :--- |
| `/api/v1/health` | `GET` | Database & Redis readiness check |
| `/api/v1/auth/google/url`, `/auth/google/callback` | `GET` | Google OAuth 2.0 flow & token persistence |
| `/api/v1/auth/google/status`, `/disconnect` | `GET` / `POST` | Connection/expiry status and token revocation |
| `/api/v1/sync/all`, `/gmail`, `/calendar`, `/incoming_call`, `/status` | `POST` / `GET` | On-demand sync triggers and sync health |
| `/api/v1/emails`, `/emails/stats/summary` | `GET` | Paginated, searchable email archive & stats |
| `/api/v1/calendar/events`, `/availability` | `GET` | Event agenda and UTC conflict checking |
| `/api/v1/agent/query`, `/topology` | `POST` / `GET` | Direct LangGraph query execution & node metadata |
| `/api/v1/voice/ws/{call_id}` | `WebSocket` | Full-duplex voice session with real-time barge-in |
| `/api/v1/voice/simulate_turn`, `/barge_in`, `/end_call` | `POST` | HTTP turn simulator, manual barge-in, call wrap-up |
| `/api/v1/calls/outgoing`, `/hang_up`, `/next`, `/{id}/update` | `GET` / `POST` | Calls placed from the dashboard. `phone_assistant` polls `/next` and dials. Refused on the public link. |
| `/api/v1/calls/history`, `/api/v1/metrics/dashboard` | `GET` | Call audit ledger and runtime metrics summary |

---

## 6. Deployment & Resilience Matrix

| Failure Scenario | System Behavior |
| :--- | :--- |
| **PostgreSQL unavailable locally** | Defaults to `sqlite+aiosqlite:///./personal_ai_twin.db` for single-node runs. |
| **Redis unreachable** | `DistributedSyncLock` falls back to `_memory_locks` with the same 600s TTL. |
| **Google OAuth token expired/revoked** | Live sync logs failure; dashboard surfaces a **Reconnect Google** banner; calls keep answering from the latest DB snapshot. |
| **Calendar `410 Gone` / stale Gmail `history_id`** | Automatically falls back to windowed sync (`-30..+90d` Calendar, `30d` Gmail). |
| **Gemini API error or slow reply** | `response_agent_node` Case 5 returns a deterministic DB-grounded spoken reply so the call stays alive. |
| **Worker crashes while holding sync lock** | Redis `EX 600` auto-expires the lock after 10 minutes to prevent deadlock. |
