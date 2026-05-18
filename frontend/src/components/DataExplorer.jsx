// import React, { useState, useEffect, useCallback } from 'react'
// import { Search, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react'
// import api from '../services/api'
// import "../styles/DataExplorer.css";

// const PAGE_SIZE_OPTIONS = [10, 25, 50, 100, 250]

// function DataExplorer({ sources }) {
//   const [selectedSource, setSelectedSource] = useState(null)
//   const [searchTerm,     setSearchTerm]     = useState('')
//   const [searchInput,    setSearchInput]    = useState('')   // debounce buffer
//   const [columnFilter,   setColumnFilter]   = useState('all') // column-specific search
//   const [rows,           setRows]           = useState([])
//   const [columns,        setColumns]        = useState([])
//   const [allColumns,     setAllColumns]     = useState([]) // full column list from source meta
//   const [loading,        setLoading]        = useState(false)
//   const [error,          setError]          = useState(null)

//   // Pagination state
//   const [page,       setPage]       = useState(1)
//   const [pageSize,   setPageSize]   = useState(25)
//   const [totalRows,  setTotalRows]  = useState(0)
//   const [filteredRows, setFilteredRows] = useState(0)
//   const [totalPages, setTotalPages] = useState(1)

//   // Load defaultPageSize from saved settings on mount
//   useEffect(() => {
//     api.get('/settings')
//       .then(res => {
//         const saved = res.data?.defaultPageSize
//         if (saved && PAGE_SIZE_OPTIONS.includes(saved)) {
//           setPageSize(saved)
//         }
//       })
//       .catch(() => {/* use default 25 */})
//   }, [])

//   // Live-update when user saves settings from the Settings page
//   useEffect(() => {
//     const handler = (e) => {
//       const saved = e.detail?.defaultPageSize
//       if (saved && PAGE_SIZE_OPTIONS.includes(saved)) {
//         setPageSize(saved)
//         setPage(1)
//       }
//     }
//     window.addEventListener('settings:saved', handler)
//     return () => window.removeEventListener('settings:saved', handler)
//   }, [])

//   // Auto-select first source
//   useEffect(() => {
//     if (sources.length > 0 && !selectedSource) {
//       setSelectedSource(sources[0])
//     }
//   }, [sources, selectedSource])

//   // Debounce search input — wait 400ms after user stops typing
//   useEffect(() => {
//     const timer = setTimeout(() => {
//       setSearchTerm(searchInput)
//       setPage(1)   // reset to page 1 on new search
//     }, 400)
//     return () => clearTimeout(timer)
//   }, [searchInput])

//   const fetchData = useCallback(async () => {
//     if (!selectedSource) return
//     setLoading(true)
//     setError(null)
//     try {
//       const params = { page, page_size: pageSize, search: searchTerm }
//       if (columnFilter !== 'all') params.column = columnFilter
//       const res = await api.get(`/sources/${selectedSource.id}/preview`, { params })

//       const d = res.data
//       console.log(d,"sssssss")
//       setRows(d.rows || [])
//       setColumns(d.columns || [])
//       if (allColumns.length === 0) setAllColumns(d.columns || [])
//       setTotalRows(d.total_rows ?? 0)
//       setFilteredRows(d.filtered_rows ?? d.total_rows ?? 0)
//       setTotalPages(d.total_pages ?? 1)
//     } catch (err) {
//       setError('Failed to load data. Please try again.')
//       setRows([])
//     } finally {
//       setLoading(false)
//     }
//   }, [selectedSource, page, pageSize, searchTerm, columnFilter])

//   useEffect(() => { fetchData() }, [fetchData])

//   const handleSourceChange = (e) => {
//     const source = sources.find(s => s.id === parseInt(e.target.value))
//     setSelectedSource(source)
//     setPage(1)
//     setSearchInput('')
//     setSearchTerm('')
//     setColumnFilter('all')
//     setAllColumns([])
//   }

