import React, { useState, useRef, useEffect, useCallback } from 'react'
import { Send, Loader, Database, Star, StarOff, ChevronRight, X, Brain, Zap, Target, AlertTriangle, TrendingUp, StopCircle, PlusCircle, Paperclip, Mic, FileText, Table2 } from 'lucide-react'
import toast from 'react-hot-toast'
import api from '../services/api'
import "../styles/ChatInterface.css";
import ResultRenderer, { FeedbackBar, ReportDownloadBar } from "./ResultRenderer"
import axios from "axios"

const SAVED_QUERIES_KEY = 'ai_engine_saved_queries'
const QUERY_HISTORY_KEY = 'ai_engine_query_history'
const CHAT_MESSAGES_KEY = 'ai_engine_chat_messages'
const CHAT_SESSION_KEY = 'ai_engine_chat_session'
const ACTIVE_MODEL_KEY  = 'ai_engine_active_model'
const QUERY_MODE_KEY    = 'ai_engine_query_mode'
const CHAT_SESSION_TTL_MS = 30 * 60 * 1000

// ── Report intent detection — module-level constants ───────────────────────────
const REPORT_INTENT_RE = /\b(generate|create|export|download|produce|give me|make)\b.{0,60}\b(pdf|excel|xlsx|report|pollbook)\b/i
const EXCEL_RE  = /\b(excel|xlsx|spreadsheet)\b/i

const WELCOME_MSG = {
  id: 'welcome',
  role: 'assistant',
  type: 'welcome',
  content: "Hello! I'm your AI data analyst. Ask me anything about your data — find records by name or ID, count, calculate, or ask general questions. I'll generate strategic summaries for any profile I find.",
  tokenUsage: null,
  timestamp: new Date().toISOString()
}

function _makeWelcomeMessage() {
  return {
    ...WELCOME_MSG,
    timestamp: new Date().toISOString()
  }
}

function _newChatSessionId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `chat_${Date.now()}_${Math.random().toString(16).slice(2, 10)}`
}

function _loadChatSessionId() {
  try {
    const raw = sessionStorage.getItem(CHAT_SESSION_KEY)
    if (!raw) return _newChatSessionId()
    const parsed = JSON.parse(raw)
    const sessionId = parsed?.sessionId
    const updatedAt = Number(parsed?.updatedAt || 0)
    if (!sessionId) return _newChatSessionId()
    if (updatedAt && Date.now() - updatedAt > CHAT_SESSION_TTL_MS) {
      return _newChatSessionId()
    }
    return sessionId
  } catch (e) {
    console.error('Error loading chat session:', e)
    return _newChatSessionId()
  }
}

function _touchChatSession(sessionId) {
  if (!sessionId) return
  try {
    sessionStorage.setItem(CHAT_SESSION_KEY, JSON.stringify({
      sessionId,
      updatedAt: Date.now()
    }))
  } catch (e) {
    console.error('Error saving chat session:', e)
  }
}

function _loadMessages() {
  try {
    const raw = sessionStorage.getItem(CHAT_MESSAGES_KEY)
    if (raw) {
      const parsed = JSON.parse(raw)
      if (Array.isArray(parsed) && parsed.length > 0) {
        const activeSessionId = _loadChatSessionId()
        const messageSessionIds = [...new Set(parsed.map(msg => msg?.session_id).filter(Boolean))]
        if (messageSessionIds.length === 0 || messageSessionIds.includes(activeSessionId)) {
          return parsed
        }
      }
    }
  } catch (e) {
    console.error('Error loading chat messages:', e)
  }
  return [_makeWelcomeMessage()]
}

function _saveMessages(msgs) {
  try {
    const toSave = msgs.slice(-200)
    sessionStorage.setItem(CHAT_MESSAGES_KEY, JSON.stringify(toSave))
  } catch (e) {
    console.error('Error saving chat messages:', e)
  }
}

