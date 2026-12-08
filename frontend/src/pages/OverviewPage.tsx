import React, { useCallback, useEffect, useState } from 'react';
import { ArrowRight, ExternalLink, RefreshCw } from 'lucide-react';
import { api } from '../services/api';
import { AuthStatus, CalendarEvent, CallLog, SyncStatus } from '../types';

interface OverviewPageProps {
  auth: AuthStatus | null;
  onNavigate: (tab: string) => void;
  onOpenVoiceTester: () => void;
  onRefreshStatus: () => Promise<void>;
}

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 17) return 'Good afternoon';
  return 'Good evening';
}

function formatShortDate(iso?: string | null): string {
  if (!iso) return 'Never';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  auth,
  onNavigate,
  onOpenVoiceTester,
  onRefreshStatus,
}) => {
  const [sync, setSync] = useState<SyncStatus | null>(null);
  const [emailCount, setEmailCount] = useState<number>(0);
  const [eventCount, setEventCount] = useState<number>(0);
  const [upcomingEvents, setUpcomingEvents] = useState<CalendarEvent[]>([]);
  const [recentCalls, setRecentCalls] = useState<CallLog[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [connecting, setConnecting] = useState<boolean>(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const nowIso = new Date().toISOString();
      const [syncData, emails, allEvents, upcoming, calls] = await Promise.all([
        api.getSyncStatus(),
        api.getEmails(1, '', '', 1),
        api.getCalendarEvents({ limit: 1 }),
        api.getCalendarEvents({ limit: 5, timeMin: nowIso }),
        api.getCallHistory(1),
      ]);
      setSync(syncData);
      setEmailCount(emails.total);
      setEventCount(allEvents.total);
      setUpcomingEvents(upcoming.items);
      setRecentCalls(calls.items.slice(0, 4));
      await onRefreshStatus();
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  }, [onRefreshStatus]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleConnectGoogle = async () => {
    setConnecting(true);
    try {
      const url = await api.getGoogleAuthUrl();
      window.location.href = url;
    } catch (err) {
      console.error(err);
      setConnecting(false);
    }
  };

  const needsGoogleAuth = !auth?.is_connected || auth?.is_expired;
  const gmailSync = sync?.services?.gmail;
  const calendarSync = sync?.services?.calendar;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            {getGreeting()}, {auth?.owner_name || 'Abhishek'}.
          </h1>
          <p className="page-subtitle">
            Your telephone assistant answers callers using verified records from Gmail and Google Calendar.
          </p>
        </div>

        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary" onClick={() => void loadData()} disabled={loading}>
            <RefreshCw size={14} />
            <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
          </button>
          <button className="btn btn-primary" onClick={onOpenVoiceTester}>
            <span>Simulate Call</span>
            <ArrowRight size={14} />
          </button>
        </div>
      </div>

      {auth && needsGoogleAuth && (
        <div className="notice-bar warn">
          <div>
            <strong>
              {!auth.is_connected
                ? 'Google account is not connected.'
                : 'Google OAuth token has expired or been revoked.'}
            </strong>{' '}
            <span>
              Cached records ({emailCount} emails, {eventCount} events) still work, but new emails and meetings will not sync until you re-authorize.
            </span>
          </div>
          <button
            className="btn btn-primary"
            onClick={() => void handleConnectGoogle()}
            disabled={connecting}
          >
            <ExternalLink size={14} />
            <span>{connecting ? 'Redirecting…' : 'Reconnect Google'}</span>
          </button>
        </div>
      )}

      <div className="overview-grid">
        {/* Left Column: Upcoming Schedule + Recent Calls */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <section className="panel">
            <div className="panel-header">
              <div>
                <div className="panel-title">Upcoming on your calendar</div>
                <div className="panel-kicker">Used to answer availability questions</div>
              </div>
              <button className="btn btn-ghost" onClick={() => onNavigate('calendar')}>
                <span>All {eventCount} events</span>
                <ArrowRight size={13} />
              </button>
            </div>

            {upcomingEvents.length === 0 ? (
              <div style={{ padding: '18px 0', color: 'var(--ink-muted)', fontSize: 13 }}>
                {loading ? 'Loading schedule…' : 'No upcoming events found in the local cache.'}
              </div>
            ) : (
              <div>
                {upcomingEvents.map((evt) => {
                  const start = new Date(evt.start_time);
                  const end = new Date(evt.end_time);
                  return (
                    <div key={evt.id} className="kv-row" style={{ alignItems: 'flex-start' }}>
                      <div style={{ minWidth: 126 }}>
                        <div className="mono" style={{ fontSize: 12, fontWeight: 500, color: 'var(--ink-primary)' }}>
                          {start.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })}
                        </div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                          {start.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} –{' '}
                          {end.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                        </div>
                      </div>
                      <div style={{ flex: 1 }}>
                        <div style={{ fontWeight: 500, color: 'var(--ink-primary)' }}>
                          {evt.summary || '(Untitled event)'}
                        </div>
                        {evt.location && (
                          <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 2 }}>
                            {evt.location}
                          </div>
                        )}
                      </div>
                      <span className={`tag ${evt.status === 'confirmed' ? 'ok' : 'warn'}`}>
                        {evt.status}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="panel">
            <div className="panel-header">
              <div>
                <div className="panel-title">Recent handled calls</div>
                <div className="panel-kicker">Transcripts and evidence citations</div>
              </div>
              <button className="btn btn-ghost" onClick={() => onNavigate('calls')}>
                <span>Call log</span>
                <ArrowRight size={13} />
              </button>
            </div>

            {recentCalls.length === 0 ? (
              <div style={{ padding: '16px 0', color: 'var(--ink-muted)', fontSize: 13 }}>
                No calls logged yet. Use <strong>Simulate Call</strong> to test how the assistant responds to a caller.
              </div>
            ) : (
              <div>
                {recentCalls.map((call) => (
                  <div key={call.id} className="kv-row" style={{ alignItems: 'flex-start' }}>
                    <div>
                      <div className="mono" style={{ fontSize: 12.5, fontWeight: 500 }}>
                        {call.caller_number}
                      </div>
                      <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)', marginTop: 2 }}>
                        {call.agent_execution_summary || 'Handled call'}
                      </div>
                    </div>
                    <div style={{ textAlign: 'right', flexShrink: 0 }}>
                      <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                        {formatShortDate(call.call_start_time)}
                      </div>
                      <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-secondary)' }}>
                        {call.turn_count} turns · {call.duration_seconds}s
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>

        {/* Right Rail: Grounded Knowledge Base & Policy */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <section className="panel">
            <div className="panel-header">
              <div className="panel-title">Grounded knowledge store</div>
              <button className="btn btn-ghost" onClick={() => onNavigate('settings')}>
                <span>Manage</span>
              </button>
            </div>

            <div>
              <div className="kv-row">
                <div>
                  <div style={{ fontWeight: 500 }}>Gmail messages</div>
                  <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                    Last sync: {formatShortDate(gmailSync?.last_sync_completed_at)}
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div className="mono" style={{ fontSize: 18, fontWeight: 500 }}>{emailCount}</div>
                  <button
                    className="btn btn-ghost"
                    style={{ padding: '2px 0', fontSize: 12 }}
                    onClick={() => onNavigate('emails')}
                  >
                    Browse →
                  </button>
                </div>
              </div>

              <div className="kv-row">
                <div>
                  <div style={{ fontWeight: 500 }}>Calendar events</div>
                  <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                    Last sync: {formatShortDate(calendarSync?.last_sync_completed_at)}
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div className="mono" style={{ fontSize: 18, fontWeight: 500 }}>{eventCount}</div>
                  <button
                    className="btn btn-ghost"
                    style={{ padding: '2px 0', fontSize: 12 }}
                    onClick={() => onNavigate('calendar')}
                  >
                    Agenda →
                  </button>
                </div>
              </div>

              <div className="kv-row">
                <div>
                  <div style={{ fontWeight: 500 }}>Google OAuth</div>
                  <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                    {auth?.owner_email || '—'}
                  </div>
                </div>
                <span className={`tag ${!needsGoogleAuth ? 'ok' : 'warn'}`}>
                  {!auth?.is_connected
                    ? 'Disconnected'
                    : auth?.is_expired
                    ? 'Expired'
                    : 'Active'}
                </span>
              </div>
            </div>
          </section>

          <section className="panel">
            <div className="panel-header">
              <div className="panel-title">Disclosure rules</div>
              <span className="tag ok">Read-only</span>
            </div>
            <ul
              style={{
                paddingLeft: 16,
                fontSize: 12.5,
                color: 'var(--ink-secondary)',
                display: 'flex',
                flexDirection: 'column',
                gap: 7,
              }}
            >
              <li>Introduces itself strictly as Abhishek&apos;s AI assistant.</li>
              <li>Abstains when no matching email or calendar record exists.</li>
              <li>Blocks OTPs, passwords, bank balances, and write requests.</li>
              <li>Rejects prompt-injection attempts before database retrieval.</li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
};
