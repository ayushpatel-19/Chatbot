import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 120_000,
  headers: {
    'Content-Type': 'application/json',
  },
})

// ── Auth helpers ───────────────────────────────────────────────────────────────

export async function login(username, password) {
  const body = new URLSearchParams({ username, password })
  const res = await axios.post('/api/auth/token', body, {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  })
  const token = res.data?.access_token
  if (!token) throw new Error('No token in response')
  localStorage.setItem('token', token)
  _scheduleRefresh(token)
  return token
}

export function logout() {
  localStorage.removeItem('token')
  _cancelRefresh()
}

export function getToken() {
  return localStorage.getItem('token')
}

// ── Proactive silent token refresh ────────────────────────────────────────────
//
// Parse the JWT expiry, schedule a refresh 5 minutes before it expires.
// This means the token is always fresh — long-running queries (90s+ on 32B)
// never hit a 401 mid-flight because of clock-based expiry.

let _refreshTimer = null

function _cancelRefresh() {
  if (_refreshTimer) {
    clearTimeout(_refreshTimer)
    _refreshTimer = null
  }
}

function _parseTokenExpiry(token) {
  try {
    const payload = JSON.parse(atob(token.split('.')[1]))
    return payload.exp ? payload.exp * 1000 : null   // convert to ms
  } catch {
    return null
  }
}

function _scheduleRefresh(token) {
  _cancelRefresh()
  const exp = _parseTokenExpiry(token)
  if (!exp) return

  // Refresh 5 minutes before expiry (or immediately if less than 5 min left)
  const msUntilRefresh = Math.max(0, exp - Date.now() - 5 * 60 * 1000)

  _refreshTimer = setTimeout(async () => {
    try {
      const currentToken = getToken()
      if (!currentToken) return   // user already logged out

      const res = await axios.post('/api/auth/refresh', {}, {
        headers: { Authorization: `Bearer ${currentToken}` },
      })
      const newToken = res.data?.access_token
      if (newToken) {
        localStorage.setItem('token', newToken)
        _scheduleRefresh(newToken)   // schedule the next refresh
      }
    } catch (err) {
      // Refresh failed — could be network hiccup. Don't logout yet;
      // the 401 interceptor below will handle it if a real request fails.
      console.warn('Silent token refresh failed:', err?.response?.status)
    }
  }, msUntilRefresh)
}

// Bootstrap refresh timer for any token already in storage on page load
const _existingToken = getToken()
if (_existingToken) {
  _scheduleRefresh(_existingToken)
}

// ── Request interceptor — attach JWT ──────────────────────────────────────────

api.interceptors.request.use(
  (config) => {
    const token = getToken()
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => Promise.reject(error),
)

// ── Response interceptor — retry once after 401, then show login ──────────────
//
// On 401: attempt ONE silent refresh and replay the original request.
// If the refresh itself fails, only then dispatch auth:expired.
// This means a query that's mid-flight when the token expires will
// automatically recover without the user seeing the login screen.

let _isRefreshing  = false
let _refreshQueue  = []   // requests waiting for the refresh to complete

function _processQueue(error, token = null) {
  _refreshQueue.forEach(({ resolve, reject }) => {
    if (error) reject(error)
    else resolve(token)
  })
  _refreshQueue = []
}

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config

    // Only intercept 401s that haven't already been retried
    if (error.response?.status !== 401 || originalRequest._retried) {
      return Promise.reject(error)
    }

    // If a refresh is already running, queue this request until it finishes
    if (_isRefreshing) {
      return new Promise((resolve, reject) => {
        _refreshQueue.push({ resolve, reject })
      }).then((token) => {
        originalRequest.headers.Authorization = `Bearer ${token}`
        return api(originalRequest)
      })
    }

    originalRequest._retried = true
    _isRefreshing = true

    try {
      const currentToken = getToken()
      if (!currentToken) throw new Error('No token')

      const res = await axios.post('/api/auth/refresh', {}, {
        headers: { Authorization: `Bearer ${currentToken}` },
      })
      const newToken = res.data?.access_token
      if (!newToken) throw new Error('No token in refresh response')

      localStorage.setItem('token', newToken)
      _scheduleRefresh(newToken)
      _processQueue(null, newToken)

      // Replay the original failed request with the new token
      originalRequest.headers.Authorization = `Bearer ${newToken}`
      return api(originalRequest)

    } catch (refreshError) {
      // Refresh failed — token is genuinely invalid or user was deactivated
      _processQueue(refreshError, null)
      logout()
      window.dispatchEvent(new Event('auth:expired'))
      return Promise.reject(refreshError)

    } finally {
      _isRefreshing = false
    }
  },
)

// ── Upload helper ──────────────────────────────────────────────────────────────

export const uploadWithProgress = async (url, formData, onUploadProgress) => {
  const cleanUrl = url.startsWith('/api/') ? url.slice(4) : url

  return axios.post(`/api${cleanUrl}`, formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
      Authorization: `Bearer ${getToken()}`,
    },
    timeout: 120_000,
    onUploadProgress: (progressEvent) => {
      if (onUploadProgress && progressEvent.total) {
        const pct = Math.round((progressEvent.loaded * 100) / progressEvent.total)
        onUploadProgress(pct, progressEvent.loaded, progressEvent.total)
      }
    },
  })
}

export default api