import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { MapPin, Search } from 'lucide-react';
import { api } from '../services/api';
import { CalendarEvent } from '../types';

export const CalendarPage: React.FC = () => {
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [scope, setScope] = useState<'upcoming' | 'all'>('upcoming');
  const [search, setSearch] = useState<string>('');

  const loadEvents = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getCalendarEvents({
        limit: 100,
        timeMin: scope === 'upcoming' ? new Date().toISOString() : undefined,
        search,
      });
      setEvents(res.items);
      setTotal(res.total);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  }, [scope, search]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadEvents();
    }, 180);
    return () => clearTimeout(timer);
  }, [loadEvents]);

  const groupedByDay = useMemo(() => {
    const groups: Array<{ dayKey: string; label: string; items: CalendarEvent[] }> = [];
    const indexMap = new Map<string, number>();

    for (const evt of events) {
      const start = new Date(evt.start_time);
      const dayKey = start.toISOString().slice(0, 10);
      const label = start.toLocaleDateString(undefined, {
        weekday: 'long',
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      });

      const existingIdx = indexMap.get(dayKey);
      if (existingIdx !== undefined) {
        groups[existingIdx].items.push(evt);
      } else {
        indexMap.set(dayKey, groups.length);
        groups.push({ dayKey, label, items: [evt] });
      }
    }
    return groups;
  }, [events]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Calendar Schedule</h1>
          <p className="page-subtitle">
            {total} {scope === 'upcoming' ? 'upcoming' : 'total'} events indexed for free/busy verification
          </p>
        </div>

        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
          <div style={{ position: 'relative' }}>
            <Search
              size={14}
              style={{
                position: 'absolute',
                left: 10,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--ink-muted)',
              }}
            />
            <input
              type="text"
              className="input"
              placeholder="Filter events…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ paddingLeft: 30, width: 220 }}
            />
          </div>
        </div>
      </div>

      <div className="tab-strip">
        <button
          className={`tab-btn ${scope === 'upcoming' ? 'active' : ''}`}
          onClick={() => setScope('upcoming')}
        >
          Upcoming
        </button>
        <button
          className={`tab-btn ${scope === 'all' ? 'active' : ''}`}
          onClick={() => setScope('all')}
        >
          All Synced Events
        </button>
      </div>

      {loading ? (
        <div className="panel" style={{ color: 'var(--ink-muted)' }}>
          Loading calendar…
        </div>
      ) : groupedByDay.length === 0 ? (
        <div className="panel" style={{ color: 'var(--ink-muted)' }}>
          No calendar events match this filter.
        </div>
      ) : (
        groupedByDay.map((group) => (
          <div key={group.dayKey} className="agenda-group">
            <div className="agenda-date-label">{group.label}</div>
            {group.items.map((evt) => {
              const start = new Date(evt.start_time);
              const end = new Date(evt.end_time);
              return (
                <div key={evt.id} className="agenda-item">
                  <div className="mono" style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                    {evt.is_all_day
                      ? 'All day'
                      : `${start.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} – ${end.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`}
                  </div>

                  <div>
                    <div style={{ fontWeight: 600, color: 'var(--ink-primary)' }}>
                      {evt.summary || '(Untitled Event)'}
                    </div>
                    {evt.description && (
                      <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)', marginTop: 3 }}>
                        {evt.description}
                      </div>
                    )}
                    {evt.location && (
                      <div
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          fontSize: 12,
                          color: 'var(--ink-muted)',
                          marginTop: 4,
                        }}
                      >
                        <MapPin size={12} />
                        <span>{evt.location}</span>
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
        ))
      )}
    </div>
  );
};
