// /**
//  * App.jsx — Fixed
//  * ================
//  * BUG FIXED #1: Promise.all([fetchSources(), fetchAlerts()])
//  *   If either request hangs (e.g. because the backend is starting up and
//  *   SentenceTransformer is loading), the entire app stays on the loading screen
//  *   for 600 seconds. With Promise.all, ONE failure kills BOTH.
//  *   FIX: Promise.allSettled — each fetch is independent. One failure doesn't
//  *   block the other, and the app loads even if one endpoint is slow.
//  *
//  * BUG FIXED #2: setInterval polling with no AbortController
//  *   Every 10 seconds a new pair of requests fires. If any request is still
//  *   pending when the next interval fires, the old one is NOT cancelled — it
//  *   just keeps running. After a few minutes you have dozens of parallel pending
//  *   requests, exactly what was visible in the network tab.
//  *   FIX: Each interval tick cancels the previous tick's in-flight requests via
//  *   AbortController before starting new ones.
//  *
//  * BUG FIXED #3: loading screen never clears if both fetches fail
//  *   FIX: setLoading(false) is called regardless of fetch success/failure.
//  */

// /**
//  * App.jsx — Fixed
//  * ================
//  * BUG FIXED #1: Promise.all([fetchSources(), fetchAlerts()])
//  *   If either request hangs (e.g. because the backend is starting up and
//  *   SentenceTransformer is loading), the entire app stays on the loading screen
//  *   for 600 seconds. With Promise.all, ONE failure kills BOTH.
//  *   FIX: Promise.allSettled — each fetch is independent. One failure doesn't
//  *   block the other, and the app loads even if one endpoint is slow.
//  *
//  * BUG FIXED #2: setInterval polling with no AbortController
//  *   Every 10 seconds a new pair of requests fires. If any request is still
//  *   pending when the next interval fires, the old one is NOT cancelled — it
//  *   just keeps running. After a few minutes you have dozens of parallel pending
//  *   requests, exactly what was visible in the network tab.
//  *   FIX: Each interval tick cancels the previous tick's in-flight requests via
//  *   AbortController before starting new ones.
//  *
//  * BUG FIXED #3: loading screen never clears if both fetches fail
//  *   FIX: setLoading(false) is called regardless of fetch success/failure.
//  */

// import React, { useState, useEffect, useRef, useCallback } from 'react'
// import DataIngestion from './components/DataIngestion'
// import ChatInterface from './components/ChatInterface'
// import Dashboard     from './components/Dashboard'
// import AlertCenter   from './components/AlertCenter'
// import DataExplorer  from './components/DataExplorer'
// import Settings      from './components/Settings'
// import DataSources   from './components/DataSources'
// import Login         from './components/Login'
// import api, { getToken, logout } from './services/api'
// import { Toaster } from 'react-hot-toast'
// import './styles/App.css'

// import {
//   Database,
//   MessageSquare,
//   LayoutDashboard,
//   Bell,
//   Search,
//   Settings as SettingsIcon,
//   WifiOff,
// } from 'lucide-react'

// // ── Helpers ────────────────────────────────────────────────────────────────────

// /** Fetch wrapper that never throws — returns { data } on success, { error } on failure. */
// async function safeFetch(apiFn, signal) {
//   try {
//     const response = await apiFn(signal)
//     return { data: response.data, error: null }
//   } catch (err) {
//     if (err.name === 'CanceledError' || err.name === 'AbortError' || err.code === 'ERR_CANCELED') {
//       return { data: null, error: 'aborted' }
//     }
//     return { data: null, error: err }
//   }
// }

// // ── Component ──────────────────────────────────────────────────────────────────

// function App() {
//   const [isAuthed,  setIsAuthed]  = useState(() => !!getToken())

//   useEffect(() => {
//     const handler = () => setIsAuthed(false)
//     window.addEventListener('auth:expired', handler)
//     return () => window.removeEventListener('auth:expired', handler)
//   }, [])
//   const [activeTab, setActiveTab] = useState('dashboard')
//   const [sources,   setSources]   = useState([])
//   const [alerts,    setAlerts]    = useState([])
//   const [loading,   setLoading]   = useState(true)
//   const [isOnline,  setIsOnline]  = useState(true)

//   const pollControllerRef = useRef(null)

//   // ── Fetch functions ──────────────────────────────────────────────────────────

//   const fetchSources = useCallback(async (signal) => {
//     const { data, error } = await safeFetch(
//       (sig) => api.get('/sources/list', { signal: sig }),
//       signal,
//     )
//     if (error === 'aborted') return
//     if (error) { setIsOnline(false); return }
//     setIsOnline(true)
//     const raw = data?.sources ?? data ?? []
//     setSources(Array.isArray(raw) ? raw : [])
//   }, [])

