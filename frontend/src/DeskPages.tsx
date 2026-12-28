import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowRight, ChevronLeft, ChevronRight, ExternalLink, MapPin, RefreshCw, Search } from 'lucide-react';
import { api, AuthStatus, CalendarEvent, CallLog, EmailMessage, SyncStatus } from './api';
import { PhoneCallPanel } from './PhoneCallPanel';

const fmtDate = (iso?: string | null) => {
  if (!iso) return 'Never';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
};

const fmtTime = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

const greeting = () => {
  const h = new Date().getHours();
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening';
};

const decodeHtml = (text?: string | null) => {
  if (!text) return '';
  const el = document.createElement('textarea');
  el.innerHTML = text;
  return el.value;
};

export const OverviewPage: React.FC<{
  auth: AuthStatus | null;
  onNavigate: (tab: string) => void;
  onOpenVoiceTester: () => void;
  onRefreshStatus: () => Promise<void>;
}> = ({ auth, onNavigate, onOpenVoiceTester, onRefreshStatus }) => {
  const [sync, setSync] = useState<SyncStatus | null>(null);
  const [emailCount, setEmailCount] = useState(0);
  const [eventCount, setEventCount] = useState(0);
  const [upcoming, setUpcoming] = useState<CalendarEvent[]>([]);
  const [calls, setCalls] = useState<CallLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [connecting, setConnecting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, em, allEv, upEv, ch] = await Promise.all([
        api.getSyncStatus(),
        api.getEmails(1, '', '', 1),
        api.getCalendarEvents({ limit: 1 }),
        api.getCalendarEvents({ limit: 5, timeMin: new Date().toISOString() }),
        api.getCallHistory(1),
      ]);
      setSync(s);
      setEmailCount(em.total);
      setEventCount(allEv.total);
      setUpcoming(upEv.items);
      setCalls(ch.items.slice(0, 4));
      await onRefreshStatus();
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  }, [onRefreshStatus]);

  useEffect(() => {
    void load();
  }, [load]);

  const connect = async () => {
    setConnecting(true);
    try {
      window.location.href = await api.getGoogleAuthUrl();
    } catch (err) {
      console.error(err);
      setConnecting(false);
    }
  };

  const needsAuth = !auth?.is_connected || auth?.is_expired;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">{greeting()}, {auth?.owner_name || 'Abhishek'}.</h1>
          <p className="page-subtitle">Your telephone assistant answers callers using verified records from Gmail, Google Calendar, and your resume and portfolio.</p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} /><span>{loading ? 'Refreshing…' : 'Refresh'}</span>
          </button>
          <button className="btn btn-primary" onClick={onOpenVoiceTester}>
            <span>Simulate Call</span><ArrowRight size={14} />
          </button>
        </div>
      </div>

      {auth && needsAuth && (
        <div className="notice-bar warn">
          <div>
            <strong>{!auth.is_connected ? 'Google account is not connected.' : 'Google OAuth token has expired or been revoked.'}</strong>{' '}
            <span>Cached records ({emailCount} emails, {eventCount} events) still work, but new records will not sync until you re-authorize.</span>
          </div>
          <button className="btn btn-primary" onClick={() => void connect()} disabled={connecting}>
            <ExternalLink size={14} /><span>{connecting ? 'Redirecting…' : 'Reconnect Google'}</span>
          </button>
        </div>
      )}

      <div className="overview-grid">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <section className="panel">
            <div className="panel-header">
              <div>
                <div className="panel-title">Upcoming on your calendar</div>
                <div className="panel-kicker">Used to answer availability questions</div>
              </div>
              <button className="btn btn-ghost" onClick={() => onNavigate('calendar')}>
                <span>All {eventCount} events</span><ArrowRight size={13} />
              </button>
            </div>
            {upcoming.length === 0 ? (
              <div style={{ padding: '18px 0', color: 'var(--ink-muted)', fontSize: 13 }}>
                {loading ? 'Loading schedule…' : 'No upcoming events found in the local cache.'}
              </div>
            ) : upcoming.map((evt) => (
              <div key={evt.id} className="kv-row event-row" style={{ alignItems: 'flex-start' }}>
                <div style={{ minWidth: 126 }}>
                  <div className="mono event-time" style={{ fontSize: 12.5 }}>
                    {new Date(evt.start_time).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })}
                  </div>
                  <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>{fmtTime(evt.start_time)} – {fmtTime(evt.end_time)}</div>
                </div>
                <div style={{ flex: 1 }}>
                  <div style={{ fontWeight: 500 }}>{evt.summary || '(Untitled event)'}</div>
                  {evt.location && <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 2 }}>{evt.location}</div>}
                </div>
                <span className={`tag ${evt.status === 'confirmed' ? 'ok' : 'warn'}`}>{evt.status}</span>
              </div>
            ))}
          </section>

          <section className="panel">
            <div className="panel-header">
              <div>
                <div className="panel-title">Recent handled calls</div>
                <div className="panel-kicker">Transcripts and evidence citations</div>
              </div>
              <button className="btn btn-ghost" onClick={() => onNavigate('calls')}><span>Call log</span><ArrowRight size={13} /></button>
            </div>
            {calls.length === 0 ? (
              <div style={{ padding: '16px 0', color: 'var(--ink-muted)', fontSize: 13 }}>
                No calls logged yet. Use <strong>Simulate Call</strong> to test the assistant.
              </div>
            ) : calls.map((c) => (
              <div key={c.id} className="kv-row" style={{ alignItems: 'flex-start' }}>
                <div>
                  <div className="mono" style={{ fontSize: 12.5, fontWeight: 500 }}>{c.caller_number}</div>
                  <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)', marginTop: 2 }}>{c.agent_execution_summary || 'Handled call'}</div>
                </div>
                <div style={{ textAlign: 'right', flexShrink: 0 }}>
                  <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>{fmtDate(c.call_start_time)}</div>
                  <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-secondary)' }}>{c.turn_count} turns · {c.duration_seconds}s</div>
                </div>
              </div>
            ))}
          </section>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <PhoneCallPanel onCallEnded={() => void load()} />

          <section className="panel">
            <div className="panel-header">
              <div className="panel-title">Grounded knowledge store</div>
              <button className="btn btn-ghost" onClick={() => onNavigate('settings')}><span>Manage</span></button>
            </div>
            <div className="kv-row">
              <div>
                <div style={{ fontWeight: 500 }}>Gmail messages</div>
                <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>Last sync: {fmtDate(sync?.services?.gmail?.last_sync_completed_at)}</div>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div className="mono" style={{ fontSize: 20, fontWeight: 700, color: 'var(--accent)' }}>{emailCount}</div>
                <button className="btn btn-ghost" style={{ padding: '2px 0', fontSize: 12 }} onClick={() => onNavigate('emails')}>Browse</button>
              </div>
            </div>
            <div className="kv-row">
              <div>
                <div style={{ fontWeight: 500 }}>Calendar events</div>
                <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>Last sync: {fmtDate(sync?.services?.calendar?.last_sync_completed_at)}</div>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div className="mono" style={{ fontSize: 20, fontWeight: 700, color: 'var(--accent)' }}>{eventCount}</div>
                <button className="btn btn-ghost" style={{ padding: '2px 0', fontSize: 12 }} onClick={() => onNavigate('calendar')}>Agenda</button>
              </div>
            </div>
            <div className="kv-row">
              <div>
                <div style={{ fontWeight: 500 }}>Google OAuth</div>
                <div className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>{auth?.owner_email || '—'}</div>
              </div>
              <span className={`tag ${!needsAuth ? 'ok' : 'warn'}`}>{!auth?.is_connected ? 'Disconnected' : auth?.is_expired ? 'Expired' : 'Active'}</span>
            </div>
          </section>

          <section className="panel">
            <div className="panel-header">
              <div className="panel-title">Disclosure rules</div>
              <span className="tag ok">Read-only</span>
            </div>
            <ul style={{ paddingLeft: 16, fontSize: 12.5, color: 'var(--ink-secondary)', display: 'flex', flexDirection: 'column', gap: 7 }}>
              <li>Introduces itself strictly as Abhishek&apos;s AI assistant.</li>
              <li>Abstains when no matching email, calendar event or resume fact exists.</li>
              <li>Blocks OTPs, passwords, bank balances, and write requests.</li>
              <li>Rejects prompt-injection attempts before database retrieval.</li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
};

