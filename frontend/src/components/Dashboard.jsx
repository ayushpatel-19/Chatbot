// import React, { useState, useEffect } from 'react'
// // import './styles/App.css'
// import "../styles/Dashboard.css";

// import { 
//   TrendingUp, 
//   Database, 
//   AlertTriangle, 
//   Activity
// } from 'lucide-react'

// function Dashboard({ sources = [], alerts = [] }) {
//   const [metrics, setMetrics] = useState({})

//   useEffect(() => {
//     setMetrics({
//         totalRecords: (sources || []).reduce(
//           (sum, s) => sum + (s?.row_count || 0),
//           0
//         ),
//       activeSources: (sources || []).filter(s => s?.is_active).length,
//       activeAlerts: (alerts || []).filter(a => !a?.is_acknowledged).length,
//     })
//   }, [sources, alerts])

//   const statCards = [
//     {
//       title: 'Data Sources',
//       value: sources?.length || 0,
//       icon: Database,
//       color: 'blue',
//       trend: '+2 this week'
//     },
//     {
//       title: 'Total Records',
//       value: metrics.totalRecords?.toLocaleString() || '0',
//       icon: Activity,
//       color: 'green',
//       trend: 'Real-time synced'
//     },
//     {
//       title: 'Active Alerts',
//       value: metrics.activeAlerts || 0,
//       icon: AlertTriangle,
//       color: metrics.activeAlerts > 0 ? 'red' : 'gray',
//       trend: metrics.activeAlerts > 0 ? 'Requires attention' : 'All clear'
//     },
//     {
//       title: 'System Status',
//       value: 'Operational',
//       icon: TrendingUp,
//       color: 'purple',
//       trend: 'LLM active'
//     },
//   ]

//   return (
//     <div className="dashboard">
//       <div className="page-header">
//         <h2>Dashboard</h2>
//         <p>Real-time overview of your data intelligence</p>
//       </div>

//       <div className="stats-grid">
//         {statCards.map((stat, index) => {
//           const Icon = stat.icon
//           return (
//             <div key={index} className={`stat-card ${stat.color}`}>
//               <div className="stat-icon">
//                 <Icon size={24} />
//               </div>
//               <div className="stat-content">
//                 <p className="stat-title">{stat.title}</p>
//                 <h3 className="stat-value">{stat.value}</h3>
//                 <p className="stat-trend">{stat.trend}</p>
//               </div>
//             </div>
//           )
//         })}
//       </div>

//       <div className="dashboard-section">
//         <h3>Active Data Sources</h3>
//         <div className="sources-list">
//           {(sources?.length || 0) === 0 ? (
//             <div className="dashboard-empty">
//               <div className="dashboard-empty-icon">
//                 <Database size={64} />
//               </div>
//               <h3>No data sources yet</h3>
//               <p>Upload your first dataset to get started</p>
//             </div>
//           ) : (
//             (sources || []).map((source) => (
//               <div key={source?.id} className="source-card">
//                 <div className="source-header">
//                   <div className="source-info">
//                     <h4>{source?.name || 'Unnamed Source'}</h4>
//                     <span className="source-type">
//                       {source?.type?.toUpperCase() || 'FILE'}
//                     </span>
//                   </div>
//                   <div className={`status-badge ${source?.is_active ? 'active' : 'inactive'}`}>
//                     {source?.is_active ? 'Active' : 'Inactive'}
//                   </div>
//                 </div>
//                 <div className="source-details">
//                   <div className="detail-item">
//                     <span className="detail-label">Domain:</span>
//                     <span className="detail-value">{source?.domain || 'Unknown'}</span>
//                   </div>
//                   <div className="detail-item">
//                     <span className="detail-label">Records:</span>
//                     <span className="detail-value">
//                       {source?.row_count > 0
//                         ? source.row_count.toLocaleString()
//                         : "Processing..."}
//                     </span>
//                   </div>
//                   <div className="detail-item">
//                     <span className="detail-label">Created:</span>
//                     <span className="detail-value">
//                       {source?.created_at
//                         ? new Date(source.created_at).toLocaleDateString()
//                         : 'Unknown'}
//                     </span>
//                   </div>
//                 </div>
//               </div>
//             ))
//           )}
//         </div>
//       </div>

