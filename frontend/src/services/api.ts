import {
  AgentTopology,
  AuthStatus,
  CalendarEvent,
  CallLog,
  EmailMessage,
  HealthStatus,
  MetricsSummary,
  SimulateTurnResult,
  SyncStatus,
} from '../types';

const BASE_URL = '/api/v1';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const errBody = await res.json();
      if (errBody?.detail) detail = errBody.detail;
    } catch {
      // ignore parse failure
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  async getHealth(): Promise<HealthStatus> {
    return requestJson<HealthStatus>(`${BASE_URL}/health`);
  },

  async getAuthStatus(): Promise<AuthStatus> {
    const json = await requestJson<{ data: AuthStatus }>(`${BASE_URL}/auth/google/status`);
    return json.data;
  },

  async getGoogleAuthUrl(): Promise<string> {
    const json = await requestJson<{ data: { authorization_url: string } }>(`${BASE_URL}/auth/google/url`);
    return json.data.authorization_url;
  },

  async getEmails(
    page = 1,
    category = '',
    search = '',
    limit = 20
  ): Promise<{ items: EmailMessage[]; total: number; page: number; total_pages: number }> {
    const params = new URLSearchParams({
      page: String(page),
      limit: String(limit),
    });
    if (category) params.set('category', category);
    if (search.trim()) params.set('search', search.trim());
    return requestJson(`${BASE_URL}/emails?${params.toString()}`);
  },

  async getCalendarEvents(options?: {
    page?: number;
    limit?: number;
    timeMin?: string;
    search?: string;
  }): Promise<{ items: CalendarEvent[]; total: number; page: number; total_pages: number }> {
    const params = new URLSearchParams({
      page: String(options?.page ?? 1),
      limit: String(options?.limit ?? 50),
    });
    if (options?.timeMin) params.set('time_min', options.timeMin);
    if (options?.search?.trim()) params.set('search', options.search.trim());
    return requestJson(`${BASE_URL}/calendar/events?${params.toString()}`);
  },

  async getCallHistory(page = 1): Promise<{ items: CallLog[]; total: number; page: number; total_pages: number }> {
    return requestJson(`${BASE_URL}/calls/history?page=${page}&limit=20`);
  },

  async getMetrics(): Promise<MetricsSummary> {
    const json = await requestJson<{ data: MetricsSummary }>(`${BASE_URL}/metrics/dashboard`);
    return json.data;
  },

  async getTopology(): Promise<AgentTopology> {
    return requestJson<AgentTopology>(`${BASE_URL}/agent/topology`);
  },

  async getSyncStatus(): Promise<SyncStatus> {
    const json = await requestJson<{ data: SyncStatus }>(`${BASE_URL}/sync/status`);
    return json.data;
  },

  async triggerSync(service = 'all', forceFull = false): Promise<{ message: string }> {
    const json = await requestJson<{ message: string }>(
      `${BASE_URL}/sync/${service}?force_full=${forceFull}`,
      { method: 'POST' }
    );
    return json;
  },

  async disconnectGoogle(): Promise<void> {
    await requestJson(`${BASE_URL}/auth/google/disconnect`, { method: 'POST' });
  },

  async simulateVoiceTurn(callerText: string, callId?: string): Promise<SimulateTurnResult> {
    const json = await requestJson<{ data: SimulateTurnResult }>(`${BASE_URL}/voice/simulate_turn`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        caller_text: callerText,
        call_id: callId,
      }),
    });
    return json.data;
  },

  async triggerBargeIn(callId: string, spokenText?: string): Promise<{ interruption_count: number }> {
    const json = await requestJson<{ data: { interruption_count: number } }>(`${BASE_URL}/voice/barge_in`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        call_id: callId,
        spoken_text: spokenText,
      }),
    });
    return json.data;
  },

  async endCall(callId: string): Promise<void> {
    await requestJson(`${BASE_URL}/voice/end_call?call_id=${encodeURIComponent(callId)}`, {
      method: 'POST',
    });
  },
};
