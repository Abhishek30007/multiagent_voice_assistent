import React from 'react';
import {
  Calendar,
  Inbox,
  LayoutGrid,
  PhoneCall,
  PhoneIncoming,
  Settings,
  Terminal,
} from 'lucide-react';
import { AuthStatus } from '../types';

interface SidebarProps {
  currentTab: string;
  setCurrentTab: (tab: string) => void;
  openVoiceTester: () => void;
  auth: AuthStatus | null;
}

export const Sidebar: React.FC<SidebarProps> = ({
  currentTab,
  setCurrentTab,
  openVoiceTester,
  auth,
}) => {
  const navItems = [
    { id: 'overview', label: 'Desk Overview', icon: LayoutGrid },
    { id: 'calendar', label: 'Calendar', icon: Calendar },
    { id: 'emails', label: 'Inbox Archive', icon: Inbox },
    { id: 'calls', label: 'Call Log', icon: PhoneIncoming },
    { id: 'monitor', label: 'Agent & Runtime', icon: Terminal },
    { id: 'settings', label: 'Connections', icon: Settings },
  ];

  const googleHealthy = Boolean(auth?.is_connected && !auth?.is_expired);

  return (
    <aside className="rail">
      <div className="rail-brand">
        <div className="rail-brand-kicker">Representative Desk</div>
        <div className="rail-brand-name">Abhishek&apos;s Twin</div>
      </div>

      <nav className="rail-nav">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              className={`rail-link ${currentTab === item.id ? 'active' : ''}`}
              onClick={() => setCurrentTab(item.id)}
            >
              <Icon size={16} strokeWidth={1.8} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="rail-footer">
        <div className="rail-owner">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 2 }}>
            <span className="rail-owner-name">{auth?.owner_name || 'Abhishek'}</span>
            <span
              className={`status-dot ${googleHealthy ? 'ok' : 'warn'}`}
              title={googleHealthy ? 'Google OAuth active' : 'Google token expired or disconnected'}
            />
          </div>
          <div className="rail-owner-email">{auth?.owner_email || 'loading…'}</div>
        </div>

        <button
          className="btn btn-primary"
          style={{ width: '100%' }}
          onClick={openVoiceTester}
        >
          <PhoneCall size={15} />
          <span>Simulate Call</span>
        </button>
      </div>
    </aside>
  );
};