//   const handlePageSizeChange = (e) => {
//     setPageSize(parseInt(e.target.value))
//     setPage(1)
//   }

//   const isFiltered = searchTerm.trim().length > 0

//   return (
//     <div className="data-explorer">
//       <div className="page-header">
//         <h2>Data Explore</h2>
//         <p>Browse and search your data</p>
//       </div>

//       {/* Controls */}
//       <div className="explorer-controls">
//         <div className="source-selector">
//           <div className="select-wrapper">
//             <select
//               className="source-select"
//               value={selectedSource?.id || ''}
//               onChange={handleSourceChange}
//             >
//               <option value="">Select a data source</option>
//               {sources.map(source => (
//                 <option key={source.id} value={source.id}>
//                   {source.name} ({(source.row_count || 0).toLocaleString()} records)
//                 </option>
//               ))}
//             </select>
//           </div>
//         </div>

//         <div className="search-bar">
//           <span className="search-icon"><Search size={20} /></span>
//           <input
//             type="text"
//             className="search-input"
//             placeholder={columnFilter === 'all' ? 'Search across all columns…' : `Search in "${columnFilter}"…`}
//             value={searchInput}
//             onChange={e => setSearchInput(e.target.value)}
//           />
//           {searchInput && (
//             <button
//               onClick={() => { setSearchInput(''); setSearchTerm(''); setPage(1) }}
//               style={{ background: 'none', border: 'none', color: 'var(--text-secondary)', cursor: 'pointer', padding: '0 0.5rem', fontSize: '1rem' }}
//               title="Clear search"
//             >×</button>
//           )}
//         </div>

//         {/* Column filter — appears once data is loaded */}
//         {allColumns.length > 0 && (
//           <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', whiteSpace: 'nowrap' }}>
//             <label style={{ fontSize: '0.85rem', color: 'var(--text-secondary)' }}>In:</label>
//             <select
//               value={columnFilter}
//               onChange={e => { setColumnFilter(e.target.value); setPage(1) }}
//               style={{ background: 'var(--glass-bg)', border: '1px solid var(--glass-border)', borderRadius: '6px', color: 'var(--text-primary)', padding: '0.3rem 0.5rem', fontSize: '0.85rem', maxWidth: '160px' }}
//             >
//               <option value="all">All columns</option>
//               {allColumns.map(col => (
//                 <option key={col} value={col}>{col}</option>
//               ))}
//             </select>
//           </div>
//         )}

//         {/* Page size selector */}
//         <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', whiteSpace: 'nowrap' }}>
//           <label style={{ fontSize: '0.85rem', color: 'var(--text-secondary)' }}>Rows:</label>
//           <select
//             value={pageSize}
//             onChange={handlePageSizeChange}
//             style={{ background: 'var(--glass-bg)', border: '1px solid var(--glass-border)', borderRadius: '6px', color: 'var(--text-primary)', padding: '0.3rem 0.5rem', fontSize: '0.85rem' }}
//           >
//             {PAGE_SIZE_OPTIONS.map(n => (
//               <option key={n} value={n}>{n}</option>
//             ))}
//           </select>
//         </div>
//       </div>