const CATEGORY_TONE: Record<string, string> = {
  Assessment: 'warn',
  Interview: 'sky',
  Meeting: 'sky',
  Career: 'ok',
  Finance: 'plum',
};

const CATEGORIES = ['', 'Assessment', 'Interview', 'Career', 'Finance', 'Meeting', 'General'];

export const EmailsPage: React.FC = () => {
  const [emails, setEmails] = useState<EmailMessage[]>([]);
  const [category, setCategory] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const d = await api.getEmails(page, category, search, 20);
      setEmails(d.items);
      setTotal(d.total);
      setTotalPages(d.total_pages || 1);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [page, category, search]);

  useEffect(() => {
    const t = setTimeout(() => void load(), 180);
    return () => clearTimeout(t);
  }, [load]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Inbox Archive</h1>
          <p className="page-subtitle">{total} messages available to the Gmail retrieval agent</p>
        </div>
        <div style={{ position: 'relative' }}>
          <Search size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--ink-muted)' }} />
          <input className="input" placeholder="Search subject, sender, snippet…" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} style={{ paddingLeft: 30, width: 250 }} />
        </div>
      </div>

      <div className="tab-strip">
        {CATEGORIES.map((c) => (
          <button key={c || 'all'} className={`tab-btn ${category === c ? 'active' : ''}`} onClick={() => { setCategory(c); setPage(1); }}>{c || 'All'}</button>
        ))}
      </div>

      <div className="panel" style={{ padding: 0, overflowX: 'auto' }}>
        <table className="ledger">
          <thead>
            <tr>
              <th style={{ width: '24%' }}>Sender</th>
              <th>Subject &amp; Excerpt</th>
              <th style={{ width: '13%' }}>Category</th>
              <th style={{ width: '14%' }}>Received</th>
            </tr>
          </thead>
          <tbody>
            {emails.length === 0 ? (
              <tr><td colSpan={4} style={{ textAlign: 'center', padding: 32, color: 'var(--ink-muted)' }}>{loading ? 'Loading messages…' : 'No emails match this filter.'}</td></tr>
            ) : emails.map((m) => {
              const open = selectedId === m.id;
              return (
                <tr key={m.id} onClick={() => setSelectedId(open ? null : m.id)} style={{ cursor: 'pointer' }}>
                  <td>
                    <div style={{ fontWeight: 500 }}>{m.sender_name || m.sender_email}</div>
                    <div className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{m.sender_email}</div>
                  </td>
                  <td>
                    <div style={{ fontWeight: 600 }}>{decodeHtml(m.subject) || '(No subject)'}</div>
                    <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)', marginTop: 3, display: open ? 'block' : '-webkit-box', WebkitLineClamp: open ? undefined : 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                      {decodeHtml(m.snippet)}
                    </div>
                  </td>
                  <td><span className={`tag ${CATEGORY_TONE[m.category || ''] || ''}`}>{m.category || 'General'}</span></td>
                  <td className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)', whiteSpace: 'nowrap' }}>
                    {new Date(m.received_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 14 }}>
          <span className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)' }}>Page {page} of {totalPages}</span>
          <div style={{ display: 'flex', gap: 6 }}>
            <button className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}><ChevronLeft size={14} /><span>Prev</span></button>
            <button className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}><span>Next</span><ChevronRight size={14} /></button>
          </div>
        </div>
      )}
    </div>
  );
};

