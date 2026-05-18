import React, { useState, useEffect } from 'react'
import { Database, Trash2, RefreshCw, Search, ChevronDown, ChevronUp } from 'lucide-react'
import toast from 'react-hot-toast'
import api from '../services/api'
import '../styles/DataSources.css'

function DataSources({ onSourcesChange }) {
  const [sources, setSources] = useState([])
  const [loading, setLoading] = useState(true)
  const [deleting, setDeleting] = useState(null)
  const [confirming, setConfirming] = useState(null)
  const [search, setSearch] = useState('')
  const [expandedCols, setExpandedCols] = useState({})

  // baseURL is already "/api", so paths here start AFTER /api
  const fetchSources = async () => {
    setLoading(true)
    try {
      const res = await api.get('/sources/list')
      const data = Array.isArray(res.data) ? res.data : (res.data?.sources || [])
      setSources(data)
      onSourcesChange && onSourcesChange(data)
    } catch (err) {
      toast.error('Failed to load sources')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { fetchSources() }, [])

  const handleDeleteClick = (source) => {
    setConfirming(source.id)
  }

  const handleDeleteConfirm = async (source) => {
    setDeleting(source.id)
    setConfirming(null)
    try {
      await api.delete(`/sources/${source.id}`)
      toast.success(`Deleted: ${source.name}`)
      await fetchSources()
    } catch (err) {
      toast.error(`Delete failed: ${err.response?.data?.detail || err.message}`)
    } finally {
      setDeleting(null)
    }
  }

  const handleDeleteCancel = () => {
    setConfirming(null)
  }

  const toggleColumns = (sourceId) => {
    setExpandedCols(prev => ({
      ...prev,
      [sourceId]: !prev[sourceId]
    }))
  }

  const filtered = sources.filter(s =>
    !search || s.name?.toLowerCase().includes(search.toLowerCase())
  )

  return (
    <div className="data-sources">
      <div className="sources-header-row">
        <div className="page-header">
          <h2>Data Sources</h2>
          <p>Manage your ingested datasets</p>
        </div>
        <button className="refresh-btn" onClick={fetchSources} disabled={loading}>
          <RefreshCw size={16} className={loading ? 'spin' : ''} />
          Refresh
        </button>
      </div>

      <div className="sources-search">
        <span className="search-icon">
          <Search size={16} />
        </span>
        <input
          type="text"
          placeholder="Search sources..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {loading ? (
        <div className="sources-loading">
          <div className="loading-spinner"></div>
          <p className="loading-text">Loading sources...</p>
        </div>
      ) : filtered.length === 0 ? (
        <div className="sources-empty">
          <div className="empty-icon">
            <Database size={64} />
          </div>
          <h3>No data sources</h3>
          <p>Go to Data Ingestion to upload your first file.</p>
        </div>
      ) : (
        <div className="sources-grid">
          {filtered.map((source) => (
            <div key={source.id} className="source-card">
              <div className="source-card-header">
                <div className="source-icon-name">
                  <div className="source-type-badge">
                    {(source.source_type || 'file').substring(0, 4).toUpperCase()}
                  </div>
                  <div className="source-name-wrapper">
                    <h4 className="source-name">{source.name}</h4>
                    <p className="source-domain">{(source.domain && source.domain !== 'unknown') ? source.domain : 'General'}</p>
                  </div>
                </div>

                <div className="source-actions">
                  {confirming === source.id ? (
                    <div className="confirm-delete-row">
                      <span className="confirm-text">Delete?</span>
                      <button
                        className="confirm-yes-btn"
                        onClick={() => handleDeleteConfirm(source)}
                        disabled={deleting === source.id}
                      >
                        {deleting === source.id ? (
                          <RefreshCw size={12} className="spin" />
                        ) : (
                          <>✓ Yes</>
                        )}
                      </button>
                      <button
                        className="confirm-no-btn"
                        onClick={handleDeleteCancel}
                      >
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button
                      className="delete-source-btn"
                      onClick={() => handleDeleteClick(source)}
                      disabled={deleting === source.id}
                      title="Delete source"
                    >
                      <Trash2 size={16} />
                    </button>
                  )}
                </div>
              </div>

              <div className="source-stats">
                <div className="stat-item">
                  <div className="stat-value">{(source.row_count || 0).toLocaleString()}</div>
                  <div className="stat-label">Records</div>
                </div>
                <div className="stat-item">
                  <div className="stat-value">{source.columns?.length || 0}</div>
                  <div className="stat-label">Columns</div>
                </div>
                <div className="stat-item">
                  <div className="stat-value" style={{
                    color: source.is_active ? 'var(--success)' : 'var(--text-muted)',
                    fontSize: '1.125rem'
                  }}>
                    {source.is_active ? '●' : '○'}
                  </div>
                  <div className="stat-label">Status</div>
                </div>
              </div>

              <p className="source-date">
                Added {source.created_at
                  ? new Date(source.created_at).toLocaleDateString()
                  : 'Unknown'
                }
              </p>

              {source.columns?.length > 0 && (
                <div className="source-columns-section">
                  <button
                    className="expand-cols-btn"
                    onClick={() => toggleColumns(source.id)}
                  >
                    {expandedCols[source.id] ? (
                      <>
                        <ChevronUp size={14} />
                        Hide columns
                      </>
                    ) : (
                      <>
                        <ChevronDown size={14} />
                        Show columns ({source.columns.length})
                      </>
                    )}
                  </button>
                  {expandedCols[source.id] && (
                    <div className="source-columns">
                      {source.columns.map((col) => (
                        <span key={col} className="col-chip">{col}</span>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export default DataSources
