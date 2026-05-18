import { getToken } from './api'

class WebSocketService {
  constructor() {
    this.ws = null
    this.listeners = new Map()
    this.reconnectTimer = null
    this.shouldReconnect = false
  }

  connect() {
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return
    }

    const token = getToken()
    if (!token) {
      return
    }

    this.shouldReconnect = true
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const baseUrl = import.meta.env.VITE_WS_URL || `${protocol}://${window.location.host}/ws/alerts`
    const separator = baseUrl.includes('?') ? '&' : '?'
    const wsUrl = `${baseUrl}${separator}token=${encodeURIComponent(token)}`

    this.ws = new WebSocket(wsUrl)

    this.ws.onopen = () => {
      console.log('WebSocket connected')
    }

    this.ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        const eventType = data.type || data.event
        if (eventType) {
          this.notifyListeners(eventType, data)
        }
      } catch (error) {
        console.error('WebSocket message error:', error)
      }
    }

    this.ws.onerror = (error) => {
      console.error('WebSocket error:', error)
    }

    this.ws.onclose = (event) => {
      console.log('WebSocket disconnected', event.code)
      this.ws = null
      // 1008 = Policy Violation = auth rejected. Stop retrying and force re-login.
      if (event.code === 1008) {
        this.shouldReconnect = false
        window.dispatchEvent(new Event('auth:expired'))
        return
      }
      if (this.shouldReconnect) {
        this.reconnectTimer = setTimeout(() => this.connect(), 5000)
      }
    }
  }

  on(event, callback) {
    if (!this.listeners.has(event)) {
      this.listeners.set(event, [])
    }
    this.listeners.get(event).push(callback)
  }

  off(event, callback) {
    if (this.listeners.has(event)) {
      const callbacks = this.listeners.get(event)
      const index = callbacks.indexOf(callback)
      if (index > -1) {
        callbacks.splice(index, 1)
      }
    }
  }

  notifyListeners(event, data) {
    if (this.listeners.has(event)) {
      this.listeners.get(event).forEach(callback => callback(data))
    }
  }

  send(data) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data))
    }
  }

  disconnect() {
    this.shouldReconnect = false
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    if (this.ws) {
      this.ws.close()
      this.ws = null
    }
  }
}

export default new WebSocketService()