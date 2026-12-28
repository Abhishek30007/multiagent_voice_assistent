# Personal AI Twin Architecture & Design

This document details the complete end-to-end architecture, multi-agent reasoning flow, telephone call sequence, and data flow for Abhishek's Personal AI Twin.

---

## 1. End-to-End System Architecture

```mermaid
graph TD
    Caller([Caller]) -->|Phone call| Phone[Owner's phone]
    Phone -->|Bluetooth, Windows Phone Link| Assistant[phone_assistant on the laptop]
    Assistant -->|Caller speech as text, by Parakeet| VoiceSession[Call Session in the backend]
    Browser([Dashboard call simulator]) -->|Text| VoiceSession
    VoiceSession -->|Query + Context| LangGraph[LangGraph Multi-Agent Engine]
    
    subgraph MultiAgentEngine [LangGraph Multi-Agent System]
        Supervisor[Supervisor Agent] -->|Route: Calendar| CalAgent[Calendar Agent]
        Supervisor -->|Route: Gmail| MailAgent[Gmail Retrieval Agent]
        Supervisor -->|Route: Both| CalAgent
        CalAgent --> MailAgent
        CalAgent --> EvVal[Evidence Validation Agent]
        MailAgent --> EvVal
        EvVal --> Safety[Safety & Policy Agent]
        Safety --> ResponseAg[Response Generation Agent]
    end
    
    LangGraph -->|Grounded Response Text| Assistant
    Assistant -->|Piper voice through VB-CABLE| Phone

    subgraph DataStorage [Personal Knowledge Base]
        Postgres[(PostgreSQL 16 DB)]
        Redis[(Redis 7 Cache & Locks)]
        Postgres --> MailAgent
        Postgres --> CalAgent
    end

    subgraph DataIngestion [Background Data Ingestion]
        GmailAPI[Gmail API v1] -->|Incremental Sync| Ingest[Email Ingestion Service]
        GCalAPI[Google Calendar v3] -->|SyncToken| IngestCal[Calendar Ingestion Service]
        Ingest --> Postgres
        IngestCal --> Postgres
    end
```

---

## 2. Voice Call Turn Sequence

```mermaid
sequenceDiagram
    autonumber
    actor Caller
    participant PL as Phone Link
    participant PA as phone_assistant (laptop)
    participant Session as Call Session (backend)
    participant Graph as LangGraph agents
    participant DB as PostgreSQL

    Caller->>PL: Calls the owner's number
    PA->>PL: Presses Accept
    PA->>Session: Opens the WebSocket
    PA-->>Caller: "Hello, I'm Abhishek's AI assistant..."

    Caller->>PA: "Is Abhishek available tomorrow at 4 PM?"
    PA->>PA: Silero finds the speech, Parakeet writes it down
    PA->>Session: Text of the question
    Session->>Graph: Run the agents
    Graph->>DB: Events around tomorrow 4 PM
    DB-->>Graph: 'Online Assessment Scheduled'
    Graph->>Graph: Check the evidence and the safety rules
    Graph-->>Session: Answer with its sources
    Session-->>PA: Text of the answer
    PA-->>Caller: Piper speaks it through VB-CABLE
    Caller->>PA: "Thanks, bye"
    PA->>PL: Presses End
    Session->>DB: Saves the call log and any message
```

---

## 3. Privacy, Permissions & Anti-Hallucination Guarantees

1. **Clear AI Persona Identification**: The agent introduces itself clearly on turn 1: *"Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you?"*
2. **Strict Read-Only Grounding**: The system queries only verified records from Abhishek's connected Gmail and primary Google Calendar.
3. **No Halucination**: If evidence is missing, the agent abstains: *"I don't have verified information about that. I can take a message for him."*
4. **Zero Write Permissions**: The AI representative cannot modify calendar events, cancel appointments, or send emails.
5. **No Credential / Financial Disclosure**: Passwords, OTPs, financial balances, and full credit card details are filtered by the Safety Agent.
6. **No Raw Audio Retention**: Call audio is never saved, and it stays on the laptop. Only text goes to the backend.
