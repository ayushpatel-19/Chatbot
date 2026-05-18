/**
 * ResultRenderer v4
 *
 * Key changes vs v3:
 *  - smart_disambiguation: suggestions are now multi-select toggle chips
 *    (not single-fire buttons). User picks any combination, hits Apply.
 *    Calls /api/query/refine_person with structured {filter_type, filter_value}[]
 *    — no more broken "who is JOHN [LastName]" NLP queries.
 *  - disambiguation_required (column picker): shows U3 interp_type badges
 *    and confidence bars when upgrade==="U3"
 *  - Everything else unchanged from v3.
 */
import React, { useState } from 'react'
import api from '../services/api'

// Simple markdown renderer — no external deps needed
function MarkdownText({ text }) {
  if (!text) return null
  const lines = text.split('\n')
  return (
    <div style={{ lineHeight: 1.7 }}>
      {lines.map((line, i) => {
        if (line.startsWith('### ')) {
          const content = line.slice(4)
          const isWinner = content.includes('\u{1F3C6}') || content.includes('Global Winner')
          return (
            <div key={i} style={{
              marginTop: i > 0 ? '1.2rem' : 0, marginBottom: '0.5rem',
              paddingBottom: '0.3rem', borderBottom: '1px solid var(--glass-border)',
              color: isWinner ? 'var(--accent-teal, #38bdf8)' : 'var(--text-secondary)',
              fontWeight: '600', fontSize: '0.85rem',
              textTransform: 'uppercase', letterSpacing: '0.04em',
            }}>
              <InlineMD text={content} />
            </div>
          )
        }
        if (line.trim() === '') return <div key={i} style={{ height: '0.4rem' }} />
        return (
          <div key={i} style={{ fontSize: '0.9rem', color: 'var(--text-primary)', marginBottom: '0.2rem' }}>
            <InlineMD text={line} />
          </div>
        )
      })}
    </div>
  )
}

function InlineMD({ text }) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/)
  return (
    <>
      {parts.map((p, i) => {
        if (p.startsWith('**') && p.endsWith('**'))
          return <strong key={i} style={{ fontWeight: '600' }}>{p.slice(2,-2)}</strong>
        if (p.startsWith('`') && p.endsWith('`'))
          return <code key={i} style={{ background: 'rgba(255,255,255,0.08)', padding: '0.1em 0.3em', borderRadius: '3px', fontSize: '0.85em' }}>{p.slice(1,-1)}</code>
        return <span key={i}>{p}</span>
      })}
    </>
  )
}

