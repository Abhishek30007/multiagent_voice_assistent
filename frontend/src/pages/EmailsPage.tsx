import React, { useCallback, useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { api } from '../services/api';
import { EmailMessage } from '../types';

const CATEGORIES = ['', 'Assessment', 'Interview', 'Career', 'Finance', 'Meeting', 'General'];

function decodeHtmlEntities(text?: string | null): string {
  if (!text) return '';
  const textarea = document.createElement('textarea');
  textarea.innerHTML = text;
  return textarea.value;
}

export const EmailsPage: React.FC = () => {
  const [emails, setEmails] = useState<EmailMessage[]>([]);
  const [category, setCategory] = useState<string>('');
  const [search, setSearch] = useState<string>('');
  const [page, setPage] = useState<number>(1);
  const [totalPages, setTotalPages] = useState<number>(1);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const loadEmails = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.getEmails(page, category, search, 20);
      setEmails(data.items);
      setTotal(data.total);
      setTotalPages(data.total_pages || 1);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [page, category, search]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadEmails();
    }, 180);
    return () => clearTimeout(timer);
  }, [loadEmails]);

  const handleCategoryChange = (cat: string) => {
    setCategory(cat);
    setPage(1);
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Inbox Archive</h1>
          <p className="page-subtitle">
            {total} messages available to the Gmail retrieval agent
          </p>
        </div>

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
            placeholder="Search subject, sender, snippet…"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            style={{ paddingLeft: 30, width: 250 }}
          />
        </div>
      </div>

      <div className="tab-strip">
        {CATEGORIES.map((c) => (
          <button
            key={c || 'all'}
            className={`tab-btn ${category === c ? 'active' : ''}`}
            onClick={() => handleCategoryChange(c)}
          >
            {c || 'All'}
          </button>
        ))}
      </div>

      <div className="panel" style={{ padding: 0, overflowX: 'auto' }}>
        <table className="ledger">
          <thead>
            <tr>
              <th style={{ width: '24%' }}>Sender</th>
              <th>Subject &amp; Excerpt</th>
              <th style={{ width: '13%' }}>Category</th>
              <th style={{ width: '14%' }}>Received</th>
            </tr>
          </thead>
          <tbody>
            {emails.length === 0 ? (
              <tr>
                <td colSpan={4} style={{ textAlign: 'center', padding: 32, color: 'var(--ink-muted)' }}>
                  {loading ? 'Loading messages…' : 'No emails match this filter.'}
                </td>
              </tr>
            ) : (
              emails.map((m) => {
                const isExpanded = selectedId === m.id;
                return (
                  <tr
                    key={m.id}
                    onClick={() => setSelectedId(isExpanded ? null : m.id)}
                    style={{ cursor: 'pointer' }}
                  >
                    <td>
                      <div style={{ fontWeight: 500, color: 'var(--ink-primary)' }}>
                        {m.sender_name || m.sender_email}
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                        {m.sender_email}
                      </div>
                    </td>
                    <td>
                      <div style={{ fontWeight: 600, color: 'var(--ink-primary)' }}>
                        {decodeHtmlEntities(m.subject) || '(No subject)'}
                      </div>
                      <div
                        style={{
                          fontSize: 12.5,
                          color: 'var(--ink-secondary)',
                          marginTop: 3,
                          display: isExpanded ? 'block' : '-webkit-box',
                          WebkitLineClamp: isExpanded ? undefined : 2,
                          WebkitBoxOrient: 'vertical',
                          overflow: 'hidden',
                        }}
                      >
                        {decodeHtmlEntities(m.snippet)}
                      </div>
                    </td>
                    <td>
                      <span className="tag">{m.category || 'General'}</span>
                    </td>
                    <td className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)', whiteSpace: 'nowrap' }}>
                      {new Date(m.received_at).toLocaleDateString(undefined, {
                        month: 'short',
                        day: 'numeric',
                        year: 'numeric',
                      })}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 14 }}>
          <span className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
            Page {page} of {totalPages}
          </span>
          <div style={{ display: 'flex', gap: 6 }}>
            <button
              className="btn btn-secondary"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              <ChevronLeft size={14} />
              <span>Prev</span>
            </button>
            <button
              className="btn btn-secondary"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              <span>Next</span>
              <ChevronRight size={14} />
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