//   const fetchAlerts = useCallback(async (signal) => {
//     const { data, error } = await safeFetch(
//       (sig) => api.get('/alerts/active', { signal: sig }),
//       signal,
//     )
//     if (error === 'aborted') return
//     if (error) { setIsOnline(false); return }
//     setIsOnline(true)
//     const raw = data?.alerts ?? data ?? []
//     setAlerts(Array.isArray(raw) ? raw : [])
//   }, [])

//   // ── Initial load ─────────────────────────────────────────────────────────────

//   useEffect(() => {
//     const controller = new AbortController()

//     const loadInitialData = async () => {
//       // allSettled: both fetches run independently; neither blocks the other
//       await Promise.allSettled([
//         fetchSources(controller.signal),
//         fetchAlerts(controller.signal),
//       ])
//       setLoading(false)   // always clears the loading screen, even on total failure
//     }

//     loadInitialData()
//     return () => controller.abort()
//   }, [fetchSources, fetchAlerts])

//   // ── Polling (every 10s) ───────────────────────────────────────────────────────

//   useEffect(() => {
//     const tick = () => {
//       // Cancel any in-flight requests from the previous tick
//       // This prevents the "pending request pile-up" seen in the network tab
//       if (pollControllerRef.current) {
//         pollControllerRef.current.abort()
//       }
//       const controller = new AbortController()
//       pollControllerRef.current = controller

//       fetchSources(controller.signal)
//       fetchAlerts(controller.signal)
//     }

//     const interval = setInterval(tick, 10_000)
//     return () => {
//       clearInterval(interval)
//       if (pollControllerRef.current) pollControllerRef.current.abort()
//     }
//   }, [fetchSources, fetchAlerts])

//   // ── Alert acknowledge ─────────────────────────────────────────────────────────

//   const acknowledgeAlert = async (alertId) => {
//     try {
//       await api.post(`/alerts/acknowledge/${alertId}`)
//       setAlerts((prev) =>
//         prev.map((a) => (a.id === alertId ? { ...a, is_acknowledged: true } : a))
//       )
//     } catch (err) {
//       console.error('Failed to acknowledge alert:', err)
//     }
//   }

//   // ── Tabs ──────────────────────────────────────────────────────────────────────

//   const tabs = [
//     { id: 'dashboard', name: 'Dashboard',      icon: LayoutDashboard },
//     { id: 'ingestion', name: 'Data Ingestion', icon: Database },
//     { id: 'chat',      name: 'Ask Questions',  icon: MessageSquare },
//     {
//       id:    'alerts',
//       name:  'Alerts',
//       icon:  Bell,
//       badge: alerts.filter((a) => !a?.is_acknowledged).length,
//     },
//     { id: 'explorer', name: 'Data Explorer', icon: Search },
//     { id: 'sources',  name: 'Data Sources',  icon: Database },
//     { id: 'settings', name: 'Settings',      icon: SettingsIcon },
//   ]

//   // ── Render ────────────────────────────────────────────────────────────────────

//   if (!isAuthed) {
//     return <Login onLogin={() => setIsAuthed(true)} />
//   }

//   return (
//     <div className="app">
//       <Toaster position="top-right" toastOptions={{ duration: 3000 }} />
//       <header className="header">
//         <div className="header-content">
//           <div className="logo">
//             <div className="logo-icon">⚡</div>
//             <div>
//               <h1>Universal AI Engine</h1>
//               <p className="tagline">Local LLM-Powered Intelligence</p>
//             </div>
//           </div>
//           <div className="header-actions">
//             {isOnline ? (
//               <div className="status-indicator">
//                 <div className="status-dot" />
//                 <span>System Active</span>
//               </div>
//             ) : (
//               <div className="status-indicator offline" style={{ color: '#ef4444', display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
//                 <WifiOff size={15} />
//                 <span>Backend unreachable</span>
//               </div>
//             )}
//             <button
//               onClick={() => { logout(); setIsAuthed(false) }}
//               style={{ background: 'none', border: '1px solid rgba(255,255,255,0.15)', borderRadius: '6px', color: '#9ca3af', cursor: 'pointer', fontSize: '0.8rem', padding: '0.3rem 0.75rem' }}
//             >
//               Sign out
//             </button>
//           </div>
//         </div>
//       </header>

//       <nav className="navigation">
//         {tabs.map((tab) => {
//           const Icon = tab.icon
//           return (
//             <button
//               key={tab.id}
//               className={`nav-item ${activeTab === tab.id ? 'active' : ''}`}
//               onClick={() => setActiveTab(tab.id)}
//             >
//               <Icon size={20} />
//               <span>{tab.name}</span>
//               {tab.badge > 0 && <span className="badge">{tab.badge}</span>}
//             </button>
//           )
//         })}
//       </nav>

