export interface AuthStatus {
  is_connected: boolean;
  owner_name: string;
  owner_email: string;
  provider: string;
  scopes: string[];
  expires_at?: string;
  is_expired: boolean;
  gmail_connected: boolean;
  calendar_connected: boolean;
}

export interface EmailMessage {
  id: number;
  message_id: string;
  thread_id?: string;
  sender_name?: string;
  sender_email: string;
  subject?: string;
  snippet?: string;
  received_at: string;
  category?: string;
  is_read: boolean;
  has_attachments: boolean;
}

export interface CalendarEvent {
  id: number;
  event_id: string;
  summary?: string;
  description?: string;
  location?: string;
  start_time: string;
  end_time: string;
  is_all_day: boolean;
  status: string;
  organizer_email?: string;
}

export interface SourceRef {
  ref?: string;
  type: string;
  id: string;
  title: string;
}

export interface CallLog {
  id: number;
  call_id: string;
  caller_number: string;
  call_start_time: string;
  duration_seconds: number;
  call_status: string;
  turn_count: number;
  agent_execution_summary?: string;
  evidence_sources: SourceRef[];
}

export interface OutgoingState {
  assistant_online: boolean;
  assistant_busy: boolean;
  call: { id: string; number: string; status: 'requested' | 'dialling' | 'ringing' | 'talking' | 'ended'; detail: string; lines: string[] } | null;
}

export interface MetricsSummary {
  total_calls: number;
  failed_calls: number;
  failed_call_rate_pct: number;
  unsupported_response_rate_pct: number;
  latencies: Record<string, { avg_ms: number; p95_ms: number; samples: number }>;
}

export interface SyncStatus {
  is_syncing: boolean;
  services: Record<string, {
    service_name: string;
    sync_status: string;
    items_synced: number;
    last_sync_started_at?: string;
    last_sync_completed_at?: string;
    error_message?: string | null;
  }>;
}

export interface HealthStatus {
  status: string;
  app_name: string;
  environment: string;
  timestamp: string;
  components: { database: string; redis: string };
}

export interface AgentTopology {
  nodes: Array<{ id: string; name: string; role: string }>;
  sources: string[];
}

export interface SimulateTurnResult {
  call_id: string;
  turn_number: number;
  caller_transcript: string;
  response_text: string;
  latency_ms: number;
  evidence_used: SourceRef[];
  audit_trail?: string[];
  is_safe?: boolean;
  interrupted?: boolean;
  interruption_count?: number;
}

const BASE = '/api/v1';

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

const postJson = <T>(path: string, body: unknown) =>
  req<T>(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

// Other websites can't send this header, so they can't make the phone dial.
const LAPTOP = { 'X-Laptop': '1' };

export const api = {
  getHealth: () => req<HealthStatus>(`${BASE}/health`),
  getAuthStatus: async () => (await req<{ data: AuthStatus }>(`${BASE}/auth/google/status`)).data,
  getGoogleAuthUrl: async () => (await req<{ data: { authorization_url: string } }>(`${BASE}/auth/google/url`)).data.authorization_url,
  disconnectGoogle: () => req<void>(`${BASE}/auth/google/disconnect`, { method: 'POST' }),

  getEmails: (page = 1, category = '', search = '', limit = 20) => {
    const p = new URLSearchParams({ page: String(page), limit: String(limit) });
    if (category) p.set('category', category);
    if (search.trim()) p.set('search', search.trim());
    return req<{ items: EmailMessage[]; total: number; page: number; total_pages: number }>(`${BASE}/emails?${p}`);
  },

  getCalendarEvents: (opts?: { page?: number; limit?: number; timeMin?: string; search?: string }) => {
    const p = new URLSearchParams({ page: String(opts?.page ?? 1), limit: String(opts?.limit ?? 50) });
    if (opts?.timeMin) p.set('time_min', opts.timeMin);
    if (opts?.search?.trim()) p.set('search', opts.search.trim());
    return req<{ items: CalendarEvent[]; total: number; page: number; total_pages: number }>(`${BASE}/calendar/events?${p}`);
  },

  getCallHistory: (page = 1) =>
    req<{ items: CallLog[]; total: number; page: number; total_pages: number }>(`${BASE}/calls/history?page=${page}&limit=20`),

  getOutgoingCall: () => req<OutgoingState>(`${BASE}/calls/outgoing`, { headers: LAPTOP }),
  placeCall: (number: string) =>
    req<OutgoingState>(`${BASE}/calls/outgoing`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...LAPTOP },
      body: JSON.stringify({ number }),
    }),
  hangUpOutgoingCall: () => req<OutgoingState>(`${BASE}/calls/outgoing/hang_up`, { method: 'POST', headers: LAPTOP }),

  getMetrics: async () => (await req<{ data: MetricsSummary }>(`${BASE}/metrics/dashboard`)).data,
  getTopology: () => req<AgentTopology>(`${BASE}/agent/topology`),
  getSyncStatus: async () => (await req<{ data: SyncStatus }>(`${BASE}/sync/status`)).data,
  triggerSync: (service = 'all', forceFull = false) =>
    req<{ message: string }>(`${BASE}/sync/${service}?force_full=${forceFull}`, { method: 'POST' }),

  simulateVoiceTurn: async (callerText: string, callId?: string) =>
    (await postJson<{ data: SimulateTurnResult }>('/voice/simulate_turn', { caller_text: callerText, call_id: callId })).data,
  triggerBargeIn: async (callId: string, spokenText?: string) =>
    (await postJson<{ data: { interruption_count: number } }>('/voice/barge_in', { call_id: callId, spoken_text: spokenText })).data,
  endCall: (callId: string) =>
    req<void>(`${BASE}/voice/end_call?call_id=${encodeURIComponent(callId)}`, { method: 'POST' }),
};