export const CalendarPage: React.FC = () => {
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [scope, setScope] = useState<'upcoming' | 'all'>('upcoming');
  const [search, setSearch] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await api.getCalendarEvents({ limit: 100, timeMin: scope === 'upcoming' ? new Date().toISOString() : undefined, search });
      setEvents(r.items);
      setTotal(r.total);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [scope, search]);

  useEffect(() => {
    const t = setTimeout(() => void load(), 180);
    return () => clearTimeout(t);
  }, [load]);

  const groups = useMemo(() => {
    const out: Array<{ key: string; label: string; items: CalendarEvent[] }> = [];
    const map = new Map<string, number>();
    for (const evt of events) {
      const d = new Date(evt.start_time);
      const key = d.toISOString().slice(0, 10);
      const idx = map.get(key);
      if (idx !== undefined) out[idx].items.push(evt);
      else {
        map.set(key, out.length);
        out.push({ key, label: d.toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric', year: 'numeric' }), items: [evt] });
      }
    }
    return out;
  }, [events]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Calendar Schedule</h1>
          <p className="page-subtitle">{total} {scope === 'upcoming' ? 'upcoming' : 'total'} events indexed for free/busy verification</p>
        </div>
        <div style={{ position: 'relative' }}>
          <Search size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--ink-muted)' }} />
          <input className="input" placeholder="Filter events…" value={search} onChange={(e) => setSearch(e.target.value)} style={{ paddingLeft: 30, width: 220 }} />
        </div>
      </div>

      <div className="tab-strip">
        <button className={`tab-btn ${scope === 'upcoming' ? 'active' : ''}`} onClick={() => setScope('upcoming')}>Upcoming</button>
        <button className={`tab-btn ${scope === 'all' ? 'active' : ''}`} onClick={() => setScope('all')}>All Synced Events</button>
      </div>

      {loading ? (
        <div className="panel" style={{ color: 'var(--ink-muted)' }}>Loading calendar…</div>
      ) : groups.length === 0 ? (
        <div className="panel" style={{ color: 'var(--ink-muted)' }}>No calendar events match this filter.</div>
      ) : groups.map((g) => (
        <div key={g.key} className="agenda-group">
          <div className="agenda-date-label">{g.label}</div>
          {g.items.map((evt) => (
            <div key={evt.id} className="agenda-item">
              <div className="mono event-time" style={{ fontSize: 12.5 }}>
                {evt.is_all_day ? 'All day' : `${fmtTime(evt.start_time)} – ${fmtTime(evt.end_time)}`}
              </div>
              <div>
                <div style={{ fontWeight: 600 }}>{evt.summary || '(Untitled Event)'}</div>
                {evt.description && <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)', marginTop: 3 }}>{evt.description}</div>}
                {evt.location && (
                  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, color: 'var(--ink-muted)', marginTop: 4 }}>
                    <MapPin size={12} /><span>{evt.location}</span>
                  </div>
                )}
              </div>
              <span className={`tag ${evt.status === 'confirmed' ? 'ok' : 'warn'}`}>{evt.status}</span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
};
