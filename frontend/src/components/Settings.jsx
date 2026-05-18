// import React, { useState, useEffect } from 'react'
// import { Save, Database, Brain, RefreshCw, CheckCircle, Sliders, Info } from 'lucide-react'
// import toast from 'react-hot-toast'
// import api from '../services/api'
// import "../styles/Settings.css";

// function Settings() {
//   const [settings, setSettings] = useState({
//     ollamaModel:      '',
//     defaultPageSize:  25,
//     queryHistorySize: 50,
//   })
//   const [activeModel, setActiveModel] = useState('')
//   const [loading,  setLoading]  = useState(true)
//   const [saving,   setSaving]   = useState(false)

//   useEffect(() => {
//     const init = async () => {
//       try {
//         const [settingsRes, modelsRes] = await Promise.allSettled([
//           api.get('/settings'),
//           api.get('/settings/models'),
//         ])
//         if (settingsRes.status === 'fulfilled') {
//           setSettings(prev => ({ ...prev, ...settingsRes.value.data }))
//           setActiveModel(settingsRes.value.data.ollamaModel || '')
//         }
//         if (modelsRes.status === 'fulfilled') {
//           const current = modelsRes.value.data.current
//           if (current) setActiveModel(current)
//         }
//       } catch {
//         toast.error('Could not load settings')
//       } finally {
//         setLoading(false)
//       }
//     }
//     init()
//   }, [])

//   const handleSave = async () => {
//     setSaving(true)
//     try {
//       const res = await api.post('/settings', settings)
//       setActiveModel(res.data.activeModel || settings.ollamaModel)
//       // Broadcast so DataExplorer (and any other consumer) can pick up
//       // new values (e.g. defaultPageSize) without a full page reload.
//       window.dispatchEvent(new CustomEvent('settings:saved', { detail: settings }))
//       toast.success('Settings saved')
//     } catch {
//       toast.error('Failed to save settings')
//     } finally {
//       setSaving(false)
//     }
//   }

//   const handleReset = async () => {
//     const defaults = {
//       ollamaModel:      activeModel,
//       defaultPageSize:  25,
//       queryHistorySize: 50,
//     }
//     setSettings(defaults)
//     setSaving(true)
//     try {
//       await api.post('/settings', defaults)
//       toast.success('Settings reset to defaults')
//     } catch {
//       toast.error('Failed to reset settings')
//     } finally {
//       setSaving(false)
//     }
//   }

//   if (loading) {
//     return (
//       <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '40vh', gap: '0.75rem', color: 'var(--text-secondary)' }}>
//         <RefreshCw size={20} style={{ animation: 'spin 0.8s linear infinite' }} />
//         <span>Loading settings…</span>
//         <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
//       </div>
//     )
//   }

//   return (
//     <div className="settings">
//       <div className="page-header">
//         <h2>Settings</h2>
//         <p>Configure your AI engine</p>
//       </div>

//       {/* Active Model — read-only, change from chat */}
//       <div className="settings-section">
//         <div className="section-header">
//           <div className="section-icon"><Brain size={20} /></div>
//           <h3 className="section-title">Active Model</h3>
//         </div>
//         <div className="settings-group">
//           <div className="setting-item">
//             <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
//               <span style={{
//                 display: 'inline-flex', alignItems: 'center', gap: '0.4rem',
//                 padding: '0.45rem 1rem', borderRadius: '999px',
//                 background: 'rgba(99,102,241,0.12)', border: '1px solid var(--primary)',
//                 color: 'var(--primary)', fontWeight: 600, fontSize: '0.9rem'
//               }}>
//                 <CheckCircle size={14} /> {activeModel || '—'}
//               </span>
//             </div>
//             <p className="setting-description" style={{ marginTop: '0.6rem', display: 'flex', alignItems: 'flex-start', gap: '0.35rem' }}>
//               <Info size={12} style={{ flexShrink: 0, marginTop: '2px' }} />
//               Switch models using the dropdown above the chat input — changes take effect immediately with no restart.
//             </p>
//           </div>
//         </div>
//       </div>