function ChatInterface({ sources }) {
  const [messages, setMessages] = useState(() => _loadMessages())
  const [chatSessionId, setChatSessionId] = useState(() => _loadChatSessionId())
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [savedQueries, setSavedQueries] = useState([])
  const [queryHistory, setQueryHistory] = useState([])
  const [queryHistorySize, setQueryHistorySize] = useState(50)
  const [showSaved, setShowSaved] = useState(false)
  // Pipeline toggle: "tabular" (pandas/LLM) or "rag" (document search)
  const [queryMode, setQueryMode] = useState(
    () => localStorage.getItem(QUERY_MODE_KEY) || 'tabular'
  )
  const [availableModels, setAvailableModels] = useState(() => {
    const saved = localStorage.getItem(ACTIVE_MODEL_KEY)
    return saved ? [{ name: saved, active: true }] : []
  })
  const [activeModel, setActiveModel] = useState(() => localStorage.getItem(ACTIVE_MODEL_KEY) || '')
  const [modelSwitching, setModelSwitching] = useState(false)
  const [modelDropdownOpen, setModelDropdownOpen] = useState(false)
  const messagesEndRef = useRef(null)
  const abortControllerRef = useRef(null)
  const modelDropdownRef = useRef(null)

  useEffect(() => {
    _saveMessages(messages)
  }, [messages])

  useEffect(() => {
    _touchChatSession(chatSessionId)
  }, [chatSessionId, messages])

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(SAVED_QUERIES_KEY) || '[]')
      const history = JSON.parse(localStorage.getItem(QUERY_HISTORY_KEY) || '[]')
      setSavedQueries(saved)
      setQueryHistory(history)
    } catch (e) {
      console.error('Error loading saved queries:', e)
    }
  }, [])

  const fetchModels = async () => {
      try {
        const [modelsRes, settingsRes] = await Promise.allSettled([
          api.get('/settings/models'),
          api.get('/settings'),
        ])
        if (modelsRes.status === 'fulfilled') {
          const models = modelsRes.value.data.models || []
          setAvailableModels(models)
          const current = modelsRes.value.data.current || ''
          if (current) {
            setActiveModel(current)
            localStorage.setItem(ACTIVE_MODEL_KEY, current)
          }
        }
        if (settingsRes.status === 'fulfilled') {
          const qs = settingsRes.value.data.queryHistorySize
          if (qs) setQueryHistorySize(qs)
        }
      } catch (e) {
        console.warn('Could not fetch model list:', e)
      }
  }

  useEffect(() => { fetchModels() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const handler = (e) => {
      if (modelDropdownRef.current && !modelDropdownRef.current.contains(e.target)) {
        setModelDropdownOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [])

  useEffect(() => {
    const handleVisibilityChange = () => {
      if (document.hidden) {
        console.log('Tab hidden — query still processing on backend')
      } else {
        console.log('Tab visible again')
      }
    }
    document.addEventListener('visibilitychange', handleVisibilityChange)
    return () => document.removeEventListener('visibilitychange', handleVisibilityChange)
  }, [])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const saveQuery = (query) => {
    const updated = [...new Set([query, ...savedQueries])].slice(0, 20)
    setSavedQueries(updated)
    localStorage.setItem(SAVED_QUERIES_KEY, JSON.stringify(updated))
    toast.success('Query saved!')
  }

  const removeFromSaved = (query) => {
    const updated = savedQueries.filter(q => q !== query)
    setSavedQueries(updated)
    localStorage.setItem(SAVED_QUERIES_KEY, JSON.stringify(updated))
  }

  const sendFeedback = async (data) => {
    await api.post('/query/gateway/feedback', {
      query_hash: data.query_hash,
      feedback:   data.was_correct ? 'thumbs_up' : 'thumbs_down',
      correction: data.correction || null,
    })
  }

  const addToHistory = (query) => {
    const updated = [
      { query, timestamp: new Date().toISOString() },
      ...queryHistory.filter(h => h.query !== query)
    ].slice(0, queryHistorySize)
    setQueryHistory(updated)
    localStorage.setItem(QUERY_HISTORY_KEY, JSON.stringify(updated))
  }

  const isSaved = (query) => savedQueries.includes(query)

  const handleStop = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort()
      abortControllerRef.current = null
    }
    setLoading(false)
    setMessages(prev => [...prev, {
      id: Date.now() + 1,
      role: 'assistant',
      type: 'error',
      result: { type: 'error', response: 'Query cancelled by user.' },
      tokenUsage: null,
      timestamp: new Date().toISOString()
    }])
  }

  const addResolvedMessage = useCallback((result, query, confidence, tokenUsage = null, sessionId = null) => {
    const assistantMsg = {
      id: Date.now() + 2,
      role: 'assistant',
      type: result.type,
      result: result,
      query: query,
      query_hash: result.query_hash || null,
      session_id: sessionId || result.session_id || null,
      confidence: confidence || result.confidence || 0.9,
      executionTime: result.execution_time || 0,
      tokenUsage: tokenUsage || result.token_usage || null,
      timestamp: new Date().toISOString()
    }
    setMessages(prev => [...prev, assistantMsg])
  }, [])

  const resetConversation = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort()
      abortControllerRef.current = null
    }
    const nextSessionId = _newChatSessionId()
    setChatSessionId(nextSessionId)
    setMessages([_makeWelcomeMessage()])
    setInput('')
    setLoading(false)
    _touchChatSession(nextSessionId)
    toast.success('Started a new conversation')
  }, [])

  const askOrDownloadReport = useCallback(async (queryText) => {
    const q = (queryText || '').trim()
    if (!REPORT_INTENT_RE.test(q)) return false  // not a report query

    // Add user bubble
    const activeSessionId = chatSessionId || _newChatSessionId()
    const userMsg = {
      id: Date.now(), role: 'user', content: q,
      session_id: activeSessionId, tokenUsage: null, timestamp: new Date()
    }
    setMessages(prev => [...prev, userMsg])
    setInput('')
    setLoading(true)
    addToHistory(q)

    // Add a "generating report…" assistant bubble
    const pendingId = Date.now() + 1
    const pendingMsg = {
      id: pendingId, role: 'assistant', type: 'narrative',
      result: {
        type: 'narrative',
        response: `⏳ Generating your report — please wait…\n\nRunning the query and building the file.`
      },
      query: q, session_id: activeSessionId, confidence: 1, tokenUsage: null,
      timestamp: new Date()
    }
    setMessages(prev => [...prev, pendingMsg])

    try {
      const fmt = EXCEL_RE.test(q) ? 'excel' : 'pdf'
      const token = localStorage.getItem('token') || sessionStorage.getItem('token') || ''
      const resp = await fetch('/api/query/report', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ fmt, query: q }),
      })

      if (!resp.ok) {
        const errText = await resp.text()
        throw new Error(errText || `HTTP ${resp.status}`)
      }

      const blob = await resp.blob()
      const cd = resp.headers.get('content-disposition') || ''
      const match = cd.match(/filename="?([^";\n]+)"?/)
      const filename = match ? match[1] : `report_${Date.now()}.${fmt === 'pdf' ? 'pdf' : 'xlsx'}`
      const records = Number(resp.headers.get('x-report-records') || 0)

      // Trigger browser download
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = filename; a.click()
      setTimeout(() => URL.revokeObjectURL(url), 10000)

      // Replace pending bubble with success confirmation
      setMessages(prev => prev.map(m => m.id === pendingId ? {
        ...m,
        result: {
          type: 'narrative',
          response: `✅ **Report downloaded!**\n\nFile: \`${filename}\`\nFormat: ${fmt.toUpperCase()}  ·  Records: ${records.toLocaleString()}\n\nCheck your browser downloads.`
        }
      } : m))
      toast.success(`Report downloaded: ${filename}`)
    } catch (e) {
      setMessages(prev => prev.map(m => m.id === pendingId ? {
        ...m, type: 'error',
        result: { type: 'error', response: `Report generation failed: ${e.message}` }
      } : m))
      toast.error('Report generation failed')
    } finally {
      setLoading(false)
    }
    return true  // handled
  }, [chatSessionId, addToHistory])

  const ask = useCallback(async (queryText) => {
    const q = (queryText || '').trim()
    if (!q || loading) return
    const activeSessionId = chatSessionId || _newChatSessionId()
    if (!chatSessionId) {
      setChatSessionId(activeSessionId)
    }
    _touchChatSession(activeSessionId)

    // ── Intercept explicit report queries ────────────────────────────────────
    if (REPORT_INTENT_RE.test(q)) {
      const handled = await askOrDownloadReport(q)
      if (handled) return
    }

    if (abortControllerRef.current) {
      abortControllerRef.current.abort()
    }
    const controller = new AbortController()
    abortControllerRef.current = controller

    const userMsg = {
      id: Date.now(),
      role: 'user',
      content: q,
      session_id: activeSessionId,
      tokenUsage: null,
      timestamp: new Date()
    }
    setMessages(prev => [...prev, userMsg])
    setInput('')
    setLoading(true)
    addToHistory(q)

    try {
      const response = await api.post('/query/ask', {
        query: q,
        session_id: activeSessionId,
        query_mode: queryMode,          // ← pipeline toggle value
      }, {
        signal: controller.signal,
        timeout: 300000,
      })
      const data = response.data
      const result = data.result
      const responseSessionId = data.session_id || activeSessionId
      setChatSessionId(responseSessionId)
      _touchChatSession(responseSessionId)

      const assistantMsg = {
        id: Date.now() + 1,
        role: 'assistant',
        type: result.type,
        result: result,
        query: q,
        session_id: responseSessionId,
        confidence: data.confidence_score,
        executionTime: data.execution_time,
        tokenUsage: data.token_usage || null,
        timestamp: new Date()
      }
      setMessages(prev => [...prev, assistantMsg])
    } catch (error) {
      if (error.name === 'CanceledError' || error.name === 'AbortError') {
        console.log('Query cancelled')
        return
      }
      setMessages(prev => [...prev, {
        id: Date.now() + 1,
        role: 'assistant',
        type: 'error',
        result: { type: 'error', response: error.response?.data?.detail || 'Sorry, error processing your query.' },
        session_id: activeSessionId,
        tokenUsage: null,
        timestamp: new Date()
      }])
      toast.error('Query failed')
    } finally {
      setLoading(false)
      abortControllerRef.current = null
    }
  }, [chatSessionId, loading, queryHistory, askOrDownloadReport])

  const switchModel = async (modelName) => {
    if (modelName === activeModel || modelSwitching) return
    setModelSwitching(true)
    try {
      await api.post('/settings', { ollamaModel: modelName })
      setActiveModel(modelName)
      localStorage.setItem(ACTIVE_MODEL_KEY, modelName)
      toast.success(`Switched to ${modelName}`)
    } catch (e) {
      toast.error('Failed to switch model')
    } finally {
      setModelSwitching(false)
    }
  }

  const handleSubmit = async (e, customQuery = null) => {
    if (e) e.preventDefault()
    const queryText = customQuery || input
    ask(queryText)
  }

  const handleRecordSelect = async (record, parentQuery) => {
    const selectionMsg = {
      id: Date.now(),
      role: 'user',
      content: `Show me full details for this record`,
      tokenUsage: null,
      timestamp: new Date().toISOString()
    }
    setMessages(prev => [...prev, selectionMsg])

    const detailMsg = {
      id: Date.now() + 1,
      role: 'assistant',
      type: 'single_record',
      result: { type: 'single_record', record: record, count: 1 },
      query: parentQuery,
      confidence: 1.0,
      tokenUsage: null,
      timestamp: new Date().toISOString()
    }
    setMessages(prev => [...prev, detailMsg])
  }

  const SUGGESTIONS = [
    "Summarize churn",
    "Project revenue for Q4",
    "Identify high-risk accounts",
    "How many clients?",
    "Show latest data",
    "Average balance"
  ]

  return (
    <div className="chat-interface">
      {/* ── Hero ── */}
      <div className="chat-hero">
        <h2>Deep Insight Engine</h2>
        <p>Query your entire data ecosystem using natural language. Get structured analysis in seconds.</p>
      </div>

      {/* ── Header Actions ── */}
      <div className="chat-header-actions">
        {/* ── Pipeline Toggle ── */}
        <div className="pipeline-toggle-wrap" title={queryMode === 'tabular' ? 'Currently querying structured data (CSV/Excel) with pandas code generation' : 'Currently querying document sources (PDF/DOCX/TXT) with RAG'}>
          <button
            type="button"
            className={`pipeline-toggle-btn ${queryMode === 'tabular' ? 'active-tabular' : ''}`}
            onClick={() => {
              const next = 'tabular'
              setQueryMode(next)
              localStorage.setItem(QUERY_MODE_KEY, next)
              toast.success('Pipeline: Tabular — pandas / LLM code-gen')
            }}
          >
            <Table2 size={13} />
            Tabular
          </button>
          <button
            type="button"
            className={`pipeline-toggle-btn ${queryMode === 'rag' ? 'active-rag' : ''}`}
            onClick={() => {
              const next = 'rag'
              setQueryMode(next)
              localStorage.setItem(QUERY_MODE_KEY, next)
              toast.success('Pipeline: RAG — document search')
            }}
          >
            <FileText size={13} />
            RAG
          </button>
        </div>

        <button type="button" onClick={resetConversation} className="chat-new-btn">
          <PlusCircle size={14} />
          New chat
        </button>
        <button
          className={`chat-saved-btn ${showSaved ? 'active' : ''}`}
          onClick={() => setShowSaved(!showSaved)}
        >
          <Star size={14} />
          Saved ({savedQueries.length})
        </button>
      </div>

      <div className="chat-layout">
        {/* ── Main Chat ── */}
        <div className="chat-main">
          {sources.length > 0 && (
            <div className="chat-sources-bar">
              <Database size={13} />
              <span>{sources.length} source(s) active</span>
              <span className={`pipeline-mode-badge ${queryMode === 'rag' ? 'rag' : 'tabular'}`}>
                {queryMode === 'rag' ? <><FileText size={11}/> RAG</> : <><Table2 size={11}/> Tabular</>}
              </span>
            </div>
          )}


          <div className="messages-container">
            {messages.map((msg) => (
              <MessageBubble
                key={msg.id}
                message={msg}
                onRecordSelect={handleRecordSelect}
                onSaveQuery={saveQuery}
                onRemoveSaved={removeFromSaved}
                isSaved={isSaved}
                onAskQuery={(q) => ask(q)}
                onFeedback={sendFeedback}
                onResolvedMessage={addResolvedMessage}
              />
            ))}
            {loading && (
              <div className="message assistant">
                <div className="message-avatar">
                  <span style={{ fontSize: '0.75rem' }}>AI</span>
                </div>
                <div className="message-content">
                  <div className="chat-ai-label">
                    <div className="chat-ai-label-icon">✦</div>
                    <span>PROCESSING QUERY</span>
                    <span className="chat-ai-status">
                      <span className="status-pulse" />
                      Refining data...
                    </span>
                  </div>
                  <div className="typing-indicator">
                    <div className="typing-dot"></div>
                    <div className="typing-dot"></div>
                    <div className="typing-dot"></div>
                  </div>
                </div>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* ── Suggestions ── */}
          {messages.length === 1 && (
            <div className="chat-suggestions">
              {SUGGESTIONS.map((q, i) => (
                <button key={i} className="suggestion-chip" onClick={() => ask(q)}>
                  {q}
                </button>
              ))}
            </div>
          )}

          {/* ── Model Selector ── */}
          {(availableModels.length > 0 || activeModel) && (
            <div ref={modelDropdownRef} className="chat-model-selector">
              <button
                type="button"
                onClick={() => setModelDropdownOpen(o => !o)}
                disabled={modelSwitching}
                className="chat-model-toggle"
              >
                <span className={`chat-model-dot ${modelSwitching ? 'switching' : ''}`} />
                <span>{activeModel || 'Select model'}</span>
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none"
                  style={{ transform: modelDropdownOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.15s', color: 'var(--text-secondary)' }}>
                  <path d="M2 4l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </button>

              {modelDropdownOpen && (
                <div className="chat-model-dropdown">
                  <div className="chat-model-dropdown-header">
                    <span>Local models</span>
                    <button
                      type="button"
                      title="Refresh model list"
                      onClick={(e) => { e.stopPropagation(); fetchModels() }}
                      style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'var(--text-muted)', padding: '2px', display: 'flex' }}
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                        <polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/>
                        <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>
                      </svg>
                    </button>
                  </div>
                  {availableModels.map(m => (
                    <button
                      key={m.name}
                      type="button"
                      onClick={() => { switchModel(m.name); setModelDropdownOpen(false) }}
                      disabled={modelSwitching}
                      className={`chat-model-item ${activeModel === m.name ? 'active' : ''}`}
                    >
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.05rem' }}>
                        <span className="chat-model-item-name">{m.name}</span>
                        <span className="chat-model-item-size">{m.size}</span>
                      </div>
                      {activeModel === m.name && (
                        <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                          <path d="M2.5 7l3 3 6-6" stroke="var(--primary)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/>
                        </svg>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* ── Input Bar ── */}
          <div className="chat-input-area">
            <button type="button" className="chat-input-icon-btn" title="Attach file">
              <Paperclip size={18} />
            </button>
            <form onSubmit={handleSubmit} style={{ flex: 1, display: 'flex', alignItems: 'center' }}>
              <textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyPress={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    handleSubmit(e)
                  }
                }}
                placeholder="Ask about your data trends, correlations, or anomalies..."
                disabled={loading}
                rows={1}
              />
            </form>
            <button type="button" className="chat-input-icon-btn" title="Voice input">
              <Mic size={18} />
            </button>
            {loading ? (
              <button type="button" className="chat-send-btn stop" onClick={handleStop} title="Stop query">
                <StopCircle size={18} />
              </button>
            ) : (
              <button
                type="submit"
                className="chat-send-btn"
                onClick={handleSubmit}
                disabled={!input.trim() || loading}
              >
                <Send size={16} style={{ marginLeft: '2px' }} />
              </button>
            )}
          </div>
        </div>

        {/* ── Saved Sidebar ── */}
        {showSaved && (
          <div className="saved-sidebar">
            <div className="saved-header">
              <h3>⭐ Saved Queries</h3>
              <button onClick={() => setShowSaved(false)} className="saved-close-btn">
                <X size={15} />
              </button>
            </div>

            {savedQueries.length === 0 ? (
              <p className="saved-empty">
                No saved queries yet.<br />
                Click ⭐ on any query to save it.
              </p>
            ) : (
              <div className="saved-list">
                {savedQueries.map((q, i) => (
                  <div key={i} className="saved-item">
                    <button className="saved-query-btn" onClick={() => ask(q)}>
                      <ChevronRight size={13} />
                      {q}
                    </button>
                    <button className="remove-saved-btn" onClick={() => removeFromSaved(q)}>
                      <X size={11} />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div style={{ marginTop: '1.25rem', paddingTop: '1rem', borderTop: '1px solid var(--glass-border)' }}>
              <h3 style={{ fontSize: '0.95rem', fontWeight: 600, color: 'var(--text-primary)', marginBottom: '0.75rem' }}>🕐 Recent</h3>
            </div>
            <div className="saved-list">
              {queryHistory.slice(0, 10).map((h, i) => (
                <div key={i} className="saved-item">
                  <button className="saved-query-btn history" onClick={() => ask(h.query)}>
                    <ChevronRight size={13} />
                    {h.query}
                  </button>
                  <button
                    className="save-from-history"
                    onClick={() => isSaved(h.query) ? removeFromSaved(h.query) : saveQuery(h.query)}
                    title="Save this query"
                  >
                    {isSaved(h.query) ? <Star size={12} fill="gold" color="gold" /> : <Star size={12} />}
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

function getAssistantLabel(type) {
  switch (type) {
    case 'analysis':
      return 'AI ANALYSIS'
    case 'clarification_needed':
      return 'CLARIFICATION'
    case 'error':
      return 'SYSTEM RESPONSE'
    default:
      return 'QUERY RESULT'
  }
}

// ==================== MESSAGE BUBBLE COMPONENT ====================
function MessageBubble({ message, onRecordSelect, onSaveQuery, onRemoveSaved, isSaved, onAskQuery, onFeedback, onResolvedMessage }) {
  if (message.role === 'user') {
    return (
      <div className="message user">
        <div className="message-content">
          <div className="chat-user-bubble">
            <p style={{ margin: 0 }}>{message.content}</p>
          </div>
          <div className="chat-user-time">
            {new Date(message.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} • SENT
            <button
              onClick={() => isSaved(message.content)
                ? onRemoveSaved(message.content)
                : onSaveQuery(message.content)
              }
              title={isSaved(message.content) ? "Remove from saved" : "Save this query"}
              style={{
                background: 'transparent',
                border: 'none',
                color: isSaved(message.content) ? 'gold' : 'var(--text-muted)',
                cursor: 'pointer',
                padding: '0 0.35rem',
                display: 'inline-flex',
                alignItems: 'center',
                verticalAlign: 'middle',
                marginLeft: '0.5rem'
              }}
            >
              {isSaved(message.content)
                ? <Star size={12} fill="gold" color="gold" />
                : <Star size={12} />
              }
            </button>
          </div>
        </div>
      </div>
    )
  }

  if (message.type === 'welcome') {
    return (
      <div className="message assistant">
        <div className="message-avatar">
          <span style={{ fontSize: '0.75rem' }}>AI</span>
        </div>
        <div className="message-content">
          <div className="chat-welcome">{message.content}</div>
        </div>
      </div>
    )
  }

  const { type, result, confidence, executionTime, tokenUsage } = message
  const assistantLabel = getAssistantLabel(type)

  return (
    <div className="message assistant">
      <div className="message-avatar">
        <span style={{ fontSize: '0.75rem' }}>AI</span>
      </div>
      <div className="message-content">
        <div className="chat-ai-label">
          <div className="chat-ai-label-icon">✦</div>
          <span>{assistantLabel}</span>
          <span className="chat-ai-status">
            <span className="status-pulse" />
            Complete
          </span>
        </div>
        <div style={{ marginTop: '0.25rem' }}>
          <ResultRenderer
          type={type}
          result={result}
          onRecordSelect={(record) => onRecordSelect(record, message.query)}
          onAskQuery={onAskQuery}
          onDisambiguationChoice={async (option, res) => {
            try {
              const originalQuery = res?.original_query || message.query
              const sessionId = res?.session_id || message.session_id || null

              const payload = {
                query: originalQuery,
                chosen_column: option.column,
                source_name: option.source,
                pre_filter: option.pre_filter || null,
                session_id: sessionId,
              }

              const response = await api.post('/query/resolve', payload)

              const data = response.data
              const resolvedResult = data.result || data
              const resolvedConfidence = data.confidence_score || resolvedResult.confidence || 0.9
              const resolvedTokenUsage = data.token_usage || null

              if (onResolvedMessage) {
                onResolvedMessage(resolvedResult, originalQuery, resolvedConfidence, resolvedTokenUsage)
              }

            } catch (err) {
              console.error(err)
              toast.error('Failed to resolve disambiguation')
            }
          }}
          onFeedback={(data) =>
            onFeedback?.({ ...data, query: message.query, query_hash: message.query_hash })
          }
        />
        {message.role === 'assistant' && message.type !== 'clarification_needed' && (
          <FeedbackBar
            query={message.query}
            resultType={message.type}
            onFeedback={(data) =>
              onFeedback?.({ ...data, query: message.query, query_hash: message.query_hash })
            }
          />
        )}
        {/* ── Report download bar — shown for any tabular result ── */}
        {message.role === 'assistant' && [
          'retrieval', 'table', 'ranked_list', 'disambiguation',
          'multi_source', 'anomaly_result', 'score_result',
        ].includes(message.type) && (
          <ReportDownloadBar
            result={message.result}
            query={message.query}
            title={message.query}
          />
        )}
        </div>
        {(confidence !== undefined || executionTime || tokenUsage) && (
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
            {confidence !== undefined && (
              <span style={{
                fontSize: '0.72rem', fontWeight: 600, padding: '0.2rem 0.6rem',
                borderRadius: 'var(--border-radius-pill)',
                background: 'rgba(124, 92, 252, 0.08)', color: 'var(--primary-light)'
              }}>
                {Math.round(confidence * 100)}% confidence
              </span>
            )}
            {tokenUsage && (
              <span className="token-usage-badge">
                🪙 {tokenUsage.total_tokens.toLocaleString()} tokens
                <span className="token-detail">
                  ({tokenUsage.prompt_tokens} in / {tokenUsage.completion_tokens} out)
                </span>
              </span>
            )}
            {executionTime && (
              <span style={{
                fontSize: '0.72rem', fontWeight: 500, padding: '0.2rem 0.6rem',
                borderRadius: 'var(--border-radius-pill)',
                background: 'rgba(255, 255, 255, 0.04)', color: 'var(--text-tertiary)'
              }}>
                {typeof executionTime === 'number' ? executionTime.toFixed(1) : executionTime}s
              </span>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
function SingleRecordView({ result }) {
  const [summary, setSummary] = useState(null)
  const [summaryLoading, setSummaryLoading] = useState(false)

  const record = result.record || {}
  const source = result.source || ''
  const cols = result.source_columns || Object.keys(record)

  const generateSummary = async () => {
    setSummaryLoading(true)
    try {
      const { data } = await api.post('/query/summarize', {
        record,
        source_name: source,
        source_columns: cols
      })
      setSummary(data)
    } catch (e) {
      toast.error('Summary generation failed')
    } finally {
      setSummaryLoading(false)
    }
  }

  return (
    <div className="result-single-record">
      <div className="record-header" style={{ marginBottom: '1rem' }}>
        <span className="record-badge" style={{
          background: 'rgba(16, 185, 129, 0.15)',
          color: 'var(--success)',
          padding: '0.375rem 0.875rem',
          borderRadius: '12px',
          fontSize: '0.8125rem',
          fontWeight: '600'
        }}>✅ Record Found</span>
        {source && <span className="record-source">{source}</span>}
      </div>

      <div className="record-fields" style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
        gap: '1rem'
      }}>
        {Object.entries(record).map(([key, value]) => (
          value && value !== 'N/A' && !['source', 'record_index'].includes(key) ? (
            <div key={key} className="record-field" style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '0.25rem'
            }}>
              <span className="field-key" style={{
                fontSize: '0.75rem',
                color: 'var(--text-tertiary)',
                textTransform: 'uppercase',
                fontWeight: '600',
                letterSpacing: '0.05em'
              }}>{key}</span>
              <span className="field-value" style={{
                fontSize: '0.9375rem',
                color: 'var(--text-primary)',
                fontWeight: '500'
              }}>{String(value)}</span>
            </div>
          ) : null
        ))}
      </div>

      <div className="executive-overlay">
        {!summary && !summaryLoading && (
          <button className="generate-intel-btn" onClick={generateSummary}>
            <Brain size={16} />
            Generate Executive Intelligence Report
          </button>
        )}
        {summaryLoading && (
          <div className="intel-loading">
            <Loader className="spin" size={18} />
            <span>Generating strategic analysis...</span>
            <p className="intel-loading-note">Consulting AI Senior Lead Analyst...</p>
          </div>
        )}
        {summary && <ExecutiveSummaryCard summary={summary} />}
      </div>
    </div>
  )
}

// ==================== EXECUTIVE SUMMARY CARD ====================
function ExecutiveSummaryCard({ summary }) {
  const { persona, assessment, action } = summary

  const personaLower = (persona || '').toLowerCase()
  const Icon = personaLower.includes('risk') || personaLower.includes('flight')
    ? AlertTriangle
    : personaLower.includes('high') || personaLower.includes('vip') || personaLower.includes('growth')
    ? TrendingUp
    : personaLower.includes('plateau') || personaLower.includes('dormant') || personaLower.includes('sleeper')
    ? Zap
    : Target

  return (
    <div className="executive-card">
      <div className="exec-card-header">
        <div className="exec-header-left">
          <Brain size={18} className="exec-brain-icon" />
          <span className="exec-title">Executive Intelligence Overlay</span>
        </div>
        <div className="exec-powered">AI Senior Lead Consultant</div>
      </div>

      <div className="exec-persona-row">
        <Icon size={16} className="exec-persona-icon" />
        <span className="exec-persona-label">Strategic Persona:</span>
        <span className="exec-persona-value">{persona}</span>
      </div>

      <div className="exec-assessment">
        <p className="exec-assessment-label">Executive Assessment</p>
        <p className="exec-assessment-text">{assessment}</p>
      </div>

      {action && (
        <div className="exec-action">
          <div className="exec-action-header">
            <Target size={14} />
            <span>Strategic Action</span>
          </div>
          <p className="exec-action-text">{action}</p>
        </div>
      )}
    </div>
  )
}

// ==================== DISAMBIGUATION PANEL ====================
function DisambiguationPanel({ result, onSelect }) {
  const records = result.records || []
  const total = result.total_found || records.length

  const displayCols = records.length > 0
    ? Object.keys(records[0])
        .filter(k => !['source', 'record_index'].includes(k))
        .slice(0, 4)
    : []

  return (
    <div className="disambiguation-panel" style={{
      padding: '1rem',
      background: 'rgba(124, 92, 252, 0.04)',
      border: '1px solid rgba(124, 92, 252, 0.15)',
      borderRadius: 'var(--border-radius-sm)'
    }}>
      <div className="disambig-header" style={{
        display: 'flex',
        alignItems: 'center',
        gap: '0.75rem',
        marginBottom: '1rem'
      }}>
        <span className="disambig-icon" style={{ fontSize: '1.25rem' }}>🔍</span>
        <p style={{ margin: 0, color: 'var(--text-primary)', fontWeight: '500' }}>
          {result.message || `Found ${total} matching records. Which one did you mean?`}
        </p>
      </div>
      <div className="disambig-records" style={{
        display: 'flex',
        flexDirection: 'column',
        gap: '0.5rem'
      }}>
        {records.map((record, idx) => (
          <button
            key={idx}
            className="disambig-record-btn"
            onClick={() => onSelect(record)}
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '0.875rem 1rem',
              background: 'rgba(255, 255, 255, 0.04)',
              border: '1px solid var(--glass-border)',
              borderRadius: 'var(--border-radius-sm)',
              cursor: 'pointer',
              transition: 'var(--transition)',
              textAlign: 'left',
              width: '100%'
            }}
          >
            <div className="disambig-record-content" style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: '0.75rem',
              flex: 1
            }}>
              {displayCols.map(col => (
                record[col] ? (
                  <span key={col} className="disambig-field" style={{
                    display: 'flex',
                    gap: '0.375rem',
                    alignItems: 'center'
                  }}>
                    <span className="disambig-key" style={{
                      fontSize: '0.75rem',
                      color: 'var(--text-tertiary)'
                    }}>{col}:</span>
                    <span className="disambig-val" style={{
                      fontSize: '0.875rem',
                      fontWeight: '500',
                      color: 'var(--text-primary)'
                    }}>{String(record[col]).substring(0, 40)}</span>
                  </span>
                ) : null
              ))}
            </div>
            <ChevronRight size={16} className="disambig-arrow" style={{ color: 'var(--primary)', flexShrink: 0 }} />
          </button>
        ))}
      </div>
      {total > records.length && (
        <p className="disambig-more" style={{
          fontSize: '0.8125rem',
          color: 'var(--text-tertiary)',
          marginTop: '0.75rem',
          textAlign: 'center'
        }}>
          + {total - records.length} more results. Refine your query to narrow down.
        </p>
      )}
    </div>
  )
}

// ==================== RECORDS TABLE ====================
function RecordsTable({ records, onSelect }) {
  if (!records?.length) return null

  const cols = Object.keys(records[0])
    .filter(k => !['source', 'record_index'].includes(k))
    .slice(0, 6)

  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="mini-table" style={{
        width: '100%',
        fontSize: '0.875rem',
        borderCollapse: 'collapse'
      }}>
        <thead>
          <tr>
            {cols.map(c => <th key={c} style={{
              background: 'rgba(124, 92, 252, 0.08)',
              padding: '0.75rem',
              textAlign: 'left',
              fontWeight: '600',
              borderBottom: '2px solid var(--primary)',
              whiteSpace: 'nowrap',
              color: 'var(--text-primary)'
            }}>{c}</th>)}
            <th style={{
              background: 'rgba(124, 92, 252, 0.08)',
              padding: '0.75rem',
              textAlign: 'left',
              fontWeight: '600',
              borderBottom: '2px solid var(--primary)',
              color: 'var(--text-primary)'
            }}>Action</th>
          </tr>
        </thead>
        <tbody>
          {records.slice(0, 20).map((record, i) => (
            <tr key={i} onClick={() => onSelect(record)} className="clickable-row" style={{
              cursor: 'pointer',
              transition: 'background 0.15s',
              borderBottom: '1px solid var(--glass-border)'
            }}>
              {cols.map(c => (
                <td key={c} style={{
                  padding: '0.75rem',
                  maxWidth: '200px',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                  color: 'var(--text-secondary)'
                }}>{String(record[c] || '').substring(0, 30)}</td>
              ))}
              <td style={{ padding: '0.75rem' }}>
                <button className="view-btn" style={{
                  background: 'var(--primary)',
                  color: 'white',
                  border: 'none',
                  padding: '0.375rem 0.75rem',
                  borderRadius: '6px',
                  fontSize: '0.8125rem',
                  cursor: 'pointer',
                  fontWeight: '500'
                }}>View</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default ChatInterface