import React, { useCallback, useEffect, useState } from 'react';
import { ExternalLink, Power, RefreshCw } from 'lucide-react';
import { api } from '../services/api';
import { AuthStatus, SyncStatus } from '../types';

interface SettingsPageProps {
  auth: AuthStatus | null;
  onRefreshStatus: () => Promise<void>;
}

export const SettingsPage: React.FC<SettingsPageProps> = ({ auth, onRefreshStatus }) => {
  const [syncStatus, setSyncStatus] = useState<SyncStatus | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'warn' | 'err'; text: string } | null>(null);

  const loadSyncStatus = useCallback(async () => {
    try {
      const s = await api.getSyncStatus();
      setSyncStatus(s);
    } catch (err) {
      console.error(err);
    }
  }, []);

  useEffect(() => {
    void loadSyncStatus();
    const params = new URLSearchParams(window.location.search);
    if (params.get('connected') === 'true') {
      setNotice({
        kind: 'ok',
        text: 'Google account authorized and initial Gmail/Calendar sync queued.',
      });
    }
  }, [loadSyncStatus]);

  const handleConnectGoogle = async () => {
    setConnecting(true);
    setNotice(null);
    try {
      const url = await api.getGoogleAuthUrl();
      window.location.href = url;
    } catch (err) {
      setNotice({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to generate Google OAuth URL.',
      });
      setConnecting(false);
    }
  };

  const handleSyncNow = async () => {
    if (!auth?.is_connected || auth?.is_expired) {
      setNotice({
        kind: 'warn',
        text: 'Google OAuth token is expired or missing. Reconnect Google first before syncing.',
      });
      return;
    }

    setSyncing(true);
    setNotice({ kind: 'ok', text: 'Sync queued in the background. Checking status…' });
    try {
      await api.triggerSync('all');
      setTimeout(() => {
        void loadSyncStatus();
        void onRefreshStatus();
      }, 2000);
    } catch (err) {
      setNotice({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Sync failed to start.',
      });
    } finally {
      setSyncing(false);
    }
  };

  const handleDisconnect = async () => {
    if (!window.confirm('Disconnect your Google account and delete saved OAuth tokens?')) return;
    try {
      await api.disconnectGoogle();
      await onRefreshStatus();
      setNotice({ kind: 'ok', text: 'Google account disconnected and tokens removed.' });
    } catch (err) {
      setNotice({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Disconnect failed.',
      });
    }
  };

  const needsReconnect = !auth?.is_connected || auth?.is_expired;
  const gmailSvc = syncStatus?.services?.gmail;
  const calSvc = syncStatus?.services?.calendar;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Connections &amp; Guardrails</h1>
          <p className="page-subtitle">
            Manage Google OAuth credentials, background sync, and telephony webhook settings
          </p>
        </div>
      </div>

      {notice && (
        <div className={`notice-bar ${notice.kind}`}>
          <span>{notice.text}</span>
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        {/* Google OAuth */}
        <section className="panel">
          <div className="panel-header">
            <div>
              <div className="panel-title">Google Account (Gmail &amp; Calendar)</div>
              <div className="panel-kicker">Read-only scopes · Fernet-encrypted tokens</div>
            </div>
            <span className={`tag ${!needsReconnect ? 'ok' : 'warn'}`}>
              {!auth?.is_connected
                ? 'Not connected'
                : auth?.is_expired
                ? 'Token expired'
                : 'Connected'}
            </span>
          </div>

          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 16,
              flexWrap: 'wrap',
              paddingBottom: 16,
              borderBottom: '1px solid var(--border-hairline)',
            }}
          >
            <div>
              <div style={{ fontWeight: 600 }}>{auth?.owner_email || '—'}</div>
              <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)', marginTop: 2 }}>
                {auth?.expires_at
                  ? `Access token expiry: ${new Date(auth.expires_at).toLocaleString()}`
                  : 'No OAuth token stored'}
              </div>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                className="btn btn-primary"
                onClick={() => void handleConnectGoogle()}
                disabled={connecting}
              >
                <ExternalLink size={14} />
                <span>
                  {connecting
                    ? 'Redirecting…'
                    : auth?.is_connected
                    ? 'Reconnect Google'
                    : 'Connect Google'}
                </span>
              </button>

              <button
                className="btn btn-secondary"
                onClick={() => void handleSyncNow()}
                disabled={syncing}
              >
                <RefreshCw size={14} />
                <span>{syncing ? 'Syncing…' : 'Sync Now'}</span>
              </button>

              {auth?.is_connected && (
                <button className="btn btn-danger" onClick={() => void handleDisconnect()}>
                  <Power size={14} />
                  <span>Disconnect</span>
                </button>
              )}
            </div>
          </div>

          <div style={{ marginTop: 14 }}>
            <div className="kv-row">
              <span>Gmail ingestion</span>
              <span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                {gmailSvc
                  ? `${gmailSvc.sync_status} · ${gmailSvc.items_synced} new on last run${gmailSvc.error_message ? ` (${gmailSvc.error_message})` : ''}`
                  : 'No sync recorded'}
              </span>
            </div>
            <div className="kv-row">
              <span>Calendar ingestion</span>
              <span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                {calSvc
                  ? `${calSvc.sync_status} · ${calSvc.items_synced} events processed${calSvc.error_message ? ` (${calSvc.error_message})` : ''}`
                  : 'No sync recorded'}
              </span>
            </div>
          </div>
        </section>

        {/* Telephony & Voice Stack */}
        <section className="panel">
          <div className="panel-header">
            <div>
              <div className="panel-title">Voice &amp; Telephony Endpoints</div>
              <div className="panel-kicker">Twilio TwiML webhooks &amp; LiveKit SIP adapter</div>
            </div>
          </div>

          <div>
            <div className="kv-row">
              <span>Twilio incoming call webhook</span>
              <code className="mono" style={{ fontSize: 12 }}>
                POST /api/v1/voice/twilio/incoming
              </code>
            </div>
            <div className="kv-row">
              <span>Twilio speech turn webhook</span>
              <code className="mono" style={{ fontSize: 12 }}>
                POST /api/v1/voice/twilio/process_speech
              </code>
            </div>
            <div className="kv-row">
              <span>Speech-to-Text / Reasoning</span>
              <span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                Deepgram Nova-2 · Gemini 3.5 Flash Lite
              </span>
            </div>
            <div className="kv-row">
              <span>Text-to-Speech</span>
              <span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                Cartesia Sonic (WAV stub fallback if API key unset)
              </span>
            </div>
          </div>
        </section>

        {/* Privacy Policy */}
        <section className="panel">
          <div className="panel-header">
            <div className="panel-title">Privacy &amp; Read-Only Guardrails</div>
          </div>
          <ul
            style={{
              paddingLeft: 18,
              fontSize: 13,
              color: 'var(--ink-secondary)',
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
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
