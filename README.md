# Personal AI Twin – Real-Time AI Phone Representative

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688.svg)](https://fastapi.tiangolo.com)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2%2B-FF6F00.svg)](https://langchain-ai.github.io/langgraph/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7-DC382D.svg)](https://redis.io/)
[![React](https://img.shields.io/badge/React-18-61DAFB.svg)](https://react.dev/)

A personal AI phone representative for **Abhishek**. When someone calls Abhishek's own number and he does not pick up, the assistant answers on his laptop, says that it is an AI assistant, understands the caller, and answers only from his Gmail, his Google Calendar, and his resume and portfolio. It can also take a message.

The calls cost nothing extra: the laptop acts as a Bluetooth headset for the phone, and speech recognition and the voice run on the laptop.

---

## 1. How a Call Works

```
Caller rings Abhishek's own number
        │
        ▼
Phone, linked to the laptop by Bluetooth (Windows Phone Link)
        │
        ▼
phone_assistant (runs on Windows)
 ├── presses Accept, and hangs up at the end
 ├── hears the caller: Silero finds the speech, Parakeet turns it into text
 └── speaks: Piper turns the answer into a voice, VB-CABLE carries it into the call
        │  text, over a WebSocket
        ▼
FastAPI backend + LangGraph agents (Docker)
 ├── Supervisor Agent (what the caller wants, messages, prompt injection filter)
 ├── Profile Agent (projects, skills, experience and education from the resume and portfolio)
 ├── Calendar Agent (free/busy worked out from the calendar)
 ├── Gmail Agent (searches the synced emails)
 ├── Evidence Validation Agent (no evidence, no claim)
 ├── Safety Agent (no codes, passwords or bank details; no changes made)
 └── Response Agent (Gemini, with a built-in answer if Gemini is slow or down)
        │
        ▼
PostgreSQL: resume and portfolio facts, call log, and emails and events synced from Google every 15 minutes and whenever a call comes in
```

---

## 2. Completed Features

### Phase 1: Data Ingestion & Storage
- **Google OAuth 2.0**: Secure read-only authorization flow with 256-bit Fernet encryption of stored tokens.
- **Gmail Ingestion**: MIME parsing, text & HTML extraction, category classification, and incremental history sync.
- **Google Calendar Ingestion**: SyncToken-based incremental updates, timezone normalization to UTC, free/busy querying.
- **PostgreSQL 16 & Redis 7**: Strict relational schemas for users, encrypted tokens, emails, calendar events, and call logs with distributed concurrency locking.
- **Celery Workers & Beat**: Automated background synchronization every 15 minutes, plus one at the first ring of every call.

### Phase 2: LangGraph Multi-Agent Architecture
- **Supervisor Agent**: Classifies caller intent, detects adversarial jailbreaks, and orchestrates specialized retrieval agents.
- **Gmail & Calendar Retrieval Agents**: Extracts personal facts directly from PostgreSQL.
- **Evidence Validation Agent**: Enforces strict grounding against stored records. Abstains on unverified queries (*"I don't have verified information about that. I can take a message for him."*).
- **Safety & Policy Agent**: Filters out credentials, bank details, and OTPs. Prohibits making commitments or modifying events.
- **Response Agent**: Formulates concise, natural, polite spoken answers without impersonating Abhishek.

### Phase 3: Phone Calls, Metrics & Dashboard
- **Phone assistant**: Answers real calls through Windows Phone Link, handles interruptions, takes messages, and hangs up when the caller is done.
- **Metrics**: Call counts and answer times, kept in memory and shown on the dashboard.
- **React + TypeScript Dashboard**:
  - **Overview**: Real-time sync status, email/calendar counts, and voice representative health.
  - **Emails**: Filterable by category (`Assessment`, `Interview`, `Career`, etc.) with keyword search.
  - **Calendar**: Today's and upcoming events with location and timing details.
  - **Call History**: Call logs with duration, turn count, messages from callers, and source references.
  - **Agent Monitor**: Answer times, call counts and how often no evidence was found.
  - **Settings**: Google account connection, sync, and privacy rules.
  - **Interactive Voice Tester**: In-browser simulator to test the agents without a phone call.

---

## 3. Directory Structure

```
multiagent_voice_call/
├── app/                      backend (FastAPI, runs in Docker)
│   ├── main.py               starts the app
│   ├── config.py             settings from .env, logging, token encryption
│   ├── db.py, models.py      database, tables, sync lock
│   ├── schemas.py            API response shapes
│   ├── telemetry.py          call counts and answer times
│   ├── workers.py            Celery: sync every 15 minutes and on calls
│   ├── agent/                LangGraph: graph.py, nodes.py, state.py, tools.py, when.py (dates and times)
│   ├── routes/               API: core.py, data.py, agent.py, voice.py, outgoing.py
│   ├── services/             Google sign-in, Gmail and Calendar sync
│   └── voice/session.py      one phone call: history, interruptions, messages
├── phone_assistant/          answers and places real calls (runs on Windows, not in Docker)
├── profile/                  resume and portfolio facts for callers (profile.json is not in git)
├── frontend/                 React dashboard
├── alembic/                  database migrations
├── scripts/                  sound check for calls, demo link, Google Cloud deploy
├── docs/
└── tests/
```

---

## 4. How to Run the Application

### Answer Real Phone Calls

`phone_assistant` answers calls to your own number through Windows Phone Link and Bluetooth. Speech recognition (Parakeet) and the voice (Piper) run on this PC.

1. Link your phone in Phone Link and set up calls. Install [VB-CABLE](https://vb-audio.com/Cable/) and restart.
2. Install the packages: `python -m pip install -r phone_assistant/requirements.txt`
3. Start the backend with Docker Compose (below), then in a second window run one of these:

```
python -m phone_assistant                   answers when you don't pick up within 12 seconds
python -m phone_assistant --answer always   answers every call right away
python -m phone_assistant --answer ask      answers only when you press A
python -m phone_assistant --answer phone    your phone's auto answer picks up, and the assistant talks
python -m phone_assistant --try             talk to it with the laptop's microphone, without a phone call
python -m phone_assistant --times           shows how fast it has answered so far
python -m phone_assistant --fix-microphone  puts your own microphone back, if it stayed on VB-CABLE
```

While the phone rings, press **A** to hand the call over or **M** to take it yourself. Rejecting a call on the phone ends it, so use **A** instead. The first run downloads about 530 MB of speech models. `python scripts/check_call_audio.py` checks the call sound.

Callers never hear about emails that contain codes, passwords or banking details.

### How Fast It Answers

The time runs from the caller's last word to the first sound of the answer on this PC. The caller hears it a little later, because of Bluetooth and the phone network. Every answer is timed in `logs/answer_times.csv`, and `python -m phone_assistant --times` sums it up, with real calls apart from practice.

The work starts 0.16 seconds into a pause, before it is certain that the caller has finished: the words are written down, the agents are asked, and the first words of the answer are turned into voice. If the caller goes on, that answer is dropped and the whole question is asked again. A question that sounds complete is answered after about 0.55 seconds of silence, other sentences after 0.75, and one that stops at a word such as "on" or "about" after 1 second.

Questions that need Gemini, such as most email questions, take longer.

### How Accurate the Answers Are

`evaluation/` holds questions a caller could ask, each with its right answer written down before the question was ever run. They are about made-up emails, events and resume facts. An answer is right if it holds the expected fact. It is wrong if it holds a private detail, such as a code or a bank balance.

| Questions | Right the first time | Right after fixes |
|---|---|---|
| practice (100) | 86 | 100 |
| final (100) | 94 | 100 |
| final-2 (100) | 89 | 99 |
| final-3 (100) | 89 | 94 |

Only "the first time" says how it does on new questions: 272 of the 300 final ones, or **91%**. The last column is higher because the mistakes had been seen by then. These scores are for typed questions and the built-in answers, without Gemini, speech recognition or a real phone line, and the questions were written by the developer's AI assistant.

`gemini.jsonl` holds 100 more questions that have not been run yet, to get a first score with Gemini:

```bash
docker compose exec backend python -m evaluation.run gemini
```

It prints how many answers Gemini worded. Add `--no-gemini` to test without it.

### Answers from Your Resume and Portfolio

Callers can ask about projects, skills, experience, education and achievements. The facts are in `profile/profile.json`, which stays out of git; `profile/profile.example.json` shows the format. After changing it, run `docker compose restart backend`, which puts the new facts into the database.

- `spoken` is the short answer the assistant says first. `details` are used for "tell me more" and for harder questions, which Gemini words.
- `names` are other ways people say the title. `tech` answers questions such as "does he know Python?".
- Leave out your phone number, email and address, because the assistant may say anything in this file.

### Call Someone from the Dashboard

With `phone_assistant` running, open `http://localhost:3000`, type a full phone number under **Call someone** and confirm. The laptop dials it through Phone Link, from your own number, and the assistant starts talking when they pick up. The conversation shows on the dashboard, with a **Hang up** button.

Windows must open phone links with Phone Link: **Settings > Apps > Default apps**, search for `TEL`, choose Phone Link. If the assistant stays silent after they answer, press **A** in its window. This works only from the dashboard on this PC, never through the public link.

### Backend and Dashboard with Docker Compose

Run the entire stack (PostgreSQL, Redis, FastAPI Backend, Celery Worker, Celery Beat, and React Frontend) with one command:

```bash
docker compose up -d --build
```

- Dashboard: [http://localhost:3000](http://localhost:3000)
- Backend Swagger API Docs: [http://localhost:8000/docs](http://localhost:8000/docs)

The ports are open to this PC only. The Docker database starts empty: connect Google once with **Reconnect Google** at `http://localhost:3000`, on this PC.

### Without Docker (development)

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   cd frontend && npm install && cd ..
   ```

2. **Configure environment**:
   ```bash
   cp .env.example .env
   ```

3. **Run database migrations**:
   ```bash
   alembic upgrade head
   ```

4. **Start the FastAPI backend**:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```

5. **Start the React frontend**:
   ```bash
   cd frontend
   npm run dev
   ```
   Open [http://localhost:3000](http://localhost:3000) to view the dashboard.

### Public demo link (Cloudflare Tunnel)

With Docker Desktop running, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\share_demo.ps1
```

This starts the stack and prints an `https://….trycloudflare.com` link, a user name and a password. Both the link and the password change every time. It checks that the link refuses visitors without the password before showing it. Cloudflare can currently take up to about 20 minutes to publish a new link ([cloudflared #1835](https://github.com/cloudflare/cloudflared/issues/1835)), so start it well before a demo. Close the link with:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\share_demo.ps1 -Stop
```

Anyone with the password sees everything the dashboard shows, including synced email and calendar data. Google sign-in works only from `http://localhost:3000` on this PC, not through the public link.

---

## 5. Running the Tests

```bash
python -m pip install -r requirements.txt numpy websockets
python -m pytest
```

The tests use in-memory SQLite databases and make no calls to Google or Gemini.

---

## 6. More

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/HLD.md](docs/HLD.md) and [docs/PRD.md](docs/PRD.md): design
- [docs/GCP_DEPLOYMENT.md](docs/GCP_DEPLOYMENT.md): running the backend on Google Cloud
