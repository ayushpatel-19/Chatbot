import React, { useState } from 'react'
import { login } from '../services/api'

export default function Login({ onLogin }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error,    setError]    = useState('')
  const [loading,  setLoading]  = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await login(username, password)
      onLogin()
    } catch (err) {
      const detail = err.response?.data?.detail
      setError(detail || 'Invalid username or password')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={styles.overlay}>
      <div style={styles.card}>
        <div style={styles.logo}>⚡</div>
        <h1 style={styles.title}>Universal AI Engine</h1>
        <p style={styles.subtitle}>Sign in to continue</p>

        <form onSubmit={handleSubmit} style={styles.form}>
          <div style={styles.field}>
            <label style={styles.label}>Username</label>
            <input
              style={styles.input}
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="admin"
              autoFocus
              required
            />
          </div>

          <div style={styles.field}>
            <label style={styles.label}>Password</label>
            <input
              style={styles.input}
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              required
            />
          </div>

          {error && <p style={styles.error}>{error}</p>}

          <button style={styles.button} type="submit" disabled={loading}>
            {loading ? 'Signing in…' : 'Sign In'}
          </button>
        </form>
      </div>
    </div>
  )
}

const styles = {
  overlay: {
    minHeight: '100vh',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    background: 'var(--bg-primary, #0f1117)',
  },
  card: {
    background: 'var(--glass-bg, rgba(255,255,255,0.05))',
    border: '1px solid var(--glass-border, rgba(255,255,255,0.1))',
    borderRadius: '16px',
    padding: '2.5rem',
    width: '100%',
    maxWidth: '380px',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    gap: '0.5rem',
  },
  logo: {
    fontSize: '2.5rem',
    marginBottom: '0.25rem',
  },
  title: {
    color: 'var(--text-primary, #fff)',
    fontSize: '1.4rem',
    fontWeight: 700,
    margin: 0,
  },
  subtitle: {
    color: 'var(--text-secondary, #9ca3af)',
    fontSize: '0.9rem',
    margin: '0 0 1.25rem',
  },
  form: {
    width: '100%',
    display: 'flex',
    flexDirection: 'column',
    gap: '1rem',
  },
  field: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.4rem',
  },
  label: {
    color: 'var(--text-secondary, #9ca3af)',
    fontSize: '0.85rem',
    fontWeight: 500,
  },
  input: {
    background: 'rgba(255,255,255,0.07)',
    border: '1px solid var(--glass-border, rgba(255,255,255,0.15))',
    borderRadius: '8px',
    color: 'var(--text-primary, #fff)',
    fontSize: '0.95rem',
    padding: '0.65rem 0.9rem',
    outline: 'none',
    width: '100%',
    boxSizing: 'border-box',
  },
  error: {
    color: '#f87171',
    fontSize: '0.85rem',
    margin: 0,
    textAlign: 'center',
  },
  button: {
    background: 'var(--primary, #6366f1)',
    border: 'none',
    borderRadius: '8px',
    color: '#fff',
    cursor: 'pointer',
    fontSize: '1rem',
    fontWeight: 600,
    marginTop: '0.5rem',
    padding: '0.75rem',
    width: '100%',
    opacity: 1,
    transition: 'opacity 0.15s',
  },
}