function ResultRenderer({ type, result, onRecordSelect, onAskQuery, onDisambiguationChoice, onFeedback }) {
  const [insight, setInsight] = useState(null)
  const [loadingInsight, setLoadingInsight] = useState(false)
  if (!result) return <p style={{ color: 'var(--text-secondary)' }}>Ask me anything about your data.</p>

  const rt = type || result.type

  // ── MULTI-SOURCE ───────────────────────────────────────────────
  if (rt === 'multi_source') {
    // If results array is empty/missing, fall back to the pre-built formatted_answer
    if (!result.results?.length && result.formatted_answer) {
      return (
        <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>
          {result.formatted_answer}
        </div>
      )
    }
    return (
      <div>
        <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem', marginBottom: '0.75rem' }}>
          {result.message}
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
          {result.results?.map((r, i) => (
            <div key={i} style={{
              display: 'flex', justifyContent: 'space-between', alignItems: 'center',
              padding: '0.875rem 1rem',
              background: 'rgba(255,255,255,0.04)',
              border: '1px solid var(--glass-border)',
              borderRadius: '8px',
            }}>
              <div>
                <div style={{ fontWeight: '600', marginBottom: '0.2rem' }}>{r.label || r.source}</div>
                <div style={{ fontSize: '0.8rem', color: 'var(--text-tertiary)' }}>
                  {r.rows?.toLocaleString()} rows
                  {r.tags?.tag_year ? ` · ${r.tags.tag_year}` : ''}
                  {r.tags?.tag_scope ? ` · ${r.tags.tag_scope}` : ''}
                </div>
              </div>
              <div style={{ fontSize: '1.6rem', fontWeight: '700', color: 'var(--primary-light, #818cf8)' }}>
                {r.formatted || r.value?.toLocaleString?.() || String(r.value ?? '')}
              </div>
            </div>
          ))}
        </div>
        {/* ✅ GRAND TOTAL ADDED HERE */}
        {result.grand_total != null && (
          <div style={{
            marginTop: '0.75rem',
            padding: '0.75rem 1rem',
            background: 'rgba(99,102,241,0.1)',
            borderRadius: '8px',
            fontWeight: 700,
            fontSize: '1.1rem',
            color: 'var(--primary)'
          }}>
            Combined Total: {Number(result.grand_total).toLocaleString(undefined, {
              maximumFractionDigits: 2
            })}
          </div>
        )}
      </div>
    )
  }

  // ── COUNT ──────────────────────────────────────────────────────
  if (rt === 'count') {
    const count = result.count ?? result.value ?? 0
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{ fontSize: '2.5rem', fontWeight: '700', color: 'var(--accent-teal, #38bdf8)', lineHeight: 1.1, marginBottom: '0.35rem' }}>
          {Number(count).toLocaleString()}
        </div>
        <div style={{ color: 'var(--text-secondary)', fontSize: '0.95rem' }}>
          {result.description || result.formatted_answer || 'records'}
        </div>
        {result.source_used && (
          <div style={{ marginTop: '0.3rem', fontSize: '0.75rem', color: 'var(--text-tertiary)' }}>
            Source: {result.source_used}
          </div>
        )}
      </div>
    )
  }

  // ── SCALAR (date range counts) ─────────────────────────────
  if (rt === 'scalar') {
    const val = result.value ?? result.count ?? 0
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{ fontSize: '2.5rem', fontWeight: '700', color: 'var(--accent-teal, #38bdf8)', lineHeight: 1.1, marginBottom: '0.35rem' }}>
          {typeof val === 'number' ? Number(val).toLocaleString() : val}
        </div>
        <div style={{ color: 'var(--text-secondary)', fontSize: '0.95rem' }}>
          {result.formatted_answer || result.response || ''}
        </div>
        {result.filter_applied && (
          <div style={{ marginTop: '0.3rem', fontSize: '0.75rem', color: 'var(--text-tertiary)' }}>
            Filter: {result.filter_applied}
          </div>
        )}
      </div>
    )
  }

  // ── BREAKDOWN (AI engine: groupby results, dicts) ──────────────
  if (rt === 'breakdown') {
    const items = result.data || Object.entries(result.breakdown || {}).map(([k,v]) => ({Category: k, Value: v}))
    const total = result.total

    // Helper to safely render any value as string
    const safeStr = (v) => {
      if (v == null) return '—'
      if (typeof v === 'object') return Array.isArray(v) ? v.join(', ') : JSON.stringify(v)
      if (typeof v === 'number') return Number(v).toLocaleString()
      return String(v)
    }

    return (
      <div style={{ padding: '0.25rem 0' }}>
        {items.map((row, i) => (
          <div key={i} style={{
            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
            padding: '0.45rem 0.75rem',
            background: i % 2 === 0 ? 'rgba(255,255,255,0.03)' : 'rgba(255,255,255,0.005)',
            borderBottom: '1px solid rgba(255,255,255,0.06)'
          }}>
            <span style={{ color: 'var(--text-secondary)', fontSize: '0.9rem' }}>{row.Category ?? row.category ?? safeStr(Object.values(row)[0])}</span>
            <span style={{ fontWeight: '700', color: 'var(--accent-teal, #38bdf8)', fontSize: '1.05rem' }}>
              {safeStr(row.Value ?? row.value ?? Object.values(row)[1])}
            </span>
          </div>
        ))}
        {total != null && (
          <div style={{ marginTop: '0.5rem', fontSize: '0.88rem', color: 'var(--text-tertiary)', textAlign: 'right' }}>
            Total: <strong style={{ color: 'var(--text-primary)' }}>{typeof total === 'number' ? Number(total).toLocaleString() : total}</strong>
          </div>
        )}
      </div>
    )
  }

  // ── TABLE (AI engine: multi-row DataFrames) ────────────────────
  if (rt === 'table') {
    const rows = result.data || []
    const cols = result.columns || (rows[0] ? Object.keys(rows[0]) : [])
    if (!rows.length) return <div style={{ color: 'var(--text-secondary)' }}>No records found.</div>
    return (
      <div style={{ overflowX: 'auto' }}>
        <div style={{ fontSize: '0.8rem', color: 'var(--text-tertiary)', marginBottom: '0.4rem' }}>
          {result.total_count || rows.length} records
        </div>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.85rem' }}>
          <thead>
            <tr>
              {cols.map(c => (
                <th key={c} style={{ padding: '0.4rem 0.6rem', textAlign: 'left', borderBottom: '1px solid var(--glass-border)', color: 'var(--text-tertiary)', fontWeight: '600', whiteSpace: 'nowrap' }}>
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 50).map((row, i) => (
              <tr key={i} style={{ borderBottom: '1px solid rgba(255,255,255,0.04)' }}
                  onMouseEnter={e => e.currentTarget.style.background = 'rgba(255,255,255,0.04)'}
                  onMouseLeave={e => e.currentTarget.style.background = 'transparent'}>
                {cols.map(c => (
                  <td key={c} style={{ padding: '0.35rem 0.6rem', color: 'var(--text-primary)', maxWidth: '200px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {row[c] == null ? '—' : String(row[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }

  // ── LIST (AI engine: arrays of items) ─────────────────────────
  if (rt === 'list') {
    const items = result.data || []
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{ fontSize: '0.8rem', color: 'var(--text-tertiary)', marginBottom: '0.4rem' }}>{result.response}</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.2rem' }}>
          {items.map((item, i) => (
            <div key={i} style={{ padding: '0.3rem 0.6rem', background: 'rgba(255,255,255,0.03)', borderRadius: '4px', fontSize: '0.88rem', color: 'var(--text-primary)' }}>
              {typeof item === 'object' ? JSON.stringify(item) : String(item)}
            </div>
          ))}
        </div>
      </div>
    )
  }

  // ── ANSWER (AI engine: formatted markdown answer) ──────────────
  if (rt === 'answer') {
    const text = result.formatted_answer || result.response || ''
    const isMultiSource = text.includes('### ') || text.includes('Grand Total')
    if (isMultiSource) {
      return (
        <div style={{ padding: '0.25rem 0' }}>
          <MarkdownText text={text} />
        </div>
      )
    }
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{ fontSize: '1.3rem', fontWeight: '600', color: 'var(--text-primary)', lineHeight: 1.4 }}>
          <InlineMD text={text} />
        </div>
      </div>
    )
  }

  // ── RECORD (AI engine: single row result) ─────────────────────
  if (rt === 'record') {
    const record = result.record || {}
    const text = result.formatted_answer || result.response || ''
    if (Object.keys(record).length > 0) {
      const entries = Object.entries(record).filter(([k, v]) => v != null && String(v) !== 'null' && !k.startsWith('_'))
      return (
        <div style={{ padding: '0.25rem 0' }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: '0.75rem 1.5rem' }}>
            {entries.map(([k, v]) => (
              <div key={k} style={{ display: 'flex', flexDirection: 'column', gap: '0.2rem' }}>
                <span style={{ fontSize: '0.7rem', color: 'var(--text-tertiary)', textTransform: 'uppercase', letterSpacing: '0.05em', fontWeight: '600' }}>{k}</span>
                <span style={{ fontSize: '0.9rem', color: 'var(--text-primary)', fontWeight: '500' }}>{String(v)}</span>
              </div>
            ))}
          </div>
        </div>
      )
    }
    return (
      <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.65, color: 'var(--text-primary)', fontSize: '0.9rem' }}>
        {text}
      </div>
    )
  }

  // ── MULTI COUNT (dual group: male and female) ──────────────
  if (rt === 'multi_count') {
    return (
      <div style={{ padding: '0.25rem 0' }}>
        {result.groups?.map((g, i) => (
          <div key={i} style={{ display: 'flex', justifyContent: 'space-between', padding: '0.5rem 0.75rem', background: 'rgba(255,255,255,0.04)', border: '1px solid var(--glass-border)', borderRadius: '8px', marginBottom: '0.35rem' }}>
            <span style={{ color: 'var(--text-secondary)', fontSize: '0.9rem' }}>{g.label}</span>
            <span style={{ fontWeight: '700', color: 'var(--accent-teal, #38bdf8)', fontSize: '1.1rem' }}>{Number(g.count).toLocaleString()}</span>
          </div>
        ))}
        {result.total != null && (
          <div style={{ marginTop: '0.4rem', fontSize: '0.85rem', color: 'var(--text-tertiary)' }}>
            Combined total: <strong>{Number(result.total).toLocaleString()}</strong>
          </div>
        )}
      </div>
    )
  }

  // ── MULTI SOURCE COUNT ─────────────────────────────────────
  if (rt === 'multi_source_count') {
    return (
      <div style={{ padding: '0.25rem 0' }}>
        {result.per_source?.map((p, i) => (
          <div key={i} style={{ display: 'flex', justifyContent: 'space-between', padding: '0.5rem 0.75rem', background: 'rgba(255,255,255,0.04)', border: '1px solid var(--glass-border)', borderRadius: '8px', marginBottom: '0.35rem' }}>
            <span style={{ color: 'var(--text-secondary)', fontSize: '0.9rem' }}>{p.source}</span>
            <span style={{ fontWeight: '700', color: 'var(--accent-teal, #38bdf8)', fontSize: '1.1rem' }}>{Number(p.count).toLocaleString()}</span>
          </div>
        ))}
        {result.count != null && (
          <div style={{ marginTop: '0.4rem', fontSize: '0.85rem', color: 'var(--text-tertiary)' }}>
            Total: <strong>{Number(result.count).toLocaleString()}</strong>
          </div>
        )}
      </div>
    )
  }
  // ── ANALYTICS ──────────────────────────────────────────────────
  if (rt === 'analytics') {
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{ fontSize: '2.5rem', fontWeight: '700', color: 'var(--primary-light, #818cf8)', lineHeight: 1.1, marginBottom: '0.35rem' }}>
          {result.formatted_answer || String(result.value ?? '')}
        </div>
        <div style={{ color: 'var(--text-secondary)', fontSize: '0.95rem' }}>{result.description}</div>
        {result.column_used && (
          <div style={{ marginTop: '0.3rem', fontSize: '0.8rem', color: 'var(--text-tertiary)' }}>Column: {result.column_used}</div>
        )}
        {result.source_used && (
          <div style={{ fontSize: '0.75rem', color: 'var(--text-tertiary)' }}>Source: {result.source_used}</div>
        )}
      </div>
    )
  }

  // ── FIELD ANSWER ───────────────────────────────────────────────
  if (rt === 'field_answer') {
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{ fontSize: '0.8rem', color: 'var(--text-tertiary)', marginBottom: '0.2rem' }}>{result.field}</div>
        <div style={{ fontSize: '1.75rem', fontWeight: '700', color: 'var(--text-primary)' }}>{String(result.value ?? '')}</div>
      </div>
    )
  }

  // ── SMART DISAMBIGUATION — multi-select filter chips ───────────
  if (rt === 'smart_disambiguation') {
    return (
      <SmartDisambiguation
        result={result}
        onRecordSelect={onRecordSelect}
        onAskQuery={onAskQuery}
      />
    )
  }

  // ── DISAMBIGUATION REQUIRED (column picker) ────────────────────
  if (rt === 'disambiguation_required') {
    const isU3 = result.upgrade === 'U3'
    // Local state for which option is loading and whether one was chosen
    const [loadingIdx, setLoadingIdx] = React.useState(null)
    const [chosenIdx, setChosenIdx]   = React.useState(null)

    const handleChoice = async (opt, i) => {
      if (loadingIdx !== null || chosenIdx !== null) return  // already processing
      setLoadingIdx(i)
      try {
        await onDisambiguationChoice?.(opt, result)
        setChosenIdx(i)  // mark as chosen so other buttons grey out
      } catch (e) {
        console.error(e)
      } finally {
        setLoadingIdx(null)
      }
    }

    return (
      <div>
        <p style={{ fontWeight: '500', marginBottom: '0.6rem', color: 'var(--text-primary)' }}>{result.message}</p>
        <p style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', marginBottom: '0.75rem' }}>
          {chosenIdx !== null ? '✅ Selection received — answer shown below.' : result.instruction}
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
          {result.options?.map((opt, i) => {
            const isLoading = loadingIdx === i
            const isChosen  = chosenIdx  === i
            const isDisabled = (loadingIdx !== null || chosenIdx !== null) && !isLoading && !isChosen
            return (
              <button key={i}
                onClick={() => handleChoice(opt, i)}
                disabled={isDisabled}
                style={{
                  display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                  padding: '0.875rem 1rem',
                  background: isChosen  ? 'rgba(99,102,241,0.20)'
                            : isLoading ? 'rgba(99,102,241,0.15)'
                            : 'rgba(255,255,255,0.04)',
                  border: `1px solid ${isChosen || isLoading ? 'var(--primary)' : 'var(--glass-border)'}`,
                  borderRadius: '8px',
                  cursor: isDisabled ? 'not-allowed' : 'pointer',
                  textAlign: 'left',
                  color: isDisabled ? 'var(--text-tertiary)' : 'var(--text-primary)',
                  opacity: isDisabled ? 0.45 : 1,
                  transition: 'all 0.15s',
                }}
                onMouseEnter={e => {
                  if (!isDisabled && !isLoading && !isChosen) {
                    e.currentTarget.style.background = 'rgba(99,102,241,0.12)'
                    e.currentTarget.style.borderColor = 'var(--primary)'
                  }
                }}
                onMouseLeave={e => {
                  if (!isDisabled && !isLoading && !isChosen) {
                    e.currentTarget.style.background = 'rgba(255,255,255,0.04)'
                    e.currentTarget.style.borderColor = 'var(--glass-border)'
                  }
                }}
              >
                <div style={{ flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBottom: '0.2rem' }}>
                    {isU3 && opt.interp_type === 'value_filter' && (
                      <span style={{ fontSize: '0.7rem', padding: '0.1rem 0.4rem', background: 'rgba(16,185,129,0.15)', color: '#10b981', borderRadius: '4px' }}>📊 Value-filtered</span>
                    )}
                    {isU3 && opt.interp_type === 'column_match' && (
                      <span style={{ fontSize: '0.7rem', padding: '0.1rem 0.4rem', background: 'rgba(99,102,241,0.15)', color: '#818cf8', borderRadius: '4px' }}>📋 Direct column</span>
                    )}
                    <span style={{ fontWeight: '600' }}>{opt.label || opt.column}</span>
                  </div>
                  {isU3 && opt.u3_score != null && (
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBottom: '0.25rem' }}>
                      <div style={{ flex: 1, height: '3px', background: 'rgba(255,255,255,0.1)', borderRadius: '2px' }}>
                        <div style={{ width: `${Math.round(opt.u3_score * 100)}%`, height: '100%', background: 'var(--primary)', borderRadius: '2px' }} />
                      </div>
                      <span style={{ fontSize: '0.7rem', color: 'var(--text-tertiary)' }}>{Math.round(opt.u3_score * 100)}%</span>
                    </div>
                  )}
                  <div style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
                    {opt.description || `Sample: ${opt.preview}`}
                  </div>
                </div>
                <span style={{ color: 'var(--primary)', fontSize: '1.25rem', marginLeft: '0.75rem' }}>
                  {isLoading ? '⏳' : isChosen ? '✓' : '›'}
                </span>
              </button>
            )
          })}
        </div>
      </div>
    )
  }

  // ── SINGLE RECORD ──────────────────────────────────────────────
  if (rt === 'single_record') {
    const record  = result.record || {}

    const getInsights = async () => {
      try {
        setLoadingInsight(true)
        const resp = await api.post('/query/executive_summary', {
          record,
          source_name: result.source
        })
        setInsight(resp.data)
      } catch (e) {
        console.error('Insight error:', e)
      } finally {
        setLoadingInsight(false)
      }
    }

    const entries = Object.entries(record).filter(([k, v]) => !k.startsWith('_') && v != null && String(v) !== 'null' && String(v) !== 'NaT')

    // Group entries: identifiers first, then financials, then personal
    const idKeys    = new Set(['TransactionID','AccountID','ClientID','EmpID','ID','PKR','CustomerID','EmployeeID','MerchantID','DeviceID'])
    const dateKeys  = entries.filter(([k]) => /date|time|stamp|join|hire|born|open/i.test(k))
    const idEntries = entries.filter(([k]) => idKeys.has(k) || /ID|Id$/.test(k))
    const others    = entries.filter(([k]) => !idKeys.has(k) && !/ID|Id$/.test(k))

    return (
      <div>
        {/* Source badge */}
        {result.source && (
          <div style={{ fontSize: '0.72rem', color: 'var(--text-tertiary)', marginBottom: '0.875rem',
            textTransform: 'uppercase', letterSpacing: '0.07em', fontWeight: '600',
            display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
            <span style={{ width: '6px', height: '6px', borderRadius: '50%', background: 'var(--accent-teal, #38bdf8)', display: 'inline-block' }} />
            {result.source}
          </div>
        )}

        {/* Fields grid — auto-fill so it reflows at any width */}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(190px, 1fr))', gap: '0.875rem 1.75rem' }}>
          {entries.map(([key, val]) => (
            <div key={key} style={{ display: 'flex', flexDirection: 'column', gap: '0.2rem',
              borderBottom: '1px solid rgba(255,255,255,0.06)', paddingBottom: '0.5rem' }}>
              <span style={{ fontSize: '0.68rem', color: 'var(--text-tertiary)',
                textTransform: 'uppercase', letterSpacing: '0.06em', fontWeight: '600' }}>
                {key}
              </span>
              <span style={{ fontSize: '0.9rem', color: 'var(--text-primary)', fontWeight: '500', wordBreak: 'break-word' }}>
                {String(val ?? '—')}
              </span>
            </div>
          ))}
        </div>

        {/* Show Insights button */}
        <div style={{ marginTop: '1.25rem' }}>
          <button
            onClick={getInsights}
            style={{
              padding: '0.5rem 1.1rem',
              background: 'var(--primary)',
              border: 'none',
              borderRadius: '7px',
              color: 'white',
              cursor: 'pointer',
              fontWeight: '600',
              fontSize: '0.875rem',
            }}
          >
            {loadingInsight ? 'Generating…' : '✦ Show Insights'}
          </button>
          {insight && (
            <div style={{ marginTop: '1rem', padding: '0.875rem', border: '1px solid var(--glass-border)',
              borderRadius: '10px', background: 'rgba(99,102,241,0.05)' }}>
              <div style={{ fontWeight: '700', marginBottom: '0.35rem', color: 'var(--primary-light, #818cf8)' }}>{insight.persona}</div>
              <p style={{ margin: '0 0 0.35rem', color: 'var(--text-secondary)', fontSize: '0.9rem' }}>{insight.assessment}</p>
              <p style={{ margin: 0, fontSize: '0.875rem' }}><strong style={{ color: 'var(--text-primary)' }}>Action:</strong> {insight.action}</p>
            </div>
          )}
        </div>
      </div>
    )
  }

  // ── DISAMBIGUATION (list of records) ──────────────────────────
  if (rt === 'disambiguation') {
    const records = result.records || []
    return (
      <div>
        <p style={{ marginBottom: '0.75rem', color: 'var(--text-secondary)', fontSize: '0.9rem' }}>
          {result.message || `Found ${records.length} matches. Click to view:`}
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.35rem', maxHeight: '380px', overflowY: 'auto' }}>
          {records.slice(0, 25).map((rec, i) => {
            const entries = Object.entries(rec).filter(([k]) => !k.startsWith('_')).slice(0, 4)
            return (
              <button key={i}
                onClick={() => onRecordSelect?.(rec)}
                style={{
                  display: 'flex', gap: '1rem', alignItems: 'center',
                  padding: '0.6rem 0.875rem',
                  background: 'rgba(255,255,255,0.03)',
                  border: '1px solid var(--glass-border)',
                  borderRadius: '8px', cursor: 'pointer',
                  textAlign: 'left', color: 'var(--text-primary)', transition: 'all 0.15s',
                }}
                onMouseEnter={e => e.currentTarget.style.background = 'rgba(99,102,241,0.08)'}
                onMouseLeave={e => e.currentTarget.style.background = 'rgba(255,255,255,0.03)'}
              >
                {entries.map(([k, v]) => (
                  <div key={k} style={{ minWidth: '70px', flex: 1 }}>
                    <div style={{ fontSize: '0.68rem', color: 'var(--text-tertiary)' }}>{k}</div>
                    <div style={{ fontSize: '0.82rem', fontWeight: '500' }}>{String(v ?? '').substring(0, 22)}</div>
                  </div>
                ))}
                <span style={{ color: 'var(--primary)', flexShrink: 0 }}>›</span>
              </button>
            )
          })}
        </div>
        {result.total_found > 25 && (
          <p style={{ marginTop: '0.5rem', fontSize: '0.78rem', color: 'var(--text-tertiary)' }}>
            Showing 25 of {result.total_found}. Refine your search.
          </p>
        )}
      </div>
    )
  }

  // ── PROFITABILITY ──────────────────────────────────────────────
  if (rt === 'profitability') {
    const inProfit = result.in_profit
    const net = result.net ?? 0
    const sign = net >= 0 ? '+' : ''
    return (
      <div style={{ padding: '0.25rem 0' }}>
        <div style={{
          fontSize: '1.5rem', fontWeight: '700', marginBottom: '0.75rem',
          color: inProfit ? '#10b981' : '#ef4444'
        }}>
          {inProfit ? '✅ In Profit' : '❌ At a Loss'}
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.35rem', marginBottom: '0.5rem' }}>
          {result.revenue != null && result.revenue !== 0 && (
            <div style={{ display: 'flex', justifyContent: 'space-between', padding: '0.5rem 0.75rem', background: 'rgba(16,185,129,0.08)', border: '1px solid rgba(16,185,129,0.2)', borderRadius: '8px' }}>
              <span style={{ color: 'var(--text-secondary)' }}>Total Revenue / Income</span>
              <span style={{ fontWeight: '700', color: '#10b981' }}>{Number(result.revenue).toLocaleString(undefined, {maximumFractionDigits: 2})}</span>
            </div>
          )}
          {result.expenses != null && result.expenses !== 0 && (
            <div style={{ display: 'flex', justifyContent: 'space-between', padding: '0.5rem 0.75rem', background: 'rgba(239,68,68,0.08)', border: '1px solid rgba(239,68,68,0.2)', borderRadius: '8px' }}>
              <span style={{ color: 'var(--text-secondary)' }}>Total Expenses / Costs</span>
              <span style={{ fontWeight: '700', color: '#ef4444' }}>{Number(result.expenses).toLocaleString(undefined, {maximumFractionDigits: 2})}</span>
            </div>
          )}
          <div style={{ display: 'flex', justifyContent: 'space-between', padding: '0.5rem 0.75rem', background: 'rgba(255,255,255,0.06)', border: '1px solid var(--glass-border)', borderRadius: '8px' }}>
            <span style={{ color: 'var(--text-secondary)', fontWeight: '600' }}>Net Position</span>
            <span style={{ fontWeight: '700', color: inProfit ? '#10b981' : '#ef4444' }}>{sign}{Number(net).toLocaleString(undefined, {maximumFractionDigits: 2})}</span>
          </div>
        </div>
        {result.formatted_answer && (
          <div style={{ whiteSpace: 'pre-wrap', fontSize: '0.82rem', color: 'var(--text-secondary)', marginTop: '0.5rem' }}>
            {result.formatted_answer}
          </div>
        )}
      </div>
    )
  }

  // ── NOT FOUND ──────────────────────────────────────────────────
  if (rt === 'not_found') {
    return (
      <div style={{ color: 'var(--text-secondary)', padding: '0.25rem 0' }}>
        🔍 {result.response || 'No records found. Try a different name or ID.'}
      </div>
    )
  }

  // ── ERROR ──────────────────────────────────────────────────────
  if (rt === 'error') {
    return (
      <div style={{ padding: '0.75rem', background: 'rgba(239,68,68,0.08)', border: '1px solid rgba(239,68,68,0.25)', borderRadius: '8px', color: '#f87171' }}>
        ❌ {result.response || 'An error occurred. Please try rephrasing.'}
      </div>
    )
  }

  // ── ANALYSIS (LLM reasoning over data) ────────────────────────
  if (rt === 'analysis') {
    const text    = result.response || result.formatted_answer || ''
    const rawData = result.raw_data  // may be array of records or a scalar

    return (
      <div>
        {/* If there's a structured raw_data, show it as a record or table above the analysis */}
        {rawData && typeof rawData === 'object' && !Array.isArray(rawData) && Object.keys(rawData).length > 0 && (
          <div style={{ marginBottom: '1rem', padding: '0.75rem', background: 'rgba(255,255,255,0.03)',
            border: '1px solid var(--glass-border)', borderRadius: '8px',
            display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: '0.75rem 1.25rem' }}>
          {Object.entries(rawData)
              .filter(([k, v]) => !k.startsWith('_') && v != null && String(v) !== 'null')
              .map(([k, v]) => (
                <div key={k} style={{ display: 'flex', flexDirection: 'column', gap: '0.15rem' }}>
                  <span style={{ fontSize: '0.68rem', color: 'var(--text-tertiary)', textTransform: 'uppercase', letterSpacing: '0.05em', fontWeight: '600' }}>{k}</span>
                  <span style={{ fontSize: '0.875rem', color: 'var(--text-primary)', fontWeight: '500' }}>
                    {typeof v === 'object' && v !== null
                      ? (Array.isArray(v) ? v.map(x => typeof x === 'object' ? JSON.stringify(x) : String(x)).join(', ') : JSON.stringify(v))
                      : String(v ?? '')}
                  </span>
                </div>
              ))}
          </div>
        )}
        {/* AI analysis text */}
        <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.7, color: 'var(--text-primary)', fontSize: '0.9rem' }}>
          {text}
        </div>
      </div>
    )
  }

  // ── GENERAL / LLM ──────────────────────────────────────────────
  const _rawText = result.response || result.formatted_answer || JSON.stringify(result, null, 2)
  // Sanitize [object Object] that can appear when backend serialized a nested structure into a string
  const _safeText = typeof _rawText === 'string'
    ? _rawText.replace(/\[object Object\](,\[object Object\])*/g, '[data]')
    : JSON.stringify(_rawText, null, 2)
  return (
    <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.65, color: 'var(--text-primary)' }}>
      {_safeText}
    </div>
  )
}


