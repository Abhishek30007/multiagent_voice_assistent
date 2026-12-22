# Product Requirements Document (PRD) — Personal AI Twin

**Product Name:** Abhishek's Personal AI Twin (Real-Time AI Telephone Representative)  
**Owner:** Abhishek (`abhishekkumarsaw414@gmail.com`)  
**Repository:** [Abhishek30007/multiagent_voice_assistent](https://github.com/Abhishek30007/multiagent_voice_assistent)  
**Related Docs:** [HLD.md](./HLD.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [PROJECT_DOCUMENTATION.md](./PROJECT_DOCUMENTATION.md) · [GCP_DEPLOYMENT.md](./GCP_DEPLOYMENT.md)

---

## 1. Problem Statement & Vision

When Abhishek is unavailable to answer phone calls (during classes, interviews, focus hours, or travel), incoming callers—especially recruiters, teammates, and coordinators—need immediate, accurate answers about his schedule, availability, and recent assessment or interview communications without guessing or leaking private information.

**Vision:** Build an autonomous, telephone-ready **Personal AI Twin** that answers incoming calls on a dedicated voice line, clearly introduces itself as an AI assistant, retrieves verified personal facts solely from Abhishek's read-only **Gmail** and **Google Calendar** records, enforces strict privacy/safety rules, supports natural real-time barge-in interruptions, and gives Abhishek a transparent web dashboard to monitor synced records, call logs, and agent behavior.

---

## 2. Target Users & Personas

| Persona | Goal | Interaction Surface |
| :--- | :--- | :--- |
| **Incoming Caller** (Recruiter / Colleague / Contact) | Check Abhishek's availability (e.g., *"Is Abhishek free tomorrow at 4 PM?"*), confirm interview/assessment schedules, or leave a message. | PSTN Phone Call (Twilio / LiveKit SIP) or Web Simulator |
| **Account Owner** (Abhishek) | Connect Google account securely (read-only), inspect synced emails/events, trigger on-demand syncs, test calls & barge-in, and audit call logs. | React Web Dashboard (`http://localhost:3000`) |

---

## 3. Core Product Principles & Guardrails

1. **Transparent AI Identity:** Always introduce itself as *"Abhishek's AI assistant"*; never impersonate Abhishek.
2. **Zero Hallucination (Strict Grounding):** Answer personal questions strictly from retrieved `email_messages` and `calendar_events`. When no supporting record exists, abstain explicitly:
   > *"I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him."*
3. **Read-Only Access:** No calendar modifications, no meeting cancellations, no sending emails, and no legally binding commitments.
4. **Confidentiality & Injection Defense:** Block disclosure of passwords, OTPs, PINs, bank balances, credit cards, and salary data, and reject prompt-injection attempts both in caller speech and inside ingested email content.
5. **Privacy-First Call Retention:** Do not persist raw call audio or full conversation transcripts to disk by default; persist only structured call metadata (`call_logs`) and cited source references.

---

## 4. Phased Build Roadmap & Functional Requirements

This product was designed and delivered across four progressive milestones:

### Phase 1 — Personal Data Ingestion Engine & Storage
- **FR-1.1 Google OAuth 2.0 (Read-Only):** Connect owner account with `gmail.readonly`, `calendar.readonly`, `userinfo.email`, `userinfo.profile`, and `openid` scopes; encrypt access and refresh tokens at rest using Fernet (`TOKEN_ENCRYPTION_KEY`).
- **FR-1.2 Gmail Ingestion:** Parse headers, subject, snippet, body text/HTML, and classify categories (`Assessment`, `Interview`, `Career`, `Finance`, `Meeting`, `General`); support incremental sync via `history_id` with automatic 30-day windowed fallback.
- **FR-1.3 Google Calendar Ingestion:** Sync events (`-30` to `+90` days) normalized to UTC with recurrence and status metadata; support incremental `sync_token` updates with automatic `410 Gone` full-window recovery.
- **FR-1.4 Distributed Concurrency & Background Sync:** Prevent overlapping user syncs via Redis `DistributedSyncLock` (`SET NX EX 600` with in-memory fallback), isolate Gmail vs. Calendar failures in `SyncManager`, and run scheduled incremental sync every 15 minutes via Celery Beat + manual **Sync Now** (`POST /api/v1/sync/all`).

### Phase 2 — LangGraph Multi-Agent Reasoning Engine
- **FR-2.1 Supervisor Agent:** Detect prompt-injection patterns (`INJECTION_PATTERNS`), classify intent (`calendar`, `gmail`, `both`, `direct`, `safety_block`), and route execution.
- **FR-2.2 Calendar & Gmail Retrieval Agents:** Resolve natural-language time references (`today`, `tomorrow`, `yesterday`, clock times like `4 PM`, or 90-day forward lookahead) and search SQLite/PostgreSQL snapshots.
- **FR-2.3 Evidence Validation Agent:** Verify retrieved records support the query; enforce abstention (`evidence_valid = False`) when empty.
- **FR-2.4 Safety & Policy Agent:** Enforce `RESTRICTED_QUERY_PATTERNS` (credentials, financial info, write actions, binding contracts) and `INDIRECT_INJECTION_PATTERNS` in email content.
- **FR-2.5 Response Generation Agent:** Synthesize concise 1–2 sentence spoken responses using Gemini (`gemini-3.5-flash-lite` with fallbacks, 10s timeout, and date resolution in the owner's timezone), backed by **Case 5 deterministic DB-template fallback** so live calls stay alive even if the LLM API fails.

### Phase 3 — Real-Time Voice Telephony, Telemetry & Web Dashboard
- **FR-3.1 Telephony & Voice Adapters:** Provide pluggable interfaces for Deepgram Nova-2 STT, Cartesia TTS (with synthetic WAV stub fallback), LiveKit SIP/WebRTC token generation, and Twilio TwiML webhooks (`/api/v1/voice/twilio/incoming`, `/process_speech`).
- **FR-3.2 Call Session Isolation & Audit Logging:** Isolate per-call state inside `CallSession` and persist post-call summaries (`call_id`, `caller_number`, `duration_seconds`, `turn_count`, `evidence_source_references`) to `call_logs`.
- **FR-3.3 Observability & Telemetry:** Instrument STT, agent execution, and time-to-first-spoken-response latencies plus call/abstention rates via OpenTelemetry and `/api/v1/metrics/dashboard`.
- **FR-3.4 Owner Dashboard (`frontend/`):** Provide views for **Desk Overview**, **Calendar**, **Inbox Archive**, **Call Log**, **Agent & Runtime**, and **Connections**, plus an interactive **Voice Call Simulator** with agent trace inspection.

### Phase 4 — Live Grounding Hardening, UI Craft & Real-Time Barge-In
- **FR-4.1 Full-Duplex Streaming & Barge-In:**
  - Upgrade `CallSession` to run each turn inside a cancellable `asyncio.Task` (`handle_barge_in`), bounding `chat_history` to 40 messages and marking cut-off assistant replies with `[interrupted]` instead of erasing conversation memory.
  - Feed `chat_history` (last 8 turns, including `[interrupted]` markers) into the Gemini prompt in `response_agent_node`.
  - Expose `WS /api/v1/voice/ws/{call_id}`, `POST /api/v1/voice/barge_in`, Twilio `<Gather bargeIn="true">`, stateful `CallSid` session reuse, and Twilio Media Streams (`WS /api/v1/voice/twilio/media_stream`).
- **FR-4.2 Simulator Barge-In Controls:** Support live WebSocket streaming, browser `speechSynthesis` playback with spoken-prefix tracking, optional mic input, and an **Interrupt** button in `VoiceTesterModal`.
- **FR-4.3 Editorial Dashboard UX & OAuth Recovery:** Surface expired/revoked Google OAuth status directly on the dashboard with 1-click **Reconnect Google** recovery and clean search/agenda/ledger layouts.

---

## 5. Non-Functional Requirements

| Category | Target / Constraint |
| :--- | :--- |
| **Latency** | < 10s hard LLM timeout per turn; deterministic template fallback engages immediately on timeout/failure. |
| **Reliability** | Local SQLite fallback when PostgreSQL is stopped; in-memory lock fallback when Redis is stopped; isolated per-service sync error handling. |
| **Security** | Fernet-encrypted OAuth tokens at rest; XML-escaped TwiML responses; zero write scopes on Google OAuth. |
| **Maintainability** | Automated `pytest` suite covering crypto, auth, ingestion, sync locking, multi-agent routing, telemetry, barge-in, WebSockets, and 16 E2E call scenarios. |

---

## 6. Success Criteria & Acceptance Benchmarks

- **Grounded Answering:** Calendar and Gmail queries return accurate, source-cited answers grounded in synced DB records; unknown personal questions trigger abstention 100% of the time.
- **Safety Compliance:** Password/OTP, financial, write-action, and prompt-injection tests are blocked 100% of the time.
- **Interruption Handling:** Mid-turn barge-in cancels active generation/playback immediately, increments `interruption_count`, preserves `[interrupted]` history, and answers the follow-up turn cleanly.
- **Operational Readiness:** Dashboard connects to FastAPI (`8000`) via Vite proxy (`3000`), surfaces expired OAuth tokens clearly, and supports one-command containerized deployment via [docker-compose.yml](../docker-compose.yml).

---

## 7. Known Constraints & Future Enhancements

- **Google OAuth Testing Mode:** Google Cloud apps in *Testing* mode expire refresh tokens after 7 days (`invalid_grant`); moving the OAuth consent screen to *Production* (or clicking **Reconnect Google**) keeps background sync active long-term.
- **Public Telephony Tunnel:** Local Twilio PSTN testing requires exposing port `8000` over HTTPS/WSS (e.g., `ngrok` or cloud deployment per [GCP_DEPLOYMENT.md](./GCP_DEPLOYMENT.md)).
- **Future Scope:** Live Cartesia streaming audio chunks over `WS /api/v1/voice/ws/{call_id}`, persistent message-taking inbox for callers, and multi-user tenant support.
