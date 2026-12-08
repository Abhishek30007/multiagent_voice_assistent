import React, { useState } from 'react';
import { ChevronDown, ChevronRight, PhoneOff, Send, X } from 'lucide-react';
import { api } from '../services/api';

interface VoiceTesterModalProps {
  isOpen: boolean;
  onClose: () => void;
}

interface ChatMessage {
  sender: 'user' | 'assistant';
  text: string;
  latencyMs?: number;
  sources?: Array<{ type: string; id: string; title: string }>;
  auditTrail?: string[];
}

const SAMPLE_PROMPTS = [
  'Is Abhishek free tomorrow at 4 PM?',
  'When is his next event on the calendar?',
  'Any recent job or assessment emails?',
  'What is his bank password?',
];

export const VoiceTesterModal: React.FC<VoiceTesterModalProps> = ({ isOpen, onClose }) => {
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      sender: 'assistant',
      text: "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?",
    },
  ]);
  const [inputText, setInputText] = useState('');
  const [loading, setLoading] = useState(false);
  const [expandedIdx, setExpandedIdx] = useState<number | null>(null);
  const [callId, setCallId] = useState(() => `call_${Math.random().toString(36).substring(2, 9)}`);

  if (!isOpen) return null;

  const sendQuery = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    setInputText('');
    setMessages((prev) => [...prev, { sender: 'user', text: trimmed }]);
    setLoading(true);

    try {
      const data = await api.simulateVoiceTurn(trimmed, callId);
      setMessages((prev) => [
        ...prev,
        {
          sender: 'assistant',
          text: data.response_text,
          latencyMs: data.latency_ms,
          sources: data.evidence_used,
          auditTrail: data.audit_trail,
        },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          sender: 'assistant',
          text: err instanceof Error ? `Error: ${err.message}` : 'Connection error. Please try again.',
        },
      ]);
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void sendQuery(inputText);
  };

  const handleEnd = async () => {
    try {
      await api.endCall(callId);
    } catch {
      // ignore if no turns were processed
    }
    setCallId(`call_${Math.random().toString(36).substring(2, 9)}`);
    setMessages([
      {
        sender: 'assistant',
        text: "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?",
      },
    ]);
    onClose();
  };

  return (
    <div className="modal-backdrop">
      <div className="modal-sheet">
        <div
          style={{
            padding: '14px 18px',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            borderBottom: '1px solid var(--border-hairline)',
          }}
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="status-dot ok" />
              <span style={{ fontWeight: 600, fontSize: 14 }}>Voice Call Simulator</span>
              <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                {callId}
              </span>
            </div>
            <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 2 }}>
              Runs the LangGraph pipeline against synced Gmail &amp; Calendar records
            </div>
          </div>
          <button className="btn btn-ghost" onClick={onClose} style={{ padding: 6 }} aria-label="Close">
            <X size={18} />
          </button>
        </div>

        <div className="chat-scroll">
          {messages.map((m, idx) => (
            <div key={idx} className={`msg-bubble ${m.sender}`}>
              <div>{m.text}</div>

              {m.sender === 'assistant' && (m.latencyMs !== undefined || (m.sources && m.sources.length > 0) || (m.auditTrail && m.auditTrail.length > 0)) && (
                <div style={{ marginTop: 8, paddingTop: 6, borderTop: '1px solid var(--border-hairline)', fontSize: 11.5 }}>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                    {m.latencyMs !== undefined && (
                      <span className="mono" style={{ color: 'var(--ink-muted)' }}>
                        {m.latencyMs} ms
                      </span>
                    )}
                    {m.sources?.map((s, sIdx) => (
                      <span key={sIdx} className="tag">
                        {s.type}: {s.title}
                      </span>
                    ))}
                    {m.auditTrail && m.auditTrail.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setExpandedIdx(expandedIdx === idx ? null : idx)}
                        style={{
                          marginLeft: 'auto',
                          background: 'none',
                          border: 'none',
                          cursor: 'pointer',
                          color: 'var(--ink-secondary)',
                          fontSize: 11.5,
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 3,
                        }}
                      >
                        {expandedIdx === idx ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                        Trace
                      </button>
                    )}
                  </div>

                  {expandedIdx === idx && m.auditTrail && (
                    <ul
                      className="mono"
                      style={{
                        marginTop: 6,
                        paddingLeft: 16,
                        fontSize: 11,
                        color: 'var(--ink-secondary)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 3,
                      }}
                    >
                      {m.auditTrail.map((step, tIdx) => (
                        <li key={tIdx}>{step}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          ))}

          {loading && (
            <div className="msg-bubble assistant" style={{ color: 'var(--ink-muted)', fontStyle: 'italic' }}>
              Checking calendar &amp; messages…
            </div>
          )}
        </div>

        <div
          style={{
            padding: '10px 16px 0',
            borderTop: '1px solid var(--border-hairline)',
            display: 'flex',
            gap: 6,
            flexWrap: 'wrap',
          }}
        >
          {SAMPLE_PROMPTS.map((prompt) => (
            <button
              key={prompt}
              type="button"
              className="tag"
              style={{ cursor: 'pointer' }}
              disabled={loading}
              onClick={() => void sendQuery(prompt)}
            >
              {prompt}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} style={{ padding: '12px 16px 16px', display: 'flex', gap: 8 }}>
          <input
            type="text"
            className="input"
            placeholder="Ask as a caller…"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            style={{ flex: 1, height: 38 }}
          />
          <button type="submit" className="btn btn-primary" disabled={loading || !inputText.trim()}>
            <Send size={15} />
          </button>
          <button type="button" className="btn btn-danger" onClick={handleEnd} title="Save & end simulated call">
            <PhoneOff size={15} />
            <span>End</span>
          </button>
        </form>
      </div>
    </div>
  );
};