//       {/* Data Explorer Settings */}
//       <div className="settings-section">
//         <div className="section-header">
//           <div className="section-icon"><Sliders size={20} /></div>
//           <h3 className="section-title">Data Explorer</h3>
//         </div>
//         <div className="settings-group">
//           <div className="setting-item">
//             <label className="setting-label">Default Rows Per Page</label>
//             <p className="setting-description">
//               How many rows the Data Explorer shows per page on first load. You can still change it per-session in the table controls.
//             </p>
//             <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.6rem', flexWrap: 'wrap' }}>
//               {[10, 25, 50, 100].map(n => (
//                 <button
//                   key={n}
//                   type="button"
//                   onClick={() => setSettings({ ...settings, defaultPageSize: n })}
//                   style={{
//                     padding: '0.35rem 0.9rem',
//                     borderRadius: '6px',
//                     border: `1px solid ${settings.defaultPageSize === n ? 'var(--primary)' : 'var(--glass-border)'}`,
//                     background: settings.defaultPageSize === n ? 'rgba(99,102,241,0.12)' : 'var(--glass-bg)',
//                     color: settings.defaultPageSize === n ? 'var(--primary)' : 'var(--text-secondary)',
//                     cursor: 'pointer', fontWeight: settings.defaultPageSize === n ? 600 : 400,
//                     fontSize: '0.875rem', transition: 'all 0.15s'
//                   }}
//                 >{n} rows</button>
//               ))}
//             </div>
//           </div>
//         </div>
//       </div>

//       {/* Query History Settings */}
//       <div className="settings-section">
//         <div className="section-header">
//           <div className="section-icon"><Database size={20} /></div>
//           <h3 className="section-title">Query History</h3>
//         </div>
//         <div className="settings-group">
//           <div className="setting-item">
//             <label className="setting-label">
//               History Size &nbsp;
//               <span style={{
//                 padding: '0.15rem 0.55rem', borderRadius: '999px',
//                 background: 'rgba(99,102,241,0.12)', color: 'var(--primary)',
//                 fontSize: '0.78rem', fontWeight: 700
//               }}>{settings.queryHistorySize}</span>
//             </label>
//             <p className="setting-description">
//               Maximum number of recent queries kept in the chat sidebar. Older entries are dropped automatically. Takes effect on next query.
//             </p>
//             <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', marginTop: '0.6rem' }}>
//               <input
//                 type="range"
//                 min={10} max={200} step={10}
//                 value={settings.queryHistorySize}
//                 onChange={e => setSettings({ ...settings, queryHistorySize: parseInt(e.target.value) })}
//                 style={{ flex: 1, accentColor: 'var(--primary)', height: '4px' }}
//               />
//             </div>
//             <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: 'var(--text-tertiary)', marginTop: '0.25rem' }}>
//               <span>10</span><span>100</span><span>200</span>
//             </div>
//           </div>
//         </div>
//       </div>

//       {/* System Info */}
//       <div className="settings-section">
//         <div className="section-header">
//           <div className="section-icon"><Database size={20} /></div>
//           <h3 className="section-title">System Information</h3>
//         </div>
//         <div className="system-info-grid">
//           <div className="system-info-item">
//             <div className="system-info-label">Version:</div>
//             <div className="system-info-value">2.0.0</div>
//           </div>
//           <div className="system-info-item">
//             <div className="system-info-label">Status:</div>
//             <div className="system-info-value operational">Operational</div>
//           </div>
//           <div className="system-info-item">
//             <div className="system-info-label">Active Model:</div>
//             <div className="system-info-value connected">{activeModel || '—'}</div>
//           </div>
//           <div className="system-info-item">
//             <div className="system-info-label">Context Window:</div>
//             <div className="system-info-value">16,384 tokens</div>
//           </div>
//         </div>
//       </div>