//       {(alerts?.length || 0) > 0 && (
//         <div className="dashboard-section">
//           <h3>Recent Alerts</h3>
//           <div className="alerts-preview" style={{
//             display: 'flex',
//             flexDirection: 'column',
//             gap: '1rem'
//           }}>
//             {(alerts || []).slice(0, 3).map((alert) => (
//               <div key={alert?.id} className={`alert-card ${alert?.severity}`} style={{
//                 display: 'flex',
//                 alignItems: 'flex-start',
//                 gap: '1rem',
//                 padding: '1rem',
//                 background: 'rgba(255, 255, 255, 0.03)',
//                 border: '1px solid var(--glass-border)',
//                 borderRadius: 'var(--border-radius-sm)'
//               }}>
//                 <div style={{
//                   width: '36px',
//                   height: '36px',
//                   borderRadius: '8px',
//                   display: 'flex',
//                   alignItems: 'center',
//                   justifyContent: 'center',
//                   background: alert?.severity === 'critical' ? 'rgba(239, 68, 68, 0.15)' :
//                              alert?.severity === 'high' ? 'rgba(245, 158, 11, 0.15)' :
//                              'rgba(59, 130, 246, 0.15)',
//                   color: alert?.severity === 'critical' ? '#f87171' :
//                          alert?.severity === 'high' ? '#fbbf24' :
//                          '#60a5fa'
//                 }}>
//                   <AlertTriangle size={18} />
//                 </div>
//                 <div style={{ flex: 1 }}>
//                   <div style={{
//                     display: 'flex',
//                     justifyContent: 'space-between',
//                     alignItems: 'center',
//                     marginBottom: '0.5rem'
//                   }}>
//                     <span className="alert-title" style={{
//                       fontWeight: '600',
//                       color: 'var(--text-primary)',
//                       fontSize: '0.9375rem'
//                     }}>{alert?.title}</span>
//                     <span className="alert-severity" style={{
//                       fontSize: '0.75rem',
//                       fontWeight: '600',
//                       textTransform: 'uppercase',
//                       padding: '0.25rem 0.625rem',
//                       borderRadius: '6px',
//                       background: alert?.severity === 'critical' ? 'rgba(239, 68, 68, 0.15)' :
//                                  alert?.severity === 'high' ? 'rgba(245, 158, 11, 0.15)' :
//                                  'rgba(59, 130, 246, 0.15)',
//                       color: alert?.severity === 'critical' ? '#f87171' :
//                              alert?.severity === 'high' ? '#fbbf24' :
//                              '#60a5fa'
//                     }}>{alert?.severity}</span>
//                   </div>
//                   <p className="alert-description" style={{
//                     fontSize: '0.875rem',
//                     color: 'var(--text-secondary)',
//                     margin: 0
//                   }}>{alert?.description}</p>
//                 </div>
//               </div>
//             ))}
//           </div>
//         </div>
//       )}
//     </div>
//   )
// }

// export default Dashboard


import React, { useState, useEffect } from 'react'
import "../styles/Dashboard.css";

import {
  TrendingUp,
  Database,
  AlertTriangle,
  Activity,
  Heart,
  Sparkles,
  Plus,
  Cloud,
  HardDrive,
  Zap,
  Server
} from 'lucide-react'