//       <main className="main-content">
//         {loading ? (
//           <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '60vh', gap: '1rem', color: 'var(--text-secondary)' }}>
//             <div style={{ width: 36, height: 36, border: '3px solid var(--glass-border)', borderTop: '3px solid var(--primary)', borderRadius: '50%', animation: 'spin 0.8s linear infinite' }} />
//             <p>Connecting to backend…</p>
//             <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
//           </div>
//         ) : (
//           <>
//             {activeTab === 'dashboard'  && <Dashboard    sources={sources} alerts={alerts} />}
//             {/* DataIngestion stays mounted so in-progress state survives tab switches */}
//             <div style={{ display: activeTab === 'ingestion' ? 'block' : 'none' }}>
//               <DataIngestion onSuccess={fetchSources} />
//             </div>
//             {/* ChatInterface stays mounted so in-progress queries survive tab switches */}
//             <div style={{ display: activeTab === 'chat' ? 'block' : 'none' }}>
//               <ChatInterface sources={sources} />
//             </div>
//             {activeTab === 'alerts'     && (
//               <AlertCenter
//                 alerts={alerts}
//                 onAcknowledge={acknowledgeAlert}
//                 onRefresh={fetchAlerts}
//               />
//             )}
//             {activeTab === 'explorer'   && <DataExplorer  sources={sources} />}
//             {activeTab === 'sources'    && <DataSources   onSourcesChange={setSources} />}
//             {activeTab === 'settings'   && <Settings />}
//           </>
//         )}
//       </main>
//     </div>
//   )
// }

// export default App

/**
 * App.jsx — Redesigned UI Shell
 * ================
 * BUG FIXED #1: Promise.allSettled for independent fetches
 * BUG FIXED #2: AbortController prevents request pile-up
 * BUG FIXED #3: loading screen always clears
 *
 * UI: Flat single-row header with merged navigation (Stitch design)
 */

import React, { useState, useEffect, useRef, useCallback } from 'react'
import DataIngestion from './components/DataIngestion'
import ChatInterface from './components/ChatInterface'
import Dashboard     from './components/Dashboard'
import AlertCenter   from './components/AlertCenter'
import DataExplorer  from './components/DataExplorer'
import Settings      from './components/Settings'
import DataSources   from './components/DataSources'
import Login         from './components/Login'
import api, { getToken, logout } from './services/api'
import websocketService from './services/websocket'
import { Toaster } from 'react-hot-toast'
import './styles/App.css'

import { WifiOff } from 'lucide-react'

// ── Helpers ────────────────────────────────────────────────────────────────────

async function safeFetch(apiFn, signal) {
  try {
    const response = await apiFn(signal)
    return { data: response.data, error: null }
  } catch (err) {
    if (err.name === 'CanceledError' || err.name === 'AbortError' || err.code === 'ERR_CANCELED') {
      return { data: null, error: 'aborted' }
    }
    return { data: null, error: err }
  }
}

// ── Component ──────────────────────────────────────────────────────────────────

