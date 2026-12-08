import React, { useEffect, useState } from 'react';
import { api } from '../services/api';
import { CallLog } from '../types';

export const CallHistoryPage: React.FC = () => {
  const [calls, setCalls] = useState<CallLog[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .getCallHistory()
      .then((res) => setCalls(res.items))
      .catch(console.error)
      .finally(() => setLoading(false));
  }, []);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Call Log</h1>
          <p className="page-subtitle">
            Audit ledger of handled calls and the records cited during each conversation
          </p>
        </div>
      </div>

      <div className="panel" style={{ padding: 0, overflowX: 'auto' }}>
        <table className="ledger">
          <thead>
            <tr>
              <th>Caller &amp; Call ID</th>
              <th>Status</th>
              <th>Duration</th>
              <th>Turns</th>
              <th>Summary &amp; Grounded Sources</th>
              <th>Timestamp</th>
            </tr>
          </thead>
          <tbody>
            {calls.length === 0 ? (
              <tr>
                <td colSpan={6} style={{ textAlign: 'center', padding: 36, color: 'var(--ink-muted)' }}>
                  {loading
                    ? 'Loading call log…'
                    : 'No calls recorded yet. Click "Simulate Call" and then "End" to log a session.'}
                </td>
              </tr>
            ) : (
              calls.map((c) => (
                <tr key={c.id}>
                  <td>
                    <div className="mono" style={{ fontWeight: 500 }}>
                      {c.caller_number}
                    </div>
                    <div className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                      {c.call_id}
                    </div>
                  </td>
                  <td>
                    <span className={`tag ${c.call_status === 'completed' ? 'ok' : 'err'}`}>
                      {c.call_status}
                    </span>
                  </td>
                  <td className="mono">{c.duration_seconds}s</td>
                  <td className="mono">{c.turn_count}</td>
                  <td>
                    <div style={{ fontSize: 13 }}>{c.agent_execution_summary || '—'}</div>
                    {c.evidence_sources && c.evidence_sources.length > 0 && (
                      <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginTop: 6 }}>
                        {c.evidence_sources.map((s, idx) => (
                          <span key={idx} className="tag">
                            {s.type}: {s.title}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                  <td className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)', whiteSpace: 'nowrap' }}>
                    {new Date(c.call_start_time).toLocaleString()}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