//       {/* Content */}
//       {loading ? (
//         <div className="explorer-loading">
//           <div className="loading-spinner"></div>
//           <span className="loading-text">Loading data…</span>
//         </div>
//       ) : error ? (
//         <div className="explorer-empty">
//           <div className="explorer-empty-icon">⚠️</div>
//           <h3>Error</h3>
//           <p>{error}</p>
//         </div>
//       ) : !selectedSource ? (
//         <div className="explorer-empty">
//           <div className="explorer-empty-icon">📊</div>
//           <h3>No source selected</h3>
//           <p>Select a data source above to view its contents.</p>
//         </div>
//       ) : rows.length === 0 ? (
//         <div className="explorer-empty">
//           <div className="explorer-empty-icon">🔍</div>
//           <h3>{isFiltered ? 'No matching records' : 'No data'}</h3>
//           <p>{isFiltered ? `No records matched "${searchTerm}". Try a different search.` : 'This source has no records.'}</p>
//         </div>
//       ) : (
//         <>
//           {/* Stats bar */}
//           <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '0.75rem', fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
//             <span>
//               {isFiltered
//                 ? <>Showing <strong style={{ color: 'var(--text-primary)' }}>{rows.length}</strong> of <strong style={{ color: 'var(--text-primary)' }}>{filteredRows.toLocaleString()}</strong> matching records{columnFilter !== 'all' && <> in <em>{columnFilter}</em></>} (total: {totalRows.toLocaleString()})</>
//                 : <>Showing <strong style={{ color: 'var(--text-primary)' }}>{((page - 1) * pageSize + 1).toLocaleString()}–{Math.min(page * pageSize, filteredRows).toLocaleString()}</strong> of <strong style={{ color: 'var(--text-primary)' }}>{totalRows.toLocaleString()}</strong> records</>
//               }
//             </span>
//             <span>{columns.length} columns</span>
//           </div>

//           {/* Table */}
//           <div className="data-container">
//             <div className="data-table-wrapper">
//               <table className="data-table">
//                 <colgroup>
//                   {columns.map(col => {
//                     const wideColumns = ['transactionTimestamp', 'narration', 'txnId', 'reference']
//                     const width = wideColumns.includes(col) ? '180px' : '100px'
//                     return <col key={col} style={{ width: width }} />
//                   })}
//                 </colgroup>
//                 <thead>
//                   <tr>
//                     {columns.map(col => (
//                       <th key={col}>
//                         {col}
//                       </th>
//                     ))}
//                   </tr>
//                 </thead>
//                 <tbody>
//                   {rows.map((row, i) => (
//                     <tr key={i}>
//                       {columns.map(col => {
//                         const val = row[col] ?? ''
//                         return (
//                            <td key={`${i}-${col}`} title={String(val)}>
//                             {String(val)}
//                           </td>
//                         )
//                       })}
//                     </tr>
//                   ))}
//                 </tbody>
//               </table>
//             </div>
//           </div>

//           {/* Pagination controls */}
//           {totalPages > 1 && (
//             <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.5rem', marginTop: '1rem', flexWrap: 'wrap' }}>
//               <button onClick={() => setPage(1)}          disabled={page === 1}          style={pgBtn}><ChevronsLeft  size={15} /></button>
//               <button onClick={() => setPage(p => p - 1)} disabled={page === 1}          style={pgBtn}><ChevronLeft   size={15} /></button>

//               {/* Page number pills */}
//               {getPageNumbers(page, totalPages).map((p, i) =>
//                 p === '...'
//                   ? <span key={`dot${i}`} style={{ padding: '0 0.3rem', color: 'var(--text-secondary)' }}>…</span>
//                   : <button
//                       key={p}
//                       onClick={() => setPage(p)}
//                       style={{ ...pgBtn, ...(p === page ? pgActive : {}) }}
//                     >{p}</button>
//               )}

//               <button onClick={() => setPage(p => p + 1)} disabled={page === totalPages} style={pgBtn}><ChevronRight  size={15} /></button>
//               <button onClick={() => setPage(totalPages)} disabled={page === totalPages} style={pgBtn}><ChevronsRight size={15} /></button>

//               <span style={{ fontSize: '0.8rem', color: 'var(--text-secondary)', marginLeft: '0.5rem' }}>
//                 Page {page} of {totalPages.toLocaleString()}
//               </span>
//             </div>
//           )}
//         </>
//       )}
//     </div>
//   )
// }

// // ── Pagination helpers ─────────────────────────────────────────────────────────

