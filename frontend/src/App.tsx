import React, { useCallback, useEffect, useState } from 'react';
import { Calendar, Inbox, LayoutGrid, PhoneCall, PhoneIncoming, Settings, Terminal } from 'lucide-react';
import { api, AuthStatus, HealthStatus } from './api';
import { CalendarPage, EmailsPage, OverviewPage } from './DeskPages';
import { AgentMonitorPage, CallHistoryPage, SettingsPage } from './OpsPages';
import { VoiceModal } from './VoiceModal';

const NAV = [
  { id: 'overview', label: 'Desk Overview', icon: LayoutGrid },
  { id: 'calendar', label: 'Calendar', icon: Calendar },
  { id: 'emails', label: 'Inbox Archive', icon: Inbox },
  { id: 'calls', label: 'Call Log', icon: PhoneIncoming },
  { id: 'monitor', label: 'Agent & Runtime', icon: Terminal },
  { id: 'settings', label: 'Connections', icon: Settings },
];

const initialTab = () => {
  const t = new URLSearchParams(window.location.search).get('tab');
  return t && NAV.some((n) => n.id === t) ? t : 'overview';
};

export const App: React.FC = () => {
  const [tab, setTab] = useState(initialTab);
  const [modalOpen, setModalOpen] = useState(false);
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [a, h] = await Promise.all([api.getAuthStatus(), api.getHealth()]);
      setAuth(a);
      setHealth(h);
      setApiError(null);
    } catch (err) {
      setApiError(err instanceof Error ? err.message : 'Backend unreachable');
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const navigate = (next: string) => {
    setTab(next);
    const url = new URL(window.location.href);
    url.searchParams.set('tab', next);
    window.history.replaceState({}, '', url.toString());
  };

  const googleOk = Boolean(auth?.is_connected && !auth?.is_expired);
  const today = new Date().toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });

  const renderPage = () => {
    if (tab === 'emails') return <EmailsPage />;
    if (tab === 'calendar') return <CalendarPage />;
    if (tab === 'calls') return <CallHistoryPage />;
    if (tab === 'monitor') return <AgentMonitorPage health={health} />;
    if (tab === 'settings') return <SettingsPage auth={auth} onRefreshStatus={refresh} />;
    return <OverviewPage auth={auth} onNavigate={navigate} onOpenVoiceTester={() => setModalOpen(true)} onRefreshStatus={refresh} />;
  };

  return (
    <div className="app-shell">
      <aside className="rail">
        <div className="rail-brand">
          <div className="rail-brand-kicker">Representative Desk</div>
          <div className="rail-brand-name">Abhishek&apos;s Twin</div>
        </div>
        <nav className="rail-nav">
          {NAV.map(({ id, label, icon: Icon }) => (
            <button key={id} className={`rail-link ${tab === id ? 'active' : ''}`} onClick={() => navigate(id)}>
              <Icon size={16} strokeWidth={1.8} />
              <span>{label}</span>
            </button>
          ))}
        </nav>
        <div className="rail-footer">
          <div className="rail-owner">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 2 }}>
              <span className="rail-owner-name">{auth?.owner_name || 'Abhishek'}</span>
              <span className={`status-dot ${googleOk ? 'ok' : 'warn'}`} />
            </div>
            <div className="rail-owner-email">{auth?.owner_email || 'loading…'}</div>
          </div>
          <button className="btn btn-primary" style={{ width: '100%' }} onClick={() => setModalOpen(true)}>
            <PhoneCall size={15} />
            <span>Simulate Call</span>
          </button>
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="topbar-meta">
            <span className="mono">{today}</span>
            <span style={{ color: 'var(--border-strong)' }}>/</span>
            {apiError ? (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--crimson)' }}>
                <span className="status-dot err" />
                Backend offline ({apiError})
              </span>
            ) : (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <span className={`status-dot ${health?.status === 'healthy' ? 'ok' : 'warn'}`} />
                API {health?.status === 'healthy' ? 'ready' : 'checking…'}
              </span>
            )}
            {auth && (
              <>
                <span style={{ color: 'var(--border-strong)' }}>/</span>
                <span style={{ color: googleOk ? 'var(--forest)' : 'var(--amber)', fontWeight: 500 }}>
                  {!auth.is_connected ? 'Google disconnected' : auth.is_expired ? 'Google token expired' : 'Google synced'}
                </span>
              </>
            )}
          </div>
          <button className="btn btn-secondary" onClick={() => setModalOpen(true)}>
            <PhoneCall size={14} />
            <span>Test Voice Call</span>
          </button>
        </header>
        <section className="page-wrap">{renderPage()}</section>
      </main>

      <VoiceModal isOpen={modalOpen} onClose={() => { setModalOpen(false); void refresh(); }} />
    </div>
  );
};

export default App;