function Dashboard({ sources = [], alerts = [] }) {
  const [metrics, setMetrics] = useState({})

  useEffect(() => {
    setMetrics({
        totalRecords: (sources || []).reduce(
          (sum, s) => sum + (s?.row_count || 0),
          0
        ),
      activeSources: (sources || []).filter(s => s?.is_active).length,
      activeAlerts: (alerts || []).filter(a => !a?.is_acknowledged).length,
    })
  }, [sources, alerts])

  const formatLargeNumber = (num) => {
    if (num >= 1e12) return `${(num / 1e12).toFixed(1)}`
    if (num >= 1e9) return `${(num / 1e9).toFixed(1)}`
    if (num >= 1e6) return `${(num / 1e6).toFixed(1)}`
    if (num >= 1e3) return `${(num / 1e3).toFixed(1)}`
    return String(num)
  }

  const getUnit = (num) => {
    if (num >= 1e12) return 'T'
    if (num >= 1e9) return 'B'
    if (num >= 1e6) return 'M'
    if (num >= 1e3) return 'K'
    return ''
  }

  const totalRecords = metrics.totalRecords || 0

  const sourceIcons = ['🗄️', '☁️', '⚡', '💾']

  return (
    <div className="dashboard">
      {/* ── Page Header ── */}
      <div className="page-header">
        <h2>Engine Overview</h2>
        <p>Real-time synthesis of your distributed data infrastructure and cognitive query performance.</p>
      </div>

      {/* ── KPI Stats Grid ── */}
      <div className="dash-stats-grid">
        <div className="dash-stat-card">
          <div className="dash-stat-label">
            TOTAL DATA INGESTED
            <div className="dash-stat-icon"><Database size={14} /></div>
          </div>
          <div className="dash-stat-value">
            {formatLargeNumber(totalRecords)}
            <span className="stat-unit">{getUnit(totalRecords) || 'Records'}</span>
          </div>
          <div className="dash-stat-trend">
            <span className="trend-positive">+{sources?.length || 0} sources</span>
            active
          </div>
        </div>

        <div className="dash-stat-card">
          <div className="dash-stat-label">
            ACTIVE QUERIES
            <div className="dash-stat-icon"><Activity size={14} /></div>
          </div>
          <div className="dash-stat-value">
            {metrics.activeSources || 0}
            <span className="stat-unit">Sources</span>
          </div>
          <div className="dash-stat-trend">
            System operating normally
          </div>
        </div>

        <div className="dash-stat-card">
          <div className="dash-stat-label">
            SYSTEM HEALTH
            <div className="dash-stat-icon"><Heart size={14} /></div>
          </div>
          <div className="dash-stat-value">
            99.98
            <span className="stat-unit">%</span>
          </div>
          <div className="dash-stat-trend">
            All services operational
          </div>
        </div>

        <div className="dash-stat-card">
          <div className="dash-stat-label">
            INSIGHTS GENERATED
            <div className="dash-stat-icon"><Sparkles size={14} /></div>
          </div>
          <div className="dash-stat-value">
            {((metrics.totalRecords || 0) / 1000).toFixed(1) > 0 ? ((metrics.totalRecords || 0) / 1000).toFixed(1) : '0'}
            <span className="stat-unit">K Total</span>
          </div>
          <div className="dash-stat-trend">
            AI engine active
          </div>
        </div>
      </div>

      {/* ── Active Data Sources ── */}
      <div>
        <div className="dash-section-header">
          <h3>Active Data Sources</h3>
          <button className="dash-connect-btn">
            <Plus size={14} /> Connect New Source
          </button>
        </div>

        {(sources?.length || 0) === 0 ? (
          <div className="dashboard-empty">
            <div className="dashboard-empty-icon">
              <Database size={56} />
            </div>
            <h3>No data sources yet</h3>
            <p>Upload your first dataset to get started</p>
          </div>
        ) : (
          <div className="dash-source-grid">
            {(sources || []).slice(0, 4).map((source, idx) => (
              <div key={source?.id} className="dash-source-card">
                <div className="dash-source-card-header">
                  <div className="dash-source-icon">
                    {sourceIcons[idx % sourceIcons.length]}
                  </div>
                  <div className="dash-source-info">
                    <h4>{source?.name || 'Unnamed Source'}</h4>
                    <p>{source?.domain && source.domain !== 'unknown' ? source.domain : source?.type?.toUpperCase() || 'File'}</p>
                  </div>
                  <span className={`dash-status-badge ${source?.is_active ? 'active' : 'inactive'}`}>
                    {source?.is_active ? 'Active' : 'Inactive'}
                  </span>
                </div>
                <div className="dash-source-card-stats">
                  <div className="dash-source-stat">
                    <span className="dash-source-stat-label">RECORDS</span>
                    <span className="dash-source-stat-value">
                      {source?.row_count > 0 ? source.row_count.toLocaleString() : '—'}
                    </span>
                  </div>
                  <div className="dash-source-stat">
                    <span className="dash-source-stat-label">COLUMNS</span>
                    <span className="dash-source-stat-value">
                      {source?.columns?.length || '—'}
                    </span>
                  </div>
                </div>
                <div className="dash-source-bar">
                  <div className="dash-source-bar-fill" style={{ width: `${Math.min(100, (source?.row_count || 0) / 100)}%` }} />
                </div>
                <div className="dash-source-meta">
                  <span>
                    {source?.created_at
                      ? `Added ${new Date(source.created_at).toLocaleDateString()}`
                      : 'Recently added'}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ── Bottom Row: Activity + Insight ── */}
      <div className="dash-bottom-row">
        <div className="dash-activity-card">
          <h4>
            <span className="activity-dot" />
            AI Processing Activity
          </h4>
          {/* Static placeholder chart area */}
          <div style={{
            height: 180,
            display: 'flex',
            alignItems: 'flex-end',
            gap: 6,
            padding: '0 0.5rem'
          }}>
            {Array.from({ length: 16 }, (_, i) => (
              <div key={i} style={{
                flex: 1,
                background: `rgba(124, 92, 252, ${0.15 + Math.random() * 0.35})`,
                borderRadius: '4px 4px 0 0',
                height: `${20 + Math.random() * 80}%`,
                transition: 'height 0.4s ease',
              }} />
            ))}
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: 'var(--text-muted)', marginTop: '0.5rem' }}>
            <span>00:00</span>
            <span>Processing throughput (req/s)</span>
            <span>23:59</span>
          </div>
        </div>

        <div className="dash-insight-card">
          <Sparkles size={22} style={{ color: 'var(--primary-light)' }} />
          <h4>New Pattern Detected</h4>
          <p>
            The engine identified correlations between data source latency and query complexity
            in your environment.
          </p>
          <button className="uai-btn uai-btn-primary" style={{ alignSelf: 'flex-start', marginTop: 'auto' }}>
            Analyze Insight
          </button>
          <div className="dash-insight-badge">
            <span className="pulse-dot" />
            AI Live Processing
          </div>
        </div>
      </div>

      {/* ── Recent Alerts ── */}
      {(alerts?.length || 0) > 0 && (
        <div>
          <div className="dash-section-header">
            <h3>Recent Alerts</h3>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
            {(alerts || []).slice(0, 3).map((alert) => (
              <div key={alert?.id} className="dash-alert-preview">
                <div className={`dash-alert-icon ${alert?.severity || 'low'}`}>
                  <AlertTriangle size={16} />
                </div>
                <div className="dash-alert-content">
                  <div className="dash-alert-title">{alert?.title}</div>
                  <div className="dash-alert-desc">{alert?.description}</div>
                </div>
                <span className={`dash-alert-severity ${alert?.severity || 'low'}`}>
                  {alert?.severity}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export default Dashboard
