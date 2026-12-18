import React, { useCallback, useEffect, useState } from 'react';
import { ExternalLink, Power, RefreshCw } from 'lucide-react';
import { AgentTopology, api, AuthStatus, CallLog, HealthStatus, MetricsSummary, SyncStatus } from './api';

export const CallHistoryPage: React.FC = () => {
  const [calls, setCalls] = useState<CallLog[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api.getCallHistory().then((r) => setCalls(r.items)).catch(console.error).finally(() => setLoading(false));
  }, []);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Call Log</h1>
          <p className="page-subtitle">Audit ledger of handled calls and the records cited during each conversation</p>
        </div>
      </div>
      <div className="panel" style={{ padding: 0, overflowX: 'auto' }}>
        <table className="ledger">
          <thead>
            <tr>
              <th>Caller &amp; Call ID</th><th>Status</th><th>Duration</th><th>Turns</th><th>Summary &amp; Grounded Sources</th><th>Timestamp</th>
            </tr>
          </thead>
          <tbody>
            {calls.length === 0 ? (
              <tr><td colSpan={6} style={{ textAlign: 'center', padding: 36, color: 'var(--ink-muted)' }}>{loading ? 'Loading call log…' : 'No calls recorded yet.'}</td></tr>
            ) : calls.map((c) => (
              <tr key={c.id}>
                <td>
                  <div className="mono" style={{ fontWeight: 500 }}>{c.caller_number}</div>
                  <div className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{c.call_id}</div>
                </td>
                <td><span className={`tag ${c.call_status === 'completed' ? 'ok' : 'err'}`}>{c.call_status}</span></td>
                <td className="mono">{c.duration_seconds}s</td>
                <td className="mono">{c.turn_count}</td>
                <td>
                  <div style={{ fontSize: 13 }}>{c.agent_execution_summary || '—'}</div>
                  {c.evidence_sources?.length > 0 && (
                    <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginTop: 6 }}>
                      {c.evidence_sources.map((s, i) => <span key={i} className="tag">{s.type}: {s.title}</span>)}
                    </div>
                  )}
                </td>
                <td className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)', whiteSpace: 'nowrap' }}>{new Date(c.call_start_time).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export const AgentMonitorPage: React.FC<{ health: HealthStatus | null }> = ({ health }) => {
  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [topology, setTopology] = useState<AgentTopology | null>(null);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const [m, t] = await Promise.all([api.getMetrics(), api.getTopology()]);
      setMetrics(m);
      setTopology(t);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const latencies = Object.entries(metrics?.latencies || {});

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Agent &amp; Runtime</h1>
          <p className="page-subtitle">Live OpenTelemetry counters and LangGraph pipeline topology for this server process</p>
        </div>
        <button className="btn btn-secondary" onClick={() => void load()} disabled={loading}>
          <RefreshCw size={14} /><span>{loading ? 'Loading…' : 'Refresh'}</span>
        </button>
      </div>

      <div className="overview-grid">
        <section className="panel">
          <div className="panel-header">
            <div className="panel-title">Pipeline execution stages</div>
            <span className="panel-kicker">LangGraph StateGraph</span>
          </div>
          {topology?.nodes?.length ? topology.nodes.map((n, i) => (
            <div key={n.id} className="kv-row" style={{ alignItems: 'flex-start' }}>
              <div style={{ display: 'flex', gap: 12, alignItems: 'baseline' }}>
                <span className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>0{i + 1}</span>
                <div>
                  <div style={{ fontWeight: 600 }}>{n.name}</div>
                  <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>{n.role}</div>
                </div>
              </div>
              <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{n.id}</span>
            </div>
          )) : <div style={{ color: 'var(--ink-muted)', fontSize: 13 }}>{loading ? 'Loading topology…' : 'Topology unavailable.'}</div>}
        </section>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <section className="panel">
            <div className="panel-header"><div className="panel-title">Session counters</div><span className="panel-kicker">In-process telemetry</span></div>
            <div className="kv-row"><span>Completed calls (since boot)</span><span className="mono" style={{ fontWeight: 600 }}>{metrics?.total_calls ?? 0}</span></div>
            <div className="kv-row"><span>Failed call rate</span><span className="mono">{metrics?.failed_call_rate_pct ?? 0}%</span></div>
            <div className="kv-row"><span>Abstention rate (no evidence)</span><span className="mono">{metrics?.unsupported_response_rate_pct ?? 0}%</span></div>
            <div className="kv-row"><span>Database</span><span className={`tag ${health?.components.database === 'connected' ? 'ok' : 'err'}`}>{health?.components.database ?? 'unknown'}</span></div>
            <div className="kv-row"><span>Redis / lock store</span><span className="tag">{health?.components.redis ?? 'unknown'}</span></div>
          </section>

          <section className="panel">
            <div className="panel-header"><div className="panel-title">Observed latencies</div><span className="panel-kicker">avg / p95</span></div>
            {latencies.length === 0 ? (
              <div style={{ color: 'var(--ink-muted)', fontSize: 13 }}>No latency buckets recorded yet.</div>
            ) : latencies.map(([name, st]) => (
              <div key={name} className="kv-row">
                <span className="mono" style={{ fontSize: 12 }}>{name}</span>
                <span className="mono" style={{ fontSize: 12, color: st.samples > 0 ? 'var(--ink-primary)' : 'var(--ink-muted)' }}>
                  {st.samples > 0 ? `${st.avg_ms}ms / ${st.p95_ms}ms (n=${st.samples})` : 'No samples yet'}
                </span>
              </div>
            ))}
          </section>
        </div>
      </div>
    </div>
  );
};

