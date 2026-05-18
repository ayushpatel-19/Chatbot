// import React from 'react'
// import { AlertTriangle, CheckCircle, Info, XCircle, Bell } from 'lucide-react'
// import toast from 'react-hot-toast'
// // import './styles/App.css'
// import "../styles/AlertCenter.css";


// function AlertCenter({ alerts, onAcknowledge, onRefresh }) {
//   const getSeverityIcon = (severity) => {
//     switch (severity) {
//       case 'critical':
//         return <XCircle size={24} className="icon-critical" />
//       case 'high':
//         return <AlertTriangle size={24} className="icon-high" />
//       case 'medium':
//         return <Info size={24} className="icon-medium" />
//       default:
//         return <Bell size={24} className="icon-low" />
//     }
//   }

//   const handleAcknowledge = async (alertId) => {
//     await onAcknowledge(alertId)
//     toast.success('Alert acknowledged')
//   }

//   const unacknowledgedAlerts = alerts.filter(a => !a.is_acknowledged)
//   const acknowledgedAlerts = alerts.filter(a => a.is_acknowledged)

//   return (
//     <div className="alert-center">
//       <div className="page-header">
//         <h2>Alert Center</h2>
//         <p>Real-time monitoring and notifications</p>
//       </div>

//       {unacknowledgedAlerts.length > 0 && (
//         <div className="alerts-section">
//           <h3>Active Alerts ({unacknowledgedAlerts.length})</h3>
//           <div className="alerts-container">
//             {unacknowledgedAlerts.map((alert) => (
//               <div key={alert.id} className={`alert-card ${alert.severity}`}>
//                 <div className="alert-icon">
//                   {getSeverityIcon(alert.severity)}
//                 </div>
                
//                 <div className="alert-content">
//                   <div className="alert-header">
//                     <h4 className="alert-title">{alert.title}</h4>
//                     <span className="alert-time">
//                       {new Date(alert.created_at).toLocaleString()}
//                     </span>
//                   </div>
                  
//                   <p className="alert-message">{alert.description}</p>
                  
//                   {alert.metadata?.recommended_action && (
//                     <div className="alert-action-box">
//                       <strong>Recommended Action:</strong>
//                       <p>{alert.metadata.recommended_action}</p>
//                     </div>
//                   )}
                  
//                   <div className="alert-actions">
//                     <button
//                       className="alert-action-btn primary"
//                       onClick={() => handleAcknowledge(alert.id)}
//                     >
//                       <CheckCircle size={16} />
//                       Acknowledge
//                     </button>
//                   </div>
//                 </div>
//               </div>
//             ))}
//           </div>
//         </div>
//       )}

//       {acknowledgedAlerts.length > 0 && (
//         <div className="alerts-section">
//           <h3>Acknowledged Alerts</h3>
//           <div className="alerts-container">
//             {acknowledgedAlerts.map((alert) => (
//               <div key={alert.id} className="alert-card success acknowledged">
//                 <div className="alert-icon">
//                   <CheckCircle size={24} />
//                 </div>
//                 <div className="alert-content">
//                   <div className="alert-header">
//                     <h4 className="alert-title">{alert.title}</h4>
//                     <span className="alert-time">
//                       {new Date(alert.created_at).toLocaleString()}
//                     </span>
//                   </div>
//                 </div>
//               </div>
//             ))}
//           </div>
//         </div>
//       )}

//       {alerts.length === 0 && (
//         <div className="alerts-empty">
//           <div className="alerts-empty-icon">
//             <Bell size={64} />
//           </div>
//           <h3>No Alerts</h3>
//           <p>All systems operational. You'll be notified of any issues here.</p>
//         </div>
//       )}
//     </div>
//   )
// }

// export default AlertCenter


import React from 'react'
import { AlertTriangle, CheckCircle, Info, XCircle, Bell, Settings as SettingsIcon, Clock, Shield } from 'lucide-react'
import toast from 'react-hot-toast'
import "../styles/AlertCenter.css";