// ══════════════════════════════════════════════════════════════════
//  SmartDisambiguation — multi-select filter chips
// ══════════════════════════════════════════════════════════════════
function SmartDisambiguation({ result, onRecordSelect }) {
  // ── All hooks at the top — no conditional returns before these ────────────
  const [activeFilters, setActiveFilters] = useState([])
  const [refinedResult, setRefinedResult] = useState(null)
  const [loading, setLoading]             = useState(false)
  const [error, setError]                 = useState(null)

  const searchName  = result.search_name || ''
  const suggestions = result.suggestions || []
  const breakdown   = result.breakdown   || {}

  // Info chips from original breakdown
  const infoChips = []
  if (breakdown.gender)
    Object.entries(breakdown.gender).forEach(([g, c]) => infoChips.push(`${g}: ${c}`))
  if (breakdown.age_groups)
    Object.entries(breakdown.age_groups).forEach(([ag, c]) => { if (c > 0) infoChips.push(`${ag}: ${c}`) })

  // ── Functions ─────────────────────────────────────────────────────────────
  const isActive = (sug) =>
    activeFilters.some(f =>
      f.filter_type === sug.filter_type &&
      String(f.filter_value) === String(sug.filter_value)
    )

  const toggleFilter = (sug) => {
    setError(null)
    setRefinedResult(null)
    setActiveFilters(prev => {
      const already = prev.some(f =>
        f.filter_type === sug.filter_type &&
        String(f.filter_value) === String(sug.filter_value)
      )
      if (already) return prev.filter(f => !(
        f.filter_type === sug.filter_type &&
        String(f.filter_value) === String(sug.filter_value)
      ))
      let next = prev
      if (sug.filter_type === 'first_name' || sug.filter_type === 'last_name')
        next = prev.filter(f => f.filter_type !== 'first_name' && f.filter_type !== 'last_name')
      return [...next, { filter_type: sug.filter_type, filter_value: sug.filter_value }]
    })
  }

  const applyFilters = async () => {
    if (activeFilters.length === 0) { setRefinedResult(null); return }
    setLoading(true); setError(null)
    try {
      const resp  = await api.post('/query/refine_person', { name: searchName, active_filters: activeFilters })
      const inner = resp.data?.result ?? resp.data
      setRefinedResult(inner)
    } catch (e) {
      setError(e.response?.data?.detail || 'Filter failed. Try again.')
    } finally { setLoading(false) }
  }

  const clearFilters = () => { setActiveFilters([]); setRefinedResult(null); setError(null) }

  // ── Derived display values (all consts, no early returns yet) ─────────────
  const isSingleRecord = refinedResult?.type === 'single_record'
  const isNotFound     = refinedResult?.type === 'not_found'
  const displayResult  = refinedResult || result
  const displayRecords = displayResult.sample_records || displayResult.records || []
  const totalFound     = displayResult.total_found ?? result.total_found
  const headerMsg      = isSingleRecord
    ? '1 record matched your filters:'
    : (displayResult.message || `Found ${totalFound ?? '?'} matches.`)

  // ── Shared chip bar (rendered in both branches) ───────────────────────────
  const chipBar = suggestions.length > 0 ? (
    <div style={{ marginBottom: '0.75rem' }}>
      <div style={{ fontSize: '0.75rem', color: 'var(--text-tertiary)', marginBottom: '0.4rem', textTransform: 'uppercase', letterSpacing: '0.04em' }}>
        Narrow down — select any combination:
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.35rem', marginBottom: '0.5rem' }}>
        {suggestions.map((sug, i) => {
          const on = isActive(sug)
          return (
            <button key={i} onClick={() => toggleFilter(sug)} style={{
              padding: '0.3rem 0.75rem',
              background: on ? 'rgba(16,185,129,0.18)' : 'rgba(255,255,255,0.05)',
              border: `1px solid ${on ? 'rgba(16,185,129,0.5)' : 'rgba(255,255,255,0.12)'}`,
              borderRadius: '6px', fontSize: '0.8rem',
              color: on ? '#10b981' : 'var(--text-secondary)',
              cursor: 'pointer', fontWeight: on ? '600' : '400',
              transition: 'all 0.15s', userSelect: 'none',
            }}>{on ? '✓ ' : ''}{sug.label}</button>
          )
        })}
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center' }}>
        <button onClick={applyFilters} disabled={loading || activeFilters.length === 0} style={{
          padding: '0.35rem 1rem',
          background: activeFilters.length > 0
            ? 'linear-gradient(135deg, var(--primary) 0%, var(--secondary) 100%)'
            : 'rgba(255,255,255,0.06)',
          border: 'none', borderRadius: '6px', fontSize: '0.82rem',
          color: activeFilters.length > 0 ? 'white' : 'var(--text-tertiary)',
          cursor: activeFilters.length > 0 && !loading ? 'pointer' : 'default',
          fontWeight: '600', opacity: loading ? 0.7 : 1, transition: 'all 0.15s',
        }}>
          {loading ? '…' : activeFilters.length === 0 ? 'Select filters above' : `Apply ${activeFilters.length} filter${activeFilters.length > 1 ? 's' : ''}`}
        </button>
        {(refinedResult || activeFilters.length > 0) && (
          <button onClick={clearFilters} style={{
            padding: '0.35rem 0.75rem', background: 'transparent',
            border: '1px solid rgba(239,68,68,0.3)', borderRadius: '6px',
            fontSize: '0.8rem', color: '#f87171', cursor: 'pointer',
          }}>Clear</button>
        )}
        {activeFilters.map((f, i) => (
          <span key={i} style={{ fontSize: '0.72rem', padding: '0.15rem 0.45rem', background: 'rgba(16,185,129,0.12)', color: '#10b981', borderRadius: '4px' }}>
            {f.filter_type.replace('_', ' ')}: {String(f.filter_value)}
          </span>
        ))}
      </div>
    </div>
  ) : null

  // ── Single record branch ──────────────────────────────────────────────────
  if (isSingleRecord) {
    const rec     = refinedResult.record || {}
    const entries = Object.entries(rec).filter(([k]) => !k.startsWith('_'))
    return (
      <div>
        {chipBar}
        {error && <div style={{ marginBottom: '0.5rem', fontSize: '0.82rem', color: '#f87171' }}>❌ {error}</div>}
        <div style={{ marginBottom: '0.5rem', fontSize: '0.8rem', color: 'var(--text-tertiary)' }}>
          ✅ Exactly 1 record matched — click to view full profile:
        </div>
        <button onClick={() => onRecordSelect?.(rec)} style={{
          width: '100%', textAlign: 'left', padding: '0.875rem 1rem',
          background: 'rgba(16,185,129,0.06)', border: '1px solid rgba(16,185,129,0.3)',
          borderRadius: '8px', cursor: 'pointer', color: 'var(--text-primary)', transition: 'all 0.15s',
        }}
          onMouseEnter={e => e.currentTarget.style.background = 'rgba(16,185,129,0.12)'}
          onMouseLeave={e => e.currentTarget.style.background = 'rgba(16,185,129,0.06)'}
        >
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(130px,1fr))', gap: '0.4rem 1rem' }}>
            {entries.slice(0, 6).map(([k, v]) => (
              <div key={k}>
                <div style={{ fontSize: '0.68rem', color: 'var(--text-tertiary)' }}>{k}</div>
                <div style={{ fontSize: '0.85rem', fontWeight: '600' }}>{String(v ?? '—').substring(0, 24)}</div>
              </div>
            ))}
          </div>
          <div style={{ marginTop: '0.5rem', fontSize: '0.78rem', color: '#10b981' }}>Click to open full record →</div>
        </button>
      </div>
    )
  }

  // ── Main return (list / not-found) ────────────────────────────────────────
  return (
    <div>
      <p style={{ fontWeight: '600', marginBottom: '0.4rem', color: 'var(--text-primary)' }}>
        {headerMsg}
      </p>

      {/* Breakdown info chips — only on original (unfiltered) result */}
      {infoChips.length > 0 && !refinedResult && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.35rem', marginBottom: '0.75rem' }}>
          {infoChips.map((c, i) => (
            <span key={i} style={{
              padding: '0.2rem 0.55rem',
              background: 'rgba(99,102,241,0.12)',
              border: '1px solid rgba(99,102,241,0.25)',
              borderRadius: '20px', fontSize: '0.75rem',
              color: 'var(--primary-light, #818cf8)'
            }}>{c}</span>
          ))}
        </div>
      )}

      {chipBar}

      {error && (
        <div style={{ marginBottom: '0.5rem', padding: '0.5rem 0.75rem', background: 'rgba(239,68,68,0.08)', border: '1px solid rgba(239,68,68,0.2)', borderRadius: '6px', fontSize: '0.82rem', color: '#f87171' }}>
          ❌ {error}
        </div>
      )}

      {isNotFound ? (
        <div style={{ padding: '0.75rem', background: 'rgba(255,255,255,0.03)', border: '1px solid var(--glass-border)', borderRadius: '8px', color: 'var(--text-secondary)', fontSize: '0.9rem' }}>
          🔍 {refinedResult.response || 'No records matched the selected filters.'}
          <div style={{ marginTop: '0.4rem', fontSize: '0.8rem', color: 'var(--text-tertiary)' }}>Try removing some filters or pressing Clear.</div>
        </div>
      ) : (
        <>
          <p style={{ fontSize: '0.8rem', color: 'var(--text-tertiary)', marginBottom: '0.5rem' }}>
            Showing {displayRecords.length}{totalFound && displayRecords.length < totalFound ? ` of ${totalFound}` : ''} record{displayRecords.length !== 1 ? 's' : ''}:
          </p>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.35rem', maxHeight: '420px', overflowY: 'auto' }}>
            {displayRecords.map((rec, i) => {
              const entries = Object.entries(rec).filter(([k]) => !k.startsWith('_')).slice(0, 4)
              return (
                <button key={i} onClick={() => onRecordSelect?.(rec)} style={{
                  display: 'flex', gap: '1rem', alignItems: 'center',
                  padding: '0.6rem 0.875rem',
                  background: 'rgba(255,255,255,0.03)',
                  border: '1px solid var(--glass-border)',
                  borderRadius: '8px', cursor: 'pointer',
                  textAlign: 'left', color: 'var(--text-primary)', transition: 'all 0.15s',
                }}
                  onMouseEnter={e => e.currentTarget.style.background = 'rgba(99,102,241,0.08)'}
                  onMouseLeave={e => e.currentTarget.style.background = 'rgba(255,255,255,0.03)'}
                >
                  {entries.map(([k, v]) => (
                    <div key={k} style={{ minWidth: '70px', flex: 1 }}>
                      <div style={{ fontSize: '0.68rem', color: 'var(--text-tertiary)' }}>{k}</div>
                      <div style={{ fontSize: '0.82rem', fontWeight: '500' }}>{String(v ?? '').substring(0, 22)}</div>
                    </div>
                  ))}
                  <span style={{ color: 'var(--primary)', flexShrink: 0 }}>›</span>
                </button>
              )
            })}
          </div>
          {totalFound && displayRecords.length < totalFound && (
            <p style={{ marginTop: '0.5rem', fontSize: '0.78rem', color: 'var(--text-tertiary)' }}>
              Showing {displayRecords.length} of {totalFound}. Add more filters to narrow down.
            </p>
          )}
        </>
      )}
    </div>
  )
}



