import React, { useCallback, useEffect, useState } from 'react';
import { PhoneCall } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { VoiceTesterModal } from './components/VoiceTesterModal';
import { OverviewPage } from './pages/OverviewPage';
import { EmailsPage } from './pages/EmailsPage';
import { CalendarPage } from './pages/CalendarPage';
import { CallHistoryPage } from './pages/CallHistoryPage';
import { AgentMonitorPage } from './pages/AgentMonitorPage';
import { SettingsPage } from './pages/SettingsPage';
import { api } from './services/api';
import { AuthStatus, HealthStatus } from './types';

function getInitialTab(): string {
  const params = new URLSearchParams(window.location.search);
  const tab = params.get('tab');
  if (tab && ['overview', 'emails', 'calendar', 'calls', 'monitor', 'settings'].includes(tab)) {
    return tab;
  }
  return 'overview';
}

export const App: React.FC = () => {
  const [currentTab, setCurrentTab] = useState<string>(getInitialTab);
  const [voiceTesterOpen, setVoiceTesterOpen] = useState<boolean>(false);
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);

  const refreshGlobalStatus = useCallback(async () => {
    try {
      const [authData, healthData] = await Promise.all([api.getAuthStatus(), api.getHealth()]);
      setAuth(authData);
      setHealth(healthData);
      setApiError(null);
    } catch (err) {
      setApiError(err instanceof Error ? err.message : 'Backend unreachable');
    }
  }, []);

  useEffect(() => {
    void refreshGlobalStatus();
  }, [refreshGlobalStatus]);

  const handleNavigate = (tab: string) => {
    setCurrentTab(tab);
    const url = new URL(window.location.href);
    url.searchParams.set('tab', tab);
    window.history.replaceState({}, '', url.toString());
  };

  const renderContent = () => {
    switch (currentTab) {
      case 'overview':
        return (
          <OverviewPage
            auth={auth}
            onNavigate={handleNavigate}
            onOpenVoiceTester={() => setVoiceTesterOpen(true)}
            onRefreshStatus={refreshGlobalStatus}
          />
        );
      case 'emails':
        return <EmailsPage />;
      case 'calendar':
        return <CalendarPage />;
      case 'calls':
        return <CallHistoryPage />;
      case 'monitor':
        return <AgentMonitorPage health={health} />;
      case 'settings':
        return <SettingsPage auth={auth} onRefreshStatus={refreshGlobalStatus} />;
      default:
        return (
          <OverviewPage
            auth={auth}
            onNavigate={handleNavigate}
            onOpenVoiceTester={() => setVoiceTesterOpen(true)}
            onRefreshStatus={refreshGlobalStatus}
          />
        );
    }
  };

  const todayLabel = new Date().toLocaleDateString(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });

  return (
    <div className="app-shell">
      <Sidebar
        currentTab={currentTab}
        setCurrentTab={handleNavigate}
        openVoiceTester={() => setVoiceTesterOpen(true)}
        auth={auth}
      />

      <main className="workspace">
        <header className="topbar">
          <div className="topbar-meta">
            <span className="mono">{todayLabel}</span>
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
                <span
                  style={{
                    color: auth.is_connected && !auth.is_expired ? 'var(--forest)' : 'var(--amber)',
                    fontWeight: 500,
                  }}
                >
                  {!auth.is_connected
                    ? 'Google disconnected'
                    : auth.is_expired
                    ? 'Google token expired'
                    : 'Google synced'}
                </span>
              </>
            )}
          </div>

          <button className="btn btn-secondary" onClick={() => setVoiceTesterOpen(true)}>
            <PhoneCall size={14} />
            <span>Test Voice Call</span>
          </button>
        </header>

        <section className="page-wrap">{renderContent()}</section>
      </main>

      <VoiceTesterModal
        isOpen={voiceTesterOpen}
        onClose={() => {
          setVoiceTesterOpen(false);
          void refreshGlobalStatus();
        }}
      />
    </div>
  );
};

export default App;
