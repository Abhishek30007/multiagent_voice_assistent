import React, { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api } from '../services/api';
import { AgentTopology, HealthStatus, MetricsSummary } from '../types';

interface AgentMonitorPageProps {
  health: HealthStatus | null;
}

export const AgentMonitorPage: React.FC<AgentMonitorPageProps> = ({ health }) => {
  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [topology, setTopology] = useState<AgentTopology | null>(null);
  const [loading, setLoading] = useState(true);

  const loadMonitor = async () => {
    setLoading(true);
    try {
      const [m, t] = await Promise.all([api.getMetrics(), api.getTopology()]);
      setMetrics(m);
      setTopology(t);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadMonitor();
  }, []);

  const latencyEntries = Object.entries(metrics?.latencies || {});

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Agent &amp; Runtime</h1>
          <p className="page-subtitle">
            Live OpenTelemetry counters and LangGraph pipeline topology for this server process
          </p>
        </div>

        <button className="btn btn-secondary" onClick={() => void loadMonitor()} disabled={loading}>
          <RefreshCw size={14} />
          <span>{loading ? 'Loading…' : 'Refresh'}</span>
        </button>
      </div>

      <div className="overview-grid">
        <section className="panel">
          <div className="panel-header">
            <div className="panel-title">Pipeline execution stages</div>
            <span className="panel-kicker">LangGraph StateGraph</span>
          </div>

          {topology?.nodes?.length ? (
            <div>
              {topology.nodes.map((node, idx) => (
                <div key={node.id} className="kv-row" style={{ alignItems: 'flex-start' }}>
                  <div style={{ display: 'flex', gap: 12, alignItems: 'baseline' }}>
                    <span className="mono" style={{ fontSize: 11.5, color: 'var(--ink-muted)' }}>
                      0{idx + 1}
                    </span>
                    <div>
                      <div style={{ fontWeight: 600 }}>{node.name}</div>
                      <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>{node.role}</div>
                    </div>
                  </div>
                  <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                    {node.id}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div style={{ color: 'var(--ink-muted)', fontSize: 13 }}>
              {loading ? 'Loading topology…' : 'Topology unavailable.'}
            </div>
          )}
        </section>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <section className="panel">
            <div className="panel-header">
              <div className="panel-title">Session counters</div>
              <span className="panel-kicker">In-process telemetry</span>
            </div>

            <div>
              <div className="kv-row">
                <span>Completed calls (since boot)</span>
                <span className="mono" style={{ fontWeight: 600 }}>{metrics?.total_calls ?? 0}</span>
              </div>
              <div className="kv-row">
                <span>Failed call rate</span>
                <span className="mono">{metrics?.failed_call_rate_pct ?? 0}%</span>
              </div>
              <div className="kv-row">
                <span>Abstention rate (no evidence)</span>
                <span className="mono">{metrics?.unsupported_response_rate_pct ?? 0}%</span>
              </div>
              <div className="kv-row">
                <span>Database</span>
                <span className={`tag ${health?.components.database === 'connected' ? 'ok' : 'err'}`}>
                  {health?.components.database ?? 'unknown'}
                </span>
              </div>
              <div className="kv-row">
                <span>Redis / lock store</span>
                <span className="tag">{health?.components.redis ?? 'unknown'}</span>
              </div>
            </div>
          </section>

          <section className="panel">
            <div className="panel-header">
              <div className="panel-title">Observed latencies</div>
              <span className="panel-kicker">avg / p95</span>
            </div>

            {latencyEntries.length === 0 ? (
              <div style={{ color: 'var(--ink-muted)', fontSize: 13 }}>No latency buckets recorded yet.</div>
            ) : (
              <div>
                {latencyEntries.map(([name, stat]) => (
                  <div key={name} className="kv-row">
                    <span className="mono" style={{ fontSize: 12 }}>{name}</span>
                    <span className="mono" style={{ fontSize: 12, color: stat.samples > 0 ? 'var(--ink-primary)' : 'var(--ink-muted)' }}>
                      {stat.samples > 0
                        ? `${stat.avg_ms}ms / ${stat.p95_ms}ms (n=${stat.samples})`
                        : 'No samples yet'}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
};