// ── Feedback bar ───────────────────────────────────────────────────
export function FeedbackBar({ query, resultType, onFeedback }) {
  const [given, setGiven] = useState(null)
  const submit = (correct) => {
    setGiven(correct)
    onFeedback?.({ query, resultType, was_correct: correct })
  }
  if (given !== null) {
    return (
      <div style={{ fontSize: '0.75rem', color: 'var(--text-tertiary)', marginTop: '0.4rem' }}>
        {given ? '✅ Marked correct' : '❌ Marked incorrect'} — thank you!
      </div>
    )
  }
  return (
    <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', alignItems: 'center' }}>
      <span style={{ fontSize: '0.72rem', color: 'var(--text-tertiary)' }}>Was this correct?</span>
      <button onClick={() => submit(true)} style={fbBtn('#10b981')}>👍</button>
      <button onClick={() => submit(false)} style={fbBtn('#ef4444')}>👎</button>
    </div>
  )
}

const fbBtn = (color) => ({
  padding: '0.15rem 0.4rem',
  background: 'transparent',
  border: `1px solid ${color}44`,
  borderRadius: '6px',
  color,
  cursor: 'pointer',
  fontSize: '0.75rem',
  transition: 'all 0.15s',
})


// ══════════════════════════════════════════════════════════════════════════
//  ReportDownloadBar — domain-agnostic download button
//  Renders under any result that has tabular records.
//  Calls POST /api/query/report in two modes:
//    • Pre-fetched records mode (fast): sends records + columns directly
//    • Query mode: sends the original query and lets the backend re-run it
// ══════════════════════════════════════════════════════════════════════════
export function ReportDownloadBar({ result, query, title }) {
  const [dlStatus, setDlStatus] = React.useState('idle')  // idle | loading | done | error
  const [errorMsg, setErrorMsg] = React.useState('')

  const records = result?.records || result?.data || null
  const columns = result?.columns
    || (records && records.length > 0 ? Object.keys(records[0]) : null)

  const hasRecords = Array.isArray(records) && records.length > 0
  if (!hasRecords && !query) return null

  const download = async (fmt) => {
    if (dlStatus === 'loading') return
    setDlStatus('loading')
    setErrorMsg('')
    try {
      const token = localStorage.getItem('token') || sessionStorage.getItem('token') || ''
      const payload = {
        fmt,
        query: query || '',
        title: title || undefined,
        ...(hasRecords ? { records, columns } : {}),
      }
      const resp = await fetch('/api/query/report', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(payload),
      })
      if (!resp.ok) {
        const errText = await resp.text()
        throw new Error(errText || `HTTP ${resp.status}`)
      }
      const blob = await resp.blob()
      const cd = resp.headers.get('content-disposition') || ''
      const match = cd.match(/filename="?([^";\n]+)"?/)
      const filename = match ? match[1] : `report_${Date.now()}.${fmt === 'pdf' ? 'pdf' : 'xlsx'}`
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 10000)
      setDlStatus('done')
      setTimeout(() => setDlStatus('idle'), 3500)
    } catch (e) {
      setErrorMsg(e.message?.slice(0, 120) || 'Download failed')
      setDlStatus('error')
      setTimeout(() => setDlStatus('idle'), 5000)
    }
  }

  const isLoading = dlStatus === 'loading'
  const labelClass = dlStatus === 'done' ? 'report-download-label success'
                   : dlStatus === 'error' ? 'report-download-label error'
                   : 'report-download-label'

  return (
    <div className="report-download-bar">
      <span className={labelClass}>
        {dlStatus === 'done'   ? '✅ Downloaded!'
         : dlStatus === 'error' ? `❌ ${errorMsg}`
         : hasRecords           ? `📥 Export ${records.length.toLocaleString()} records as:`
         : '📥 Generate report:'}
      </span>
      <button
        className="report-download-btn pdf"
        onClick={() => download('pdf')}
        disabled={isLoading}
        title="Download as PDF"
      >
        {isLoading ? '⏳' : '📄'} PDF
      </button>
      <button
        className="report-download-btn excel"
        onClick={() => download('excel')}
        disabled={isLoading}
        title="Download as Excel"
      >
        {isLoading ? '⏳' : '📊'} Excel
      </button>
    </div>
  )
}

export default ResultRenderer