function AlertCenter({ alerts, onAcknowledge, onRefresh }) {
  const getSeverityIcon = (severity) => {
    switch (severity) {
      case 'critical':
        return <XCircle size={20} className="icon-critical" />
      case 'high':
        return <AlertTriangle size={20} className="icon-high" />
      case 'medium':
        return <Info size={20} className="icon-medium" />
      default:
        return <Bell size={20} className="icon-low" />
    }
  }

  const handleAcknowledge = async (alertId) => {
    await onAcknowledge(alertId)
    toast.success('Alert acknowledged')
  }

  const unacknowledgedAlerts = alerts.filter(a => !a.is_acknowledged)
  const acknowledgedAlerts = alerts.filter(a => a.is_acknowledged)

  return (
    <div className="alert-center">
      <div className="page-header">
        <h2>System Alerts</h2>
        <p>Real-time monitoring and anomaly detection engine</p>
      </div>

      {/* ── Empty State ── */}
      {alerts.length === 0 && (
        <>
          <div className="alerts-empty-state">
            <div className="alerts-empty-bell">
              <Bell size={28} />
            </div>
            <h3>No new alerts</h3>
            <p>Your engine is running optimally. We'll notify you if any anomalies are detected in your data streams.</p>
            <button className="alerts-configure-btn">
              <SettingsIcon size={15} />
              Configure Rules
            </button>
          </div>

          {/* ── Status Cards ── */}
          <div className="alerts-status-grid">
            <div className="alerts-status-card">
              <div className="alerts-status-card-label">
                <span className="status-icon green" />
                ENGINE STATUS
              </div>
              <div className="alerts-status-value">Optimal Performance</div>
              <div className="alerts-status-sub">Last checked: 2 mins ago</div>
            </div>
            <div className="alerts-status-card">
              <div className="alerts-status-card-label">
                <Clock size={12} />
                LATENCY
              </div>
              <div className="alerts-status-value">14ms average</div>
              <div className="alerts-status-sub">Within threshold limits</div>
            </div>
            <div className="alerts-status-card">
              <div className="alerts-status-card-label">
                <Shield size={12} />
                ACTIVE RULES
              </div>
              <div className="alerts-status-value">12 Monitoring</div>
              <div className="alerts-status-sub">4 critical priority</div>
            </div>
          </div>
        </>
      )}

      {/* ── Active Alerts ── */}
      {unacknowledgedAlerts.length > 0 && (
        <div className="alerts-section">
          <h3>Active Alerts ({unacknowledgedAlerts.length})</h3>
          <div className="alerts-container">
            {unacknowledgedAlerts.map((alert) => (
              <div key={alert.id} className={`alert-card ${alert.severity}`}>
                <div className="alert-icon">
                  {getSeverityIcon(alert.severity)}
                </div>
                
                <div className="alert-content">
                  <div className="alert-header">
                    <h4 className="alert-title">{alert.title}</h4>
                    <span className="alert-time">
                      {new Date(alert.created_at).toLocaleString()}
                    </span>
                  </div>
                  
                  <p className="alert-message">{alert.description}</p>
                  
                  {alert.metadata?.recommended_action && (
                    <div className="alert-action-box">
                      <strong>Recommended Action:</strong>
                      <p>{alert.metadata.recommended_action}</p>
                    </div>
                  )}
                  
                  <div className="alert-actions">
                    <button
                      className="alert-action-btn primary"
                      onClick={() => handleAcknowledge(alert.id)}
                    >
                      <CheckCircle size={14} />
                      Acknowledge
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ── Acknowledged Alerts ── */}
      {acknowledgedAlerts.length > 0 && (
        <div className="alerts-section">
          <h3>Acknowledged Alerts</h3>
          <div className="alerts-container">
            {acknowledgedAlerts.map((alert) => (
              <div key={alert.id} className="alert-card success acknowledged">
                <div className="alert-icon">
                  <CheckCircle size={20} />
                </div>
                <div className="alert-content">
                  <div className="alert-header">
                    <h4 className="alert-title">{alert.title}</h4>
                    <span className="alert-time">
                      {new Date(alert.created_at).toLocaleString()}
                    </span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export default AlertCenter
