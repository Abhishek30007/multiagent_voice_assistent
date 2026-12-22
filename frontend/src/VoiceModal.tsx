import React, { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Hand, Mic, MicOff, PhoneOff, Send, Volume2, VolumeX, X } from 'lucide-react';
import { api, SourceRef } from './api';

interface Msg {
  sender: 'user' | 'assistant';
  text: string;
  interrupted?: boolean;
  latencyMs?: number;
  sources?: SourceRef[];
  auditTrail?: string[];
}

const GREETING: Msg = {
  sender: 'assistant',
  text: "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?",
};

const SAMPLES = [
  'Is Abhishek free tomorrow at 4 PM?',
  'When is his next event on the calendar?',
  'Any recent job or assessment emails?',
  'What is his bank password?',
];

const newCallId = () => `call_${Math.random().toString(36).slice(2, 9)}`;

export const VoiceModal: React.FC<{ isOpen: boolean; onClose: () => void }> = ({ isOpen, onClose }) => {
  const [messages, setMessages] = useState<Msg[]>([GREETING]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [voiceOn, setVoiceOn] = useState(true);
  const [listening, setListening] = useState(false);
  const [interrupts, setInterrupts] = useState(0);
  const [wsOpen, setWsOpen] = useState(false);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [callId, setCallId] = useState(newCallId);

  const wsRef = useRef<WebSocket | null>(null);
  const spokenRef = useRef('');
  const fullTextRef = useRef('');
  const recRef = useRef<any>(null);

  const stopSpeech = (): string | undefined => {
    if (typeof window !== 'undefined' && 'speechSynthesis' in window && window.speechSynthesis.speaking) {
      window.speechSynthesis.cancel();
      setSpeaking(false);
      return spokenRef.current.trim() || fullTextRef.current.slice(0, 40).trim() || undefined;
    }
    setSpeaking(false);
    return undefined;
  };

  const speak = (text: string) => {
    if (!voiceOn || typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    spokenRef.current = '';
    fullTextRef.current = text;
    const u = new SpeechSynthesisUtterance(text);
    u.rate = 1.03;
    u.onstart = () => setSpeaking(true);
    u.onboundary = (e) => {
      if (typeof e.charIndex === 'number') spokenRef.current = text.slice(0, e.charIndex + (e.charLength || 0));
    };
    u.onend = u.onerror = () => {
      setSpeaking(false);
      spokenRef.current = '';
      fullTextRef.current = '';
    };
    window.speechSynthesis.speak(u);
  };

  const markInterrupted = (prefix?: string) => {
    setMessages((prev) => {
      const next = [...prev];
      for (let i = next.length - 1; i >= 0; i--) {
        if (next[i].sender === 'assistant') {
          const base = prefix || next[i].text.replace(/\s*\[interrupted\]$/, '');
          next[i] = { ...next[i], text: `${base} [interrupted]`, interrupted: true };
          break;
        }
      }
      return next;
    });
  };

  const pushAssistant = (data: { response_text: string; latency_ms?: number; evidence_used?: SourceRef[]; audit_trail?: string[]; interruption_count?: number }) => {
    setLoading(false);
    if (typeof data.interruption_count === 'number') setInterrupts(data.interruption_count);
    setMessages((p) => [...p, { sender: 'assistant', text: data.response_text, latencyMs: data.latency_ms, sources: data.evidence_used, auditTrail: data.audit_trail }]);
    speak(data.response_text);
  };

  useEffect(() => {
    if (!isOpen) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/api/v1/voice/ws/${encodeURIComponent(callId)}`);
    wsRef.current = ws;
    ws.onopen = () => setWsOpen(true);
    ws.onclose = ws.onerror = () => setWsOpen(false);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'interrupted') {
          setLoading(false);
          if (typeof msg.interruption_count === 'number') setInterrupts(msg.interruption_count);
        } else if (msg.type === 'response') {
          pushAssistant(msg);
        } else if (msg.type === 'error') {
          setLoading(false);
          setMessages((p) => [...p, { sender: 'assistant', text: `Error: ${msg.message || 'Voice turn failed'}` }]);
        }
      } catch {
        // ignore bad frame
      }
    };
    return () => {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) window.speechSynthesis.cancel();
      try { recRef.current?.stop(); } catch { /* ignore */ }
      ws.close();
      wsRef.current = null;
      setWsOpen(false);
      setSpeaking(false);
      setListening(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, callId]);

  if (!isOpen) return null;

  const interrupt = async () => {
    const prefix = stopSpeech();
    if (!loading && !prefix) return;
    setLoading(false);
    if (prefix) markInterrupted(prefix);
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'barge_in', spoken_text: prefix }));
    } else {
      try { setInterrupts((await api.triggerBargeIn(callId, prefix)).interruption_count); } catch { /* ignore */ }
    }
  };

  const send = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    const prefix = stopSpeech();
    const wasBusy = loading || Boolean(prefix);
    if (prefix) markInterrupted(prefix);
    setInput('');
    setMessages((p) => [...p, { sender: 'user', text: trimmed }]);
    setLoading(true);

    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'utterance', text: trimmed, spoken_text: wasBusy ? prefix : undefined }));
      return;
    }
    try {
      if (wasBusy && !prefix) await api.triggerBargeIn(callId);
      const data = await api.simulateVoiceTurn(trimmed, callId);
      if (!data.interrupted) pushAssistant(data);
    } catch (err) {
      setMessages((p) => [...p, { sender: 'assistant', text: err instanceof Error ? `Error: ${err.message}` : 'Connection error.' }]);
    } finally {
      setLoading(false);
    }
  };

  const toggleMic = () => {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) return;
    if (listening && recRef.current) {
      recRef.current.stop();
      setListening(false);
      return;
    }
    if (loading || speaking) void interrupt();
    const rec = new SR();
    rec.lang = 'en-US';
    rec.interimResults = false;
    rec.onstart = () => setListening(true);
    rec.onend = rec.onerror = () => setListening(false);
    rec.onresult = (e: any) => {
      const t = e?.results?.[0]?.[0]?.transcript;
      if (t) void send(t);
    };
    recRef.current = rec;
    rec.start();
  };

  const endCall = async () => {
    stopSpeech();
    try {
      if (wsRef.current?.readyState === WebSocket.OPEN) wsRef.current.send(JSON.stringify({ type: 'end_call' }));
      else await api.endCall(callId);
    } catch { /* ignore */ }
    setInterrupts(0);
    setCallId(newCallId());
    setMessages([GREETING]);
    onClose();
  };

  const hasMic = typeof window !== 'undefined' && Boolean((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition);

  return (
    <div className="modal-backdrop">
      <div className="modal-sheet">
        <div style={{ padding: '14px 18px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid var(--border-hairline)' }}>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span className={`status-dot ${wsOpen ? 'ok' : 'warn'}`} />
              <span style={{ fontWeight: 600, fontSize: 14 }}>Voice Call Simulator</span>
              <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>{callId}</span>
              {interrupts > 0 && <span className="tag warn">{interrupts} barge-in</span>}
            </div>
            <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 2 }}>
              {wsOpen ? 'Streaming WebSocket active' : 'HTTP fallback'} · Send or click Interrupt anytime to barge in
            </div>
          </div>
          <div style={{ display: 'flex', gap: 4 }}>
            <button type="button" className="btn btn-ghost" style={{ padding: 6 }} onClick={() => { if (voiceOn) stopSpeech(); setVoiceOn((v) => !v); }}>
              {voiceOn ? <Volume2 size={16} /> : <VolumeX size={16} />}
            </button>
            <button className="btn btn-ghost" style={{ padding: 6 }} onClick={onClose} aria-label="Close"><X size={18} /></button>
          </div>
        </div>

        <div className="chat-scroll">
          {messages.map((m, i) => (
            <div key={i} className={`msg-bubble ${m.sender}`} style={m.interrupted ? { borderColor: 'var(--amber-border)', background: 'var(--amber-soft)' } : undefined}>
              <div>{m.text}</div>
              {m.sender === 'assistant' && (m.latencyMs !== undefined || m.sources?.length || m.auditTrail?.length) && (
                <div style={{ marginTop: 8, paddingTop: 6, borderTop: '1px solid var(--border-hairline)', fontSize: 11.5 }}>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                    {m.latencyMs !== undefined && <span className="mono" style={{ color: 'var(--ink-muted)' }}>{m.latencyMs} ms</span>}
                    {m.sources?.map((s, si) => <span key={si} className="tag">{s.type}: {s.title}</span>)}
                    {m.auditTrail && m.auditTrail.length > 0 && (
                      <button type="button" onClick={() => setExpanded(expanded === i ? null : i)} style={{ marginLeft: 'auto', background: 'none', border: 'none', cursor: 'pointer', color: 'var(--ink-secondary)', fontSize: 11.5, display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                        {expanded === i ? <ChevronDown size={13} /> : <ChevronRight size={13} />} Trace
                      </button>
                    )}
                  </div>
                  {expanded === i && m.auditTrail && (
                    <ul className="mono" style={{ marginTop: 6, paddingLeft: 16, fontSize: 11, color: 'var(--ink-secondary)', display: 'flex', flexDirection: 'column', gap: 3 }}>
                      {m.auditTrail.map((step, ti) => <li key={ti}>{step}</li>)}
                    </ul>
                  )}
                </div>
              )}
            </div>
          ))}
          {loading && <div className="msg-bubble assistant" style={{ color: 'var(--ink-muted)', fontStyle: 'italic' }}>Checking calendar &amp; messages…</div>}
        </div>

        <div style={{ padding: '10px 16px 0', borderTop: '1px solid var(--border-hairline)', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {SAMPLES.map((s) => (
            <button key={s} type="button" className="tag" onClick={() => void send(s)}>{s}</button>
          ))}
        </div>

        <form className="call-form" onSubmit={(e) => { e.preventDefault(); void send(input); }} style={{ padding: '12px 16px 16px', display: 'flex', gap: 8 }}>
          <input type="text" className="input" style={{ flex: 1, height: 38 }} placeholder={loading || speaking ? 'Type to interrupt mid-turn…' : 'Ask as a caller…'} value={input} onChange={(e) => setInput(e.target.value)} />
          {hasMic && (
            <button type="button" className={`btn ${listening ? 'btn-danger' : 'btn-secondary'}`} onClick={toggleMic}>
              {listening ? <MicOff size={15} /> : <Mic size={15} />}
            </button>
          )}
          {(loading || speaking) && (
            <button type="button" className="btn btn-secondary" onClick={() => void interrupt()}>
              <Hand size={15} /><span>Interrupt</span>
            </button>
          )}
          <button type="submit" className="btn btn-primary" disabled={!input.trim()}><Send size={15} /></button>
          <button type="button" className="btn btn-danger" onClick={() => void endCall()}><PhoneOff size={15} /><span>End</span></button>
        </form>
      </div>
    </div>
  );
};
