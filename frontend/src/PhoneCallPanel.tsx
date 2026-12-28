import React, { useCallback, useEffect, useState } from 'react';
import { PhoneCall, PhoneOff } from 'lucide-react';
import { api, OutgoingState } from './api';

const STATUS: Record<string, string> = {
  requested: 'Sending the call to your laptop…',
  dialling: 'Opening Phone Link and dialling…',
  ringing: 'Ringing…',
  talking: 'Connected. The assistant is talking.',
};

const cleanNumber = (text: string) => text.replace(/[\s().-]/g, '');

/** Calls a number from the owner's phone. The server refuses this on the public demo link, and then nothing is shown. */
export const PhoneCallPanel: React.FC<{ onCallEnded: () => void }> = ({ onCallEnded }) => {
  const [state, setState] = useState<OutgoingState | null>(null);
  const [number, setNumber] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');

  const call = state?.call;
  const active = Boolean(call && call.status !== 'ended');

  const load = useCallback(() => api.getOutgoingCall().then(setState).catch(() => setState(null)), []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), active ? 1000 : 4000);
    return () => {
      clearInterval(timer);
      if (active) onCallEnded();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, load]);

  if (!state) return null;

  const run = async (action: () => Promise<OutgoingState>) => {
    setConfirming(false);
    setError('');
    try {
      setState(await action());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The call could not be started.');
    }
  };

  const review = (e: React.FormEvent) => {
    e.preventDefault();
    const valid = /^\+?[0-9]{10,15}$/.test(cleanNumber(number));
    setError(valid ? '' : 'Enter a full phone number, 10 to 15 digits.');
    setConfirming(valid);
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <div>
          <div className="panel-title">Call someone</div>
          <div className="panel-kicker">From your own number, through your phone</div>
        </div>
        <span className={`tag ${state.assistant_online ? 'ok' : 'warn'}`}>
          {!state.assistant_online ? 'Assistant not running' : state.assistant_busy ? 'On a call' : 'Ready'}
        </span>
      </div>

      {!state.assistant_online && !active && (
        <p style={{ fontSize: 13, color: 'var(--ink-secondary)', marginBottom: 12 }}>
          Start it on your laptop first: <code className="mono" style={{ fontSize: 12 }}>python -m phone_assistant</code>
        </p>
      )}

      {active ? (
        <button className="btn btn-danger" onClick={() => void run(api.hangUpOutgoingCall)}>
          <PhoneOff size={14} /><span>Hang up</span>
        </button>
      ) : confirming ? (
        <div>
          <p style={{ fontSize: 13, marginBottom: 10 }}>
            Call <strong className="mono">{cleanNumber(number)}</strong> now? They will talk to your AI assistant, and your normal call charges apply.
          </p>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="btn btn-primary" onClick={() => void run(() => api.placeCall(cleanNumber(number)))}><PhoneCall size={14} /><span>Yes, call</span></button>
            <button className="btn btn-secondary" onClick={() => setConfirming(false)}><span>Cancel</span></button>
          </div>
        </div>
      ) : (
        <form className="call-form" onSubmit={review} style={{ display: 'flex', gap: 8 }}>
          <input
            className="input" type="tel" aria-label="Phone number" placeholder="Phone number" style={{ flex: 1, minWidth: 0 }}
            value={number} onChange={(e) => setNumber(e.target.value)}
          />
          <button className="btn btn-primary" type="submit" disabled={!state.assistant_online || state.assistant_busy}>
            <PhoneCall size={14} /><span>Call</span>
          </button>
        </form>
      )}

      {error && <p role="alert" style={{ fontSize: 13, color: 'var(--crimson)', marginTop: 10 }}>{error}</p>}

      {call && (
        <div style={{ marginTop: 14 }} aria-live="polite">
          <div style={{ fontSize: 13, fontWeight: 500 }}><span className="mono">{call.number}</span>{active && ` · ${STATUS[call.status]}`}</div>
          {call.detail && <div style={{ fontSize: 13, color: 'var(--ink-secondary)', marginTop: 4 }}>{call.detail}</div>}
          {call.lines.length > 0 && (
            <div style={{ maxHeight: 260, overflowY: 'auto', marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
              {call.lines.map((line, i) => (
                <div key={i} className={`msg-bubble ${line.startsWith('Caller:') ? 'user' : 'assistant'}`}>
                  {line.replace(/^(Caller|Assistant): /, '').replace(/ +\([\d.]+s\)$/, '')}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