export const SettingsPage: React.FC<{ auth: AuthStatus | null; onRefreshStatus: () => Promise<void> }> = ({ auth, onRefreshStatus }) => {
  const [sync, setSync] = useState<SyncStatus | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'warn' | 'err'; text: string } | null>(null);

  const loadSync = useCallback(async () => {
    try { setSync(await api.getSyncStatus()); } catch (e) { console.error(e); }
  }, []);

  useEffect(() => {
    void loadSync();
    if (new URLSearchParams(window.location.search).get('connected') === 'true') {
      setNotice({ kind: 'ok', text: 'Google account authorized and initial Gmail/Calendar sync queued.' });
    }
  }, [loadSync]);

  const connect = async () => {
    setConnecting(true);
    setNotice(null);
    try {
      window.location.href = await api.getGoogleAuthUrl();
    } catch (err) {
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Failed to generate Google OAuth URL.' });
      setConnecting(false);
    }
  };

  const syncNow = async () => {
    if (!auth?.is_connected || auth?.is_expired) {
      setNotice({ kind: 'warn', text: 'Reconnect Google first before syncing.' });
      return;
    }
    setSyncing(true);
    setNotice({ kind: 'ok', text: 'Sync queued in the background. Checking status…' });
    try {
      await api.triggerSync('all');
      setTimeout(() => { void loadSync(); void onRefreshStatus(); }, 2000);
    } catch (err) {
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Sync failed to start.' });
    } finally {
      setSyncing(false);
    }
  };

  const disconnect = async () => {
    if (!window.confirm('Disconnect your Google account and delete saved OAuth tokens?')) return;
    try {
      await api.disconnectGoogle();
      await onRefreshStatus();
      setNotice({ kind: 'ok', text: 'Google account disconnected and tokens removed.' });
    } catch (err) {
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Disconnect failed.' });
    }
  };

  const needsReconnect = !auth?.is_connected || auth?.is_expired;
  const g = sync?.services?.gmail;
  const c = sync?.services?.calendar;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Connections &amp; Guardrails</h1>
          <p className="page-subtitle">Manage Google OAuth credentials, background sync, and telephony webhook settings</p>
        </div>
      </div>

      {notice && <div className={`notice-bar ${notice.kind}`}><span>{notice.text}</span></div>}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        <section className="panel">
          <div className="panel-header">
            <div>
              <div className="panel-title">Google Account (Gmail &amp; Calendar)</div>
              <div className="panel-kicker">Read-only scopes · Fernet-encrypted tokens</div>
            </div>
            <span className={`tag ${!needsReconnect ? 'ok' : 'warn'}`}>{!auth?.is_connected ? 'Not connected' : auth?.is_expired ? 'Token expired' : 'Connected'}</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16, flexWrap: 'wrap', paddingBottom: 16, borderBottom: '1px solid var(--border-hairline)' }}>
            <div>
              <div style={{ fontWeight: 600 }}>{auth?.owner_email || '—'}</div>
              <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)', marginTop: 2 }}>
                {auth?.expires_at ? `Access token expiry: ${new Date(auth.expires_at).toLocaleString()}` : 'No OAuth token stored'}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="btn btn-primary" onClick={() => void connect()} disabled={connecting}>
                <ExternalLink size={14} /><span>{connecting ? 'Redirecting…' : auth?.is_connected ? 'Reconnect Google' : 'Connect Google'}</span>
              </button>
              <button className="btn btn-secondary" onClick={() => void syncNow()} disabled={syncing}>
                <RefreshCw size={14} /><span>{syncing ? 'Syncing…' : 'Sync Now'}</span>
              </button>
              {auth?.is_connected && <button className="btn btn-danger" onClick={() => void disconnect()}><Power size={14} /><span>Disconnect</span></button>}
            </div>
          </div>
          <div style={{ marginTop: 14 }}>
            <div className="kv-row"><span>Gmail ingestion</span><span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>{g ? `${g.sync_status} · ${g.items_synced} new on last run${g.error_message ? ` (${g.error_message})` : ''}` : 'No sync recorded'}</span></div>
            <div className="kv-row"><span>Calendar ingestion</span><span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>{c ? `${c.sync_status} · ${c.items_synced} events processed${c.error_message ? ` (${c.error_message})` : ''}` : 'No sync recorded'}</span></div>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div><div className="panel-title">Voice &amp; Telephony Endpoints</div><div className="panel-kicker">Twilio TwiML webhooks &amp; LiveKit SIP adapter</div></div>
          </div>
          <div className="kv-row"><span>Twilio incoming call webhook</span><code className="mono" style={{ fontSize: 12 }}>POST /api/v1/voice/twilio/incoming</code></div>
          <div className="kv-row"><span>Twilio speech turn webhook</span><code className="mono" style={{ fontSize: 12 }}>POST /api/v1/voice/twilio/process_speech</code></div>
          <div className="kv-row"><span>Speech-to-Text / Reasoning</span><span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>Deepgram Nova-2 · Gemini 3.5 Flash Lite</span></div>
          <div className="kv-row"><span>Text-to-Speech</span><span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>Cartesia Sonic (WAV stub fallback if API key unset)</span></div>
        </section>

        <section className="panel">
          <div className="panel-header"><div className="panel-title">Privacy &amp; Read-Only Guardrails</div></div>
          <ul style={{ paddingLeft: 18, fontSize: 13, color: 'var(--ink-secondary)', display: 'flex', flexDirection: 'column', gap: 6 }}>
            <li>Always identifies as Abhishek&apos;s AI assistant and never impersonates the owner.</li>
            <li>Never modifies calendar events, sends emails, or agrees to binding commitments.</li>
            <li>Blocks disclosure of OTPs, passwords, bank balances, and API credentials.</li>
            <li>Abstains whenever no verified record supports a caller&apos;s question.</li>
          </ul>
        </section>
      </div>
    </div>
  );
};
