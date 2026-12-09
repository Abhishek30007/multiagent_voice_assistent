import React, { useEffect, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Hand,
  Mic,
  MicOff,
  PhoneOff,
  Send,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { api } from '../services/api';

interface VoiceTesterModalProps {
  isOpen: boolean;
  onClose: () => void;
}

interface ChatMessage {
  sender: 'user' | 'assistant';
  text: string;
  interrupted?: boolean;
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
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [voiceEnabled, setVoiceEnabled] = useState(true);
  const [listening, setListening] = useState(false);
  const [interruptionCount, setInterruptionCount] = useState(0);
  const [wsConnected, setWsConnected] = useState(false);
  const [expandedIdx, setExpandedIdx] = useState<number | null>(null);
  const [callId, setCallId] = useState(() => `call_${Math.random().toString(36).substring(2, 9)}`);

  const wsRef = useRef<WebSocket | null>(null);
  const spokenPrefixRef = useRef<string>('');
  const activeFullTextRef = useRef<string>('');
  const recognitionRef = useRef<any>(null);

  const stopSpeechAndGetPrefix = (): string | undefined => {
    if (typeof window !== 'undefined' && 'speechSynthesis' in window && window.speechSynthesis.speaking) {
      window.speechSynthesis.cancel();
      setIsSpeaking(false);
      const prefix = spokenPrefixRef.current.trim();
      if (prefix) return prefix;
      return activeFullTextRef.current.slice(0, 40).trim() || undefined;
    }
    setIsSpeaking(false);
    return undefined;
  };

  const speakResponse = (text: string) => {
    if (!voiceEnabled || typeof window === 'undefined' || !('speechSynthesis' in window)) {
      return;
    }
    window.speechSynthesis.cancel();
    spokenPrefixRef.current = '';
    activeFullTextRef.current = text;

    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.03;
    utterance.onstart = () => setIsSpeaking(true);
    utterance.onboundary = (ev) => {
      if (typeof ev.charIndex === 'number') {
        spokenPrefixRef.current = text.slice(0, ev.charIndex + (ev.charLength || 0));
      }
    };
    utterance.onend = () => {
      setIsSpeaking(false);
      spokenPrefixRef.current = '';
      activeFullTextRef.current = '';
    };
    utterance.onerror = () => {
      setIsSpeaking(false);
    };
    window.speechSynthesis.speak(utterance);
  };

  const markLastAssistantInterrupted = (spokenPrefix?: string) => {
    setMessages((prev) => {
      const next = [...prev];
      for (let i = next.length - 1; i >= 0; i--) {
        if (next[i].sender === 'assistant') {
          const base = spokenPrefix && spokenPrefix.length > 0 ? spokenPrefix : next[i].text.replace(/\s*\[interrupted\]$/, '');
          next[i] = {
            ...next[i],
            text: `${base} [interrupted]`,
            interrupted: true,
          };
          break;
        }
      }
      return next;
    });
  };

  useEffect(() => {
    if (!isOpen) return;

    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${proto}//${window.location.host}/api/v1/voice/ws/${encodeURIComponent(callId)}`;
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => setWsConnected(true);
    ws.onclose = () => setWsConnected(false);
    ws.onerror = () => setWsConnected(false);

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'interrupted') {
          setLoading(false);
          if (typeof msg.interruption_count === 'number') {
            setInterruptionCount(msg.interruption_count);
          }
        } else if (msg.type === 'response') {
          setLoading(false);
          if (typeof msg.interruption_count === 'number') {
            setInterruptionCount(msg.interruption_count);
          }
          setMessages((prev) => [
            ...prev,
            {
              sender: 'assistant',
              text: msg.response_text,
              latencyMs: msg.latency_ms,
              sources: msg.evidence_used,
              auditTrail: msg.audit_trail,
            },
          ]);
          speakResponse(msg.response_text);
        } else if (msg.type === 'error') {
          setLoading(false);
          setMessages((prev) => [
            ...prev,
            { sender: 'assistant', text: `Error: ${msg.message || 'Voice turn failed'}` },
          ]);
        }
      } catch {
        // ignore malformed frames
      }
    };

    return () => {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
      if (recognitionRef.current) {
        try {
          recognitionRef.current.stop();
        } catch {
          // ignore
        }
      }
      ws.close();
      wsRef.current = null;
      setWsConnected(false);
      setIsSpeaking(false);
      setListening(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, callId]);

  if (!isOpen) return null;

  const handleInterrupt = async () => {
    const spokenPrefix = stopSpeechAndGetPrefix();
    const wasBusy = loading || Boolean(spokenPrefix);
    if (!wasBusy) return;

    setLoading(false);
    if (spokenPrefix) {
      markLastAssistantInterrupted(spokenPrefix);
    }

    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: 'barge_in',
          spoken_text: spokenPrefix,
        })
      );
    } else {
      try {
        const res = await api.triggerBargeIn(callId, spokenPrefix);
        setInterruptionCount(res.interruption_count);
      } catch {
        // ignore
      }
    }
  };

  const sendQuery = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;

    // Barge-in automatically if assistant is speaking or generating
    const spokenPrefix = stopSpeechAndGetPrefix();
    const wasInterrupted = loading || Boolean(spokenPrefix);
    if (spokenPrefix) {
      markLastAssistantInterrupted(spokenPrefix);
    }

    setInputText('');
    setMessages((prev) => [...prev, { sender: 'user', text: trimmed }]);
    setLoading(true);

    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: 'utterance',
          text: trimmed,
          spoken_text: wasInterrupted ? spokenPrefix : undefined,
        })
      );
      return;
    }

    try {
      if (wasInterrupted && !spokenPrefix) {
        await api.triggerBargeIn(callId);
      }
      const data = await api.simulateVoiceTurn(trimmed, callId);
      if (data.interrupted) return;
      if (typeof data.interruption_count === 'number') {
        setInterruptionCount(data.interruption_count);
      }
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
      speakResponse(data.response_text);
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

  const toggleMic = () => {
    const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec) return;

    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }

    // Speaking into mic immediately barges in on active assistant output
    if (loading || isSpeaking) {
      void handleInterrupt();
    }

    const rec = new SpeechRec();
    rec.lang = 'en-US';
    rec.interimResults = false;
    rec.onstart = () => setListening(true);
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    rec.onresult = (ev: any) => {
      const transcript = ev?.results?.[0]?.[0]?.transcript;
      if (transcript) {
        void sendQuery(transcript);
      }
    };
    recognitionRef.current = rec;
    rec.start();
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void sendQuery(inputText);
  };

  const handleEnd = async () => {
    stopSpeechAndGetPrefix();
    try {
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'end_call' }));
      } else {
        await api.endCall(callId);
      }
    } catch {
      // ignore if no turns were processed
    }
    setInterruptionCount(0);
    setCallId(`call_${Math.random().toString(36).substring(2, 9)}`);
    setMessages([
      {
        sender: 'assistant',
        text: "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?",
      },
    ]);
    onClose();
  };

  const hasSpeechRec =
    typeof window !== 'undefined' &&
    Boolean((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition);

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
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span className={`status-dot ${wsConnected ? 'ok' : 'warn'}`} />
              <span style={{ fontWeight: 600, fontSize: 14 }}>Voice Call Simulator</span>
              <span className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                {callId}
              </span>
              {interruptionCount > 0 && (
                <span className="tag warn">{interruptionCount} barge-in</span>
              )}
            </div>
            <div style={{ fontSize: 12, color: 'var(--ink-muted)', marginTop: 2 }}>
              {wsConnected ? 'Streaming WebSocket active' : 'HTTP fallback'} · Send or click Interrupt anytime to barge in
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => {
                if (voiceEnabled) stopSpeechAndGetPrefix();
                setVoiceEnabled((v) => !v);
              }}
              style={{ padding: 6 }}
              title={voiceEnabled ? 'Mute spoken playback' : 'Enable spoken playback'}
            >
              {voiceEnabled ? <Volume2 size={16} /> : <VolumeX size={16} />}
            </button>
            <button className="btn btn-ghost" onClick={onClose} style={{ padding: 6 }} aria-label="Close">
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="chat-scroll">
          {messages.map((m, idx) => (
            <div
              key={idx}
              className={`msg-bubble ${m.sender}`}
              style={m.interrupted ? { borderColor: '#ebd09e', background: 'var(--amber-soft)' } : undefined}
            >
              <div>{m.text}</div>

              {m.sender === 'assistant' &&
                (m.latencyMs !== undefined ||
                  (m.sources && m.sources.length > 0) ||
                  (m.auditTrail && m.auditTrail.length > 0)) && (
                  <div
                    style={{
                      marginTop: 8,
                      paddingTop: 6,
                      borderTop: '1px solid var(--border-hairline)',
                      fontSize: 11.5,
                    }}
                  >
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
              Checking calendar &amp; messages… (type or click Interrupt to barge in)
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
            placeholder={loading || isSpeaking ? 'Type to interrupt mid-turn…' : 'Ask as a caller…'}
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            style={{ flex: 1, height: 38 }}
          />
          {hasSpeechRec && (
            <button
              type="button"
              className={`btn ${listening ? 'btn-danger' : 'btn-secondary'}`}
              onClick={toggleMic}
              title={listening ? 'Stop mic' : 'Speak (interrupts assistant if talking)'}
            >
              {listening ? <MicOff size={15} /> : <Mic size={15} />}
            </button>
          )}
          {(loading || isSpeaking) && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void handleInterrupt()}
              title="Barge in and stop current response"
            >
              <Hand size={15} />
              <span>Interrupt</span>
            </button>
          )}
          <button type="submit" className="btn btn-primary" disabled={!inputText.trim()}>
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