//       <div className="settings-actions">
//         <button className="settings-btn primary" onClick={handleSave} disabled={saving}>
//           {saving
//             ? <><RefreshCw size={20} style={{ animation: 'spin 0.8s linear infinite' }} /> Saving…</>
//             : <><Save size={20} /> Save Settings</>}
//         </button>
//         <button className="settings-btn secondary" onClick={handleReset} disabled={saving}>
//           Reset to Defaults
//         </button>
//       </div>
//       <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
//     </div>
//   )
// }

// export default Settings

import React, { useState, useEffect } from 'react'
import { Save, Database, Brain, RefreshCw, CheckCircle, Sliders, Info } from 'lucide-react'
import toast from 'react-hot-toast'
import api from '../services/api'
import "../styles/Settings.css";

function Settings() {
  const [settings, setSettings] = useState({
    ollamaModel:      '',
    defaultPageSize:  25,
    queryHistorySize: 50,
  })
  const [activeModel, setActiveModel] = useState('')
  const [loading,  setLoading]  = useState(true)
  const [saving,   setSaving]   = useState(false)

  useEffect(() => {
    const init = async () => {
      try {
        const [settingsRes, modelsRes] = await Promise.allSettled([
          api.get('/settings'),
          api.get('/settings/models'),
        ])
        if (settingsRes.status === 'fulfilled') {
          setSettings(prev => ({ ...prev, ...settingsRes.value.data }))
          setActiveModel(settingsRes.value.data.ollamaModel || '')
        }
        if (modelsRes.status === 'fulfilled') {
          const current = modelsRes.value.data.current
          if (current) setActiveModel(current)
        }
      } catch {
        toast.error('Could not load settings')
      } finally {
        setLoading(false)
      }
    }
    init()
  }, [])

  const handleSave = async () => {
    setSaving(true)
    try {
      const res = await api.post('/settings', settings)
      setActiveModel(res.data.activeModel || settings.ollamaModel)
      // Broadcast so DataExplorer (and any other consumer) can pick up
      // new values (e.g. defaultPageSize) without a full page reload.
      window.dispatchEvent(new CustomEvent('settings:saved', { detail: settings }))
      toast.success('Settings saved')
    } catch {
      toast.error('Failed to save settings')
    } finally {
      setSaving(false)
    }
  }

  const handleReset = async () => {
    const defaults = {
      ollamaModel:      activeModel,
      defaultPageSize:  25,
      queryHistorySize: 50,
    }
    setSettings(defaults)
    setSaving(true)
    try {
      await api.post('/settings', defaults)
      toast.success('Settings reset to defaults')
    } catch {
      toast.error('Failed to reset settings')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '40vh', gap: '0.75rem', color: 'var(--text-secondary)' }}>
        <RefreshCw size={20} style={{ animation: 'spin 0.8s linear infinite' }} />
        <span>Loading settings…</span>
        <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
      </div>
    )
  }

  return (
    <div className="settings">
      <div className="page-header">
        <h2>Engine Settings</h2>
        <p>Configure your AI engine parameters and preferences</p>
      </div>

      {/* Active Model — read-only, change from chat */}
      <div className="settings-section">
        <div className="section-header">
          <div className="section-icon"><Brain size={20} /></div>
          <h3 className="section-title">Active Model</h3>
        </div>
        <div className="settings-group">
          <div className="setting-item">
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
              <span style={{
                display: 'inline-flex', alignItems: 'center', gap: '0.4rem',
                padding: '0.45rem 1rem', borderRadius: '999px',
                background: 'rgba(124,92,252,0.12)', border: '1px solid var(--primary)',
                color: 'var(--primary)', fontWeight: 600, fontSize: '0.9rem'
              }}>
                <CheckCircle size={14} /> {activeModel || '—'}
              </span>
            </div>
            <p className="setting-description" style={{ marginTop: '0.6rem', display: 'flex', alignItems: 'flex-start', gap: '0.35rem' }}>
              <Info size={12} style={{ flexShrink: 0, marginTop: '2px' }} />
              Switch models using the dropdown above the chat input — changes take effect immediately with no restart.
            </p>
          </div>
        </div>
      </div>

      {/* Data Explorer Settings */}
      <div className="settings-section">
        <div className="section-header">
          <div className="section-icon"><Sliders size={20} /></div>
          <h3 className="section-title">Data Explorer</h3>
        </div>
        <div className="settings-group">
          <div className="setting-item">
            <label className="setting-label">Default Rows Per Page</label>
            <p className="setting-description">
              How many rows the Data Explorer shows per page on first load. You can still change it per-session in the table controls.
            </p>
            <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.6rem', flexWrap: 'wrap' }}>
              {[10, 25, 50, 100].map(n => (
                <button
                  key={n}
                  type="button"
                  onClick={() => setSettings({ ...settings, defaultPageSize: n })}
                  style={{
                    padding: '0.35rem 0.9rem',
                    borderRadius: '6px',
                    border: `1px solid ${settings.defaultPageSize === n ? 'var(--primary)' : 'var(--glass-border)'}`,
                    background: settings.defaultPageSize === n ? 'rgba(124,92,252,0.12)' : 'var(--glass-bg)',
                    color: settings.defaultPageSize === n ? 'var(--primary)' : 'var(--text-secondary)',
                    cursor: 'pointer', fontWeight: settings.defaultPageSize === n ? 600 : 400,
                    fontSize: '0.875rem', transition: 'all 0.15s'
                  }}
                >{n} rows</button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Query History Settings */}
      <div className="settings-section">
        <div className="section-header">
          <div className="section-icon"><Database size={20} /></div>
          <h3 className="section-title">Query History</h3>
        </div>
        <div className="settings-group">
          <div className="setting-item">
            <label className="setting-label">
              History Size &nbsp;
              <span style={{
                padding: '0.15rem 0.55rem', borderRadius: '999px',
                background: 'rgba(99,102,241,0.12)', color: 'var(--primary)',
                fontSize: '0.78rem', fontWeight: 700
              }}>{settings.queryHistorySize}</span>
            </label>
            <p className="setting-description">
              Maximum number of recent queries kept in the chat sidebar. Older entries are dropped automatically. Takes effect on next query.
            </p>
            <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', marginTop: '0.6rem' }}>
              <input
                type="range"
                min={10} max={200} step={10}
                value={settings.queryHistorySize}
                onChange={e => setSettings({ ...settings, queryHistorySize: parseInt(e.target.value) })}
                style={{ flex: 1, accentColor: 'var(--primary)', height: '4px' }}
              />
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: 'var(--text-tertiary)', marginTop: '0.25rem' }}>
              <span>10</span><span>100</span><span>200</span>
            </div>
          </div>
        </div>
      </div>

      {/* System Info */}
      <div className="settings-section">
        <div className="section-header">
          <div className="section-icon"><Database size={20} /></div>
          <h3 className="section-title">System Information</h3>
        </div>
        <div className="system-info-grid">
          <div className="system-info-item">
            <div className="system-info-label">Version:</div>
            <div className="system-info-value">2.0.0</div>
          </div>
          <div className="system-info-item">
            <div className="system-info-label">Status:</div>
            <div className="system-info-value operational">Operational</div>
          </div>
          <div className="system-info-item">
            <div className="system-info-label">Active Model:</div>
            <div className="system-info-value connected">{activeModel || '—'}</div>
          </div>
          <div className="system-info-item">
            <div className="system-info-label">Context Window:</div>
            <div className="system-info-value">16,384 tokens</div>
          </div>
        </div>
      </div>

      <div className="settings-actions">
        <button className="settings-btn primary" onClick={handleSave} disabled={saving}>
          {saving
            ? <><RefreshCw size={20} style={{ animation: 'spin 0.8s linear infinite' }} /> Saving…</>
            : <><Save size={20} /> Save Settings</>}
        </button>
        <button className="settings-btn secondary" onClick={handleReset} disabled={saving}>
          Reset to Defaults
        </button>
      </div>
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  )
}

export default Settings