function App() {
  const [isAuthed,  setIsAuthed]  = useState(() => !!getToken())

  useEffect(() => {
    const handler = () => setIsAuthed(false)
    window.addEventListener('auth:expired', handler)
    return () => window.removeEventListener('auth:expired', handler)
  }, [])
  const [activeTab, setActiveTab] = useState('dashboard')
  const [sources,   setSources]   = useState([])
  const [alerts,    setAlerts]    = useState([])
  const [loading,   setLoading]   = useState(true)
  const [isOnline,  setIsOnline]  = useState(true)

  const pollControllerRef = useRef(null)

  // ── Fetch functions ──────────────────────────────────────────────────────────

  const fetchSources = useCallback(async (signal) => {
    const { data, error } = await safeFetch(
      (sig) => api.get('/sources/list', { signal: sig }),
      signal,
    )
    if (error === 'aborted') return
    if (error) { setIsOnline(false); return }
    setIsOnline(true)
    const raw = data?.sources ?? data ?? []
    setSources(Array.isArray(raw) ? raw : [])
  }, [])

  const fetchAlerts = useCallback(async (signal) => {
    const { data, error } = await safeFetch(
      (sig) => api.get('/alerts/active', { signal: sig }),
      signal,
    )
    if (error === 'aborted') return
    if (error) { setIsOnline(false); return }
    setIsOnline(true)
    const raw = data?.alerts ?? data ?? []
    setAlerts(Array.isArray(raw) ? raw : [])
  }, [])

  // ── Initial load ─────────────────────────────────────────────────────────────

  useEffect(() => {
    const controller = new AbortController()

    const loadInitialData = async () => {
      await Promise.allSettled([
        fetchSources(controller.signal),
        fetchAlerts(controller.signal),
      ])
      setLoading(false)
    }

    loadInitialData()
    return () => controller.abort()
  }, [fetchSources, fetchAlerts])

  useEffect(() => {
    if (!isAuthed) {
      websocketService.disconnect()
      return undefined
    }

    const handleAlertCreated = (message) => {
      fetchAlerts()
      if (message?.alert?.alert_type === 'ingestion') {
        fetchSources()
      }
    }

    websocketService.connect()
    websocketService.on('alert_created', handleAlertCreated)

    return () => {
      websocketService.off('alert_created', handleAlertCreated)
      websocketService.disconnect()
    }
  }, [isAuthed, fetchAlerts, fetchSources])

  // ── Polling (every 10s) ───────────────────────────────────────────────────────

  useEffect(() => {
    const tick = () => {
      if (pollControllerRef.current) {
        pollControllerRef.current.abort()
      }
      const controller = new AbortController()
      pollControllerRef.current = controller

      fetchSources(controller.signal)
      fetchAlerts(controller.signal)
    }

    const interval = setInterval(tick, 10_000)
    return () => {
      clearInterval(interval)
      if (pollControllerRef.current) pollControllerRef.current.abort()
    }
  }, [fetchSources, fetchAlerts])

  // ── Alert acknowledge ─────────────────────────────────────────────────────────

  const acknowledgeAlert = async (alertId) => {
    try {
      await api.post(`/alerts/acknowledge/${alertId}`)
      setAlerts((prev) =>
        prev.map((a) => (a.id === alertId ? { ...a, is_acknowledged: true } : a))
      )
    } catch (err) {
      console.error('Failed to acknowledge alert:', err)
    }
  }

  // ── Tabs ──────────────────────────────────────────────────────────────────────

  const tabs = [
    { id: 'dashboard', name: 'Dashboard' },
    { id: 'ingestion', name: 'Data Ingestion' },
    { id: 'chat',      name: 'Ask Questions' },
    {
      id:    'alerts',
      name:  'Alerts',
      badge: alerts.filter((a) => !a?.is_acknowledged).length,
    },
    { id: 'explorer', name: 'Data Explorer' },
    { id: 'sources',  name: 'Data Sources' },
    { id: 'settings', name: 'Settings' },
  ]

  // ── Render ────────────────────────────────────────────────────────────────────

  if (!isAuthed) {
    return <Login onLogin={() => setIsAuthed(true)} />
  }

  return (
    <div className="app">
      <Toaster position="top-right" toastOptions={{ duration: 3000 }} />

      {/* ── Flat Top Header ─────────────────────────────────────── */}
      <header className="top-header">
        <div className="top-header-brand" onClick={() => setActiveTab('dashboard')}>
          Universal AI Engine
        </div>

        <nav className="top-header-nav">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              className={`top-header-nav-item ${activeTab === tab.id ? 'active' : ''}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.name}
              {tab.badge > 0 && <span className="nav-badge">{tab.badge}</span>}
            </button>
          ))}
        </nav>

        <div className="top-header-right">
          {isOnline ? (
            <div className="top-header-status">
              <span className="status-dot-online" />
              <span>(•)</span>
            </div>
          ) : (
            <div className="top-header-status" style={{ color: 'var(--error)' }}>
              <WifiOff size={14} />
              <span>Offline</span>
            </div>
          )}
          <button
            className="top-header-logout"
            onClick={() => { logout(); setIsAuthed(false) }}
          >
            Logout
          </button>
        </div>
      </header>

      {/* ── Main Content ────────────────────────────────────────── */}
      <main className="main-content">
        {loading ? (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '60vh', gap: '1rem', color: 'var(--text-secondary)' }}>
            <div className="loading-spinner" />
            <p>Connecting to backend…</p>
          </div>
        ) : (
          <>
            {activeTab === 'dashboard'  && <Dashboard    sources={sources} alerts={alerts} />}
            <div style={{ display: activeTab === 'ingestion' ? 'block' : 'none' }}>
              <DataIngestion onSuccess={fetchSources} />
            </div>
            <div style={{ display: activeTab === 'chat' ? 'block' : 'none' }}>
              <ChatInterface sources={sources} />
            </div>
            {activeTab === 'alerts'     && (
              <AlertCenter
                alerts={alerts}
                onAcknowledge={acknowledgeAlert}
                onRefresh={fetchAlerts}
              />
            )}
            {activeTab === 'explorer'   && <DataExplorer  sources={sources} />}
            {activeTab === 'sources'    && <DataSources   onSourcesChange={setSources} />}
            {activeTab === 'settings'   && <Settings />}
          </>
        )}
      </main>

      {/* ── Footer ──────────────────────────────────────────────── */}
      <footer className="app-footer">
        <span className="footer-dot" />
        SYSTEM SECURED • 256-BIT ENCRYPTION
      </footer>
    </div>
  )
}

export default App