// const pgBtn = {
//   background: 'var(--glass-bg)',
//   border: '1px solid var(--glass-border)',
//   borderRadius: '6px',
//   color: 'var(--text-primary)',
//   cursor: 'pointer',
//   padding: '0.3rem 0.6rem',
//   fontSize: '0.85rem',
//   display: 'flex',
//   alignItems: 'center',
//   minWidth: '32px',
//   justifyContent: 'center',
// }

// const pgActive = {
//   background: 'var(--primary)',
//   borderColor: 'var(--primary)',
//   color: '#fff',
//   fontWeight: 600,
// }

// function getPageNumbers(current, total) {
//   if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
//   if (current <= 4) return [1, 2, 3, 4, 5, '...', total]
//   if (current >= total - 3) return [1, '...', total - 4, total - 3, total - 2, total - 1, total]
//   return [1, '...', current - 1, current, current + 1, '...', total]
// }

// export default DataExplorer

import React, { useState, useEffect, useCallback } from 'react'
import { Search, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, SlidersHorizontal, Plus, Database } from 'lucide-react'
import api from '../services/api'
import "../styles/DataExplorer.css";

const PAGE_SIZE_OPTIONS = [10, 25, 50, 100, 250]

function DataExplorer({ sources }) {
  const [selectedSource, setSelectedSource] = useState(null)
  const [searchTerm,     setSearchTerm]     = useState('')
  const [searchInput,    setSearchInput]    = useState('')
  const [columnFilter,   setColumnFilter]   = useState('all')
  const [rows,           setRows]           = useState([])
  const [columns,        setColumns]        = useState([])
  const [allColumns,     setAllColumns]     = useState([])
  const [loading,        setLoading]        = useState(false)
  const [error,          setError]          = useState(null)

  const [page,       setPage]       = useState(1)
  const [pageSize,   setPageSize]   = useState(25)
  const [totalRows,  setTotalRows]  = useState(0)
  const [filteredRows, setFilteredRows] = useState(0)
  const [totalPages, setTotalPages] = useState(1)

  useEffect(() => {
    api.get('/settings')
      .then(res => {
        const saved = res.data?.defaultPageSize
        if (saved && PAGE_SIZE_OPTIONS.includes(saved)) {
          setPageSize(saved)
        }
      })
      .catch(() => {})
  }, [])

  useEffect(() => {
    const handler = (e) => {
      const saved = e.detail?.defaultPageSize
      if (saved && PAGE_SIZE_OPTIONS.includes(saved)) {
        setPageSize(saved)
        setPage(1)
      }
    }
    window.addEventListener('settings:saved', handler)
    return () => window.removeEventListener('settings:saved', handler)
  }, [])

  useEffect(() => {
    if (sources.length > 0 && !selectedSource) {
      setSelectedSource(sources[0])
    }
  }, [sources, selectedSource])

  useEffect(() => {
    const timer = setTimeout(() => {
      setSearchTerm(searchInput)
      setPage(1)
    }, 400)
    return () => clearTimeout(timer)
  }, [searchInput])

  const fetchData = useCallback(async () => {
    if (!selectedSource) return
    setLoading(true)
    setError(null)
    try {
      const params = { page, page_size: pageSize, search: searchTerm }
      if (columnFilter !== 'all') params.column = columnFilter
      const res = await api.get(`/sources/${selectedSource.id}/preview`, { params })

      const d = res.data
      setRows(d.rows || [])
      setColumns(d.columns || [])
      if (allColumns.length === 0) setAllColumns(d.columns || [])
      setTotalRows(d.total_rows ?? 0)
      setFilteredRows(d.filtered_rows ?? d.total_rows ?? 0)
      setTotalPages(d.total_pages ?? 1)
    } catch (err) {
      setError('Failed to load data. Please try again.')
      setRows([])
    } finally {
      setLoading(false)
    }
  }, [selectedSource, page, pageSize, searchTerm, columnFilter])

  useEffect(() => { fetchData() }, [fetchData])

  const handleSourceChange = (e) => {
    const source = sources.find(s => s.id === parseInt(e.target.value))
    setSelectedSource(source)
    setPage(1)
    setSearchInput('')
    setSearchTerm('')
    setColumnFilter('all')
    setAllColumns([])
  }

  const handlePageSizeChange = (e) => {
    setPageSize(parseInt(e.target.value))
    setPage(1)
  }

  const isFiltered = searchTerm.trim().length > 0

  return (
    <div className="data-explorer">
      <div className="page-header">
        <h2>Data Explorer</h2>
        <p>Browse and manage indexed neural datasets</p>
      </div>

      {/* ── Controls ── */}
      <div className="explorer-controls">
        <div className="search-bar" style={{ flex: 1 }}>
          <span className="search-icon"><Search size={18} /></span>
          <input
            type="text"
            className="search-input"
            placeholder={columnFilter === 'all' ? 'Search datasets, entities, or labels...' : `Search in "${columnFilter}"…`}
            value={searchInput}
            onChange={e => setSearchInput(e.target.value)}
          />
          {searchInput && (
            <button
              onClick={() => { setSearchInput(''); setSearchTerm(''); setPage(1) }}
              style={{ background: 'none', border: 'none', color: 'var(--text-muted)', cursor: 'pointer', padding: '0 0.3rem', fontSize: '1rem' }}
              title="Clear search"
            >×</button>
          )}
        </div>

        {allColumns.length > 0 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
            <SlidersHorizontal size={15} style={{ color: 'var(--text-muted)' }} />
            <select
              value={columnFilter}
              onChange={e => { setColumnFilter(e.target.value); setPage(1) }}
              className="explorer-select"
            >
              <option value="all">All columns</option>
              {allColumns.map(col => (
                <option key={col} value={col}>{col}</option>
              ))}
            </select>
          </div>
        )}

        <div className="source-selector">
          <select
            className="source-select"
            value={selectedSource?.id || ''}
            onChange={handleSourceChange}
          >
            <option value="">Select source</option>
            {sources.map(source => (
              <option key={source.id} value={source.id}>
                {source.name} ({(source.row_count || 0).toLocaleString()})
              </option>
            ))}
          </select>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
          <label style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>Rows:</label>
          <select
            value={pageSize}
            onChange={handlePageSizeChange}
            className="explorer-select"
            style={{ maxWidth: '80px' }}
          >
            {PAGE_SIZE_OPTIONS.map(n => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
        </div>
      </div>

      {/* ── Content ── */}
      {loading ? (
        <div className="explorer-loading">
          <div className="loading-spinner"></div>
          <span className="loading-text">Loading data…</span>
        </div>
      ) : error ? (
        <div className="explorer-empty">
          <div className="explorer-empty-icon">⚠️</div>
          <h3>Error</h3>
          <p>{error}</p>
        </div>
      ) : !selectedSource ? (
        <div className="explorer-empty">
          <div className="explorer-empty-icon">📊</div>
          <h3>No source selected</h3>
          <p>Select a data source above to view its contents.</p>
        </div>
      ) : rows.length === 0 ? (
        <div className="explorer-empty">
          <div className="explorer-empty-icon">🔍</div>
          <h3>{isFiltered ? 'No matching records' : 'No data'}</h3>
          <p>{isFiltered ? `No records matched "${searchTerm}". Try a different search.` : 'This source has no records.'}</p>
        </div>
      ) : (
        <>
          {/* Stats */}
          <div className="explorer-stats">
            <span>
              {isFiltered
                ? <>Showing <strong style={{ color: 'var(--text-primary)' }}>{rows.length}</strong> of <strong style={{ color: 'var(--text-primary)' }}>{filteredRows.toLocaleString()}</strong> matching records{columnFilter !== 'all' && <> in <em>{columnFilter}</em></>} (total: {totalRows.toLocaleString()})</>
                : <>Showing <strong style={{ color: 'var(--text-primary)' }}>{((page - 1) * pageSize + 1).toLocaleString()}–{Math.min(page * pageSize, filteredRows).toLocaleString()}</strong> of <strong style={{ color: 'var(--text-primary)' }}>{totalRows.toLocaleString()}</strong> records</>
              }
            </span>
            <span>{columns.length} columns</span>
          </div>

          {/* Table */}
          <div className="data-container">
            <div className="data-table-wrapper">
              <table className="data-table">
                <colgroup>
                  {columns.map(col => {
                    const wideColumns = ['transactionTimestamp', 'narration', 'txnId', 'reference']
                    const width = wideColumns.includes(col) ? '180px' : '100px'
                    return <col key={col} style={{ width: width }} />
                  })}
                </colgroup>
                <thead>
                  <tr>
                    {columns.map(col => (
                      <th key={col}>{col}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, i) => (
                    <tr key={i}>
                      {columns.map(col => {
                        const val = row[col] ?? ''
                        return (
                           <td key={`${i}-${col}`} title={String(val)}>
                            {String(val)}
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="explorer-pagination">
              <button onClick={() => setPage(1)}          disabled={page === 1}          className="pg-btn"><ChevronsLeft  size={15} /></button>
              <button onClick={() => setPage(p => p - 1)} disabled={page === 1}          className="pg-btn"><ChevronLeft   size={15} /></button>

              {getPageNumbers(page, totalPages).map((p, i) =>
                p === '...'
                  ? <span key={`dot${i}`} style={{ padding: '0 0.3rem', color: 'var(--text-muted)' }}>…</span>
                  : <button
                      key={p}
                      onClick={() => setPage(p)}
                      className={`pg-btn ${p === page ? 'active' : ''}`}
                    >{p}</button>
              )}

              <button onClick={() => setPage(p => p + 1)} disabled={page === totalPages} className="pg-btn"><ChevronRight  size={15} /></button>
              <button onClick={() => setPage(totalPages)} disabled={page === totalPages} className="pg-btn"><ChevronsRight size={15} /></button>

              <span style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginLeft: '0.5rem' }}>
                Page {page} of {totalPages.toLocaleString()}
              </span>
            </div>
          )}
        </>
      )}

      {/* ── Bottom Cards ── */}
      {rows.length > 0 && (
        <div className="explorer-bottom">
          <div className="explorer-coverage-card">
            <div className="explorer-coverage-label">
              INDEX COVERAGE
              <Database size={14} />
            </div>
            <div className="explorer-coverage-value">
              {totalRows > 0 ? ((filteredRows / totalRows) * 100).toFixed(1) : '100'}%
            </div>
            <div className="explorer-coverage-trend">
              {totalRows.toLocaleString()} records indexed
            </div>
            <div className="explorer-coverage-bar">
              <div className="explorer-coverage-bar-fill" style={{ width: `${totalRows > 0 ? (filteredRows / totalRows) * 100 : 100}%` }} />
            </div>
          </div>

          <div className="explorer-insight-card">
            <h4>Optimization Recommended</h4>
            <p>
              AI detected potential improvements in your data structure.
              Optimizing could improve query latency and reduce storage overhead.
            </p>
            <div className="explorer-insight-actions">
              <button className="uai-btn uai-btn-dark">Review Cluster</button>
              <button className="uai-btn uai-btn-primary">Auto-Optimize</button>
            </div>
            <div className="explorer-insight-badge">
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--primary)', animation: 'aiPulse 2s ease-in-out infinite' }} />
              AI ANALYZING ENGINE
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Pagination helpers ─────────────────────────────────────────────────────────

function getPageNumbers(current, total) {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  if (current <= 4) return [1, 2, 3, 4, 5, '...', total]
  if (current >= total - 3) return [1, '...', total - 4, total - 3, total - 2, total - 1, total]
  return [1, '...', current - 1, current, current + 1, '...', total]
}

export default DataExplorer